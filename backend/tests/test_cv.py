"""CV upload: PDF text -> the help model -> profile text for the user to review."""

import io
import logging

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from app import auth, cv
from app.main import create_app
from app.store import SettingsStore
from app.translate.base import TranslationError


def make_pdf(*pages: str) -> bytes:
    """A minimal PDF with one Helvetica text line per page ("" = no text)."""
    count = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET" if text else ""
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    return out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


class FakeEngines:
    def __init__(self, reply="Ana, backend engineer"):
        self.reply, self.prompts, self.users = reply, [], []
        self.timeouts = []

    def acquire_assist(self):
        self.users.append("acquire")

    async def release_assist(self):
        self.users.append("release")

    async def complete_assist(self, prompt, *, timeout_s=None):
        self.prompts.append(prompt)
        self.timeouts.append(timeout_s)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    async def warm_up(self):
        pass

    async def close(self):
        pass


@pytest.fixture
def engines():
    return FakeEngines()


@pytest.fixture
def client(engines, tmp_path):
    token_path = tmp_path / "token"
    token = auth.load_or_create_key(token_path)
    app = create_app(
        engines_factory=lambda store: engines,
        store=SettingsStore(tmp_path / "settings.json"),
        token_path=token_path,
    )
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {token}"
        yield client


def upload(client, data, content_type="application/pdf"):
    return client.post("/api/profile/pdf", content=data, headers={"Content-Type": content_type})


def test_pdf_goes_through_the_help_model_and_is_not_saved(client, engines):
    res = upload(client, make_pdf("Ana Perez - Python developer", "Led the payments team"))
    assert res.status_code == 200
    assert res.json() == {"profile": "Ana, backend engineer"}
    (prompt,) = engines.prompts
    assert "Ana Perez - Python developer" in prompt and "Led the payments team" in prompt
    assert engines.timeouts == [cv.PROFILE_TIMEOUT_S]
    assert engines.users == ["acquire", "release"]
    assert client.get("/api/settings").json()["profile"] == ""


def test_requires_the_access_key(client, engines):
    del client.headers["Authorization"]
    assert upload(client, make_pdf("Ana")).status_code == 401
    assert engines.prompts == []


@pytest.mark.parametrize("data", [b"", b"hello, not a pdf", b"%PDF-1.4 broken"])
def test_rejects_what_is_not_a_readable_pdf(client, engines, data):
    res = upload(client, data)
    assert res.status_code == 400
    assert "PDF" in res.json()["error"]
    assert engines.prompts == []


def test_a_scanned_pdf_says_it_has_no_text(client, engines):
    res = upload(client, make_pdf("", ""))
    assert res.status_code == 400
    assert "escaneado" in res.json()["error"]
    assert engines.prompts == []


def encrypted(user_password, algorithm):
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf("Ana"))))
    writer.encrypt(user_password, owner_password="owner", algorithm=algorithm)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_a_password_protected_pdf_says_so(client, engines, algorithm):
    res = upload(client, encrypted("secret", algorithm))
    assert res.status_code == 400
    assert "contraseña" in res.json()["error"]
    assert engines.prompts == []


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_a_pdf_that_opens_without_a_password_is_read(client, engines, algorithm):
    assert upload(client, encrypted("", algorithm)).status_code == 200
    assert "Ana" in engines.prompts[0]


def test_a_damaged_pdf_never_leaks_cv_text_to_the_log(client, caplog):
    caplog.set_level(logging.DEBUG)
    base = make_pdf("Ana CONFIDENTIALJOB")
    at = base.index(b"CONFIDENTIALJOB")
    for pos in range(at - 120, at + 60):
        for char in (b"<", b"/", b")", b"x", b"\0"):
            assert upload(client, base[:pos] + char + base[pos + 1 :]).status_code in (200, 400)
    assert "CONFIDENTIALJOB" not in caplog.text


def test_rejects_more_pages_than_it_reads(client, engines, monkeypatch):
    monkeypatch.setattr(cv, "MAX_PAGES", 2)
    assert upload(client, make_pdf("a", "b")).status_code == 200
    res = upload(client, make_pdf("a", "b", "c"))
    assert res.status_code == 400 and "2 páginas" in res.json()["error"]
    assert len(engines.prompts) == 1


def test_an_unexpected_engine_error_is_still_a_json_502(client, engines):
    engines.reply = OSError("spawn failed")
    res = upload(client, make_pdf("Ana"))
    assert res.status_code == 502 and res.json()["error"]
    assert engines.users == ["acquire", "release"]


def test_rejects_a_file_over_the_limit(client, engines, monkeypatch):
    monkeypatch.setattr(cv, "MAX_PDF_BYTES", 100)
    assert upload(client, make_pdf("Ana")).status_code == 413
    assert engines.prompts == []


def test_engine_failure_is_reported_and_releases_the_engine(client, engines):
    engines.reply = TranslationError("quota")
    res = upload(client, make_pdf("Ana"))
    assert res.status_code == 502 and "quota" in res.json()["error"]
    assert engines.users == ["acquire", "release"]


def test_an_empty_reply_is_an_error(client, engines):
    engines.reply = ""
    assert upload(client, make_pdf("Ana")).status_code == 502


def test_clean_profile_drops_fences_and_respects_the_profile_limit():
    assert cv.clean_profile("```text\nAna\nPython\n```") == "Ana\nPython"
    assert len(cv.clean_profile("x" * 30_000)) == cv.MAX_PROFILE_CHARS


def test_long_cv_text_is_capped(monkeypatch):
    monkeypatch.setattr(cv, "MAX_TEXT_CHARS", 10)
    assert len(cv.extract_pdf_text(make_pdf("Ana Perez - Python developer"))) == 10

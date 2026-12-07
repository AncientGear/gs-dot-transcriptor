"""A stand-in for the Node sign-in helper (auth-helper/src/cli.js) used by the tests.

Speaks the same JSONL protocol: commands on stdin (``list``, ``login``,
``answer``, ``logout``, ``cancel``), events on stdout (``providers``,
``auth_url``, ``device_code``, ``prompt``, ``progress``, ``done``).

Behaviour is chosen by provider id so each test can drive one path:

* ``fake-oauth`` + ``oauth`` -> auth_url, then a text prompt, then done ok;
* ``fake-secret`` + ``api_key`` -> a secret prompt, then progress with the
  answer *length* (never the answer), then done ok;
* ``fake-hang`` -> progress and then nothing, to exercise cancel and timeout;
* ``anthropic`` + ``oauth`` -> refused, like the real helper;
* anything else -> done with an error.

``GS_DOT_FAKE_AUTH_PIDFILE`` (optional) records this process' pid so a test can
prove the daemon killed it.
"""

import json
import os
import sys
import time

SEEN = []  # commands received, for providers that report them
PENDING = {}


def emit(record):
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


def done(ok, error=None):
    record = {"type": "done", "ok": ok}
    if error:
        record["error"] = error
    emit(record)


PROVIDERS = [
    {"id": "fake-oauth", "name": "Fake OAuth", "methods": ["oauth", "api_key"], "connected": False},
    {
        "id": "fake-secret",
        "name": "Fake API key",
        "methods": ["api_key"],
        "connected": True,
        "source": "stored",
        "type": "api_key",
    },
    {"id": "anthropic", "name": "Anthropic", "methods": ["api_key"], "connected": False,
     "unsupported": {"oauth": "Usá una API key de Anthropic"}},
    {"id": "fake-hang", "name": "Fake slow", "methods": ["oauth"], "connected": False},
]


def handle_list():
    emit({"type": "providers", "providers": PROVIDERS})
    done(True)


def handle_login(cmd):
    provider, method = cmd.get("providerId"), cmd.get("method")
    known = {item["id"]: item for item in PROVIDERS}
    if provider not in known:
        return done(False, f"proveedor desconocido: {provider}")
    if method not in known[provider]["methods"]:
        unsupported = known[provider].get("unsupported", {}).get(method)
        return done(False, unsupported or f"{provider} no ofrece {method}")
    if provider == "fake-hang":
        emit({"type": "progress", "message": "esperando para siempre"})
        return None  # never answers: the daemon must cancel or time out
    if provider == "fake-oauth":
        emit({"type": "auth_url", "url": "https://example.test/auth", "instructions": "Pegá el código"})
        PENDING[1] = "text"
        emit({"type": "prompt", "id": 1, "message": "Código de verificación", "secret": False, "input": "text"})
        return None
    PENDING[7] = "secret"
    emit({"type": "prompt", "id": 7, "message": "API key de Fake", "secret": True, "input": "text"})
    return None


def handle_answer(cmd):
    prompt_id = cmd.get("id")
    value = cmd.get("value")
    if prompt_id not in PENDING:
        return done(False, f"no hay un pedido pendiente con id {prompt_id}")
    PENDING.pop(prompt_id)
    if prompt_id == 1:
        if not isinstance(value, str) or not value.strip():
            return done(False, "respuesta vacía")
        emit({"type": "progress", "message": "verificando el código"})
        return done(True)
    emit({"type": "progress", "message": f"respuesta recibida ({len(value or '')} caracteres)"})
    return done(True)


def main():
    pidfile = os.environ.get("GS_DOT_FAKE_AUTH_PIDFILE", "")
    if pidfile:
        with open(pidfile, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            cmd = json.loads(raw)
        except json.JSONDecodeError:
            done(False, "comando inválido")
            continue
        SEEN.append(cmd)
        kind = cmd.get("cmd")
        if kind == "list":
            handle_list()
        elif kind == "login":
            handle_login(cmd)
        elif kind == "answer":
            handle_answer(cmd)
        elif kind == "logout":
            emit({"type": "progress", "message": f"sesión cerrada para {cmd.get('providerId')}"})
            done(True)
        elif kind == "cancel":
            done(False, "cancelado")
            return 0
        else:
            done(False, f"comando desconocido: {kind}")
    time.sleep(0.05)  # stdin closed: exit quietly
    return 0


if __name__ == "__main__":
    sys.exit(main())

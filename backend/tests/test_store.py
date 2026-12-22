"""Persisted settings: private file, atomic write, corrupt files set aside, unknown keys rejected."""

import json
import stat

import pytest

from app.store import SettingsStore


def mode_of(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_round_trip_creates_a_private_file(tmp_path):
    path = tmp_path / "gs-dot" / "settings.json"
    store = SettingsStore(path)
    assert store.translator_model is None

    assert store.update({"translatorModel": "fake/beta"}) == {
        "translatorModel": "fake/beta",
        "assistModel": None,
        "profile": "",
        "answerLang": "es",
    }
    assert json.loads(path.read_text()) == {
        "translatorModel": "fake/beta",
        "assistModel": None,
        "profile": "",
        "answerLang": "es",
    }
    assert mode_of(path) == 0o600
    assert mode_of(path.parent) == 0o700
    assert SettingsStore(path).translator_model == "fake/beta"


def test_null_clears_the_saved_choice(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.update({"translatorModel": "fake/beta"})

    assert store.update({"translatorModel": None}) == {
        "translatorModel": None,
        "assistModel": None,
        "profile": "",
        "answerLang": "es",
    }
    assert SettingsStore(path).translator_model is None


def test_corrupt_file_is_set_aside(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json")
    store = SettingsStore(path)

    assert store.as_dict() == {
        "translatorModel": None,
        "assistModel": None,
        "profile": "",
        "answerLang": "es",
    }
    aside = list(tmp_path.glob("settings.json.corrupt-*"))
    assert len(aside) == 1 and aside[0].read_text() == "{not json"
    store.update({"translatorModel": "fake/alpha"})
    assert SettingsStore(path).translator_model == "fake/alpha"


def test_non_object_file_is_set_aside(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("[1, 2]")

    assert SettingsStore(path).as_dict() == {
        "translatorModel": None,
        "assistModel": None,
        "profile": "",
        "answerLang": "es",
    }
    assert list(tmp_path.glob("settings.json.corrupt-*"))


def test_unknown_key_is_rejected_and_the_file_is_unchanged(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.update({"translatorModel": "fake/alpha"})
    before = path.read_bytes()

    with pytest.raises(ValueError, match="unknown"):
        store.update({"translatorModel": "fake/beta", "nope": 1})

    assert path.read_bytes() == before
    assert store.translator_model == "fake/alpha"


def test_invalid_value_is_rejected_and_the_file_is_unchanged(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    before = path.read_bytes() if path.exists() else None

    with pytest.raises(ValueError, match="translatorModel"):
        store.update({"translatorModel": 42})

    assert store.translator_model is None
    assert (path.read_bytes() if path.exists() else None) == before


def test_config_dir_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("GS_DOT_CONFIG_DIR", str(tmp_path / "cfg"))
    assert SettingsStore().path == tmp_path / "cfg" / "settings.json"


def test_default_dir_follows_xdg_config_home(tmp_path, monkeypatch):
    monkeypatch.delenv("GS_DOT_CONFIG_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert SettingsStore().path == tmp_path / "gs-dot" / "settings.json"


def test_assist_model_round_trip_and_empty_means_follow_translation(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    assert store.assist_model is None

    assert store.update({"assistModel": "fake/beta"})["assistModel"] == "fake/beta"
    assert SettingsStore(path).assist_model == "fake/beta"

    # Empty and null both mean "same as translation".
    assert store.update({"assistModel": ""})["assistModel"] is None
    assert SettingsStore(path).assist_model is None
    store.update({"assistModel": "fake/beta"})
    assert store.update({"assistModel": None})["assistModel"] is None


def test_invalid_assist_model_is_rejected_and_nothing_stored(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.update({"assistModel": "fake/alpha"})
    before = path.read_bytes()

    with pytest.raises(ValueError, match="assistModel"):
        store.update({"assistModel": 42})

    assert path.read_bytes() == before
    assert store.assist_model == "fake/alpha"

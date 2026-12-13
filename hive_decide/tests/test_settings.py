"""Settings refuse a secret key too short to sign HS256 tokens safely."""

import runpy
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "settings.py"


def load_settings() -> dict[str, object]:
    # A fresh namespace, so the settings Django is already running with stay untouched.
    return runpy.run_path(str(SETTINGS_PATH))


def test_secret_key_under_32_bytes_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DJANGO_SECRET_KEY", "k" * 31)

    with pytest.raises(ImproperlyConfigured, match="32 bytes"):
        load_settings()


def test_secret_key_of_32_bytes_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DJANGO_SECRET_KEY", "k" * 32)

    assert load_settings()["SECRET_KEY"] == "k" * 32


def test_key_length_is_counted_in_bytes_not_characters(monkeypatch: pytest.MonkeyPatch) -> None:
    # 16 Cyrillic letters are 16 characters but 32 bytes in UTF-8.
    monkeypatch.setenv("DJANGO_SECRET_KEY", "я" * 16)

    assert load_settings()["SECRET_KEY"] == "я" * 16

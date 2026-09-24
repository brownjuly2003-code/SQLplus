"""S2b3 settings: SQLPLUS_SECRET_KEY format (D7) and SQLPLUS_PUBLIC_ORIGIN (D8).

A malformed key or origin names the variable and the expected form on
stderr, never the value; a valid key passes (docs/specs/operations.md).
"""

from __future__ import annotations

import pytest
from conftest import SENTINEL_SECRET_KEY

from sqlplus.config import (
    PUBLIC_ORIGIN_VAR,
    SECRET_KEY_VAR,
    SettingsError,
    load_settings,
    normalize_public_origin,
)

B64URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
VALID_KEY = SENTINEL_SECRET_KEY


def non_canonical(key: str) -> str:
    last = B64URL.index(key[-1])
    return key[:-1] + B64URL[last ^ 1]


MALFORMED_KEYS = {
    "short": "A" * 16,
    "one_short": "A" * 42,
    "one_long": "A" * 44,
    "padded": "A" * 43 + "=",
    "plus": "A" * 42 + "+",
    "slash": "A" * 42 + "/",
    "non_ascii": "A" * 21 + "é" + "A" * 21,
    "whitespace": " " + "A" * 42,
    "non_canonical_last_char": non_canonical(VALID_KEY),
}

MALFORMED_ORIGINS = {
    "no_scheme": "example.com",
    "wrong_scheme": "ftp://example.com",
    "userinfo": "https://user:pw@example.com",
    "path": "https://example.com/login",
    "query": "https://example.com/?q=1",
    "fragment": "https://example.com#reset",
    "port_too_large": "https://example.com:99999",
    "port_zero": "https://example.com:0",
    "no_host": "https://:8080",
    "space_in_host": "https://exa mple.com",
    "tab_in_host": "https://exa	mple.com",
    "empty_port": "https://example.com:",
    # urlsplit itself raises ValueError for these.
    "unclosed_ipv6": "https://[::1",
    "bad_ipv6": "https://[zz]",
    # Host rules: LDH DNS name, dotted-quad IPv4 or bracketed IPv6.
    "dots_only": "https://...",
    "hyphen_only": "https://-",
    "empty_label": "https://a..b",
    "leading_dot": "https://.example.com",
    "trailing_dot": "https://example.com.",
    "leading_hyphen_label": "https://-a.example.com",
    "trailing_hyphen_label": "https://a-.example.com",
    "underscore": "https://a_b.example.com",
    "label_64": "https://" + "a" * 64 + ".com",
    "name_254": "https://" + ".".join(["a" * 63] * 3 + ["a" * 62]),
    "numeric_last_label": "https://example.123",
    "bad_ipv4": "https://256.1.1.1",
    "short_ipv4": "https://127.1",
    "leading_zero_ipv4": "https://127.0.0.01",
    "bare_ipv6": "https://2001:db8::1",
    "ipv6_zone": "https://[fe80::1%25eth0]",
    "ipv6_zone_raw": "https://[fe80::1%eth0]",
    "ipvfuture": "https://[v1.fe]",
    "bracketed_ipv4": "https://[127.0.0.1]",
    "idn_unicode": "https://пример.рф",
    "non_digit_port": "https://example.com:8o",
    "negative_port": "https://example.com:-1",
}


@pytest.mark.parametrize("case", sorted(MALFORMED_KEYS))
def test_malformed_key_names_variable_without_value(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    value = MALFORMED_KEYS[case]
    monkeypatch.setenv("SQLPLUS_SECRET_KEY", value)
    with pytest.raises(SettingsError, match="SQLPLUS_SECRET_KEY"):
        load_settings()
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "SQLPLUS_SECRET_KEY" in captured.err
    assert "base64url" in captured.err
    assert captured.err.count("\n") == 1
    assert value not in text
    assert captured.out.strip() == ""


@pytest.mark.parametrize("case", sorted(MALFORMED_ORIGINS))
def test_malformed_origin_names_variable_without_value(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    value = MALFORMED_ORIGINS[case]
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", value)
    with pytest.raises(SettingsError, match="SQLPLUS_PUBLIC_ORIGIN"):
        load_settings()
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "SQLPLUS_PUBLIC_ORIGIN" in captured.err
    assert captured.err.count("\n") == 1
    assert value not in text
    assert "SQLPLUS_SECRET_KEY" not in captured.err
    assert captured.out.strip() == ""


def test_valid_key_passes_and_origin_is_optional(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FALSE-REJECT CONTROL: the conftest key (canonical 43 characters) loads.
    monkeypatch.delenv("SQLPLUS_PUBLIC_ORIGIN", raising=False)
    settings = load_settings()
    assert settings.secret_key.get_secret_value() == VALID_KEY
    assert settings.public_origin is None

    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", "")
    assert load_settings().public_origin is None


@pytest.mark.parametrize(
    ("value", "origin"),
    [
        ("https://testserver", "https://testserver"),
        ("http://localhost:8080", "http://localhost:8080"),
        ("https://Example.COM:8443/", "https://example.com:8443"),
        ("HTTPS://example.com", "https://example.com"),
        ("https://127.0.0.1", "https://127.0.0.1"),
        ("https://[2001:db8::1]:9443", "https://[2001:db8::1]:9443"),
        ("https://[2001:DB8:0:0:0:0:0:1]", "https://[2001:db8::1]"),
        ("http://[::1]:8080/", "http://[::1]:8080"),
        ("https://[::FFFF:192.0.2.1]", "https://[::ffff:192.0.2.1]"),
        # Default ports are dropped; a non-default one for the scheme stays.
        ("https://x:443", "https://x"),
        ("http://x:80", "http://x"),
        ("http://x:443", "http://x:443"),
        ("https://x:80", "https://x:80"),
        ("https://x:65535", "https://x:65535"),
        ("https://x:1", "https://x:1"),
        # IDN as punycode, LDH edge forms.
        ("https://xn--e1afmkfd.xn--p1ai", "https://xn--e1afmkfd.xn--p1ai"),
        ("https://a-b.c1.example", "https://a-b.c1.example"),
        ("https://1a.example", "https://1a.example"),
        ("https://" + "a" * 63 + ".com", "https://" + "a" * 63 + ".com"),
        (
            "https://" + ".".join(["a" * 63] * 3 + ["a" * 61]),
            "https://" + ".".join(["a" * 63] * 3 + ["a" * 61]),
        ),
        ("https://10.0.0.1:8443", "https://10.0.0.1:8443"),
    ],
)
def test_valid_origins_normalize(value: str, origin: str) -> None:
    assert normalize_public_origin(value) == origin


def test_public_origin_repr_hides_nothing_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SQLPLUS_PUBLIC_ORIGIN", "https://testserver")
    settings = load_settings()
    assert settings.public_origin == "https://testserver"
    assert SENTINEL_SECRET_KEY not in repr(settings)
    assert SENTINEL_SECRET_KEY not in str(settings)


def test_missing_key_still_names_variable_first(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("SQLPLUS_SECRET_KEY", raising=False)
    with pytest.raises(SettingsError, match=SECRET_KEY_VAR):
        load_settings()
    captured = capsys.readouterr()
    assert SECRET_KEY_VAR in captured.err
    assert VALID_KEY not in captured.out + captured.err


def test_malformed_key_checked_after_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Order unchanged from S2a1: the DSN is required first.
    monkeypatch.delenv("SQLPLUS_DATABASE_URL", raising=False)
    monkeypatch.setenv("SQLPLUS_SECRET_KEY", "A" * 42)
    with pytest.raises(SettingsError, match="SQLPLUS_DATABASE_URL"):
        load_settings()


def test_public_origin_variable_name_is_exported() -> None:
    assert PUBLIC_ORIGIN_VAR == "SQLPLUS_PUBLIC_ORIGIN"
    assert SECRET_KEY_VAR == "SQLPLUS_SECRET_KEY"

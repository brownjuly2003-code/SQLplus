"""Process settings from the environment. Values are never printed."""

from __future__ import annotations

import ipaddress
import math
import os
import re
import ssl
import sys
from urllib.parse import urlsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict
from pydantic import BaseModel, ConfigDict, SecretStr

from sqlplus.keys import MAX_KEY_VERSION, decode_master_key, parse_key_version

DATABASE_URL_VAR = "SQLPLUS_DATABASE_URL"
# S12-DISC-01: libpq quotes the token it cannot parse, a password included, so
# a malformed value is refused here by name only.
DATABASE_URL_FORM = (
    "must be a libpq connection string: a postgresql:// URI "
    "(percent-encode reserved characters) or key=value pairs"
)
SECRET_KEY_VAR = "SQLPLUS_SECRET_KEY"
SECRET_KEY_VERSION_VAR = "SQLPLUS_SECRET_KEY_VERSION"
DEFAULT_SECRET_KEY_VERSION = 1
PUBLIC_ORIGIN_VAR = "SQLPLUS_PUBLIC_ORIGIN"
READY_TIMEOUT_VAR = "SQLPLUS_READY_TIMEOUT_S"
DEFAULT_READY_TIMEOUT_S = 3.0
# S12-TARGET-01: the trust anchor of verified target connects; `system` is
# libpq's name for the trust store of its OpenSSL.
TARGET_SSLROOTCERT_VAR = "SQLPLUS_TARGET_SSLROOTCERT"
DEFAULT_TARGET_SSLROOTCERT = "system"
SSLROOTCERT_FORM = (
    'must be "system" or an absolute path to a readable PEM file of CA certificates'
)
# S14a: the web build `sqlplus serve` answers non-API paths from.
WEB_ROOT_VAR = "SQLPLUS_WEB_ROOT"
WEB_ROOT_FORM = "must be an absolute path to the web build directory with index.html"
# Decision D7: exactly 32 bytes as canonical unpadded base64url.
KEY_FORM = (
    "must be exactly 32 bytes as canonical unpadded base64url "
    '(43 characters, no "=" padding; generate with '
    'python -c "import secrets; print(secrets.token_urlsafe(32))")'
)
# Decision D10: the version of the active master key.
KEY_VERSION_FORM = (
    f"must be a positive decimal integer (1..{MAX_KEY_VERSION}) "
    "without sign, spaces, leading zeros or underscores"
)
# Decision D8: the public origin of reset links.
ORIGIN_FORM = (
    "must be an origin like https://host or https://host:port "
    "(host: an ASCII DNS name, IDN as punycode, an IPv4 address or a bracketed "
    "IPv6 address; no userinfo, path, query or fragment)"
)
# The authority without userinfo: a bracketed IPv6 literal or a name, then an
# optional decimal port.
_NETLOC_RE = re.compile(
    r"(?:\[(?P<v6>[^\[\]]*)\]|(?P<name>[^\[\]:]*))(?::(?P<port>[0-9]{1,5}))?"
)
_DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_DEFAULT_PORTS = {"http": 80, "https": 443}


class SettingsError(Exception):
    """Startup failure that names a variable and never includes a value."""

    def __init__(self, variable: str, message: str | None = None) -> None:
        self.variable = variable
        super().__init__(message or f"{variable} is missing or empty")


class Settings(BaseModel):
    """Runtime settings. `repr`/`str` never include the DSN password or the key."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    database_url: SecretStr
    secret_key: SecretStr
    # Decision D10: the key_version every local secret envelope carries.
    secret_key_version: int = DEFAULT_SECRET_KEY_VERSION
    # Decision D8: only commands that issue a reset link require it.
    public_origin: str | None = None
    ready_timeout_s: float = DEFAULT_READY_TIMEOUT_S
    target_sslrootcert: str = DEFAULT_TARGET_SSLROOTCERT
    # None: the process serves the API only.
    web_root: str | None = None

    def __repr__(self) -> str:
        return (
            "Settings(database_url=***, secret_key=***, "
            f"ready_timeout_s={self.ready_timeout_s})"
        )

    def __str__(self) -> str:
        return repr(self)


class DatabaseSettings(BaseModel):
    """What the maintenance commands read: the assist DSN and the ready timeout.

    A timer runs them while the api may be down for a setting they never
    use (a web root without index.html, a broken target CA, the master
    key), so those are not read at all (load_database_settings).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    database_url: SecretStr
    ready_timeout_s: float = DEFAULT_READY_TIMEOUT_S


def _require(variable: str) -> str:
    value = os.environ.get(variable)
    if value is None or value == "":
        message = f"{variable} is missing or empty"
        print(message, file=sys.stderr)
        raise SettingsError(variable)
    return value


def valid_conninfo(value: str) -> bool:
    """Whether libpq parses `value`. Its parse error quotes the bad token."""
    try:
        conninfo_to_dict(value)
    except (psycopg.Error, UnicodeError):
        return False
    return True


def _database_url() -> str:
    value = _require(DATABASE_URL_VAR)
    if not valid_conninfo(value):
        message = f"{DATABASE_URL_VAR} {DATABASE_URL_FORM}"
        print(message, file=sys.stderr)
        raise SettingsError(DATABASE_URL_VAR, message)
    return value


def _ready_timeout_s() -> float:
    raw = os.environ.get(READY_TIMEOUT_VAR)
    if raw is None or raw == "":
        return DEFAULT_READY_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value <= 0:
        message = f"{READY_TIMEOUT_VAR} must be a positive finite number of seconds"
        print(message, file=sys.stderr)
        raise SettingsError(READY_TIMEOUT_VAR, message)
    return value


def _secret_key() -> str:
    value = _require(SECRET_KEY_VAR)
    # Decision D7: the format is checked here in load_settings, not in the
    # Settings model, so placeholder settings built directly (openapi_diff)
    # keep working.
    if decode_master_key(value) is None:
        message = f"{SECRET_KEY_VAR} {KEY_FORM}"
        print(message, file=sys.stderr)
        raise SettingsError(SECRET_KEY_VAR, message)
    return value


def _secret_key_version() -> int:
    raw = os.environ.get(SECRET_KEY_VERSION_VAR)
    if raw is None or raw == "":
        return DEFAULT_SECRET_KEY_VERSION
    version = parse_key_version(raw)
    if version is None:
        message = f"{SECRET_KEY_VERSION_VAR} {KEY_VERSION_FORM}"
        print(message, file=sys.stderr)
        raise SettingsError(SECRET_KEY_VERSION_VAR, message)
    return version


def normalize_public_origin(value: str) -> str:
    """The canonical origin of a valid `SQLPLUS_PUBLIC_ORIGIN` value.

    Scheme http/https, a host, an optional port 1..65535 and nothing else: no
    userinfo, no path except empty or `/`, no query, no fragment. The host is
    an LDH DNS name (IDN only as punycode), a dotted-quad IPv4 address or a
    bracketed IPv6 address without a zone id. The result is lower-case, IPv6
    is compressed in brackets and the scheme's default port is dropped. A
    violation raises SettingsError naming the variable, never the value.
    """
    # urlsplit silently drops tabs and newlines; refuse them and anything
    # non-ASCII up front. It also reports an empty query or fragment like an
    # absent one, so the separators themselves are refused.
    if (
        not value.isascii()
        or not value.isprintable()
        or any(char in value for char in " ?#")
    ):
        raise _origin_error()
    try:
        parts = urlsplit(value)
    except ValueError:
        raise _origin_error() from None
    match = _NETLOC_RE.fullmatch(parts.netloc)
    if (
        parts.scheme not in _DEFAULT_PORTS
        or match is None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise _origin_error()
    host = _origin_host(match["v6"], match["name"])
    port = None if match["port"] is None else int(match["port"])
    if host is None or port is not None and not 1 <= port <= 65535:
        raise _origin_error()
    if port is None or port == _DEFAULT_PORTS[parts.scheme]:
        return f"{parts.scheme}://{host}"
    return f"{parts.scheme}://{host}:{port}"


def _origin_host(v6: str | None, name: str | None) -> str | None:
    """The normalized host, or None when it is not an allowed form."""
    if v6 is not None:
        if "%" in v6:  # a zone id is local to one machine
            return None
        try:
            return f"[{ipaddress.IPv6Address(v6).compressed}]"
        except ValueError:
            return None
    name = (name or "").lower()
    try:
        return str(ipaddress.IPv4Address(name))
    except ValueError:
        pass
    labels = name.split(".")
    if (
        len(name) > 253
        or not all(_DNS_LABEL_RE.fullmatch(label) for label in labels)
        or labels[-1].isdigit()
    ):
        return None
    return name


def _origin_error() -> SettingsError:
    message = f"{PUBLIC_ORIGIN_VAR} {ORIGIN_FORM}"
    print(message, file=sys.stderr)
    return SettingsError(PUBLIC_ORIGIN_VAR, message)


def _public_origin() -> str | None:
    raw = os.environ.get(PUBLIC_ORIGIN_VAR)
    if raw is None or raw == "":
        # Required only where a reset link is issued, not at every startup.
        return None
    return normalize_public_origin(raw)


def _target_sslrootcert() -> str:
    raw = os.environ.get(TARGET_SSLROOTCERT_VAR)
    if raw is None or raw in ("", DEFAULT_TARGET_SSLROOTCERT):
        return DEFAULT_TARGET_SSLROOTCERT
    # libpq would resolve a relative path against the working directory of
    # each connect, and a file without a certificate fails every verified
    # target: both stop the start instead. Replacing the file later is a CA
    # rotation, read by the next physical connect.
    valid = os.path.isabs(raw)
    if valid:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            context.load_verify_locations(cafile=raw)
        except (OSError, ssl.SSLError, ValueError):
            valid = False
        # A file of CRLs only loads too, but anchors nothing.
        valid = valid and context.cert_store_stats()["x509"] > 0
    if not valid:
        message = f"{TARGET_SSLROOTCERT_VAR} {SSLROOTCERT_FORM}"
        print(message, file=sys.stderr)
        raise SettingsError(TARGET_SSLROOTCERT_VAR, message)
    return raw


def web_root_error() -> SettingsError:
    message = f"{WEB_ROOT_VAR} {WEB_ROOT_FORM}"
    print(message, file=sys.stderr)
    return SettingsError(WEB_ROOT_VAR, message)


def _web_root() -> str | None:
    raw = os.environ.get(WEB_ROOT_VAR)
    if raw is None or raw == "":
        return None
    # A relative path would follow the working directory of the service.
    if not (os.path.isabs(raw) and os.path.isfile(os.path.join(raw, "index.html"))):
        raise web_root_error()
    return raw


def load_settings() -> Settings:
    """Read required env vars. A missing, empty or malformed one is named on stderr."""
    database_url = _database_url()
    return Settings(
        database_url=SecretStr(database_url),
        secret_key=SecretStr(_secret_key()),
        secret_key_version=_secret_key_version(),
        public_origin=_public_origin(),
        ready_timeout_s=_ready_timeout_s(),
        target_sslrootcert=_target_sslrootcert(),
        web_root=_web_root(),
    )


def load_database_settings() -> DatabaseSettings:
    """`SQLPLUS_DATABASE_URL` and `SQLPLUS_READY_TIMEOUT_S`, checked as above."""
    database_url = _database_url()
    return DatabaseSettings(
        database_url=SecretStr(database_url),
        ready_timeout_s=_ready_timeout_s(),
    )

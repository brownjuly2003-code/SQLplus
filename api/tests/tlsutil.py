"""Test-only X.509 issuance and a PostgreSQL wire double for TLS (S12-TARGET-01).

Certificates are built here, DER by hand over ECDSA P-256 keys from
pycryptodomex, so the suite needs no openssl binary and the repository holds
no key material. The double speaks just enough of the protocol to show what
a target connect hands to whoever answers: TLS when the client asks for it,
then one authentication request (S12-TARGET-05: SCRAM by default), whose
answer it records before it refuses the login.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import secrets
import socket
import ssl
import struct
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from Cryptodome.Hash import SHA256
from Cryptodome.PublicKey import ECC
from Cryptodome.Signature import DSS

_ECDSA_SHA256 = "1.2.840.10045.4.3.2"
_SERVER_AUTH = "1.3.6.1.5.5.7.3.1"
_CLIENT_AUTH = "1.3.6.1.5.5.7.3.2"


def _length(size: int) -> bytes:
    if size < 0x80:
        return bytes([size])
    raw = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _length(len(content)) + content


def _seq(*items: bytes) -> bytes:
    return _tlv(0x30, b"".join(items))


def _int(value: int) -> bytes:
    # One spare bit keeps a positive value positive in two's complement.
    return _tlv(0x02, value.to_bytes(value.bit_length() // 8 + 1, "big"))


def _oid(dotted: str) -> bytes:
    arcs = [int(arc) for arc in dotted.split(".")]
    body = bytearray([40 * arcs[0] + arcs[1]])
    for arc in arcs[2:]:
        chunk = [arc & 0x7F]
        arc >>= 7
        while arc:
            chunk.append(0x80 | (arc & 0x7F))
            arc >>= 7
        body.extend(reversed(chunk))
    return _tlv(0x06, bytes(body))


def _name(common_name: str) -> bytes:
    attribute = _seq(_oid("2.5.4.3"), _tlv(0x0C, common_name.encode("utf-8")))
    return _seq(_tlv(0x31, attribute))


def _extension(oid: str, value: bytes, *, critical: bool = False) -> bytes:
    flag = _tlv(0x01, b"\xff") if critical else b""
    return _seq(_oid(oid), flag, _tlv(0x04, value))


def _utc_time(moment: datetime) -> bytes:
    return _tlv(0x17, moment.strftime("%y%m%d%H%M%SZ").encode("ascii"))


def _pem(label: str, der: bytes) -> str:
    body = base64.b64encode(der).decode("ascii")
    lines = [body[start : start + 64] for start in range(0, len(body), 64)]
    return (
        f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"
    )


@dataclass(frozen=True)
class Certificate:
    """One issued certificate with its private key."""

    name: str
    der: bytes
    key: ECC.EccKey
    key_id: bytes

    def write(self, directory: Path, stem: str) -> tuple[Path, Path]:
        """Write `<stem>.crt` and a 0600 `<stem>.key` (libpq refuses wider)."""
        cert_path = directory / f"{stem}.crt"
        key_path = directory / f"{stem}.key"
        cert_path.write_bytes(_pem("CERTIFICATE", self.der).encode("ascii"))
        key_path.write_bytes(self.key.export_key(format="PEM").encode("ascii"))
        key_path.chmod(0o600)
        return cert_path, key_path


def issue(
    common_name: str,
    *,
    issuer: Certificate | None = None,
    authority: bool = False,
    dns: tuple[str, ...] = (),
    ips: tuple[str, ...] = (),
    client: bool = False,
) -> Certificate:
    """An X.509 v3 certificate valid from yesterday to tomorrow.

    `issuer=None` signs with the certificate's own key: a root authority, or
    with `authority=False` a self-signed server like a man in the middle has.
    """
    key = ECC.generate(curve="P-256")
    spki = key.public_key().export_key(format="DER")
    key_id = hashlib.sha256(spki).digest()[:20]
    signer = issuer.key if issuer is not None else key
    issuer_der_name = _name(issuer.name if issuer is not None else common_name)
    issuer_key_id = issuer.key_id if issuer is not None else key_id
    now = datetime.now(UTC)
    validity = _seq(
        _utc_time(now - timedelta(days=1)), _utc_time(now + timedelta(days=1))
    )
    extensions = [
        _extension("2.5.29.14", _tlv(0x04, key_id)),
        _extension("2.5.29.35", _seq(_tlv(0x80, issuer_key_id))),
    ]
    if authority:
        extensions += [
            _extension("2.5.29.19", _seq(_tlv(0x01, b"\xff")), critical=True),
            # keyCertSign and cRLSign: bits 5 and 6, one unused bit.
            _extension("2.5.29.15", _tlv(0x03, b"\x01\x06"), critical=True),
        ]
    else:
        names = [_tlv(0x82, name.encode("ascii")) for name in dns]
        names += [_tlv(0x87, ipaddress.ip_address(ip).packed) for ip in ips]
        extensions += [
            _extension("2.5.29.19", _seq(), critical=True),
            # digitalSignature: bit 0, seven unused bits.
            _extension("2.5.29.15", _tlv(0x03, b"\x07\x80"), critical=True),
            _extension(
                "2.5.29.37", _seq(_oid(_CLIENT_AUTH if client else _SERVER_AUTH))
            ),
        ]
        if names:
            extensions.append(_extension("2.5.29.17", _seq(*names)))
    algorithm = _seq(_oid(_ECDSA_SHA256))
    tbs = _seq(
        _tlv(0xA0, _int(2)),
        _int(secrets.randbits(63) | 1),
        algorithm,
        issuer_der_name,
        validity,
        _name(common_name),
        spki,
        _tlv(0xA3, _seq(*extensions)),
    )
    signature = DSS.new(signer, "deterministic-rfc6979", encoding="der").sign(
        SHA256.new(tbs)
    )
    der = _seq(tbs, algorithm, _tlv(0x03, b"\x00" + signature))
    return Certificate(name=common_name, der=der, key=key, key_id=key_id)


def empty_crl_pem(issuer: Certificate) -> str:
    """An empty v1 CRL of `issuer`: a PEM file that loads but anchors nothing."""
    algorithm = _seq(_oid(_ECDSA_SHA256))
    now = datetime.now(UTC)
    tbs = _seq(
        algorithm,
        _name(issuer.name),
        _utc_time(now - timedelta(days=1)),
        _utc_time(now + timedelta(days=1)),
    )
    signature = DSS.new(issuer.key, "deterministic-rfc6979", encoding="der").sign(
        SHA256.new(tbs)
    )
    return _pem("X509 CRL", _seq(tbs, algorithm, _tlv(0x03, b"\x00" + signature)))


SSL_REQUEST = 80877103
GSSENC_REQUEST = 80877104
# The authentication the double asks for (S12-TARGET-05). `trust` is
# AuthenticationOk without any exchange: what trust and peer look like.
Auth = Literal["scram", "cleartext", "md5", "trust"]


@dataclass
class Attempt:
    """What one accepted connection delivered to the double."""

    tls: bool = False
    handshake_error: str | None = None
    client_certificate: bool = False
    startup: dict[str, str] = field(default_factory=dict)
    # A cleartext or md5 PasswordMessage, the SASL mechanism the client
    # started, and whether it went on as a session after AuthenticationOk.
    password: str | None = None
    mechanism: str | None = None
    admitted: bool = False


def _read(stream: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = stream.recv(size - len(data))
        if not chunk:
            raise ConnectionError("peer closed the connection")
        data.extend(chunk)
    return bytes(data)


def _message(kind: bytes, body: bytes) -> bytes:
    return kind + struct.pack("!I", len(body) + 4) + body


def _refusal() -> bytes:
    return _message(
        b"E", b"SFATAL\0VFATAL\0C28P01\0Mthe double refuses every login\0\0"
    )


# After AuthenticationOk: what libpq needs to call the connection ready.
_READY = (
    b"".join(
        _message(b"S", f"{name}\0{value}\0".encode())
        for name, value in (
            ("server_version", "16.0"),
            ("server_encoding", "UTF8"),
            ("client_encoding", "UTF8"),
            ("DateStyle", "ISO, MDY"),
            ("integer_datetimes", "on"),
            ("standard_conforming_strings", "on"),
        )
    )
    + _message(b"K", struct.pack("!II", 1, 2))
    + _message(b"Z", b"I")
)


class PgDouble:
    """A PostgreSQL server double on 127.0.0.1 that never lets anyone in.

    With `cert`/`key` it accepts SSLRequest and completes TLS when the client
    does; with `client_ca` it also asks for a client certificate. Every
    connection becomes one `Attempt`; a recorded password is what a man in
    the middle would have learned from that connect, a recorded mechanism
    shows the client got past TLS to a SCRAM login.
    """

    def __init__(
        self,
        *,
        cert: Path | None = None,
        key: Path | None = None,
        client_ca: Path | None = None,
        auth: Auth = "scram",
    ) -> None:
        self._auth = auth
        self._context: ssl.SSLContext | None = None
        if cert is not None:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            if client_ca is not None:
                context.load_verify_locations(client_ca)
                context.verify_mode = ssl.CERT_OPTIONAL
            self._context = context
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._listener.settimeout(0.2)
        self.port: int = self._listener.getsockname()[1]
        self.attempts: list[Attempt] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> PgDouble:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=15)
        self._listener.close()

    @property
    def passwords(self) -> list[str]:
        return [a.password for a in self.attempts if a.password is not None]

    @property
    def mechanisms(self) -> list[str]:
        return [a.mechanism for a in self.attempts if a.mechanism is not None]

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            attempt = Attempt()
            self.attempts.append(attempt)
            try:
                conn.settimeout(5)
                self._handle(conn, attempt)
            except (OSError, ValueError, struct.error):
                pass
            finally:
                conn.close()

    def _handle(self, conn: socket.socket, attempt: Attempt) -> None:
        stream: socket.socket = conn
        length, code = struct.unpack("!II", _read(stream, 8))
        if code == GSSENC_REQUEST:
            stream.sendall(b"N")
            length, code = struct.unpack("!II", _read(stream, 8))
        if code == SSL_REQUEST:
            if self._context is None:
                stream.sendall(b"N")
            else:
                stream.sendall(b"S")
                attempt.tls = True
                try:
                    stream = self._context.wrap_socket(conn, server_side=True)
                except (ssl.SSLError, OSError) as error:
                    attempt.handshake_error = type(error).__name__
                    return
                attempt.client_certificate = (
                    stream.getpeercert(binary_form=True) is not None
                )
            length, code = struct.unpack("!II", _read(stream, 8))
        # StartupMessage: the length counts itself and the protocol version.
        values = _read(stream, length - 8).split(b"\0")
        attempt.startup = {
            name.decode(): value.decode()
            for name, value in zip(values[0::2], values[1::2], strict=False)
            if name
        }
        if self._auth == "trust":
            stream.sendall(_message(b"R", struct.pack("!I", 0)) + _READY)
            # A client that sends anything now took the session as its own.
            _read(stream, 1)
            attempt.admitted = True
        elif self._auth == "scram":
            stream.sendall(_message(b"R", struct.pack("!I", 10) + b"SCRAM-SHA-256\0\0"))
            if _read(stream, 1) == b"p":
                (size,) = struct.unpack("!I", _read(stream, 4))
                mechanism = _read(stream, size - 4).split(b"\0", 1)[0]
                attempt.mechanism = mechanism.decode()
        else:
            # AuthenticationCleartextPassword, or MD5Password with its salt.
            request = (
                struct.pack("!I", 3)
                if self._auth == "cleartext"
                else struct.pack("!I", 5) + secrets.token_bytes(4)
            )
            stream.sendall(_message(b"R", request))
            if _read(stream, 1) == b"p":
                (size,) = struct.unpack("!I", _read(stream, 4))
                attempt.password = _read(stream, size - 4).rstrip(b"\0").decode()
        stream.sendall(_refusal())

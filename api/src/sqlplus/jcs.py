"""RFC 8785 JSON Canonicalization Scheme shared by seal and execution hashes."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence


class JCSRejected(ValueError):
    """A value outside the RFC 8785 JSON/IEEE-754 value model."""


def canonicalize(value: object) -> str:
    """Return RFC 8785 JCS JSON for a complete in-memory JSON value."""
    return _encode(value)


def sha256_hex(value: object) -> str:
    """Return the lowercase SHA-256 of an RFC 8785 UTF-8 serialization."""
    return hashlib.sha256(canonicalize(value).encode("utf-8")).hexdigest()


def _encode(value: object) -> str:
    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is str:
        return _encode_string(value)
    if type(value) is int or type(value) is float:
        return _encode_number(value)
    if isinstance(value, Mapping):
        return _encode_object(value)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return "[" + ",".join(_encode(item) for item in value) + "]"
    raise JCSRejected("value is not a JSON value")


def _encode_object(value: Mapping[object, object]) -> str:
    pairs: list[tuple[str, object]] = []
    for key, item in value.items():
        if type(key) is not str:
            raise JCSRejected("object key is not a string")
        _reject_surrogates(key)
        pairs.append((key, item))
    pairs.sort(key=lambda pair: pair[0].encode("utf-16-be"))
    return (
        "{"
        + ",".join(_encode_string(key) + ":" + _encode(item) for key, item in pairs)
        + "}"
    )


def _encode_string(value: str) -> str:
    _reject_surrogates(value)
    escaped: list[str] = ['"']
    short_escapes = {
        "\b": "\\b",
        "\t": "\\t",
        "\n": "\\n",
        "\f": "\\f",
        "\r": "\\r",
    }
    for character in value:
        if character == '"':
            escaped.append('\\"')
        elif character == "\\":
            escaped.append("\\\\")
        elif character in short_escapes:
            escaped.append(short_escapes[character])
        elif ord(character) <= 0x1F:
            escaped.append(f"\\u{ord(character):04x}")
        else:
            escaped.append(character)
    escaped.append('"')
    return "".join(escaped)


def _reject_surrogates(value: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise JCSRejected("string contains a lone surrogate")


def _encode_number(value: int | float) -> str:
    if type(value) is int:
        try:
            number = float(value)
        except OverflowError as exc:
            raise JCSRejected("integer is outside IEEE-754") from exc
        if not math.isfinite(number) or int(number) != value:
            raise JCSRejected("integer is not exactly representable by IEEE-754")
    else:
        number = value
        if not math.isfinite(number):
            raise JCSRejected("number is not finite")
    if number == 0:
        return "0"
    return _ecmascript_number_to_string(number)


def _ecmascript_number_to_string(number: float) -> str:
    """Format an IEEE-754 double with ES2015 Number.prototype.toString rules.

    Python's shortest round-trip representation uses the same significant digits,
    but switches to exponent notation at different boundaries and zero-pads the
    exponent.  RFC 8785 specifies the ES boundaries, so this function only
    normalizes that representation; it does not use Decimal rounding.
    """
    representation = repr(number)
    sign = ""
    if representation.startswith("-"):
        sign, representation = "-", representation[1:]
    if "e" in representation:
        mantissa, exponent_text = representation.split("e", 1)
        exponent = int(exponent_text)
    else:
        mantissa, exponent = representation, 0
    if "." in mantissa:
        integer, fraction = mantissa.split(".", 1)
        decimal_position = len(integer) + exponent
        digits = integer + fraction
    else:
        decimal_position = len(mantissa) + exponent
        digits = mantissa
    leading_zeroes = len(digits) - len(digits.lstrip("0"))
    digits = digits.lstrip("0")
    decimal_position -= leading_zeroes
    digits = digits.rstrip("0") or "0"
    if digits == "0":
        return "0"
    if 0 < decimal_position <= 21:
        if len(digits) <= decimal_position:
            return sign + digits + "0" * (decimal_position - len(digits))
        return sign + digits[:decimal_position] + "." + digits[decimal_position:]
    if -6 < decimal_position <= 0:
        return sign + "0." + "0" * (-decimal_position) + digits
    exponent = decimal_position - 1
    significand = digits[0]
    if len(digits) > 1:
        significand += "." + digits[1:]
    exponent_sign = "+" if exponent >= 0 else ""
    return f"{sign}{significand}e{exponent_sign}{exponent}"

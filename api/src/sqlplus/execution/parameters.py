"""Bounded, NFC-normalized report parameter adaptation for psycopg binds."""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from uuid import UUID

from sqlplus.jcs import JCSRejected, canonicalize, sha256_hex
from sqlplus.sqlcheck import CANONICAL_PARAMETER_TYPES

MAX_PARAMETERS = 100
MAX_PARAMETER_OBJECT_BYTES = 256 * 1024
MAX_ALLOWED_VALUES = 1_000
MAX_TEXT_BYTES = 64 * 1024
MAX_NUMERIC_CHARS = 256
RESERVED_PREFIX = "__sqlplus_"
_PARAMETER_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_BIGINT_RE = re.compile(r"^(?:0|-[1-9][0-9]*|[1-9][0-9]*)$")
_NUMERIC_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_TIMESTAMPTZ_RE = re.compile(
    r"^(?P<year>[0-9]{4})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})"
    r"[Tt](?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
    r"(?:\.(?P<fraction>[0-9]{1,6}))?(?P<offset>[Zz]|[+-][0-9]{2}:[0-9]{2})$"
)
_UI_TYPES = {
    "text": "text",
    "smallint": "number",
    "integer": "number",
    "bigint": "number",
    "numeric": "number",
    "boolean": "boolean",
    "date": "date",
    "timestamptz": "datetime",
    "uuid": "text",
}


@dataclass(frozen=True, slots=True)
class ParameterDetails:
    """Safe details for `invalid_parameter`; the rejected value is never retained."""

    name: str | None

    def as_dict(self) -> dict[str, str | None]:
        return {"name": self.name}


class InvalidParameter(ValueError):
    """A request or sealed parameter value violates the v1 wire contract."""

    error_class = "invalid_parameter"

    def __init__(self, name: str | None) -> None:
        super().__init__("invalid parameter")
        self.details = ParameterDetails(name)


@dataclass(frozen=True, slots=True)
class ParameterSpec:
    """Plain sealed `revision_parameter` data needed by the runtime adapter."""

    name: str
    pg_type: str
    ui_type: str
    required: bool = False
    default_value: object | None = None
    allowed_values: tuple[object, ...] | None = None


@dataclass(frozen=True, slots=True)
class PreparedParameters:
    """NFC effective wire values, their JCS hash, and psycopg-ready bindings."""

    normalized: dict[str, object]
    params_hash: str
    bound: dict[str, object]


@dataclass(frozen=True, slots=True)
class PreparedParameterHash:
    """Immutable effective wire object and hash, before type adaptation."""

    normalized: Mapping[str, object]
    params_hash: str


def prepare_parameter_hash(
    parameters: object, specifications: Sequence[ParameterSpec | Mapping[str, object]]
) -> PreparedParameterHash:
    """Bound and hash NFC effective inputs without adapting their sealed types."""
    specs = _coerce_specs(specifications)
    normalized = normalize_parameter_object(parameters)
    effective = _insert_defaults(normalized, specs)
    return PreparedParameterHash(MappingProxyType(effective), sha256_hex(effective))


def adapt_prepared(
    prepared: PreparedParameterHash,
    specifications: Sequence[ParameterSpec | Mapping[str, object]],
) -> dict[str, object]:
    """Adapt a previously bounded and hashed parameter object for psycopg binds."""
    if not isinstance(prepared, PreparedParameterHash):
        raise InvalidParameter(None)
    return _adapt_effective(prepared.normalized, _coerce_specs(specifications))


def prepare_parameters(
    parameters: object, specifications: Sequence[ParameterSpec | Mapping[str, object]]
) -> PreparedParameters:
    """Compatibility shortcut composing hash preparation and typed adaptation."""
    prepared = prepare_parameter_hash(parameters, specifications)
    return PreparedParameters(
        dict(prepared.normalized),
        prepared.params_hash,
        adapt_prepared(prepared, specifications),
    )


def adapt_parameters(
    parameters: object, specifications: Sequence[ParameterSpec | Mapping[str, object]]
) -> dict[str, object]:
    """Adapt strict request wire values into the Python values bound by psycopg."""
    return adapt_prepared(
        prepare_parameter_hash(parameters, specifications), specifications
    )


def normalize_parameter_object(parameters: object) -> dict[str, object]:
    """NFC and bound a raw JSON parameter object before JCS hashing."""
    if not isinstance(parameters, Mapping):
        raise InvalidParameter(None)
    normalized: dict[str, object] = {}
    invalid_names: list[str] = []
    for raw_name, raw_value in parameters.items():
        if type(raw_name) is not str:
            raise InvalidParameter(None)
        name = unicodedata.normalize("NFC", raw_name)
        if name in normalized:
            invalid_names.append(name)
            continue
        try:
            normalized[name] = _normalize_scalar(raw_value, name)
        except InvalidParameter:
            invalid_names.append(name)
    if invalid_names:
        raise InvalidParameter(min(invalid_names))
    if len(normalized) > MAX_PARAMETERS:
        raise InvalidParameter(sorted(normalized)[MAX_PARAMETERS])
    try:
        serialized = canonicalize(normalized).encode("utf-8")
    except JCSRejected as exc:
        raise InvalidParameter(None) from exc
    if len(serialized) > MAX_PARAMETER_OBJECT_BYTES:
        raise InvalidParameter(None)
    return normalized


def _normalize_scalar(value: object, name: str) -> object:
    if value is None or type(value) is bool:
        return value
    if type(value) is str:
        normalized = unicodedata.normalize("NFC", value)
        if any(0xD800 <= ord(character) <= 0xDFFF for character in normalized):
            raise InvalidParameter(name)
        return normalized
    if type(value) is float:
        if not math.isfinite(value):
            raise InvalidParameter(name)
        return value
    if type(value) is int:
        try:
            exact = int(float(value)) == value
        except OverflowError:
            exact = False
        if not exact:
            raise InvalidParameter(name)
        return value
    raise InvalidParameter(name)


def _coerce_specs(
    specifications: Sequence[ParameterSpec | Mapping[str, object]],
) -> list[ParameterSpec]:
    specs: list[ParameterSpec] = []
    for value in specifications:
        if isinstance(value, ParameterSpec):
            spec = value
        elif isinstance(value, Mapping):
            allowed = value.get("allowed_values")
            if allowed is not None and (
                not isinstance(allowed, Sequence)
                or isinstance(allowed, (str, bytes, bytearray))
            ):
                raise InvalidParameter(_safe_name(value.get("name")))
            spec = ParameterSpec(
                name=_required_string(value, "name"),
                pg_type=_required_string(value, "pg_type"),
                ui_type=_required_string(value, "ui_type"),
                required=value.get("required", False),  # type: ignore[arg-type]
                default_value=value.get("default_value"),
                allowed_values=None if allowed is None else tuple(allowed),
            )
        else:
            raise InvalidParameter(None)
        _validate_spec(spec)
        normalized = _normalize_spec_values(spec)
        _validate_spec_values(normalized)
        specs.append(normalized)
    names = [spec.name for spec in specs]
    if len(names) > MAX_PARAMETERS:
        raise InvalidParameter(sorted(names)[MAX_PARAMETERS])
    if len(set(names)) != len(names):
        duplicates = sorted(name for name in set(names) if names.count(name) > 1)
        raise InvalidParameter(duplicates[0])
    return specs


def _required_string(value: Mapping[str, object], key: str) -> str:
    item = value.get(key)
    if type(item) is not str:
        raise InvalidParameter(_safe_name(value.get("name")))
    return item


def _safe_name(value: object) -> str | None:
    return value if type(value) is str else None


def _validate_spec(spec: ParameterSpec) -> None:
    if type(spec.name) is not str:
        raise InvalidParameter(None)
    if not _PARAMETER_NAME_RE.fullmatch(spec.name) or spec.name.startswith(
        RESERVED_PREFIX
    ):
        raise InvalidParameter(spec.name)
    if spec.pg_type not in CANONICAL_PARAMETER_TYPES:
        raise InvalidParameter(spec.name)
    if _UI_TYPES[spec.pg_type] != spec.ui_type:
        raise InvalidParameter(spec.name)
    if type(spec.required) is not bool:
        raise InvalidParameter(spec.name)
    if spec.allowed_values is not None and (
        not isinstance(spec.allowed_values, Sequence)
        or isinstance(spec.allowed_values, (str, bytes, bytearray))
    ):
        raise InvalidParameter(spec.name)


def _normalize_spec_values(spec: ParameterSpec) -> ParameterSpec:
    default = (
        None
        if spec.default_value is None
        else _normalize_scalar(spec.default_value, spec.name)
    )
    if spec.allowed_values is None:
        return ParameterSpec(
            spec.name, spec.pg_type, spec.ui_type, spec.required, default, None
        )
    allowed = tuple(
        _normalize_scalar(value, spec.name) for value in spec.allowed_values
    )
    if len(allowed) > MAX_ALLOWED_VALUES:
        raise InvalidParameter(spec.name)
    try:
        serialized = canonicalize(allowed).encode("utf-8")
    except JCSRejected as exc:
        raise InvalidParameter(spec.name) from exc
    if len(serialized) > MAX_PARAMETER_OBJECT_BYTES:
        raise InvalidParameter(spec.name)
    return ParameterSpec(
        spec.name, spec.pg_type, spec.ui_type, spec.required, default, allowed
    )


def _validate_spec_values(spec: ParameterSpec) -> None:
    if spec.default_value is not None:
        _adapt_value(spec, spec.default_value)
    if spec.allowed_values is not None:
        for value in spec.allowed_values:
            _adapt_value(spec, value)


def _insert_defaults(
    normalized: Mapping[str, object], specs: Sequence[ParameterSpec]
) -> dict[str, object]:
    effective = dict(normalized)
    for spec in specs:
        if spec.name not in effective and spec.default_value is not None:
            effective[spec.name] = _normalize_scalar(spec.default_value, spec.name)
    return effective


def _adapt_effective(
    effective: Mapping[str, object], specs: Sequence[ParameterSpec]
) -> dict[str, object]:
    by_name = {spec.name: spec for spec in specs}
    unknown = sorted(set(effective) - set(by_name))
    if unknown:
        raise InvalidParameter(unknown[0])
    missing = sorted(
        spec.name for spec in specs if spec.required and spec.name not in effective
    )
    if missing:
        raise InvalidParameter(missing[0])
    required_null = sorted(
        spec.name
        for spec in specs
        if spec.required and effective.get(spec.name) is None
    )
    if required_null:
        raise InvalidParameter(required_null[0])

    bound: dict[str, object] = {}
    type_failures: list[str] = []
    for spec in specs:
        if spec.name not in effective:
            bound[spec.name] = None
            continue
        raw_value = effective[spec.name]
        if raw_value is None:
            bound[spec.name] = None
            continue
        try:
            bound[spec.name] = _adapt_value(spec, raw_value)
        except InvalidParameter:
            type_failures.append(spec.name)
    if type_failures:
        raise InvalidParameter(min(type_failures))

    allowed_failures: list[str] = []
    for spec in specs:
        value = bound[spec.name]
        if value is None:
            continue
        if spec.allowed_values is not None:
            allowed = tuple(_adapt_value(spec, item) for item in spec.allowed_values)
            if value not in allowed:
                allowed_failures.append(spec.name)
    if allowed_failures:
        raise InvalidParameter(min(allowed_failures))
    return bound


def _adapt_value(spec: ParameterSpec, value: object) -> object:
    name = spec.name
    if spec.pg_type == "text":
        if type(value) is not str or len(value.encode("utf-8")) > MAX_TEXT_BYTES:
            raise InvalidParameter(name)
        return value
    if spec.pg_type == "smallint":
        if type(value) is not int or not -(2**15) <= value < 2**15:
            raise InvalidParameter(name)
        return value
    if spec.pg_type == "integer":
        if type(value) is not int or not -(2**31) <= value < 2**31:
            raise InvalidParameter(name)
        return value
    if spec.pg_type == "bigint":
        if type(value) is not str or not _BIGINT_RE.fullmatch(value):
            raise InvalidParameter(name)
        if len(value) - int(value.startswith("-")) > 19:
            raise InvalidParameter(name)
        integer = int(value)
        if not -(2**63) <= integer < 2**63:
            raise InvalidParameter(name)
        return integer
    if spec.pg_type == "numeric":
        if (
            type(value) is not str
            or len(value) > MAX_NUMERIC_CHARS
            or not _NUMERIC_RE.fullmatch(value)
        ):
            raise InvalidParameter(name)
        try:
            decimal = Decimal(value)
        except InvalidOperation as exc:
            raise InvalidParameter(name) from exc
        if not decimal.is_finite():
            raise InvalidParameter(name)
        return decimal
    if spec.pg_type == "boolean":
        if type(value) is not bool:
            raise InvalidParameter(name)
        return value
    if spec.pg_type == "date":
        if type(value) is not str or not _DATE_RE.fullmatch(value):
            raise InvalidParameter(name)
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise InvalidParameter(name) from exc
    if spec.pg_type == "timestamptz":
        if type(value) is not str:
            raise InvalidParameter(name)
        matched = _TIMESTAMPTZ_RE.fullmatch(value)
        if matched is None:
            raise InvalidParameter(name)
        year = int(matched["year"])
        month = int(matched["month"])
        day = int(matched["day"])
        hour = int(matched["hour"])
        minute = int(matched["minute"])
        second = int(matched["second"])
        if (
            not 1 <= year <= 9_999
            or not 1 <= month <= 12
            or not 0 <= hour <= 23
            or not 0 <= minute <= 59
            or not 0 <= second <= 59
            or not 1 <= day <= _days_in_month(year, month)
        ):
            raise InvalidParameter(name)
        offset_text = matched["offset"]
        if offset_text.lower() == "z":
            offset = timedelta()
        else:
            offset_hour = int(offset_text[1:3])
            offset_minute = int(offset_text[4:6])
            if not 0 <= offset_hour <= 23 or not 0 <= offset_minute <= 59:
                raise InvalidParameter(name)
            offset = timedelta(hours=offset_hour, minutes=offset_minute)
            if offset_text.startswith("-"):
                offset = -offset
        fraction = matched["fraction"]
        try:
            parsed = datetime(
                year,
                month,
                day,
                hour,
                minute,
                second,
                0 if fraction is None else int(fraction.ljust(6, "0")),
                tzinfo=timezone(offset),
            )
            return parsed.astimezone(UTC)
        except (OverflowError, ValueError):
            raise InvalidParameter(name) from None
    if spec.pg_type == "uuid":
        if type(value) is not str:
            raise InvalidParameter(name)
        try:
            parsed_uuid = UUID(value)
        except ValueError as exc:
            raise InvalidParameter(name) from exc
        if str(parsed_uuid) != value:
            raise InvalidParameter(name)
        return parsed_uuid
    raise InvalidParameter(name)


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        return 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28
    return 30 if month in {4, 6, 9, 11} else 31

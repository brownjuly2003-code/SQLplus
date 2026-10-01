"""Closed chart and column-format contract shared by draft, seal and import."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
)

Visualization = Literal["table", "chart"]
_NUMERIC = frozenset(
    {"smallint", "integer", "bigint", "numeric", "real", "double precision"}
)
_TEXT = frozenset({"text", "varchar", "uuid"})
_CATEGORY = _NUMERIC | _TEXT | {"boolean", "date", "timestamp", "timestamptz"}


class _PresentationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ChartConfig(_PresentationModel):
    type: Literal["bar", "line"]
    x: StrictStr = Field(min_length=1, max_length=128)
    y: StrictStr = Field(min_length=1, max_length=128)
    series: StrictStr | None = Field(min_length=1, max_length=128)
    stacked: StrictBool


class PlainFormat(_PresentationModel):
    kind: Literal["plain", "text", "date", "datetime", "boolean"]


class NumericFormat(_PresentationModel):
    kind: Literal["number", "percent"]
    decimals: StrictInt = Field(ge=0, le=6)


ColumnFormat = Annotated[PlainFormat | NumericFormat, Field(discriminator="kind")]
_FORMAT = TypeAdapter(ColumnFormat)


def validate_presentation(
    visualization: str,
    chart_config: Mapping[str, Any] | None,
    columns: Sequence[Mapping[str, Any]],
) -> None:
    if visualization not in {"table", "chart"} or (
        visualization == "chart" and chart_config is None
    ):
        raise ValueError("invalid visualization")
    for column in columns:
        value = column["format"]
        if value is None:
            continue
        format_value = _FORMAT.validate_python(value)
        allowed = {
            "text": _TEXT,
            "number": _NUMERIC,
            "percent": _NUMERIC,
            "date": {"date"},
            "datetime": {"timestamp", "timestamptz"},
            "boolean": {"boolean"},
        }
        if (
            format_value.kind != "plain"
            and column["pg_type"] not in allowed[format_value.kind]
        ):
            raise ValueError("incompatible column format")
    if chart_config is None:
        return
    config = ChartConfig.model_validate(chart_config)
    if config.stacked and config.series is None:
        raise ValueError("stacked chart requires series")
    by_name = {column["name"]: column for column in columns}
    for field, name in (("x", config.x), ("y", config.y), ("series", config.series)):
        if name is None:
            continue
        column = by_name.get(name)
        if (
            column is None
            or column["visible"] is not True
            or column["sensitivity"] != "none"
            or column["pg_type"] not in (_NUMERIC if field == "y" else _CATEGORY)
        ):
            raise ValueError("invalid chart column")

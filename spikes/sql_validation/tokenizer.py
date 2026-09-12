from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass

CANONICAL_PARAMETER_TYPES = frozenset(
    {
        "text",
        "smallint",
        "integer",
        "bigint",
        "numeric",
        "boolean",
        "date",
        "timestamptz",
        "uuid",
    }
)


@dataclass(frozen=True, slots=True)
class SourcePosition:
    byte: int
    line: int
    column: int


@dataclass(frozen=True, slots=True)
class RejectionDetail:
    error_class: str
    message: str
    position: SourcePosition | None
    parameter_name: str | None = None
    function_name: str | None = None

    def as_dict(self) -> dict[str, object]:
        position = (
            None
            if self.position is None
            else {
                "byte": self.position.byte,
                "line": self.position.line,
                "column": self.position.column,
            }
        )
        payload: dict[str, object] = {
            "error_class": self.error_class,
            "message": self.message,
            "position": position,
        }
        if self.parameter_name is not None:
            payload["parameter_name"] = self.parameter_name
        if self.function_name is not None:
            payload["function_name"] = self.function_name
        return payload


class SQLRejected(ValueError):
    def __init__(self, detail: RejectionDetail) -> None:
        super().__init__(detail.message)
        self.detail = detail


@dataclass(frozen=True, slots=True)
class Occurrence:
    name: str
    ordinal: int
    source_start: int
    source_end: int


@dataclass(frozen=True, slots=True)
class PositionRun:
    output_start: int
    output_end: int
    source_start: int
    source_end: int

    def source_offset(self, output_offset: int) -> int:
        output_size = self.output_end - self.output_start
        source_size = self.source_end - self.source_start
        if output_size == source_size:
            return self.source_start + output_offset - self.output_start
        return self.source_start


@dataclass(frozen=True, slots=True)
class PositionMap:
    runs: tuple[PositionRun, ...]
    output_length: int
    source_length: int
    removed_source_ranges: tuple[tuple[int, int], ...]

    def source_offset(self, output_offset: int) -> int:
        if not 0 <= output_offset < self.output_length:
            raise IndexError("output byte offset is outside the position map")
        starts = [run.output_start for run in self.runs]
        run_index = bisect_right(starts, output_offset) - 1
        if run_index < 0:
            raise IndexError("output byte offset has no source mapping")
        run = self.runs[run_index]
        if output_offset >= run.output_end:
            raise IndexError("output byte offset has no source mapping")
        return run.source_offset(output_offset)


@dataclass(frozen=True, slots=True)
class TokenizedSQL:
    sql_text: str
    bind_sql: str
    parse_sql: str
    ordered_names: tuple[str, ...]
    occurrences: tuple[Occurrence, ...]
    bind_position_map: PositionMap
    parse_position_map: PositionMap


class _MappedBuilder:
    def __init__(self) -> None:
        self.data = bytearray()
        self.source_offsets: list[int] = []

    def __len__(self) -> int:
        return len(self.data)

    def append_source(self, text: str, source_start: int) -> None:
        encoded = text.encode("utf-8")
        self.data.extend(encoded)
        self.source_offsets.extend(range(source_start, source_start + len(encoded)))

    def append_generated(self, text: str, source_offset: int) -> None:
        encoded = text.encode("utf-8")
        self.data.extend(encoded)
        self.source_offsets.extend([source_offset] * len(encoded))

    def truncate(self, length: int) -> None:
        del self.data[length:]
        del self.source_offsets[length:]

    def finish(
        self,
        source_length: int,
        removed_source_ranges: tuple[tuple[int, int], ...],
    ) -> tuple[str, PositionMap]:
        runs = _compress_offsets(self.source_offsets)
        position_map = PositionMap(
            runs=runs,
            output_length=len(self.data),
            source_length=source_length,
            removed_source_ranges=removed_source_ranges,
        )
        return self.data.decode("utf-8"), position_map


@dataclass(slots=True)
class _Group:
    opener: str
    slice_seen: bool = False


def _compress_offsets(offsets: list[int]) -> tuple[PositionRun, ...]:
    runs: list[PositionRun] = []
    index = 0
    while index < len(offsets):
        start = index
        source_start = offsets[index]
        if index + 1 < len(offsets) and offsets[index + 1] == source_start + 1:
            index += 1
            while index + 1 < len(offsets) and offsets[index + 1] == offsets[index] + 1:
                index += 1
            source_end = offsets[index] + 1
        else:
            index += 1
            while index < len(offsets) and offsets[index] == source_start:
                index += 1
            index -= 1
            source_end = source_start + 1
        runs.append(
            PositionRun(
                output_start=start,
                output_end=index + 1,
                source_start=source_start,
                source_end=source_end,
            )
        )
        index += 1
    return tuple(runs)


def _is_ascii_letter(character: str) -> bool:
    return "A" <= character <= "Z" or "a" <= character <= "z"


def _is_non_ascii(character: str) -> bool:
    return ord(character) > 127


def _is_identifier_start(character: str) -> bool:
    return character == "_" or _is_ascii_letter(character) or _is_non_ascii(character)


def _is_identifier_continue(character: str) -> bool:
    return (
        _is_identifier_start(character) or "0" <= character <= "9" or character == "$"
    )


def _is_parameter_start(character: str) -> bool:
    return character == "_" or _is_ascii_letter(character)


def _is_parameter_continue(character: str) -> bool:
    return _is_parameter_start(character) or "0" <= character <= "9"


def _position_from_char_index(
    sql_text: str,
    char_index: int,
    byte_offsets: list[int],
) -> SourcePosition:
    last_newline = sql_text.rfind("\n", 0, char_index)
    return SourcePosition(
        byte=byte_offsets[char_index],
        line=sql_text.count("\n", 0, char_index) + 1,
        column=char_index - last_newline,
    )


def source_position(sql_text: str, byte_offset: int) -> SourcePosition:
    byte_offsets = _validated_byte_offsets(sql_text)
    if not 0 <= byte_offset <= byte_offsets[-1]:
        raise IndexError("source byte offset is outside the SQL text")
    char_index = bisect_right(byte_offsets, byte_offset) - 1
    if char_index == len(sql_text):
        char_index = max(0, char_index - 1)
    return _position_from_char_index(sql_text, char_index, byte_offsets)


def _validated_byte_offsets(sql_text: str) -> list[int]:
    byte_offsets = [0]
    for char_index, character in enumerate(sql_text):
        if character == "\x00":
            raise SQLRejected(
                RejectionDetail(
                    error_class="sql_rejected",
                    message="nul_character_not_allowed",
                    position=_position_from_char_index(
                        sql_text, char_index, byte_offsets
                    ),
                )
            )
        if 0xD800 <= ord(character) <= 0xDFFF:
            raise SQLRejected(
                RejectionDetail(
                    error_class="sql_rejected",
                    message="unpaired_surrogate_not_allowed",
                    position=_position_from_char_index(
                        sql_text, char_index, byte_offsets
                    ),
                )
            )
        byte_offsets.append(byte_offsets[-1] + len(character.encode("utf-8")))
    return byte_offsets


def tokenize_sql(
    sql_text: str,
    parameter_types: Mapping[str, str],
) -> TokenizedSQL:
    byte_offsets = _validated_byte_offsets(sql_text)
    bind = _MappedBuilder()
    parse = _MappedBuilder()
    ordered_names: list[str] = []
    ordinals: dict[str, int] = {}
    occurrences: list[Occurrence] = []
    groups: list[_Group] = []
    length = len(sql_text)
    index = 0
    keep_bind = 0
    keep_parse = 0
    keep_source_end = 0
    terminal: tuple[int, int, int] | None = None

    def reject(
        message: str,
        char_index: int | None,
        *,
        parameter_name: str | None = None,
    ) -> None:
        position = (
            None
            if char_index is None
            else _position_from_char_index(sql_text, char_index, byte_offsets)
        )
        raise SQLRejected(
            RejectionDetail(
                error_class="sql_rejected",
                message=message,
                position=position,
                parameter_name=parameter_name,
            )
        )

    def emit_author(start: int, end: int) -> None:
        for char_index in range(start, end):
            character = sql_text[char_index]
            source_start = byte_offsets[char_index]
            parse.append_source(character, source_start)
            if character == "%":
                bind.append_generated("%%", source_start)
            else:
                bind.append_source(character, source_start)

    def ensure_statement_open() -> None:
        if terminal is not None:
            reject("multiple_statements_not_allowed", terminal[0])

    def mark_significant(source_end_char: int) -> None:
        nonlocal keep_bind, keep_parse, keep_source_end
        keep_bind = len(bind)
        keep_parse = len(parse)
        keep_source_end = byte_offsets[source_end_char]

    def scan_quoted(
        start: int,
        quote_index: int,
        quote: str,
        message: str,
        *,
        backslash_escapes: bool = False,
    ) -> int:
        cursor = quote_index + 1
        while cursor < length:
            character = sql_text[cursor]
            if backslash_escapes and character == "\\":
                cursor += 2
                continue
            if character == quote:
                if cursor + 1 < length and sql_text[cursor + 1] == quote:
                    cursor += 2
                    continue
                return cursor + 1
            cursor += 1
        reject(message, start)
        raise AssertionError("unreachable")

    def prefix_is_separate(prefix_start: int) -> bool:
        return prefix_start == 0 or not _is_identifier_continue(
            sql_text[prefix_start - 1]
        )

    while index < length:
        character = sql_text[index]

        if character.isspace():
            emit_author(index, index + 1)
            index += 1
            continue

        if sql_text.startswith("--", index):
            end = sql_text.find("\n", index + 2)
            end = length if end < 0 else end + 1
            emit_author(index, end)
            index = end
            continue

        if sql_text.startswith("/*", index):
            start = index
            depth = 1
            cursor = index + 2
            while cursor < length and depth:
                if sql_text.startswith("/*", cursor):
                    depth += 1
                    cursor += 2
                elif sql_text.startswith("*/", cursor):
                    depth -= 1
                    cursor += 2
                else:
                    cursor += 1
            if depth:
                reject("unterminated_block_comment", start)
            emit_author(start, cursor)
            index = cursor
            continue

        if (
            index + 1 < length
            and character in {"E", "e"}
            and sql_text[index + 1] == "'"
            and prefix_is_separate(index)
        ):
            ensure_statement_open()
            end = scan_quoted(
                index,
                index + 1,
                "'",
                "unterminated_escape_string",
                backslash_escapes=True,
            )
            emit_author(index, end)
            mark_significant(end)
            index = end
            continue

        if (
            index + 2 < length
            and character in {"U", "u"}
            and sql_text[index + 1] == "&"
            and sql_text[index + 2] in {"'", '"'}
            and prefix_is_separate(index)
        ):
            ensure_statement_open()
            quote = sql_text[index + 2]
            message = (
                "unterminated_unicode_string"
                if quote == "'"
                else "unterminated_quoted_identifier"
            )
            end = scan_quoted(index, index + 2, quote, message)
            emit_author(index, end)
            mark_significant(end)
            index = end
            continue

        if character == "'":
            ensure_statement_open()
            end = scan_quoted(
                index,
                index,
                "'",
                "unterminated_standard_string",
            )
            emit_author(index, end)
            mark_significant(end)
            index = end
            continue

        if character == '"':
            ensure_statement_open()
            end = scan_quoted(
                index,
                index,
                '"',
                "unterminated_quoted_identifier",
            )
            emit_author(index, end)
            mark_significant(end)
            index = end
            continue

        if character == "$":
            cursor = index + 1
            delimiter: str | None = None
            if cursor < length and sql_text[cursor] == "$":
                delimiter = "$$"
            elif cursor < length and _is_identifier_start(sql_text[cursor]):
                cursor += 1
                while cursor < length and (
                    _is_identifier_start(sql_text[cursor])
                    or "0" <= sql_text[cursor] <= "9"
                ):
                    cursor += 1
                if cursor < length and sql_text[cursor] == "$":
                    delimiter = sql_text[index : cursor + 1]
            if delimiter is not None:
                ensure_statement_open()
                close = sql_text.find(delimiter, index + len(delimiter))
                if close < 0:
                    reject("unterminated_dollar_quote", index)
                end = close + len(delimiter)
                emit_author(index, end)
                mark_significant(end)
                index = end
                continue
            if index + 1 < length and "0" <= sql_text[index + 1] <= "9":
                reject("native_placeholder_reserved", index)

        if _is_identifier_start(character):
            ensure_statement_open()
            end = index + 1
            while end < length and _is_identifier_continue(sql_text[end]):
                end += 1
            emit_author(index, end)
            mark_significant(end)
            index = end
            continue

        if sql_text.startswith("::", index):
            ensure_statement_open()
            emit_author(index, index + 2)
            mark_significant(index + 2)
            index += 2
            continue

        if character == ":":
            direct_slice = (
                bool(groups) and groups[-1].opener == "[" and not groups[-1].slice_seen
            )
            if direct_slice:
                ensure_statement_open()
                groups[-1].slice_seen = True
                emit_author(index, index + 1)
                mark_significant(index + 1)
                index += 1
                continue
            if index + 1 < length and _is_parameter_start(sql_text[index + 1]):
                if index > 0 and _is_identifier_continue(sql_text[index - 1]):
                    reject("parameter_left_boundary_required", index)
                ensure_statement_open()
                end = index + 2
                while end < length and _is_parameter_continue(sql_text[end]):
                    end += 1
                name = sql_text[index + 1 : end]
                if len(name) > 128:
                    reject("parameter_name_too_long", index, parameter_name=name)
                if name not in parameter_types:
                    reject(
                        "parameter_metadata_missing",
                        index,
                        parameter_name=name,
                    )
                pg_type = parameter_types[name]
                if pg_type not in CANONICAL_PARAMETER_TYPES:
                    reject(
                        "parameter_type_not_allowed",
                        index,
                        parameter_name=name,
                    )
                ordinal = ordinals.get(name)
                if ordinal is None:
                    ordinal = len(ordered_names) + 1
                    ordinals[name] = ordinal
                    ordered_names.append(name)
                source_start = byte_offsets[index]
                occurrences.append(
                    Occurrence(
                        name=name,
                        ordinal=ordinal,
                        source_start=source_start,
                        source_end=byte_offsets[end],
                    )
                )
                bind.append_generated(
                    f"CAST(%({name})s AS {pg_type})",
                    source_start,
                )
                parse.append_generated(
                    f"CAST(${ordinal} AS {pg_type})",
                    source_start,
                )
                mark_significant(end)
                index = end
                continue

        if character == ";" and not groups:
            if terminal is not None:
                reject("multiple_statements_not_allowed", terminal[0])
            terminal = (index, len(bind), len(parse))
            emit_author(index, index + 1)
            index += 1
            continue

        ensure_statement_open()
        emit_author(index, index + 1)
        if character in {"(", "["}:
            groups.append(_Group(character))
        elif (
            character == ")"
            and groups
            and groups[-1].opener == "("
            or character == "]"
            and groups
            and groups[-1].opener == "["
        ):
            groups.pop()
        mark_significant(index + 1)
        index += 1

    unused_names = sorted(set(parameter_types) - set(ordered_names))
    if unused_names:
        reject(
            "parameter_metadata_unused",
            None,
            parameter_name=unused_names[0],
        )

    if terminal is not None:
        statement_source_end = byte_offsets[terminal[0]]
        bind.truncate(terminal[1])
        parse.truncate(terminal[2])
    else:
        statement_source_end = keep_source_end
        bind.truncate(keep_bind)
        parse.truncate(keep_parse)

    source_length = byte_offsets[-1]
    removed = (
        ((statement_source_end, source_length),)
        if statement_source_end < source_length
        else ()
    )
    bind_sql, bind_map = bind.finish(source_length, removed)
    parse_sql, parse_map = parse.finish(source_length, removed)
    return TokenizedSQL(
        sql_text=sql_text,
        bind_sql=bind_sql,
        parse_sql=parse_sql,
        ordered_names=tuple(ordered_names),
        occurrences=tuple(occurrences),
        bind_position_map=bind_map,
        parse_position_map=parse_map,
    )

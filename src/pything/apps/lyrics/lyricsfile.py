"""Safe parser for the Lyricsfile 1.0 Draft YAML format."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

import yaml

MAX_LYRICSFILE_BYTES = 512 * 1024
MAX_YAML_DEPTH = 16
MAX_YAML_ALIASES = 32
MAX_YAML_NODES = 50_000

LyricsKind = Literal["instrumental", "plain", "line_synced", "word_synced"]

_YAML_12_BOOL_RE = re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$")


class LyricsfileError(ValueError):
    """Raised when a Lyricsfile document is unsafe or structurally invalid."""


@dataclass
class ParsedLyricsfile:
    """Normalized result of parsing a Lyricsfile 1.0 document."""

    kind: LyricsKind
    lines: list[dict[str, Any]] = field(default_factory=list)
    plain: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class _SafeLyricsfileLoader(yaml.SafeLoader):
    """Safe YAML loader enforcing Lyricsfile 1.0 constraints."""

    # Copy implicit resolvers so yaml.SafeLoader is never mutated globally.
    yaml_implicit_resolvers: ClassVar[dict[str | None, list[tuple[str, re.Pattern[str]]]]] = {
        key: [
            (tag, regexp)
            for tag, regexp in resolvers
            if tag != "tag:yaml.org,2002:bool"
        ]
        for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self._depth = 0
        self._alias_count = 0
        self._node_count = 0

    def compose_node(self, parent: yaml.Node | None, index: Any) -> yaml.Node:
        if self.check_event(yaml.AliasEvent):
            self._alias_count += 1
            if self._alias_count > MAX_YAML_ALIASES:
                raise LyricsfileError(
                    f"Lyricsfile exceeds maximum alias count ({MAX_YAML_ALIASES})"
                )

        self._node_count += 1
        if self._node_count > MAX_YAML_NODES:
            raise LyricsfileError(
                f"Lyricsfile exceeds maximum node count ({MAX_YAML_NODES})"
            )

        self._depth += 1
        if self._depth > MAX_YAML_DEPTH:
            raise LyricsfileError(
                f"Lyricsfile exceeds maximum nesting depth ({MAX_YAML_DEPTH})"
            )

        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_mapping(self, node: yaml.Node, deep: bool = False) -> dict[str, Any]:
        if not isinstance(node, yaml.MappingNode):
            raise LyricsfileError("Expected a YAML mapping")

        mapping: dict[str, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise LyricsfileError(
                    f"YAML mapping keys must be strings, got {type(key).__name__}"
                )
            if key in mapping:
                raise LyricsfileError(f"Duplicate YAML mapping key: {key!r}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


# Restrict booleans to YAML 1.2 spellings so values like `language: no` or `title: Yes` stay strings.
for _bool_key in ("t", "T", "f", "F"):
    _SafeLyricsfileLoader.yaml_implicit_resolvers.setdefault(_bool_key, []).append(
        ("tag:yaml.org,2002:bool", _YAML_12_BOOL_RE)
    )

# Keep ISO date/timestamp scalars as plain strings.
_SafeLyricsfileLoader.add_constructor(
    "tag:yaml.org,2002:timestamp",
    lambda loader, node: loader.construct_scalar(node),
)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_allowed_types(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, list):
        for idx, item in enumerate(value):
            _validate_allowed_types(item, f"{path}[{idx}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise LyricsfileError(
                    f"Mapping key at {path} must be a string, got {type(key).__name__}"
                )
            _validate_allowed_types(item, f"{path}.{key}")
        return
    raise LyricsfileError(
        f"Unsupported YAML value type at {path}: {type(value).__name__}"
    )


def _load_safe_yaml(content: str) -> dict[str, Any]:
    if not isinstance(content, str):
        raise LyricsfileError("Lyricsfile content must be a UTF-8 string")
    if len(content.encode("utf-8")) > MAX_LYRICSFILE_BYTES:
        raise LyricsfileError(
            f"Lyricsfile exceeds maximum size ({MAX_LYRICSFILE_BYTES} bytes)"
        )

    try:
        document = yaml.load(content, Loader=_SafeLyricsfileLoader)
    except LyricsfileError:
        raise
    except yaml.YAMLError as exc:
        raise LyricsfileError(f"Invalid YAML: {exc}") from exc

    if not isinstance(document, dict):
        raise LyricsfileError("Lyricsfile top-level YAML document must be a mapping")

    _validate_allowed_types(document)
    return document


def _validate_metadata(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise LyricsfileError("Lyricsfile 'metadata' must be a mapping")

    title = raw.get("title")
    if not isinstance(title, str):
        raise LyricsfileError("Lyricsfile 'metadata.title' must be a string")

    artist = raw.get("artist")
    if not isinstance(artist, str):
        raise LyricsfileError("Lyricsfile 'metadata.artist' must be a string")

    album = raw.get("album")
    if album is not None and not isinstance(album, str):
        raise LyricsfileError("Lyricsfile 'metadata.album' must be a string")

    duration_ms = raw.get("duration_ms")
    if duration_ms is not None and (not _is_int(duration_ms) or duration_ms < 0):
        raise LyricsfileError(
            "Lyricsfile 'metadata.duration_ms' must be a non-negative integer"
        )

    offset_ms = raw.get("offset_ms")
    if offset_ms is not None and not _is_int(offset_ms):
        raise LyricsfileError("Lyricsfile 'metadata.offset_ms' must be an integer")

    language = raw.get("language")
    if language is not None and not isinstance(language, str):
        raise LyricsfileError("Lyricsfile 'metadata.language' must be a string")

    instrumental = raw.get("instrumental")
    if instrumental is not None and not isinstance(instrumental, bool):
        raise LyricsfileError("Lyricsfile 'metadata.instrumental' must be a boolean")

    return {
        "title": title,
        "artist": artist,
        "album": album,
        "duration_ms": duration_ms,
        "offset_ms": offset_ms,
        "language": language,
        "instrumental": bool(instrumental) if instrumental is not None else False,
    }


def _parse_words(
    raw_words: Any,
    line_index: int,
    line_end: int | None,
    warnings: list[str],
) -> list[dict[str, Any]]:
    if raw_words is None:
        return []
    if not isinstance(raw_words, list):
        raise LyricsfileError(f"Line {line_index} 'words' must be a sequence")

    parsed_words: list[dict[str, Any]] = []
    for word_index, raw_word in enumerate(raw_words):
        if not isinstance(raw_word, dict):
            raise LyricsfileError(
                f"Line {line_index} word {word_index} must be a mapping"
            )

        word_text = raw_word.get("text")
        if not isinstance(word_text, str):
            raise LyricsfileError(
                f"Line {line_index} word {word_index} 'text' must be a string"
            )

        start_ms = raw_word.get("start_ms")
        if not _is_int(start_ms) or start_ms < 0:
            raise LyricsfileError(
                f"Line {line_index} word {word_index} 'start_ms' must be a non-negative integer"
            )

        end_ms = raw_word.get("end_ms")
        if end_ms is not None and not _is_int(end_ms):
            raise LyricsfileError(
                f"Line {line_index} word {word_index} 'end_ms' must be an integer"
            )
        if end_ms is not None and end_ms < start_ms:
            warnings.append(
                f"Line {line_index} word {word_index} has end_ms ({end_ms}) < start_ms ({start_ms})"
            )
            end_ms = None

        trimmed = word_text.rstrip()
        if trimmed:
            text = trimmed
            tail = word_text[len(trimmed) :]
        else:
            text = word_text
            tail = ""

        parsed_words.append(
            {
                "time": start_ms,
                "end": end_ms,
                "text": text,
                "tail": tail,
            }
        )

    parsed_words.sort(key=lambda word: word["time"])

    for idx, word in enumerate(parsed_words):
        if word["end"] is None:
            if idx + 1 < len(parsed_words) and parsed_words[idx + 1]["time"] >= word["time"]:
                word["end"] = parsed_words[idx + 1]["time"]
            elif line_end is not None and line_end >= word["time"]:
                word["end"] = line_end

    return parsed_words


def parse_lyricsfile(content: str) -> ParsedLyricsfile:
    """Safely parse and validate a Lyricsfile 1.0 YAML document."""
    document = _load_safe_yaml(content)
    warnings: list[str] = []

    version = document.get("version")
    if not isinstance(version, str) or version != "1.0":
        raise LyricsfileError(
            f"Unsupported Lyricsfile version: {version!r} (expected '1.0')"
        )

    metadata = _validate_metadata(document.get("metadata"))

    raw_lines = document.get("lines")
    if raw_lines is not None and not isinstance(raw_lines, list):
        raise LyricsfileError("Lyricsfile 'lines' must be a sequence")

    raw_plain = document.get("plain")
    if raw_plain is not None and not isinstance(raw_plain, str):
        raise LyricsfileError("Lyricsfile 'plain' must be a string")

    has_lines = isinstance(raw_lines, list) and len(raw_lines) > 0
    has_plain = isinstance(raw_plain, str) and raw_plain.strip() != ""

    if metadata["instrumental"]:
        if has_lines or has_plain:
            warnings.append(
                "Instrumental track contains non-empty 'lines' or 'plain' content"
            )
        return ParsedLyricsfile(
            kind="instrumental",
            lines=[],
            plain=[],
            metadata=metadata,
            warnings=warnings,
        )

    if has_lines:
        parsed_lines: list[dict[str, Any]] = []
        for line_index, raw_line in enumerate(raw_lines):
            if not isinstance(raw_line, dict):
                raise LyricsfileError(f"Line {line_index} must be a mapping")

            line_text = raw_line.get("text")
            if not isinstance(line_text, str):
                raise LyricsfileError(f"Line {line_index} 'text' must be a string")

            start_ms = raw_line.get("start_ms")
            if not _is_int(start_ms) or start_ms < 0:
                raise LyricsfileError(
                    f"Line {line_index} 'start_ms' must be a non-negative integer"
                )

            end_ms = raw_line.get("end_ms")
            if end_ms is not None and not _is_int(end_ms):
                raise LyricsfileError(f"Line {line_index} 'end_ms' must be an integer")
            if end_ms is not None and end_ms < start_ms:
                warnings.append(
                    f"Line {line_index} has end_ms ({end_ms}) < start_ms ({start_ms})"
                )
                end_ms = None

            words = _parse_words(raw_line.get("words"), line_index, end_ms, warnings)

            parsed_lines.append(
                {
                    "time": start_ms,
                    "end": end_ms,
                    "text": line_text,
                    "words": words,
                    "speaker": None,
                    "opposite": False,
                    "background": [],
                }
            )

        parsed_lines.sort(key=lambda line: line["time"])
        kind: LyricsKind = (
            "word_synced"
            if any(line["words"] for line in parsed_lines)
            else "line_synced"
        )
        return ParsedLyricsfile(
            kind=kind,
            lines=parsed_lines,
            plain=[],
            metadata=metadata,
            warnings=warnings,
        )

    if has_plain:
        return ParsedLyricsfile(
            kind="plain",
            lines=[],
            plain=raw_plain.splitlines(),
            metadata=metadata,
            warnings=warnings,
        )

    raise LyricsfileError("Lyricsfile contains no usable lyrics")

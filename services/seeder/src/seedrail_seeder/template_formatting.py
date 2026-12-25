"""Reflow self-contained task group files without evaluating any LCL expression."""

from typing import Any

from lclang.config import ConfigDefinition, ConfigDocument, parse_config
from lclang.config.logical_line import comment_offset, scan_logical_lines
from lclang.error import LclError
from lclang.lang import TokenKind, scan_tokens, to_source

GROUP_FIELDS = {"task_group_template_id", "task_group_id_template", "enabled"}
PREFIXES = {"(", "[", "{", ",", ":", "=", "->", "if", "else", "and", "or", "not", "in"}
LINE_LIMIT = 100


def format_template(source: str) -> dict[str, Any]:
    """Reparse a proposed layout and return it only when each expression still matches.

    :param source: Editor text without runtime values or injected host variables.
    :returns: Replacement source or a safe issue code and one-based source line.
    """
    text = source.removeprefix("\ufeff")
    try:
        document = parse_config(text)
        seen: set[str] = set()
        for item in document.declarations:
            if not isinstance(item, ConfigDefinition):
                return dict(issue="external", line=item.span.start.line)
            if item.name in seen:
                return dict(issue="duplicate", line=item.span.start.line)
            seen.add(item.name)
        output = arrange_declarations(text, document)
        if collect_expressions(document) != collect_expressions(parse_config(output)):
            return dict(issue="unsafe", line=1)
        return dict(source=source[: len(source) - len(text)] + output)
    except LclError as exc:
        line = exc.span.start.line if exc.span else 1
        return dict(issue="syntax", line=min(line, max(1, len(text.splitlines()))))


def collect_expressions(document: ConfigDocument) -> dict[str, tuple[bool, str]]:
    """Compare canonical expressions without using the printer to rewrite literals.

    :param document: Parsed, self-contained group.
    :returns: Canonical LCL expressions and masking flags keyed by full path.
    :raises LclError: The native printer cannot represent a node.
    """
    return {
        item.name: (item.masked, to_source(item.expression))
        for item in document.declarations
        if isinstance(item, ConfigDefinition)
    }


def arrange_declarations(text: str, document: ConfigDocument) -> str:
    """Keep comments with their declarations and preserve order within each section.

    :param text: Original source excluding any leading byte order mark.
    :param document: Parsed group containing only unique definitions.
    :returns: Grouped definitions with metadata and final comments preserved.
    :raises LclError: The native lexer could not read a fragment.
    """
    physical = text.splitlines()
    logical = scan_logical_lines(text, document.origin)
    if not logical:
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    cursor = logical[0].start.line - 1
    header = physical[:cursor]
    sections: dict[str, dict[str, list[str]]] = {
        k: {} for k in ("group", "parameters", "helpers", "seeder", "tasks")
    }
    for line in logical:
        first = line.start.line - 1
        count = len(line.text.splitlines())
        field, _, expression = line.text.partition(":")
        key = field.strip()
        comments = [s for s in physical[cursor:first] if s.strip()]
        cursor = first + count
        if key == "__LCL_VERSION__":
            header.append(physical[first])
            continue
        path = key.removesuffix("!")
        root, _, tail = path.partition(".")
        kind = (
            "group"
            if path in GROUP_FIELDS
            else root
            if root in ("parameters", "tasks", "seeder")
            else "helpers"
        )
        name = tail.partition(".")[0] if kind in ("parameters", "tasks") else ""
        block = sections[kind].setdefault(name, [])
        block.extend(comments)
        block.extend(render_definition(key, expression, physical[first:cursor]))

    blocks: list[str] = []
    for kind, groups in sections.items():
        if groups:
            separator = "\n\n" if kind == "tasks" else "\n"
            blocks.append(separator.join("\n".join(lines) for lines in groups.values()))
    result = header + ["\n\n".join(blocks)] + physical[cursor:]
    rendered = "\n".join(result).rstrip("\n")
    if text.endswith(("\n", "\r")):
        rendered += "\n"
    return rendered.replace("\n", newline)


def render_definition(key: str, expression: str, lines: list[str]) -> list[str]:
    """Preserve explicit breaks and use native token spellings for strings and numbers.

    :param key: Full binding, including its optional masking suffix.
    :param expression: Original right side with comments and continuation markers masked.
    :param lines: Unmasked physical lines including end-of-line comments.
    :returns: Declaration lines in their original expression order.
    :raises LclError: The expression could not be tokenized.
    """
    rows: list[list[str]] = [[] for _ in lines]
    for token in scan_tokens(expression):
        if token.kind not in (TokenKind.NEWLINE, TokenKind.EOF):
            rows[token.span.start.line - 1].append(token.lexeme)
    depth = 0
    previous = ""
    unary = False
    result: list[str] = []
    for index, words in enumerate(rows):
        raw = lines[index]
        offset = comment_offset(raw)
        suffix = " \\" if index + 1 < len(rows) else ""
        if offset is not None:
            suffix += "  " + raw[offset:]
        current = key + ":" if not index else indent_line(depth)
        for n, word in enumerate(words):
            tight = (
                unary
                or word in (".", "?.", ",", ":", ")", "]", "}", "=")
                or previous in ("(", "[", "{", ".", "?.", "=")
                or (word in ("(", "[") and previous not in PREFIXES and previous[-1:].isalnum())
                or (word in ("(", "[") and previous in (")", "]", "}"))
            )
            gap = " " if current.strip() and (not previous or not tight) else ""
            reserve = len(suffix) if n + 1 == len(words) else 2
            if (
                len(current + gap + word) + reserve > LINE_LIMIT
                and current.strip()
                and (gap or previous in ("(", "[", "{") or word in (".", "?."))
            ):
                result.append(current + " \\")
                current = indent_line(depth)
                gap = ""
            current += gap + word
            depth += int(word in ("(", "[", "{")) - int(word in (")", "]", "}"))
            unary = word == "~" or word in ("+", "-") and (not previous or previous in PREFIXES)
            previous = word
        result.append(current + suffix)
    return result


def indent_line(depth: int) -> str:
    """Indent an explicit continuation without amplifying extreme nesting.

    :param depth: Number of open delimiters before this fragment.
    :returns: Four spaces per level with at least one level of indentation.
    """
    return "    " * max(1, min(8, depth))

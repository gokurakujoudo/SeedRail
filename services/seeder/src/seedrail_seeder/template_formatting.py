"""Reflow self-contained task group files without evaluating any LCL expression."""

from typing import Any

from lclang.config import ConfigDefinition, ConfigDocument, parse_config
from lclang.config.logical_line import comment_offset, scan_logical_lines
from lclang.error import LclError
from lclang.lang import TokenKind, scan_tokens, to_source

GROUP_FIELDS = {"task_group_template_id", "task_group_id_template", "enabled"}
PREFIXES = {"(", "[", "{", ",", ":", "=", "->", "if", "else", "and", "or", "not", "in"}
CONNECTORS = {"if", "else", "and", "or", "??", "+", "-", "|", "&"}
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


def space_tokens(words: list[str]) -> list[str]:
    """Keep punctuation attached without rewriting strings or numeric spellings.

    :param words: Binding with a colon followed by native expression lexemes.
    :returns: One fragment per token with leading spaces for a single-line expression.
    """
    previous = ""
    unary = False
    pieces = [words[0]]
    for word in words[1:]:
        tight = (
            unary
            or word in (".", "?.", ",", ":", ")", "]", "}", "=")
            or previous in ("(", "[", "{", ".", "?.", "=")
            or (word in ("(", "[") and previous not in PREFIXES and previous[-1:].isalnum())
            or (word in ("(", "[") and previous in (")", "]", "}"))
        )
        pieces.append(word if previous and tight else " " + word)
        unary = word == "~" or word in ("+", "-") and (not previous or previous in PREFIXES)
        previous = word
    return pieces


def plan_breaks(words: list[str], pieces: list[str]) -> dict[int, int]:
    """Expand an oversized expression one bracket pair at a time.

    Split only at commas directly inside the chosen pair. Strings and f-strings
    are single tokens, so punctuation in a price command cannot split an argument.

    :param words: Original lexemes with the binding as the first token.
    :param pieces: Corresponding fragments with spacing.
    :returns: Indentation levels keyed by the first token on each line.
    """
    breaks = {0: 0}
    spans = [(0, len(words), 0)]
    while spans:
        start, end, depth = spans.pop()
        section = "".join(pieces[start:end]).lstrip()
        if depth * 4 + len(section) + (2 if end < len(words) else 0) <= LINE_LIMIT:
            continue
        pairs: list[tuple[int, int]] = []
        commas: dict[int, list[int]] = {}
        connectors: list[int] = []
        stack: list[int] = []
        for index in range(start, end):
            word = words[index]
            if word in ("(", "[", "{"):
                stack.append(index)
                commas[index] = []
            elif word in (")", "]", "}"):
                opening = stack.pop()
                if not stack and index > opening + 1:
                    pairs.append((opening, index))
            elif word == "," and stack:
                commas[stack[-1]].append(index)
            elif (
                not stack
                and word in CONNECTORS
                and index > start
                and words[index - 1] not in PREFIXES
            ):
                connectors.append(index)
        if connectors:
            # Keep small calls on either side of a condition intact.
            first = start
            for boundary in [*connectors, end]:
                level = depth + int(first != start)
                breaks[first] = level
                spans.append((first, boundary, level))
                first = boundary
            continue
        if not pairs:
            # Long scalar expressions have no container to expand. Never split a literal.
            width = depth * 4
            for index in range(start, end):
                part = pieces[index]
                width += len(part)
                if index > start and width + 2 > LINE_LIMIT and part.startswith(" "):
                    breaks[index] = depth + 1
                    width = (depth + 1) * 4 + len(part) - 1
            continue
        opening, closing = max(pairs, key=lambda pair: len("".join(pieces[pair[0] : pair[1]])))
        level = depth + int(opening > start)
        breaks[opening] = level
        breaks[closing] = level
        first = opening + 1
        for last in [*commas[opening], closing]:
            if first < closing:
                breaks[first] = level + 1
                spans.append((first, min(closing, last + 1), level + 1))
            first = last + 1
    return breaks


def render_definition(key: str, expression: str, lines: list[str]) -> list[str]:
    """Lay out complete expressions and keep inline notes beside their original token.

    :param key: Full binding, including its optional masking suffix.
    :param expression: Right side with comments and continuation markers masked.
    :param lines: Unmasked physical lines including end-of-line comments.
    :returns: Aligned physical lines with the explicit continuations required by LCL.
    :raises LclError: The expression could not be tokenized.
    """
    words = [key + ":"]
    line_ends = [1] * len(lines)
    for token in scan_tokens(expression):
        if token.kind not in (TokenKind.NEWLINE, TokenKind.EOF):
            words.append(token.lexeme)
            line_ends[token.span.start.line - 1] = len(words)
    pieces = space_tokens(words)
    breaks = plan_breaks(words, pieces)
    manual = len(breaks) == 1
    retained: set[int] = set()
    comments: dict[int, str] = {}
    for line, end in zip(lines, line_ends, strict=True):
        offset = comment_offset(line)
        if offset is not None:
            comments[end] = "  " + line[offset:]
        if end < len(words) and (manual or offset is not None):
            retained.add(end)

    # Manual breaks inherit the column of the opening line, even for a short list.
    levels = [0]
    indent = 0
    for index, word in enumerate(words):
        closing = word in (")", "]", "}")
        parent = levels.pop() if closing else levels[-1]
        if index in retained:
            breaks.setdefault(index, parent + int(not closing))
        indent = breaks.get(index, indent)
        if word in ("(", "[", "{"):
            levels.append(indent)

    result: list[str] = []
    start = 0
    for end in sorted(set(breaks).union([len(words)]) - {0}):
        content = "".join(pieces[start:end]).lstrip()
        continuation = " \\" if end < len(words) else ""
        result.append("    " * breaks[start] + content + continuation + comments.get(end, ""))
        start = end
    return result

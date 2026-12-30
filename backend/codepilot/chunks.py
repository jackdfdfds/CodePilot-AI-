"""Line-aligned, disjoint source spans for retrieval and the existing reader."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MAX_SPAN = 64
MAX_TEXT = 2400
WORD = re.compile(r"[a-zA-Z0-9_]+|[\u3400-\u9fff]+|[^\W\d_a-zA-Z\u3400-\u9fff]+")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


@dataclass(frozen=True)
class Chunk:
    symbol: str
    start: int
    end: int
    text: str


def tokens(text: str) -> Iterator[str]:
    """Keep identifiers intact as well as their components. FTS uses literal quoted terms."""
    for match in WORD.finditer(text):
        word = match.group()
        if "\u3400" <= word[0] <= "\u9fff":
            for i in range(len(word) - 1):
                yield word[i : i + 2]
            if len(word) == 1:
                yield word
        else:
            yield word.casefold()
            for part in CAMEL.sub("_", word).split("_"):
                if part and part != word:
                    yield part.casefold()


@lru_cache(maxsize=1)
def _python():
    import tree_sitter_python
    from tree_sitter import Language

    return Language(tree_sitter_python.language())


def _regions(lines: list[str]) -> list[tuple[int, int, str]]:
    from tree_sitter import Parser

    # Tree-sitter counts LF in bytes. Normalize exactly as the reader does before parsing.
    root = Parser(_python()).parse("\n".join(lines).encode()).root_node
    if root.has_error:
        return []
    regions = []
    stack = [(root, "")]
    while stack:
        node, parent = stack.pop()
        if node.type in {"class_definition", "function_definition"}:
            name = node.child_by_field_name("name")
            symbol = (parent + "." if parent else "") + name.text.decode()
            start = node.parent if node.parent.type == "decorated_definition" else node
            regions.append((start.start_point.row, node.end_point.row + 1, symbol))
            parent = symbol
        stack.extend((child, parent) for child in reversed(node.named_children) if child.named_child_count)
    return regions


def split(path: str, lines: list[str]) -> Iterator[Chunk]:
    # Assign each line to its innermost definition. Class attributes, module code and
    # the tail of an outer function after a nested definition remain searchable.
    owners = [""] * len(lines)
    if Path(path).suffix.lower() in (".py", ".pyi"):
        try:
            for start, end, symbol in _regions(lines):
                owners[start:end] = [symbol] * (end - start)
        except (ImportError, ValueError, RuntimeError, OverflowError):
            pass
    start = 0
    while start < len(lines):
        if not lines[start].strip():
            start += 1
            continue
        end = start + 1
        size = len(lines[start])
        while end < min(start + MAX_SPAN, len(lines)) and owners[end] == owners[start]:
            size += 1 + len(lines[end])
            if size > MAX_TEXT:
                break
            end += 1
        stop = end
        while stop > start and not lines[stop - 1].strip():
            stop -= 1
        yield Chunk(owners[start], start + 1, stop, "\n".join(lines[start:stop]))
        start = end

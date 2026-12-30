"""Resolve model locations against this turn's immutable read snapshots, never the live workspace."""

import re
from collections import defaultdict
from dataclasses import dataclass, field

from .patches import Patch
from .schema import Round
from .workspaces import is_source

# Only prose references are eligible. Skip URLs, fenced examples, and inline
# code unless the entire code span is a location.
LOCATION = re.compile(
    r"(?P<path>[^`:\n]{1,360}?)(?P<sep>:|#L)(?P<start>[0-9]{1,10})(?:[-–]L?(?P<end>[0-9]{1,10}))?"
)
TOKEN = re.compile(
    r"(?<!\w)(?:[a-zA-Z]{1,16}://|www\.)[^\s`]+|(?<=\]\()[^)\n]+"
    r"|(?P<ticks>`+)(?P<code>[^`\n]*)(?P=ticks)"
    r"|(?P<bare>(?<![\w./\\:@-])(?:\./)?[\w./-]{1,360}(?::|#L)[0-9]{1,10}(?:[-–]L?[0-9]{1,10})?(?![0-9:/]))"
)
FENCE = re.compile(r"^(?: {0,3}> ?)* {0,3}(`{3,}|~{3,})(.*)")
QUOTE = re.compile(r"[^`,，。；;！？!?\n]{0,32}`([^`\n]{1,240})`")
LEADING_QUOTE = re.compile(r"`([^`\n]{1,240})`\s*[（(]?\s*(?:见|位于|来自|在)?\s*$")
BOUNDARY = re.compile(r"^[\s*_]*(?:$|[，,。.;；!?！？、）)\]|])")
CALL = re.compile(r"([a-zA-Z_]\w*)\([^()]*\)")


@dataclass
class Source:
    lines: dict[int, str] = field(default_factory=dict)
    pages: list[range] = field(default_factory=list)
    edit: tuple[int, str] | None = None
    inconsistent: bool = False

    def add(self, start: int, text: str):
        lines = text.split("\n")
        self.pages.append(range(start, start + len(lines)))
        for number, line in enumerate(lines, start):
            # Two reads can disagree if the user edits the file during a question.
            if self.lines.setdefault(number, line) != line:
                self.inconsistent = True

    def resolve(self, start: int, end: int, prefix: str, tail: str) -> int | None:
        # The reader opens a specific approved page. Never synthesize a span
        # across gaps, or use the requested end_line as proof of what arrived.
        if self.inconsistent or end < start or not any(start in page and end in page for page in self.pages):
            return None
        quote = QUOTE.match(tail) or LEADING_QUOTE.search(prefix)
        fragment = quote[1].strip() if quote else ""
        if LOCATION.fullmatch(fragment):
            fragment = ""
        if start != end:
            if not fragment or any(fragment in self.lines[n] for n in range(start, end + 1)):
                return start
            return None

        # A literal source excerpt can disambiguate a bad number, but not a
        # repeated occurrence. Only relocate to a unique match in this file.
        if fragment and re.search(r"[^\W\d]", fragment):
            literal = re.compile(
                (r"(?<!\w)" if fragment[0].isalnum() else "")
                + re.escape(fragment)
                + (r"(?!\w)" if fragment[-1].isalnum() else "")
            )
            matches = [n for n, line in self.lines.items() if fragment in line and literal.search(line)]
            # An example call may show values instead of parameter names. Use
            # the callee only when there is one actual call site, not a definition.
            call = CALL.fullmatch(fragment)
            if not matches and call and "调用" in tail.partition("`")[0]:
                invoked = re.compile(r"(?:^|[=(,]|\breturn)\s*" + re.escape(call[1]) + r"\s*\(")
                matches = [n for n, line in self.lines.items() if invoked.search(line)]
            if start in matches:
                return start
            if len(matches) == 1:
                return matches[0]
            if matches:
                return None

        # A patch summary may quote the replacement. Do not redirect original
        # source references just because the new line also contains that name.
        if self.edit:
            number, replacement = self.edit
            if (fragment and fragment in replacement) or (
                not fragment and re.search(r"(?:修改|替换|改动|更改)\s*$", prefix)
            ):
                return number
        if fragment:
            return None
        # Keep a plain navigation reference ("见 `file:42`。"). A specific
        # claim without supporting source text must not get a precise link.
        if self.lines[start].strip() and BOUNDARY.match(tail):
            return start
        return None


def sources(rounds: list[Round], patch: Patch | None) -> dict[str, Source]:
    known = defaultdict(Source)
    for step in rounds:
        for op in step.actions:
            if (
                op.tool == "read_file"
                and op.status == "done"
                and op.file
                and op.result
                and "超过字符上限" not in (op.warning or "")
            ):
                known[op.file].add(op.start_line or 1, op.result)
    if patch:
        for change in patch.files:
            source = known.get(change.path)
            if (
                not source
                or not change.before
                or not change.after
                or change.additions != 1
                or change.deletions != 1
            ):
                continue
            before = change.before.removeprefix("\ufeff").splitlines()
            after = change.after.removeprefix("\ufeff").splitlines()
            changed = [n for n, pair in enumerate(zip(before, after, strict=False), 1) if pair[0] != pair[1]]
            if len(before) == len(after) and len(changed) == 1:
                n = changed[0]
                if source.lines.get(n) == before[n - 1]:
                    source.edit = n, after[n - 1]
    return known


def check_citations(answer: str, rounds: list[Round], patch: Patch | None = None) -> tuple[str, int]:
    """With no reads (including follow-ups) discard locations, not the explanation."""
    if not re.search(r"(?::|#L)[0-9]", answer):
        return answer, 0
    known = sources(rounds, patch)
    omitted = 0

    def replace(token: re.Match) -> str:
        nonlocal omitted
        label = token["code"] or token["bare"]
        ref = LOCATION.fullmatch(label) if label else None
        if not ref:
            return token[0]
        path = ref["path"].removeprefix("./")
        source = known.get(path)
        if not source and (
            not is_source(path.rsplit("/", 1)[-1])
            or re.search(r"[\\()'\"=]", path)
            or token["ticks"]
            and token["ticks"] != "`"
        ):
            return token[0]
        start = int(ref["start"])
        end = int(ref["end"] or start)
        resolved = None
        if source:
            prefix = token.string[max(0, token.start() - 280) : token.start()]
            tail = token.string[token.end() : token.end() + 280]
            resolved = source.resolve(start, end, prefix, tail)
        if resolved is None:
            omitted += 1
            return ref["path"]
        if resolved != start:
            label = f"{ref['path']}{ref['sep']}{resolved}"
        return f"`{label}`"

    result = []
    fence = ""
    for line in answer.splitlines(keepends=True):
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker:
            fence = marker[1]
        elif not line.startswith(("    ", "\t")):
            line = TOKEN.sub(replace, line)
        result.append(line)
    return "".join(result), omitted

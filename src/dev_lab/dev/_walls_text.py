"""How a wall reads a tool's text: is it a refusal, which rule, its cause line, and does it name a door.

Pure text, no ledger and no I/O: :mod:`dev_lab.dev.walls` records what this module reads.
"""

from __future__ import annotations

import re
from typing import Final

from dev_lab.dev.disclosure import DETAILS_PREFIX
from dev_lab.dev.forgelandverdict import is_verdict_line

__all__ = [
    'CAUSE_CHARS',
    'DOOR_LINE',
    'HARNESS_PERMISSION',
    'HARNESS_REFUSAL',
    'UNNAMED',
    'cause_line',
    'family_lines',
    'hook_rule',
    'is_family_refusal',
    'is_refusal',
    'masked',
    'names_its_door',
    'rule_of',
    'unquoted',
]

#: The rule of a denial from the harness's permission layer (a classifier, a declined prompt), which names none.
HARNESS_PERMISSION: Final = 'HARNESS-PERMISSION'
#: The rule of a refusal the harness itself wrote for a tool call (a ``<tool_use_error>``, a ``Blocked:`` line, an
#: auto-mode block): it names no rule and dev-lab cannot make it name one, so it is recorded as the harness's own,
#: its text kept as the cause -- measured 2026-12-06: subagent tool refusals were recorded as UNNAMED-REFUSAL.
HARNESS_REFUSAL: Final = 'HARNESS-REFUSAL'
#: The prefix of a denial that names no rule: ``UNNAMED-<DOOR>`` when a door printed it, else ``UNNAMED-REFUSAL``.
#: Measured 2026-11-14/15: such walls were recorded as rule 'unknown', which no reader could act on.
UNNAMED: Final = 'UNNAMED'
_HARNESS: Final = re.compile(
    r"(?i)permission to use \S+ (?:has been|was) denied|doesn't want to proceed|tool use was rejected"
)
#: The harness's own refusal of a tool call, which names no rule (see :data:`HARNESS_REFUSAL`).
_HARNESS_REFUSAL: Final = re.compile(r'(?im)<tool_use_error>|^[ \t]*Blocked:|\bblocked by (?:the )?auto[- ]mode\b')
#: A door's own refusal line, ``box: refused -- ...``: the door is the word before the colon. ONE LINE: the
#: whitespace is horizontal, so ``Raises:`` followed by an indented ``Refused: ...`` on the next line (a
#: docstring in a source listing, measured on a consumer 2026-12-01 as UNNAMED-RAISES) is two lines, no door.
_DOOR: Final = re.compile(r'(?im)^[ \t]*([a-z][\w.-]*):[ \t]+(?:refused|denied|blocked)\b')
#: A tool's error text that is a REFUSAL rather than an ordinary failure.
_DENIAL: Final = re.compile(r'(?i)\b(?:hook error|denied|refused|blocked|not permitted|not allowed)\b')
#: A refusal line as the deny engine and the refusal printers emit one: ``<RULE-ID>: ...`` at the start of a line,
#: after the harness's ``<Event>:<Tool> hook error:`` prefix if any. An id anywhere else is tool OUTPUT (a grep hit,
#: quoted source) and names no wall -- measured: a docstring in grep output was recorded as a wall. A reviewer's
#: verdict line, in the grammar :mod:`dev_lab.dev.forgelandverdict` declares, is review data, never a rule line.
_RULE_LINE: Final = re.compile(r'(?m)^(?:\w+:\w+ hook error:[ \t]*)?([A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+):')
#: Text a writer QUOTES -- a fenced block (its fences included) or a ``>`` line -- is data: a review finding that
#: quotes an earlier refusal refused nothing (consumer #1831).
_QUOTED: Final = re.compile(r'(?ms)^[ \t]*(`{3,}|~{3,}).*?(?:^[ \t]*\1[^\n]*$|\Z)|^[ \t]*>[^\n]*$')
#: The harness's first line of a failed shell call, before the program's own text.
_EXIT_LINE: Final = re.compile(r'^Exit code -?\d+[^\n]*\n?')
#: The git hook runner's own refusal line (:mod:`dev_lab.dev.githooks.runner`), at a line start.
_GITHOOKS: Final = re.compile(r'(?m)^\[githooks\] [\w-]+: refused\b')
#: The harness's own wrapper of a hook's refusal: a refusal whatever its body names.
_HOOK_ERROR: Final = re.compile(r'(?m)^\w+:\w+ hook error:')
#: A refusal's own door line after its cause line: ``Door:`` or ``Remedy:`` (any case) at a line start, past the
#: speaker's own prefix (``merge-resolution:   Remedy:``, ``[pushgate] Remedy:``), a ``details: docs-src/...#anchor``
#: pointer to the documented door, or a line that runs a module (``... then python -m dev_lab.dev.scratch discard``).
#: MEASURED 2026-12-07 (a consumer issue): filechecks, conventional-commit, merge-resolution, merge-audit,
#: memory-adds and SCRATCH-IS-NEVER-COMMITTED printed exactly these and were recorded as naming no door.
DOOR_LINE: Final = re.compile(
    r'(?i)^(?:(?:\[[\w.-]+\]|[\w.-]+:)[ \t]+)?(?:door|remedy):'
    r'|^details:[ \t]+docs-src/\S+#[\w.-]+'
    r'|\bpython\S*[ \t]+-m[ \t]+[A-Za-z_][\w.]*'
)
#: The engine's header when a command targets another checkout: context, not the cause or the door.
_TARGET_HEADER: Final = re.compile(r'^\[targets .*\]$')
#: A hook's refusal line naming its rule, ``[REFUSED: ]<RULE-ID>: ...``: the rule a hook row's wall is recorded as.
_HOOK_RULE_LINE: Final = re.compile(r'(?m)^[ \t]*(?:REFUSED:[ \t]*)?([A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+):')
#: The longest cause line kept; a refusal's cause is one sentence, a longer line is output.
CAUSE_CHARS: Final = 240
#: Masked in a cause line: address-shaped and token-shaped runs (crude by design: a precise redactor misses).
_ADDRESS: Final = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
#: A token carries a digit and a lower-case letter; an upper-case RULE-ID of any length is never one.
_TOKEN: Final = re.compile(r'\b(?:Bearer\s+)?(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[a-z])[A-Za-z0-9_-]{24,}\b')


def names_its_door(text: str) -> bool:
    """Whether a refusal names its door on a line of its own, beyond its cause line.

    The one test every wall takes, recorded at a choke point and read live alike. A door line is a :data:`DOOR_LINE`
    (a ``details: docs-src/...#anchor`` pointer among them), or -- in a family refusal -- any line between the cause
    and its pointer. A door folded onto the cause line, or output that is no family refusal, names none: a second
    line of arbitrary tool output is not a door.
    """
    raw = [line.strip() for line in _EXIT_LINE.sub('', text.lstrip(), count=1).splitlines()]
    lines = [line for line in raw if line and not _TARGET_HEADER.match(line)]
    beyond = lines[1:]
    if any(DOOR_LINE.search(line) for line in beyond):
        return True
    pointed = any(line.startswith(DETAILS_PREFIX) for line in lines)
    return pointed and any(not line.startswith(DETAILS_PREFIX) for line in beyond)


def masked(text: str) -> str:
    """*text* with every token-shaped run replaced by a fixed marker; addresses and length kept."""
    return _TOKEN.sub('<redacted>', text)


def cause_line(text: str) -> str:
    """The first line of *text* past the harness's ``Exit code N`` and hook prefixes, redacted and capped.

    What a refusal or failure SAID, kept so a wall can be read afterwards (#825); an address or a token-shaped run
    becomes a fixed marker, never the value.
    """
    for raw in _EXIT_LINE.sub('', text.lstrip(), count=1).splitlines():
        line = _HOOK_ERROR.sub('', raw).strip()
        if line and not _TARGET_HEADER.match(line):
            masked = _TOKEN.sub('<redacted>', _ADDRESS.sub('<address>', line))
            return masked[:CAUSE_CHARS]
    return ''


def hook_rule(hook_id: str, output: str, declared: str = '') -> str:
    """The rule a failed hook row's wall is: the rule its refusal line names, else *declared*, else *hook_id*.

    A row's id is a table key (``milestone-base``), not a rule; the refusal it prints names the rule
    (``BASE-HOLDS-THE-MILESTONE``), which is what a reader looks up (#870).
    """
    found = _HOOK_RULE_LINE.search(output)
    return found.group(1) if found else (declared or hook_id)


def rule_of(text: str) -> str:
    """The rule a denial *text* names; else its source: the harness, or ``UNNAMED-<DOOR|REFUSAL>``.

    The harness source is its permission layer (:data:`HARNESS_PERMISSION`) or its own tool refusal
    (:data:`HARNESS_REFUSAL`).

    A rule line that itself denies names the wall first; a rule line that denies nothing (a gate's PASS summary,
    MEASURED consumer #2346: cargolints' clean ``RUST-LINTS: every workspace holds ...`` above another gate's
    ``box: refused``) yields to the harness and door lines, and names the wall only when nothing else does.
    """
    text = unquoted(text)
    rules = [found for found in _RULE_LINE.finditer(text) if not is_verdict_line(_line_at(text, found))]
    if denying := next((found for found in rules if _denies(text, found)), None):
        return denying.group(1)
    if _HARNESS.search(text):
        return HARNESS_PERMISSION
    if _HARNESS_REFUSAL.search(text):
        return HARNESS_REFUSAL
    if door := _DOOR.search(text):
        return f'{UNNAMED}-{door.group(1).upper().replace(".", "-").replace("_", "-")}'
    return rules[0].group(1) if rules else f'{UNNAMED}-REFUSAL'


def unquoted(text: str) -> str:
    """*text* with every quoted region (:data:`_QUOTED`) removed, so no refusal pattern reads into it."""
    return _QUOTED.sub('', text)


def _line_at(text: str, found: re.Match[str]) -> str:
    """The line of *text* that *found* starts on."""
    end = text.find('\n', found.start())
    return text[found.start() : end if end >= 0 else len(text)]


def _denies(text: str, found: re.Match[str]) -> bool:
    """Whether the rule line *found* in *text* is itself a denial: a hook's error wrapper or a denial word."""
    line = _line_at(text, found)
    return bool(_HOOK_ERROR.match(line) or _DENIAL.search(line))


def _leads_with_denying_rule(text: str) -> bool:
    """Whether *text*'s first line, past the harness's ``Exit code N``, is a rule line that ITSELF denies.

    A refusal leads its text: MEASURED 2026-11-17, output QUOTING a rule deeper in the text was recorded as walls of
    rules that refused nothing. And the denial is on that line: MEASURED 2026-12-02, a leading PASS report
    (``TYPES-RATCHET: 4648 type error(s), every owner at its record``) above output saying "refused" elsewhere was
    recorded as a wall too.
    """
    first = _EXIT_LINE.sub('', text.lstrip(), count=1).lstrip().split('\n', 1)[0]
    return bool(_RULE_LINE.match(first) and not is_verdict_line(first) and _DENIAL.search(first))


def is_refusal(text: str) -> bool:
    """Whether *text* carries a refusal LINE (a hook, harness or door line, or a leading denying rule line).

    Quoted text (:func:`unquoted`) is data and is not read.
    """
    text = unquoted(text)
    if _leads_with_denying_rule(text):
        return True
    return bool(_DENIAL.search(text)) and any(
        pattern.search(text) for pattern in (_HOOK_ERROR, _HARNESS, _HARNESS_REFUSAL, _DOOR)
    )


def is_family_refusal(text: str) -> bool:
    """Whether *text* carries a STRUCTURED family refusal: a leading denying rule line, or ``[githooks] ...: refused``.

    The only reading of a call whose outcome is UNKNOWN (:mod:`dev_lab.dev._walls_outcome`): no heuristic pattern.
    A leading ``<ID>: ...`` line that denies nothing -- a ratchet at its record -- refused nothing. A verdict line
    (:func:`dev_lab.dev.forgelandverdict.is_verdict_line`) is review data whatever its word, and so is quoted text
    (:func:`unquoted`): a review finding quoting an earlier refusal (consumer #1831).
    """
    text = unquoted(text)
    return _leads_with_denying_rule(text) or bool(_GITHOOKS.search(text))


def family_lines(text: str) -> str:
    """*text* with a family refusal's lines restored, its ``details:`` pointer at a line start.

    A harness that escapes newlines or runs the pointer into the line before it (a Write-tool denial, #997) hid it.
    """
    return re.sub(r'[ \t]+(?=' + re.escape(DETAILS_PREFIX) + r')', '\n', text.replace('\\n', '\n'))

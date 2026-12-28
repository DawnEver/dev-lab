"""LICENSE-FACT-IS-DECLARED (PROPOSED): work never waits on a license this machine's declaration says it holds.

Whether a machine holds a program's license is ONE fact: hosts-config ``[dev.vendors.<v>] seats`` (a licensed module of
it: the sub-feature ``[dev.vendors.<v>.<name>]``), rendered as ``[capabilities.<name>]``. A ledger row that says the
license is absent is a second, stale copy of it: circuits-signals B33 said so for three weeks, against a user ruling
and two journaled corrections, and each new session believed the row it was served. So the texts that make work WAIT
(a backlog row, a deferral's reason, an open item, a question) are read against the declaration when they are written
(:func:`refuse`), and a row written before is named false where it is listed or served (:func:`note`). A progress line
is not read: a correction quotes the claim it corrects.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

from lab_commons.config import section

from dev_lab.dev._task_io import TaskRefused

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['denied', 'note', 'refuse']

#: One statement: text up to a sentence end, a semicolon or a line end (never the dot of ``aesim.simba``).
_STATEMENT: Final = re.compile(r'(?:[^.;\n]|\.(?=\S))+')
_LICENSE: Final = re.compile(r'\blicen[cs](?:e|es|ed|ing)\b', re.IGNORECASE)
_ABSENT: Final = re.compile(
    r'\b(?:absent|missing|lacks?|lacking|unavailable|unlicen[cs]ed|not (?:found|licen[cs]ed|available|held|present)'
    r'|blocked (?:by|on)|(?:needs?|awaits?|waits? (?:for|on)|requests?) (?:a |an |the )?[\w\s-]{0,30}?licen[cs]e'
    r'|no [\w-]*\s?licen[cs]e)\b',
    re.IGNORECASE,
)
#: A statement that denies the absence, or calls the claim of it wrong, claims none.
_DENIAL: Final = re.compile(
    r'\b(?:no longer|stale|not a licen[cs]e|not blocked|never (?:absent|missing)|wrong(?:ly)?)\b', re.IGNORECASE
)


def denied(text: str, capabilities: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """The programs whose license *text* calls absent while this machine declares seats of them, sorted.

    *capabilities* defaults to the machine file's ``[capabilities]``; a program it does not declare is no contradiction.
    """
    rows = section('capabilities') if capabilities is None else capabilities
    held = [name for name, row in rows.items() if isinstance(row, dict) and row.get('seats')]
    found: set[str] = set()
    for statement in _STATEMENT.findall(text):
        if _LICENSE.search(statement) and _ABSENT.search(statement) and not _DENIAL.search(statement):
            words = set(re.findall(r'[a-z0-9]+', statement.lower()))
            found |= {name for name in held if set(name.lower().split('_')) <= words}
    return tuple(sorted(found))


def _door(programs: tuple[str, ...]) -> str:
    return (
        f'this machine declares seats of {", ".join(programs)} (hosts-config [dev.vendors], rendered as '
        '[capabilities]).\nDoor: run the program once and name the real cause of its failure; '
        'if the license is truly gone, correct the declaration in hosts-config, the one place of that fact'
    )


def refuse(text: str, what: str) -> None:
    """Refuse *text* (*what* names it) when it makes work wait on a license this machine declares.

    Raises:
        TaskRefused: *text* calls a declared license absent.

    """
    if programs := denied(text):
        msg = f'LICENSE-FACT-IS-DECLARED: {what} calls a license absent, but {_door(programs)}'
        raise TaskRefused(msg)


def note(text: str, item: str, state: str = 'open') -> str:
    """What to show beside a row written before the rule: that its claim is false, and how to correct it; '' if none."""
    if state == 'done' or not (programs := denied(text)):
        return ''
    return (
        f'  [FALSE CLAIM: {_door(programs)}. Then: python -m dev_lab.dev.task backlog retitle {item} "<title>" '
        '--reason "<why>"]'
    )


__provenance__ = ('original',)

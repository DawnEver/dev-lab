"""A TASK'S STANDING ORDERS, GENERATED: the broadcast issue body is a view of the journal (workflow design 4.2, M4).

Split out of :mod:`dev_lab.dev.task` along its own seam: that module writes the journal; this one renders the body of
the issue ``TASK.md`` names BY ROLE as ``broadcast: standing-orders`` (v1's #10: the ONE open issue labeled
``broadcast``, found through the forge at each broadcast, so a renumbered issue is followed) from it and reaches the
forge. :func:`publish` REPLACES that body, so an issue that is also the D410 board (label ``board``, or any label the
board carries) is refused before it is touched. The body is every live ``standing`` decision, newest first, a wholly
superseded row dropped and a superseded item named; it ends in a digest marker, so a body edited by hand is DETECTED
(:func:`hand_edited`) before the next broadcast overwrites it. Nothing here posts without a journal row:
:func:`dev_lab.dev.task.decide` journals first, then calls :func:`publish`.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from dev_lab.dev._task_io import TaskRefused, refuse_if_dry
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgelabels import NotOneIssue, labeled_issues, one_labeled_issue
from dev_lab.dev.taskjournal import superseded

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client
    from dev_lab.dev.taskjournal import Record

__all__ = [
    'BOARD',
    'REBROADCAST',
    'ROLES',
    'Broadcast',
    'ForgeBroadcast',
    'hand_edited',
    'issue_of',
    'publish',
    'refuse_hand_edit',
    'render',
    'role_of',
]

#: The last line of a generated body: the sha-256 (16 hex) of everything above it.
_MARKER: Final = re.compile(r'\n<!-- dev_lab\.dev\.task broadcast sha256:([0-9a-f]{16}) -->\s*$')
#: The door that regenerates the body from the journal alone.
REBROADCAST: Final = 'python -m dev_lab.dev.task rulings --broadcast'
#: ``broadcast: <role>`` -> the label whose ONE open issue plays it: the read-only standing-orders issue (v1's #10).
ROLES: Final = {'standing-orders': 'broadcast'}
#: The D410 board's label: its body is edited in place by hand, so a broadcast never replaces it.
BOARD: Final = 'board'


class Broadcast(Protocol):
    """The forge side of a broadcast: find issues by label, read and replace an issue body, post one comment."""

    def labeled(self, label: str) -> tuple[int, ...]:
        """Every open issue labeled *label*."""
        ...

    def labels(self, number: int) -> tuple[str, ...]:
        """The labels on issue *number*."""
        ...

    def view(self, number: int) -> str:
        """The body of issue *number*."""
        ...

    def edit(self, number: int, body: str) -> None:
        """Replace the body of issue *number*."""
        ...

    def comment(self, number: int, body: str) -> None:
        """Post one comment on issue *number*."""
        ...


class ForgeBroadcast:
    """The default :class:`Broadcast`: the forge client of the checkout at *cwd* (the repository holding the issue)."""

    def __init__(self, cwd: Path, *, client: Client | None = None) -> None:
        self._client = client if client is not None else client_for(Path(cwd))

    def labeled(self, label: str) -> tuple[int, ...]:
        return labeled_issues(self._client, label)

    def labels(self, number: int) -> tuple[str, ...]:
        return self._client.issue_view(number).labels

    def view(self, number: int) -> str:
        return self._client.issue_view(number).body

    def edit(self, number: int, body: str) -> None:
        self._client.issue_edit(number, body)

    def comment(self, number: int, body: str) -> None:
        self._client.issue_comment(number, body)


def role_of(found: Record) -> str:
    """The broadcast role *found*'s ``TASK.md`` names; refused naming the field and its form when absent or unknown."""
    raw = found.fields.get('broadcast', '')
    if raw in ROLES:
        return raw
    where = (found.dir / 'TASK.md').as_posix()
    role, label = next(iter(ROLES.items()))
    if raw.lstrip('#').isdigit():
        door = (
            f'replace the line `broadcast: {raw}` with `broadcast: {role}` in {where}, and label the issue: '
            f'`forge issue label {raw.lstrip("#")} --add {label}` (a number goes stale when the issue is renumbered)'
        )
    else:
        door = f'add `broadcast: {role}` to {where} (the ONE open issue labeled `{label}` carries the standing orders)'
    said = f'names `broadcast: {raw}`, no role of {sorted(ROLES)}' if raw else 'names no broadcast role'
    msg = (
        f'task {found.slug} {said}, so a ruling has nowhere to be broadcast.\n'
        f'Door: {door}; no `task` verb sets this field (seat/modules are the only TASK.md fields it edits), or '
        'decide without --broadcast'
    )
    raise TaskRefused(msg)


def issue_of(found: Record, broadcast: Broadcast) -> int:
    """The number of the ONE open issue playing *found*'s broadcast role.

    Zero or two carriers are refused by name, and so is one that is also the board (its label, or any label the
    board carries): a broadcast replaces the body it reaches.
    """
    label = ROLES[role_of(found)]
    try:
        number = one_labeled_issue(broadcast.labeled(label), label, f'task {found.slug}')
    except NotOneIssue as none:
        raise TaskRefused(str(none)) from None
    boards = broadcast.labeled(BOARD)
    guarded = {BOARD} | {one for board in boards if board != number for one in broadcast.labels(board)}
    if clash := sorted(guarded & set(broadcast.labels(number))):
        msg = (
            f'task {found.slug}: #{number} carries `{label}` and the board label(s) {", ".join(clash)}: a broadcast '
            f"would replace the board's body.\nDoor: `forge issue label {number} --remove {label}` and put "
            f'`{label}` on the read-only standing-orders issue instead'
        )
        raise TaskRefused(msg)
    return number


def _digest(text: str) -> str:
    return hashlib.sha256(text.replace('\r\n', '\n').rstrip().encode('utf-8')).hexdigest()[:16]


def render(found: Record) -> str:
    """The broadcast body of *found*: its live standing decisions, newest first, ending in the digest marker."""
    journal, replaced = found.journal, superseded(found.journal)
    rows: list[str] = []
    for n, date, text in sorted(journal.decisions, reverse=True):
        if n not in journal.standing or f'D{n}' in replaced:
            continue
        items = sorted((int(c.split(':')[1]), m) for c, m in replaced.items() if c.startswith(f'D{n}:'))
        marks = ''.join(f'; item {i} superseded by D{m}' for i, m in items)
        rows.append(f'- D{n} ({date}{marks}): {text}')
    head = (
        f'# Standing orders of {found.slug}\n\n'
        f'Generated from the {found.slug} journal by `python -m dev_lab.dev.task decide --broadcast`; never edit '
        'by hand. The latest ruling on a topic binds; superseded rows are dropped.\n\n'
    )
    body = head + ('\n'.join(rows) if rows else '(no standing order)')
    return f'{body}\n\n<!-- dev_lab.dev.task broadcast sha256:{_digest(body)} -->\n'


def hand_edited(body: str) -> bool:
    """Whether *body* is not exactly what :func:`render` wrote: no marker, or a digest its text does not match."""
    found = _MARKER.search(body.replace('\r\n', '\n'))
    return found is None or _digest(body.replace('\r\n', '\n')[: found.start()]) != found[1]


def refuse_hand_edit(number: int, body: str) -> None:
    """Refuse a broadcast over a hand-edited body of issue *number*, naming the door; silent when generated."""
    if hand_edited(body):
        msg = (
            f'the #{number} body was edited by hand (its text matches no generated digest), and the journal is its '
            'one source.\nDoor: journal what the hand edit says as a ruling (task decide --standing), then re-run '
            'with --replace-hand-edit to regenerate the body'
        )
        raise TaskRefused(msg)


def publish(found: Record, broadcast: Broadcast, number: int, *, comment: str = '') -> None:
    """Regenerate *found*'s broadcast body on issue *number* (:func:`issue_of`) and post *comment* (when given).

    A forge failure names the rebroadcast.
    """
    refuse_if_dry('the forge broadcast')
    try:
        broadcast.edit(number, render(found))
        if comment:
            broadcast.comment(number, comment)
    except (OSError, RuntimeError, ValueError) as failed:
        latest = f'D{max(n for n, _, _ in found.journal.decisions)}' if found.journal.decisions else 'the journal'
        msg = (
            f'{latest} is journaled, but its #{number} broadcast failed ({failed}).\n'
            f'Door: {REBROADCAST} --task {found.slug} once the forge answers (the body is regenerated from the journal)'
        )
        raise TaskRefused(msg) from failed

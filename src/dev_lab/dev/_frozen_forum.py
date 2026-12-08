"""PROVISIONAL GRANTS (user ruling v1-migration D656): a forum pass lets a frozen change proceed on a task's branch.

A seat's frozen-file change goes to forum for a fast review; when forum finds no problem it JOURNALS its pass in the
task ledger -- the same trust root a ``User-Ruling`` cites -- as a decision opening ``(forum``::

    python -m dev_lab.dev.task --task <task> decide "(forum) pass: <what changed and why it is sound>"

and the change commits on ``pr/<task>/integration`` under the trailer ``Forum-Pass: <task>/D<n>`` (always qualified,
so a promoter reading the trunk's window never guesses the task). That trailer is the PROVISIONAL GRANT: it stands
in for the missing user receipt (:data:`dev_lab.dev.frozen.RECEIPT_FILE`) and for a rows-mode ``User-Ruling`` while
the change is off the trunk. The user's consent is collected afterwards in ONE batch (:data:`BATCH_DOOR`) and gates
ONLY the trunk: :func:`unreceipted` is what ``integrate promote`` refuses on, naming every grant still unsettled. A
whole-file grant is settled by a receipt that verifies for the freeze file the promoted commit holds; a rows grant
by the user's ratification of its forum row (it then reads as a user ruling).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

__all__ = [
    'BATCH_DOOR',
    'DOOR',
    'Grant',
    'grant_problems',
    'grants',
    'integration_task',
    'trunk_of',
    'unreceipted',
    'window_grants',
]

_SLUG: Final = r'[a-z0-9]+(?:-[a-z0-9]+)*'
_TRAILER: Final = re.compile(rf'^Forum-Pass:\s*(?:({_SLUG})/)?D(\d+)\s*$', re.MULTILINE)
#: A journal decision recording a forum pass: ``(forum ...)`` at its start, optionally behind its own id.
FORUM_PASS: Final = re.compile(r'^(D\d+\s+)?\(forum(?=[\s,)])', re.IGNORECASE)
_BRANCH: Final = re.compile(rf'^pr/({_SLUG})/integration$')

DOOR: Final = (
    "forum reviews the change and journals its pass in the task's ledger, "
    '`python -m dev_lab.dev.task --task <task> decide "(forum) pass: <what changed and why it is sound>"`, then the '
    'change commits on pr/<task>/integration with the trailer `Forum-Pass: <task>/D<n>` (user ruling D656: the '
    "user's receipt is collected afterwards in one batch and gates only the move to main)"
)
BATCH_DOOR: Final = (
    "collect the user's consent in ONE batch (user ruling D656), on the task's pr/<task>/integration branch: "
    '`python -m dev_lab.dev.frozen request` (one request for freeze.toml as it stands covers every whole-file '
    'grant), ask the user for the code, `python -m dev_lab.ops.consent grant <request.json> --code <the code>`, '
    '`python -m dev_lab.dev.frozen receipt <credential.json>` and commit freeze.receipt.json; for each rows grant '
    'the user\'s words ratify its forum row, `python -m dev_lab.dev.task --task <task> ratify D<n> --reason "<their '
    'words>" --session <id>`; land it, then promote again'
)


@dataclass(frozen=True, slots=True)
class Grant:
    """One ``Forum-Pass`` trailer: its task (``None``: written bare, which grants nothing) and decision number."""

    task: str | None
    n: int

    def __str__(self) -> str:
        return f'{self.task}/D{self.n}' if self.task else f'D{self.n}'


def grants(messages: Iterable[str]) -> list[Grant]:
    """Every ``Forum-Pass`` trailer in *messages*, in order."""
    return [Grant(m[1], int(m[2])) for text in messages for m in _TRAILER.finditer(text)]


def integration_task(root: Path) -> str | None:
    """The task whose ``pr/<task>/integration`` branch *root* has checked out; ``None`` on any other branch."""
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415 -- the frozen module's git reads

    found = git_or_none(root, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    match = _BRANCH.match(found.decode().strip()) if found else None
    return match[1] if match else None


def _journal(slug: str) -> str:
    from dev_lab.dev import taskledger  # noqa: PLC0415 -- only a grant pays for the ledger
    from dev_lab.dev._frozen_since import ledger_journal  # noqa: PLC0415

    return ledger_journal(taskledger.ledger(), slug)


def _decisions(slug: str, journal: Callable[[str], str]) -> dict[int, str]:
    from dev_lab.dev.taskjournal import scan  # noqa: PLC0415

    return {n: text for n, _, text in scan(journal(slug)).decisions}


def grant_problems(found: Iterable[Grant], journal: Callable[[str], str] = _journal) -> list[str]:
    """Why each grant is not a forum pass (a user ruling outranks one and counts); empty when all are."""
    from dev_lab.dev.taskjournal import USER_RULING  # noqa: PLC0415

    problems: list[str] = []
    for grant in found:
        if grant.task is None:
            problems.append(f'Forum-Pass: {grant} names no task: write it `Forum-Pass: <task>/D{grant.n}`')
            continue
        door = (
            f'`python -m dev_lab.dev.task --task {grant.task} decide "(forum) pass: <what changed and why it is '
            'sound>"` journals one'
        )
        try:
            decisions = _decisions(grant.task, journal)
        except OSError as exc:
            problems.append(f'Forum-Pass: {grant} -- the journal of task {grant.task} cannot be read: {exc}')
            continue
        text = decisions.get(grant.n)
        if text is None:
            problems.append(f'Forum-Pass: {grant} -- task {grant.task} records no decision D{grant.n}: {door}')
        elif not (FORUM_PASS.match(text) or USER_RULING.match(text)):
            problems.append(
                f'Forum-Pass: {grant} is not a forum pass: D{grant.n} reads "{text[:80]}" -- a pass opens '
                f'`(forum`; {door}'
            )
    return problems


def trunk_of(root: Path) -> str | None:
    """*root*'s declared trunk branch name; ``None`` when no declaration can be read."""
    from dev_lab.dev.lanepolicy import load_policy  # noqa: PLC0415

    try:
        return load_policy(root).trunk
    except OSError, ValueError, RuntimeError:
        return None


def window_grants(root: Path) -> list[Grant]:
    """The grants HEAD carries past ``origin/<trunk>``: what still awaits the user's batch receipt.

    Nothing when the trunk is unknown or absent, so a provisional grant never passes where the trunk cannot be told.
    """
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    trunk = trunk_of(root)
    if trunk is None or git_or_none(root, 'rev-parse', '--verify', '-q', f'refs/remotes/origin/{trunk}') is None:
        return []
    log = git_or_none(root, 'log', '--format=%B%x00', 'HEAD', f'^refs/remotes/origin/{trunk}')
    return grants((log or b'').decode('utf-8').split('\0'))


def _at(root: Path, sha: str, path: str) -> bytes | None:
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    return git_or_none(root, 'show', f'{sha}:{path}')


def _repo_at(root: Path, sha: str) -> str | None:
    """The repo name the commit *sha* declares in ``[tool.dev_lab.freeze]``; ``None`` when it opts out."""
    from dev_lab.dev.family import declared_table  # noqa: PLC0415

    manifest = _at(root, sha, 'pyproject.toml')
    try:
        table = declared_table(tomllib.loads(manifest.decode('utf-8')), 'freeze') if manifest else None
    except ValueError:
        return ''
    if table is None:
        return None
    repo = table.get('repo')
    return repo if isinstance(repo, str) else ''


def unreceipted(root: Path, trunk: str | None, sha: str, journal: Callable[[str], str] = _journal) -> list[str]:
    """Every provisional grant in ``trunk..sha`` that still lacks the user's consent, each named; empty to promote.

    Read from the commit *sha* alone, never the working tree: its freeze file and receipt, and the grants of the
    commits it carries past *trunk* (``None``: all of them).
    """
    from dev_lab.dev import frozen  # noqa: PLC0415 -- the freeze judgment
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    repo = _repo_at(root, sha)
    text = _at(root, sha, frozen.FREEZE_FILE)
    if repo is None or text is None:
        return []
    try:
        freeze = frozen.parse(text.decode('utf-8'))
    except ValueError as exc:
        return [f'{frozen.FREEZE_FILE} at {sha[:12]} cannot be read: {exc}']
    receipt = frozen.receipt_problems(repo, text, _at(root, sha, frozen.RECEIPT_FILE), frozen.issuer_key())
    listed = git_or_none(root, 'log', '--format=%H%x01%B%x00', sha, *([f'^{trunk}'] if trunk else []))
    problems: list[str] = []
    for entry in filter(None, (listed or b'').decode('utf-8').split('\0')):
        commit, _, message = entry.strip().partition('\x01')
        if found := grants([message]):
            touched = git_or_none(root, 'diff-tree', '--no-commit-id', '--name-only', '-r', commit) or b''
            problems += _unsettled(
                commit, found, touched.decode().split(), rows=freeze.rows, receipt=receipt, journal=journal
            )
    if receipt and not problems:
        problems.append(f'{frozen.FREEZE_FILE} at {sha[:12]}: {"; ".join(receipt)}')
    return problems


def _unsettled(
    commit: str,
    found: list[Grant],
    paths: list[str],
    *,
    rows: frozenset[str],
    receipt: list[str],
    journal: Callable[[str], str],
) -> list[str]:
    """The grants of one *commit* still unsettled: a whole-file one without a receipt, a rows one unratified."""
    from dev_lab.dev.frozen import FREEZE_FILE  # noqa: PLC0415
    from dev_lab.dev.taskjournal import USER_RULING  # noqa: PLC0415

    in_rows = any(p == r or p.startswith(f'{r}/') for p in paths for r in rows)
    problems: list[str] = []
    for grant in found:
        if FREEZE_FILE in paths and receipt:
            problems.append(f'{commit[:12]} Forum-Pass: {grant} (whole-file): {"; ".join(receipt)}')
        if in_rows:
            try:
                said = _decisions(grant.task, journal).get(grant.n, '') if grant.task else ''
            except OSError as exc:
                said = f'unreadable ledger: {exc}'
            if not USER_RULING.match(said):
                problems.append(f'{commit[:12]} Forum-Pass: {grant} (rows) is not yet ratified by the user')
    return problems

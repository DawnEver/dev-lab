"""PROVISIONAL GRANTS (user ruling v1-migration D656): a forum pass lets a frozen change proceed on a task's branch.

A seat's frozen-file change goes to forum for a fast review; when forum finds no problem it JOURNALS its pass in the
task ledger -- the same trust root a ``User-Ruling`` cites -- as a decision opening ``(forum``::

    python -m dev_lab.dev.task --task <task> decide "(forum) pass: <what changed and why it is sound>"

and the change commits on the task's integration head (:mod:`dev_lab.dev.taskhead`: ``pr/<task>/integration``, or
the ``pr/<task>/integration-<n>`` of its one open PR once an earlier PR closed unmerged) under the trailer
``Forum-Pass: <task>/D<n>`` (always qualified, so a promoter reading the trunk's window never guesses the task).
That trailer is the PROVISIONAL GRANT: it stands in for the missing user receipt
(:data:`dev_lab.dev.frozen.RECEIPT_FILE`) and for a rows-mode ``User-Ruling`` while
the change is off the trunk. The user's consent is collected afterwards in ONE batch (:data:`BATCH_DOOR`) and gates
ONLY the trunk: :func:`unreceipted` is what ``integrate promote`` refuses on, naming every change still unsettled. A
changed ``[frozen]`` row is settled by a receipt covering it (per-row receipts, PROPOSED,
:mod:`dev_lab.dev._frozen_receipts`); a rows grant by the user's ratification of its forum row (it then reads as a
user ruling) or by a receipt covering its rows. Since user ruling D82 it is THE frozen gate: every receipt, pin and
rows citation the commit hooks and break-glass once judged at landing is judged here, once, over the promoted span.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskhead

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from dev_lab.dev._frozen_reads import Reads
    from dev_lab.dev._frozen_receipts import Row
    from dev_lab.dev.frozen import Freeze

__all__ = [
    'BATCH_DOOR',
    'DOOR',
    'Grant',
    'forge_head',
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

DOOR: Final = (
    "forum reviews the change and journals its pass in the task's ledger, "
    '`python -m dev_lab.dev.task --task <task> decide "(forum) pass: <what changed and why it is sound>"`, then the '
    'change commits on pr/<task>/integration with the trailer `Forum-Pass: <task>/D<n>` (user ruling D656: the '
    "user's receipt is collected afterwards in one batch and gates only the move to main)"
)
BATCH_DOOR: Final = (
    "collect the user's consent in ONE batch (user ruling D656), on the task's pr/<task>/integration branch: "
    '`python -m dev_lab.dev.frozen request` (one request names every changed frozen row past the trunk no receipt '
    'covers yet, rows-mode rows included; `--row <path>` asks for some only, so unrelated rows never wait on each '
    'other), ask the user for the code, `python -m dev_lab.ops.consent grant <request.json> --code <the code>`, '
    '`python -m dev_lab.dev.frozen receipt <credential.json>` and commit freeze.receipt.json; or, for a rows grant, '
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
    """The task whose integration head (:mod:`dev_lab.dev.taskhead`) *root* has checked out; ``None`` otherwise.

    ``pr/<task>/integration`` is its task's head offline; a ``pr/<task>/integration-<n>`` is one only while the forge
    names it the head of the task's one open integration PR.
    """
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415 -- the frozen module's git reads

    found = git_or_none(root, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    branch = found.decode().strip() if found else ''
    task = taskhead.task_of(branch)
    if task is None or branch == taskhead.default_head(task):
        return task
    try:
        return task if forge_head(root, task) == branch else None
    except LookupError, OSError, ValueError:
        return None


def forge_head(root: Path, task: str) -> str:
    """*task*'s integration head as the forge reads now (:func:`dev_lab.dev.prheads.task_head`)."""
    from dev_lab.dev.prheads import task_head  # noqa: PLC0415 -- the forge read, paid only off the default head

    return task_head(root, task)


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
    """Every frozen change in ``trunk..sha`` that still lacks the user's consent, of either level (:func:`by_level`)."""
    confirm, notice = by_level(root, trunk, sha, journal)
    return confirm + notice


def by_level(
    root: Path, trunk: str | None, sha: str, journal: Callable[[str], str] = _journal
) -> tuple[list[str], list[str]]:
    """The frozen changes in ``trunk..sha`` the user must confirm, none to promote; then those they are only told.

    What only adds a row or edits a text is told (user ruling 2026-12-25, :mod:`dev_lab.dev._frozen_level`).

    Read from the commit *sha* alone, never the working tree: every ``[frozen]`` row its freeze file changes against
    the fork from *trunk* (``None``: all of them) must be covered by a receipt it holds (per-row receipts,
    :mod:`dev_lab.dev._frozen_receipts`), so several small receipts settle one promotion; a rows-mode change under a
    ``Forum-Pass`` is settled by the user's ratification of its forum row or by a receipt covering its rows.
    """
    from dev_lab.dev import _frozen_receipts, _frozen_rows, _frozen_unreceipted, frozen  # noqa: PLC0415 -- the judgment
    from dev_lab.dev._frozen_reads import Reads  # noqa: PLC0415
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    reads, journal = Reads(root), cache(journal)
    fork = git_or_none(root, 'merge-base', trunk, sha) if trunk else None
    base = fork.decode().strip() if fork else None
    repo, text = _repo_at(root, sha), _at(root, sha, frozen.FREEZE_FILE)
    was = _at(root, base, frozen.FREEZE_FILE) if base and _repo_at(root, base) is not None else None
    if repo is None or text is None:
        if was is None:
            return [], []
        gone = f'{frozen.FREEZE_FILE} is deleted' if text is None else '[tool.dev_lab.freeze] is no longer declared'
        why = f'{_frozen_unreceipted.REMOVES}: {gone} at {sha[:12]}, so nothing the user froze is judged any more'
        return [why], []
    try:
        freeze = frozen.parse(text.decode('utf-8'))
    except ValueError as exc:
        return [f'{frozen.FREEZE_FILE} at {sha[:12]} cannot be read: {exc}'], []
    try:
        before = frozen.parse(was.decode('utf-8')) if was is not None else None
    except ValueError:
        before = None
    receipt, key = _at(root, sha, frozen.RECEIPT_FILE), frozen.issuer_key()
    if _frozen_receipts.is_retired_format(receipt) and _frozen_receipts.freeze_changes(before, freeze):
        return [_frozen_receipts.retired_format_refusal()], []
    held, unread = _frozen_receipts.covered(repo, receipt, key)
    seen = _frozen_unreceipted.ruled(repo, receipt, before, key)
    waits, told = _frozen_unreceipted.entries(reads, (base, sha), held, (before, freeze), seen)
    at = f'{frozen.FREEZE_FILE} at {sha[:12]}'
    problems = [f'{at}: {line}' for line in [*waits, *(unread if waits else ())]]
    cited: set[Row] = _frozen_unreceipted.rows_seen(reads, base, seen) if base and freeze.rows else set()
    touching = _touching(root, trunk, sha, freeze.rows)
    citing = {commit: found for commit, message in touching
              if (found := grants([message])) or _frozen_rows.citations([message])}  # fmt: skip
    for commit, changed in _rows_changed(reads, citing, freeze.rows).items():
        found = citing[commit]
        cited |= changed
        if found:
            problems += _unratified(commit, found, changed=changed, held=held, journal=journal)
    problems += _span_problems(reads, (base, sha), (before, freeze), held, cited)
    return problems, [f'{at}: {line}' for line in told]


def _touching(root: Path, trunk: str | None, sha: str, rows: frozenset[str]) -> list[tuple[str, str]]:
    """Each commit of ``trunk..sha`` touching a rows-mode path, with its message: only those can settle a row."""
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    if not rows:
        return []
    span = [sha, *([f'^{trunk}'] if trunk else [])]
    listed = git_or_none(root, 'log', '--full-history', '--format=%H%x01%B%x00', *span, '--', *sorted(rows))
    found: list[tuple[str, str]] = []
    for entry in filter(str.strip, (listed or b'').decode('utf-8').split('\0')):
        commit, _, message = entry.strip().partition('\x01')
        found.append((commit, message))
    return found


def _span_problems(
    reads: Reads, span: tuple[str | None, str], freezes: tuple[Freeze | None, Freeze], held: set[Row], cited: set[Row]
) -> list[str]:
    """What the commit gates judged at landing before user ruling D82, judged once over the promoted span instead.

    A pinned path the span touches must match its pin at the tip (:func:`dev_lab.dev.frozen.judge`); a RULED
    rows-mode row it changes, uncovered by a receipt, must be in *cited*: the rows, as they now stand, that commits
    carrying a ``User-Ruling`` or ``Forum-Pass`` changed. One citation in the span settles no other commit's row.
    """
    from dev_lab.dev import _frozen_rows, _frozen_unreceipted, frozen  # noqa: PLC0415 -- the freeze judgment
    from dev_lab.dev._frozen_receipts import Row  # noqa: PLC0415 -- the freeze modules import this one
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    (base, sha), (before, freeze) = span, freezes
    diff = git_or_none(reads.root, '-c', 'core.quotepath=off', 'diff', '--name-only', '-z', base or _EMPTY_TREE, sha)
    names = [n for n in (diff or b'').decode('utf-8').split('\0') if n]
    pinned = frozenset({*(before.frozen if before else ()), *freeze.frozen, frozen.RECEIPT_FILE})
    problems: list[str] = []
    if any(_covers(pinned, n) for n in names):
        reads.load(f'{sha}:{path}' for path in freeze.frozen)
        problems += [f'{sha[:12]}: {p}' for p in frozen.judge(freeze, lambda p: _object(reads, sha, p))]
    if not (base and freeze.rows):
        return problems
    changed: dict[Row, str] = {}
    ruled = sorted(n for n in names if n.endswith('.toml') and _covers(freeze.rows, n))
    reads.load(f'{at}:{name}' for name in ruled for at in (base, sha))
    for name in ruled:
        old, new = reads.at(f'{base}:{name}'), reads.at(f'{sha}:{name}')
        texts = (old.decode('utf-8') if old else None, new.decode('utf-8') if new else None)
        changed |= {Row(name, key, digest): need for need, key, digest in _frozen_rows.changes(name, *texts)}
    needs = _frozen_unreceipted.uncited(changed, held, cited)
    return problems + [f'{sha[:12]}: {need} -- {_frozen_rows.DOOR}' for need in needs]


#: git's empty tree: the base of a span with no trunk.
_EMPTY_TREE: Final = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'


def _covers(paths: frozenset[str], name: str) -> bool:
    return any(name == p or name.startswith(f'{p.rstrip("/")}/') for p in paths)


def _object(reads: Reads, sha: str, path: str) -> tuple[str, str] | None:
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    if (found := reads.found(f'{sha}:{path}')) is not None:
        return found
    oid = git_or_none(
        reads.root, 'rev-parse', '--verify', '-q', f'{sha}:{path}'
    )  # a submodule's commit is not held here
    return None if oid is None else ('commit', oid.decode().strip())


def _rows_changed(reads: Reads, commits: Iterable[str], rows: frozenset[str]) -> dict[str, set[Row]]:
    """The RULED rows-mode rows each of *commits* changes against its first parent, as receipt rows."""
    from dev_lab.dev import _frozen_rows  # noqa: PLC0415
    from dev_lab.dev._frozen_receipts import Row  # noqa: PLC0415 -- the freeze modules import this one

    paths = {
        commit: [path for path in changed if path.endswith('.toml') and _covers(rows, path)]
        for commit, changed in reads.changed(list(commits)).items()
    }
    reads.load(f'{at}:{path}' for commit, held in paths.items() for path in held for at in (f'{commit}^', commit))
    found: dict[str, set[Row]] = {}
    for commit, held in paths.items():
        found[commit] = set()
        for path in held:
            old, new = reads.at(f'{commit}^:{path}'), reads.at(f'{commit}:{path}')
            texts = (old.decode('utf-8') if old else None, new.decode('utf-8') if new else None)
            found[commit] |= {Row(path, key, digest) for _, key, digest in _frozen_rows.changes(path, *texts)}
    return found


def _unratified(
    commit: str,
    found: list[Grant],
    *,
    changed: set[Row],
    held: set[Row],
    journal: Callable[[str], str],
) -> list[str]:
    """The rows grants of one *commit* still unsettled: neither ratified by the user nor covered by a receipt."""
    from dev_lab.dev.taskjournal import USER_RULING  # noqa: PLC0415

    if not changed or changed <= held:
        return []
    problems: list[str] = []
    for grant in found:
        try:
            said, unread = _decisions(grant.task, journal).get(grant.n, '') if grant.task else '', ''
        except (OSError, LookupError) as exc:  # LookupError: no ledger clone here, as on every verification account
            said, unread = '', f' as far as this host can tell (its ledger is unreadable: {exc})'
        if not USER_RULING.match(said):
            rest = ', '.join(sorted(map(str, changed - held)))
            problems.append(
                f'{commit[:12]} Forum-Pass: {grant} (rows) is not yet ratified by the user{unread}, nor does a receipt '
                f'cover {rest}'
            )
    return problems

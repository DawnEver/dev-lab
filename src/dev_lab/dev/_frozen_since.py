"""The git reads of :mod:`dev_lab.dev.frozen`: the index, and the row changes a branch carries since its base.

Split from :mod:`dev_lab.dev.frozen` (MODULE-SIZE-ALARM): the judgment of rows-mode paths against the change's
base -- where the change began, the commits it carries, and the citations they hold.
"""

from __future__ import annotations

from subprocess import CalledProcessError, TimeoutExpired
from typing import TYPE_CHECKING, Final

from lab_commons.launch import run
from lab_commons.log import emit

from dev_lab.dev import _frozen_rows

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.frozen import Freeze

__all__ = ['GIT_TIMEOUT_S', 'GitTimedOut', 'change_base', 'git', 'git_or_none', 'row_problems', 'rows_parse']

#: The budget of one git read of the frozen judgment (v1 #3027: a cold `git log` on a busy box overran it).
GIT_TIMEOUT_S: Final = 60


class GitTimedOut(Exception):
    """A git read overran :data:`GIT_TIMEOUT_S`: the judgment is UNKNOWN, never absent (so not a RuntimeError)."""


def git(root: Path, *args: str) -> bytes:
    try:
        done = run(['git', *args], cwd=root, capture_output=True, check=False, timeout=GIT_TIMEOUT_S)
    except TimeoutExpired as expired:
        msg = f'`git {" ".join(args)}` timed out after {GIT_TIMEOUT_S} s in {root}'
        raise GitTimedOut(msg) from expired
    if done.returncode != 0:
        msg = f'git {" ".join(args)} failed in {root}: {done.stderr.decode("utf-8", "replace").strip()}'
        raise RuntimeError(msg)
    return done.stdout


def rows_parse(root: Path, freeze: Freeze) -> list[str]:
    """Every staged TOML file under a rows-mode path that does not parse: the pre-commit judgment of rows."""
    if not freeze.rows:
        return []
    listed = git(root, '-c', 'core.quotepath=off', 'ls-files', '-z', '--', *sorted(freeze.rows)).decode('utf-8')
    paths = [p for p in listed.split('\0') if p.endswith('.toml')]
    found = (_frozen_rows.parse_problem(p, git(root, 'show', f':{p}').decode('utf-8')) for p in paths)
    return [p for p in found if p]


#: git's empty tree: the base of a checkout with no commit.
_EMPTY_TREE: Final = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'


def change_base(root: Path) -> str:
    """Where *root*'s change began, the side whose rows are taken as already judged.

    A merge in progress (``MERGE_HEAD``) begins at its INTEGRATION parent -- the parent that is, or is an ancestor
    of, ``origin/<integration>`` -- so rows integration already landed (and judged) pass and only the rows the branch
    itself changes are judged. Otherwise ``merge-base(HEAD, origin/<integration>)``, else ``HEAD``, else the empty
    tree.
    """
    from dev_lab.dev.checkoutfollow import integration  # noqa: PLC0415 -- only a rows judgment pays for it

    try:
        name = integration(root)
    except CalledProcessError:  # no origin declaration to read: the change is judged since HEAD
        name = None
    upstream = f'refs/remotes/origin/{name}' if name is not None else None
    if upstream is not None and (merging := git_or_none(root, 'rev-parse', '--verify', '-q', 'MERGE_HEAD')):
        for parent in (merging.decode().strip(), 'HEAD'):
            if git_or_none(root, 'merge-base', '--is-ancestor', parent, upstream) is not None:
                return git(root, 'rev-parse', parent).decode().strip()
    tries = [['rev-parse', '--verify', '-q', 'HEAD']]
    if upstream is not None:
        tries.insert(0, ['merge-base', 'HEAD', upstream])
    for args in tries:
        if (found := git_or_none(root, *args)) is not None:
            return found.decode().strip()
    return _EMPTY_TREE


def _branch_log(root: Path, base: str, *, exclude: str | None = None, unpublished: bool = False) -> bytes:
    """The messages of the commits this change carries past *base* (and past *exclude*, the pushed tip, if named).

    Both parents' side of a merge in progress. *unpublished*: only commits no remote-tracking ref holds -- a commit
    merged in from origin was judged under its own branch's task when it was pushed, and its bare ``User-Ruling:
    D<n>`` names THAT task, so judging it against this branch's task refuses a valid ruling.
    """
    if base == _EMPTY_TREE:
        return b''
    tips = ['HEAD']
    if (merging := git_or_none(root, 'rev-parse', '--verify', '-q', 'MERGE_HEAD')) is not None:
        tips.append(merging.decode().strip())
    hidden = [f'^{exclude}'] if exclude else []
    published = ['--not', '--remotes'] if unpublished else []
    return git(root, 'log', '--format=%B%x00', *tips, f'^{base}', *hidden, *published)


def git_or_none(root: Path, *args: str) -> bytes | None:
    try:
        return git(root, *args)
    except RuntimeError:
        return None


def _at(root: Path, ref: str, path: str) -> str | None:
    """*path*'s text at *ref* (``''``: the index); ``None`` when absent there."""
    found = git_or_none(root, 'show', f'{ref}:{path}')
    return None if found is None else found.decode('utf-8')


def _row_of(need: str) -> str:
    """The ``<path> <table> [<identity>]`` a need names, the same from every side of a merge.

    A row without an ``id``/``name`` is labelled by its first key line, i.e. its content on the side compared; that
    content differs per merge parent, so it is dropped here or no parent's need would ever match (a merge resolution
    changing a ruled row passed unjudged).
    """
    head = need.split(' is RULED (', 1)[0].split(' is promoted to RULED (', 1)[0]
    path, _, rest = head.partition(' ')
    table, _, line = rest.partition(' ')
    return head if not line or _frozen_rows.is_identity(line) else f'{path} {table}'


def _merge_made(root: Path, needs: list[str]) -> list[str]:
    """*needs* a merge in progress MAKES: a row the index holds exactly as a parent carries it changes nothing frozen.

    Each parent's rows were judged (under its own ``User-Ruling`` receipt) when that parent was committed, so a fold
    of receipted PRs into a non-integration branch (v1 D558, 2026-12-05) that only brings a parent's rows in needs no
    second receipt; a row the merge resolution itself changes -- differing from EVERY parent -- is still judged.
    """
    merging = git_or_none(root, 'rev-parse', '--verify', '-q', 'MERGE_HEAD')
    if not needs or merging is None:
        return needs
    paths = {need.split(' ', 1)[0] for need in needs}
    for parent in ('HEAD', merging.decode().strip()):
        changed = {
            _row_of(need)
            for path in paths
            for need in _frozen_rows.row_changes(path, _at(root, parent, path), _at(root, '', path))
        }
        needs = [need for need in needs if _row_of(need) in changed]
    return needs


def row_problems(root: Path, freeze: Freeze, message: str | None) -> list[str]:
    """The row changes in *root*'s index since :func:`change_base` that lack a user ruling.

    *message*: the commit's own message, whose citations (with those of ``base..HEAD``) are judged against the task
    journal; ``None`` (the always-on check, where a host may hold no ledger) requires a citation present only.
    """
    if not freeze.rows:
        return []
    base = change_base(root)
    names = git(root, '-c', 'core.quotepath=off', 'diff', '--cached', '--name-only', '-z', base, '--', *freeze.rows)
    needs = [
        need
        for path in sorted(p for p in names.decode('utf-8').split('\0') if p.endswith('.toml'))
        for need in _frozen_rows.row_changes(path, _at(root, base, path), _at(root, '', path))
    ]
    if not (needs := _merge_made(root, needs)):
        return []
    log = _branch_log(root, base)
    cites = _frozen_rows.citations([message or '', *log.decode('utf-8').split('\0')])
    if not cites:
        return needs
    if message is None:
        return []
    # Only the citations this push ADDS are judged: one already on the remote-tracking ref was judged when it was
    # pushed, so a later rename or stale row there is a NOTICE, never a wall on every later commit (v1 D558).
    # A commit a remote ref already holds (merged in from another branch) was judged under ITS branch's task.
    pushed = git_or_none(root, 'rev-parse', '--verify', '-q', '@{u}')
    exclude = pushed.decode().strip() if pushed is not None else None
    new_log = _branch_log(root, base, exclude=exclude, unpublished=True)
    fresh = _frozen_rows.citations([message, *new_log.decode('utf-8').split('\0')])
    old = [cite for cite in cites if cite not in fresh]
    from dev_lab.dev import taskledger, taskpublish  # noqa: PLC0415 -- only a citing commit pays for the ledger

    task = taskledger.task_of(root)
    stale = taskpublish.refresh(taskledger.ledger())  # a ruling landed on origin counts: fetch it first

    def journal(slug: str) -> str:
        # A clone that could not fast-forward still reads a ruling its last-fetched upstream tip holds.
        local = (taskledger.ledger() / slug / 'JOURNAL.md').read_text(encoding='utf-8')
        upstream = git_or_none(taskledger.ledger(), 'show', f'@{{u}}:{slug}/JOURNAL.md')
        return local if upstream is None else f'{local}\n{upstream.decode("utf-8")}'

    branch_task = taskledger.slug_of(task) if task else None
    for notice in _frozen_rows.citation_problems(old, branch_task, journal, stale=stale):
        emit(f'notice (USER-FROZEN-FILES, already pushed, not judged again): {notice}', err=True)
    return _frozen_rows.citation_problems(fresh, branch_task, journal, stale=stale)

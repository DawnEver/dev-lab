"""The git reads of :mod:`dev_lab.dev.frozen`: the index, and the row changes a branch carries since its base.

Split from :mod:`dev_lab.dev.frozen` (MODULE-SIZE-ALARM): the judgment of rows-mode paths against the change's
base -- where the change began, the commits it carries, and the citations they hold.
"""

from __future__ import annotations

from subprocess import CalledProcessError
from typing import TYPE_CHECKING, Final

from lab_commons.launch import run

from dev_lab.dev import _frozen_rows

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.frozen import Freeze

__all__ = ['change_base', 'git', 'git_or_none', 'row_problems', 'rows_parse']


def git(root: Path, *args: str) -> bytes:
    done = run(['git', *args], cwd=root, capture_output=True, check=False, timeout=60)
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


def _branch_log(root: Path, base: str) -> bytes:
    """The messages of the commits this change carries past *base*: both parents' side of a merge in progress."""
    if base == _EMPTY_TREE:
        return b''
    tips = ['HEAD']
    if (merging := git_or_none(root, 'rev-parse', '--verify', '-q', 'MERGE_HEAD')) is not None:
        tips.append(merging.decode().strip())
    return git(root, 'log', '--format=%B%x00', *tips, f'^{base}')


def git_or_none(root: Path, *args: str) -> bytes | None:
    try:
        return git(root, *args)
    except RuntimeError:
        return None


def _at(root: Path, ref: str, path: str) -> str | None:
    """*path*'s text at *ref* (``''``: the index); ``None`` when absent there."""
    found = git_or_none(root, 'show', f'{ref}:{path}')
    return None if found is None else found.decode('utf-8')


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
    if not needs:
        return []
    log = _branch_log(root, base)
    cites = _frozen_rows.citations([message or '', *log.decode('utf-8').split('\0')])
    if not cites:
        return needs
    if message is None:
        return []
    from dev_lab.dev import taskledger, taskpublish  # noqa: PLC0415 -- only a citing commit pays for the ledger

    task = taskledger.task_of(root)
    stale = taskpublish.refresh(taskledger.ledger())  # a ruling landed on origin counts: fetch it first

    def journal(slug: str) -> str:
        # A clone that could not fast-forward still reads a ruling its last-fetched upstream tip holds.
        local = (taskledger.ledger() / slug / 'JOURNAL.md').read_text(encoding='utf-8')
        upstream = git_or_none(taskledger.ledger(), 'show', f'@{{u}}:{slug}/JOURNAL.md')
        return local if upstream is None else f'{local}\n{upstream.decode("utf-8")}'

    return _frozen_rows.citation_problems(cites, taskledger.slug_of(task) if task else None, journal, stale=stale)

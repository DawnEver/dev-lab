"""The git reads of :mod:`dev_lab.dev.frozen`: the index, and the row changes a branch carries since its base.

Split from :mod:`dev_lab.dev.frozen` (MODULE-SIZE-ALARM): the judgment of rows-mode paths against the change's
base -- where the change began, the commits it carries, and the citations they hold.
"""

from __future__ import annotations

from subprocess import CalledProcessError, TimeoutExpired
from typing import TYPE_CHECKING, Final

from lab_commons.launch import run
from lab_commons.log import emit

from dev_lab.dev import _frozen_forum, _frozen_rows
from dev_lab.dev._frozen_receipts import Row, covered, freeze_changes, parse_rows

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.frozen import Freeze

__all__ = [
    'GIT_TIMEOUT_S',
    'GitFailed',
    'GitTimedOut',
    'branch_log',
    'change_base',
    'consent_rows',
    'git',
    'git_or_none',
    'outgrown',
    'row_problems',
    'rows_parse',
]

#: The budget of one git read of the frozen judgment (v1 #3027: a cold `git log` on a busy box overran it).
GIT_TIMEOUT_S: Final = 60


class GitTimedOut(Exception):
    """A git read overran :data:`GIT_TIMEOUT_S`: the judgment is UNKNOWN, never absent (so not a RuntimeError)."""


class GitFailed(RuntimeError):
    """A git read of the judgment exited nonzero: the message holds the command, the checkout and git's own words."""


#: The exits of a process ended from outside, as a shell and Python spell them: SIGKILL and SIGTERM.
_ENDED: Final = frozenset({137, 143, -9, -15})


def unsaid(returncode: int) -> str:
    """Why git exited *returncode* without a word: ended from outside, by the bound around the call, or unknown."""
    if returncode in _ENDED:
        return f'exit {returncode}: ended from outside (the time bound around this command, or a stop), not by git'
    return f'exit {returncode}, no word from git'


def git(root: Path, *args: str) -> bytes:
    try:
        done = run(['git', *args], cwd=root, capture_output=True, check=False, timeout=GIT_TIMEOUT_S)
    except TimeoutExpired as expired:
        msg = f'`git {" ".join(args)}` timed out after {GIT_TIMEOUT_S} s in {root}'
        raise GitTimedOut(msg) from expired
    if done.returncode != 0:
        said = done.stderr.decode('utf-8', 'replace').strip() or unsaid(done.returncode)
        msg = f'`git {" ".join(args)}` failed in {root}: {said}'
        raise GitFailed(msg)
    return done.stdout


def ledger_journal(ledger: Path, slug: str) -> str:
    """*slug*'s JOURNAL.md in the ledger clone at *ledger*, plus its last-fetched upstream copy when one exists.

    A clone that could not fast-forward still reads a ruling its upstream tip holds. The read targets ANOTHER
    repository from inside a hook, so it runs through :func:`dev_lab.dev._task_io.git`: no inherited ``GIT_DIR``.
    """
    from dev_lab.dev._task_io import git as ledger_git  # noqa: PLC0415 -- only a citing commit reads the ledger

    local = (ledger / slug / 'JOURNAL.md').read_text(encoding='utf-8')
    code, upstream = ledger_git(ledger, 'show', f'@{{u}}:{slug}/JOURNAL.md')
    return local if code != 0 else f'{local}\n{upstream}'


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


def branch_log(root: Path, base: str, *, exclude: str | None = None, unpublished: bool = False) -> bytes:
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


def _table_of(need: str) -> tuple[str, str]:
    """The ``(path, table)`` a need names -- never its label's key line, which carries the OLD row's content."""
    path, rest = need.split(' ', 1)
    top = '(top level)'
    return path, top if rest.startswith(top) else rest.split(' ', 1)[0]


def _merge_made(root: Path, needs: list[str]) -> list[str]:
    """*needs* a merge in progress MAKES: a row the index holds exactly as a parent carries it changes nothing frozen.

    Each parent's rows were judged (under its own ``User-Ruling`` receipt) when that parent was committed, so a fold
    of receipted PRs into a non-integration branch (v1 D558, 2026-12-05) that only brings a parent's rows in needs no
    second receipt; a row the merge resolution itself changes -- differing from EVERY parent -- is still judged. The
    table's rows themselves are compared: a need's label names a row by its OLD content, which differs per parent.
    """
    merging = git_or_none(root, 'rev-parse', '--verify', '-q', 'MERGE_HEAD')
    if not needs or merging is None:
        return needs
    paths = {_table_of(need)[0] for need in needs}
    staged = {path: _frozen_rows.tables(_at(root, '', path) or '') for path in paths}
    for parent in ('HEAD', merging.decode().strip()):
        held = {path: _frozen_rows.tables(_at(root, parent, path) or '') for path in paths}
        needs = [need for need in needs if held[(key := _table_of(need))[0]].get(key[1]) != staged[key[0]].get(key[1])]
    return needs


def _receipted(root: Path) -> set[Row]:
    """The rows the staged receipt file covers; none when the repo names none or the file covers nothing."""
    from dev_lab.dev import frozen  # noqa: PLC0415 -- the freeze module imports this one

    try:
        repo = frozen.repo_name(root)
    except ValueError:
        return set()
    return covered(repo, git_or_none(root, 'show', f':{frozen.RECEIPT_FILE}'), frozen.issuer_key())[0]


def row_problems(root: Path, freeze: Freeze, message: str | None) -> list[str]:
    """The row changes in *root*'s index since :func:`change_base` that lack a user ruling or a covering receipt.

    *message*: the commit's own message, whose citations (with those of ``base..HEAD``) are judged against the task
    journal; ``None`` (the always-on check, where a host may hold no ledger) requires a citation present only.
    """
    if not freeze.rows:
        return []
    base = change_base(root)
    names = git(root, '-c', 'core.quotepath=off', 'diff', '--cached', '--name-only', '-z', base, '--', *freeze.rows)
    changed = [
        (need, Row(path, key, digest))
        for path in sorted(p for p in names.decode('utf-8').split('\0') if p.endswith('.toml'))
        for need, key, digest in _frozen_rows.changes(path, _at(root, base, path), _at(root, '', path))
    ]
    if changed:  # a row a per-row receipt covers needs no ruling (PROPOSED, dev_lab.dev._frozen_receipts)
        held = _receipted(root)
        changed = [(need, row) for need, row in changed if row not in held]
    if not (needs := _merge_made(root, [need for need, _ in changed])):
        return []
    log = branch_log(root, base)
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
    new_log = branch_log(root, base, exclude=exclude, unpublished=True)
    fresh = _frozen_rows.citations([message, *new_log.decode('utf-8').split('\0')])
    old = [cite for cite in cites if cite not in fresh]
    from dev_lab.dev import taskledger, taskpublish  # noqa: PLC0415 -- only a citing commit pays for the ledger

    task = taskledger.task_of(root)
    stale = taskpublish.refresh(taskledger.ledger())  # a ruling landed on origin counts: fetch it first

    def journal(slug: str) -> str:
        return ledger_journal(taskledger.ledger(), slug)

    branch_task = taskledger.slug_of(task) if task else None
    for notice in _frozen_rows.citation_problems(old, branch_task, journal, stale=stale):
        emit(f'notice (USER-FROZEN-FILES, already pushed, not judged again): {notice}', err=True)
    return _frozen_rows.citation_problems(fresh, branch_task, journal, stale=stale)


def _consent_base(root: Path) -> str | None:
    """Where the rows awaiting consent began: the fork from ``origin/<trunk>``, else :func:`change_base`.

    From the trunk, so one batch collects every grant past it (D656).
    """
    trunk = _frozen_forum.trunk_of(root)
    found = git_or_none(root, 'merge-base', 'HEAD', f'refs/remotes/origin/{trunk}') if trunk else None
    return found.decode().strip() if found else change_base(root)


def consent_rows(root: Path, freeze: Freeze) -> set[Row]:
    """Every row a receipt may cover in *root*: its change since the trunk, never a pin the trunk already holds.

    *freeze*'s ``[frozen]`` entries that differ from the base's (every entry without a base), and the RULED rows of
    its rows-mode files the working tree changes since the base.
    """
    from dev_lab.dev import frozen  # noqa: PLC0415 -- the freeze module imports this one

    base = _consent_base(root)
    held = git_or_none(root, 'show', f'{base}:{frozen.FREEZE_FILE}') if base else None
    found = freeze_changes(frozen.parse(held.decode('utf-8')) if held is not None else None, freeze)
    if not freeze.rows or not base:
        return found
    listed = git_or_none(root, '-c', 'core.quotepath=off', 'diff', '--name-only', '-z', base, '--', *freeze.rows)
    for path in sorted(p for p in (listed or b'').decode('utf-8').split('\0') if p.endswith('.toml')):
        old = git_or_none(root, 'show', f'{base}:{path}')
        new = (root / path).read_text(encoding='utf-8') if (root / path).is_file() else None
        for _, key, digest in _frozen_rows.changes(path, old.decode('utf-8') if old is not None else None, new):
            found.add(Row(path, key, digest))
    return found


def outgrown(root: Path, asked: object, freeze: Freeze) -> str | None:
    """What of the rows a request *asked* the working change (*freeze* drafted) no longer makes; ``None``: none.

    A grant for a request the change outgrew would approve bytes nobody is changing to: it is refused, never kept.
    """
    if gone := sorted(parse_rows(asked) - consent_rows(root, freeze)):
        return f'the request approves {"; ".join(map(str, gone))}, which the working change no longer makes'
    return None

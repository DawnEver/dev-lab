"""A queued PR head catches up with integration before its merge (v1 D394): clean merges and locks, never code."""

from __future__ import annotations

from pathlib import Path

import pytest
from _ops_fixtures import git

from dev_lab.dev.prcatchup import CatchUp, CatchUpError, catch_up, fold

_HEAD = 'pr/t/feature'
_INTEGRATION = 'integrate/main'


def _commit(work: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (work / name).write_text(text, encoding='utf-8')
        git(work, 'add', name)
    git(work, 'commit', '-qm', message, '--no-verify')
    return git(work, 'rev-parse', 'HEAD')


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of a bare origin holding integration and the PR head, cut from one base."""
    bare = tmp_path / 'origin.git'
    git(tmp_path, 'init', '-q', '--bare', str(bare))
    work = tmp_path / 'work'
    git(tmp_path, 'clone', '-q', str(bare), str(work))
    for key, value in (('user.email', 't@t'), ('user.name', 't'), ('core.autocrlf', 'false')):
        git(work, 'config', key, value)
    git(work, 'checkout', '-qb', _INTEGRATION)
    _commit(work, {'a.py': '1\n2\n3\n4\n5\n', 'uv.lock': 'v1\n'}, 'base')
    git(work, 'push', '-q', 'origin', _INTEGRATION)
    git(work, 'checkout', '-qb', 'scratch-head')
    return work


def _diverge(work: Path, head: dict[str, str], integration: dict[str, str]) -> str:
    """The PR head with *head* pushed, integration moved by *integration*; the head's sha. HEAD left detached."""
    sha = _commit(work, head, 'feat: head')
    git(work, 'push', '-q', 'origin', f'{sha}:refs/heads/{_HEAD}')
    git(work, 'checkout', '-q', _INTEGRATION)
    _commit(work, integration, 'feat: integration')
    git(work, 'push', '-q', 'origin', _INTEGRATION)
    git(work, 'checkout', '-q', '--detach')
    git(work, 'branch', '-D', 'scratch-head')
    return sha


def _fetch(work: Path) -> None:
    git(work, 'fetch', '-q', 'origin')


def _origin_head(work: Path) -> str:
    return git(work, 'ls-remote', 'origin', f'refs/heads/{_HEAD}').split()[0]


def test_a_clean_head_gets_integration_merged_in_and_pushed(clone: Path) -> None:
    head = _diverge(clone, {'a.py': 'one\n2\n3\n4\n5\n'}, {'a.py': '1\n2\n3\n4\nfive\n'})
    done = catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch)
    assert done.conflicts == ()
    assert done.sha != head
    assert git(clone, 'rev-list', '--parents', '-n1', done.sha).split()[1:] == [
        head,
        git(clone, 'rev-parse', f'origin/{_INTEGRATION}'),
    ]
    assert git(clone, 'show', f'{done.sha}:a.py') == 'one\n2\n3\n4\nfive'
    assert _origin_head(clone) == done.sha, 'the caught-up head is what origin holds'


def test_a_lock_conflict_takes_integration_s_side_and_declares_it(clone: Path) -> None:
    head = _diverge(clone, {'uv.lock': 'head\n', 'b.py': 'x\n'}, {'uv.lock': 'integration\n'})
    done = catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch)
    assert done.conflicts == ()
    assert done.taken == ('uv.lock',)
    assert git(clone, 'show', f'{done.sha}:uv.lock') == 'integration'
    assert git(clone, 'show', f'{done.sha}:b.py') == 'x', "the head's own work is kept"
    assert 'uv.lock: one-source --' in git(clone, 'log', '-1', '--format=%B', done.sha)


def test_a_declared_dependency_change_is_relocked_after_taking_integration_s_lock(clone: Path) -> None:
    """D452: the lock is derived -- taken from integration, then relocked so the head's dependency survives.

    PLANTED CONTROL: the same lock conflict without a dependency change is never relocked.
    """
    asked: list[str] = []

    def relock(root: Path, sha: str) -> str:
        asked.append(sha)
        work = git(root, 'commit-tree', f'{sha}^{{tree}}', '-p', sha, '-m', 'build(deps): relock')
        return work.strip()

    head = _diverge(clone, {'uv.lock': 'head\n', 'pyproject.toml': 'dep\n'}, {'uv.lock': 'integration\n'})
    done = catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch, relock=relock)
    assert done.conflicts == ()
    (merged,) = asked
    assert git(clone, 'rev-parse', f'{done.sha}^') == merged, 'the relock rides on the catch-up merge'
    assert _origin_head(clone) == done.sha, 'the relocked head is what origin holds'


def test_a_lock_difference_without_a_dependency_change_is_never_relocked(clone: Path) -> None:
    def relock(_root: Path, sha: str) -> str:
        raise AssertionError(sha)

    head = _diverge(clone, {'uv.lock': 'head\n', 'b.py': 'x\n'}, {'uv.lock': 'integration\n'})
    assert catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch, relock=relock).taken == ('uv.lock',)


def test_a_code_conflict_commits_and_pushes_nothing_and_names_its_paths(clone: Path) -> None:
    """PLANTED CONTROL beside the lock case: the same conflict on code is the owner's to resolve."""
    head = _diverge(clone, {'a.py': 'head\n'}, {'a.py': 'integration\n'})
    done = catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch)
    assert (done.sha, done.conflicts) == (head, ('a.py',))
    assert _origin_head(clone) == head


def test_a_head_already_holding_integration_is_left_as_it_is(clone: Path) -> None:
    sha = _commit(clone, {'b.py': 'x\n'}, 'feat: head')
    git(clone, 'push', '-q', 'origin', f'{sha}:refs/heads/{_HEAD}')
    assert catch_up(clone, _HEAD, sha, _INTEGRATION, fetch=_fetch).sha == sha


_AHEAD = {'a.py': 'one\n2\n3\n4\n5\n'}
_MOVED = {'a.py': '1\n2\n3\n4\nfive\n'}


def test_a_head_checked_out_in_a_clean_worktree_is_fast_forwarded_there(clone: Path) -> None:
    """Every lane branch lives in a worktree: its checkout moves with the ref, files and all."""
    head = _diverge(clone, _AHEAD, _MOVED)
    git(clone, 'branch', _HEAD, head)
    git(clone, 'checkout', '-q', _HEAD)
    done = catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch)
    assert done.sha != head
    assert git(clone, 'rev-parse', 'HEAD') == done.sha
    assert (clone / 'a.py').read_text(encoding='utf-8') == 'one\n2\n3\n4\nfive\n'
    assert git(clone, 'status', '--porcelain', '--untracked-files=no') == ''
    assert _origin_head(clone) == done.sha


def test_a_head_checked_out_in_a_dirty_worktree_is_refused_naming_it(clone: Path) -> None:
    """PLANTED CONTROL: uncommitted work in that checkout is never moved under its owner."""
    head = _diverge(clone, _AHEAD, _MOVED)
    git(clone, 'branch', _HEAD, head)
    git(clone, 'checkout', '-q', _HEAD)
    (clone / 'a.py').write_text('dirty\n', encoding='utf-8')
    with pytest.raises(CatchUpError, match='dirty worktree'):
        catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch)
    assert _origin_head(clone) == head
    assert git(clone, 'rev-parse', _HEAD) == head


def _stale_local(work: Path, head: str, extra: dict[str, str] | None = None) -> str:
    """A local head ahead of origin by an unpushed merge of integration (plus *extra* work); its tip."""
    git(work, 'branch', _HEAD, head)
    git(work, 'checkout', '-q', _HEAD)
    git(work, 'merge', '-q', '--no-ff', '--no-edit', '--no-verify', _INTEGRATION)
    if extra:
        _commit(work, extra, 'feat: local only')
    return git(work, 'rev-parse', 'HEAD')


def _refuse_bare_shas(work: Path) -> None:
    """A pre-push hook standing in for PUBLISH-IS-THE-LOCAL-REF: only a local branch pushed as itself passes."""
    hook = work / '.git' / 'hooks' / 'pre-push'
    hook.write_text(
        '#!/bin/sh\nwhile read local sha remote old; do\n'
        '  [ "$local" = "$remote" ] || { echo "PUBLISH-IS-THE-LOCAL-REF: not $local" >&2; exit 1; }\n'
        'done\n',
        encoding='utf-8',
        newline='\n',
    )
    hook.chmod(0o755)


def test_a_local_head_ahead_only_by_integration_merges_is_built_past_and_pushed_as_itself(clone: Path) -> None:
    """An earlier catch-up merge whose push never happened adds nothing: the local branch moves past it and is pushed.

    The push is the local branch as itself, so the pre-push PUBLISH-IS-THE-LOCAL-REF admits it; a bare sha was refused.
    """
    head = _diverge(clone, _AHEAD, _MOVED)
    _stale_local(clone, head)
    _refuse_bare_shas(clone)
    done = catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch)
    assert git(clone, 'rev-list', '--parents', '-n1', done.sha).split()[1] == head
    assert _origin_head(clone) == done.sha
    assert git(clone, 'rev-parse', _HEAD) == done.sha
    assert git(clone, 'rev-parse', 'HEAD') == done.sha
    assert git(clone, 'status', '--porcelain', '--untracked-files=no') == ''


def test_a_local_head_holding_a_real_change_is_still_refused(clone: Path) -> None:
    """PLANTED CONTROL: a local-only non-merge commit is work origin lacks, so the door stays."""
    head = _diverge(clone, _AHEAD, _MOVED)
    local = _stale_local(clone, head, {'b.py': 'mine\n'})
    with pytest.raises(CatchUpError, match='holds commits origin lacks'):
        catch_up(clone, _HEAD, head, _INTEGRATION, fetch=_fetch)
    assert _origin_head(clone) == head
    assert git(clone, 'rev-parse', _HEAD) == local


def _branch(work: Path, base: str, files: dict[str, str]) -> str:
    """A commit on *base* changing *files*; HEAD left detached."""
    git(work, 'checkout', '-q', '--detach', base)
    return _commit(work, files, 'feat: branch')


def test_fold_builds_a_combined_tree_by_plumbing_alone(clone: Path) -> None:
    """``forge land --batch``'s tree: each head folded onto the last, no checkout moved, no hook asked."""
    base = git(clone, 'rev-parse', _INTEGRATION)
    one = _branch(clone, base, {'a.py': 'one\n2\n3\n4\n5\n', 'uv.lock': 'one\n'})
    two = _branch(clone, base, {'a.py': '1\n2\n3\n4\nfive\n', 'uv.lock': 'two\n'})
    git(clone, 'checkout', '-q', '--detach', base)
    first = fold(clone, base, one)
    both = fold(clone, first.sha, two)
    assert both.conflicts == ()
    assert both.taken == ('uv.lock',)
    assert git(clone, 'rev-list', '--parents', '-n1', both.sha).split()[1:] == [first.sha, two]
    assert git(clone, 'show', f'{both.sha}:a.py') == 'one\n2\n3\n4\nfive'
    assert git(clone, 'show', f'{both.sha}:uv.lock') == 'one', "the batch-so-far's lock is kept whole"
    assert git(clone, 'rev-parse', 'HEAD') == base, 'no checkout moved'


def test_fold_returns_a_real_conflict_and_commits_nothing(clone: Path) -> None:
    base = git(clone, 'rev-parse', _INTEGRATION)
    one = _branch(clone, base, {'a.py': 'one\n2\n3\n4\n5\n'})
    two = _branch(clone, base, {'a.py': 'uno\n2\n3\n4\n5\n'})
    first = fold(clone, base, one)
    clash = fold(clone, first.sha, two)
    assert clash == CatchUp(first.sha, conflicts=('a.py',))

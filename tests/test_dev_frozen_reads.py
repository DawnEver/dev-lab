"""One promotion's git reads, each kind in one process (:mod:`dev_lab.dev._frozen_reads`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import commit, git_out
from _forge_fake import run_git

from dev_lab.dev._frozen_reads import Reads


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    run_git(tmp_path, 'init', '-q', '-b', 'main')
    run_git(tmp_path, 'config', 'user.email', 't@t')
    run_git(tmp_path, 'config', 'user.name', 't')
    commit(tmp_path, 'a.toml', 'x = "one"\n')
    commit(tmp_path, 'b c.toml', 'y = 1\n')
    commit(tmp_path, 'a.toml', 'x = "two"\n')
    return tmp_path


class _Counted(Reads):
    """The reads, and the git verb of each process they start."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.started: list[str] = []

    def _git(self, *args: str, stdin: bytes = b'') -> bytes:
        self.started.append(args[0])
        return super()._git(*args, stdin=stdin)


def _sha(root: Path, name: str) -> str:
    return git_out(root, 'rev-parse', name).strip()


def test_many_objects_are_read_in_one_process_and_once(repo: Path) -> None:
    reads = _Counted(repo)
    reads.load(['HEAD:a.toml', 'HEAD^:a.toml', 'HEAD:b c.toml', 'HEAD:gone.toml', _sha(repo, 'HEAD:a.toml')])
    assert reads.at('HEAD:a.toml') == b'x = "two"\n' == reads.at(_sha(repo, 'HEAD:a.toml'))
    assert reads.at('HEAD:b c.toml') == b'y = 1\n'
    assert reads.at('HEAD:gone.toml') is None
    assert reads.found('HEAD:gone.toml') is None
    assert reads.found('HEAD:a.toml') == ('blob', _sha(repo, 'HEAD:a.toml'))
    assert reads.started == ['cat-file']


def test_the_paths_of_commits_come_from_one_process_and_a_merge_has_none(repo: Path) -> None:
    run_git(repo, 'checkout', '-q', '-b', 'lane', 'HEAD^')
    commit(repo, 'c.toml', 'z = 1\n')
    run_git(repo, 'checkout', '-q', 'main')
    run_git(repo, 'merge', '-q', '--no-ff', '-m', 'join', 'lane')
    merge, last, first = _sha(repo, 'HEAD'), _sha(repo, 'HEAD^1'), _sha(repo, 'HEAD~3')
    reads = _Counted(repo)
    found = reads.changed([merge, last, first, _sha(repo, 'lane')])
    assert found == {merge: [], last: ['a.toml'], first: ['a.toml'], _sha(repo, 'lane'): ['c.toml']}
    assert reads.started == ['diff-tree']
    assert Reads(repo).changed([]) == {}


def test_a_word_s_writer_is_the_newest_commit_that_changed_how_often_it_stands(
    repo: Path,
) -> None:
    """PLANTED CONTROL: a later commit that moves the line without changing the count wrote nothing."""
    wrote = _sha(repo, 'HEAD')[:7]
    commit(repo, 'a.toml', '# moved\nx = "two"\n')
    commit(repo, 'a.toml', 'x = "two"\n# moved\n')
    reads = _Counted(repo)
    found = reads.writers(['HEAD'], 'a.toml', {'"two"', '"one"', '"never"'})
    assert set(found) == {'"two"', '"one"'}
    assert all(f', {wrote}' in said and said.endswith(': a.toml') for said in found.values()), found
    assert reads.started == ['log']

"""The train's stacking guard (v1 #1 67469, 67561): a stacked member is admitted only declared and ordered.

A member built on another open PR passes only when that PR is in the same train, earlier, and the member declares
``builds on #N``. Real git; the open PRs are planted.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git

from dev_lab.dev.trainbuild import TrainRefused, train_build, train_tree
from dev_lab.dev.trainnative import NativeSeam
from dev_lab.dev.trainstack import OpenPull, guard

_BASE = 'origin/integrate/main'
_NO_NATIVE = NativeSeam(identity=lambda _tree: None, installed=lambda _tree: None, rebuild=lambda _tree: 0)


def _stack(tmp_path: Path) -> tuple[Path, str, str]:
    """``(clone, head of #374, head of #479)``: #479 is cut from #374's unlanded head."""
    _, work = clone_pair(tmp_path)
    first = advance(work, 'pr/demo/a', 'a.txt', 'a\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{first}:refs/heads/pr/demo/b')
    run_git(work, 'fetch', '-q', 'origin')
    second = advance(work, 'pr/demo/b', 'b.txt', 'b\n')
    return work, first, second


def test_an_undeclared_stack_is_refused_by_name(tmp_path: Path) -> None:
    work, first, second = _stack(tmp_path)
    pulls = [OpenPull(374, first, ''), OpenPull(479, second, 'no declaration')]
    said = guard(work, _BASE, [(374, first), (479, second)], pulls)
    assert '#479 is stacked on #374 (#479 does not declare "builds on #374")' in said
    assert 'Door: land #374 first' in said


def test_a_stack_on_a_pr_outside_the_train_is_refused(tmp_path: Path) -> None:
    work, first, second = _stack(tmp_path)
    pulls = [OpenPull(374, first, ''), OpenPull(479, second, 'builds on #374')]
    assert '#479 is stacked on #374 (#374 is not in this train)' in guard(work, _BASE, [(479, second)], pulls)


def test_a_declared_correctly_ordered_stack_is_admitted(tmp_path: Path) -> None:
    work, first, second = _stack(tmp_path)
    pulls = [OpenPull(374, first, ''), OpenPull(479, second, 'Builds on #374.')]
    assert guard(work, _BASE, [(374, first), (479, second)], pulls) == ''


def test_a_declared_stack_ordered_late_is_refused(tmp_path: Path) -> None:
    work, first, second = _stack(tmp_path)
    pulls = [OpenPull(374, first, ''), OpenPull(479, second, 'builds on #374')]
    assert '#479 is stacked on #374 (#374 is ordered after it)' in guard(
        work, _BASE, [(479, second), (374, first)], pulls
    )


def test_the_builder_refuses_before_any_merge(tmp_path: Path) -> None:
    work, first, second = _stack(tmp_path)

    def make(root: Path, name: str, branch: str, base: str) -> str:
        tree = train_tree(root, name.removeprefix('train-'))
        run_git(root, 'worktree', 'add', '-q', '-b', branch, str(tree), base)
        return f'made     {tree}'

    pulls = [OpenPull(374, first, ''), OpenPull(479, second, '')]
    with pytest.raises(TrainRefused, match='stacking guard'):
        train_build(work, 't1', [(374, 'pr/demo/a'), (479, 'pr/demo/b')], task='demo', resolutions={}, make=make,
                    native=_NO_NATIVE, pulls=pulls)  # fmt: skip
    tree = train_tree(work, 't1')
    assert git_out(tree, 'rev-parse', 'HEAD') == git_out(work, 'rev-parse', _BASE), 'nothing was merged'

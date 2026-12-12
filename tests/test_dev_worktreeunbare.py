"""``dev_lab.dev.worktreeunbare`` -- a linked worktree of a repo whose shared config says core.bare=true runs git."""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

import pytest

from dev_lab.dev import githooks, worktreeunbare


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, encoding='utf-8', check=False)  # noqa: S607


@pytest.fixture
def bare_shared(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / 'repo'
    _git(tmp_path, 'init', '-q', str(repo))
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'i')
    tree = repo / '.claude' / 'worktrees' / 'lane'
    assert _git(repo, 'worktree', 'add', '-q', '--detach', str(tree)).returncode == 0
    _git(repo, 'config', 'core.bare', 'true')
    _git(repo, 'config', 'extensions.worktreeConfig', 'true')  # lab-commons: with it, a tree reads the shared flag
    return repo, tree


def test_a_shared_bare_config_gets_a_per_worktree_override(
    bare_shared: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    repo, tree = bare_shared
    assert _git(tree, 'status').returncode != 0  # the defect: no git command runs in the new worktree
    worktreeunbare.unbare(tree)
    assert 'core.bare' in capsys.readouterr().err
    assert _git(tree, 'status').returncode == 0
    assert _git(repo, 'config', '--get', 'extensions.worktreeConfig').stdout.strip() == 'true'
    worktreeunbare.unbare(tree)  # idempotent and quiet once fixed
    assert capsys.readouterr().err == ''


def test_a_non_bare_repo_is_left_alone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / 'repo'
    _git(tmp_path, 'init', '-q', str(repo))
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'i')
    tree = repo / 'lane'
    _git(repo, 'worktree', 'add', '-q', '--detach', str(tree))
    worktreeunbare.unbare(tree)
    worktreeunbare.unbare(repo)  # a main checkout: no gitdir file, nothing to do
    assert capsys.readouterr().err == ''
    assert _git(repo, 'config', '--get', 'extensions.worktreeConfig').returncode != 0


def test_a_raw_git_worktree_add_is_unbared_by_the_post_checkout_row(
    bare_shared: tuple[Path, Path], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """B44: a raw ``git worktree add`` reaches no dev-lab door, only post-checkout: its row writes the override.

    The row's notice names the door that repairs a tree the row did not reach.
    """
    rows = tomllib.loads((Path(githooks.__file__).parent / 'base.toml').read_text(encoding='utf-8'))
    assert ['python', '-m', 'dev_lab.dev.worktreeunbare'] in [row['run'] for row in rows['post-checkout']]
    _repo, tree = bare_shared
    monkeypatch.chdir(tree)
    assert worktreeunbare.main([]) == 0
    said = capsys.readouterr().err
    assert 'dev_lab.dev.dep --bootstrap' in said
    assert _git(tree, 'status').returncode == 0

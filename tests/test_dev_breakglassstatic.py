"""OWNER-DAG and DECLARED-LAYOUT at break-glass (user ruling 2026-12-02): the trial-merge tree is judged before merge.

Planted: a head adding an undeclared import edge is refused naming file, rule and door; a head adding an undeclared
directory is refused likewise; a clean head is admitted; a repo declaring neither table is unaffected.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import breakglassstatic
from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.forgegates import static_walls

_GIT = shutil.which('git') or 'git'
_BASE = {
    'pyproject.toml': '[project]\nname = "pkg"\n',
    'layout.toml': '[layout]\n"." = [".toml"]\n"src" = []\n"src/pkg" = [".py"]\n"src/pkg/alpha" = [".py"]\n'
    '"src/pkg/beta" = [".py"]\n"tests" = [".py"]\n"scratch" = []\n".claude" = []\n"docs-src" = []\n"output" = []\n',
    'dependencies.toml': '[python.owners]\nalpha = []\nbeta = ["alpha"]\n',
    'src/pkg/__init__.py': '',
    'src/pkg/alpha/__init__.py': '',
    'src/pkg/beta/__init__.py': 'from pkg.alpha import x\n',
}


def _git(root: Path, *args: str) -> str:
    done = subprocess.run([_GIT, *args], cwd=root, check=True, capture_output=True, text=True, encoding='utf-8')
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A declared repo on main (its origin/main), checked out on a PR branch."""
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    for rel, text in _BASE.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding='utf-8')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, 'commit', '-qm', 'base')
    _git(tmp_path, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _git(tmp_path, 'switch', '-qc', 'pr/x/y')
    return tmp_path


def _commit(root: Path, rel: str, text: str) -> str:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding='utf-8')
    _git(root, 'add', rel)
    _git(root, 'commit', '-qm', f'change {rel}')
    return _git(root, 'rev-parse', 'HEAD')


def _walls(root: Path, head: str, monkeypatch: pytest.MonkeyPatch) -> list:
    monkeypatch.setattr(breakglassstatic, 'fetch_origin', lambda _root: None)
    return static_walls(root, PullRequest(7, 'x', 'open', '', 'u', 'a', 'pr/x/y', 'main', head_sha=head))


def test_an_owner_dag_violation_refuses_break_glass(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = _commit(repo, 'src/pkg/alpha/__init__.py', 'from pkg.beta import y\n')
    (wall,) = _walls(repo, head, monkeypatch)
    assert wall.rule == 'OWNER-DAG'
    assert 'src/pkg/alpha/__init__.py' in wall.cause
    assert 'dependencies.toml' in wall.door
    assert 'receipt' in wall.door


def test_a_layout_violation_refuses_break_glass(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = _commit(repo, 'junk/notes.txt', 'x\n')
    (wall,) = _walls(repo, head, monkeypatch)
    assert wall.rule == 'DECLARED-LAYOUT'
    assert 'junk/' in wall.cause
    assert 'layout.toml' in wall.door


def test_the_trial_merge_is_judged_not_the_head_alone(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A violation landed on the base after the branch forked still shows: the merged tree is what lands."""
    head = _commit(repo, 'src/pkg/beta/b.py', '')
    _git(repo, 'switch', '-q', 'main')
    _commit(repo, 'src/pkg/alpha/__init__.py', 'from pkg.beta import y\n')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    (wall,) = _walls(repo, head, monkeypatch)
    assert wall.rule == 'OWNER-DAG'


def test_a_clean_head_is_admitted(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _walls(repo, _commit(repo, 'src/pkg/beta/b.py', 'from pkg.alpha import z\n'), monkeypatch) == []


def test_a_repo_declaring_neither_table_is_unaffected(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / 'dependencies.toml').unlink()
    (repo / 'layout.toml').unlink()
    assert _walls(repo, _commit(repo, 'junk/notes.txt', 'x\n'), monkeypatch) == []

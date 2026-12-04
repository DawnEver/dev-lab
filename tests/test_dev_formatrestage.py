"""Format-then-restage: ruff formats the STAGED Python and restages it, never touching an unstaged edit.

A file whose index and worktree differ (partially staged) is refused by name: restaging it would commit the edit
the author kept out of the commit.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev.formatrestage import main

_GIT = shutil.which('git') or 'git'

_UGLY = b'x=[1,2 ,3]\n'
_FORMATTED = b'x = [1, 2, 3]\n'


def _git(root: Path, *args: str) -> str:
    return subprocess.run([_GIT, *args], cwd=root, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'core.autocrlf', 'false')
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_a_staged_file_is_formatted_and_restaged(repo: Path) -> None:
    (repo / 'a.py').write_bytes(_UGLY)
    _git(repo, 'add', 'a.py')
    assert main(['a.py']) == 0
    assert (repo / 'a.py').read_bytes() == _FORMATTED
    assert _git(repo, 'show', ':a.py').encode() == _FORMATTED, 'the formatted bytes are what is staged'


def test_an_unnamed_unstaged_file_is_never_touched(repo: Path) -> None:
    (repo / 'a.py').write_bytes(_FORMATTED)
    (repo / 'b.py').write_bytes(_UGLY)
    _git(repo, 'add', 'a.py')
    assert main(['a.py']) == 0
    assert (repo / 'b.py').read_bytes() == _UGLY
    assert _git(repo, 'diff', '--cached', '--name-only').split() == ['a.py']


def test_a_partially_staged_file_is_refused_by_name_and_left_alone(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / 'a.py').write_bytes(_UGLY)
    _git(repo, 'add', 'a.py')
    (repo / 'a.py').write_bytes(_UGLY + b'y=2\n')
    assert main(['a.py']) == 1
    assert (repo / 'a.py').read_bytes() == _UGLY + b'y=2\n'
    assert _git(repo, 'show', ':a.py').encode() == _UGLY
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert 'a.py:2: partially staged' in out, 'the refusal names the file and the first unstaged line'
    assert 'git add a.py' in out, 'the refusal names its door'

"""RATCHET-MERGES-BY-MINIMUM: two lanes lowering the TYPES-RATCHET record merge to the per-owner minimum, no hand."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import hook_install, ratchetmerge

_GIT = shutil.which('git') or 'git'
_HEAD = '[[tool.dev_lab.hooks.pre-push]]\nid = "admission"\nrun = ["python", "-m", "x"]\nalways_run = true\n\n'
_TABLE = '[tool.dev_lab.typecheck.errors]\n'


def _pyproject(windows: str, linux: str = 'linux = {dev = 9, tests = 9}', tail: str = 'x = 1') -> str:
    return f'{_HEAD}[tool.other]\n{tail}\ny = 1\nz = 1\nw = 1\n\n{_TABLE}windows = {{{windows}}}\n{linux}\n'


def test_a_conflict_confined_to_the_record_takes_the_per_owner_minimum() -> None:
    text = (
        f'{_TABLE}<<<<<<< ours\nwindows = {{dev = 5, tests = 7, a = 1}}\n'
        '=======\nwindows = {dev = 6, tests = 3, b = 2}\n>>>>>>> theirs\n'
    )
    assert ratchetmerge.resolve(text) == f'{_TABLE}windows = {{dev = 5, tests = 3, a = 1, b = 2}}\n'


def test_a_diff3_base_section_is_skipped() -> None:
    text = (
        f'{_TABLE}<<<<<<< o\nlinux = {{dev = 5}}\n||||||| b\nlinux = {{dev = 8}}\n'
        f'=======\nlinux = {{dev = 6}}\n>>>>>>> t\n'
    )
    assert ratchetmerge.resolve(text) == f'{_TABLE}linux = {{dev = 5}}\n'


@pytest.mark.parametrize(
    'text',
    [
        '[tool.other]\n<<<<<<< o\nwindows = {dev = 5}\n=======\nwindows = {dev = 6}\n>>>>>>> t\n',
        f'{_TABLE}<<<<<<< o\nwindows = {{dev = 5}}\nx = 1\n=======\nwindows = {{dev = 6}}\n>>>>>>> t\n',
    ],
    ids=['outside-the-table', 'a-non-record-line'],
)
def test_any_other_conflict_is_left_for_a_person(text: str) -> None:
    assert ratchetmerge.resolve(text) is None


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # The installed stage shims are not the subject: only the merge driver is.
    quiet = ['-c', f'core.hooksPath={(repo.parent / "no-hooks").as_posix()}']
    return subprocess.run(
        [_GIT, '-C', str(repo), *quiet, *args], capture_output=True, text=True, encoding='utf-8', check=False
    )


def _commit(repo: Path, text: str, message: str) -> None:
    (repo / 'pyproject.toml').write_text(text, encoding='utf-8', newline='\n')
    _git(repo, 'add', '-A')
    assert (
        _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', message, '--no-verify').returncode == 0
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    (root / '.gitattributes').write_text(f'{ratchetmerge.ATTRIBUTE_LINE}\n', encoding='utf-8')
    _commit(root, _pyproject('dev = 10, tests = 10'), 'base')
    hook_install.install(root)
    return root


def test_two_lanes_lowering_the_record_merge_with_no_hand(repo: Path) -> None:
    """PLANTED CONTROL: without the driver config git conflicts on the line; with it the merge is clean."""
    _git(repo, 'checkout', '-qb', 'a')
    _commit(repo, _pyproject('dev = 8, tests = 10', tail='x = 2'), 'a lowers dev')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, _pyproject('dev = 10, tests = 4'), 'main lowers tests')
    plain = _git(repo, '-c', f'merge.{ratchetmerge.DRIVER}.driver=false', 'merge-tree', '--write-tree', 'main', 'a')
    assert plain.returncode == 1
    done = _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'merge', '--no-verify', '-q', 'a')
    assert done.returncode == 0, done.stdout + done.stderr
    assert (repo / 'pyproject.toml').read_text(encoding='utf-8') == _pyproject('dev = 8, tests = 4', tail='x = 2')


def test_another_conflict_in_the_file_stays_a_conflict(repo: Path) -> None:
    _git(repo, 'checkout', '-qb', 'a')
    _commit(repo, _pyproject('dev = 8, tests = 10', tail='x = 2'), 'a')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, _pyproject('dev = 10, tests = 4', tail='x = 3'), 'main')
    done = _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'merge', '--no-verify', '-q', 'a')
    assert done.returncode != 0
    text = (repo / 'pyproject.toml').read_text(encoding='utf-8')
    assert '<<<<<<<' in text
    assert 'windows = {dev = 8, tests = 4}' in text

"""The tree steps as tests: each step's own command, its words when red, and nothing it does not cover."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from test_dev_buildidentity import _git, _repo

from dev_lab.dev import _typecheck_room
from dev_lab.dev.famtests import treesteps
from dev_lab.dev.famtests.treesteps import STEPS, TreeStepFailed, argv_of, assert_the_tree_step_passes
from dev_lab.dev.typecheck import platform_key

if TYPE_CHECKING:
    from pathlib import Path


def test_the_steps_are_those_of_verify_and_the_types_are_this_platforms(tmp_path: Path) -> None:
    assert STEPS == ('ruff check .', 'ruff format --check .', 'typos', 'pyright')
    assert argv_of(tmp_path, 'typos') == [sys.executable, '-m', 'dev_lab.dev.spelling']
    assert argv_of(tmp_path, 'pyright')[2:] == ['dev_lab.dev.typecheck', '--platform', platform_key()]


def test_a_red_step_raises_with_its_own_words_and_a_clean_one_passes(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / 'a.py').write_text('x = 1\n', encoding='utf-8')
    _git(root, 'add', 'a.py')
    assert_the_tree_step_passes(root, 'ruff check .')
    (root / 'a.py').write_text('print(undefined_name)\n', encoding='utf-8')
    with pytest.raises(TreeStepFailed, match=r'(?s)again: .*-m ruff check.*undefined_name'):
        assert_the_tree_step_passes(root, 'ruff check .')


def test_a_step_that_dies_without_a_word_is_red(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(treesteps._door, 'run', lambda *_a, **_k: SimpleNamespace(returncode=2, stdout=''))
    with pytest.raises(TreeStepFailed, match=r'exited 2 '):
        assert_the_tree_step_passes(tmp_path, 'pyright')


def test_a_job_of_the_scheduler_claims_nothing_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The scheduler holds the job to what it asked; PLANTED CONTROL: outside one the box is asked."""
    asked: list[str] = []
    monkeypatch.setattr(_typecheck_room, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(_typecheck_room, 'hold', lambda *_a, **_k: asked.append('box') or _Claim())
    monkeypatch.setenv('SLURM_JOB_ID', '17')
    with _typecheck_room.room(tmp_path, 'linux', 60):
        assert asked == []
    monkeypatch.delenv('SLURM_JOB_ID')
    with _typecheck_room.room(tmp_path, 'linux', 60):
        assert asked == ['box']


class _Claim:
    def __enter__(self) -> None: ...

    def __exit__(self, *_exc: object) -> None: ...

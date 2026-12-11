"""FAMILY-KEY-DECLARED: a required family key hosts-config main lacks refuses; an unreached family file skips, warned.

Every family file here is a fixture in a local git pair (an origin and its clone): no network.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev.famtests.familykeys import (
    UNREACHED,
    FamilyKeysUndeclared,
    FamilyKeyUnchecked,
    assert_family_keys_declared,
)

if TYPE_CHECKING:
    from pathlib import Path

_GIT = shutil.which('git') or 'git'
DECLARED = '[storage]\nobjects = "r:b"\nobjects_cap = "20 GiB"\n'
RUNS_ONLY = '[storage]\nruns = "r:b"\n'


def _git(cwd: Path, *argv: str) -> None:
    done = subprocess.run(
        [_GIT, '-c', 'user.name=t', '-c', 'user.email=t@t', *argv],
        cwd=cwd, check=False, capture_output=True, text=True, encoding='utf-8', timeout=120,
    )  # fmt: skip
    assert done.returncode == 0, f'{argv}: {done.stderr}'


def _clone(tmp_path: Path, main: str, local: str) -> Path:
    """A clone whose origin/main holds *main* as family.toml and whose checkout holds *local*."""
    origin = tmp_path / 'origin'
    origin.mkdir()
    _git(origin, 'init', '-q', '-b', 'main')
    (origin / 'family.toml').write_text(main, encoding='utf-8')
    _git(origin, 'add', 'family.toml')
    _git(origin, 'commit', '-q', '-m', 'family')
    _git(tmp_path, 'clone', '-q', str(origin), 'clone')
    clone = tmp_path / 'clone'
    (clone / 'family.toml').write_text(local, encoding='utf-8')
    return clone


def test_a_key_main_declares_passes_even_when_the_checkout_lags(tmp_path: Path) -> None:
    """PLANTED CONTROL for the refusal below: main is what is read, not the stale checkout."""
    assert_family_keys_declared(clone=_clone(tmp_path, DECLARED, RUNS_ONLY))


def test_a_required_key_main_lacks_refuses_naming_it_and_the_order(tmp_path: Path) -> None:
    clone = _clone(tmp_path, RUNS_ONLY, DECLARED)
    with pytest.raises(FamilyKeysUndeclared, match=r'storage\.objects, storage\.objects_cap .*origin/main.*first'):
        assert_family_keys_declared(clone=clone)


def test_an_unfetchable_main_reads_the_local_checkout(tmp_path: Path) -> None:
    clone = _clone(tmp_path, DECLARED, RUNS_ONLY)
    _git(clone, 'remote', 'set-url', 'origin', str(tmp_path / 'gone'))
    with pytest.raises(FamilyKeysUndeclared, match='local hosts-config checkout'):
        assert_family_keys_declared(clone=clone)


def test_no_reachable_family_file_skips_with_one_warning_naming_the_cause(tmp_path: Path) -> None:
    with pytest.warns(FamilyKeyUnchecked, match='no hosts-config clone') as said, pytest.raises(UNREACHED):
        assert_family_keys_declared(clone=tmp_path / 'absent')
    assert len(said) == 1

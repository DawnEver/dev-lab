"""The train's environment and native steps: a REUSED lock-identical venv, a rebuild keyed on build identity, cargo.

Real git worktrees; a donor's venv is planted as a directory with an interpreter file and the env stamp
(:mod:`dev_lab.dev.venvfollow`), so no environment is built. The native seam is a fake: the build-identity lane
plugs the real one in through :class:`~dev_lab.dev.trainnative.NativeSeam`.
"""

from __future__ import annotations

import os
from pathlib import Path

from _branch_repos import clone_pair
from _forge_fake import run_git

from dev_lab.dev.trainnative import CargoCounts, NativeSeam, donor, native_step, parse_cargo, train_venv
from dev_lab.dev.venvfollow import ENV_STAMP, env_key
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import POINTER, is_link


def _plant_venv(checkout: Path, *, native: str | None = None) -> Path:
    """A published-looking venv in *checkout*: its interpreter file and the stamp of its env key."""
    env = checkout / POINTER
    python = env.joinpath(*VENV_LAYOUTS[os.name][1:])
    python.parent.mkdir(parents=True)
    python.write_bytes(b'')
    (env / ENV_STAMP).write_text(env_key(checkout), encoding='utf-8')
    if native is not None:
        (env / 'native').write_text(native, encoding='utf-8')
    return env


def _seam(identity: str | None, rebuilt: list[Path] | None = None) -> NativeSeam:
    def installed(checkout: Path) -> str | None:
        stamp = checkout / POINTER / 'native'
        return stamp.read_text(encoding='utf-8') if stamp.is_file() else None

    def rebuild(tree: Path) -> int:
        (rebuilt if rebuilt is not None else []).append(tree)
        return 0

    return NativeSeam(identity=lambda _tree: identity, installed=installed, rebuild=rebuild)


def _trees(tmp_path: Path) -> tuple[Path, Path, Path]:
    """``(main clone, donor worktree, train worktree)`` at one commit: lock-identical."""
    _, work = clone_pair(tmp_path)
    donor_tree, train = tmp_path / 'donor', tmp_path / 'train'
    run_git(work, 'worktree', 'add', '-q', '--detach', str(donor_tree), 'origin/main')
    run_git(work, 'worktree', 'add', '-q', '--detach', str(train), 'origin/main')
    return work, donor_tree, train


def test_a_lock_identical_venv_is_reused_by_link_not_rebuilt(tmp_path: Path) -> None:
    work, donor_tree, train = _trees(tmp_path)
    env = _plant_venv(donor_tree, native='id-1')
    made: list[Path] = []
    assert train_venv(work, _seam('id-1'), make=lambda tree: made.append(tree) or 0)(train) == 0
    assert not made, 'nothing is bootstrapped when a donor exists'
    assert is_link(train / POINTER)
    assert (train / POINTER).resolve() == env.resolve()


def test_no_donor_when_the_lock_or_the_native_identity_differs(tmp_path: Path) -> None:
    work, donor_tree, train = _trees(tmp_path)
    _plant_venv(donor_tree, native='id-1')
    assert donor(work, train, _seam('id-2')) is None, 'a donor built at another native identity is no donor'
    (train / 'uv.lock').write_text('other\n', encoding='utf-8')
    assert donor(work, train, _seam('id-1')) is None, 'a lock that differs is no donor'
    made: list[Path] = []
    assert train_venv(work, _seam('id-1'), make=lambda tree: made.append(tree) or 0)(train) == 0
    assert made == [train], 'without a donor the tree builds its own'


def test_native_rebuilds_only_when_the_identity_differs(tmp_path: Path) -> None:
    _, _, train = _trees(tmp_path)
    _plant_venv(train, native='id-1')
    rebuilt: list[Path] = []
    assert native_step(train, _seam('id-1', rebuilt)) == ''
    assert native_step(train, _seam(None, rebuilt)) == '', 'a tree with no native builds none'
    assert not rebuilt
    assert native_step(train, _seam('id-2', rebuilt)) == ''
    assert rebuilt == [train]


def test_a_reused_venv_is_never_rebuilt_into(tmp_path: Path) -> None:
    work, donor_tree, train = _trees(tmp_path)
    _plant_venv(donor_tree, native='id-1')
    train_venv(work, _seam('id-1'))(train)
    rebuilt: list[Path] = []
    said = native_step(train, _seam('id-2', rebuilt))
    assert 'reused donor' in said
    assert not rebuilt


def test_cargo_output_is_counted() -> None:
    tested = (
        'test result: ok. 4 passed; 1 failed; 2 ignored; 0 measured\ntest result: ok. 1 passed; 0 failed; 0 ignored'
    )
    linted = 'a.rs:1:2: warning: x\nb.rs:3:4: warning: y\nc.rs:5:6: error: z\nwarning: `k` generated 2 warnings'
    assert parse_cargo(tested, linted) == CargoCounts(passed=5, failed=1, ignored=2, warnings=2, errors=1)

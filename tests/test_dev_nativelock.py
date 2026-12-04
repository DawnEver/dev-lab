"""A native build resolves its crates from the committed ``Cargo.lock`` (``--locked``), never fresh."""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_fake import run_git

from dev_lab.dev import nativelock

WORKSPACE = '[workspace]\nmembers = ["a"]\n'


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    run_git(root, 'init', '-q', '-b', 'main')
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    run_git(root, 'add', '.')
    run_git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m', 'x')
    return root


def test_a_build_runs_cargo_locked_through_maturin() -> None:
    assert nativelock.LOCKED_ENV == {'MATURIN_PEP517_ARGS': '--locked'}


def test_a_repo_tracking_its_lock_is_admitted(tmp_path: Path) -> None:
    root = _repo(tmp_path, {'rust/Cargo.toml': WORKSPACE, 'rust/Cargo.lock': 'version = 4\n'})
    assert nativelock.refusal(root) is None
    nativelock.refuse(root)


def test_a_pure_python_repo_is_admitted(tmp_path: Path) -> None:
    assert nativelock.refusal(_repo(tmp_path, {'pyproject.toml': '[project]\nname = "x"\n'})) is None


def test_an_untracked_lock_is_refused_naming_cause_and_door(tmp_path: Path) -> None:
    root = _repo(tmp_path, {'rust/Cargo.toml': WORKSPACE})
    said = nativelock.refusal(root)
    assert said is not None
    assert 'rust/Cargo.lock' in said
    assert 'untracked' in said
    assert 'commit' in said
    with pytest.raises(nativelock.UnlockedNative):
        nativelock.refuse(root)


def test_a_gitignored_lock_is_refused_as_ignored(tmp_path: Path) -> None:
    root = _repo(tmp_path, {'Cargo.toml': WORKSPACE, '.gitignore': 'Cargo.lock\n'})
    (root / 'Cargo.lock').write_text('version = 4\n', encoding='utf-8')
    said = nativelock.refusal(root)
    assert said is not None
    assert 'gitignored' in said
    assert "'Cargo.lock'" in said or ' Cargo.lock ' in said

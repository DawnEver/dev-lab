"""CLONE-REMOVE: a whole redundant clone goes only through its door, and only when nothing in it is unique.

Real git (a bare origin and its clone). PLANTED CONTROLS: a clone with ONE unpushed commit is never removed; nor
one with an untracked file, a stash, a live holder or a machine-file ``[repos]`` row naming it; a clone with none of
those, approved, is gone with its linked worktree, and the line echoes the user's words.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest
from _branch_repos import clone_pair
from _forge_fake import run_git
from lab_commons.census import Process

from dev_lab.dev import cloneremove
from dev_lab.dev.liverun import Census


def _clone(tmp_path: Path) -> Path:
    _origin, work = clone_pair(tmp_path)
    run_git(work, 'checkout', '-q', '-B', 'integrate/main', 'origin/integrate/main')
    return work


def _remove(
    clone: Path,
    *,
    approved: str = 'user 2026-11-19: drop the redundant clone',
    census: Census = tuple,
    declared: Mapping[str, str] | None = None,
) -> tuple[int, str]:
    return cloneremove.remove(clone, approved, census=census, declared={} if declared is None else declared)


def test_a_clean_pushed_clone_is_removed_with_its_worktrees_and_the_words_recorded(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    run_git(
        clone,
        'worktree',
        'add',
        '-q',
        '-b',
        'pr/t/x',
        str(clone / '.claude' / 'worktrees' / 'x'),
        'origin/integrate/main',
    )
    code, line = _remove(clone)
    assert code == 0, line
    assert not clone.exists()
    assert 'approved: "user 2026-11-19: drop the redundant clone"' in line


def test_one_unpushed_commit_keeps_the_clone(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    (clone / 'u.txt').write_text('u\n', encoding='utf-8')
    run_git(clone, 'add', 'u.txt')
    run_git(clone, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m', 'u')
    code, line = _remove(clone)
    assert code == 1
    assert clone.is_dir(), 'PLANTED: an unpushed commit is never removed'
    assert 'integrate/main' in line
    assert 'on no remote' in line


def test_untracked_work_keeps_the_clone(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    (clone / 'new.txt').write_text('n\n', encoding='utf-8')
    code, line = _remove(clone)
    assert code == 1
    assert clone.is_dir()
    assert 'uncommitted' in line


def test_a_stash_keeps_the_clone(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    (clone / 'README.md').write_text('changed\n', encoding='utf-8')
    run_git(clone, '-c', 'user.name=t', '-c', 'user.email=t@t', 'stash', '-q')
    code, line = _remove(clone)
    assert code == 1
    assert clone.is_dir()
    assert 'stash' in line


def test_a_live_holder_keeps_the_clone(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    holder = Process(4242, 1, 'python', 'python -m x', 60.0, str(clone))
    code, line = _remove(clone, census=lambda: (holder,))
    assert code == 1
    assert clone.is_dir()
    assert '4242' in line


def test_a_declared_consumer_keeps_the_clone(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    code, line = _remove(clone, declared={'repos.thing': str(clone)})
    assert code == 1
    assert clone.is_dir()
    assert 'repos.thing' in line


def test_no_words_no_removal(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    code, _line = _remove(clone, approved='  ')
    assert code == 1
    assert clone.is_dir()


def test_a_linked_worktree_is_refused(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    path = clone / '.claude' / 'worktrees' / 'y'
    run_git(clone, 'worktree', 'add', '-q', '-b', 'pr/t/y', str(path), 'origin/integrate/main')
    code, line = _remove(path)
    assert code == 1
    assert path.is_dir()
    assert '.git' in line


def _plain(
    path: Path,
    home: Path,
    *,
    approved: str = 'user: drop the stray venv',
    bases: list[Path] | None = None,
    **declared: str,
) -> tuple[int, str]:
    return cloneremove.remove_plain(path, approved, census=tuple, declared=declared, home=home, bases=bases or [])


def test_a_plain_directory_is_removed_with_its_size_and_the_words_recorded(tmp_path: Path) -> None:
    plain = tmp_path / 'plain'
    (plain / 'Lib').mkdir(parents=True)
    (plain / 'Lib' / 'x.py').write_text('x' * 10, encoding='utf-8')
    code, line = _plain(plain, tmp_path)
    assert code == 0, line
    assert not plain.exists()
    assert '"bytes": 10' in line
    assert 'approved: "user: drop the stray venv"' in line


def test_a_plain_directory_goes_through_the_one_door(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plain = tmp_path / 'plain'
    plain.mkdir()
    monkeypatch.setattr(Path, 'home', staticmethod(lambda: tmp_path))
    code, line = _remove(plain)
    assert code == 0, line
    assert not plain.exists()


def test_a_directory_holding_a_git_is_refused(tmp_path: Path) -> None:
    nested = tmp_path / 'plain' / 'deep' / 'repo'
    (nested / '.git').mkdir(parents=True)
    code, line = _plain(tmp_path / 'plain', tmp_path)
    assert code == 1
    assert nested.is_dir(), 'PLANTED: a nested checkout is never removed'
    assert '.git' in line


def test_tracked_files_of_a_checkout_are_refused(tmp_path: Path) -> None:
    clone = _clone(tmp_path)
    (clone / 'sub').mkdir()
    (clone / 'sub' / 'f.txt').write_text('f\n', encoding='utf-8')
    run_git(clone, 'add', 'sub/f.txt')
    code, line = _plain(clone / 'sub', tmp_path)
    assert code == 1
    assert (clone / 'sub' / 'f.txt').is_file()
    assert 'tracked' in line


def test_a_declared_repo_root_is_refused(tmp_path: Path) -> None:
    plain = tmp_path / 'plain'
    plain.mkdir()
    code, line = cloneremove.remove_plain(
        plain, 'ok', census=tuple, declared={'repos.thing': str(plain)}, home=tmp_path
    )
    assert code == 1
    assert plain.is_dir()
    assert 'repos.thing' in line


def test_outside_home_and_a_filesystem_root_are_refused(tmp_path: Path) -> None:
    plain = tmp_path / 'plain'
    plain.mkdir()
    code, line = _plain(plain, tmp_path / 'elsewhere')
    assert code == 1
    assert plain.is_dir()
    assert 'outside' in line
    root = Path(plain.anchor)
    code, line = _plain(root, root)
    assert code == 1
    assert 'filesystem root' in line


def test_a_directory_under_a_declared_storage_base_is_removed(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    store = lab / 'repo' / 'lane-output' / 'lane' / 'store'
    store.mkdir(parents=True)
    (store / 'rows.bin').write_bytes(b'x' * 64)
    code, line = _plain(store, tmp_path / 'home', approved='user: delete the runaway store', bases=[lab])
    assert code == 0, line
    assert not store.exists()
    assert '64 bytes' in line


def test_a_storage_base_itself_is_refused(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    lab.mkdir()
    code, line = _plain(lab, tmp_path / 'home', bases=[lab])
    assert code == 1
    assert lab.is_dir()
    assert 'storage base' in line


def test_storage_bases_read_the_folder_each_root_lives_under(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    roots = {
        'venvs': f'{lab.as_posix()}/{{repo}}/venvs',
        'uv_cache': f'{lab.as_posix()}/uv-cache',
        'odd': tmp_path.anchor,
    }
    assert cloneremove.storage_bases({'storage': {'roots': roots}}) == [lab]
    assert cloneremove.storage_bases({}) == []


def test_no_words_no_plain_removal(tmp_path: Path) -> None:
    (tmp_path / 'plain').mkdir()
    code, _line = _plain(tmp_path / 'plain', tmp_path, approved=' ')
    assert code == 1
    assert (tmp_path / 'plain').is_dir()


def test_missing_approved_flag_is_refused(tmp_path: Path) -> None:
    (tmp_path / 'plain').mkdir()
    with pytest.raises(SystemExit):
        cloneremove.main([str(tmp_path / 'plain')])
    assert (tmp_path / 'plain').is_dir()

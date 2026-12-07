"""DISK-FULL: a write that failed for want of space is ONE named refusal naming the volume, its holders and the door."""

from __future__ import annotations

import errno
import os
import sqlite3
import subprocess
from pathlib import Path
from typing import Final

import pytest
from _venv_fake import built_env
from lab_commons.census import Process

from dev_lab.dev import _dep_network, dep, diskfull, venvcurrent, verify
from dev_lab.dev.venvpointer import HOME


class _WinFull(OSError):
    winerror = 112  # ERROR_DISK_FULL, as Windows sets it


_FULL: Final = 'database or disk is full'


def _write() -> None:
    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def _chained() -> BaseException:
    """A full volume two levels down, as a publish that failed on it raises."""
    try:
        try:
            _write()
        except OSError as low:
            msg = 'publish failed'
            raise RuntimeError(msg) from low
    except RuntimeError as high:
        return high
    return AssertionError()


@pytest.mark.parametrize(
    'exc',
    [
        OSError(errno.ENOSPC, 'No space left on device'),
        _WinFull('There is not enough space on the disk'),
        sqlite3.OperationalError(_FULL),
        _chained(),
        ExceptionGroup('seats', [ValueError('x'), OSError(errno.ENOSPC, 'full')]),
    ],
    ids=['enospc', 'winerror-112', 'sqlite-full', 'chained', 'group'],
)
def test_every_shape_of_a_full_volume_is_caught(exc: BaseException) -> None:
    assert diskfull.caused(exc)


@pytest.mark.parametrize('exc', [OSError(errno.EACCES, 'denied'), ValueError('no'), RuntimeError('database locked')])
def test_another_failure_is_not_a_full_disk(exc: BaseException) -> None:
    assert not diskfull.caused(exc)


def _family(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A main checkout with a stale published env and an abandoned build, the build worktree beside it."""
    root = tmp_path / 'repo'
    for name in ('a-20261101T000000Z', 'a-20261102T000000Z', 'a-20261103T000000Z'):
        built_env(root / HOME / name)
    venvcurrent.publish(root, root / HOME / 'a-20261103T000000Z', census=list)
    stale = root / HOME / 'a-20261101T000000Z'
    (stale / 'payload').write_bytes(b'x' * 100)
    kit = root / HOME / 'a-20261104T000000Z'
    kit.mkdir()
    (kit / 'payload').write_bytes(b'x' * 1000)
    kit.with_name(kit.name + venvcurrent.BUILDING).write_text('99999', encoding='utf-8')
    return root, stale, kit


def test_the_refusal_names_the_volume_its_free_space_the_holders_and_the_door(tmp_path: Path) -> None:
    root, stale, kit = _family(tmp_path)
    said = diskfull.refusal(OSError(errno.ENOSPC, 'No space left on device'), root, census=tuple)
    assert said.startswith('DISK-FULL:'), said
    assert 'No space left on device' in said
    assert ' free' in said
    assert str(kit) in said, 'the abandoned build is the largest holder'
    assert str(stale) in said
    assert said.index(str(kit)) < said.index(str(stale)), 'largest first'
    assert '-m dev_lab.dev.venvprune --apply' in said
    assert str(tmp_path) in said, 'the door is aimed at the family directory'
    assert 'TEMP' in said, 'the other holders are named too'
    assert kit.is_dir(), 'naming is not removing'


def test_a_dep_run_that_hits_enospc_refuses_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _stale, _kit = _family(tmp_path)

    def full(*_args: object, **_kw: object) -> int:
        _write()
        return 0

    monkeypatch.setattr(dep, '_run', full)
    assert dep.main(['--sync', '--root', str(root)], census=tuple) == 1
    err = capsys.readouterr()
    said = err.out + err.err
    assert 'REFUSED: DISK-FULL:' in said, said
    assert 'Traceback' not in said


def test_a_child_that_printed_a_full_disk_reaches_the_same_refusal() -> None:
    def run(argv: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 2, 'error: failed to write: No space left on device (os error 28)\n')

    with pytest.raises(diskfull.DiskFull) as raised:
        _dep_network.run_change(['uv', 'sync', '--locked'], run=run, timeout=60, cwd=None, environment=None)
    assert diskfull.caused(raised.value)
    assert 'No space left on device' in str(raised.value)


def test_a_build_prunes_abandoned_kits_before_anything_else_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _stale, kit = _family(tmp_path)
    seen: list[bool] = []

    def record(*_args: object, **_kw: object) -> int:
        seen.append(kit.exists())
        return 0

    monkeypatch.setattr(dep, '_run', record)
    assert dep.main(['--sync', '--root', str(root)], census=tuple) == 0
    assert seen == [False], 'the abandoned kit was gone before the build started'


def test_a_dry_run_prunes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _stale, kit = _family(tmp_path)
    monkeypatch.setattr(dep, '_run', lambda *_a, **_k: 0)
    assert dep.main(['--sync', '--dry-run', '--root', str(root)], census=tuple) == 0
    assert kit.is_dir()


def test_a_live_build_is_never_pruned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _stale, kit = _family(tmp_path)
    kit.with_name(kit.name + venvcurrent.BUILDING).write_text('4242', encoding='utf-8')
    alive = (Process(4242, 0, 'uv.exe', 'uv sync', 60.0, str(tmp_path)),)
    monkeypatch.setattr(dep, '_run', lambda *_a, **_k: 0)
    assert dep.main(['--sync', '--root', str(root)], census=lambda: alive) == 0
    assert kit.is_dir()


def test_a_verify_run_that_hits_enospc_refuses_by_name_and_is_inconclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _stale, kit = _family(tmp_path)
    monkeypatch.setattr(verify, 'project_root', lambda: root)

    def full(_argv: list[str] | None) -> int:
        raise sqlite3.OperationalError(_FULL)

    monkeypatch.setattr(verify, '_main', full)
    assert verify.main([]) == verify.EXIT_CODES[verify.Conclusion.INCONCLUSIVE]
    err = capsys.readouterr()
    said = err.out + err.err
    assert 'DISK-FULL:' in said, said
    assert str(kit) in said


@pytest.mark.parametrize(
    'said',
    [
        'fatal: could not write new index file: No space left on device',
        'error: unable to write file src/a.py: There is not enough space on the disk.',
    ],
    ids=['posix', 'windows'],
)
def test_a_tree_write_that_ran_out_of_space_names_the_volume_and_the_tree_doors(tmp_path: Path, said: str) -> None:
    """A worktree add or checkout died on ENOSPC: the volume, its free space, and the doors that free trees."""
    shown = diskfull.tree_refusal(said, tmp_path)
    assert shown.startswith(f'{diskfull.RULE}: ')
    assert said.strip() in shown
    assert tmp_path.resolve().anchor in shown
    assert ' free of ' in shown
    assert '-m dev_lab.dev.worktrees --prune' in shown
    assert '--reap-orphans' in shown


def test_a_tree_failure_that_is_not_a_full_volume_names_nothing(tmp_path: Path) -> None:
    assert diskfull.tree_refusal("fatal: a branch named 'x' already exists", tmp_path) == ''

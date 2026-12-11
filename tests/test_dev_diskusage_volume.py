"""The free space dev-lab reports is the volume holding the PATH, never its drive letter (FSLogix profile disks)."""

from __future__ import annotations

import errno
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

from dev_lab.dev import diskfull, diskusage


class _Disk(NamedTuple):
    total: int
    used: int
    free: int


_GIB = 2**30


def _two_volumes(path: Path) -> Callable[[object], _Disk]:
    """A fake disk_usage: *path* sits on a full 58 GiB profile disk; its drive root has 237 GiB free."""
    anchor = Path(path.anchor)

    def usage(where: object) -> _Disk:
        if Path(str(where)) == anchor:
            return _Disk(500 * _GIB, 263 * _GIB, 237 * _GIB)
        return _Disk(58 * _GIB, 58 * _GIB, 0)

    return usage


def test_a_path_on_its_own_volume_names_both_volumes(tmp_path: Path) -> None:
    said = diskusage.volume_text(tmp_path, usage=_two_volumes(tmp_path))
    assert said.startswith(f'the volume holding {tmp_path} has 0.00 GiB free of 58.00 GiB'), said
    assert f'{tmp_path.anchor} itself has 237.00 GiB free' in said, said


def test_a_path_on_its_drive_root_names_one_volume(tmp_path: Path) -> None:
    said = diskusage.volume_text(tmp_path, usage=lambda _p: _Disk(100 * _GIB, 40 * _GIB, 60 * _GIB))
    assert said == f'the volume holding {tmp_path} has 60.00 GiB free of 100.00 GiB', said


def test_an_unmeasurable_volume_says_why(tmp_path: Path) -> None:
    def broken(_p: object) -> _Disk:
        msg = 'device not ready'
        raise OSError(msg)

    assert 'free space unmeasured: device not ready' in diskusage.volume_text(tmp_path, usage=broken)


def test_the_disk_full_refusal_measures_the_path_not_the_drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, 'disk_usage', _two_volumes(tmp_path))
    said = diskfull.refusal(OSError(errno.ENOSPC, 'No space left on device'), tmp_path, census=tuple)
    assert f'the volume holding {tmp_path} has 0.00 GiB free' in said, said
    assert 'itself has 237.00 GiB free' in said, said


def test_largest_lists_the_top_directories_by_bytes_read_only(tmp_path: Path) -> None:
    for name, size in (('small', 10), ('big', 1000), ('mid', 100)):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'f').write_bytes(b'x' * size)
    (tmp_path / 'loose.txt').write_bytes(b'x' * 5)
    rows = diskusage.largest(tmp_path, top=2)
    assert [(p.name, n) for p, n in rows] == [('big', 1000), ('mid', 100)]
    assert (tmp_path / 'small' / 'f').is_file(), 'reporting removes nothing'

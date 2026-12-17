"""The GC's store side: a manifest is known by its shape, and the declared store reads through its re-hashing fetch."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

import pytest

from dev_lab.dev import oraclegcstore
from dev_lab.dev.oraclegcstore import ObjectStore, members_of

A, B = 'a' * 64, 'b' * 64


@pytest.mark.parametrize(
    ('data', 'members'),
    [
        (b'{"capture_receipt.json":"' + B.encode() + b'","characteristic_row.json":"' + A.encode() + b'"}', (A, B)),
        (b'{\n  "row.json": "' + A.encode() + b'"\n}', (A,)),
        (b'{}', ()),
        (b'{"row.json": "' + A.encode() + b'", "torque": 1.5}', ()),
        (b'["' + A.encode() + b'"]', ()),
        (b'\xff\xfe not text', ()),
        (b'see ' + A.encode(), ()),
    ],
)
def test_a_manifest_is_a_json_object_of_sha256s(data: bytes, members: tuple[str, ...]) -> None:
    assert members_of(data) == members


class PlantedObjects:
    """A planted ``RcloneObjects``: fetch writes the planted bytes and records the lock it was handed."""

    remote, rclone = 'planted:', ('rclone',)

    def __init__(self) -> None:
        """No fetch yet."""
        self.locks: list[Collection[str]] = []

    def fetch(self, sha256: str, dest: Path, *, lock: Collection[str]) -> Path:
        self.locks.append(lock)
        dest.write_bytes(sha256.encode())
        return dest


def test_the_declared_store_reads_through_its_fetch_with_the_roots_as_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    planted = PlantedObjects()
    monkeypatch.setattr(oraclegcstore, 'lock_objects', lambda _tree: planted)
    assert ObjectStore(tmp_path).read(A, {A, B}) == A.encode()
    assert planted.locks == [{A, B}]


def test_no_declared_store_is_refused_by_its_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(oraclegcstore, 'lock_objects', lambda _tree: None)
    with pytest.raises(SystemExit, match=r'\[storage\] objects'):
        ObjectStore(tmp_path).files()

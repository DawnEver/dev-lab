"""A LOCKED DOCUMENT'S ROW NAMES ITS OWNING MODULE, never a task or seat (D506; dev_lab.dev.famtests.moduleowners)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import floors
from dev_lab.dev.famtests.moduleowners import DOOR, assert_owners_name_modules, owner_problems

_MAP = """
[[item]]
id = "EU-001"
owner = "src/pkg/models/geometry"

[[item]]
id = "EU-002"
owner = "geometry-assembly"
parts = [{ part = "x", owner = "G-1" }]

[table]
owner = "rust/crates/models"
"""


def _map(tmp_path: Path) -> Path:
    path = tmp_path / 'maps' / 'inventory.toml'
    path.parent.mkdir()
    path.write_text(_MAP, encoding='utf-8')
    return path


def test_a_task_or_seat_name_in_an_owner_is_refused_naming_the_row_and_the_door(tmp_path: Path) -> None:
    read, found = owner_problems([_map(tmp_path)], key='owner', root=tmp_path)
    assert read == 4, 'every owner value is read, nested ones included'
    assert found == [
        f'maps/inventory.toml: row EU-002: owner = "geometry-assembly" names a task or seat: {DOOR}',
        f'maps/inventory.toml: row EU-002.parts[0]: owner = "G-1" names a task or seat: {DOOR}',
    ]
    assert DOOR == 'owner names the module path; the task is derived from TASK.md modules (D506)'


def test_the_assertion_names_every_offender_and_holds_a_floor(tmp_path: Path) -> None:
    path = _map(tmp_path)
    with pytest.raises(AssertionError, match=r'2 row owner\(s\) name a task or seat') as caught:
        assert_owners_name_modules(paths=[path], key='owner', root=tmp_path, floor=4)
    assert 'EU-002.parts[0]' in str(caught.value)
    path.write_text('[[item]]\nid = "A"\nowner = "src/pkg/a"\n', encoding='utf-8')
    assert_owners_name_modules(paths=[path], key='owner', root=tmp_path, floor=1)
    with pytest.raises(floors.FloorUnmet):
        assert_owners_name_modules(paths=[path], key='owner', root=tmp_path, floor=2)

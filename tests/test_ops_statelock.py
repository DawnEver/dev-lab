"""The role lock names its holder while held, and a status read never waits on it (#1427)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from dev_lab.ops.statelock import StateBusy, exclusive, holder_record


def test_the_holder_is_recorded_while_held_and_forgotten_on_release(tmp_path: Path) -> None:
    with exclusive(tmp_path, what='break-glass merge'):
        record = json.loads(holder_record(tmp_path).read_text(encoding='utf-8'))
        assert record['what'] == 'break-glass merge'
        assert {'pid', 'created', 'since', 'host'} <= record.keys()
    assert not holder_record(tmp_path).exists()


def test_a_busy_lock_names_its_holder_what_it_does_and_the_door(tmp_path: Path) -> None:
    # flock and msvcrt lock per open file, so a second open in this process meets the lock as another holder would.
    with exclusive(tmp_path, what='break-glass tick'):
        with pytest.raises(StateBusy) as busy, exclusive(tmp_path, what='break-glass merge', wait_s=0.05):
            pass
        assert holder_record(tmp_path).exists()  # the refused session never removed the holder's record
    said = str(busy.value)
    assert 'break-glass tick' in said
    assert f'pid {os.getpid()}' in said
    assert 'wait' in said
    assert 'cannot go stale' in said
    assert str(tmp_path) not in said  # the message reaches an ssh caller: never the private state path


def test_a_record_whose_pid_is_gone_is_called_stale(tmp_path: Path) -> None:
    from dev_lab.ops import statelock  # noqa: PLC0415

    holder_record(tmp_path).write_text(
        json.dumps({'pid': 2**22 + 7, 'created': 1, 'since': '2026-12-03T00:00:00+00:00', 'what': 'tick', 'host': 'x'}),
        encoding='utf-8',
    )
    said = statelock.busy_message(tmp_path, 60.0)
    assert 'stale' in said
    assert 'tick' in said


def test_an_unrecorded_holder_still_names_the_door(tmp_path: Path) -> None:
    from dev_lab.ops import statelock  # noqa: PLC0415

    said = statelock.busy_message(tmp_path, 60.0)
    assert 'unrecorded' in said
    assert 'wait' in said

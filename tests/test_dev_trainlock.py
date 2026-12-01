"""The train's lock and stop (v1 #1 67251): one train per repository, and ``forge train stop`` ends its WHOLE tree.

A REAL process tree: a parent python that starts a sleeping child stands for a train loop and its git children.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import lab_commons.launch as _door
import pytest
from _branch_repos import clone_pair
from lab_commons.proc import pid_alive

from dev_lab.dev.trainlock import TrainBusy, hold, holder, lock_path, stop

_TREE = (
    'import subprocess, sys, time\n'
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
    'print(child.pid, flush=True)\n'
    'time.sleep(120)\n'
)


def test_stop_kills_the_recorded_train_and_its_children_and_says_what_it_left(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    parent = _door.popen([sys.executable, '-c', _TREE], stdout=subprocess.PIPE, text=True, encoding='utf-8')
    try:
        assert parent.stdout is not None
        child = int(parent.stdout.readline())
        said: list[str] = []
        with hold(work, 't1', tmp_path / 'train-t1', pid=parent.pid):
            with (
                pytest.raises(
                    TrainBusy, match=r'train t1 \(pid \d+.*Door: wait for it, or python -m dev_lab.dev.forge'
                ),
                hold(work, 't2', tmp_path / 'train-t2'),
            ):
                pass
            assert stop(work, say=said.append, state=lambda name: f'train {name}: merged #41') == 0
        assert not pid_alive(child), 'the child dies with its train'
        assert not pid_alive(parent.pid)
        assert holder(work) is None, 'the lock goes with the stopped train'
        assert any('killed' in line and str(child) in line for line in said), said
        assert 'train t1: merged #41' in ' '.join(said)
        assert any('nothing was closed or deleted' in line for line in said)
    finally:
        parent.kill()


def test_a_dead_holders_lock_is_taken_over(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    done = _door.popen([sys.executable, '-c', 'pass'])
    done.wait()
    lock_path(work).write_text(json.dumps({'pid': done.pid, 'name': 'old', 'tree': 'x'}), encoding='utf-8')
    found = holder(work)
    assert found is not None
    assert found.name == 'old'
    with hold(work, 'new', tmp_path / 'y'):
        found = holder(work)
        assert found is not None
        assert found.name == 'new'

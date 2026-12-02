"""``dev_lab.dev.reap`` over REAL processes: a planted orphan is reported and stopped, its neighbours are spared.

Three sleepers are planted, each carrying a marker word so the judgment reads only them: an ORPHAN (its launcher
exits at once, leaving it with a dead parent) whose command line names a family module, a LIVE-PARENTED one with
the same command line (this test is its parent), and a NON-FAMILY orphan. Only planted pids are ever stopped.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from lab_commons import launch
from lab_commons.census import processes
from lab_commons.proc import kill_pid, pid_alive

from dev_lab.dev import reap
from dev_lab.dev._reap_rows import Signature

_SLEEP = 'import time; time.sleep(300)'
#: Starts *argv* outliving it, prints the pid, and exits: the started process is left with a dead parent.
_LAUNCHER = """
import json, subprocess, sys
from lab_commons import launch
child = launch.popen(json.loads(sys.argv[1]), outlive=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(child.pid)
"""


def _orphan(argv: list[str]) -> int:
    done = launch.run(
        [sys.executable, '-c', _LAUNCHER, json.dumps(argv)],
        capture_output=True, text=True, encoding='utf-8', check=True, timeout=120,
    )  # fmt: skip
    return int(done.stdout.strip())


def test_a_planted_orphan_is_reported_and_stopped_and_its_neighbours_are_spared(tmp_path: Path) -> None:
    marker = f'reaptest{uuid.uuid4().hex[:8]}'
    family = [sys.executable, '-c', _SLEEP, '-m', 'dev_lab.dev.walls', 'refused', marker]
    foreign = [sys.executable, '-c', _SLEEP, marker, 'not-ours']
    orphan, stranger = _orphan(family), _orphan(foreign)
    live = launch.popen(family, stdin=subprocess.DEVNULL)
    planted = {orphan, stranger, live.pid}
    row = Signature('walls', re.compile(rf'-m dev_lab\.dev\.walls refused {marker}'), 0.0)
    try:
        time.sleep(1.0)
        census = [one for one in processes() if one.pid in planted or marker not in one.command_line]
        found = reap.find(census, me=1, rows=(row,), transcripts=tmp_path, now=time.time())
        mine = [hit for hit in found if hit.process.pid in planted]
        assert [hit.process.pid for hit in mine] == [orphan], [hit.line() for hit in mine]
        assert 'is dead' in mine[0].why
        said = reap.reap(mine)
        assert said == [f'reap: stopped {orphan} walls and its tree (1 gone)']
        assert not pid_alive(orphan)
        assert pid_alive(stranger), 'a non-family orphan was touched'
        assert live.poll() is None, 'a live-parented process was touched'
    finally:
        for pid in planted:
            kill_pid(pid)
        live.wait(timeout=60)

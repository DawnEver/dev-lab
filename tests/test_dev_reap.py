"""``dev_lab.dev.reap`` -- the family's leaked processes are listed and stopped; a live or foreign one never is.

PLANTED census rows drive the judgment both ways; ``test_dev_reap_real.py`` plants real processes.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from lab_commons.census import Process

from dev_lab.dev import liverun, reap, stoprun

_OLD_VENV = 'C:/old/.venvs/abc-20261101T000000Z/Scripts/python.exe'
_WALLS = f'{_OLD_VENV} -m dev_lab.dev.walls refused --rule TREE-HAS-A-LIVE-RUN --reason agent-guard'
_SHELL = 'C:/Program Files/Git/usr/bin/bash.exe'


def _p(pid: int, ppid: int, cmd: str, *, age: float = 7200.0, exe: str = '', cwd: str = '') -> Process:
    return Process(pid, ppid, exe or cmd.split(' -', maxsplit=1)[0], cmd, age, cwd)


def _find(census: list[Process], tmp_path: Path, me: int = 1) -> list[int]:
    found = reap.find(census, me=me, transcripts=tmp_path, now=time.time())
    return [hit.process.pid for hit in found]


def test_a_hung_hook_from_a_retired_venv_with_a_dead_parent_is_reaped(tmp_path: Path) -> None:
    """The consumer's blocker: an old checkout's retired venv ran ``walls refused`` and its parent is gone."""
    assert _find([_p(10, 999, _WALLS)], tmp_path) == [10]


def test_a_detached_forge_watch_is_live_work_not_a_leak(tmp_path: Path) -> None:
    """A forge watch outlives its launcher on purpose and holds its venv open: never reaped, never discounted."""
    watch = _p(15, 999, f'{_OLD_VENV} -m dev_lab.dev.forge watch --session abc --stream')
    assert _find([watch], tmp_path) == []
    assert not reap.family_orphan({15: watch}, watch)


def test_a_live_parented_hook_and_a_foreign_orphan_are_spared(tmp_path: Path) -> None:
    census = [_p(20, 2, _SHELL, age=9000.0), _p(21, 20, _WALLS), _p(30, 999, 'C:/x/editor.exe --serve')]
    assert _find(census, tmp_path) == []


def test_a_recycled_parent_counts_as_dead_and_a_young_orphan_waits_for_its_budget(tmp_path: Path) -> None:
    census = [_p(40, 2, 'C:/x/explorer.exe', age=10.0), _p(41, 40, _WALLS), _p(50, 999, _WALLS, age=5.0)]
    assert _find(census, tmp_path) == [41]


def test_only_the_root_of_a_leaked_tree_is_listed(tmp_path: Path) -> None:
    loop = f'{_SHELL} /d/repo/scratch/forum/liveness.sh'
    census = [_p(60, 999, f'timeout.exe 31m bash {loop}'), _p(61, 60, loop), _p(62, 61, 'sleep 30')]
    assert _find(census, tmp_path) == [60]


def _session(tmp_path: Path, sid: str, age_s: float) -> None:
    path = tmp_path / 'proj' / f'{sid}.jsonl'
    path.parent.mkdir(exist_ok=True)
    path.write_text('{}\n', encoding='utf-8')
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))


def test_an_idle_resumed_session_is_listed_and_a_live_one_is_not(tmp_path: Path) -> None:
    _session(tmp_path, 'idle1', 7 * 3600)
    _session(tmp_path, 'live1', 60)
    claude = 'C:/u/.local/bin/claude.exe'
    census = [
        _p(70, 2, f'{claude} --resume idle1', exe=claude),
        _p(71, 70, 'node C:/u/session-bridge/server.mjs'),
        _p(80, 2, f'{claude} --resume live1', exe=claude),
        _p(90, 2, f'{claude} --resume unknown', exe=claude),
        _p(2, 0, 'C:/Windows/explorer.exe', age=99999.0),
    ]
    found = reap.find(census, me=1, transcripts=tmp_path, now=time.time())
    assert [(hit.process.pid, hit.orphan) for hit in found] == [(70, False)]


def test_the_reapers_own_session_tree_is_never_touched(tmp_path: Path) -> None:
    _session(tmp_path, 'mine', 7 * 3600)
    claude = 'C:/u/.local/bin/claude.exe'
    census = [
        _p(2, 0, 'C:/Windows/explorer.exe', age=99999.0),
        _p(100, 2, f'{claude} --resume mine', exe=claude),
        _p(101, 100, f'{_SHELL} -c x'),
        _p(102, 101, 'python -m dev_lab.dev.reap'),
        _p(103, 999, _WALLS),
    ]
    assert _find(census, tmp_path, me=102) == [103]


def test_the_live_run_guard_does_not_count_a_dead_parent_family_orphan(tmp_path: Path) -> None:
    """TREE-HAS-A-LIVE-RUN: the orphan executes from the tree's venv, yet it is no one's live work."""
    root = tmp_path / 'repo'
    (root / '.git').mkdir(parents=True)
    exe = root / '.venvs' / 'abc' / 'Scripts' / 'python.exe'
    orphan = Process(10, 999, str(exe), f'{exe} -m dev_lab.dev.walls refused --rule X', 7200.0, str(root))
    live = Process(11, 999, str(exe), f'{exe} -m app case sweep cases/x', 7200.0, str(root))
    assert liverun.executing_from(root / '.venvs', census=lambda: [orphan], me=1) == ()
    assert liverun.executing_from(root / '.venvs', census=lambda: [orphan, live], me=1) == (live,)
    assert '-m dev_lab.dev.reap.' in liverun.refusal(root, [live]), 'the reap door, named by the tree'


def test_every_stoprun_refusal_names_the_reap_door() -> None:
    assert reap.DOOR in stoprun.EXIT


def test_a_box_holder_whose_parent_is_dead_or_recycled_is_listed_and_kept_for_apply(tmp_path: Path) -> None:
    """dev-lab #1222: a forked run that outlived its shell matches no family signature, but it holds the box."""
    sweep = 'C:/repo/.venv/Scripts/product.exe case sweep a'
    census = [
        _p(70, 999, sweep, age=600.0),  # its shell is dead
        _p(71, 72, sweep, age=600.0),  # its shell's pid now names a younger process
        _p(72, 2, 'C:/x/notepad.exe', age=5.0),
        _p(73, 2, sweep, age=600.0),  # a live parent: somebody's running run
        _p(2, 0, 'C:/x/explorer.exe', age=9000.0),
    ]
    found = reap.find(census, me=1, transcripts=tmp_path, now=time.time(), held={70, 71, 73})
    assert sorted(hit.process.pid for hit in found) == [70, 71]
    assert all(hit.row is reap.BOX_HOLDER and not hit.orphan for hit in found), 'stopped only on --apply'
    assert 'holds a box claim' in found[0].why
    assert _find(census, tmp_path) == [], 'not a box holder: not a finding'


def test_a_detached_root_younger_than_its_own_timeout_bound_is_live_work(tmp_path: Path) -> None:
    """Inside its declared ``timeout N`` bound a detached root is no orphan; past it, or with no bound, it is.

    A consumer: the harness detaches ``timeout 50m bash scratch/.../train.sh`` on purpose, so its parent is dead
    seconds after it starts.
    """
    train = f'{_SHELL} /d/repo/scratch/fit/train.sh'
    fresh = _p(70, 999, f'timeout 50m bash {train}', age=120.0)
    past = _p(71, 999, f'timeout.exe 50m bash {train}', age=3100.0)
    unbounded = _p(72, 999, f'bash {train}', age=120.0)
    assert _find([fresh, past, unbounded], tmp_path) == [71, 72]
    assert reap.declared_bound('timeout 90 bash x.sh') == 90.0
    assert reap.declared_bound('"C:/bin/timeout.exe" --kill-after=5 2h bash x.sh') == 7200.0
    assert reap.declared_bound('bash x.sh') is None

"""The stop-own-run door: a planted table drives the logic, and a REAL pair of processes the kill."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from lab_commons.liveness import CreationClock, creation_stamp
from lab_commons.proc import pid_alive

from dev_lab.dev import stoprun as door
from dev_lab.dev.harness import Session
from dev_lab.dev.proctable import Snapshot, process_table, snapshot, subtree
from dev_lab.dev.servelock import was_stopped
from dev_lab.dev.stopapproved import ApprovedRun
from dev_lab.dev.stoporphan import Holder
from dev_lab.dev.stoprun import stop
from dev_lab.dev.stopsignatures import (
    SignaturesNotDeclared,
    declared_orphans,
    declared_signatures,
    identify,
    orphaned_worker,
)

_TABLE = {
    10: (1, 'python -m dev_lab.dev.verify tests/a.py', 100.0),
    11: (10, 'python -m pytest -n 4', 100.0),
    12: (11, 'python worker', 100.0),
    20: (1, 'node server.js', 100.0),
}


def test_only_an_identifiable_run_is_stopped_and_children_go_first() -> None:
    killed: list[int] = []
    code, _ = stop(10, _TABLE, dry_run=False, kill=killed.append)
    assert code == 0
    assert killed == [12, 11, 10]
    assert subtree(_TABLE, 20) == [20]


def test_an_unidentified_or_missing_pid_is_refused_and_nothing_is_killed() -> None:
    killed: list[int] = []
    assert stop(20, _TABLE, dry_run=False, kill=killed.append)[0] == 3
    assert stop(99, _TABLE, dry_run=False, kill=killed.append)[0] == 3
    assert killed == []
    assert identify('python scripts/gate/runner.py gate')
    assert not identify('python scripts/gate/other.py')


def test_the_real_table_and_kill_stop_a_planted_run_and_spare_a_bystander() -> None:
    sleeper = 'import time; time.sleep(120)'
    run = subprocess.Popen([sys.executable, '-c', sleeper, '-m', 'dev_lab.dev.verify'])
    bystander = subprocess.Popen([sys.executable, '-c', sleeper])
    try:
        # A child seen between fork and exec still carries THIS process's command line, so the
        # table is read until the planted run shows its own -- the race one CI leg lost.
        table = process_table()
        for _ in range(100):
            if 'dev_lab.dev.verify' in table.get(run.pid, (0, '', 0.0))[1]:
                break
            time.sleep(0.1)
            table = process_table()
        assert stop(bystander.pid, table, dry_run=False)[0] == 3
        assert stop(run.pid, table, dry_run=False)[0] == 0
        run.wait(timeout=30)
        assert bystander.poll() is None
    finally:
        for proc in (run, bystander):
            proc.kill()
            proc.wait(timeout=30)


def _declare(root: Path, value: str) -> Path:
    (root / 'pyproject.toml').write_text(f'[tool.dev_lab.stoprun]\nsignatures = {value}\n', encoding='utf-8')
    return root


def test_a_declared_signature_is_read_from_the_repo_and_a_malformed_one_raises(tmp_path: Path) -> None:
    assert declared_signatures(tmp_path) == ()
    assert declared_signatures(_declare(tmp_path, '["jcwrap"]')) == ('jcwrap',)
    for bad in ('"jcwrap"', '[1]', '["("]', '{a = 1}'):
        _declare(tmp_path, bad)
        with pytest.raises(SignaturesNotDeclared):
            declared_signatures(tmp_path)


def test_dry_run_names_the_signature_that_matched_and_kills_nothing() -> None:
    table = {30: (1, 'C:/JMAG/jcwrap.exe -batch', 100.0), 31: (30, 'solver', 100.0)}
    killed: list[int] = []
    code, lines = stop(30, table, dry_run=True, kill=killed.append, signatures=('jcwrap',))
    assert code == 0
    assert killed == []
    assert "'jcwrap'" in lines[0]
    assert stop(30, table, dry_run=True)[0] == 3


def test_a_declared_signature_stops_a_planted_tree_and_spares_a_bystander(tmp_path: Path) -> None:
    parent_src = (
        'import subprocess, sys, time; '
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); time.sleep(120)"
    )
    planted = subprocess.Popen([sys.executable, '-c', parent_src, 'jcwrap'])
    bystander = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)', 'jcwrap-not'])
    try:
        children: list[int] = []
        table = process_table()
        for _ in range(100):
            table = process_table()
            children = [p for p, (ppid, *_) in table.items() if ppid == planted.pid]
            if children:
                break
            time.sleep(0.1)
        assert children
        assert stop(planted.pid, table, dry_run=False)[0] == 3
        signatures = declared_signatures(_declare(tmp_path, r'["\\sjcwrap$"]'))
        assert stop(bystander.pid, table, dry_run=False, signatures=signatures)[0] == 3
        assert stop(planted.pid, table, dry_run=False, signatures=signatures)[0] == 0
        planted.wait(timeout=30)
        for _ in range(100):
            if not set(children) & set(process_table()):
                break
            time.sleep(0.1)
        assert not set(children) & set(process_table())
        assert bystander.poll() is None
    finally:
        for proc in (planted, bystander):
            proc.kill()
            proc.wait(timeout=30)


def test_a_blocking_pre_push_hook_is_a_run_this_door_stops() -> None:
    """A PUSH MUST NEVER BLOCK: the rule says kill it, so the door that kills must recognize it."""
    assert identify('python.exe -m dev_lab.dev.githooks run pre-push origin url')
    assert identify('python.exe scripts/gate/prepush_gate.py')
    assert not identify('python.exe -m dev_lab.dev.githooks run pre-commit')
    assert not identify('git push origin main')


_SERVE = {
    30: (1, 'python -m dev_lab.dev.forge serve --lock x', 100.0),
    31: (30, 'python scripts/gate/runner.py part jmag --full', 100.0),
    32: (31, 'python -m pytest -n 4', 100.0),
}


def test_a_serve_is_stopped_producers_first_noted_and_given_a_grace_to_release(tmp_path: Path) -> None:
    killed: list[int] = []
    waited: list[int] = []

    def gone(pid: int, seconds: float) -> bool:
        waited.append(pid)
        assert seconds > 0
        return True  # the serve released its claim and exited on its own

    code, lines = stop(30, _SERVE, dry_run=False, kill=killed.append, gone=gone, notes=tmp_path)
    assert code == 0
    assert killed == [32, 31]
    assert waited == [30]
    assert was_stopped(31, root=tmp_path)
    assert not was_stopped(32, root=tmp_path)
    assert any('serve' in line for line in lines)


def test_a_serve_that_outlives_its_grace_is_killed(tmp_path: Path) -> None:
    killed: list[int] = []
    stop(30, _SERVE, dry_run=False, kill=killed.append, gone=lambda *_: False, notes=tmp_path)
    assert killed == [32, 31, 30]


#: A multiprocessing worker names the process it exists to serve in its own command line.
_WORKER = (
    '"C:/py/python.exe" -c "from multiprocessing.spawn import spawn_main; spawn_main(parent_pid=40, pipe_handle=9)"'
)


def test_a_worker_whose_named_parent_is_gone_is_an_orphan_and_is_stopped() -> None:
    """The proof is structural: the parent it names is not in the table, so it can never be handed work."""
    table = {41: (40, _WORKER), 42: (41, 'python child')}
    born = {41: 100, 42: 101}.get
    assert orphaned_worker(table, 41, born) == 40
    killed: list[int] = []
    code, lines = stop(41, table, dry_run=False, kill=killed.append, born=born)
    assert code == 0
    assert killed == [42, 41]
    assert 'orphaned worker of 40' in lines[0]


def test_a_worker_whose_parent_pid_was_reused_is_an_orphan() -> None:
    """Windows reuses pids: a process holding the named pid but CREATED AFTER the worker is not its parent."""
    table = {40: (1, 'notepad.exe'), 41: (40, _WORKER)}
    born = {40: 500, 41: 100}.get
    assert orphaned_worker(table, 41, born) == 40
    assert stop(41, table, dry_run=True, born=born)[0] == 0


def test_a_worker_of_a_live_parent_is_refused() -> None:
    """PLANTED CONTROL: the same command line under its living parent is somebody's running pool."""
    table = {40: (1, 'python -m some.service'), 41: (40, _WORKER)}
    born = {40: 50, 41: 100}.get
    assert orphaned_worker(table, 41, born) is None
    killed: list[int] = []
    assert stop(41, table, dry_run=False, kill=killed.append, born=born, claimed=_none_claimed)[0] == 3
    assert killed == []


def test_a_worker_whose_parent_stamp_is_unreadable_is_refused() -> None:
    """No creation stamp proves nothing: a present parent of unknown age keeps the worker refused."""
    table = {40: (1, 'python -m some.service'), 41: (40, _WORKER)}
    assert orphaned_worker(table, 41, {41: 100}.get) is None


def test_the_creation_clock_reads_this_process() -> None:
    """The reuse proof needs creation stamps, so the default clock must supply one for a live process."""
    assert creation_stamp(os.getpid()) is not None
    assert process_table()[os.getpid()][1]


# --------------------------------------------------------------------------------------------
# an ORPHAN -- parent gone, no box claim, a declared vendor tool or a scratch/ script -- is stoppable
# (measured 2026-10-21: two orphan JMAG Designers, a node-side JobSystem and a scratch watcher were all
# refused as "no run signature", and RAW-PROCESS-KILL left no supported way to free the box they held)

_ORPHANS = (r'designer(?:\.exe)?\b.*--process-link', r'JobSystem\.exe\b.*\s-s\b')
_DESIGNER = '"C:/Program Files/JMAG-Designer24.1/designer.exe" --process-link --no-splash'


def _none_claimed() -> set[int]:
    return set()


def _gone_at_once(_pid: int, _seconds: float) -> bool:
    return True


def _frozen(table: dict, cwds: dict | None = None, exes: dict | None = None, stamps: dict | None = None) -> Snapshot:
    """The table an orphan stop re-reads before its first kill and after its last: unchanged."""
    return Snapshot(dict(table), dict(cwds or {}), dict(exes or {}), dict(stamps or {}))


def test_an_orphan_vendor_tool_with_no_claim_is_stopped_root_first() -> None:
    """An orphan's ROOT goes first: stopped last, a loop root starts its next child meanwhile (#1128 review, item 3)."""
    table = {40: (7, _DESIGNER), 41: (40, 'jmag solver child'), 20: (1, 'node server.js'), 1: (0, 'init')}
    killed: list[int] = []
    code, lines = stop(
        40, table, dry_run=False, kill=killed.append, orphans=_ORPHANS, claimed=_none_claimed,
        refresh=lambda: _frozen(table), gone=_gone_at_once,
    )  # fmt: skip
    assert code == 0, lines
    assert killed == [40, 41]
    assert 'orphan' in lines[0]


def test_a_node_side_jobsystem_and_a_scratch_watcher_are_orphans_too() -> None:
    table = {
        50: (8, r'C:\JMAG\JobSystem.exe -s --control=node7:9000'),
        60: (9, 'bash /d/repo/scratch/jmag_watch.sh'),
        61: (60, 'tail -F /d/repo/output/run.log'),
    }
    for pid, expect in ((50, [50]), (60, [60, 61])):
        killed: list[int] = []
        code, lines = stop(
            pid, table, dry_run=False, kill=killed.append, orphans=_ORPHANS, claimed=_none_claimed,
            refresh=lambda: _frozen(table), gone=_gone_at_once,
        )  # fmt: skip
        assert code == 0, lines
        assert killed == expect


def test_a_planted_posix_orphan_reparented_to_init_is_an_orphan() -> None:
    """PLANTED (forge, 2026-10-23): on POSIX an orphan's ppid becomes 1, and init is alive and older than it."""
    table = {60: (1, 'python -c sleep scratch/watch.py'), 1: (0, '/sbin/init')}
    born = {60: 200, 1: 1}.get
    code, lines = stop(60, table, dry_run=True, claimed=_none_claimed, born=born)
    assert code == 0, lines


def test_an_orphan_whose_parent_pid_was_reused_by_a_younger_process_is_still_an_orphan() -> None:
    table = {40: (7, _DESIGNER), 7: (1, 'explorer.exe')}
    born = {40: 100, 7: 200}.get
    code, _ = stop(40, table, dry_run=True, orphans=_ORPHANS, claimed=_none_claimed, born=born)
    assert code == 0


def test_an_orphan_is_refused_naming_why_when_any_one_condition_fails() -> None:
    """PLANTED CONTROLS: each condition alone refuses -- a live parent, a claim, an undeclared tool, no ledger."""
    parented = {40: (7, _DESIGNER), 7: (1, 'python -m app case run')}
    orphaned = {40: (7, _DESIGNER), 41: (40, 'child'), 70: (5, 'notepad.exe')}
    born = {40: 200, 7: 100}.get
    killed: list[int] = []

    def unreadable() -> set[int]:
        msg = 'ledger locked'
        raise OSError(msg)

    def refused(table: dict, pid: int, claimed: object) -> str:
        code, lines = stop(pid, table, dry_run=False, kill=killed.append, orphans=_ORPHANS, born=born, claimed=claimed)
        assert code == 3
        return lines[0]

    assert 'parent 7 is alive' in refused(parented, 40, _none_claimed)
    assert 'holds a box claim' in refused(orphaned, 40, lambda: {41})
    assert 'no orphan signature' in refused(orphaned, 70, _none_claimed)
    assert 'ledger' in refused(orphaned, 40, unreadable)
    assert killed == []


def test_declared_orphans_are_read_from_the_same_table_as_the_signatures(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.dev_lab.stoprun]\nsignatures = ["jcwrap"]\norphans = ["designer"]\n', encoding='utf-8'
    )
    assert declared_signatures(tmp_path) == ('jcwrap',)
    assert declared_orphans(tmp_path) == ('designer',)
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.stoprun]\norphans = "designer"\n', encoding='utf-8')
    with pytest.raises(SignaturesNotDeclared):
        declared_orphans(tmp_path)


def test_a_real_orphaned_scratch_script_is_stopped_and_a_parented_one_is_spared() -> None:
    sleeper = 'import time; time.sleep(120)'
    spawn = (
        'import subprocess, sys; d = subprocess.DEVNULL; '
        f'print(subprocess.Popen([sys.executable, "-c", "{sleeper}", "scratch/watch.py"], '
        'stdin=d, stdout=d, stderr=d).pid)'
    )
    launcher = subprocess.run(
        [sys.executable, '-c', spawn], capture_output=True, text=True, encoding='utf-8', timeout=60, check=True
    )
    orphan = int(launcher.stdout.strip())
    parented = subprocess.Popen([sys.executable, '-c', sleeper, 'scratch/watch.py'])
    try:
        table = process_table()
        for _ in range(100):
            if 'scratch/watch.py' in table.get(parented.pid, (0, ''))[1] and orphan in table:
                break
            time.sleep(0.1)
            table = process_table()
        assert stop(parented.pid, table, dry_run=False, claimed=_none_claimed)[0] == 3
        assert stop(orphan, table, dry_run=False, claimed=_none_claimed)[0] == 0
        for _ in range(100):
            if orphan not in process_table():
                break
            time.sleep(0.1)
        assert orphan not in process_table()
        assert parented.poll() is None
    finally:
        parented.kill()
        parented.wait(timeout=30)
        with contextlib.suppress(OSError):
            os.kill(orphan, signal.SIGTERM)


def test_a_pid_whose_creation_stamp_moved_is_not_killed() -> None:
    """A pid recycled after the snapshot names another process: it is skipped, its siblings still stop."""
    killed: list[int] = []
    seen: dict[int, int] = {}

    def born(pid: int) -> int:
        seen[pid] = seen.get(pid, 0) + 1
        return 1000 + pid + (1 if pid == 11 and seen[pid] > 1 else 0)  # 11 is reborn after the snapshot

    code, lines = stop(10, _TABLE, dry_run=False, kill=killed.append, born=born)
    assert code == 0
    assert killed == [12, 10]
    assert any('skipped 11' in line for line in lines)


def test_an_orphaned_multiprocessing_worker_is_an_orphan_by_liverun_s_rule() -> None:
    """A spawn/forkserver worker whose parent is gone is stoppable; a parented one is refused (PLANTED CONTROL)."""
    spawn = 'python.exe -c "from multiprocessing.spawn import spawn_main; spawn_main()" --multiprocessing-fork'
    forkserver = 'python -c from multiprocessing.forkserver import main; main(3, 4)'
    for line in (spawn, forkserver):
        code, lines = stop(80, {80: (7, line)}, dry_run=True, claimed=_none_claimed)
        assert code == 0, lines
    parented = {80: (7, spawn), 7: (1, 'python -m app case run')}
    code, lines = stop(80, parented, dry_run=True, claimed=_none_claimed, born={80: 200, 7: 100}.get)
    assert code == 3
    assert 'parent 7 is alive' in lines[0]


def test_a_refusal_says_what_the_pid_is_who_started_it_whose_it_is_and_the_exit() -> None:
    """2026-11-13: a bare "no signature" left the agent nothing to act on. PLANTED: one pid of this session, one not."""
    table = {
        1: (0, 'init', 100.0),
        2: (1, 'explorer.exe', 100.0),
        5: (2, 'claude --session', 100.0),
        6: (5, 'bash -c agent', 100.0),
        7: (6, 'python -m dev_lab.dev.stoprun --pid 8', 100.0),
        8: (5, 'node watcher.js', 100.0),
        9: (2, 'node other.js', 100.0),
    }
    code, lines = stop(8, table, dry_run=True, me=7, manifest='/r/pyproject.toml')
    said = '\n'.join(lines)
    assert code == 3
    assert "what: 'node watcher.js'" in said
    assert "parent: 5 'claude --session'" in said
    assert 'started from this session (shares ancestor 5' in said
    assert 'ask the user' in said
    assert '[tool.dev_lab.stoprun] signatures' in said
    assert '/r/pyproject.toml' in said
    _, other = stop(9, table, dry_run=True, me=7)
    assert 'not started from this session' in '\n'.join(other)


def test_a_forge_watch_is_a_run_its_owner_may_stop() -> None:
    """A watch holds its checkout's venv (the dep door's VENV LOCK); its owner stops it here and re-arms after."""
    assert identify('python.exe -m dev_lab.dev.forge watch --session abc --stream')
    assert identify('python.exe -m dev_lab.dev.forge watch 9fc0cef9a277 --stream')
    assert not identify('python.exe -m dev_lab.dev.forge status show 9fc0cef9a277')


def test_a_hung_retry_wrapped_network_verb_is_a_run_this_door_stops() -> None:
    """The agent holds the WRAPPER's pid, not the hook's (2026-11-13): the wrapper must be stoppable too."""
    assert identify('sh scripts/hooks/with-retry.sh push origin pr/x')
    assert identify('/usr/bin/bash C:/repo/scripts/hooks/with-retry.sh fetch origin')
    assert not identify('sh scripts/hooks/with-venv.sh push')  # planted control: another script is not this wrapper
    assert not identify('sh scripts/hooks/with-retry.sh')  # no verb: nothing it runs is a network run


class _ApprovedScene:
    """A queued Python controller, its one run, and unrelated processes; no real process is killed."""

    def __init__(self) -> None:
        self.table = {
            30: (1, 'python output/qualify.py'),
            31: (30, 'python scripts/gate/runner.py measure tests/a.py'),
            32: (31, 'python queue_worker.py'),
            40: (1, 'python unrelated.py'),
        }
        self.created = {30: 100, 31: 101, 32: 102, 40: 90}
        self.killed = []
        self.after_kill = lambda _pid: None

    def born(self, pid) -> int | None:
        return self.created.get(pid) if pid in self.table else None

    def fresh(self) -> dict[int, tuple[int, str]]:
        return dict(self.table)

    def kill(self, pid) -> None:
        self.killed.append(pid)
        self.table.pop(pid, None)
        self.after_kill(pid)

    def approval(self, **changes: object) -> ApprovedRun:
        fields = {
            'created': 100,
            'command_sha256': hashlib.sha256(self.table[30][1].encode('utf-8')).hexdigest(),
            'user_words': 'Stop only my verified queued qualification controller and its verified run.',
        }
        return ApprovedRun(**(fields | changes))

    def stop(
        self,
        *,
        approved: ApprovedRun | None = None,
        dry_run: bool = False,
        signatures: tuple[str, ...] = (),
        orphans: tuple[str, ...] = (),
        notes: Path | None = None,
        claimed: Callable[[], set[int]] = _none_claimed,
    ) -> tuple[int, list[str]]:
        return door.stop(
            30,
            dict(self.table),
            dry_run=dry_run,
            approved=self.approval() if approved is None else approved,
            born=self.born,
            fresh=self.fresh,
            kill=self.kill,
            gone=lambda pid, _seconds: pid not in self.table,
            signatures=signatures,
            orphans=orphans,
            notes=notes,
            claimed=claimed,
        )


def test_an_approved_controller_stops_first_and_cannot_launch_the_next_file() -> None:
    scene = _ApprovedScene()
    launched = []

    def next_file(pid) -> None:
        if pid == 31 and 30 in scene.table:
            launched.append('next-file')

    scene.after_kill = next_file
    code, lines = scene.stop()
    assert code == 0
    assert scene.killed == [30, 32, 31]
    assert launched == []
    assert 40 in scene.table
    assert 'user-authorized' in '\n'.join(lines)


@pytest.mark.parametrize(
    'changes',
    [
        {'created': None},
        {'created': True},
        {'created': 100.0},
        {'created': 0},
        {'created': -1},
        {'command_sha256': ''},
        {'command_sha256': 'x' * 64},
        {'command_sha256': 'A' * 64},
        {'user_words': ''},
        {'user_words': '   '},
        {'user_words': None},
        {'user_words': True},
    ],
)
def test_an_approved_identity_requires_all_three_actual_facts(changes) -> None:
    scene = _ApprovedScene()
    with pytest.raises(ValueError, match=r'created|command|user'):
        scene.approval(**changes)
    assert scene.killed == []


@pytest.mark.parametrize('which', ['birth', 'command', 'unknown-birth'])
def test_an_approved_root_identity_mismatch_refuses_before_any_kill(which) -> None:
    scene = _ApprovedScene()
    approved = scene.approval()
    if which == 'birth':
        scene.created[30] += 1
    elif which == 'command':
        scene.table[30] = (1, 'python another_controller.py')
    else:
        scene.created[30] = None
    code, _ = scene.stop(approved=approved)
    assert code == 3
    assert scene.killed == []


def test_an_approved_identity_does_not_adopt_old_ppid_foreign_children_or_their_descendants() -> None:
    scene = _ApprovedScene()
    scene.table |= {25: (30, 'foreign pre-existing child'), 26: (25, 'its foreign child')}
    scene.created |= {25: 80, 26: 103}
    assert scene.stop()[0] == 0
    assert scene.killed == [30, 32, 31]
    assert {25, 26, 40} <= scene.table.keys()


def test_equal_birth_stamps_preserve_a_real_fast_spawn_edge() -> None:
    scene = _ApprovedScene()
    scene.created[31] = scene.created[32] = 100
    assert scene.stop()[0] == 0
    assert scene.killed == [30, 32, 31]


def test_an_unreadable_child_identity_cannot_be_treated_as_none_equals_none() -> None:
    scene = _ApprovedScene()
    scene.created[32] = None
    assert scene.stop()[0] == 3
    assert scene.killed == []


@pytest.mark.parametrize('mutation', ['birth', 'command', 'ppid', 'growth'])
def test_a_fresh_subtree_change_stops_further_kills_and_reports_partial(mutation) -> None:
    scene = _ApprovedScene()

    def change(pid) -> None:
        if pid != 30:
            return
        if mutation == 'birth':
            scene.created[32] += 1
        elif mutation == 'command':
            scene.table[32] = (31, 'foreign replacement command')
        elif mutation == 'ppid':
            scene.table[32] = (40, scene.table[32][1])
        else:
            scene.table[33] = (31, 'a newly spawned worker')
            scene.created[33] = 104

    scene.after_kill = change
    code, lines = scene.stop()
    assert code == 3
    assert scene.killed == [30]
    assert 'partial' in '\n'.join(lines).lower()
    assert {31, 32, 40} <= scene.table.keys()


def test_a_member_that_exits_with_its_stopped_controller_is_recorded_and_never_killed() -> None:
    """A Windows job object closes with its launcher: the controller's children go with it."""
    scene = _ApprovedScene()

    def cascade(pid) -> None:
        if pid == 30:
            scene.table.pop(31, None)
            scene.table.pop(32, None)

    scene.after_kill = cascade
    code, lines = scene.stop()
    assert code == 0, lines
    assert scene.killed == [30]
    assert sum('exited with its stopped parent' in line for line in lines) == 2
    assert 40 in scene.table


def test_planted_a_member_gone_before_any_stop_still_refuses() -> None:
    """PLANTED CONTROL: with no proved-stopped ancestor a vanished member proves nothing, so nothing is killed."""
    scene = _ApprovedScene()
    snapshot = dict(scene.table)
    scene.table.pop(32)
    code, lines = door.stop(
        30,
        snapshot,
        dry_run=False,
        approved=scene.approval(),
        born=scene.created.get,
        fresh=scene.fresh,
        kill=scene.kill,
        gone=lambda pid, _seconds: pid not in scene.table,
    )
    assert code == 3
    assert scene.killed == []
    assert 'disappeared before its identity could be proved' in ' '.join(lines)


def test_the_approved_root_is_rechecked_against_a_fresh_table_before_it_is_stopped() -> None:
    scene = _ApprovedScene()
    snapshot = dict(scene.table)
    approved = scene.approval()
    scene.table[30] = (1, 'python a_different_root.py')
    code, _ = door.stop(
        30,
        snapshot,
        dry_run=False,
        approved=approved,
        born=scene.born,
        fresh=scene.fresh,
        kill=scene.kill,
        gone=lambda _pid, _seconds: True,
    )
    assert code == 3
    assert scene.killed == []


def test_approved_dry_run_has_the_same_identity_checks_but_never_kills() -> None:
    scene = _ApprovedScene()
    code, lines = scene.stop(dry_run=True)
    assert code == 0
    assert scene.killed == []
    assert next(line for line in lines if 'would stop' in line).startswith('would stop 30')


@pytest.mark.parametrize('role', ['self', 'ancestor'])
def test_an_explicit_approval_never_allows_stopping_self_or_an_ancestor(monkeypatch, role) -> None:
    scene = _ApprovedScene()
    if role == 'self':
        monkeypatch.setattr(door.os, 'getpid', lambda: 30)
    else:
        scene.table[50] = (30, 'the caller')
        monkeypatch.setattr(door.os, 'getpid', lambda: 50)
    assert scene.stop()[0] == 3
    assert scene.killed == []


@pytest.mark.parametrize(
    'arguments',
    [
        ['--approved-created', '100'],
        ['--approved-command-sha256', 'a' * 64],
        ['--approved-user-words', 'Stop my exact controller.'],
        ['--approved-created', '100', '--approved-command-sha256', 'a' * 64],
        ['--approved-created', '100', '--approved-user-words', 'Stop my exact controller.'],
        ['--approved-command-sha256', 'a' * 64, '--approved-user-words', 'Stop my exact controller.'],
    ],
)
def test_half_filled_approval_cli_inputs_are_rejected_before_process_census(monkeypatch, arguments) -> None:
    def forbidden() -> None:
        msg = 'an incomplete authorization reached the process census'
        raise AssertionError(msg)

    monkeypatch.setattr(door, 'process_table', forbidden)
    with pytest.raises(SystemExit) as error:
        door.main(['--pid', '30', *arguments])
    assert error.value.code == 2


def test_stopping_the_proven_parent_allows_its_same_child_to_be_reparented() -> None:
    scene = _ApprovedScene()

    def reparent(pid) -> None:
        if pid == 30:
            scene.table[31] = (1, scene.table[31][1])

    scene.after_kill = reparent
    assert scene.stop()[0] == 0
    assert scene.killed == [30, 32, 31]


def test_preexisting_reparenting_is_rejected_before_stopping_the_controller() -> None:
    scene = _ApprovedScene()
    snapshot = dict(scene.table)
    approved = scene.approval()
    scene.table[31] = (40, scene.table[31][1])
    code, _ = door.stop(
        30,
        snapshot,
        dry_run=False,
        approved=approved,
        born=scene.born,
        fresh=scene.fresh,
        kill=scene.kill,
        gone=lambda _pid, _seconds: True,
    )
    assert code == 3
    assert scene.killed == []


def test_a_controller_that_did_not_stop_does_not_license_stopping_its_children() -> None:
    scene = _ApprovedScene()
    attempted = []
    code, lines = door.stop(
        30,
        dict(scene.table),
        dry_run=False,
        approved=scene.approval(),
        born=scene.born,
        fresh=scene.fresh,
        kill=attempted.append,
        gone=lambda _pid, _seconds: False,
    )
    assert code == 3
    assert attempted == [30]
    assert 'partial' in '\n'.join(lines).lower()
    assert {31, 32, 40} <= scene.table.keys()


def test_the_real_approved_python_controller_and_child_stop_without_stopping_a_bystander(tmp_path) -> None:
    script = tmp_path / 'controller.py'
    receipt = tmp_path / 'pids.json'
    script.write_text(
        'import json, os, pathlib, subprocess, sys, time\n'
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f'p = pathlib.Path({str(receipt.with_suffix(".tmp"))!r})\n'
        'p.write_text(json.dumps([os.getpid(), child.pid]))\n'
        f'p.replace({str(receipt)!r})\n'
        'time.sleep(120)\n',
        encoding='utf-8',
    )
    run = subprocess.Popen([sys.executable, str(script)])
    bystander = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
    child, child_created = None, None
    try:
        deadline = time.monotonic() + 20
        while not receipt.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        controller, child = json.loads(receipt.read_text())
        child_created = creation_stamp(child)
        table = process_table()
        created = creation_stamp(controller)
        assert created is not None
        assert child_created is not None
        approved = ApprovedRun(
            created=created,
            command_sha256=hashlib.sha256(table[controller][1].encode('utf-8')).hexdigest(),
            user_words='Stop only the controller and child this test just created.',
        )

        def gone(pid, seconds) -> bool:
            if pid == controller:
                try:
                    run.wait(timeout=seconds)
                except subprocess.TimeoutExpired:
                    return False
                return True
            deadline = time.monotonic() + seconds
            while pid_alive(pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            return not pid_alive(pid)

        code, lines = door.stop(controller, table, dry_run=False, approved=approved, gone=gone)
        assert code == 0, lines
        assert run.poll() is not None
        assert gone(child, 20)
        assert bystander.poll() is None
    finally:
        if child is not None and child_created is not None and creation_stamp(child) == child_created:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(child, signal.SIGTERM)
        for proc in (run, bystander):
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=30)


def test_complete_approval_cli_passes_the_exact_identity_and_user_words_to_the_one_stop_owner(
    monkeypatch, tmp_path
) -> None:
    scene = _ApprovedScene()
    approved = scene.approval()
    calls = []

    def observed(pid, table, **kwargs: object) -> tuple[int, list[str]]:
        calls.append((pid, table, kwargs))
        return 0, ['would stop the approved controller']

    monkeypatch.setattr(door, 'snapshot', lambda _born: Snapshot(scene.fresh()))
    monkeypatch.setattr(door, 'stop', observed)
    words = 'Stop only the controller I just identified.'
    assert (
        door.main(
            [
                '--pid',
                '30',
                '--repo',
                str(tmp_path),
                '--dry-run',
                '--approved-created',
                '100',
                '--approved-command-sha256',
                approved.command_sha256,
                '--approved-user-words',
                words,
            ]
        )
        == 0
    )
    assert len(calls) == 1
    pid, table, options = calls[0]
    assert pid == 30
    assert table == scene.table
    assert options['dry_run'] is True
    actual = options['approved']
    assert actual.created == 100
    assert actual.command_sha256 == approved.command_sha256
    assert actual.user_words == words


def test_an_unreadable_empty_command_is_not_an_identity_even_when_its_empty_hash_matches() -> None:
    scene = _ApprovedScene()
    scene.table[30] = (1, '')
    assert scene.stop()[0] == 3
    assert scene.killed == []


def test_a_fresh_census_error_before_stopping_refuses_without_a_kill() -> None:
    scene = _ApprovedScene()

    def unreadable() -> dict:
        msg = 'process census is unreadable'
        raise OSError(msg)

    scene.fresh = unreadable
    code, lines = scene.stop()
    assert code == 3
    assert scene.killed == []
    assert 'unreadable' in '\n'.join(lines)


def test_a_census_error_after_stopping_the_controller_reports_partial() -> None:
    scene = _ApprovedScene()

    def unreadable_after_stop() -> dict:
        if scene.killed:
            msg = 'process census is unreadable'
            raise OSError(msg)
        return dict(scene.table)

    scene.fresh = unreadable_after_stop
    code, lines = scene.stop()
    assert code == 3
    assert scene.killed == [30]
    assert 'partial' in '\n'.join(lines).lower()


def test_a_failed_stop_reports_partial_and_does_not_continue_into_children() -> None:
    scene = _ApprovedScene()
    attempts = []

    def denied(pid) -> None:
        attempts.append(pid)
        msg = 'process stop refused'
        raise PermissionError(msg)

    scene.kill = denied
    code, lines = scene.stop()
    assert code == 3
    assert attempts == [30]
    assert 'partial' in '\n'.join(lines).lower()


@pytest.mark.parametrize('dry_run', [False, True])
@pytest.mark.parametrize(
    ('command', 'signatures'),
    [
        ('python -m dev_lab.dev.forge serve', ()),
        ('python -m dev_lab.dev.forge watch abc --stream', ()),
        ('python -m dev_lab.dev.verify -- tests/a.py', ()),
        ('python scripts/gate/runner.py measure tests/a.py', ()),
        ('python -m pytest tests/a.py', ()),
        ('sh scripts/hooks/with-retry.sh push origin pr/x', ()),
        ('python output/registered_controller.py', (r'registered_controller\.py',)),
    ],
)
def test_an_approval_cannot_replace_a_registered_roots_ordinary_lifecycle(command, signatures, dry_run) -> None:
    scene = _ApprovedScene()
    scene.table[30] = (1, command)
    code, lines = scene.stop(signatures=signatures, dry_run=dry_run)
    assert code == 3
    assert scene.killed == []
    assert 'ordinary' in '\n'.join(lines).lower()
    assert '--pid 30' in '\n'.join(lines)


def test_an_approval_cannot_replace_the_serve_note_and_claim_release_grace(tmp_path) -> None:
    scene = _ApprovedScene()
    scene.table[30] = (1, 'python -m dev_lab.dev.forge serve')
    assert scene.stop(notes=tmp_path)[0] == 3
    assert scene.killed == []
    assert not was_stopped(31, root=tmp_path)

    # Its ordinary door still records the producer and releases the serve through its grace.
    waits = []

    def released(pid, _seconds) -> bool:
        waits.append(pid)
        return True

    code, lines = door.stop(
        30,
        dict(scene.table),
        dry_run=False,
        kill=scene.kill,
        born=scene.born,
        gone=released,
        notes=tmp_path,
    )
    assert code == 0
    assert scene.killed == [32, 31]
    assert waits == [30]
    assert was_stopped(31, root=tmp_path)
    assert 30 in scene.table
    assert 'released its claim' in '\n'.join(lines)


@pytest.mark.parametrize('ledger', ['held', 'unreadable'])
def test_approval_cannot_bypass_the_declared_orphan_claim_boundary(ledger) -> None:
    scene = _ApprovedScene()
    scene.table[30] = (1, _DESIGNER)
    reads = []

    def claims() -> set[int]:
        reads.append(True)
        if ledger == 'unreadable':
            msg = 'box ledger is unreadable'
            raise OSError(msg)
        return {31}

    code, lines = scene.stop(orphans=_ORPHANS, claimed=claims)
    assert code == 3
    assert scene.killed == []
    assert reads == []  # Explicit identity never substitutes for the existing orphan/claim door.
    assert '--pid 30' in '\n'.join(lines)

    code, lines = door.stop(
        30,
        dict(scene.table),
        dry_run=False,
        kill=scene.kill,
        born=scene.born,
        orphans=_ORPHANS,
        claimed=claims,
    )
    assert code == 3
    assert scene.killed == []
    assert reads == [True]
    assert 'ledger' in '\n'.join(lines) if ledger == 'unreadable' else 'box claim' in '\n'.join(lines)


@pytest.mark.parametrize(
    ('command', 'orphans'),
    [
        ('python scratch/temporary_controller.py', ()),
        ('python orphan_service.py', (r'orphan_service\.py',)),
        (_WORKER, ()),
    ],
)
def test_approval_cannot_replace_a_registered_orphan_roles_existing_checks(command, orphans) -> None:
    scene = _ApprovedScene()
    scene.table[30] = (40, command)  # Its real parent is alive, so an orphan-shaped command proves nothing.
    code, lines = scene.stop(orphans=orphans, claimed=_none_claimed)
    assert code == 3
    assert scene.killed == []
    assert '--pid 30' in '\n'.join(lines)


def test_a_proven_orphaned_worker_uses_its_existing_door_not_the_approval_override() -> None:
    scene = _ApprovedScene()
    scene.table[30] = (90, _WORKER)
    scene.table.pop(40)
    assert scene.stop()[0] == 3
    assert scene.killed == []
    assert door.stop(30, dict(scene.table), dry_run=False, kill=scene.kill, born=scene.born)[0] == 0
    assert scene.killed == [32, 31, 30]


@pytest.mark.parametrize(
    ('command', 'orphans'),
    [
        ('python -m dev_lab.dev.forge serve', ()),
        (_DESIGNER, _ORPHANS),
        ('python orphan_service.py', (r'orphan_service\.py',)),
        (_WORKER, ()),
    ],
)
def test_a_proved_child_with_a_special_lifecycle_blocks_approval_before_the_controller_stops(command, orphans) -> None:
    scene = _ApprovedScene()
    scene.table[31] = (30, command)
    code, lines = scene.stop(orphans=orphans, claimed=_none_claimed)
    assert code == 3
    assert scene.killed == []
    assert '--pid 31' in '\n'.join(lines)


def test_a_queued_ordinary_gate_child_is_not_a_special_lifecycle_and_remains_stoppable() -> None:
    scene = _ApprovedScene()
    assert identify(scene.table[31][1])
    assert scene.stop()[0] == 0
    assert scene.killed == [30, 32, 31]


def test_special_roles_on_excluded_old_ppid_foreign_branches_do_not_expand_the_approved_scope() -> None:
    scene = _ApprovedScene()
    scene.table |= {25: (30, 'python -m dev_lab.dev.forge serve'), 26: (25, _DESIGNER)}
    scene.created |= {25: 80, 26: 103}
    assert scene.stop(orphans=_ORPHANS)[0] == 0
    assert scene.killed == [30, 32, 31]
    assert {25, 26, 40} <= scene.table.keys()


def test_a_venv_build_and_its_follow_are_runs_the_build_lock_wall_may_name() -> None:
    """#1002: the build lock's wall names ``stoprun --pid <holder>``; a door that refused the holder taught nothing."""
    assert identify('python.exe -m dev_lab.dev.dep --bootstrap D:/r/.claude/worktrees/w')
    assert identify('python.exe -m dev_lab.dev.venvfollow --root D:/r/.claude/worktrees/w')
    assert not identify('python.exe -m dev_lab.dev.depcites'), 'PLANTED CONTROL: a sibling module is no build'


# AN ORPHAN OF THIS CHECKOUT (2026-11-28, forge comment 44829 on v1 #1; reworked after the #1128 review): a
# `sh mutate2.sh` tree whose shell TaskStop had killed matched no signature and no orphan role, and RAW-PROCESS-KILL
# refused taskkill. Its ROOT works in the checkout's output/ AND its environment names this session -- place is not
# ownership, because every worktree's output resolves to the MAIN checkout's output/.

_SH = '"D:/Program Files/Git/usr/bin/sh.exe" mutate2.sh'
_SH_EXE = 'D:/Program Files/Git/usr/bin/sh.exe'
_ME = {'LAB_SESSION': 'lab-session-0001', 'CLAUDE_CODE_SESSION_ID': 'native-session-mine'}
_OTHER = {'LAB_SESSION': 'lab-session-0001', 'CLAUDE_CODE_SESSION_ID': 'native-session-other'}
_MINE = Session(tuple(_ME.items()))
_BORN = {45588: 100, 51136: 101, 11972: 102, 32384: 103}


def _mutation_tree(checkout: Path, cwd: Path | str) -> tuple[dict, dict, dict]:
    """The measured shape: an orphaned sh -> sh -> cargo -> a test exe built under output/."""
    table = {45588: (38460, _SH), 51136: (45588, _SH), 11972: (51136, 'cargo.exe test'), 32384: (11972, 'geom.exe')}
    cwds = dict.fromkeys(table, str(cwd))
    exes = {45588: _SH_EXE, 51136: _SH_EXE, 11972: 'C:/cargo.exe', 32384: str(checkout / 'output' / 'geom.exe')}
    return table, cwds, exes


def _stop_in(
    checkout: Path,
    tree: tuple[dict, dict, dict],
    killed: list[int],
    *,
    root_env: dict | None = _ME,
    claimed: Callable[[], set[int]] = _none_claimed,
    born: CreationClock = _BORN.get,
    holders: Callable[[], list[Holder]] = list,
    environments: dict | None = None,
    refresh: Callable[[], Snapshot] | None = None,
    moved: frozenset[int] = frozenset(),
    gone: Callable[[int, float], bool] = _gone_at_once,
    dry_run: bool = False,
) -> tuple[int, list[str]]:
    table, cwds, exes = tree
    envs = {45588: root_env, **(environments or {})}
    return stop(
        45588, table, dry_run=dry_run, kill=killed.append, claimed=claimed, born=born, checkout=checkout, cwds=cwds,
        executables=exes, mine=_MINE, identity_of=envs.get, holders=holders, moved=moved, gone=gone, stamps=_BORN,
        refresh=refresh or (lambda: _frozen(table, cwds, exes, _BORN)),
    )  # fmt: skip


def test_an_orphan_of_this_session_working_in_output_is_stopped_root_first(tmp_path: Path) -> None:
    tree = _mutation_tree(tmp_path, tmp_path / 'output' / 'logs' / 'review')
    killed: list[int] = []
    code, lines = _stop_in(tmp_path, tree, killed)
    assert code == 0, lines
    assert killed == [45588, 51136, 11972, 32384]
    assert 'orphan of this checkout' in lines[0]
    assert 'names this session' in lines[0]


def test_a_dry_run_lists_the_root_first_and_stops_nothing(tmp_path: Path) -> None:
    killed: list[int] = []
    code, lines = _stop_in(tmp_path, _mutation_tree(tmp_path, tmp_path / 'output'), killed, dry_run=True)
    assert code == 0, lines
    assert killed == []
    assert [line.split()[2] for line in lines[1:]] == ['45588', '51136', '11972', '32384']


def test_an_orphan_whose_root_runs_a_scratch_executable_is_an_orphan_of_this_checkout(tmp_path: Path) -> None:
    table, cwds, exes = _mutation_tree(tmp_path, tmp_path.parent)
    exes[45588] = str(tmp_path / 'scratch' / 'probe.exe')
    code, lines = _stop_in(tmp_path, (table, cwds, exes), [])
    assert code == 0, lines
    assert 'scratch' in lines[0]


def test_place_is_not_ownership_another_session_s_orphan_in_main_output_is_refused(tmp_path: Path) -> None:
    """PLANTED (#1128 review, blocking 1): a vendor server another session launched sits in MAIN's output/ too."""
    tree = _mutation_tree(tmp_path, tmp_path / 'output' / 'logs' / 'run')
    for root_env in (_OTHER, {}, None):
        killed: list[int] = []
        code, lines = _stop_in(tmp_path, tree, killed, root_env=root_env)
        assert code == 3, lines
        assert killed == []
        said = '\n'.join(lines)
        assert 'nor is it an orphan of this checkout' in said
        assert 'from the session that started it' in said
        assert 'signatures = [' not in said, 'a signature cannot reach an orphan: the run exit is the wrong advice'


def test_a_live_holder_that_could_own_it_refuses_the_main_output_root(tmp_path: Path) -> None:
    """PLANTED (#1128 review, blocking 1): a dead-parent root in main/output/logs, an unrelated controller holding.

    A forge producer names no session, so it could have started it.
    """
    tree = _mutation_tree(tmp_path, tmp_path / 'output' / 'logs' / '26' / '11' / '28' / 'review')
    killed: list[int] = []
    code, lines = _stop_in(
        tmp_path, tree, killed, holders=lambda: [Holder(777, 'forge run tests/fast on 9fc0cef9a277')],
        environments={777: {}},
    )  # fmt: skip
    assert code == 3, lines
    assert killed == []
    assert 'a live holder could own it: 777' in '\n'.join(lines)


def test_an_orphan_of_this_checkout_is_refused_naming_each_condition_that_failed(tmp_path: Path) -> None:
    """PLANTED CONTROLS: outside the checkout, a live unrelated parent, a tracked tree -- each alone refuses."""
    killed: list[int] = []

    def refused(cwd: Path | str, table_edit: dict | None = None, born: CreationClock = _BORN.get) -> str:
        table, cwds, exes = _mutation_tree(tmp_path, cwd)
        table.update(table_edit or {})
        code, lines = _stop_in(tmp_path, (table, cwds, exes), killed, born=born)
        assert code == 3, lines
        return '\n'.join(lines)

    outside = refused(tmp_path.parent / 'elsewhere')
    assert 'outside this checkout' in outside
    assert 'its cwd' in outside
    assert 'its executable' in outside
    alive = {45588: (7, _SH), 7: (1, 'explorer.exe')}
    parented = refused(tmp_path / 'output', alive, born={45588: 200, 7: 100, **_BORN}.get)
    assert 'parent 7 is alive' in parented
    tracked = refused(tmp_path / 'src' / 'pkg')
    assert "under 'src'" in tracked
    assert 'output/' in tracked
    assert 'scratch/' in tracked
    assert killed == []


def test_a_descendant_in_output_does_not_make_an_orphaned_root_this_checkout_s(tmp_path: Path) -> None:
    """The ROOT's place decides, never a descendant's.

    MEASURED 2026-11-28: 149 of 479 processes on a workstation had a gone parent -- explorer.exe and every agent
    session's node.exe among them. A descendant's place would admit a session whose shell merely cd-ed into output/.
    """
    table, cwds, exes = _mutation_tree(tmp_path, tmp_path / 'output')
    cwds[45588] = str(tmp_path)  # the root sits at the checkout's top, like an agent session
    killed: list[int] = []
    code, lines = _stop_in(tmp_path, (table, cwds, exes), killed)
    assert code == 3, lines
    assert killed == []
    assert 'checkout root' in '\n'.join(lines)


def test_an_orphan_of_this_checkout_still_may_not_hold_a_box_claim(tmp_path: Path) -> None:
    killed: list[int] = []
    code, lines = _stop_in(tmp_path, _mutation_tree(tmp_path, tmp_path / 'output'), killed, claimed=lambda: {32384})
    assert code == 3
    assert 'holds a box claim' in lines[0]
    assert killed == []


def test_a_pid_reused_between_the_census_and_the_kill_is_never_stopped(tmp_path: Path) -> None:
    """PLANTED (#1128 review, blocking 2): one snapshot per decision; the root re-read right before the first kill."""
    tree = _mutation_tree(tmp_path, tmp_path / 'output')
    killed: list[int] = []
    code, lines = _stop_in(tmp_path, tree, killed, moved=frozenset({51136}))
    assert code == 3
    assert 'moved under [51136]' in lines[0]
    reborn = {**_BORN, 45588: 999}  # the root's number now names a process created after the snapshot
    code, lines = _stop_in(tmp_path, tree, killed, born=reborn.get, refresh=lambda: _frozen(tree[0], tree[1], tree[2]))
    assert code == 3, lines
    assert 'changed since it was judged' in lines[-1]
    assert killed == []


def test_a_member_reused_after_the_snapshot_is_skipped_and_the_rest_still_stop(tmp_path: Path) -> None:
    tree = _mutation_tree(tmp_path, tmp_path / 'output')
    live = {**_BORN, 11972: 555}
    killed: list[int] = []
    pinned = dict(_BORN)
    code, lines = stop(
        45588, tree[0], dry_run=False, kill=killed.append, claimed=_none_claimed, born=live.get, checkout=tmp_path,
        cwds=tree[1], executables=tree[2], stamps=pinned, mine=_MINE, identity_of={45588: _ME}.get, holders=list,
        gone=_gone_at_once, refresh=lambda: _frozen(*tree, _BORN),
    )  # fmt: skip
    assert code == 0, lines
    assert killed == [45588, 51136, 32384]
    assert any('skipped 11972' in line for line in lines)


def test_the_root_s_place_is_rechecked_right_before_the_first_kill(tmp_path: Path) -> None:
    table, cwds, exes = _mutation_tree(tmp_path, tmp_path / 'output')
    moved_out = {**cwds, 45588: str(tmp_path / 'src')}
    killed: list[int] = []
    code, lines = _stop_in(
        tmp_path, (table, cwds, exes), killed, refresh=lambda: _frozen(table, moved_out, exes, _BORN)
    )
    assert code == 3, lines
    assert 'left this checkout`s regenerable trees' in lines[-1]
    assert killed == []


def test_a_loop_root_s_child_born_after_the_snapshot_is_stopped_too(tmp_path: Path) -> None:
    """PLANTED (#1128 review, blocking 3): the loop started its next cargo before it was stopped; that one goes too.

    A process provably OLDER than the stopped parent it names wears a stale ppid and is spared; one whose birth cannot
    be ordered is reported, never stopped.
    """
    table, cwds, exes = tree = _mutation_tree(tmp_path, tmp_path / 'output')
    after = {
        **table,
        60001: (45588, 'cargo.exe test (the next one)'),
        60002: (60001, 'geom.exe (the next one)'),
        60003: (51136, 'an older stranger wearing a stale ppid'),
        60004: (11972, 'unreadable birth'),
    }
    stamps = {**_BORN, 60001: 300, 60002: 301, 60003: 50}
    reads = iter([_frozen(table, cwds, exes, _BORN), _frozen(after, {}, {}, stamps)])
    killed: list[int] = []
    code, lines = _stop_in(tmp_path, tree, killed, born={**stamps}.get, refresh=lambda: next(reads))
    assert code == 0, lines
    assert killed == [45588, 51136, 11972, 32384, 60001, 60002]
    said = '\n'.join(lines)
    assert 'born after the snapshot under 45588' in said
    assert 'unproven: 60004' in said
    assert '60003' not in said


def test_a_member_still_alive_after_the_stop_is_reported_partial(tmp_path: Path) -> None:
    killed: list[int] = []
    code, lines = _stop_in(
        tmp_path, _mutation_tree(tmp_path, tmp_path / 'output'), killed, gone=lambda pid, _s: pid != 11972
    )
    assert code == 3
    assert 'partial: still alive' in lines[-1]
    assert '11972' in lines[-1]


def test_a_stranger_wearing_a_stale_ppid_is_never_part_of_the_tree(tmp_path: Path) -> None:
    """PLANTED (#1128 review, item 4): the subtree descends only into children no older than their parent."""
    table, cwds, exes = _mutation_tree(tmp_path, tmp_path / 'output')
    table[70000] = (51136, 'an unrelated process older than 51136')
    killed: list[int] = []
    code, lines = _stop_in(tmp_path, (table, cwds, exes), killed, born={**_BORN, 70000: 10}.get)
    assert code == 0, lines
    assert 70000 not in killed


def test_a_real_orphan_of_this_session_in_output_is_stopped_and_one_at_the_top_is_spared(tmp_path: Path) -> None:
    """End to end on the census and the environment reader (PLANTED: the same orphan, at the checkout's top).

    The orphan is the BASE interpreter: a Windows venv's ``python.exe`` is a launcher whose own cwd the census reads as
    the temp directory (measured 2026-11-28), while the interpreter it starts holds the real one. It is handed a test
    session identity; a box that cannot read a process environment (macOS) refuses it, as it must.
    """
    sleeper = 'import time; time.sleep(120)'
    spawn = (
        'import subprocess, sys; d = subprocess.DEVNULL; '
        f'print(subprocess.Popen([sys.argv[2], "-c", "{sleeper}"], cwd=sys.argv[1], '
        'stdin=d, stdout=d, stderr=d).pid)'
    )
    interpreter = getattr(sys, '_base_executable', sys.executable)
    session = {'LAB_SESSION': f'lab-e2e-{os.getpid()}', 'CLAUDE_CODE_SESSION_ID': f'native-e2e-{os.getpid()}'}
    (tmp_path / 'output' / 'run').mkdir(parents=True)
    orphans: dict[int, int | None] = {}
    for cwd in (tmp_path / 'output' / 'run', tmp_path):
        launched = subprocess.run(
            [sys.executable, '-c', spawn, str(cwd), interpreter], capture_output=True, text=True, encoding='utf-8',
            timeout=60, check=True, env={**os.environ, **session},
        )  # fmt: skip
        pid = int(launched.stdout.strip())
        orphans[pid] = creation_stamp(pid)
    working, at_top = orphans
    caller = Session(tuple(session.items()))
    try:
        snap = snapshot(creation_stamp)
        for _ in range(100):
            if snap.cwds.get(working) and snap.cwds.get(at_top):
                break
            time.sleep(0.1)
            snap = snapshot(creation_stamp)
        readable = sys.platform in {'win32', 'linux'}
        for pid, expect in ((at_top, 3), (working, 0 if readable else 3)):
            code, lines = stop(
                pid, snap.table, dry_run=False, claimed=_none_claimed, checkout=tmp_path, cwds=snap.cwds,
                executables=snap.executables, stamps=snap.stamps, moved=snap.moved, mine=caller, holders=list,
            )  # fmt: skip
            assert code == expect, lines
            assert expect == 0 or pid != at_top or 'checkout root' in '\n'.join(lines)
        for _ in range(100):
            if not readable or working not in process_table():
                break
            time.sleep(0.1)
        assert (working not in process_table()) == readable
        assert at_top in process_table()
    finally:
        for pid, stamp in orphans.items():
            if stamp is not None and creation_stamp(pid) == stamp:  # never a process that reused the number
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGTERM)

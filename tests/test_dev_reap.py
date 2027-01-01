"""``dev_lab.dev.reap`` -- the family's leaked processes are listed and stopped; a live or foreign one never is.

PLANTED census rows drive the judgment both ways.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev import _reap_rows as reap_rows
from dev_lab.dev import liverun, msystree, reap, stoprun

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
    assert [hit.process.pid for hit in found] == [70], 'D496: --apply stops it'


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


def test_a_box_holder_whose_parent_is_dead_or_recycled_is_a_finding_a_parented_one_is_not(tmp_path: Path) -> None:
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
    assert all(hit.row is reap.BOX_HOLDER for hit in found), 'D503: --apply stops it; 73 has a live parent'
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


@pytest.mark.parametrize(
    ('line', 'bound'),
    [
        (r'"C:\Program Files\Git\usr\bin\timeout.exe" 50m /d/v/python.exe -m dev_lab.dev.forgefeed await', 3000.0),
        ('/usr/bin/timeout 2h bash x.sh', 7200.0),
        ('TIMEOUT.EXE 30s bash x.sh', 30.0),
        ('timeout 1.5h bash x.sh', 5400.0),
        ('timeout 1d bash x.sh', 86400.0),
        ('timeout 120 bash x.sh', 120.0),
        ('timeout -k 10s 50m bash x.sh', 3000.0),
        ('timeout --signal=TERM 50m bash x.sh', 3000.0),
        ('timeout -s KILL --foreground 5m bash x.sh', 300.0),
        ('C:/Git/usr/bin/timeout.exe --kill-after 10s 1m x', 60.0),
        ('timeoutx 50m bash x.sh', None),
        (r'"C:\a b\bash.exe" timeout 5m x', None),
    ],
)
def test_every_timeout_launcher_shape_declares_its_bound(line: str, bound: float | None) -> None:
    """Git for Windows' quoted ``timeout.exe`` with a unit suffix and POSIX paths after it is a bound (D496)."""
    assert reap.declared_bound(line) == bound


def test_a_git_for_windows_timeout_wake_is_live_inside_its_bound_reaped_past_it(tmp_path: Path) -> None:
    """The deliberate background wake the reaper kept stopping at 0.3 h: live to start + 50 min, a leak after."""
    wake = r'"C:\Program Files\Git\usr\bin\timeout.exe" 50m '
    wake += '/d/r/.venv/Scripts/python.exe -m dev_lab.dev.forgefeed await'
    assert _find([_p(110, 999, wake, age=1080.0)], tmp_path) == []
    assert _find([_p(111, 999, wake, age=3100.0)], tmp_path) == [111], 'PLANTED CONTROL: past its bound it is reaped'


def test_a_timeout_bound_outranks_the_scratch_monitor_budget_for_the_root_and_its_children(tmp_path: Path) -> None:
    """2026-12-05: ``timeout 50m bash <checkout>/scratch/x.sh`` was stopped as scratch-monitor (60 s budget)."""
    run = 'timeout 50m bash /d/repo/scratch/fit/x.sh --steps 9'
    shell = f'{_SHELL} /d/repo/scratch/fit/x.sh --steps 9'
    assert _find([_p(120, 999, run, age=600.0)], tmp_path) == []
    child = [_p(121, 999, run, age=600.0), _p(122, 121, shell, age=599.0), _p(123, 122, shell, age=1.0)]
    assert _find(child, tmp_path) == []
    assert _find([_p(124, 999, run, age=3100.0)], tmp_path) == [124], 'PLANTED CONTROL: past its bound it is reaped'


def test_a_tree_mid_git_operation_is_reported_never_stopped(tmp_path: Path) -> None:
    """A kill inside a merge, rebase, cherry-pick or push, or holding index.lock, leaves the checkout broken."""
    checkout = tmp_path / 'co'
    (checkout / '.git').mkdir(parents=True)
    script = f'{_SHELL} /d/repo/scratch/integrator/land.sh 12'
    root = _p(130, 999, script)
    killed: list[int] = []
    for marker in ('index.lock', 'MERGE_HEAD', 'CHERRY_PICK_HEAD', 'rebase-merge'):
        target = checkout / '.git' / marker
        target.mkdir() if marker.startswith('rebase') else target.write_text('', encoding='utf-8')
        census = [root, _p(131, 130, 'sh -c true', cwd=str(checkout / 'src'))]
        found = reap.find(census, me=1, transcripts=tmp_path, now=time.time())
        assert [hit.process.pid for hit in found] == [130]
        assert marker in found[0].kept
        assert reap.reap(found, kill=lambda pid: killed.append(pid) or frozenset({pid}))[0].startswith('reap: left 130')
        assert killed == [], marker
        assert 'NOT STOPPED' in found[0].line()
        target.rmdir() if target.is_dir() else target.unlink()
    for git in (
        'git push origin pr/a/b',
        'C:/Git/cmd/git.exe -C /d/r rebase origin/x',
        '"C:/Program Files/Git/cmd/git.EXE" -C D:/r merge --ff-only --quiet 5e1dad0c',
        'git-remote-https origin u',
    ):
        found = reap.find([root, _p(132, 130, git)], me=1, transcripts=tmp_path, now=time.time())
        assert found[0].kept, git
    found = reap.find([root, _p(133, 130, 'git status --porcelain', cwd=str(checkout))], me=1, transcripts=tmp_path,
                      now=time.time())  # fmt: skip
    assert found[0].kept == '', 'PLANTED CONTROL: a read-only git in a quiet checkout is stopped'


def test_a_reclaim_run_is_live_work_up_to_its_lock_staleness(tmp_path: Path) -> None:
    """A detached reclaim judges every worktree (~250 on a consumer, MEASURED 2026-12-04): minutes past 600 s."""
    run = _p(70, 999, f'{_OLD_VENV} -m dev_lab.dev.reclaimrun --root C:/repo --batch 10', age=1800.0)
    assert _find([run], tmp_path) == []
    stale = _p(71, 999, run.command_line, age=7 * 3600.0)
    assert _find([stale], tmp_path) == [71], 'PLANTED CONTROL: past its lock staleness it is a leak'


@pytest.mark.parametrize('verb', ['venvfollow --root D:/repo', 'dep --bootstrap D:/repo --no-native'])
def test_a_follow_of_the_main_checkout_is_live_work_until_its_ceiling(tmp_path: Path, verb: str) -> None:
    """2026-12-31: stopped at 600 s inside its fast-forward, it left 1029 changed files in the shared checkout."""
    run = f'{_OLD_VENV} -m dev_lab.dev.{verb}'
    assert _find([_p(72, 999, run, age=3600.0)], tmp_path) == []
    past = _p(73, 999, run, age=reap_rows.DETACHED_VERB_S + 1)
    assert _find([past], tmp_path) == [73], 'PLANTED CONTROL: past its ceiling it is a leak'
    assert not reap.family_orphan({73: past}, past), 'the live-run guard still protects its tree'


def test_a_tree_holding_a_box_claim_is_never_stopped_as_an_orphan(tmp_path: Path) -> None:
    """A deliberate job holding a claim (kept, external or its own) is judged by the ledger, never by a row."""
    job = _p(80, 999, f'{_SHELL} /d/repo/scratch/integrator/land.sh 12 13')
    census = [job, _p(81, 80, f'{_OLD_VENV} -m dev_lab.dev.verify -- tests')]
    found = reap.find(census, me=1, transcripts=tmp_path, now=time.time(), claimed={81})
    assert found == []
    assert _find(census, tmp_path) == [80], 'PLANTED CONTROL: without a claim the orphan is reaped'


def test_a_background_task_inside_its_own_timeout_bound_is_live_past_it_reaped(tmp_path: Path) -> None:
    """D496: the harness shell exits by design; ``timeout 3000`` is the job's own bound, read from the census."""
    land = 'timeout.exe 3000 bash /d/repo/scratch/integrator/land.sh 12 13'
    shell = f'{_SHELL} /d/repo/scratch/integrator/land.sh 12 13'
    inside = [_p(100, 999, land, age=2000.0), _p(101, 100, shell, age=1999.0)]
    assert _find(inside, tmp_path) == []
    past = [_p(100, 999, land, age=3100.0), _p(101, 100, shell, age=3099.0)]
    assert _find(past, tmp_path) == [100], 'PLANTED CONTROL: past its own bound it is reaped, with its tree'


def test_sweep_stops_what_apply_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The machine hearer's tick stops every finding: an orphaned box holder goes too (D503)."""
    census = [_p(90, 999, _WALLS), _p(91, 999, 'C:/x/vendor.exe --solve')]
    monkeypatch.setattr(reap, 'processes', lambda: census)
    monkeypatch.setattr(reap, '_claims', lambda: ({91}, {91}))
    monkeypatch.setattr(reap, '_transcripts', lambda: tmp_path)
    killed: list[int] = []
    lines = reap.sweep(kill=lambda pid: killed.append(pid) or frozenset({pid}))
    assert sorted(killed) == [90, 91]
    stopped = 'reap: stopped 91 box-holder and its tree (1 gone) -- holds a box claim and parent 999 is dead: '
    assert f"{stopped}'C:/x/vendor.exe --solve'" in lines


def test_a_stop_line_names_what_it_matched(tmp_path: Path) -> None:
    """A stop line says what it stopped: the finding's cause and command line, as the report line does.

    v1 #705: the hearer's stderr held twelve ``reap: stopped <pid> family-module and its tree`` lines and not one said
    WHAT was stopped -- whether the reaper took the machine hearer could not be read from its own log.
    """
    found = reap.find([_p(90, 999, _WALLS)], me=1, transcripts=tmp_path, now=time.time())
    (line,) = reap.reap(found, kill=lambda pid: frozenset({pid}))
    assert line.startswith('reap: stopped 90 walls and its tree (1 gone) -- parent 999 is dead')
    assert line.endswith(f': {_WALLS!r}')


def test_a_detached_deploy_fleet_is_live_work_up_to_its_own_wall(tmp_path: Path) -> None:
    """2026-12-04: a deploy waits up to 45 min for a live serve tick, then up to DEPLOY_S for its remotes.

    Started detached (its shell gone), its tree holds each account's ssh: the catch-all's 600 s would kill a deploy
    mid-way. PLANTED CONTROL: past its wall it is a leak.
    """
    from dev_lab.dev.hpcaccount.transport import DEPLOY_S  # noqa: PLC0415 -- the bound the row must sit past

    line = 'C:/k/.venv/Scripts/python.exe -m dev_lab.dev.hpcaccount deploy-fleet --at-integration --account u1'
    assert _find([_p(80, 999, line, age=DEPLOY_S + 1800.0)], tmp_path) == []
    inner = 'C:/k/.claude/worktrees/deploy-at-integration-x/.venv/Scripts/python.exe -m dev_lab.dev.hpcaccount '
    assert _find([_p(81, 999, inner + 'deploy-fleet --account=u1 --pinned abc', age=DEPLOY_S)], tmp_path) == []
    assert _find([_p(82, 999, line, age=3 * DEPLOY_S)], tmp_path) == [82]


def test_a_scan_that_finds_nothing_says_so_and_what_it_scanned(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """Silence is never the answer: an empty report names the scan."""
    monkeypatch.setattr(reap, '_found', lambda: ([], 42))
    assert reap.main([]) == 0
    said = ''.join(capsys.readouterr())
    assert 'reap: nothing to reap -- scanned 42 processes' in said


def test_a_consent_code_watcher_inside_its_timeout_bound_is_never_reaped(tmp_path: Path) -> None:
    """2026-12-05 night retro: the reaper stopped consent-code watchers as "family-module, parent dead".

    The exact line: ``timeout 15m bash -c "tail -f output/logs/<d>/consent/code.txt | ..."`` -- a bounded watcher, so
    the ``bash -c`` under ``timeout 15m`` and every child of it are live until the bound (D496, #1587).
    """
    code = 'output/logs/26/12/05/consent/code.txt'
    grant = f'{_OLD_VENV} -m dev_lab.ops.consent grant output/logs/26/12/05/consent/freeze-abc.json --code -'
    watcher = f'timeout 15m bash -c "tail -f {code} | head -1 | {grant}"'
    census = [
        _p(200, 999, watcher, age=700.0),
        _p(201, 200, f'{_SHELL} -c "tail -f {code} | head -1 | {grant}"', age=699.0),
        _p(202, 201, f'tail -f {code}', age=698.0),
        _p(203, 201, grant, age=698.0),
    ]
    assert _find(census, tmp_path) == []
    orphan = _p(204, 999, grant, age=reap_rows.DETACHED_VERB_S + 1)
    assert _find([orphan], tmp_path) == [204], 'PLANTED CONTROL: the same module unbounded, past its budget, is reaped'


_CLAUDE = 'C:/npm/claude-code/bin/claude.exe'
_BREAKGLASS = f'{_OLD_VENV} -m dev_lab.dev.forge pr breakglass 3156 --queue'


def _owned(census: list[Process], tmp_path: Path, owners: dict[int, int], me: int = 1) -> list[int]:
    found = reap.find(census, me=me, transcripts=tmp_path, now=time.time(), owner=owners.get)
    return [hit.process.pid for hit in found]


def test_a_background_run_of_a_live_session_is_kept_though_its_shell_is_dead(tmp_path: Path) -> None:
    """2026-12-05: a harness's per-call shell exits by design; the run's environment names its live session."""
    census = [_p(5, 2, _CLAUDE, age=90000.0, exe=_CLAUDE), _p(48996, 46696, _BREAKGLASS)]
    assert _owned(census, tmp_path, {48996: 5}) == []


def test_a_script_is_kept_when_only_the_program_under_it_names_its_live_session(tmp_path: Path) -> None:
    """2027-01-01: Git Bash shows a reader no variable it was given; four live proof runs were stopped for it.

    PLANTED CONTROLS: a tree in which no process names one, and one whose named session is gone, are reaped.
    """
    session = _p(5, 2, _CLAUDE, age=90000.0, exe=_CLAUDE)
    script = [
        _p(100, 999, 'bash.exe D:/w/scratch/go.sh Proof.lean', age=1500.0),
        _p(101, 100, 'bash.exe D:/w/scratch/go.sh Proof.lean', age=1499.0),
        _p(102, 101, 'lean.exe Proof.lean', age=1499.0),
    ]
    assert _owned([session, *script], tmp_path, {102: 5}) == []
    assert _owned([session, *script], tmp_path, {}) == [100]
    assert _owned(script, tmp_path, {102: 5}) == [100]


def test_a_session_whose_client_updated_itself_still_owns_its_runs(tmp_path: Path) -> None:
    """Measured 2026-12-22: the running client's file is renamed by its update, and its runs lost their owner."""
    session = _p(5, 2, 'C:/bin/claude.EXE --continue', age=90000.0, exe='C:/bin/claude.exe.old.1797507001516.6392')
    assert _owned([session, _p(48996, 46696, _BREAKGLASS)], tmp_path, {48996: 5}) == []


def test_a_script_git_bash_execed_is_still_inside_the_timeout_above_it(tmp_path: Path) -> None:
    """``timeout 45m bash -c 'sleep 25m; bash scratch/x.sh'``: the exec ended the Windows parent, not the bound.

    PLANTED CONTROLS: the same rows without Git Bash's table, and past the bound.
    """
    listing = (
        '      PID    PPID    PGID     WINPID   TTY         UID    STIME COMMAND\n'
        '   623518       1  623518       1292  ?        9253020 14:17:39 /usr/bin/bash\n'
        '   623521  623518  623521        300  ?        9253020 14:17:39 /usr/bin/timeout\n'
        'S  623522  623521  623521        301  ?        9253020 14:42:39 /usr/bin/bash\n'
    )
    parents = msystree.parsed(listing)
    assert parents == {300: 1292, 301: 300}
    bound = "timeout 45m bash -c 'sleep 25m; bash /d/repo/scratch/wave/x.sh'"

    def census(age: float) -> list[Process]:
        return [_p(300, 999, bound, age=age), _p(301, 31192, f'{_SHELL} /d/repo/scratch/wave/x.sh', age=age - 1500.0)]

    assert _find(census(1600.0), tmp_path) == [301]
    assert _find(list(msystree.rejoined(census(1600.0), parents)), tmp_path) == []
    assert _find(list(msystree.rejoined(census(3000.0), parents)), tmp_path) == [300]


@pytest.mark.parametrize(
    ('parents', 'stopped'),
    [(None, [90]), ({301: 300}, [90, 302]), ({}, [90, 301, 302])],
    ids=['no answer', 'answered', 'control: read as empty'],
)
def test_a_git_bash_table_that_does_not_answer_stops_no_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parents: dict[int, int] | None, stopped: list[int]
) -> None:
    """2026-12-27: a script inside its ``timeout 50m`` was stopped between two commits, its table unread."""
    script = '/d/repo/scratch/commit3.sh'
    census = [
        _p(300, 999, f'timeout 50m bash {script}', age=360.0), _p(301, 998, f'{_SHELL} {script}', age=360.0),
        _p(90, 997, _WALLS), _p(302, 996, 'C:/x/vendor.exe --solve'),
    ]  # fmt: skip
    monkeypatch.setattr(reap, 'processes', lambda: census)
    monkeypatch.setattr(reap, 'msys_parents', lambda _census: parents)
    monkeypatch.setattr(reap, '_claims', lambda: ({302}, {302}))
    monkeypatch.setattr(reap, '_transcripts', lambda: tmp_path)
    monkeypatch.setattr(reap, 'long_lived', set)
    monkeypatch.setattr(reap, 'owner', lambda _pid: None)
    killed: list[int] = []
    reap.sweep(kill=lambda pid: killed.append(pid) or frozenset({pid}))
    assert sorted(killed) == stopped


def test_each_running_git_bash_is_asked_for_its_own_table(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two installations keep two tables; the one on ``PATH`` need not be the one that runs. One silent: no answer."""
    census = [
        _p(300, 999, 'timeout 9m x', exe='C:/A/usr/bin/timeout.exe'),
        _p(301, 999, 'bash x', exe='D:/B b/usr/bin/bash.exe'),
        _p(302, 999, 'python x', exe='C:/py/python.exe'),
    ]
    tables = msystree._tables(census)
    assert {one.as_posix() for one in tables} == {'C:/A/usr/bin/ps.exe', 'D:/B b/usr/bin/ps.exe'}
    asked: list[str] = []
    codes = {'A': 0, 'B b': 0}

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        home = argv[0].replace('\\', '/').split('/')[-4]
        asked.append(home)
        base = 10 if home == 'A' else 70
        listing = f'{base} 1 {base} {base * 100} ?\n{base + 1} {base} {base} {base * 100 + 1} ?\n'
        return subprocess.CompletedProcess(argv, codes[home], stdout=listing, stderr='')

    monkeypatch.setattr(msystree.os, 'name', 'nt')
    monkeypatch.setattr(msystree, '_tables', lambda _census: tables)
    monkeypatch.setattr(msystree._door, 'run', run)
    assert msystree.msys_parents(census) == {1001: 1000, 7001: 7000}
    assert sorted(asked) == ['A', 'B b']
    codes['B b'] = 1
    assert msystree.msys_parents(census) is None


def test_a_reaper_in_one_session_spares_another_live_sessions_run(tmp_path: Path) -> None:
    census = [
        _p(5, 2, _CLAUDE, age=90000.0, exe=_CLAUDE), _p(6, 2, _CLAUDE, age=90000.0, exe=_CLAUDE),
        _p(7, 6, _SHELL), _p(48996, 46696, _BREAKGLASS),
    ]  # fmt: skip
    assert _owned(census, tmp_path, {48996: 5, 7: 6}, me=7) == []


def test_a_run_whose_owning_session_is_gone_is_judged_by_its_budget(tmp_path: Path) -> None:
    census = [_p(48996, 46696, _BREAKGLASS, age=reap_rows.DETACHED_VERB_S + 1)]
    assert _owned(census, tmp_path, {48996: 5}) == [48996]


def test_an_owner_pid_recycled_or_no_session_does_not_spare(tmp_path: Path) -> None:
    young = _p(5, 2, _CLAUDE, age=10.0, exe=_CLAUDE)
    editor = _p(5, 2, 'C:/x/editor.exe', age=90000.0)
    for owner in (young, editor):
        stale = _p(48996, 46696, _BREAKGLASS, age=reap_rows.DETACHED_VERB_S + 1)
        assert _owned([owner, stale], tmp_path, {48996: 5}) == [48996]


def test_a_hung_hook_is_reaped_even_inside_a_live_session(tmp_path: Path) -> None:
    """A hook's orphan answers no one, whichever session it inherited."""
    census = [_p(5, 2, _CLAUDE, age=90000.0, exe=_CLAUDE), _p(10, 999, _WALLS)]
    assert _owned(census, tmp_path, {10: 5}) == [10]


@pytest.mark.parametrize(
    'verb',
    ['forge pr breakglass 3156 --queue', 'forge breakglass 3156', 'integrate promote', 'consent grant req.json'],
)
def test_a_detached_family_verb_outlives_the_catch_all_until_its_ceiling(tmp_path: Path, verb: str) -> None:
    """A verb designed to outlive its launcher is no leak at 1 h; past DETACHED_VERB_S it is."""
    pkg = 'ops' if verb.startswith('consent') else 'dev'
    cmd = f'{_OLD_VENV} -m dev_lab.{pkg}.{verb}'
    assert _find([_p(48996, 46696, cmd, age=3600.0)], tmp_path) == []
    assert _find([_p(48996, 46696, cmd, age=reap_rows.DETACHED_VERB_S + 1)], tmp_path) == [48996]


_AWAIT = '/d/r/.venv/Scripts/python.exe -m dev_lab.dev.forgefeed await --session abc'
_BOUNDED_SHELL = f'{_SHELL} -c \'cd /d/r && timeout 30m {_AWAIT} --timeout "25 min"\''


@pytest.mark.parametrize(
    ('line', 'bound'),
    [
        (_BOUNDED_SHELL, 1800.0),
        (f'{_AWAIT} --timeout "25 min"', 1500.0),
        (f'{_AWAIT} --timeout=90 s', 90.0),
        (f"{_AWAIT} --timeout '2 h'", 7200.0),
        (_AWAIT, 1500.0),
        (f'{_AWAIT} --follow', None),
        (f"{_SHELL} -c 'make; timeout 5m bash x.sh'", 300.0),
    ],
)
def test_a_self_bounded_wait_declares_the_bound_its_command_line_carries(line: str, bound: float | None) -> None:
    """The ``timeout <D> bash -c '... forgefeed await --timeout <D>'``: read, not restated."""
    assert reap.declared_bound(line) == bound


def test_a_background_shell_await_is_spared_inside_its_bound_and_grace_reaped_past_it(tmp_path: Path) -> None:
    """The reaper killed the bounded await at 0.2 h as a family-module orphan; its launcher exits by design."""
    assert _find([_p(120, 999, _BOUNDED_SHELL, age=720.0)], tmp_path) == []
    assert _find([_p(121, 999, f'{_AWAIT} --timeout "25 min"', age=1500.0 + reap.BOUND_GRACE_S - 1)], tmp_path) == []
    past = reap.find(
        [_p(122, 999, _BOUNDED_SHELL, age=1800.0 + reap.BOUND_GRACE_S + 1)], me=1, transcripts=tmp_path, now=time.time()
    )
    assert [hit.process.pid for hit in past] == [122], 'PLANTED CONTROL: past bound plus grace it is reaped'
    assert 'self-bounded to 30m' in past[0].why
    assert 'elapsed' in past[0].why


@pytest.mark.parametrize(
    ('line', 'row'),
    [
        ('node.exe D:/r/.claude/hooks/deny-commands.cjs D:/r/.claude/hooks/deny-rules.json', 'node-hook'),
        ('node.exe D:/r/.claude/hooks/py.cjs -m dev_lab.dev.walls', 'node-hook'),
        ('git.exe credential-store get', 'credential-helper'),
        ('node.exe D:/r/app/py-commands.cjs', None),
    ],
)
def test_the_guards_the_harness_abandons_are_known_by_their_own_file_names(line: str, row: str | None) -> None:
    """2026-12-31: some 25 guards up to 8 days old sat on one machine; the row looked for ``.js``, they are ``.cjs``."""
    found = [one.name for one in reap_rows.ORPHANS if one.pattern.search(line)]
    assert (row in found) if row else not found

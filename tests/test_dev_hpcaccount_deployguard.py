"""A deploy never queues behind itself: its kit job is polled and bounded, its orphans reaped, its lock wait named.

Measured 2026-12-06 on two accounts: the kit sync's ``sbatch --wait`` sat PENDING (Resources) and the deploy said
nothing; each killed local deploy left its remote shell alive, three stacked per host in ``flock -w 2700`` on the
tick lock, so every retry waited behind its own orphans. Every Slurm tool is a stub here; the lines run in bash.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from lab_commons.hpc.grants import Grant

from dev_lab.dev.hpcaccount._fleet_kit import DEPLOY_ID, in_job, reaped, uv_in_job
from dev_lab.dev.hpcaccount.cimark import paused_guard
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.transport import outcomes

_GRANT = Grant(user='alice', hosts=('login02.example',), slurm_account='acct', cluster_name='c1')


def _bash() -> str:
    bash = shutil.which('bash')
    assert bash, 'the deploy line runs in bash on the account'
    return bash


def _has_process_groups() -> bool:
    """Whether this bash names its process group (``ps -o pgid``); MSYS has none, login hosts (Linux) do."""
    probe = subprocess.run([_bash(), '-c', 'ps -o pgid= -p $$ 2>/dev/null'], capture_output=True, text=True,
                           encoding='utf-8', check=False)  # fmt: skip
    return probe.stdout.strip().isdigit()


def _unix(path: Path) -> str:
    probe = f'cygpath -u {path.as_posix()!r} 2>/dev/null || echo {path.as_posix()!r}'
    return subprocess.run(
        [_bash(), '-c', probe], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout.strip()


def _stubs(tmp_path: Path, **tools: str) -> Path:
    stubs = tmp_path / 'stubs'
    stubs.mkdir()
    for name, body in tools.items():
        (stubs / name).write_text(f'#!/bin/sh\necho {name} "$@" >> "$STUBS/calls"\n{body}\n', newline='\n')
        (stubs / name).chmod(0o755)
    return stubs


def _run(
    tmp_path: Path, stubs: Path, script: str, timeout: float = 60, *, nested: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run *script* in bash in a session of its own: a line that signals its group never reaches the test runner.

    *nested*: the line runs in an inner bash that does NOT lead its group (the outer bash does).
    """
    env = {**os.environ, 'STUBS': _unix(stubs), 'DEPLOY_LINE': f'export PATH="$STUBS:$PATH"; {script}'}
    argv = [_bash(), '-c', 'bash -c "$DEPLOY_LINE"; :' if nested else 'eval "$DEPLOY_LINE"']
    return subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', env=env, cwd=tmp_path,
                          timeout=timeout, check=False, start_new_session=True)  # fmt: skip


def _target(tmp_path: Path) -> Target:
    return Target('login02.example', (tmp_path / 'root').as_posix())


def test_a_kit_job_pending_past_its_bound_is_said_each_poll_then_cancelled_naming_the_doors(tmp_path: Path) -> None:
    """Never an unbounded ``sbatch --wait``: the queue state is said every poll; past the bound the job is cancelled.

    PLANTED CONTROL: a job that leaves the queue COMPLETED exits 0 without a give-up line.
    """
    stubs = _stubs(tmp_path, sbatch='echo "77;c1"', squeue='echo "PENDING|Resources"', scancel='', sacct='')
    done = _run(tmp_path, stubs, in_job(_GRANT, _target(tmp_path), 'kit-sync', 'true', queue_s=2, every_s=1))
    assert done.returncode == 76, done.stdout + done.stderr
    assert done.stdout.count('[deploy] alice: queued in Slurm: job 77 PENDING (Resources)') >= 2, done.stdout
    assert 'gave up -- Slurm job 77 (kit-sync) still PENDING (Resources) after 0 min' in done.stdout
    assert 'scancel 77' in done.stdout, 'the door is named'
    calls = (stubs / 'calls').read_text()
    assert 'scancel 77' in calls
    assert '--wait' not in calls
    assert '--parsable' in calls
    green = tmp_path / 'green'
    green.mkdir()
    stubs = _stubs(green, sbatch='echo 78', squeue='', sacct='echo COMPLETED', scancel='')
    done = _run(green, stubs, in_job(_GRANT, _target(green), 'kit-sync', 'true', queue_s=2, every_s=1))
    assert done.returncode == 0, done.stdout + done.stderr
    assert 'gave up' not in done.stdout


def test_a_kit_job_that_ends_failed_exits_non_zero_naming_its_log(tmp_path: Path) -> None:
    stubs = _stubs(tmp_path, sbatch='echo 79', squeue='', sacct='echo FAILED', scancel='')
    done = _run(tmp_path, stubs, in_job(_GRANT, _target(tmp_path), 'kit-sync', 'true', every_s=1))
    assert done.returncode == 1, done.stdout
    assert 'Slurm job 79 (kit-sync) ended FAILED; its log' in done.stdout
    assert 'serve/kit-sync-79.log' in done.stdout


def test_a_failed_kit_job_says_its_logs_first_build_error_line(tmp_path: Path) -> None:
    """Measured 2026-12-07 (kit-sync-8671550): the deploy said only the log path; the cause sat in the log."""
    serve = tmp_path / 'root' / 'serve'
    serve.mkdir(parents=True)
    log = f'  Resolved 90\n  {chr(0xD7)} Failed to build `dev-lab @ file:///gpfs01/home/u/lab/repos/dev-lab`\n  later\n'
    (serve / 'kit-sync-80.log').write_text(log, encoding='utf-8', newline='\n')
    stubs = _stubs(tmp_path, sbatch='echo 80', squeue='', sacct='echo FAILED', scancel='')
    done = _run(tmp_path, stubs, in_job(_GRANT, _target(tmp_path), 'kit-sync', 'true', every_s=1))
    assert done.returncode == 1, done.stdout
    assert 'first error in' in done.stdout
    assert 'Failed to build `dev-lab @ file:///gpfs01' in done.stdout, done.stdout
    assert 'later' not in done.stdout, 'only the first error line'


def test_a_kit_job_is_passed_its_named_env_whatever_sbatch_export_says(tmp_path: Path) -> None:
    line = in_job(_GRANT, _target(tmp_path), 'kit-sync', 'true', env=('A_B', 'C'))
    assert '--export=ALL,A_B,C ' in line
    assert '--export' not in in_job(_GRANT, _target(tmp_path), 'kit-sync', 'true')


def test_a_new_deploy_reaps_an_older_deploys_processes_and_pending_kit_jobs_each_said(tmp_path: Path) -> None:
    """An OLDER deploy's processes are killed and its PENDING kit jobs cancelled, each said by pid or job id.

    PLANTED CONTROL: a process carrying a NEWER deploy's id (a concurrent later deploy) is left alive.
    """
    stubs = _stubs(tmp_path, squeue='echo 88', scancel='')
    proc = tmp_path / 'proc'
    proc.mkdir()
    line = reaped(_GRANT, proc=_unix(proc), session='1')
    script = (
        f'sleep 60 & old=$!; sleep 60 & new=$!; P={_unix(proc)!r}; mkdir -p "$P/$old" "$P/$new"; '
        f'printf "HOME=/x\\0{DEPLOY_ID}=100.5\\0" > "$P/$old/environ"; '
        f'printf "{DEPLOY_ID}=9999999999.6\\0" > "$P/$new/environ"; '
        f'{line}; sleep 1; kill -0 $old 2>/dev/null && echo OLD-ALIVE; kill -0 $new 2>/dev/null && echo NEW-ALIVE; '
        'echo "old=$old"; kill $new 2>/dev/null; true'
    )
    done = _run(tmp_path, stubs, script)
    old = next(line for line in done.stdout.splitlines() if line.startswith('old=')).removeprefix('old=')
    assert f'[deploy] alice: reaped pid {old} (' in done.stdout, done.stdout + done.stderr
    assert 'of an earlier deploy 100.5' in done.stdout
    assert 'OLD-ALIVE' not in done.stdout
    assert 'NEW-ALIVE' in done.stdout, 'a newer deploy is not reaped'
    assert '[deploy] alice: cancelled pending kit job 88 of an earlier deploy' in done.stdout
    calls = (stubs / 'calls').read_text()
    assert '-t PD -n lab-first-install,lab-kit-sync' in calls
    assert 'scancel 88' in calls


def test_a_deploy_dies_with_its_ssh_session(tmp_path: Path) -> None:
    """Once the session's process is gone, the watchdog ends the deploy's process group: no orphan stays behind.

    Where bash names no process group (MSYS), the leader check ``[ "$g" = "$$" ]`` is false, so the watchdog never
    arms and the line runs to its end: that is the platform's behavior, asserted rather than skipped.
    """
    groups = _has_process_groups()
    stubs = _stubs(tmp_path, squeue='', scancel='')
    proc = tmp_path / 'proc'
    proc.mkdir()
    session = 'sleep 2 & s=$!; '
    line = reaped(_GRANT, proc=_unix(proc), session='SESSION').replace('w=SESSION', 'w=$s')
    tail = 40 if groups else 3
    done = _run(tmp_path, stubs, f'{session}{line}; sleep {tail}; echo SURVIVED', timeout=30)
    if groups:
        assert 'SURVIVED' not in done.stdout
        assert done.returncode != 0
    else:
        assert 'SURVIVED' in done.stdout, done.stdout + done.stderr
        assert done.returncode == 0, done.stdout + done.stderr


def test_the_session_watchdog_is_armed_only_in_a_shell_that_leads_its_group() -> None:
    """``kill -TERM 0`` signals the caller's WHOLE group: armed only behind the group-leader check (exit 241, CI)."""
    line = reaped(_GRANT)
    assert 'kill -TERM 0' in line
    assert line.index('[ "$g" = "$$" ]') < line.index('kill -TERM 0'), line


def test_a_session_process_that_cannot_be_asked_arms_no_watchdog(tmp_path: Path) -> None:
    """2026-12-31: a held session's parent is root's sshd: ``kill -0`` refused, read as gone, ended the session."""
    stubs = _stubs(tmp_path, squeue='', scancel='')
    proc = tmp_path / 'proc'
    proc.mkdir()
    line = reaped(_GRANT, proc=_unix(proc), session='999999999')
    done = _run(tmp_path, stubs, f'{line}; sleep 2; echo SURVIVED', timeout=30)
    assert 'SURVIVED' in done.stdout, done.stdout + done.stderr


def test_a_shell_inside_another_group_never_signals_that_group(tmp_path: Path) -> None:
    """2026-12-10: the Linux CI pytest run died with SIGTERM (exit 241) -- the watchdog signaled the runner's group.

    PLANTED CONTROL: the leader case above ends its group; here the same line in a non-leader shell signals nothing.
    Where bash names no process group (MSYS) the watchdog never arms at all, so the line survives there too.
    """
    groups = _has_process_groups()
    stubs = _stubs(tmp_path, squeue='', scancel='')
    proc = tmp_path / 'proc'
    proc.mkdir()
    line = reaped(_GRANT, proc=_unix(proc), session='SESSION').replace('w=SESSION', 'w=$s')
    done = _run(tmp_path, stubs, f'sleep 2 & s=$!; {line}; sleep 10; echo SURVIVED', timeout=30, nested=True)
    assert 'SURVIVED' in done.stdout, done.stdout + done.stderr
    if not groups:
        assert done.returncode == 0, done.stdout + done.stderr


def test_a_deploys_progress_lines_are_said_as_they_land(tmp_path: Path) -> None:
    """A remote's ``[deploy]`` line is said while it still runs, not only in the tail once it ends."""
    log = tmp_path / 'alice.log'
    log.write_text('noise\n[deploy] alice: queued in Slurm: job 1 PENDING (Resources)\n', encoding='utf-8')
    said: list[str] = []

    class Running:
        polls = 0

        def poll(self) -> int | None:
            self.polls += 1
            return 0 if self.polls > 2 else None

    def nap(_: float) -> None:
        said.append('nap')

    assert outcomes([('alice', log, Running())], said.append, kind='deploy-fleet', nap=nap) == 0
    first = said.index('  [deploy] alice: queued in Slurm: job 1 PENDING (Resources)')
    assert first < said.index('nap'), said
    assert said.count('  [deploy] alice: queued in Slurm: job 1 PENDING (Resources)') == 2, 'once live, once in tail'


def test_the_tail_of_a_deploy_holds_no_line_of_an_earlier_run_of_the_day(tmp_path: Path) -> None:
    """Measured 2026-12-22: 'kit NOT moved' of 01:51 was printed under a deploy of 12:48 that had succeeded."""
    log = tmp_path / 'alice.log'
    began = '[deploy-fleet] alice (verification): started ssh'
    log.write_text(f'{began}\n[deploy] alice: kit NOT moved\n{began}\nkit at abc\n', encoding='utf-8')
    said: list[str] = []
    assert outcomes([('alice', log, 0)], said.append, kind='deploy-fleet') == 0
    after = said[said.index('alice: exit 0') :]
    assert '  kit at abc' in after
    assert not any('NOT moved' in line for line in after), after


def test_a_kit_job_may_start_on_any_cpu_partition_and_names_the_move_door() -> None:
    """Measured 2026-12-06 on Ada: every shortq node drained (GPFS restart), defq idle, the prep jobs PENDING for hours.

    Slurm starts a comma list's job on the first partition that can run it; the GPU partition (its own qos) stays out.
    """
    grant = Grant(
        user='alice', hosts=('h',), slurm_account='acct', partitions=('shortq', 'defq', 'ampereq'),
        qos={'ampereq': 'free'},
    )  # fmt: skip
    line = in_job(grant, Target('h', '/r'), 'envprep', 'true')
    assert '--partition=shortq,defq ' in line
    assert 'ampereq' not in line
    assert 'scontrol update job=$id partition=shortq,defq' in line


def test_an_account_whose_remote_refused_is_said_with_its_door_at_once_and_its_ssh_ended(tmp_path: Path) -> None:
    """dev-lab #1805: the CI-PAUSED guard refused in seconds but its ssh stayed open; the fleet waited out the window.

    PLANTED CONTROL: the same running ssh with no refusal line in its log is still waited for.
    """
    door = paused_guard('/acct').split('echo "', 1)[1].split('"; exit', 1)[0]
    log = tmp_path / 'alice.log'
    log.write_text(f'started\n{door}\n', encoding='utf-8')
    said: list[str] = []

    class Hanging:
        killed = False

        def poll(self) -> int | None:
            return None

        def kill(self) -> None:
            self.killed = True

    ssh = Hanging()
    naps: list[float] = []
    assert outcomes([('alice', log, ssh)], said.append, kind='deploy-fleet', nap=naps.append) == 1
    assert naps == [], 'answered at the first read, never a wait'
    assert ssh.killed
    assert any(line.startswith('alice: refused -- CI-PAUSED') and 'ci-resume' in line for line in said), said
    assert 'alice: refused -- CI-PAUSED' in log.read_text(encoding='utf-8')
    quiet = tmp_path / 'bob.log'
    quiet.write_text('started\n', encoding='utf-8')
    assert outcomes([('bob', quiet, Hanging())], [].append, kind='deploy-fleet', wait_s=2, nap=naps.append) == 1
    assert naps == [1.0, 1.0], 'PLANTED CONTROL: no refusal line, so the window is waited'


def test_a_kit_job_names_the_qos_its_partition_is_declared_under(tmp_path: Path) -> None:
    """2026-12-31, Cirrus: "Job rejected: Please specify a QoS". PLANTED CONTROL: none declared, none named."""
    grant = dataclasses.replace(_GRANT, partitions=('standard', 'highmem'), qos={'standard': 'normal'})
    line = in_job(grant, _target(tmp_path), 'kit-sync', 'true')
    assert '--partition=standard --qos=normal' in line
    assert '--qos' not in in_job(dataclasses.replace(grant, qos={}), _target(tmp_path), 'kit-sync', 'true')


@pytest.mark.skipif(os.name == 'nt', reason='a compute node has /bin/sh')
def test_a_job_that_sees_no_uv_keeps_it_under_the_root_every_node_sees(tmp_path: Path) -> None:
    """2026-12-31, Cirrus: a compute node does not see the home. PLANTED CONTROL: a uv that answers is used as it is."""
    root = tmp_path / 'acct'
    kept = root / 'bin' / 'uv'
    kept.parent.mkdir(parents=True)
    kept.write_text('#!/bin/sh\n', encoding='utf-8')
    kept.chmod(0o755)
    line = f'{uv_in_job(Target("h", str(root)))} && command -v uv && echo "py=$UV_PYTHON_INSTALL_DIR"'
    own = tmp_path / 'own'
    own.mkdir()
    bare = subprocess.run(
        ['/bin/sh', '-c', line], env={'PATH': str(own)}, capture_output=True, text=True, encoding='utf-8', check=False
    )
    assert bare.stdout.split() == [str(kept), f'py={root}/cache/python'], bare.stderr
    (own / 'uv').write_text('#!/bin/sh\n', encoding='utf-8')
    (own / 'uv').chmod(0o755)
    seen = subprocess.run(
        ['/bin/sh', '-c', line], env={'PATH': str(own)}, capture_output=True, text=True, encoding='utf-8', check=False
    )
    assert seen.stdout.split() == [str(own / 'uv'), 'py=']

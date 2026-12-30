"""``hpcaccount look``: a READ-ONLY look at a key-only account, a closed set of reads, no free-form command.

Measured 2026-11-23: a hung tick on a key-only account could not be seen at all.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import TypedDict

import pytest
from _gnu_userland import gnu_path
from lab_commons.hpc.cluster import Runner
from lab_commons.hpc.grants import Grant

from dev_lab.dev._cargo_failures import kept_log
from dev_lab.dev.hpcaccount import look, lookcheckout, looklock, lookmodule, lookproc, lookreds, lookslurm
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.lookmodule import LICENSE_SOURCE
from dev_lab.dev.hpcaccount.prep import ASSOC_COMMAND, NO_ROUTE
from dev_lab.dev.hpcaccount.storage import Pin

ROOT = '/scratch/u1/lab'


@pytest.mark.parametrize(('what', 'repo', 'wanted'), [
    ('processes', '', 'ps -u "$(id -un)"'),
    ('ticks', '', f'cd {ROOT}/serve'),
    ('log', '', f'tail -n {lookslurm.LOG_LINES} {ROOT}/serve/tick.log'),
    ('crontab', '', 'crontab -l'),
    ('stuck', 'ci/experiments/x', 'p="$HOME"/ci/experiments/x'),
])  # fmt: skip
def test_each_read_is_a_fixed_line(what: str, repo: str, wanted: str) -> None:
    assert wanted in look.command_of(what, repo, ROOT)


@pytest.mark.parametrize(('what', 'repo'), [
    ('rm', ''), ('run', ''), ('kill', ''), ('crontab -r', ''), ('kit', 'alpha'),
    ('log', '$(rm -rf ~'), ('ticks', 'alpha'), ('stuck', ''), ('stuck', '.'), ('stuck', '.cache'), ('stuck', '../etc'),
    ('stuck', 'ci/../../x'), ('stuck', '/etc'), ('stuck', 'ci/$(rm -rf ~)'), ('stuck', 'a b'),
])  # fmt: skip
def test_a_write_shaped_request_is_refused_naming_the_reads(what: str, repo: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of(what, repo, ROOT)


class _Fleet(TypedDict):
    connect: Callable[..., Runner]
    pin: Pin


def _unreached(_grant: object, **_kw: object) -> Runner:
    """A connect the refusal under test must never reach."""
    raise AssertionError


def _fleet(monkeypatch: pytest.MonkeyPatch, ran: list[str]) -> _Fleet:
    grant = SimpleNamespace(user='u1')
    monkeypatch.setattr(look, 'declared_login', lambda _g: '')
    monkeypatch.setattr(look, 'reached_machine', lambda _users: SimpleNamespace(grants=[grant]))
    monkeypatch.setattr(look, 'declared_target', lambda _g, _shell: Target('login1', ROOT))

    def runner(command: str, _stdin: str | None) -> str:
        ran.append(command)
        return '== alpha.lock\n{"pid": 4242}\n'

    return {'connect': lambda _g, **_kw: runner, 'pin': lambda _g, _host: runner}


def test_a_read_returns_what_the_account_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    said: list[str] = []
    assert look.look('u1', 'ticks', say=said.append, **_fleet(monkeypatch, ran)) == 0
    assert ran == [look.command_of('ticks', '', ROOT)]
    assert said == ['u1@login1: ticks', '== alpha.lock', '{"pid": 4242}']


def test_planted_control_a_refused_read_reaches_no_account(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    said: list[str] = []
    assert look.look('u1', 'rm', say=said.append, **_fleet(monkeypatch, ran)) == 2
    assert ran == []
    assert 'there is no free-form command' in said[0]


def test_stuck_reads_owner_mode_attrs_acls_and_every_ancestor() -> None:
    line = look.command_of('stuck', 'ci/experiments/x', ROOT)
    for read in ('id', 'stat -f', 'ls -ld "$d"', 'lsattr -d "$d"', '%u', '! -perm -u+w', 'getfacl'):
        assert read in line
    assert not re.search(r'(?<![\w-])(rm|chmod|chown|mv|setfacl|truncate)\b| > |>>', line)


_WRITES = re.compile(r'(?<![\w-])(rm|chmod|chown|mv|setfacl|truncate|crontab|module (purge|save|unload))\b| > |>>')


def test_modules_sends_exactly_the_module_query_and_lists_names(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _fleet(monkeypatch, ran)
    listing = '/opt/modulefiles/apps:\nansys/2023R2\nansys/2024R1\n\n'
    fleet['pin'] = lambda _g, _host: lambda command, _stdin: ran.append(command) or listing
    assert look.look('u1', 'modules', 'ansys', say=said.append, **fleet) == 0
    assert ran == [lookmodule.modules_command('ansys')]
    assert 'module -t avail 2>&1 | grep -iF -e ansys' in ran[0]
    assert 'module -t spider 2>&1 | grep -iF -e ansys' in ran[0]
    assert not _WRITES.search(ran[0])
    assert said == ['u1@login1: modules ansys', 'ansys/2023R2', 'ansys/2024R1']


def test_where_loads_in_its_own_shell_and_reads_the_path() -> None:
    line = look.command_of('where', 'ansys/2024R1 ansysedt', ROOT)
    for read in ('module load ansys/2024R1', 'module -t list', 'command -v ansysedt', 'readlink -f'):
        assert read in line
    assert not _WRITES.search(line)


def test_planted_control_the_write_pattern_catches_a_write() -> None:
    assert _WRITES.search('module purge; rm -rf x')


@pytest.mark.parametrize(('what', 'arg'), [
    ('modules', 'a;rm -rf ~'), ('modules', '../x'), ('modules', '$(id)'), ('where', 'ansys'),
    ('where', 'ansys a;b'), ('where', 'a`id` ansysedt'), ('where', ''),
])  # fmt: skip
def test_a_shell_shaped_module_request_is_refused(what: str, arg: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of(what, arg, ROOT)


def test_a_stale_kit_schema_refusal_names_its_door(monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []

    def stale(_users: object) -> object:
        msg = "[hpc] has unknown keys ['cluster_reach']; known: ['accounts']"
        raise ValueError(msg)

    monkeypatch.setattr(look, 'reached_machine', stale)
    assert look.look('u1', 'modules', say=said.append, connect=_unreached) == 2
    assert 'dev_lab.dev.dep --sync' in said[0]
    assert 'cluster_reach' in said[0]


def test_planted_control_an_ordinary_refusal_names_no_kit_door(monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []

    def other(_users: object) -> object:
        msg = 'no such account'
        raise LookupError(msg)

    monkeypatch.setattr(look, 'reached_machine', other)
    assert look.look('u1', 'modules', say=said.append, connect=_unreached) == 2
    assert 'dep --sync' not in said[0]


@pytest.mark.parametrize('job', ['4242', 'envprep-0123456789ab', 'run-v1-cargo'])
def test_job_reads_its_sacct_row_and_the_log_its_kind_writes(job: str) -> None:
    line = look.command_of('job', job, ROOT)
    for read in ('sacct', 'State', 'ExitCode', f'{ROOT}/jobs/envprep/', 'prep.log', f'{ROOT}/serve/', 'results.jsonl'):
        assert read in line
    assert not _WRITES.search(line)


def test_a_prep_job_shows_its_log_and_every_step_output_from_its_workdir(tmp_path: Path) -> None:
    """A prep job's read shows its log and every step's output, never "--output=/dev/null".

    v1 #442: half the forge prep jobs exited 1 in seconds and ``look job`` said only that. A prep job
    (``lab_commons.hpc.prep``) keeps ``prep.log`` and one ``<step>.txt`` per step in its submit
    directory, which ``sacct`` names as its WorkDir: the read shows them.
    """
    prep = tmp_path / 'runs' / 'abc' / 'base' / 'prep'
    prep.mkdir(parents=True)
    (prep / 'prep.sbatch').write_text('#!/bin/bash\n', encoding='utf-8')
    (prep / 'prep.log').write_text('slurm said\n', encoding='utf-8')
    (prep / 'fetch.txt').write_text("error: cannot lock ref 'refs/remotes/origin/main'\nmissing\n", encoding='utf-8')
    # sacct stands in as a shell function: it names the job and the WorkDir the prep was submitted from
    sacct = 'sacct() { case "$*" in *WorkDir*) echo "' + prep.as_posix() + '";; *JobName*) echo run-abc-base;; '
    sacct += '*) echo 7;; esac; }; '
    line = look.command_of('job', '7', tmp_path.as_posix())
    bash = shutil.which('bash') or 'bash'
    done = subprocess.run([bash, '-c', sacct + line], capture_output=True, text=True, encoding='utf-8', check=False)
    assert 'slurm said' in done.stdout, done.stdout
    assert "cannot lock ref 'refs/remotes/origin/main'" in done.stdout, done.stdout
    assert '/dev/null' not in done.stdout, 'a prep job keeps its output; the read never says it was discarded'


def test_failed_lists_the_last_day_of_jobs_failed_first() -> None:
    line = look.command_of('failed', '', ROOT)
    for read in ('sacct', 'now-24hours', 'State', 'TotalCPU', 'AllocCPUS'):
        assert read in line
    assert not _WRITES.search(line)


def test_assoc_reads_this_users_account_partition_pairs() -> None:
    line = look.command_of('assoc', '', ROOT)
    for read in ('sacctmgr', 'show assoc', 'user="$(id -un)"', 'format=account,partition,qos'):
        assert read in line
    assert not _WRITES.search(line)


def test_preps_reads_each_env_prep_sbatch_lines_job_and_kit() -> None:
    """The exact ``#SBATCH`` lines a prep asked: what sbatch refused is read, never reconstructed (Ada 2026-12-02)."""
    line = look.command_of('preps', '', ROOT)
    for read in (f'{ROOT}/jobs/envprep', 'prep.sbatch', '^#SBATCH', '/job', '/kit'):
        assert read in line
    assert not _WRITES.search(line)


@pytest.mark.parametrize('job', ['', '4242;rm -rf ~', '../x', 'a b', '$(id)'])
def test_a_shell_shaped_job_is_refused(job: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of('job', job, ROOT)


@pytest.mark.parametrize('what', ['log', 'ticks', 'failed', 'assoc'])
def test_an_empty_read_says_why_it_is_empty(monkeypatch: pytest.MonkeyPatch, what: str) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _fleet(monkeypatch, ran)
    fleet['pin'] = lambda _g, _host: lambda command, _stdin: ran.append(command) or ''
    assert look.look('u1', what, say=said.append, **fleet) == 0
    assert said[-1].startswith(f'look: u1: {what} printed nothing -- ')
    assert said[-1].removeprefix(f'look: u1: {what} printed nothing -- ') == look.EMPTY[what]


def test_every_read_names_why_it_could_be_empty() -> None:
    assert set(look.EMPTY) == set(look.READS)


def test_the_read_reaches_the_accounts_declared_login_host_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-01 (a consumer's look on a research account declared on login02): the read led with login01.

    The grant's host order put login01 first, whose host key this machine had never been given, and ssh refused
    there before the account's own host was tried. The account layer's ``[deploy] host`` leads the connect.
    PLANTED CONTROL: an account whose layer cannot be read keeps the grant's order (no ``first``).
    """
    ran: list[str] = []
    fleet = _fleet(monkeypatch, ran)
    firsts: list[object] = []
    fleet['connect'] = lambda _g, **kw: firsts.append(kw.get('first')) or (lambda _c, _s: '')
    monkeypatch.setattr(look, 'declared_login', lambda _g: 'u1@login2')
    assert look.look('u1', 'ticks', say=lambda _line: None, **fleet) == 0
    monkeypatch.setattr(look, 'declared_login', lambda _g: '')
    assert look.look('u1', 'ticks', say=lambda _line: None, **fleet) == 0
    assert firsts == ['u1@login2', None]


def test_declared_login_reads_the_account_layer_and_answers_empty_when_it_cannot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grant = Grant(user='u1', hosts=('login1', 'login2'), slurm_account='acct')
    monkeypatch.setattr(look, 'config_source_of', lambda _live: 'src')
    monkeypatch.setattr(look.machineconfig, 'machine', dict)
    monkeypatch.setattr(look, 'layer_target', lambda _g, _src: Target('login2', ROOT))
    assert look.declared_login(grant) == 'u1@login2'
    monkeypatch.setattr(look, 'layer_target', lambda _g, _src: 'u1: refused -- no layer')
    assert look.declared_login(grant) == ''


def test_runs_shows_each_runs_ages_repo_record_and_the_run_files_and_queue() -> None:
    """Measured 2026-12-01: a verification account kept 926 k files of one retired repo's run and no read said why."""
    line = look.command_of('runs', '', ROOT)
    for read in ('state.json', 'record', '.lab-ci', 'forge-runs', 'job_ids',
                 'squeue --me'):  # fmt: skip
        assert read in line
    assert not _WRITES.search(line)


def test_code_reads_the_imported_dev_lab_its_staleness_the_kit_head_and_the_venv_link() -> None:
    line = look.command_of('code', '', ROOT)
    assert 'dev_lab.__file__' in line
    assert 'staleness' in line
    assert f'git -C {ROOT}/repos/dev-lab rev-parse HEAD' in line
    assert f'readlink -f {ROOT}/repos/dev-lab/.venv' in line


@pytest.mark.parametrize('what', ['proc', 'stack'])
@pytest.mark.parametrize('pid', ['', 'abc', '12;rm -rf ~', '$(id)', '-1', '0', '1 2', '1e3', '١٢'])
def test_a_pid_read_refuses_a_non_integer_pid(what: str, pid: str) -> None:
    with pytest.raises(ValueError, match=r'^look: .*look \.\.\. ticks'):
        look.command_of(what, pid, ROOT)


@pytest.mark.parametrize('what', ['proc', 'stack'])
def test_a_pid_read_walks_to_a_tick_holder_before_it_reads(what: str) -> None:
    line = look.command_of(what, '4242', ROOT)
    guard, _, _ = line.partition(lookproc.OUTSIDE_TICK)
    assert f'{ROOT}/serve' in guard
    assert '.lock.holder' in guard
    assert 'ps -o ppid= -p' in guard
    assert 'p=4242' in guard


def test_proc_reads_state_wchan_and_bounded_fds() -> None:
    line = look.command_of('proc', '4242', ROOT)
    assert 'ps -o pid,stat,%cpu,etime,wchan:30 -p 4242' in line
    assert 'cat /proc/4242/wchan' in line
    assert f'ls -l /proc/4242/fd 2>&1 | head -n {lookproc.FD_LINES}' in line


def test_stack_dumps_with_py_spy_and_falls_back_to_proc() -> None:
    line = look.command_of('stack', '4242', ROOT)
    assert 'py-spy dump --pid 4242' in line
    assert 'uvx py-spy dump --pid 4242' in line
    assert 'py-spy unavailable' in line
    assert lookproc.proc_command(4242) in line


@pytest.mark.parametrize('what', ['proc', 'stack'])
def test_a_pid_outside_the_ticks_tree_is_refused_naming_the_door(monkeypatch: pytest.MonkeyPatch, what: str) -> None:
    said: list[str] = []
    fleet = _fleet(monkeypatch, [])
    fleet['pin'] = lambda _g, _h: lambda _c, _s: f'{lookproc.OUTSIDE_TICK} 999 is not under a tick holder\n'
    assert look.look('u1', what, '999', say=said.append, **fleet) == 2
    assert 'look ... ticks' in said[-1]


@pytest.mark.parametrize('what', ['proc', 'stack'])
def test_a_refused_pid_reaches_no_account(monkeypatch: pytest.MonkeyPatch, what: str) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _fleet(monkeypatch, ran)
    fleet['connect'] = _unreached
    assert look.look('u1', what, 'x', say=said.append, **fleet) == 2
    assert ran == []


_LMSTAT = """lmutil - Copyright (c) 1989-2023 Flexera. All Rights Reserved.
License server status: 1055@lic01
Users of electronics_desktop:  (Total of 10 licenses issued;  Total of 3 licenses in use)
  "electronics_desktop" v2026.0101, vendor: ansyslmd
    alice node12 /dev/tty (v2026.0101) (lic01/1055 1201), start Wed 12/3 9:14
Users of anshpc:  (Total of 512 licenses issued;  Total of 0 licenses in use)
Users of cfd_base:  (Total of 1 license issued;  Total of 1 license in use)
"""


def test_licenses_summarizes_each_feature_total_and_in_use_then_the_raw_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _fleet(monkeypatch, ran)
    fleet['pin'] = lambda _g, _host: lambda command, _stdin: ran.append(command) or _LMSTAT
    assert look.look('u1', 'licenses', 'ansys-uon/2026R1', say=said.append, **fleet) == 0
    assert ran == [lookmodule.licenses_command('ansys-uon/2026R1')]
    assert said[:5] == [
        'u1@login1: licenses ansys-uon/2026R1',
        '== features: name total in_use',
        'electronics_desktop 10 3',
        'anshpc 512 0',
        'cfd_base 1 1',
    ]
    assert said[5] == '== raw'
    assert 'License server status: 1055@lic01' in said


def test_license_rows_bound_the_raw_lines() -> None:
    rows = lookmodule.license_rows('\n'.join(f'line {i}' for i in range(5000)))
    assert rows[0] == '== features: name total in_use'
    assert len(rows) <= lookmodule.LICENSE_RAW_LINES + 4


def test_licenses_loads_the_module_and_queries_lmstat_and_the_lstc_server() -> None:
    line = look.command_of('licenses', 'ansys-uon/2026R1', ROOT)
    for read in (
        'module load ansys-uon/2026R1', 'ANSYS_INC', 'ansys_inc/v[0-9]', 'licensing/linx64/lmutil',
        'lmstat -a -c "$srv"', 'LSTC_LICENSE_SERVER', 'lstc_qrun', '-R', 'head -n',
    ):  # fmt: skip
        assert read in line, read
    assert not _WRITES.search(line)


def test_find_searches_the_modules_install_roots_bounded() -> None:
    line = look.command_of('find', 'ansys-uon/2026R1 ansysedt', ROOT)
    for read in (
        'module load ansys-uon/2026R1', 'ANSYS_INC', '-maxdepth 6', '-iname ansysedt', '-type f', '-perm -u+x',
        'head -n',
    ):  # fmt: skip
        assert read in line, read
    assert not _WRITES.search(line)


@pytest.mark.parametrize(('what', 'arg'), [
    ('licenses', ''), ('licenses', 'a;id'), ('licenses', '../x'), ('licenses', 'ansys x'),
    ('licenses', '$(id)'), ('find', ''), ('find', 'ansys'), ('find', 'ansys a/b'), ('find', 'ansys ..'),
    ('find', 'ansys *'), ('find', 'ansys a;b'), ('find', 'a`id` ansysedt'), ('find', 'ansys a b'),
])  # fmt: skip
def test_a_shell_shaped_license_or_find_request_is_refused(what: str, arg: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of(what, arg, ROOT)


#: A captured ``shared_files/licensing/ansyslmd.ini`` (CRLF, as the installer writes it).
_ANSYSLMD_INI = 'SERVER=1055@lic01\r\nSERVER=1055@lic02\r\nANSYSLI_SERVERS=2325@lic01\r\n'


def _bash(script: str, cwd: str) -> str:

    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash on this machine to run the read')
    done = subprocess.run(
        [bash, '-c', script], cwd=cwd, capture_output=True, text=True, encoding='utf-8', check=False, timeout=30
    )
    return done.stdout


def test_an_unset_license_file_takes_the_server_from_the_installs_ansyslmd_ini(tmp_path: Path) -> None:
    root = tmp_path / 'ansys_inc' / 'v261'
    ini = tmp_path / 'ansys_inc' / 'shared_files' / 'licensing' / 'ansyslmd.ini'
    root.mkdir(parents=True)
    ini.parent.mkdir(parents=True)
    ini.write_bytes(_ANSYSLMD_INI.encode())
    out = _bash(f'unset ANSYSLMD_LICENSE_FILE; HOME=/nonexistent; roots=v261; {LICENSE_SOURCE}; echo "srv=$srv"',
                str(root.parent))  # fmt: skip
    assert '== license source: v261/../shared_files/licensing/ansyslmd.ini' in out
    assert 'srv=1055@lic01:1055@lic02' in out.splitlines()
    assert '== ANSYSLI_SERVERS=2325@lic01' in out


def test_no_license_source_names_the_files_it_looked_in(tmp_path: Path) -> None:
    out = _bash(f'unset ANSYSLMD_LICENSE_FILE; HOME=/nonexistent; roots=v261; {LICENSE_SOURCE}', str(tmp_path))
    assert '== license source: (none found; looked in ' in out
    assert 'v261/../shared_files/licensing/ansyslmd.ini' in out
    assert '/nonexistent/.ansys/v*/licensing/ansyslmd.ini' in out


def test_a_set_license_file_is_the_source() -> None:
    out = _bash(f'ANSYSLMD_LICENSE_FILE=1055@x; roots=; {lookmodule.LICENSE_SOURCE}; echo "srv=$srv"', '.')
    assert '== license source: ANSYSLMD_LICENSE_FILE' in out
    assert 'srv=1055@x' in out


def test_licenses_leads_with_the_source_it_used() -> None:
    source = '== license source: /a/../shared_files/licensing/ansyslmd.ini\n'
    rows = lookmodule.license_rows('== roots\n/a\n' + source + _LMSTAT)
    assert rows[0] == '== license source: /a/../shared_files/licensing/ansyslmd.ini'
    assert rows[1] == '== features: name total in_use'


def test_licenses_lmstat_reads_the_found_server_and_lsdyna_falls_back_to_ansys() -> None:
    line = look.command_of('licenses', 'ansys-uon/2026R1', ROOT)
    for read in ('lmstat -a -c "$srv"', 'module show ansys-uon/2026R1', 'LSTC_LICENSE', 'ANSYS server'):
        assert read in line, read


def test_find_lists_the_ansysem_executables_and_matches_edt_for_ansysedt() -> None:
    line = look.command_of('find', 'ansys-uon/2026R1 ansysedt', ROOT)
    for read in ('AnsysEM/*/Linux64', "-iname '*edt*'", '-maxdepth 1'):
        assert read in line, read
    assert "-iname '*edt*'" not in look.command_of('find', 'ansys-uon/2026R1 lmutil', ROOT)


def test_modules_filters_names_case_insensitively_as_a_plain_token() -> None:
    line = lookmodule.modules_command('EDT')
    assert '| grep -iF -e EDT' in line
    assert 'module -t avail 2>&1' in line
    assert 'module -t spider 2>&1' in line
    assert not _WRITES.search(line)


@pytest.mark.parametrize('pattern', ['ansys/2026', 'a b', '-x', '.*', '$(id)'])
def test_a_modules_pattern_that_is_not_a_plain_token_is_refused(pattern: str) -> None:
    with pytest.raises(ValueError, match=r'^look: .*plain token'):
        lookmodule.modules_command(pattern)


_ASSOC = 'acct1|short|short,normal\nacct1|gpu|gpu\nother|defq|x\n'


def _compute_fleet(monkeypatch: pytest.MonkeyPatch, ran: list[str]) -> _Fleet:
    fleet = _fleet(monkeypatch, ran)
    grant = Grant(user='u1', hosts=('login1',), slurm_account='acct1', partitions=('short', 'gpu'))
    monkeypatch.setattr(look, 'reached_machine', lambda _users: SimpleNamespace(grants=[grant]))

    def runner(command: str, _stdin: str | None) -> str:
        ran.append(command)
        return _ASSOC if command == ASSOC_COMMAND else _LMSTAT

    fleet['pin'] = lambda _g, _host: runner
    return fleet


def test_a_compute_step_asks_every_routed_partition_and_names_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """The step's ``--partition`` is the routed list, never its first entry (2026-12-08: shortq drained, defq idle)."""
    ran: list[str] = []
    said: list[str] = []
    fleet = _compute_fleet(monkeypatch, ran)
    grant = Grant(user='u1', hosts=('login1',), slurm_account='acct1', partitions=('short', 'defq'))
    monkeypatch.setattr(look, 'reached_machine', lambda _users: SimpleNamespace(grants=[grant]))

    def runner(command: str, _stdin: str | None) -> str:
        ran.append(command)
        return 'acct1||normal\n' if command == ASSOC_COMMAND else _LMSTAT

    fleet['pin'] = lambda _g, _host: runner
    assert look.look('u1', 'licenses', 'ansys-uon/2026R1', on_compute=True, say=said.append, **fleet) == 0
    assert 'srun --partition short,defq --account acct1 ' in ran[1]
    assert said[0] == 'u1@login1: licenses ansys-uon/2026R1 (on a compute node: short,defq)'


def test_licenses_on_compute_runs_the_same_probe_in_a_short_step_on_the_routed_partition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _compute_fleet(monkeypatch, ran)
    assert look.look('u1', 'licenses', 'ansys-uon/2026R1', on_compute=True, say=said.append, **fleet) == 0
    assert ran[0] == ASSOC_COMMAND
    step = ran[1]
    for part in ('srun --partition short --qos short --account acct1 --time 00:05:00 --ntasks 1',
                 '--cpus-per-task 1 --mem 1G', '--immediate=', 'timeout ', 'bash -lc '):  # fmt: skip
        assert part in step
    assert shlex.quote(lookmodule.licenses_command('ansys-uon/2026R1')) in step
    assert not _WRITES.search(step)
    assert said[0] == 'u1@login1: licenses ansys-uon/2026R1 (on a compute node: short)'
    assert any('electronics_desktop' in line for line in said)


def test_on_compute_without_a_legal_route_refuses_before_any_step(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _compute_fleet(monkeypatch, ran)
    fleet['pin'] = lambda _g, _host: lambda command, _stdin: ran.append(command) or 'other|defq|x\n'
    assert look.look('u1', 'licenses', 'ansys-uon/2026R1', on_compute=True, say=said.append, **fleet) == 2
    assert ran == [ASSOC_COMMAND]
    assert NO_ROUTE in said[0]


def test_on_compute_is_only_for_licenses() -> None:
    said: list[str] = []
    assert look.look('u1', 'ticks', on_compute=True, say=said.append, connect=_unreached) == 2
    assert '--on-compute' in said[0]


@pytest.mark.parametrize(('tool', 'run'), [
    ('mapdl', 'mapdl -b -np 1 -i in.dat'),
    ('fluent', 'fluent 3ddp -g -t1 -i "$PWD/run.jou" -wait < /dev/null'),
    ('lsdyna', 'lsdyna i=in.k ncpu=1'),
])  # fmt: skip
def test_checkout_runs_the_tools_embedded_deck_in_a_cleaned_scratch_dir_under_the_root(tool: str, run: str) -> None:
    line = look.command_of('checkout', f'ansys-uon/2026R1 {tool}', ROOT)
    assert f'mktemp -d {ROOT}/scratch/look-checkout.' in line
    assert 'trap \'cd /; rm -rf "$d"\' EXIT' in line
    assert 'module load ansys-uon/2026R1' in line
    assert shlex.quote(lookcheckout.CHECKOUT_DECKS[tool][1]) in line
    assert run in line
    assert f'timeout {lookcheckout.CHECKOUT_SOLVER_S}' in line
    verdicts = (lookcheckout.CHECKED_OUT, lookcheckout.UNREACHABLE, lookcheckout.DENIED, lookcheckout.SOLVER_FAILED)
    for said in ('== exit status', '== wall', *verdicts):
        assert said in line
    assert 'lmstat -a -c "$srv"' in line


def test_the_decks_are_small() -> None:
    assert set(lookcheckout.CHECKOUT_DECKS) == {'mapdl', 'fluent', 'lsdyna'}
    assert all(len(deck.splitlines()) <= 40 for _, deck in lookcheckout.CHECKOUT_DECKS.values())


@pytest.mark.parametrize(
    'arg', ['', 'ansys-uon/2026R1', 'ansys-uon/2026R1 cfx', 'ansys-uon/2026R1 mapdl;id', '$(id) mapdl']
)
def test_checkout_takes_a_module_and_one_of_the_three_tools(arg: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of('checkout', arg, ROOT)


@pytest.mark.parametrize(('log', 'verdict'), [
    ('== exit status 0\n', 'CHECKED_OUT'),
    ('License server machine is down or not responding (-96,7:2)\n', 'UNREACHABLE'),
    ('Licensed number of users already reached (-4,342)\n', 'DENIED'),
    ('*** ERROR *** singular matrix\n', 'SOLVER_FAILED'),
])  # fmt: skip
def test_the_verdict_separates_checkout_unreachable_denied_and_solver_failure(
    tmp_path: Path, log: str, verdict: str
) -> None:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    (tmp_path / 'solver.log').write_text(log, encoding='utf-8')
    rc = '0' if 'status 0' in log else '1'
    out = subprocess.run(
        [bash, '-c', f'cd {tmp_path.as_posix()} && rc={rc} && logfeats= && seats= && {lookcheckout.CHECKOUT_VERDICT}'],
        capture_output=True, text=True, encoding='utf-8', check=False,
    ).stdout  # fmt: skip
    said = {'UNREACHABLE': lookcheckout.UNREACHABLE, 'DENIED': lookcheckout.DENIED,
            'SOLVER_FAILED': lookcheckout.SOLVER_FAILED}  # fmt: skip
    assert said.get(verdict, '') in out


def test_checkout_always_runs_on_a_compute_node(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _compute_fleet(monkeypatch, ran)
    assert look.look('u1', 'checkout', 'ansys-uon/2026R1 mapdl', say=said.append, **fleet) == 0
    assert ran[0] == ASSOC_COMMAND
    assert ran[1].startswith(f'timeout {lookcheckout.COMPUTE_WAIT_S} srun --partition short')
    assert said[0] == 'u1@login1: checkout ansys-uon/2026R1 mapdl (on a compute node: short)'


def test_checkout_names_the_feature_from_the_solver_log_and_says_when_lmstat_cannot_count(tmp_path: Path) -> None:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    (tmp_path / 'solver.log').write_text('Checked out license feature: acfd_solver\n', encoding='utf-8')
    out = subprocess.run(
        [bash, '-c', (f'cd {tmp_path.as_posix()} && rc=0 && logfeats=$({lookcheckout.LOG_FEATURES}) '
         f'&& seats="{lookcheckout.LMSTAT_UNKNOWN}" && {lookcheckout.CHECKOUT_VERDICT}')],
        capture_output=True, text=True, encoding='utf-8', check=False,
    ).stdout  # fmt: skip
    assert f'{lookcheckout.CHECKED_OUT} (features: acfd_solver; lmstat: {lookcheckout.LMSTAT_UNKNOWN})' in out


def test_checkout_reads_lmstat_down_as_unknown_never_as_the_verdict() -> None:
    line = look.command_of('checkout', 'ansys-uon/2026R1 fluent', ROOT)
    assert 'grep -q "^Users of " || lmdown=1' in line
    assert lookcheckout.LMSTAT_UNKNOWN in line
    assert lookcheckout.CHECKOUT_DECKS['fluent'][1] == '/file/set-batch-options no yes yes no\n/exit yes\n'


def _verdict(tmp_path: Path, log: str, rc: int) -> str:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    (tmp_path / 'solver.log').write_text(log, encoding='utf-8')
    script = f'cd {tmp_path.as_posix()} && rc={rc} && logfeats= && seats= && {lookcheckout.CHECKOUT_VERDICT}'
    return subprocess.run([bash, '-c', script], capture_output=True, text=True, encoding='utf-8', check=False).stdout


def test_a_crash_after_the_license_reads_as_solver_failed_never_unreachable_or_refused(tmp_path: Path) -> None:
    log = 'Your license enables 4-way parallel execution.\nreceived a fatal signal (-7, Bus error)\nno license\n'
    out = _verdict(tmp_path, log, 124)
    assert lookcheckout.SOLVER_FAILED in out
    assert lookcheckout.UNREACHABLE not in out
    assert lookcheckout.DENIED not in out


def test_license_enables_n_way_with_a_clean_exit_is_checked_out(tmp_path: Path) -> None:
    assert lookcheckout.CHECKED_OUT in _verdict(tmp_path, 'Your license enables 4-way parallel execution.\n', 0)


def test_checkout_takes_any_module_version() -> None:
    assert 'module load ansys/2024R1 ' in look.command_of('checkout', 'ansys/2024R1 fluent', ROOT)


def test_openfoam_copies_the_cavity_tutorial_runs_blockmesh_and_two_steps_and_says_ran_or_failed() -> None:
    line = look.command_of('checkout', 'openfoam/v2312 openfoam', ROOT)
    assert 'module load openfoam/v2312' in line
    assert f'mktemp -d {ROOT}/scratch/look-checkout.' in line
    for part in ('icoFoam/cavity/cavity', 'simpleFoam/pitzDaily', 'blockMesh > ../log.blockMesh', '2 * d',
                 'command -v foamRun', 'incompressibleFluid/cavity', 'foamRun -solver incompressibleFluid',
                 '$s > ../log.solver', '== exit status', '== wall'):  # fmt: skip
        assert part in line
    assert f'echo "== checkout: {lookcheckout.RAN}"' in line
    assert f'echo "== checkout: {lookcheckout.FAILED} (status $rc)"' in line
    assert 'lmstat' not in line


def test_seats_tries_each_read_only_path_and_never_checks_a_seat_out() -> None:
    line = look.command_of('seats', 'ansys-uon/2026R1', ROOT)
    for part in ('"$li" -printavail', '"$li" -liusage', 'licensingclient/linx64/ansysli_util',
                 'getent hosts', 'lmstat -a -c "$port@${ip:-$host}"', 'lmdiag -n -c "$port@$host"',
                 lookmodule.LSDYNA_SKIPPED):  # fmt: skip
        assert part in line
    assert 'mktemp' not in line
    assert 'lsdyna i=' not in line
    assert not _WRITES.search(line)


@pytest.mark.parametrize(('out', 'rc', 'said'), [
    ('Users of anshpc:  (Total of 512 licenses issued;  Total of 3 licenses in use)', 0, '== probe: ok'),
    ('License server machine is down or not responding (-96,7:2)', 0, '== probe: failed (status 0: (-96,7:2))'),
    ('no such file', 2, '== probe: failed (status 2: no such file)'),
])  # fmt: skip
def test_each_seats_path_is_marked_ok_or_failed_with_its_error(out: str, rc: int, said: str) -> None:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    probe = shlex.quote(f'echo {shlex.quote(out)}; exit {rc}')
    script = f'{lookmodule._ATTEMPT}attempt probe sh -c {probe}'
    assert (
        said
        in subprocess.run(
            [bash, '-c', script],
            capture_output=True,
            text=True,
            encoding='utf-8',
            env={**os.environ, 'PATH': gnu_path()},
            check=False,
        ).stdout
    )


def test_seats_runs_on_a_compute_node_and_summarizes_features(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    said: list[str] = []
    fleet = _compute_fleet(monkeypatch, ran)
    assert look.look('u1', 'seats', 'ansys-uon/2026R1', say=said.append, **fleet) == 0
    assert ran[1].startswith(f'timeout {lookcheckout.COMPUTE_WAIT_S} srun --partition short')
    assert 'electronics_desktop 10 3' in said


@pytest.mark.parametrize(
    'arg', ['ansys-uon/2026R1 mapdl', 'ansys-uon/2026R1 fluent', 'openfoam-uoneasy/11-foss-2023a openfoam']
)
def test_the_verdict_is_the_last_line_printed(arg: str) -> None:
    line = look.command_of('checkout', arg, ROOT)
    assert line.rindex('== checkout: ') > line.rindex('tail -n ')


def test_a_failed_openfoam_run_shows_its_blockmesh_and_solver_logs() -> None:
    line = look.command_of('checkout', 'openfoam-uoneasy/11-foss-2023a openfoam', ROOT)
    assert 'if [ "$rc" != 0 ]; then for f in log.blockMesh log.solver' in line
    assert f'tail -n {lookcheckout.OPENFOAM_TAIL} "$f"' in line


def test_every_run_reads_stdin_from_dev_null_and_fluent_journals_end_with_exit() -> None:
    assert all('< /dev/null' in run for run in lookcheckout._CHECKOUT_RUNS.values())
    assert all(lookcheckout.CHECKOUT_DECKS[tool][1].endswith('exit yes\n') for tool in ('fluent',))


def test_openfoam_sources_its_environment_and_names_it_when_unset(tmp_path: Path) -> None:
    line = lookcheckout.OPENFOAM_RUN
    assert line.index('. "$FOAM_BASH"') < line.index('command -v foamRun')
    assert '. "$WM_PROJECT_DIR/etc/bashrc"' in line
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    env = {'PATH': os.environ.get('PATH', '')}
    done = subprocess.run(
        [bash, '-c', line], capture_output=True, text=True, encoding='utf-8', check=False, cwd=tmp_path, env=env
    )
    assert done.returncode == 1
    assert lookmodule.FOAM_UNSET in done.stdout
    assert 'cp:' not in done.stdout + done.stderr


def test_fluent_diag_reads_ldd_libstdcxx_display_and_gl_libs_and_solves_nothing() -> None:
    line = look.command_of('checkout', 'ansys-uon/2026R1 fluent-diag', ROOT)
    for part in ('-name "cortex*"', 'ldd "$b"', '"not found"', 'GLIBCXX_', 'ldconfig -p', '== DISPLAY=',
                 'libGL libGLU libXt libXext', f'== checkout: {lookcheckout.DIAGNOSED}'):  # fmt: skip
        assert part in line
    assert 'mktemp' not in line
    assert ' -i in.jou' not in line
    assert line.rstrip().endswith(f'echo "== checkout: {lookcheckout.DIAGNOSED}"')


@pytest.mark.parametrize(('bmax', 'smax', 'rel'), [
    ('GLIBCXX_3.4.33', 'GLIBCXX_3.4.25', 'bundled newer than system'),
    ('GLIBCXX_3.4.9', 'GLIBCXX_3.4.25', 'system newer than bundled'),
    ('GLIBCXX_3.4.25', 'GLIBCXX_3.4.25', 'same'),
    ('', 'GLIBCXX_3.4.25', 'unknown'),
])  # fmt: skip
def test_glibcxx_versions_compare_numerically(bmax: str, smax: str, rel: str) -> None:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    script = f'{lookcheckout._GMAX}bmax={bmax}; smax={smax}; {lookcheckout._GLIBCXX_RELATION}; echo "$rel"'
    assert (
        subprocess.run(
            [bash, '-c', script], capture_output=True, text=True, encoding='utf-8', check=False
        ).stdout.strip()
        == rel
    )


def test_gmax_reads_the_highest_glibcxx_without_binutils(tmp_path: Path) -> None:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    lib = tmp_path / 'libstdc++.so.6.0.33'
    lib.write_bytes(b'\x00GLIBCXX_3.4.9\x00GLIBCXX_3.4.33\x00GLIBCXX_3.4.25\x00')
    script = f'{lookcheckout._GMAX}gmax {lib.as_posix()}'
    assert subprocess.run(
        [bash, '-c', script], capture_output=True, text=True, encoding='utf-8', check=False
    ).stdout.strip() == ('GLIBCXX_3.4.33')


def test_fluent_diag_reruns_ldd_under_fluents_environment_and_names_cortexs_glibcxx() -> None:
    line = look.command_of('checkout', 'ansys-uon/2026R1 fluent-diag', ROOT)
    for part in ('*/lnamd64/syslib', '*/fluent/fluent*/lnamd64*', '*/cortex/lnamd64*',
                 "under fluent's library dirs: not found", '(none remain)',
                 'GLIBCXX the cortex binary requires'):  # fmt: skip
        assert part in line


def test_the_bundled_libstdcxx_is_the_real_so_never_its_gdb_py(tmp_path: Path) -> None:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    syslib = tmp_path / 'lnamd64' / 'syslib'
    syslib.mkdir(parents=True)
    (syslib / 'libstdc++.so.6.0.33-gdb.py').write_text('# gdb', encoding='utf-8')
    (syslib / 'libstdc++.so.6.0.33').write_bytes(b'\x00GLIBCXX_3.4.33\x00')
    find = lookcheckout._GLIBCXX.split('bundled=$(', 1)[1].split('); ', 1)[0].replace('"$top"', tmp_path.as_posix())
    out = subprocess.run(
        [bash, '-c', find], capture_output=True, text=True, encoding='utf-8', check=False
    ).stdout.strip()
    assert out.endswith('lnamd64/syslib/libstdc++.so.6.0.33')


def test_fluent_is_v0s_recipe_slurm_unset_hydra_by_fork_temp_in_the_run_dir() -> None:
    line = look.command_of('checkout', 'ansys-uon/2026R1 fluent', ROOT)
    for part in ('compgen -e | grep "^SLURM_"', 'unset "$v"', 'export I_MPI_HYDRA_BOOTSTRAP=fork',
                 'export TEMP="$PWD/tmp" TMP="$PWD/tmp"',
                 'fluent 3ddp -g -t1 -i "$PWD/run.jou" -wait < /dev/null'):  # fmt: skip
        assert part in lookcheckout._FLUENT_RUN
    assert shlex.quote(lookcheckout._FLUENT_RUN) in line
    for gone in ('-gu', '-driver', '-nm', '-mpi', 'LD_LIBRARY_PATH', 'LD_PRELOAD'):
        assert gone not in lookcheckout._FLUENT_RUN
    journal = lookcheckout.CHECKOUT_DECKS['fluent'][1].splitlines()
    assert journal[0] == '/file/set-batch-options no yes yes no'
    assert journal[-1] == '/exit yes'


def test_fluent_diag_reports_facts_only() -> None:
    line = look.command_of('checkout', 'ansys-uon/2026R1 fluent-diag', ROOT)
    assert 'satisfies' not in line


@pytest.mark.parametrize('tool', ['mapdl', 'fluent', 'lsdyna'])
def test_every_deck_line_survives_intact_through_the_step_shells(tmp_path: Path, tool: str) -> None:
    """Measured 2026-12-03 on Ada: Fluent reported ``/define/m`` + ``odels/...``; the writer must not split a line."""
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    name, deck = lookcheckout.CHECKOUT_DECKS[tool]
    write = f'printf %s {shlex.quote(deck)} > {name}'
    assert write in look.command_of('checkout', f'ansys-uon/2026R1 {tool}', ROOT)
    step = f'bash -lc {shlex.quote(write)}'  # as the srun step nests it
    subprocess.run([bash, '-c', step], cwd=tmp_path, check=True)
    assert (tmp_path / name).read_bytes().decode('utf-8').splitlines() == deck.splitlines()


def _tutorials(tmp_path: Path, cases: dict[str, str]) -> str:
    bash = shutil.which('bash')
    if bash is None:
        pytest.skip('no bash')
    for case, text in cases.items():
        (tmp_path / case / 'system').mkdir(parents=True)
        (tmp_path / case / 'system' / 'controlDict').write_text(text, encoding='utf-8')
    env = {'PATH': gnu_path(), 'FOAM_TUTORIALS': tmp_path.as_posix()}
    return subprocess.run(
        [bash, '-c', lookmodule.TUTORIALS_WALK], capture_output=True, text=True, encoding='utf-8', check=False, env=env
    ).stdout


def test_tutorials_lists_each_case_with_its_solver_else_application_else_dash(tmp_path: Path) -> None:
    out = _tutorials(tmp_path, {
        'incompressibleFluid/cavity': 'solver          incompressibleFluid;\napplication foamRun;\n',
        'incompressible/icoFoam/cavity/cavity': 'application     icoFoam;\n',
        'misc/bare': 'startFrom latestTime;\n',
    })  # fmt: skip
    assert out.splitlines() == [
        'incompressible/icoFoam/cavity/cavity\ticoFoam',
        'incompressibleFluid/cavity\tincompressibleFluid',
        'misc/bare\t-',
        f'== 3 cases under {tmp_path.as_posix()}',
    ]


def test_tutorials_stops_at_its_cap_and_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    capped = lookmodule.TUTORIALS_WALK.replace(str(lookmodule.TUTORIALS_CAP), '2')
    monkeypatch.setattr(lookmodule, 'TUTORIALS_WALK', capped)
    out = _tutorials(tmp_path, {f'c{i}': 'application a;\n' for i in range(3)}).splitlines()
    assert out[-2:] == ['== truncated at 2 cases', f'== 2 cases under {tmp_path.as_posix()}']


def test_tutorials_is_a_bounded_read_only_login_read() -> None:
    line = look.command_of('tutorials', 'openfoam-uoneasy/11-foss-2023a', ROOT)
    assert 'module load openfoam-uoneasy/11-foss-2023a' in line
    assert f'echo "== {lookmodule.FOAM_UNSET}"; exit 1' in line
    assert f'timeout {lookmodule.TUTORIALS_S} find' in line
    for write in ('mktemp', 'srun', 'cp ', 'sed -i'):
        assert write not in line
    assert not _WRITES.search(line.replace('> /dev/null', ''))


@pytest.mark.parametrize('arg', ['', 'a b', '$(id)', '../x'])
def test_tutorials_takes_one_module(arg: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of('tutorials', arg, ROOT)


def test_pending_reads_why_each_pending_job_waits_its_priority_fair_share_and_limits() -> None:
    """#1817: a pending job's squeue reason, its sprio factors, the fair-share and the QOS/association limits."""
    line = look.command_of('pending', '', ROOT)
    for read in ('squeue --me -h -t PD', '%r', 'sprio -l', 'sshare -l -U', 'show qos', 'MaxJobsPU', 'show assoc'):
        assert read in line
    assert not _WRITES.search(line)


def test_pending_narrows_to_one_job_id() -> None:
    line = look.command_of('pending', '4242', ROOT)
    assert 'squeue --me -h -t PD -j 4242' in line
    assert 'sprio -l -j 4242' in line


@pytest.mark.parametrize('job', ['4242;id', 'name', '$(id)', '../4'])
def test_pending_refuses_anything_but_a_job_id(job: str) -> None:
    with pytest.raises(ValueError, match=r'^look: pending takes one Slurm job id'):
        look.command_of('pending', job, ROOT)


@pytest.mark.parametrize(('what', 'tree'), [('envlog', 'envs'), ('nativelog', 'native')])
def test_a_build_log_read_tails_its_keyed_log_bounded(what: str, tree: str) -> None:
    line = look.command_of(what, '0123abcd', ROOT)
    assert line.startswith(f'tail -n {lookslurm.LOG_LINES} {ROOT}/{tree}/0123abcd.log')
    assert not _WRITES.search(line)


@pytest.mark.parametrize('key', ['', '../x', 'a;rm -rf ~', '$(id)', 'a b', '..'])
@pytest.mark.parametrize('what', ['envlog', 'nativelog'])
def test_a_shell_shaped_build_key_is_refused(what: str, key: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of(what, key, ROOT)


def _stream(folder: Path, name: str, age: int, *lines: Mapping[str, object]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / name
    file.write_text(''.join(json.dumps(line) + '\n' for line in lines) + '{"item": 0, "id": "torn', encoding='utf-8')
    os.utime(file, (age, age))


def test_the_reds_of_a_run_in_flight_are_folded_over_its_rounds(tmp_path: Path) -> None:
    """A later verdict replaces an earlier one, a killed retry replaces none, and what never ended is named."""
    begin, bad = {'item': 0, 'begin': 1}, {'kind': 'assertion', 'text': 'x.py:1: no'}

    def cell(node: str, status: str, **more: object) -> dict[str, object]:
        return {'item': 0, 'id': node, 'status': status, 's': 1.0, **more}

    streams = tmp_path / 'tree' / '.lab-ci'
    _stream(
        streams, 'r0.jsonl', 1000, begin, cell('was-red', 'rejected', reason=bad), begin,
        cell('mended', 'rejected', reason=bad), cell('red', 'rejected', reason=bad), cell('fine', 'ok'),
        cell('gap', 'rejected', expectation={'status': 'rejected', 'raised': 'OpenDoors'}),
        cell('unnamed', 'rejected', expectation={'status': 'rejected'}),
        {'item': 0, 'done': 0, 'wall': 9.0, 'peak_mb': 512.0},
    )  # fmt: skip
    _stream(
        streams, 'r1.jsonl', 2000, begin, cell('mended', 'ok'), cell('red', 'timeout'), {'item': 0, 'start': 'slow'}
    )
    state = {'current': {'items': [{'ids': ['mended', 'red', 'slow']}]}, 'lagging': [{'items': [{'ids': ['never']}]}]}
    (tmp_path / 'base').mkdir()
    (tmp_path / 'base' / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    done = subprocess.run(
        [sys.executable, '-c', lookreds.FOLD, str(tmp_path), 'base'], capture_output=True, text=True, check=True,
        encoding='utf-8',
    )  # fmt: skip
    lines = done.stdout.splitlines()
    assert lines[0].endswith('{"expected failure": 1, "expected failure: OpenDoors": 1, "ok": 2, "rejected": 1}'), (
        lines[0]
    )
    assert json.loads(lines[1]) == {'id': 'red', 'status': 'rejected', 'reason': bad}
    assert lines[2:5] == ['== planned in the newest round, no verdict: 2', 'never', 'slow']
    assert lines[5:] == ['== began in the newest round, no line yet', 'slow']
    said = subprocess.run(
        [sys.executable, '-c', lookreds.FOLD, str(tmp_path), 'base', 'OpenDoors'], capture_output=True, text=True,
        check=True, encoding='utf-8',
    )  # fmt: skip
    counted, found, *held = said.stdout.splitlines()
    assert (counted, found) == (lines[0], "== lines holding 'OpenDoors': 1")
    (gap,) = map(json.loads, held)
    assert gap['id'] == 'gap', 'a word reaches the lines the reds leave out'
    assert (gap['s'], gap['peak_mb'], gap['beside']) == (1.0, 512.0, 4), 'its time, and the memory of its process'


def test_a_crate_still_running_or_cut_says_how_far_its_tests_came(tmp_path: Path) -> None:
    node, streams = 'cargo test rust/a/Cargo.toml', tmp_path / 'tree' / '.lab-ci'
    # no start line: 2026-12-29 a crate silent for two hours was planned, never shown with what it had said
    _stream(streams, 'r0.jsonl', 1000, {'item': 0, 'begin': 1})
    (tmp_path / 'cargo').mkdir()
    state = {'current': {'items': [{'ids': [node]}]}}
    (tmp_path / 'cargo' / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    kept_log(tmp_path / 'tree', node).write_text(
        '     Running unittests src/lib.rs (deps/a-1)\ntest x::quick ... ok\n'
        'test x::late has been running for over 60 seconds\ntest x::stuck has been running for over 60 seconds\n'
        'test x::late ... ok\n',
        encoding='utf-8',
    )
    done = subprocess.run(
        [sys.executable, '-c', lookreds.FOLD, str(tmp_path), 'cargo'], capture_output=True, text=True, check=True,
        encoding='utf-8',
    )  # fmt: skip
    assert done.stdout.splitlines()[-4:] == [
        node,
        '  Running unittests src/lib.rs (deps/a-1)',
        '  over 60 s and not ended: x::stuck',
        '  last line: test x::late ... ok',
    ]


def test_a_word_of_reds_is_one_quoted_argument() -> None:
    command = look.command_of('reds', 'a' * 40 + " base on mesh'; id #", ROOT)
    assert shlex.split(command)[-3:] == [f'{ROOT}/runs/{"a" * 40}', 'base', "on mesh'; id #"]


@pytest.mark.parametrize('arg', ['', 'abc base', 'a' * 40, 'a' * 40 + ' $(id)', 'a' * 40 + ' ../x'])
def test_reds_takes_one_full_sha_and_one_part(arg: str) -> None:
    with pytest.raises(ValueError, match=r'^look: reds takes one full commit sha'):
        look.command_of('reds', arg, ROOT)


def test_a_build_log_door_names_the_read() -> None:
    assert lookslurm.build_log_door('log=/r/envs/0123abcd.log') == 'look envlog'
    assert lookslurm.build_log_door('log=/r/native/k1.log') == 'look nativelog'
    assert lookslurm.build_log_door('log=/r/runs/x.log') == ''


@pytest.mark.parametrize(('said', 'verdict'), [
    ('same-node login1 BLOCKED\ncomp7 BLOCKED\n', looklock.EXCLUDES),
    ('same-node login1 BLOCKED\ncomp7 ACQUIRED\n', looklock.IGNORED),
    ('same-node login1 ACQUIRED\ncomp7 ACQUIRED\n', looklock.UNPROVEN),
    ('same-node login1 BLOCKED\nlogin1 BLOCKED\n', looklock.UNPROVEN),
    ('same-node login1 BLOCKED\ncomp7 ERROR flock exited 66\n', looklock.UNPROVEN),
    ('same-node login1 BLOCKED\nsrun: error: Unable to allocate resources\n', looklock.UNPROVEN),
])  # fmt: skip
def test_locks_judges_only_a_second_node_under_a_control_that_was_stopped(said: str, verdict: str) -> None:
    """Measured 2026-12-21: files vanished under builds guarded by a flock no read could measure across nodes."""
    assert looklock.lock_rows(said)[-1].startswith(verdict)


def test_locks_holds_the_probe_on_the_login_host_while_a_compute_step_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    fleet = _compute_fleet(monkeypatch, ran)
    assert look.look('u1', 'locks', say=lambda _line: None, **fleet) == 0
    line = ran[1]
    assert f'mktemp {ROOT}/cache/.look-lock.' in line
    assert line.index('flock -x 9') < line.index('same-node') < line.index(' srun ')
    assert "trap 'rm -f" in line


@pytest.mark.parametrize(('status', 'answer'), [(0, 'ACQUIRED'), (75, 'BLOCKED'), (66, 'ERROR flock exited 66')])
def test_the_locks_line_says_what_flock_answered_and_leaves_no_file(tmp_path: Path, status: int, answer: str) -> None:
    """The real shell line over a planted ``flock`` (Git for Windows and macOS carry none): *status* answers an ask."""
    (tmp_path / 'cache').mkdir()
    stubs = tmp_path / 'stubs'
    stubs.mkdir()
    planted = f'#!/bin/sh\n[ "$1" = -x ] && exit 0\n[ -e "$4" ] || exit 1\nexit {status}\n'
    (stubs / 'flock').write_text(planted, encoding='utf-8', newline='\n')
    (stubs / 'flock').chmod(0o755)
    line = looklock.holding(f'sh -c {shlex.quote(looklock.ASK)}', '.')
    bash = shutil.which('bash') or 'bash'
    out = subprocess.run(
        [bash, '-c', f'export PATH="$PWD/stubs:$PATH"; {line}'],
        cwd=tmp_path, capture_output=True, text=True, encoding='utf-8', check=True,
    ).stdout  # fmt: skip
    asked = [row for row in out.splitlines() if not row.startswith('filesystem ')]
    assert [row.endswith(f' {answer}') for row in asked] == [True, True], out
    assert asked[0].startswith('same-node ')
    assert list((tmp_path / 'cache').iterdir()) == [], 'the probe file is removed on exit'


def test_runs_reads_each_state_once_and_says_what_it_holds(tmp_path: Path) -> None:
    """2026-12-30: each 15 MB state was read five times over, 94 s an account, and ssh gave up on the silence."""
    for sha, part, text in (
        (
            'a' * 40,
            'base',
            '{"repo": "https://f/o/r.git", "builds": {"env": "e1",\n "native": ""}, "record": 1}',
        ),
        ('b' * 40, 'cargo', '{"repo": "https://f/o/r.git", "builds": {"env": "e2"}, "rounds": []}'),
        ('c' * 40, 'base', ''),
    ):
        (tmp_path / 'runs' / sha / part).mkdir(parents=True)
        (tmp_path / 'runs' / sha / part / 'state.json').write_text(text, encoding='utf-8')
    (tmp_path / 'runs' / ('a' * 40) / 'tree').mkdir()
    said = subprocess.run(
        [sys.executable, '-c', lookslurm._RUNS, str(tmp_path)],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
    )
    head, *lines = said.stdout.splitlines()
    assert head.startswith('== runs:')
    assert lines == [
        f'{"a" * 40} 0h 0h yes https://f/o/r.git {{"env":"e1","native":""}}',
        f'{"b" * 40} 0h - no https://f/o/r.git {{"env":"e2"}}',
        f'{"c" * 40} 0h - no (none)',
    ]

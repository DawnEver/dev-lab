"""``hpcaccount retention``: each account's quota, tick lines and its OWN retention report, through the door."""

from __future__ import annotations

import shlex
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from lab_commons.hpc.cluster import Runner, Unreachable
from lab_commons.hpc.grants import AccessRefused, Grant

from dev_lab.dev.agentpolicy import exits_of
from dev_lab.dev.diskusage import MMLSQUOTA
from dev_lab.dev.hpcaccount import storage
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.storage import retention_fleet
from dev_lab.dev.pythontoolchain import VERSION, minor_check
from dev_lab.dev.venvpointer import shell_interpreter

_HOSTS = ('login01.example', 'login02.example')
_FLEET = (
    Grant(user='alice', hosts=_HOSTS, slurm_account='acct'),
    Grant(user='bob', hosts=_HOSTS, slurm_account='acct'),
)
_DEPLOY = '[deploy]\nhost = "login01.example"\nroot = "/r/src"\n'
_QUOTA = 'Disk quotas for user alice\n  /home  29G  30G  30G  999k* 1000k 1000k'


def _line(argv: str) -> str:
    """The remote line in the account's dev-lab checkout, run by its current environment after its minor check."""
    python = shell_interpreter('.')
    checked = f'{python} -c {shlex.quote(minor_check(VERSION))}'
    return f'export LAB_ROOT=/r/src && cd /r/src/repos/dev-lab && {checked} && {python} {argv}'


def _account(*, ticks: str = '2', unreachable: bool = False, seen: list[str]) -> Runner:
    def shell(cmd: str, _stdin: str | None = None) -> str:
        if unreachable:
            msg = 'no login host answered -- this machine reaches ada only over VPN: connect the VPN'
            raise Unreachable(msg)
        seen.append(cmd)
        if 'sed -n' in cmd:
            return _DEPLOY
        if cmd.startswith('crontab'):
            return ticks
        if cmd.startswith('quota'):
            return _QUOTA
        return 'trees/abc  tree-not-in-flight  12 MB  4000 files\nusage files 999k -> 995k'

    return shell


def _run(
    *, apply: bool = False, accounts: tuple[str, ...] = (), down: tuple[str, ...] = (), ticks: str = '2'
) -> tuple[int, list[str], dict[str, list[str]]]:
    seen: dict[str, list[str]] = {'alice': [], 'bob': []}
    said: list[str] = []

    def connect(grant: Grant) -> Runner:
        return _account(ticks=ticks, unreachable=grant.user in down, seen=seen[grant.user])

    code = retention_fleet(
        _FLEET, accounts, apply=apply, say=said.append, connect=connect, pin=lambda grant, _host: connect(grant),
        serves=lambda grant: grant.user != 'bob',
    )  # fmt: skip
    return code, said, seen


def _retentions(seen: list[str]) -> list[str]:
    return [cmd for cmd in seen if 'dev_lab.dev.retention' in cmd]


def test_a_dry_run_runs_the_accounts_own_retention_without_apply() -> None:
    code, said, seen = _run()
    assert code == 0
    assert _retentions(seen['alice']) == [_line('-m dev_lab.dev.retention --cluster')]
    assert not any('--apply' in cmd for cmd in seen['alice'] + seen['bob'])  # PLANTED: a dry run deletes nothing
    assert any('999k' in line for line in said)  # the files column of the quota is printed
    assert "alice: retention (dry run), the caller's rules (streamed; nothing is written on the account)" in said
    assert "alice: retention (dry run), the account kit's own rules" in said


def test_apply_passes_apply_to_the_accounts_retention() -> None:
    code, said, seen = _run(apply=True, accounts=('bob',))
    assert code == 0
    assert _retentions(seen['bob']) == [_line('-m dev_lab.dev.retention --cluster --apply')]
    assert seen['alice'] == []  # only the named account is reached
    assert "bob: retention --apply, the account kit's own rules" in said


def test_an_account_whose_serve_never_ticks_is_named() -> None:
    _, said, _ = _run(ticks='0', accounts=('alice',))
    assert 'alice: serve tick lines in crontab on login01.example: 0 -- serve never ticks' in said
    _, said, _ = _run(ticks='3', accounts=('alice',))  # control: a ticking account carries no warning
    assert 'alice: serve tick lines in crontab on login01.example: 3' in said


def test_tick_lines_are_read_on_the_declared_deploy_host_not_the_first_that_answers() -> None:
    """A crontab belongs to ONE login host: the deploy writes it on ``[deploy] host``.

    Reading it wherever the failover lands reported "never ticks" for a ticking account.
    PLANTED CONTROL: the failover host's crontab (``0``) is never the one reported.
    """
    seen: list[str] = []
    pinned: list[str] = []
    said: list[str] = []

    def pin(grant: Grant, host: str) -> Runner:
        def shell(cmd: str, _stdin: str | None = None) -> str:
            pinned.append(f'{grant.user}@{host}: {cmd}')
            return '3'

        return shell

    code = retention_fleet(
        _FLEET, ('alice',), apply=False, say=said.append, connect=lambda _g: _account(ticks='0', seen=seen), pin=pin
    )
    assert code == 0
    assert 'alice: serve tick lines in crontab on login01.example: 3' in said
    assert pinned == [f'alice@login01.example: {storage.ticks_command()}']
    assert not any(cmd.startswith('crontab') for cmd in seen)


def test_an_unreachable_cluster_is_one_line_naming_the_runners_door() -> None:
    """The door is the runner's (lab_commons.hpc.reach names the VPN), said as it is -- never a generic guess."""
    code, said, _ = _run(down=('alice',))
    assert code == 2
    assert 'alice: refused -- no login host answered -- this machine reaches ada only over VPN: connect the VPN' in said
    assert any(line.startswith('bob: retention') for line in said)  # the rest still run


def test_an_account_outside_the_fleet_refuses_the_whole_run() -> None:
    code, said, seen = _run(accounts=('mallory',))
    assert code == 2
    assert said == ["retention: refused -- ['mallory'] not in the declared fleet ['alice', 'bob']"]
    assert seen == {'alice': [], 'bob': []}


def test_an_account_of_a_role_this_session_does_not_reach_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED: a research-only machine asked for a verification account refuses before any ssh."""

    def refuse(_accounts: object) -> object:
        msg = "alice is a 'verification' account and this machine reaches ['research']"
        raise AccessRefused(msg)

    monkeypatch.setattr(storage, 'reached_machine', refuse)
    said: list[str] = []
    monkeypatch.setattr(storage, 'emit', said.append)
    assert storage.main(['--account', 'alice']) == 2
    assert said == ["retention: refused -- alice is a 'verification' account and this machine reaches ['research']"]


def test_retention_is_an_exit_of_hpc_through_the_door() -> None:
    assert 'retention' in exits_of('HPC-THROUGH-THE-DOOR', 'dev_lab.dev.hpcaccount')


_HOME = '/srv/acct'
_FILES_AT = ((40, '/.cargo/bin'), (900, '/.cache/uv'), (300, '/ci/envs'), (50, '/ci/trees'), (950, '/.cache'))
_FILES = '\n'.join(f'{n} {_HOME}{p}' for n, p in (*_FILES_AT, (420, '/ci'), (60, '/.cargo'), (1430, '')))


_KIB = '\n'.join(
    f'{kib}\t{_HOME}{p}' for kib, p in ((2 * 1024**2, '/ci'), (1024**2 // 2, '/.cache'), (3 * 1024**2, ''))
)


def _census_account(seen: list[str], *, slow: bool = False) -> Runner:
    def shell(cmd: str, _stdin: str | None = None) -> str:
        seen.append(cmd)
        if cmd == storage.CENSUS:
            if slow:
                raise subprocess.TimeoutExpired(cmd, 3600)
            return _FILES
        if cmd == storage.CENSUS_BYTES:
            return _KIB
        if cmd.startswith('crontab'):
            return '2'
        if cmd.startswith('quota'):
            return _QUOTA
        return _DEPLOY

    return shell


def _census(*, slow: bool = False) -> tuple[int, list[str], list[str]]:
    seen: list[str] = []
    said: list[str] = []
    code = retention_fleet(
        _FLEET,
        ('alice',),
        apply=False,
        census=True,
        say=said.append,
        connect=lambda _g: _census_account(seen, slow=slow),
        pin=lambda _g, _h: _census_account(seen, slow=slow),
    )
    return code, said, seen


def test_a_census_counts_files_per_directory_in_one_walk_and_deletes_nothing() -> None:
    code, said, seen = _census()
    assert code == 0
    # PLANTED: a census is read-only -- no retention run, no apply, no deletion verb reaches the account
    assert not any('dev_lab.dev.retention' in cmd or '--apply' in cmd or 'rm ' in cmd for cmd in seen)
    assert [cmd for cmd in seen if 'du --inodes' in cmd] == [storage.CENSUS]  # ONE walk of the home
    start, end = said.index('alice: census (files, path; most files first)'), said.index(_BYTES_HEAD)
    rows = said[start + 1 : end]
    assert rows[0].split() == ['1430', '~']
    assert rows[1].split() == ['950', '~/.cache']  # dotdirs are counted
    assert [row.split()[-1] for row in rows] == [
        '~',
        '~/.cache',
        '~/.cache/uv',
        '~/ci',
        '~/ci/envs',
        '~/.cargo',
        '~/ci/trees',
        '~/.cargo/bin',
    ]


_BYTES_HEAD = 'alice: census (bytes, path; most bytes first)'


def test_a_census_names_what_holds_the_bytes_most_bytes_first() -> None:
    code, said, seen = _census()
    assert code == 0
    assert storage.CENSUS_BYTES in seen
    rows = said[said.index(_BYTES_HEAD) + 1 :]
    assert rows == ['3.0 GB  ~', '2.0 GB  ~/ci', '0.5 GB  ~/.cache']


def test_a_walk_that_outlasts_the_timeout_is_one_line_naming_the_door() -> None:
    code, said, _ = _census(slow=True)
    assert code == 2
    assert said[-1].startswith('alice: refused -- a remote command ran past its timeout')
    assert '--timeout' in said[-1]


def test_the_timeout_reaches_the_ssh_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[float] = []
    monkeypatch.setattr(storage, 'reached_machine', lambda _a: SimpleNamespace(grants=_FLEET, roles=None))
    monkeypatch.setattr(storage, 'emit', lambda _line: None)

    def runner(_grant: Grant, timeout: float, **_where: object) -> Runner:
        got.append(timeout)
        return _census_account([])

    def pinned(_grant: Grant, _host: str, timeout: float) -> Runner:
        got.append(timeout)
        return _census_account([])

    monkeypatch.setattr(storage, 'grant_runner', runner)
    monkeypatch.setattr(storage, 'on_host', pinned)
    assert storage.main(['--account', 'alice', '--census', '--timeout', '7200']) == 0
    assert got == [7200.0, 7200.0]  # the failover runner and the deploy host's pinned one alike


def test_census_and_apply_are_exclusive(monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    monkeypatch.setattr(storage, 'emit', said.append)
    with pytest.raises(SystemExit):
        storage.main(['--account', 'alice', '--census', '--apply'])


def test_du_tab_separated_output_is_read() -> None:
    """GNU du separates the count and the path with a TAB; a space-only split read nothing."""
    rows = storage.census_rows(f'7\t{_HOME}/a\n10\t{_HOME}\n')
    assert [row.split() for row in rows] == [['10', '~'], ['7', '~/a']]


def test_a_walk_without_du_inodes_falls_back_to_one_find_and_says_so() -> None:
    assert 'du --inodes' in storage.CENSUS
    assert 'find "$HOME" -xdev' in storage.CENSUS  # the portable fallback: one walk, files only
    assert not any(verb in storage.CENSUS for verb in (' rm ', '-delete', '-exec'))  # PLANTED: still read only
    note = '# du --inodes unavailable (rc=1): du: unrecognized option'
    rows = storage.census_rows(f'{note}\n7\t{_HOME}/a\n10\t{_HOME}\n')
    assert rows[0] == f'census: {note[2:]}'
    assert [row.split() for row in rows[1:]] == [['10', '~'], ['7', '~/a']]


def test_a_census_that_read_nothing_names_the_remote_cause() -> None:
    rows = storage.census_rows('# find rc=1: find: permission denied\n')
    assert rows == ['census: the walk read nothing -- find rc=1: find: permission denied']


def test_quota_tries_each_filesystem_tool_and_names_the_one_that_answered() -> None:
    order = [storage.QUOTA.index(tool) for tool in ('mmlsquota', 'quota -s', 'lfs quota')]
    assert order == sorted(order)
    assert 'quota by' in storage.QUOTA


def test_a_research_account_without_a_cron_is_as_designed_not_a_fault() -> None:
    """A research account never carries a serve cron (``division.DEFAULT_ROLES``: research does not serve).

    MEASURED 2026-11-17: the report said "0 -- serve never ticks" for a research account and was read as a fault.
    PLANTED CONTROLS: a serving account at 0 is still named; a research account WITH tick lines is the fault.
    """
    _, said, _ = _run(ticks='0', accounts=('bob',))
    line = next(text for text in said if text.startswith('bob: serve'))
    assert 'never ticks' not in line
    assert 'no serve cron, by design' in line
    _, said, _ = _run(ticks='2', accounts=('bob',))
    assert any('bob' in text and 'must carry none' in text for text in said)


def test_the_retention_line_carries_the_declared_root_never_the_login_files() -> None:
    """A DEADLOCK, measured 2026-11-22: a full quota stopped the deploy that writes ``export LAB_ROOT``.

    The remote retention then died "LAB_ROOT is unset ... run deploy-fleet": the verb that frees space needed the
    deploy that needs space. The line exports the root this verb already read from the account's declaration.
    """
    line = storage.retention_command(
        Grant(user='alice', hosts=_HOSTS, slurm_account='acct'),
        Target('login01.example', '/shared/alice/my lab'),
        apply=True,
    )
    assert line.startswith("export LAB_ROOT='/shared/alice/my lab' && cd ")
    assert line.endswith('-m dev_lab.dev.retention --cluster --apply')


def test_the_kit_retention_runs_in_the_declared_setup_where_squeue_answers() -> None:
    """Measured 2026-11-30: the kit's retention, run outside the account's ``setup``, kept every tree.

    Its ticks and deploy run inside ``setup`` (Slurm on PATH); so does the retention this verb starts.
    """
    grant = Grant(user='alice', hosts=_HOSTS, slurm_account='acct', setup=('module load slurm',))
    line = storage.retention_command(grant, Target('login01.example', '/shared/alice/lab'), apply=False)
    assert line.startswith('( module load slurm && export LAB_ROOT=/shared/alice/lab && cd ')
    assert line.endswith('-m dev_lab.dev.retention --cluster )')


def _quota(functions: str) -> str:
    """What :data:`storage.QUOTA` prints in a shell where *functions* stand for the cluster's quota tools."""
    bash = shutil.which('bash')
    assert bash, 'the quota line runs in bash on the account'
    silent = 'mmlsquota() { return 1; }; quota() { return 1; }; lfs() { return 1; }; '
    done = subprocess.run(
        [bash, '-c', silent + functions + storage.QUOTA], capture_output=True, text=True, encoding='utf-8', check=True
    )
    return done.stdout


def test_a_quota_tool_that_exits_non_zero_over_quota_is_still_the_answer() -> None:
    """Measured 2026-11-22: "none of mmlsquota, quota, lfs answered" beside a summary reading 2019980/2000000 files.

    ``quota`` exits 1 exactly when the account is over quota. PLANTED CONTROLS: a clean answer is preferred and
    names its tool alone; tools that print nothing still say none answered.
    """
    over = 'quota() { echo "/home 43G 1000G 1000G 2019980* 2000000 2000000"; return 1; }; '
    said = _quota(over)
    assert said.startswith('quota by quota exited 1:\n')
    assert '2019980*' in said
    assert 'none of' not in said
    clean = _quota(over + 'lfs() { echo "lfs says 12 of 100"; }; ')
    assert clean == 'quota by lfs:\nlfs says 12 of 100\n'
    assert _quota('') == 'quota: none of mmlsquota, quota, lfs answered on this host\n'


def test_mmlsquota_is_looked_for_where_the_accounts_retention_reads_it() -> None:
    for candidate in MMLSQUOTA:
        assert f'"{candidate} --block-size auto"' in storage.QUOTA


#: ``quota -w`` in KB: files past 95% of their soft quota, bytes far from theirs.
_QUOTA_W = 'Disk quotas for user alice\n  /home  1000  1000000  1100000  1990000*  2000000  2020000'


def test_every_account_gets_one_usage_vs_quota_line_naming_the_line_it_reached() -> None:
    said = storage.usage_of('alice', _QUOTA_W)
    assert said[0].startswith('alice: usage files 1990000/2000000 (99.5%), headroom 10000 files; bytes ')
    assert said[1].startswith('alice: QUOTA-FULL: files at 99.5%')


def test_planted_control_an_account_well_under_is_one_line_and_unread_says_so() -> None:
    calm = _QUOTA_W.replace('1990000*', '200000')
    assert len(storage.usage_of('bob', calm)) == 1
    assert storage.usage_of('bob', 'no tool') == [f'bob: {storage.quotawatch.UNREAD}']


def test_the_fleet_read_prints_the_usage_line_per_account() -> None:
    _code, said, _seen = _run()
    assert any(line.startswith('alice: usage') for line in said)
    assert any(line.startswith('bob: usage') for line in said)


#: mmlsquota (KB) with bytes and files well under their limits.
_MML_UNDER = (
    'Block Limits | File Limits\nFilesystem Fileset type KB quota limit in_doubt grace | files quota limit in_doubt '
    'grace\nfs01 HOME USR 45088768 1048576000 1101004800 0 none | 500000 2000000 2020000 0 none\n'
)
#: The same account with files past their quota.
_MML_OVER = _MML_UNDER.replace('| 500000 ', '| 2020000 ')


def test_a_quota_tool_that_failed_with_usage_below_limit_says_it_failed_and_its_door() -> None:
    """Measured 2026-12-06: "exit 19: over quota, or the tool failed" -- ambiguous; the usage read decides."""
    quota = 'quota by mmlsquota exited 19:\nmmlsquota: unable to reach the daemon'
    said = storage.quota_lines('alice', quota, _MML_UNDER)
    assert said[0] == 'alice: mmlsquota failed (exit 19): mmlsquota: unable to reach the daemon'
    assert 'mmlsquota -u alice --block-size auto' in said[1]
    assert 'df -h $HOME' in said[1]
    assert not any('over quota' in line for line in said)


def test_a_quota_tool_that_exited_non_zero_over_its_limit_says_over_quota_and_the_retention_door() -> None:
    said = storage.quota_lines('alice', 'quota by /usr/lpp/mmfs/bin/mmlsquota exited 19:\n(table)', _MML_OVER)
    assert said[0].startswith('alice: over quota: bytes ')
    assert 'files 2020000/2000000' in said[0]
    assert 'hpcaccount retention --account alice --apply' in said[1]
    assert not any('failed' in line for line in said)


def test_a_failed_tool_with_no_usage_read_and_no_output_still_names_its_failure() -> None:
    said = storage.quota_lines('alice', 'quota by mmlsquota exited 19:\n', '')
    assert said[0] == 'alice: mmlsquota failed (exit 19): (no output)'


def test_planted_control_a_clean_quota_answer_passes_through() -> None:
    assert storage.quota_lines('alice', 'quota by lfs:\nok', '') == ['quota by lfs:', 'ok']

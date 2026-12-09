"""hpcaccount's one transport: a live held session carries every step; none is key-only ssh; a dead one is refused."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from lab_commons.hpc import reach
from lab_commons.hpc.cluster import Runner
from lab_commons.hpc.grants import Grant
from lab_commons.hpc.sshgate import Gate

from dev_lab.dev.hpcaccount import transport
from dev_lab.dev.sshholdstate import Session

_DEST = 'alice@login01.example'
_GRANT = Grant(user='alice', hosts=('login01.example', 'login02.example'), slurm_account='acct')


def _hold(monkeypatch: pytest.MonkeyPatch, *, recorded: set[str], alive: bool) -> list[tuple[str, str, Any]]:
    """Record a session for each of *recorded*; every held ``run`` lands in the returned list, every ssh refuses."""
    ran: list[tuple[str, str, Any]] = []
    monkeypatch.setattr(
        transport.sshholdstate,
        'read_session',
        lambda dest: Session(dest, 1, 2, 'tok', 0.0, 1e12) if dest in recorded else None,
    )
    monkeypatch.setattr(transport.sshholdwire, 'ping', lambda _session: alive)

    def run_command(dest: str, command: str, _timeout: float = 0, *, stdin: bytes | None = None) -> tuple[str, int]:
        ran.append((dest, command, stdin))
        return 'held-out', 0

    monkeypatch.setattr(transport.sshholdrun, 'run_command', run_command)

    def no_ssh(*_a: object, **_k: object) -> object:
        msg = 'ssh must not be opened here'
        raise AssertionError(msg)

    monkeypatch.setattr(transport, 'ssh_runner', no_ssh)
    monkeypatch.setattr(transport.remote, 'detached', no_ssh)
    return ran


def test_a_live_held_session_carries_every_read(monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _hold(monkeypatch, recorded={'alice@login02.example'}, alive=True)
    assert transport.grant_runner(_GRANT)('hostname', 'in') == 'held-out'
    assert transport.host_runner('alice@login02.example')('crontab -l') == 'held-out'
    assert ran == [('alice@login02.example', 'hostname', b'in'), ('alice@login02.example', 'crontab -l', None)]


def test_a_live_held_session_carries_the_deploy(monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _hold(monkeypatch, recorded={_DEST}, alive=True)
    log = io.StringIO()
    assert transport.start(_DEST, 'deploy', log) == 0
    assert ran == [(_DEST, 'deploy', None)]
    assert 'held-out' in log.getvalue()
    assert transport.describe(_DEST, 'deploy').startswith('held session')


def test_a_held_step_that_fails_raises_its_status(monkeypatch: pytest.MonkeyPatch) -> None:
    _hold(monkeypatch, recorded={_DEST}, alive=True)
    monkeypatch.setattr(transport.sshholdrun, 'run_command', lambda *_a, **_k: ('nope', 3))
    with pytest.raises(RuntimeError, match='exited 3 running `false`: nope'):
        transport.host_runner(_DEST)('false')


def test_a_dead_holder_is_refused_by_name_never_re_authenticated(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: a recorded session whose holder is silent neither runs nor falls back to ssh."""
    ran = _hold(monkeypatch, recorded={_DEST}, alive=False)
    for step in (lambda: transport.grant_runner(_GRANT), lambda: transport.start(_DEST, 'x', io.StringIO())):
        with pytest.raises(transport.HoldRefused, match=r'does not answer.*sshhold open alice@login01\.example'):
            step()
    assert ran == []


def test_no_held_session_is_key_only_ssh(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: with no session recorded nothing goes through the holder."""
    ran = _hold(monkeypatch, recorded=set(), alive=True)
    opened: list[str] = []

    def ssh(dest: str, _timeout: float, **_kw: object) -> Runner:
        return lambda _command, _stdin=None: opened.append(dest) or 'ssh-out'

    monkeypatch.setattr(transport, 'ssh_runner', ssh)
    started: list[list[str]] = []
    monkeypatch.setattr(transport.remote, 'detached', lambda argv, _log: started.append(list(argv)))
    assert transport.grant_runner(_GRANT)('hostname') == 'ssh-out'
    del opened[:]
    transport.start(_DEST, 'deploy', io.StringIO())
    assert opened == ['alice@login01.example'], 'the path is proven before the deploy starts'
    assert started[0][:3] == ['ssh', '-o', 'BatchMode=yes']
    assert started[0][-4] == _DEST  # then the command's three elements (remote.login_argv)
    assert ran == []


def _ssh_failing(monkeypatch: pytest.MonkeyPatch, said: str) -> None:
    def failing(_dest: str, _timeout: float, **_kw: object) -> Runner:
        def run(_command: str, _stdin: str | None = None) -> str:
            raise RuntimeError(said)

        return run

    monkeypatch.setattr(transport, 'ssh_runner', failing)


def test_a_second_factor_host_with_no_session_names_the_door(monkeypatch: pytest.MonkeyPatch) -> None:
    _hold(monkeypatch, recorded=set(), alive=True)
    _ssh_failing(monkeypatch, f'ssh could not reach {_DEST}: Permission denied (keyboard-interactive).')
    with pytest.raises(transport.HoldRefused) as refused:
        transport.grant_runner(_GRANT)('hostname')
    door = "open it first: python -m dev_lab.dev.sshhold open alice@login01.example --hours H (the user's code)"
    assert door in str(refused.value)


def test_any_other_ssh_failure_is_not_dressed_as_a_second_factor(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: the door is named only for the keyboard-interactive refusal."""
    _hold(monkeypatch, recorded=set(), alive=True)
    _ssh_failing(monkeypatch, 'ssh exited 1: no such file')
    with pytest.raises(RuntimeError) as failed:
        transport.host_runner(_DEST)('ls')
    assert not isinstance(failed.value, transport.HoldRefused)


def test_the_named_login_host_is_tried_first_and_a_failover_host_is_probed_briefly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Measured 2026-11-20: a credential for ``user@login02`` waited out 300 s on login01 before failing over.

    The host the dest names leads; a host failed over TO answers a :data:`transport.PROBE_S` probe first.
    PLANTED CONTROL: with no host named the declared order stands.
    """
    _hold(monkeypatch, recorded=set(), alive=True)
    opened: list[tuple[str, float, str]] = []

    def ssh(dest: str, timeout: float, **_kw: object) -> Runner:
        def run(command: str, _stdin: str | None = None) -> str:
            opened.append((dest, timeout, command))
            if dest == 'alice@login02.example':
                said = 'down'
                raise transport.Unreachable(said)
            return 'out'

        return run

    monkeypatch.setattr(transport, 'ssh_runner', ssh)
    assert transport.ordered_targets(_GRANT, 'alice@login02') == ('alice@login02.example', 'alice@login01.example')
    assert transport.ordered_targets(_GRANT) == _GRANT.targets
    assert transport.grant_runner(_GRANT, first='alice@login02')('hostname') == 'out'
    assert opened == [
        ('alice@login02.example', transport.PROBE_S, 'true'),  # the lead is probed too (#1605)
        ('alice@login01.example', transport.PROBE_S, 'true'),
        ('alice@login01.example', 300.0, 'hostname'),
    ]
    assert transport.PROBE_S < 60


def test_an_undeclared_reach_is_refused_before_any_ssh_or_held_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED CONTROL: the same steps with ``direct`` declared go through; undeclared, none opens anything."""
    ran = _hold(monkeypatch, recorded={_DEST}, alive=True)
    clusters = {'clusters': {'ada': {'hosts': list(_GRANT.hosts)}}}
    steps = (
        lambda: transport.grant_runner(_GRANT),
        lambda: transport.host_runner(_DEST),
        lambda: transport.start(_DEST, 'x', io.StringIO()),
    )
    monkeypatch.setattr(reach, 'section', lambda _name: clusters)
    for step in steps:
        with pytest.raises(reach.ReachRefused, match=r'declares no reach.*\[dev\] hpc_reach'):
            step()
    assert ran == []
    monkeypatch.setattr(reach, 'section', lambda _name: {**clusters, 'cluster_reach': {'ada': {'reach': 'direct'}}})
    for step in steps:
        step()
    assert ran == [(_DEST, 'x', None)]


_REFUSED = 'ssh could not reach alice@login01.example: Host key verification failed.'


def test_an_undeclared_host_key_refusal_names_the_declaration_door(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-01 (a consumer's look on a verification account): ``Host key verification failed`` came back bare.

    The host declares no key in the family's ``[ssh.host_keys]`` and this machine's known_hosts does not hold it:
    the refusal names SSH-HOST-KEY-DECLARED and the door -- declare the key from a trusted source -- never a keyscan.
    """
    _hold(monkeypatch, recorded=set(), alive=True)
    monkeypatch.setattr(transport.remote, 'section', lambda _name: {'host_keys': {}})
    _ssh_failing(monkeypatch, _REFUSED)
    with pytest.raises(RuntimeError) as refused:
        transport.host_runner(_DEST)('ls', None)
    said = str(refused.value)
    assert 'SSH-HOST-KEY-DECLARED: the ssh host key of login01.example is not declared' in said
    assert 'hosts-config family.toml [ssh.host_keys] "login01.example"' in said
    assert 'never an ssh-keyscan' in said
    assert 'Host key verification failed' in said, "ssh's own words stay"


def test_a_declared_host_key_is_what_hpcaccount_ssh_checks_strictly(monkeypatch: pytest.MonkeyPatch) -> None:
    """The declared key reaches the read's ssh: a known_hosts holding it alone, strict checking, never learned."""
    _hold(monkeypatch, recorded=set(), alive=True)
    key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIWGN2iBACy2Dt0tstvMy8IYVhb/ogMXVhnXFRdTiC8S'
    monkeypatch.setattr(transport.remote, 'section', lambda _name: {'host_keys': {'login01.example': key}})
    gates: list[list[str]] = []

    def ssh(_dest: str, _timeout: float, *, gate: Gate) -> Runner:
        gates.append(gate.options())
        return lambda _command, _stdin=None: 'ok'

    monkeypatch.setattr(transport, 'ssh_runner', ssh)
    assert transport.host_runner(_DEST)('ls', None) == 'ok'
    options = gates[0]
    assert 'StrictHostKeyChecking=yes' in options
    known = next(o for o in options if o.startswith('UserKnownHostsFile='))
    held = Path(known.split('=', 1)[1]).read_text(encoding='utf-8')
    assert held == f'login01.example {key}\n'


def test_planted_control_a_declared_key_that_mismatches_says_it_is_not_the_declared_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold(monkeypatch, recorded=set(), alive=True)
    key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIWGN2iBACy2Dt0tstvMy8IYVhb/ogMXVhnXFRdTiC8S'
    monkeypatch.setattr(transport.remote, 'section', lambda _name: {'host_keys': {'login01.example': key}})
    _ssh_failing(monkeypatch, _REFUSED)
    with pytest.raises(RuntimeError, match='presented a host key that is not the declared one'):
        transport.host_runner(_DEST)('ls', None)


def test_start_refuses_at_once_when_no_warm_hold_and_the_host_asks_a_second_factor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Measured 2026-12-06: deploy-fleet printed nothing and hung 50 min; nothing may start on an unproven path."""
    _hold(monkeypatch, recorded=set(), alive=True)
    monkeypatch.setattr(transport, 'require', lambda _dest: None)
    _ssh_failing(monkeypatch, f'ssh could not reach {_DEST}: Permission denied (keyboard-interactive).')
    monkeypatch.setattr(transport.remote, 'detached', lambda *_a: pytest.fail('the deploy started unproven'))
    with pytest.raises(transport.HoldRefused) as refused:
        transport.start(_DEST, 'deploy', io.StringIO())
    said = str(refused.value)
    assert said.startswith(f'no warm SSH hold for {_DEST}')
    assert f'python -m dev_lab.dev.sshhold open {_DEST} --hours H' in said


def test_start_names_a_silent_probe_as_an_overrun_never_waits_on_it(monkeypatch: pytest.MonkeyPatch) -> None:
    _hold(monkeypatch, recorded=set(), alive=True)
    monkeypatch.setattr(transport, 'require', lambda _dest: None)

    def silent(_dest: str, _timeout: float, **_k: object) -> Runner:
        def run(_command: str, _stdin: str | None = None) -> str:
            cmd = 'ssh'
            raise transport.subprocess.TimeoutExpired(cmd, 1)

        return run

    monkeypatch.setattr(transport, 'ssh_runner', silent)
    monkeypatch.setattr(transport.remote, 'detached', lambda *_a: pytest.fail('the deploy started unproven'))
    with pytest.raises(RuntimeError, match=rf'{_DEST} did not answer a BatchMode probe within \d+ s'):
        transport.start(_DEST, 'deploy', io.StringIO())

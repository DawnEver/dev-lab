"""THE ONE TRANSPORT every hpcaccount remote step takes, chosen per dest: the HELD session, else key-only ssh.

A login host that asks a second factor (key + keyboard-interactive TOTP) can never be reached by
``ssh -o BatchMode=yes``; the user's code opens a held session for it instead
(``python -m dev_lab.dev.sshhold open <dest> --hours H``, :mod:`dev_lab.dev.sshhold`). So for each ``user@host``:

* a session recorded for *dest* whose holder answers a ping -> every command rides it
  (:func:`dev_lab.dev.sshholdrun.run_command`, audited by sshhold as every ``run`` is);
* a session recorded but its holder silent -> REFUSED by name (:class:`HoldRefused`), never a silent re-auth and
  never a fall back to ssh;
* no session recorded -> the existing key-only ssh (:func:`lab_commons.hpc.cluster.ssh_runner`,
  :func:`dev_lab.dev.remote.detached`); a host that answers ``Permission denied (keyboard-interactive)`` there is
  refused naming the door: open the held session first.

BEFORE ANY OF IT, this machine's declared reach of the cluster (:func:`lab_commons.hpc.reach.require`): a cluster
this machine declares no ``[dev] hpc_reach`` for is refused, no ssh attempted -- a held session included.

:func:`grant_runner` / :func:`host_runner` are the reads (a :data:`Runner`), :func:`start` is the deploy-fleet launch.
"""

from __future__ import annotations

import contextlib
import shlex
import subprocess
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, Any, Final, Protocol, runtime_checkable

from lab_commons.hpc.cluster import CONNECT_TIMEOUT, Runner, Unreachable, failover_runner, ssh_runner
from lab_commons.hpc.grants import Grant
from lab_commons.hpc.sshgate import Gate

from dev_lab.dev import remote, sshholdrun, sshholdstate, sshholdwire
from dev_lab.dev.sshholdwire import HoldRefused

__all__ = [
    'DEPLOY_S', 'PROBE_S', 'TAIL', 'HoldRefused', 'Started', 'describe', 'door', 'grant_runner', 'held', 'host_runner',
    'live_host', 'ordered_targets', 'outcomes', 'proven', 'start',
]  # fmt: skip

#: How long one deploy may take on a held session (it runs in the foreground there: the holder owns the stream).
DEPLOY_S: Final = 3600.0
#: What ssh says when a host wanted a second factor that BatchMode cannot type.
_SECOND_FACTOR: Final = 'keyboard-interactive'
_TIMEOUT: Final = 300.0
#: How long a failover host may take to answer ``true`` before it is skipped: ssh's connect bound plus a login shell.
PROBE_S: Final = CONNECT_TIMEOUT + 15.0


def require(dest: str) -> None:
    """Refuse *dest* when it is a declared cluster's login host and this machine declares no reach of it."""
    from lab_commons.hpc.reach import require as declared  # noqa: PLC0415 -- every kit import must not need it yet

    declared(dest)


def door(dest: str) -> str:
    """The door a second-factor host needs before any step can reach it."""
    return f"open it first: python -m dev_lab.dev.sshhold open {dest} --hours H (the user's code)"


def held(dest: str) -> bool:
    """Whether *dest* has a LIVE held session; a recorded one whose holder is silent is refused by name."""
    session = sshholdstate.read_session(dest)
    if session is None:
        return False
    if not sshholdwire.ping(session):
        msg = f'the held session of {dest} is recorded but its holder does not answer, never re-authenticated: '
        msg += door(dest)
        raise HoldRefused(msg)
    return True


def _held_runner(dest: str, timeout: float) -> Runner:
    def run(command: str, stdin: str | None = None) -> str:
        data = None if stdin is None else stdin.encode('utf-8')
        output, status = sshholdrun.run_command(dest, command, timeout, stdin=data)
        if status:
            said = output.strip() or '(no output)'
            msg = f'{dest} (held session) exited {status} running `{command}`: {said}'  # the token is never argv
            raise RuntimeError(msg)
        return output

    return run


class _KeyedGate(Gate):
    """The host's shared-connection gate, plus its DECLARED host key checked strictly (SSH-HOST-KEY-DECLARED).

    2026-12-01: hpcaccount's ssh read only this machine's known_hosts, so a host declared in the family's
    ``[ssh.host_keys]`` was never checked against that key (:func:`dev_lab.dev.remote.host_key_options`).
    """

    def options(self) -> list[str]:
        """The gate's options and the declared host key's (none for an undeclared host: ssh's default stands)."""
        return [*super().options(), *remote.host_key_options(self.host)]


def _ssh(dest: str, timeout: float) -> Runner:
    """Key-only ssh to *dest*; a second-factor refusal names the held-session door instead of the bare ssh error."""
    plain = ssh_runner(dest, timeout, gate=_KeyedGate(dest))

    def run(command: str, stdin: str | None = None) -> str:
        try:
            return plain(command, stdin)
        except RuntimeError as refused:
            if _SECOND_FACTOR in str(refused):
                msg = f'{dest} asks a second factor and no session is held: ' + door(dest)
                raise HoldRefused(msg) from refused
            if (said := remote.named(dest, str(refused))) != str(refused):
                raise RuntimeError(said) from refused
            raise

    return run


def host_runner(dest: str, timeout: float = _TIMEOUT) -> Runner:
    """A runner pinned to *dest* (``user@host``): its held session when live, else key-only ssh."""
    require(dest)
    return _held_runner(dest, timeout) if held(dest) else _ssh(dest, timeout)


def ordered_targets(grant: Grant, first: str = '') -> tuple[str, ...]:
    """*grant*'s ssh targets, the one *first* (``user@host``, host in full or by its first DNS label) names leading.

    Measured 2026-11-20: a credential for ``user@hpclogin02`` probed hpclogin01 first and waited out a 300 s
    timeout there before failing over; the host the caller named is the one it means.
    """
    host = first.partition('@')[2]
    named = [t for t in grant.targets if host and host in {t.partition('@')[2], t.partition('@')[2].split('.', 1)[0]}]
    return (*named, *(t for t in grant.targets if t not in named))


def _probed(dest: str, runner: Runner) -> Runner:
    """*runner*, used once *dest* answers ``true`` within :data:`PROBE_S`; a silent host is :class:`Unreachable`."""
    answered: list[bool] = []

    def run(command: str, stdin: str | None = None) -> str:
        if not answered:
            try:
                _ssh(dest, PROBE_S)('true', None)
            except subprocess.TimeoutExpired as silent:
                msg = f'{dest} did not answer a probe within {PROBE_S:.0f} s'
                raise Unreachable(msg) from silent
            answered.append(True)
        return runner(command, stdin)

    return run


def grant_runner(grant: Grant, timeout: float = _TIMEOUT, *, first: str = '') -> Runner:
    """The grant's login hosts, *first* leading: the first with a live held session, else key-only ssh in order.

    Every host, the lead included, is probed first with a short bound (:data:`PROBE_S`), so a silent one (hpclogin01,
    2026-12-05: it authenticates and never answers) costs seconds, never the full *timeout*.
    """
    order = ordered_targets(grant, first)
    for dest in order:
        require(dest)
    for dest in order:
        if held(dest):
            return _held_runner(dest, timeout)
    return failover_runner([(d, _probed(d, _ssh(d, timeout))) for d in order])


def live_host(grant: Grant, *, answers: Callable[[str], bool] | None = None) -> str:
    """The first of *grant*'s login hosts (declared order) that answers ``echo ok`` within :data:`PROBE_S`.

    One declaration covers every login node of the cluster (user 2026-12-05): no account names a node, the probe
    picks the live one at use time. A node that authenticates but never answers (hpclogin01, 2026-12-05) is dead.
    Both alive: the first declared wins, so the choice is deterministic. None answering raises naming each.
    """
    ask = answers or _answers
    tried = []
    for dest in ordered_targets(grant):
        require(dest)
        if ask(dest):
            return dest.partition('@')[2]
        tried.append(dest)
    msg = f'no login host of {grant.user} answered `echo ok` within {PROBE_S:.0f} s: {", ".join(tried)}'
    raise Unreachable(msg)


def _answers(dest: str) -> bool:
    """Whether *dest* answers ``echo ok`` within :data:`PROBE_S` (a held session counts when its holder answers)."""
    try:
        run = _held_runner(dest, PROBE_S) if held(dest) else _ssh(dest, PROBE_S)
        return run('echo ok', None).strip() == 'ok'
    except HoldRefused:
        raise  # a held session gone silent is refused by its door, never skipped as a dead node
    except subprocess.TimeoutExpired, Unreachable, RuntimeError, OSError:
        return False


def describe(dest: str, command: str) -> str:
    """How :func:`start` reaches *dest*, as one line a person can read."""
    session = sshholdstate.read_session(dest)
    if session is not None:
        return f'held session {dest}: {command}'
    argv = remote.ssh_argv(dest, command, batch=True)  # it ends in the command base64-encoded: show it read
    return f'{shlex.join(argv[: argv.index(dest) + 1])} <login shell runs> {shlex.quote(command)} (sent base64-encoded)'


class Started(Protocol):
    """A verb :func:`start` left running: ``poll()`` is its exit status once it ended, else ``None``."""

    def poll(self) -> int | None:
        """The exit status once ended, else ``None``."""
        ...


def start(dest: str, command: str, log: IO[Any]) -> int | Started:
    """Run *command* on *dest*, everything it prints into *log*; its exit status, or the process still running.

    A live held session runs it in the foreground through the holder (bounded by :data:`DEPLOY_S`), its output and
    status written to *log*; otherwise one detached key-only ssh (:func:`dev_lab.dev.remote.detached`), whose
    outcome :func:`outcomes` waits for.
    """
    require(dest)
    if held(dest):
        output, status = sshholdrun.run_command(dest, command, DEPLOY_S)
        log.write(f'{output}\n[held session {dest}] exit {status}\n')
        return status
    proven(dest)
    argv, sent = remote.launch_argv(dest, command, batch=True)  # a line too long for argv rides stdin
    return remote.detached(argv, log) if sent is None else remote.detached(argv, log, stdin=sent)


def proven(dest: str) -> None:
    """Prove *dest* answers a BatchMode ``true`` within :data:`PROBE_S` before anything starts there; else refuse.

    Measured 2026-12-06: ``deploy-fleet`` printed nothing and hung until its caller's 50 min timeout -- a remote
    step started on a path never proven. A second-factor host with no warm hold refuses naming the sshhold door; a
    silent one names its overrun. Never a prompt, never a wait past the bound.
    """
    try:
        _ssh(dest, PROBE_S)('true', None)
    except HoldRefused as wants_code:
        msg = f'no warm SSH hold for {dest} (it asks a second factor BatchMode cannot type): ' + door(dest)
        raise HoldRefused(msg) from wants_code
    except subprocess.TimeoutExpired as silent:
        msg = f'{dest} did not answer a BatchMode probe within {PROBE_S:.0f} s, so nothing was started there'
        raise Unreachable(msg) from silent


#: The lines of an account's log said with its outcome: the remote's last words, where a failure names itself.
TAIL: Final = 20


def outcomes(
    started: Sequence[tuple[str, Path, int | Started]],
    say: Callable[[str], None],
    *,
    kind: str,
    wait_s: float = DEPLOY_S,
    nap: Callable[[float], None] = time.sleep,
) -> int:
    """Say each account's outcome as it ends, with this run's last :data:`TAIL` log lines; the count not exiting 0.

    ``<user>: exit N`` is said and appended to that account's log.

    Measured 2026-11-27: ``deploy-fleet`` exited 0 with every log holding only its "started" line, so a remote that
    crashed was never said (EVERY-WALL-TEACHES). No barrier: an account is reported when IT ends, never after the
    slowest. One still running after *wait_s* is reported unfinished and counts as not 0: its log keeps filling.
    While it runs, each new ``[deploy]`` progress line its remote writes (a Slurm queue state, a lock wait, a reap)
    is said as it lands -- 2026-12-06: a kit job PENDING in Slurm left the deploy silent for its whole wait.
    """
    pending, failed, waited = list(started), 0, 0.0
    seen: dict[Path, int] = {}
    while pending:
        for item in list(pending):
            user, log, handle = item
            refusal = _progress(log, seen, say)
            status = handle if isinstance(handle, int) else handle.poll()
            if status is None and refusal:
                pending.remove(item)
                failed += 1
                _ended(handle)
                _said(user, log, f'refused -- {refusal.removeprefix(REFUSED).strip()}', say, kind)
            elif status is not None:
                pending.remove(item)
                failed += status != 0
                _said(user, log, f'exit {status}', say, kind)
        if pending and waited >= wait_s:
            for user, log, _ in pending:
                _said(user, log, f'still running after {wait_s:.0f} s; its log keeps filling', say, kind)
            return failed + len(pending)
        if pending:
            nap(1.0)
            waited += 1.0
    return failed


#: The line a remote guard refuses with before it exits (:func:`~dev_lab.dev.hpcaccount.cimark.paused_guard`): the
#: account has answered, whether or not its ssh has ended yet.
REFUSED: Final = 'refused: '


@runtime_checkable
class _Killable(Protocol):
    def kill(self) -> None: ...


def _ended(handle: object) -> None:
    """End the ssh of an account whose remote already refused: nothing more comes from it."""
    if isinstance(handle, _Killable):
        with contextlib.suppress(OSError):
            handle.kill()


def _progress(log: Path, seen: dict[Path, int], say: Callable[[str], None]) -> str:
    """The ``[deploy]`` lines *log* gained since *seen* last read, said (complete lines); a refusal line, else ''.

    dev-lab #1805: a CI-PAUSED account's guard refused within seconds, but its ssh stayed open and the fleet waited
    out its whole window saying nothing. The refusal line in the log IS the account's answer.
    """
    if not log.is_file():
        return ''
    with log.open('rb') as read:
        read.seek(seen.get(log, 0))
        data = read.read()
    complete = data[: data.rfind(b'\n') + 1]
    seen[log] = seen.get(log, 0) + len(complete)
    refusal = ''
    for line in complete.decode('utf-8', errors='replace').splitlines():
        if line.startswith('[deploy] '):
            say(f'  {line}')
        elif line.startswith(REFUSED) and not refusal:
            refusal = line
    return refusal


def _said(user: str, log: Path, outcome: str, say: Callable[[str], None], kind: str) -> None:
    lines = log.read_text(encoding='utf-8', errors='replace').splitlines() if log.is_file() else []
    # one day's runs share the log: an earlier run's failure read as this one's (measured 2026-12-22)
    began = max((at for at, line in enumerate(lines) if line.startswith(f'[{kind}] {user} (')), default=0)
    tail = lines[began:][-TAIL:]
    say(f'{user}: {outcome}')
    for line in tail:
        say(f'  {line}')
    with log.open('a', encoding='utf-8') as out:
        out.write(f'[{kind}] {user}: {outcome}\n')

"""SSHHOLD: authenticate to a key + TOTP host ONCE per work session; every later command rides that connection.

User ruling 2026-11-09. Windows OpenSSH has no ControlMaster (measured: "Failed to connect to new control
master") and WSL was ruled out, so the session is a DETACHED holder process (:mod:`dev_lab.dev._sshholder`)
owning ONE ``ssh -T <dest> bash --noprofile --norc -s``. It listens on 127.0.0.1 behind a random token; this
module is the client and the CLI::

    python -m dev_lab.dev.sshhold open <dest> --hours H [--code-from FILE]   # READY, then the code in FILE
    python -m dev_lab.dev.sshhold open --hours H --plan <plan.json> --digest <D> [--steps S] [--code-from FILE]
    python -m dev_lab.dev.sshhold open <dest> --hours H --jump <bastion> [...]   # through a ProxyJump
    python -m dev_lab.dev.sshhold run <dest> -- <command...>            # exits with the remote status
    python -m dev_lab.dev.sshhold credential <dest> --url <https url> --login <login>   # token on stdin
    python -m dev_lab.dev.sshhold close <dest>
    python -m dev_lab.dev.sshhold status

* The keyboard-interactive answer is the user's single-use code from THIS conversation
  (CONSENT-CODE-FROM-THE-USER). It reaches the holder on a pipe and the ssh child through ``SSH_ASKPASS``;
  never argv, disk or a log. An empty code is allowed (a host's trusted window accepts an empty answer).
* WARM BEFORE THE CODE, the only path (``--code-from FILE``, default :func:`~dev_lab.ops.consent.client.code_file`
  ``("sshhold")``; ``--code`` was removed 2026-12-08 after codes given in advance kept expiring; incident
  2026-12-05: a 30 s TOTP code reached pam stale behind a
  93 s import): the holder imports and prepares everything, then says it is warm; only then does the door say
  READY and wait for the code in FILE (:func:`dev_lab.ops.consent.client.await_code`), and ssh spawns the moment
  it lands. A keyboard-interactive denial names its likely causes in order, with the code-to-ssh seconds measured.
* ONE CODE, ONE PLAN (``--plan``): :mod:`dev_lab.dev.sshholdplan` -- the code first opens
  every plan host not already held, then buys the plan's credentials. Before the code is read the door runs the
  plan's preflight ITSELF (the steps file its last green preflight recorded, or ``--steps``); not green now
  refuses ``no code used``.
* THE KEY IS PROVEN FIRST, with no code (:mod:`dev_lab.dev.sshholdprobe`; alone: ``sshhold probe <dest>``): unless
  ssh says ``publickey`` partial success for the host, the open is refused before the code is read, naming the
  identity ssh offered and where the account's keys are registered (Cirrus: SAFE).
* The ssh run is PATH's (:func:`dev_lab.dev.sshholdwire.resolved`) -- the one the user's shell runs, never the
  System32 copy CreateProcess finds first on Windows.
* ``--jump <bastion>``: a host reachable only through a bastion. ssh asks each hop's keyboard-interactive
  prompt through the same ``SSH_ASKPASS``, so ONE code answers both -- valid only where the hops share one TOTP
  secret (each pam_oath records the step it accepted, so the code is spent once per host, never twice on one).
  A host's route is DECLARED in the machine file -- ``[ssh] jump = {"<dest>" = "<bastion>"}`` (:func:`route`) -- so a
  plan whose hosts route differently (one direct, one through a bastion) opens each on its own; ``--jump`` names the
  bastion of every host the table does not.
* ``--hours`` above the ceiling (``[ssh.hold] ceiling`` in the machine file, a duration such as ``"24 h"``, default
  :data:`DEFAULT_MAX_HOURS`) is REFUSED, never clamped. A quiet session lives to that ceiling (keepalives hold the
  connection, :func:`dev_lab.dev._sshholder.ssh_argv`); it ends early on idle only when the machine file names
  ``[ssh.hold] idle`` (a duration, ``"30 min"``) -- a 30 min default ended a 4 h session, measured 2026-11-10.
  The unit-suffixed ``max_hours`` / ``idle_minutes`` are refused with the line that replaces them (2026-11-25).
* A dropped connection is said by name and the user re-opens: never a silent re-authentication.
* Every open/run/credential/close appends one JSONL line to :func:`audit_path` -- a ``run`` records its command
  VERBATIM, so A SECRET NEVER GOES THROUGH ``run``. A forge token goes through ``credential`` alone: read from
  stdin, sent as heredoc data to the remote ``git credential approve``, audited as host, login and a sha256
  prefix -- never in an argv, the audit or the state file.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.config import section
from lab_commons.log import emit
from lab_commons.quantity import QuantityRefused, parse, refuse_renamed

from dev_lab.dev import msyspath, remote, sshholdplan, sshholdprobe
from dev_lab.dev.devschema import RENAMED
from dev_lab.dev.sshholdrun import DEFAULT_TIMEOUT_S, run_command, store_credential
from dev_lab.dev.sshholdstate import audit, forget, read_session, state_dir, state_path
from dev_lab.dev.sshholdwire import HoldRefused, PendingCode, held, live, ping, request
from dev_lab.ops.consent.client import await_code, code_file, given_code
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.relay import relay_dir

#: A remote refusal of the privilege itself: sudo's (no row matched) and polkit's (``systemctl`` without sudo).
_SUDO_REFUSED: Final = re.compile(r'(?i)sudo: a password is required|interactive authentication required')

__all__ = [
    'DEFAULT_MAX_HOURS',
    'ceiling',
    'check_hours',
    'close_session',
    'denial_causes',
    'idle_s',
    'main',
    'open_session',
    'route',
    'session_over',
    'status_lines',
]

#: The ceiling on ``--hours`` when the machine file names none (user ruling 2026-11-09: 4 h).
DEFAULT_MAX_HOURS: Final = 4.0
_OPEN_WAIT_S: Final = 120.0


def _table(table: dict[str, Any] | None) -> dict[str, Any]:
    if table is None:
        held_table = section('ssh').get('hold', {})
        table = held_table if isinstance(held_table, dict) else {}
    try:
        refuse_renamed('[ssh.hold]', table, RENAMED['ssh.hold'])
    except QuantityRefused as retired:
        raise HoldRefused(str(retired)) from retired
    return table


def _duration(table: dict[str, Any], key: str) -> float | None:
    """``[ssh.hold] <key>`` in seconds, ``None`` when undeclared; a value that is not a duration is refused."""
    if key not in table:
        return None
    try:
        return parse(f'[ssh.hold] {key}', table[key], 'duration', positive=True)
    except QuantityRefused as bad:
        raise HoldRefused(str(bad)) from bad


def route(dest: str, jump: str | None = None, table: dict[str, Any] | None = None) -> tuple[str, ...]:
    """The ssh words opening *dest*: through its declared bastion (``[ssh] jump``, *table* overrides), else *jump*.

    A *dest* whose host key is declared (``[ssh] host_keys``) is checked strictly against that key alone, through
    the one resolver (:func:`dev_lab.dev.remote.host_key_options`); a placeholder is refused BEFORE the code is read.
    """
    ssh = section('ssh') if table is None else table
    declared, keys = ssh.get('jump', {}), ssh.get('host_keys', {})
    bastion = (declared.get(dest) if isinstance(declared, dict) else None) or jump
    try:
        checked = remote.host_key_options(dest, keys if isinstance(keys, dict) else {})
    except remote.HostKeyUndeclared as undeclared:
        raise HoldRefused(str(undeclared)) from undeclared
    return ('ssh', *(('-J', bastion) if bastion else ()), *checked)


def ceiling(table: dict[str, Any] | None = None) -> float:
    """``[ssh.hold] ceiling`` in hours from the machine file (*table* overrides it), else :data:`DEFAULT_MAX_HOURS`."""
    seconds = _duration(_table(table), 'ceiling')
    return DEFAULT_MAX_HOURS if seconds is None else seconds / 3600


def idle_s(table: dict[str, Any] | None = None) -> float | None:
    """``[ssh.hold] idle`` in seconds, else ``None``: no idle limit, the session lives to its ceiling."""
    return _duration(_table(table), 'idle')


def session_over(*, now: float, expires: float, quiet_s: float, idle: float | None) -> bool:
    """Whether a session ends: its ceiling *expires* reached, or *quiet_s* past a configured *idle* limit."""
    return now >= expires or (idle is not None and quiet_s >= idle)


def check_hours(hours: float, limit: float) -> None:
    """Refuse *hours* outside ``(0, limit]``; never clamp it."""
    if not 0 < hours <= limit:
        msg = (
            f'--hours {hours:g} is outside (0, {limit:g}]: the ceiling is [ssh.hold] ceiling in the machine '
            'file; ask for a shorter session, or the user raises the ceiling'
        )
        raise HoldRefused(msg)


def _word(child: subprocess.Popen[bytes], wait_s: float) -> dict[str, Any]:
    """The holder's next JSON word on its stdout, or an error word when it ends or stays silent *wait_s*."""
    said: list[bytes] = []
    reader = threading.Thread(target=lambda: said.append(child.stdout.readline()), daemon=True)
    reader.start()
    reader.join(wait_s)
    if reader.is_alive():
        child.kill()
        return {'error': f'the holder said nothing within {wait_s:.0f} s'}
    return json.loads(said[0]) if said and said[0] else {'error': 'the holder ended without a word'}


def denial_causes(why: str, code_s: float | None) -> str:
    """*why* with the likely causes of a keyboard-interactive denial, in order; any other *why* unchanged.

    *code_s* is the measured seconds from the code given to ssh spawned (incident 2026-12-05: a holder that imported
    after the code was read sent it stale, and the refusal said only "Permission denied").
    """
    if 'keyboard-interactive' not in why:
        return why
    age = 'unmeasured' if code_s is None else f'{code_s:.1f} s'
    return (
        f'{why} -- likely causes, in order: (1) the code expired in its 30 s TOTP window: it reached ssh {age} after '
        'it was given -- open again and ask the user only once it says READY; (2) a wrong '
        "authenticator entry: the code is not this host's account (check the entry's name), so a fresh code from the "
        'same entry fails again'
    )


def open_session(dest: str, hours: float, code: str | PendingCode, *, ssh: tuple[str, ...] = ('ssh',)) -> str:
    """Start and WARM the holder for *dest*, then answer the prompt with *code*; return once it authenticated.

    The holder imports and prepares everything before it asks for the code (``{"warm": true}``); only then is a
    :class:`PendingCode` read -- with ``--code-from`` the user is asked at that moment -- and sent.
    """
    check_hours(hours, ceiling())
    if held(dest):  # a dead hold's record is removed here, so the open below is clean
        msg = f'{dest} already has a held session; close it first'
        raise HoldRefused(msg)
    pending = code if isinstance(code, PendingCode) else PendingCode.given(code)
    argv = [sys.executable, '-m', 'dev_lab.dev._sshholder', dest, '--hours', str(hours), '--ssh', json.dumps(ssh)]
    pipes: dict[str, Any] = {'stdin': subprocess.PIPE, 'stdout': subprocess.PIPE, 'stderr': subprocess.DEVNULL}
    # outlive: a held session outlives its opener -- its own session (POSIX), out of the door's kill job (Windows)
    if sys.platform != 'win32':
        child = _door.popen(argv, outlive=True, **pipes)
    else:
        child = _door.popen(argv, outlive=True, creationflags=0x08000000 | 0x00000200, **pipes)  # no window, own group
    started = time.monotonic()
    if 'error' in (warm := _word(child, _OPEN_WAIT_S)):  # no code read yet: nothing is spent
        msg = remote.named(dest, f'{dest}: the holder did not warm, no code sent: {warm["error"]}')
        raise HoldRefused(msg)
    try:
        answer = pending.get()
    except BaseException:
        child.kill()
        raise
    sent = time.monotonic()
    child.stdin.write(answer.encode('utf-8') + b'\n')
    child.stdin.close()
    word = _word(child, _OPEN_WAIT_S)
    spawn_s = word.get('code_to_spawn_s')
    code_s = None if pending.received is None or spawn_s is None else sent - pending.received + float(spawn_s)
    if 'error' in word:
        msg = remote.named(dest, f'{dest} did not authenticate: {denial_causes(word["error"], code_s)}')
        raise HoldRefused(msg)
    audit('open', dest, command=f'--hours {hours:g}', status=0, duration_s=time.monotonic() - started)
    timing = '' if code_s is None else f'; code given to ssh spawn {code_s:.1f} s'
    return f'{dest}: session open for {hours:g} h (holder pid {word["pid"]}{timing})'


def close_session(dest: str) -> str:
    """End *dest*'s session; its state file goes either way."""
    session = live(dest)
    started = time.monotonic()
    with contextlib.suppress(OSError):  # already dead: the file still goes
        request(session, {'verb': 'close'}, 60)
    for _ in range(50):  # the holder removes its own file on the way out
        if not state_path(dest).exists():
            break
        time.sleep(0.1)
    forget(dest)
    audit('close', dest, status=0, duration_s=time.monotonic() - started)
    return f'{dest}: session closed'


def status_lines() -> list[str]:
    """One line per recorded session: its time left, or ``dead`` (and its state file removed)."""
    lines = []
    for path in sorted(state_dir().glob('*.json')) if state_dir().is_dir() else ():
        dest = json.loads(path.read_text(encoding='utf-8')).get('dest', path.stem)
        session = read_session(dest)
        if session is None or not ping(session):
            forget(dest)
            lines.append(f'{dest}: dead (holder gone); state removed')
            continue
        left = max(0.0, session.expires - time.time()) / 60
        lines.append(f'{dest}: {left:.0f} min left (pid {session.pid})')
    return lines or ['no held sessions']


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.sshhold', description=__doc__.split('\n')[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    opening = verbs.add_parser('open', help='authenticate once and hold the connection', allow_abbrev=False)
    opening.add_argument('dest', nargs='?', help='the host to open; omitted with --plan, which names its hosts')
    opening.add_argument('--hours', type=float, required=True)
    opening.add_argument(
        '--code-from', type=Path, metavar='FILE', default=None, help='wait for the code in FILE (default: '
        f'{code_file("sshhold")}), asked of the user only after READY (the holder warm), so a 30 s TOTP code is never '
        'dead on arrival; the file is removed once read'
    )  # fmt: skip
    opening.add_argument(
        '--plan', type=Path, help='a plan the same code consents to (python -m dev_lab.ops.consent plan)'
    )
    opening.add_argument('--digest', default='', help="the plan's digest, as shown to the user")
    opening.add_argument(
        '--steps', type=Path, help="the plan's steps file, preflighted here before the code is used (default: the "
        'one its last green preflight recorded)'
    )  # fmt: skip
    opening.add_argument(
        '--jump', help='a bastion (ssh -J) for every host [ssh] jump does not route; the one code answers both'
    )
    proving = verbs.add_parser('probe', help='prove publickey partial success with no code (what open does first)')
    proving.add_argument('dest')
    proving.add_argument('--jump', help='a bastion (ssh -J) when [ssh] jump does not route the host')
    running = verbs.add_parser('run', help='run one command on the held connection')
    running.add_argument('dest')
    running.add_argument('--timeout', type=float, default=DEFAULT_TIMEOUT_S)
    running.add_argument('command', nargs=argparse.REMAINDER)
    storing = verbs.add_parser('credential', help='store a forge token on the held account (token on stdin)')
    storing.add_argument('dest')
    storing.add_argument('--url', required=True, help='an https url on the forge host')
    storing.add_argument('--login', required=True, help="the token's forge login")
    verbs.add_parser('close', help='end a held session').add_argument('dest')
    verbs.add_parser('status', help='list held sessions and their time left')
    return parser


def _unopenable(dest: str | None, plan: Path | None) -> str:
    """Why ``open`` is refused before any code is read; ``''`` when it may ask for one.

    It names neither or both of a dest and a plan, or a dest naming no account (ssh would log in as THIS machine's
    user: measured 2026-11-20, a TOTP code spent on a refused key).
    """
    if (plan is None) == (dest is None):
        return 'sshhold: open names <dest> or --plan (which opens every host it names), exactly one'
    if dest is None or '@' in dest:
        return ''
    return (
        f"sshhold: refused -- {dest} names no account, so ssh would log in as THIS machine's user and spend the code "
        f'on a refused key: open <user>@{dest} (the account its [[hpc.grant]] or host file declares)'
    )


def _pending(args: argparse.Namespace) -> PendingCode:
    """The code as the opener will read it: from ``--code-from`` (default :func:`code_file`) once a holder is warm.

    The only path (2026-12-08: a code given in advance reached ssh past its 30 s step, again and again).
    """
    path = args.code_from or code_file('sshhold')
    about = f'sshhold open {args.dest or args.plan}'
    return PendingCode(lambda: given_code(await_code(path, who='sshhold', relay=relay_dir(), about=about)))


def _open(args: argparse.Namespace) -> int:
    """``open``: everything that can refuse does so BEFORE the code is read; then one host, or a plan's hosts."""
    jump = args.jump
    if args.plan is not None:  # the preflight (it probes the plan's hosts), before READY asks for the code
        emit(sshholdplan.offered(args.plan, args.steps))
    check_hours(args.hours, ceiling())
    if args.plan is None:
        emit(sshholdprobe.probe(args.dest, route(args.dest, jump)))  # partial success PROVEN, with no code
    code = _pending(args)
    if args.plan is None:
        emit(open_session(args.dest, args.hours, code, ssh=route(args.dest, jump)))
        return 0
    opened, lines = sshholdplan.open_planned(
        args.hours, code, args.plan, args.digest, routes=lambda dest: route(dest, jump), opener=open_session
    )
    emit('\n'.join(lines))
    return 0 if opened else 2


def _run(args: argparse.Namespace) -> int:
    """``run``: the command on the held session, its output said; a refused privilege names the allowed forms."""
    words = args.command[1:] if args.command[:1] == ['--'] else args.command
    if why := msyspath.refusal(words):
        emit(f'sshhold: {why}', err=True)
        return 2
    output, status = run_command(args.dest, ' '.join(words), args.timeout)
    if output:
        emit(output.removesuffix('\n'))  # emit ends the line itself
    if status and _SUDO_REFUSED.search(output):
        from dev_lab.ops.installunits import SUDO_DOOR  # noqa: PLC0415 -- read only on that refusal

        emit(f'sshhold: the host refused the privilege, not the session. {SUDO_DOOR}', err=True)
    return status


def main(argv: list[str] | None = None) -> int:
    """The CLI; ``run`` exits with the remote status, a refusal with 2, a lost session with 255."""
    args = _parser().parse_args(argv)
    if args.verb == 'open' and (why := _unopenable(args.dest, args.plan)):
        emit(why, err=True)
        return 2
    try:
        if args.verb == 'open':
            return _open(args)
        if args.verb == 'run':
            return _run(args)
        if args.verb == 'credential':
            emit(store_credential(args.dest, args.url, args.login, sys.stdin.readline().strip()))
        elif args.verb == 'probe':  # the open's first step alone: no code is read
            emit(sshholdprobe.probe(args.dest, route(args.dest, args.jump)))
        elif args.verb == 'close':
            emit(close_session(args.dest))
        else:
            emit('\n'.join(status_lines()))
    except (HoldRefused, ConsentRefused) as exc:  # a refused or unreadable code is named, never a traceback
        emit(f'sshhold: {exc}', err=True)
        return 255 if args.verb == 'run' and 'ssh connection ended' in str(exc) else 2
    return 0


if __name__ == '__main__':
    sys.exit(main())

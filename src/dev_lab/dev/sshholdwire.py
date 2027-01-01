"""SSHHOLD WIRE: the client's half of the holder's protocol -- one JSON request on 127.0.0.1, and the marker frame.

Split out of :mod:`dev_lab.dev.sshhold` (the session's policy and CLI); the holder (:mod:`dev_lab.dev._sshholder`)
writes :func:`frame` and reads :func:`marker`, the client sends :func:`request` behind the session's token.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import threading
import time
from collections.abc import Callable
from typing import Any, Final

from dev_lab.dev.sshholdstate import Session, forget, read_session, state_path

__all__ = [
    'MARKER_MAX',
    'HoldRefused',
    'PendingCode',
    'frame',
    'held',
    'live',
    'marker',
    'ping',
    'request',
    'resolved',
]

CONNECT_S: Final = 5.0
#: The most bytes a marker line takes: it is looked for in this much of a reply's end.
MARKER_MAX: Final = 200
#: How many 0.1 s ticks :func:`held` waits for an ending holder to remove its own state file.
_GONE_TICKS: Final = 30


class HoldRefused(RuntimeError):
    """A session verb that cannot proceed; the message says why and what to do."""


class PendingCode:
    """The user's ONE code, read once on first use and shared by every holder that asks for it.

    ``--code-from`` builds it on a read that waits for the code file (:func:`dev_lab.ops.consent.client.await_code`),
    so the first holder to be WARM asks for it and the others get the same text; a code already given is
    :meth:`given`. *received* is the monotonic time the code was given, for the code-to-ssh seconds a refusal names.
    """

    def __init__(self, read: Callable[[], str]) -> None:
        """A code not yet read: *read* fetches it on the first :meth:`get`."""
        self._read, self._lock = read, threading.Lock()
        self._text: str | None = None
        self.received: float | None = None

    @classmethod
    def given(cls, code: str, received: float | None = None) -> PendingCode:
        """A code in hand: given (or prompted) at monotonic *received*, else read now."""
        pending = cls(lambda: code)
        pending._text, pending.received = code, received
        return pending

    def get(self) -> str:
        """The code, read on the first call (stamping :attr:`received` when not given); later calls reuse it."""
        with self._lock:
            if self._text is None:
                self._text = self._read()
                self.received = time.monotonic()
            return self._text


def resolved(argv: list[str]) -> list[str]:
    """*argv* with a bare ``ssh`` resolved to PATH's absolute program: THE SSH THE USER'S SHELL RUNS.

    On Windows ``subprocess.Popen(['ssh', ...])`` searches System32 BEFORE PATH (CreateProcess's own order), so a
    bare word ran ``System32/OpenSSH`` 9.5 while the user's terminal -- whose key + code login to Cirrus succeeds --
    ran PATH's Git OpenSSH 10.6 (measured 2026-11-24; three codes refused ``Permission denied ()`` through the
    hold). The holder and its no-code probe spawn through this, so all three run one binary.

    Raises:
        HoldRefused: no ssh on PATH; no code has been read.

    """
    if argv[:1] != ['ssh']:
        return argv
    program = shutil.which('ssh')
    if program is None:
        msg = 'no ssh on PATH: install OpenSSH (Git for Windows ships one) so the hold runs the ssh a shell runs'
        raise HoldRefused(msg)
    return [program, *argv[1:]]


def frame(command: str, nonce: str) -> str:
    """*command* as the holder writes it to the remote shell: merged streams, then the marker with ``$?``.

    Its stdin is /dev/null: the held shell reads its COMMANDS from stdin, so a command that read it would swallow
    every later frame and its marker (measured 2026-11-20 on Cirrus). Data a command needs rides its own heredoc
    (:func:`dev_lab.dev.sshholdrun.stdin_script`), which the redirect does not touch.

    It runs in its own SUBSHELL: an ``export`` or ``cd`` never outlives it. Measured 2026-11-20 on Cirrus: a
    placement's verify step exported a GIT_CONFIG helper reset into the held shell, and every later command of the
    session ran with the account's store helper emptied.
    """
    return f'( {command}\n) </dev/null 2>&1; printf \'\\n__SSHHOLD_{nonce}_%s\\n\' "$?"\n'


def marker(end: bytes, nonce: str) -> tuple[int, int] | None:
    """``(where the output ends, status)`` once *end*, a reply's last bytes, closes on *nonce*'s marker line."""
    found = re.search(rb'\n__SSHHOLD_%b_(\d+)\r?\n\Z' % re.escape(nonce.encode('ascii')), end)
    return None if found is None else (found.start(), int(found.group(1)))


def request(session: Session, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    """Send *payload* with the token and read the one JSON reply; :class:`OSError` when the holder is gone."""
    with socket.create_connection(('127.0.0.1', session.port), timeout=CONNECT_S) as conn:
        conn.settimeout(timeout_s)
        conn.sendall(json.dumps({**payload, 'token': session.token}).encode('utf-8') + b'\n')
        with conn.makefile('rb') as reply:
            line = reply.readline()
    if not line:
        msg = 'the holder closed the connection without a reply'
        raise OSError(msg)
    return json.loads(line)


def live(dest: str) -> Session:
    """*dest*'s recorded session, or :class:`HoldRefused` naming the door for each host kind."""
    session = read_session(dest)
    if session is None:
        msg = (
            f'no held session for {dest}. A key-only host (Ada) needs no code and no session: use the '
            '`python -m lab_commons.hpc` doors (plan|submit|status|gather|retry|run, and '
            '`clean --root <abs> [--dry-run] --at <user@host> <name>...`). A key+TOTP host: '
            f'`python -m dev_lab.dev.sshhold open {dest} --hours N` (it says READY: only then ask for the '
            'code), the code the user gave.'
        )
        raise HoldRefused(msg)
    return session


def ping(session: Session) -> bool:
    """Whether *session*'s holder answers AND its ssh connection still runs (the holder ends itself when not)."""
    try:
        return request(session, {'verb': 'ping'}, CONNECT_S).get('ok') is True
    except OSError, ValueError:
        return False


def held(dest: str) -> bool:
    """Whether *dest* has a LIVE hold; a recorded session that is not live is removed, so the next open is clean.

    Incident 2026-11-22: a plan's open printed ``held session reused (no code sent)`` for a holder whose ssh
    connection had ended; the code went to the grants alone and nothing opened the host. The record of a dead hold
    goes here -- the holder removes its own file as it ends; a holder already gone leaves it to us.
    """
    session = read_session(dest)
    if session is None:
        return False
    if ping(session):
        return True
    for _ in range(_GONE_TICKS):
        if not state_path(dest).exists():
            break
        time.sleep(0.1)
    forget(dest)
    return False

"""The detached holder behind :mod:`dev_lab.dev.sshhold`: one ssh connection, served on 127.0.0.1 by token.

Started by ``sshhold open``. It WARMS FIRST -- every import, the askpass helper, the ssh argv and environment --
and says ``{"warm": true}`` on stdout; only then does it read the code on its stdin (incident 2026-12-05: the holder
imported after the code was read, and a 30 s TOTP code reached pam stale). ssh reads ``SSH_ASKPASS`` only when it
spawns, so ssh starts the moment the code lands, with nothing left to import; the seconds from code read to ssh
spawn ride the final word as ``code_to_spawn_s``. It hands the code to the ssh child ALONE, through ``SSH_ASKPASS``
(a helper that prints an environment variable -- the helper file carries no secret), proves the login with one
framed probe, then says one JSON word (``{"ok": true}`` or ``{"error": ...}``) and serves until ``close``, its
ceiling, a configured idle limit, or the ssh child's end.

ONE COMMAND NEVER ENDS EVERYBODY'S LOGIN. A command past its bound is answered as timed out and the login stays: the
next command first reads on to the late one's marker and throws its output away. Only a marker that has not come
:data:`_LATE_S` after the bound ends the session, since where the next reply starts is then unknown. On 2027-01-01 one
large results file, read in time that grew with the square of its size, took a day's login from every session twice.
"""

from __future__ import annotations

import argparse
import contextlib
import hmac
import json
import os
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door

from dev_lab.dev import sshhold, sshholdrun, sshholdstate, sshholdwire
from dev_lab.dev.harness import child_env

_ANSWER_ENV: Final = 'SSHHOLD_ANSWER'
_PROBE_S: Final = 120.0
_TICK_S: Final = 1.0
#: How long past its bound a command may still run before the stream counts as lost. Every caller bounds its command on
#: the far side too, so this is the time its remaining output takes to arrive.
_LATE_S: Final = 1800.0


def askpass_helper() -> Path:
    """The ``SSH_ASKPASS`` program: prints ``$SSHHOLD_ANSWER``. It holds no secret, so it may sit on disk."""
    folder = sshholdstate.state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == 'win32':
        helper = folder / 'askpass.cmd'
        code = f"import os;print(os.environ.get('{_ANSWER_ENV}',''))"
        helper.write_text(f'@echo off\r\n"{sys.executable}" -I -c "{code}"\r\n', encoding='utf-8')
    else:
        helper = folder / 'askpass.sh'
        helper.write_text(f'#!/bin/sh\nprintf \'%s\\n\' "${_ANSWER_ENV}"\n', encoding='utf-8')
        helper.chmod(0o700)
    return helper


def askpass_env() -> dict[str, str]:
    """The ssh child's environment without the code: built while warm, before the code is read."""
    env = child_env({'SSH_ASKPASS': str(askpass_helper()), 'SSH_ASKPASS_REQUIRE': 'force'})
    env.setdefault('DISPLAY', ':0')  # an ssh before 8.4 consults askpass only with a DISPLAY
    return env


def ssh_argv(ssh: list[str], dest: str) -> list[str]:
    """The one held connection: no tty, keepalives, compressed (a results file is numbers as text), ONE answer tried.

    It runs a bare bash, on PATH's ssh: the word is resolved by :func:`.sshholdwire.resolved`.
    """
    keep = ['-C', '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=4', '-o', 'NumberOfPasswordPrompts=1']
    return sshholdwire.resolved([*ssh, '-T', *keep, dest, 'bash', '--noprofile', '--norc', '-s'])


class Holder:
    """The ssh child, its output queue, and the framed exchange over it."""

    def __init__(self, argv: list[str], env: dict[str, str], code: str) -> None:
        env = {**env, _ANSWER_ENV: code}
        pipe = subprocess.PIPE
        self.child = _door.popen(argv, stdin=pipe, stdout=pipe, stderr=pipe, env=env)
        self.chunks: queue.Queue[bytes | None] = queue.Queue()
        self.errors: list[bytes] = []
        self.late: tuple[str, float] | None = None  # a timed-out command's nonce, and when its marker is given up
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=lambda: self.errors.extend(self.child.stderr), daemon=True).start()

    def _pump(self) -> None:
        while chunk := self.child.stdout.read1(65536):
            self.chunks.put(chunk)
        self.chunks.put(None)

    def exchange(self, command: str, timeout_s: float) -> dict[str, Any]:
        """Run *command*: ``{'output', 'status'}``, or ``{'error'}`` -- with ``'fatal': True`` once the stream is lost.

        ``'timed_out': True`` says the command (or the wait for an earlier late one) passed *timeout_s*; the session
        goes on.
        """
        deadline = time.monotonic() + timeout_s
        if self.late is not None and (blocked := self._pass_late(deadline)) is not None:
            return blocked
        nonce = secrets.token_hex(8)
        try:
            self.child.stdin.write(sshholdwire.frame(command, nonce).encode('utf-8'))
            self.child.stdin.flush()
        except OSError:
            return self._ended()
        done = self._read(nonce, time.monotonic() + timeout_s)
        if isinstance(done, dict):
            return done
        if done is not None:
            return {'output': done[0].decode('utf-8', 'replace'), 'status': done[1]}
        self.late = (nonce, time.monotonic() + _LATE_S)
        why = f'no reply within {timeout_s:g} s; the session stays open and the rest of this reply is thrown away'
        return {'error': why, 'timed_out': True}

    def _read(self, nonce: str, deadline: float, *, keep: bool = True) -> tuple[bytes, int] | dict[str, Any] | None:
        """``(output, status)`` once *nonce*'s marker came, the ended word, or ``None`` at *deadline*.

        The marker is looked for in the last bytes alone, so the time grows with the reply and not with its square;
        *keep* false drops what lies before them as it comes.
        """
        got = bytearray()
        while (left := deadline - time.monotonic()) > 0:
            try:
                chunk = self.chunks.get(timeout=left)
            except queue.Empty:
                break
            if chunk is None:
                return self._ended()
            got += chunk
            tail = max(0, len(got) - sshholdwire.MARKER_MAX)
            if (done := sshholdwire.marker(bytes(got[tail:]), nonce)) is not None:
                return bytes(got[: tail + done[0]]), done[1]
            if not keep:
                del got[:tail]
        return None

    def _pass_late(self, deadline: float) -> dict[str, Any] | None:
        """Read on to the late command's marker; the reply that refuses the next command when it has not come."""
        nonce, given_up = self.late or ('', 0.0)
        done = self._read(nonce, min(deadline, given_up), keep=False)
        if isinstance(done, dict):
            return done
        if done is not None:
            self.late = None
            return None
        if time.monotonic() >= given_up:
            why = (
                f'an earlier command gave no end {_LATE_S:g} s past its own bound; the session is closed (where the '
                'next reply starts is unknown)'
            )
            return {'error': why, 'fatal': True}
        why = 'an earlier command passed its bound and still sends; nothing was run, ask again'
        return {'error': why, 'timed_out': True}

    def _ended(self) -> dict[str, Any]:
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.child.wait(timeout=5)
        said = b''.join(self.errors[-5:]).decode('utf-8', 'replace').strip()
        why = f'the ssh connection ended (exit {self.child.poll()}){": " + said if said else ""}; open a new session'
        return {'error': why, 'fatal': True}

    def stop(self) -> None:
        """Ask the remote shell to exit, then make sure the child is gone."""
        with contextlib.suppress(OSError):
            self.child.stdin.write(b'exit\n')
            self.child.stdin.close()
        try:
            self.child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait(timeout=10)


def _say(word: dict[str, Any], *, last: bool = True) -> None:
    os.write(sys.stdout.fileno(), (json.dumps(word) + '\n').encode('ascii'))  # a pipe to the opener, not a console
    if not last:
        return
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, sys.stdout.fileno())  # the opener stops reading; nothing more goes to its pipe


def _answer(conn: socket.socket, token: str, holder: Holder, one_run: threading.Lock) -> tuple[dict[str, Any], bool]:
    with conn.makefile('rb') as lines:
        asked = json.loads(lines.readline() or b'{}')
    if not hmac.compare_digest(str(asked.get('token', '')), token):
        return {'error': 'refused: wrong token'}, False
    verb = asked.get('verb')
    if verb == 'ping':  # live means the ssh child still runs: a holder outliving its connection is a dead hold
        alive = holder.child.poll() is None
        return {'ok': alive}, not alive
    if verb == 'close':
        return {'ok': True}, True
    if verb == 'run':
        with one_run:  # one ssh connection carries one command at a time; a ping never waits behind it
            reply = holder.exchange(
                str(asked.get('command', '')), float(asked.get('timeout_s', sshholdrun.DEFAULT_TIMEOUT_S))
            )
        return reply, bool(reply.get('fatal', False))
    return {'error': f'unknown verb {verb!r}'}, False


def serve(dest: str, hours: float, holder: Holder, listener: socket.socket, spawn_s: float) -> None:
    """Record the session, then answer each client on its own thread until a verb, the ceiling or an idle limit.

    Runs share the one ssh connection under a lock; a ping or a close answers at once, so a holder busy with a
    long run is never read as dead (measured 2026-11-20: pings waited behind a deploy, timed out, and the live
    session's state was deleted).
    """
    opened = time.time()
    token = secrets.token_urlsafe(32)
    session = sshholdstate.Session(dest, os.getpid(), listener.getsockname()[1], token, opened, opened + hours * 3600)
    sshholdstate.write_session(session)
    idle, last = sshhold.idle_s(), [time.monotonic()]
    ending, one_run = threading.Event(), threading.Lock()

    def client(conn: socket.socket) -> None:
        with conn:
            conn.settimeout(None)
            reply, ends = _answer(conn, token, holder, one_run)
            with contextlib.suppress(OSError):
                conn.sendall(json.dumps(reply).encode('utf-8') + b'\n')
        last[0] = time.monotonic()
        if ends:
            ending.set()

    _say({'ok': True, 'pid': session.pid, 'code_to_spawn_s': spawn_s})
    listener.settimeout(_TICK_S)
    try:
        while not ending.is_set() and not sshhold.session_over(
            now=time.time(), expires=session.expires, quiet_s=time.monotonic() - last[0], idle=idle
        ):
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            threading.Thread(target=client, args=(conn,), daemon=True).start()
        if not ending.is_set():
            sshholdstate.audit('expire', dest, status=0)
    finally:
        holder.stop()
        sshholdstate.forget(dest)


def main(argv: list[str] | None = None) -> int:
    """Hold one connection to the given dest; see the module docstring."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev._sshholder')
    parser.add_argument('dest')
    parser.add_argument('--hours', type=float, required=True)
    parser.add_argument('--ssh', default='["ssh"]', help='the ssh program argv, JSON (a test injects a fake)')
    args = parser.parse_args(argv)
    argv_, env = ssh_argv(json.loads(args.ssh), args.dest), askpass_env()
    _say({'warm': True}, last=False)  # everything that needs no code is done: the opener may now ask for it
    code = sys.stdin.buffer.readline().decode('utf-8').rstrip('\r\n')
    read = time.monotonic()
    holder = Holder(argv_, env, code)
    spawn_s = time.monotonic() - read
    del code
    probe = holder.exchange('echo ready', _PROBE_S)
    if 'error' in probe:
        holder.stop()
        _say({'error': f'not authenticated: {probe["error"]}', 'code_to_spawn_s': spawn_s})
        return 1
    with socket.create_server(('127.0.0.1', 0)) as listener:
        serve(args.dest, args.hours, holder, listener, spawn_s)
    return 0


if __name__ == '__main__':
    sys.exit(main())

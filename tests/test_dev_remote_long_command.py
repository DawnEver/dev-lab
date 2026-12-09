"""A remote command too long for a Windows command line travels on ssh's stdin, never in its argv.

Measured 2026-12-09: ``deploy-fleet`` from a Windows machine refused three research accounts with
``[WinError 206] The filename or extension is too long`` -- the deploy line, base64-encoded into the ssh argv
(:func:`dev_lab.dev.remote.login_argv`), passed the CreateProcess limit (32767 characters).
"""

from __future__ import annotations

import base64
import io
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev import remote
from dev_lab.dev.hpcaccount import transport

_DEST = 'alice@login01.example'


def test_a_short_command_keeps_the_argv_form(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, 'host_key_options', lambda *_a, **_k: [])
    argv, sent = remote.launch_argv(_DEST, 'echo ok', batch=True)
    assert argv == remote.ssh_argv(_DEST, 'echo ok', batch=True)
    assert sent is None


def test_a_long_command_rides_stdin_and_the_argv_stays_short(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, 'host_key_options', lambda *_a, **_k: [])
    command = 'echo ' + 'x' * 60_000
    argv, sent = remote.launch_argv(_DEST, command, batch=True)
    assert sent is not None
    assert len(subprocess.list2cmdline(argv)) < remote.ARGV_LIMIT
    assert argv[argv.index(_DEST) + 1 :] == [remote.STDIN_LOGIN]
    assert base64.b64decode(sent).decode('utf-8') == command


def test_detached_writes_its_stdin_then_closes_it(tmp_path: Path) -> None:
    log_path = tmp_path / 'log.txt'
    with log_path.open('w', encoding='utf-8') as log:
        child = remote.detached([sys.executable, '-c', 'import sys; print(len(sys.stdin.read()))'], log, b'a' * 70_000)
        assert child.wait(timeout=60) == 0
    assert log_path.read_text(encoding='utf-8').strip() == '70000'


def test_start_sends_a_long_deploy_on_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport, 'require', lambda _dest: None)
    monkeypatch.setattr(transport, 'held', lambda _dest: False)
    monkeypatch.setattr(transport, 'proven', lambda _dest: None)
    monkeypatch.setattr(remote, 'host_key_options', lambda *_a, **_k: [])
    started: list[tuple[list[str], bytes | None]] = []
    monkeypatch.setattr(
        transport.remote, 'detached', lambda argv, _log, stdin=None: started.append((list(argv), stdin))
    )
    transport.start(_DEST, 'deploy ' + 'y' * 60_000, io.StringIO())
    argv, sent = started[0]
    assert argv[-1] == remote.STDIN_LOGIN
    assert sent is not None

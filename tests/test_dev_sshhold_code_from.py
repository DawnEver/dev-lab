"""``sshhold open --code-from FILE``: the holder is WARM before the code is asked, and a denial names its causes.

Incident 2026-12-05: ``sshhold open --plan P --digest D --code C`` to forge-a1 was refused "Permission denied
(keyboard-interactive)" with the key proven: the holder imported AFTER the code was read (``--help`` alone took 93 s
on that box), so the 30 s TOTP code reached pam stale. End to end the real holder drives the FAKE ``ssh``
(:file:`_sshhold_fake.py`); PLANTED CONTROL: the code is read while no ssh has spawned yet, then ssh spawns.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from dev_lab.dev import sshhold, sshholdprobe, sshholdstate
from dev_lab.dev.sshholdwire import HoldRefused, PendingCode
from dev_lab.ops.consent.client import await_code, code_file
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.relay import relay_dir

FAKE = (sys.executable, str(Path(__file__).with_name('_sshhold_fake.py')))
CODE = '481516'


def test_the_code_is_read_once_the_holder_is_warm_and_before_ssh_spawns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned = tmp_path / 'ssh.pid'
    monkeypatch.setenv('FAKESSH_CODE', CODE)
    monkeypatch.setenv('FAKESSH_PID_OUT', str(spawned))
    seen: list[bool] = []

    def read() -> str:
        seen.append(spawned.exists())
        return CODE

    dest = 'ops@fake-warm'
    said = sshhold.open_session(dest, 1.0, PendingCode(read), ssh=FAKE)
    try:
        assert seen == [False], 'the code is asked only after the holder is warm, and before ssh spawns'
        assert spawned.exists()
        assert 'code given to ssh spawn' in said
    finally:
        sshhold.close_session(dest)
    assert CODE not in sshholdstate.audit_path().read_text(encoding='utf-8')


def test_a_keyboard_interactive_denial_names_the_expired_code_first_with_its_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv('FAKESSH_CODE', CODE)
    with pytest.raises(HoldRefused) as refused:
        sshhold.open_session('ops@fake-denied', 1.0, PendingCode.given('000000', time.monotonic()), ssh=FAKE)
    said = str(refused.value)
    assert 'Permission denied (keyboard-interactive)' in said
    assert said.index('expired') < said.index('wrong authenticator entry')
    assert ' s after it was given' in said
    assert sshholdstate.read_session('ops@fake-denied') is None


def test_the_causes_ride_only_a_keyboard_interactive_denial() -> None:
    assert sshhold.denial_causes('unreachable', 3.0) == 'unreachable'
    said = sshhold.denial_causes('Permission denied (keyboard-interactive).', 41.25)
    assert 'reached ssh 41.2 s after it was given' in said
    assert 'READY' in said
    assert 'unmeasured' in sshhold.denial_causes('Permission denied (keyboard-interactive).', None)


def test_the_cli_waits_for_the_file_only_when_the_opener_asks_for_the_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The probe runs and the holder warms first; the file is awaited at the opener's ask, under sshhold's name."""
    order: list[str] = []
    drop = tmp_path / 'code.txt'

    def awaited(path: Path, *, who: str, **_relay: object) -> str:
        order.append(f'await {who} {path.name}')
        return CODE

    def opener(dest: str, _hours: float, code: PendingCode, *, ssh: tuple[str, ...]) -> str:
        del ssh
        order.append('warm')
        order.append(f'sent {code.get()}')
        return f'{dest}: open'

    monkeypatch.setattr(sshholdprobe, 'probe', lambda _dest, _ssh: order.append('probe') or 'proven')
    monkeypatch.setattr(sshhold, 'await_code', awaited)
    monkeypatch.setattr(sshhold, 'open_session', opener)
    assert sshhold.main(['open', 'alice@login.example', '--hours', '1', '--code-from', str(drop)]) == 0
    assert order == ['probe', 'warm', 'await sshhold code.txt', f'sent {CODE}']


def test_open_with_no_code_named_warms_says_ready_and_waits_on_the_default_code_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """READY-then-code is the only path: no ``--code-from`` waits on :func:`code_file`, never on stdin."""
    awaited: list[Path] = []
    monkeypatch.setattr(sshholdprobe, 'probe', lambda _dest, _ssh: 'proven')
    monkeypatch.setattr(sshhold, 'await_code', lambda path, **_who: awaited.append(path) or CODE)
    monkeypatch.setattr(sshhold, 'open_session', lambda dest, _h, code, *, ssh: f'{dest}: {code.get()} {ssh[0]}')
    assert sshhold.main(['open', 'alice@login.example', '--hours', '1']) == 0
    assert awaited == [code_file('sshhold')]


def test_a_code_given_in_advance_is_no_longer_accepted(capsys: pytest.CaptureFixture[str]) -> None:
    """``--code`` is gone (2026-12-08: a code typed into a chat reached ssh past its 30 s step, again and again)."""
    with pytest.raises(SystemExit):
        sshhold.main(['open', 'alice@h', '--hours', '1', '--code', CODE])
    assert 'unrecognized arguments: --code' in capsys.readouterr().err


def test_a_pending_code_is_read_once_for_every_host() -> None:
    reads: list[int] = []
    pending = PendingCode(lambda: reads.append(1) or CODE)
    assert pending.received is None
    assert [pending.get(), pending.get()] == [CODE, CODE]
    assert reads == [1]
    assert pending.received is not None


def test_no_code_in_time_names_the_sshhold_door_and_spends_nothing() -> None:
    clock = iter(range(0, 10_000, 100))
    with pytest.raises(ConsentRefused, match='none was spent; door: run the same sshhold command again'):
        await_code(
            Path('never.txt'), who='sshhold', wait_s=300, sleep=lambda _s: None, clock=lambda: float(next(clock))
        )


def test_open_waits_on_the_bridge_relay_naming_the_dest(monkeypatch: pytest.MonkeyPatch) -> None:
    """An sshhold READY is announced on the session bridge relay too (user ruling 2026-12-09)."""
    seen: list[dict] = []
    monkeypatch.setattr(sshholdprobe, 'probe', lambda _dest, _ssh: 'proven')
    monkeypatch.setattr(sshhold, 'await_code', lambda _path, **kw: seen.append(kw) or CODE)
    monkeypatch.setattr(sshhold, 'open_session', lambda dest, _h, code, *, ssh: f'{dest}: {code.get()} {ssh[0]}')
    assert sshhold.main(['open', 'alice@login.example', '--hours', '1']) == 0
    assert seen[0]['relay'] == relay_dir()
    assert seen[0]['about'] == 'sshhold open alice@login.example'

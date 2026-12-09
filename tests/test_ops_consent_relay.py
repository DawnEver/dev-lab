"""THE BRIDGE RELAY: READY is announced, a declared code is used even when it came early, a stale one never."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_lab.ops.consent.client import await_code
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.relay import CODE, EARLY_HOLD_S, WAITING, held_code, relay_dir

NOW = 1_800_000_000.0


class Clock:
    """A fake monotonic clock that a sleep advances; *on_sleep* acts at the first sleep (the user replies)."""

    def __init__(self, on_sleep=None) -> None:
        """*on_sleep* runs once, at the first sleep."""
        self.t, self.on_sleep, self.seen = 0.0, on_sleep, []

    def sleep(self, s: float) -> None:
        if self.on_sleep:
            self.on_sleep(self)
            self.on_sleep = None
        self.t += s

    def wall(self) -> float:
        return NOW + self.t


def _drop(relay: Path, code: str, at: float) -> None:
    relay.mkdir(parents=True, exist_ok=True)
    (relay / CODE).write_text(json.dumps({'code': code, 'at': at}), encoding='utf-8')


def test_relay_dir_is_under_the_machine_home(tmp_path: Path) -> None:
    assert relay_dir(tmp_path) == tmp_path / 'state' / 'consent-relay'


def test_ready_is_announced_and_a_reply_is_the_code(tmp_path: Path) -> None:
    relay = tmp_path / 'relay'

    def reply(clock: Clock) -> None:
        clock.seen.append(json.loads((relay / WAITING).read_text(encoding='utf-8')))
        _drop(relay, '123456', clock.wall())

    clock = Clock(reply)
    got = await_code(tmp_path / 'c.code', who='consent grant', relay=relay, about='forge.merge #1', wait_s=60,
                     sleep=clock.sleep, clock=lambda: clock.t, wall=clock.wall)  # fmt: skip
    assert got == '123456'
    assert clock.seen[0]['about'] == 'forge.merge #1'
    assert clock.seen[0]['deadline'] == NOW + 60
    assert not (relay / WAITING).exists()  # withdrawn once the wait ends
    assert not (relay / CODE).exists()  # taken: never sent twice


def test_an_early_code_is_held_and_used_at_ready(tmp_path: Path) -> None:
    relay = tmp_path / 'relay'
    _drop(relay, '654321', NOW - EARLY_HOLD_S + 1)
    clock = Clock()
    got = await_code(tmp_path / 'c.code', who='g', relay=relay, wait_s=60, sleep=clock.sleep,
                     clock=lambda: clock.t, wall=clock.wall)  # fmt: skip
    assert got == '654321'


def test_a_stale_code_is_discarded_and_the_window_refuses(tmp_path: Path) -> None:
    relay = tmp_path / 'relay'
    _drop(relay, '654321', NOW - EARLY_HOLD_S - 1)
    clock = Clock()
    with pytest.raises(ConsentRefused, match='none was spent'):
        await_code(tmp_path / 'c.code', who='g', relay=relay, wait_s=1, sleep=clock.sleep,
                   clock=lambda: clock.t, wall=clock.wall)  # fmt: skip
    assert not (relay / CODE).exists()
    assert not (relay / WAITING).exists()


@pytest.mark.parametrize('doc', [{'code': '1', 'at': 'x'}, {'at': NOW}, {'code': '123456', 'at': NOW + 3600}])
def test_a_malformed_or_future_drop_is_no_code(tmp_path: Path, doc: dict) -> None:
    (tmp_path / CODE).write_text(json.dumps(doc), encoding='utf-8')
    assert held_code(tmp_path, now=NOW) is None
    assert not (tmp_path / CODE).exists()


def test_without_a_relay_the_file_alone_is_read(tmp_path: Path) -> None:
    path = tmp_path / 'c.code'
    clock = Clock(lambda _c: path.write_text('111222\n', encoding='utf-8'))
    assert await_code(path, who='g', wait_s=5, sleep=clock.sleep, clock=lambda: clock.t) == '111222'


def test_the_early_hold_is_under_one_totp_step() -> None:
    assert EARLY_HOLD_S < 30  # a code older than its step is wrong at the issuer and counts toward its lockout

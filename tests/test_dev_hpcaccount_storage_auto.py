"""``hpcaccount retention --auto``: apply with no approval, the full pass at refuse, alarm only when that fails.

User rulings 2026-12-05: "no approval -- build the mechanism, run it automatically", and every research host gets the
same tool. PLANTED CONTROLS: under the refuse line the kit's own rules do not run and nobody is paged; a full pass
that gets below the line pages nobody.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from lab_commons.hpc.cluster import Unreachable
from lab_commons.hpc.grants import Grant

from dev_lab.dev import quotawatch
from dev_lab.dev.forgealarm import STORAGE, Alarm
from dev_lab.dev.hpcaccount import storage
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.storage import retention_fleet

_ALICE = Grant(user='alice', hosts=('login01.example',), slurm_account='acct')
_TARGET = Target('login01.example', '/r/src')
_DEPLOY = '[deploy]\nhost = "login01.example"\nroot = "/r/src"\n'
_FULL = quotawatch.Watch(quotawatch.FULL, 'bytes', 0.99, 'QUOTA-FULL: bytes at 99.0%')
_UNDER = quotawatch.Watch('', 'bytes', 0.5)
_NEAR = quotawatch.Watch(quotawatch.NEAR, 'files', 0.85, 'QUOTA-NEAR: files at 85.0%')


def _auto(monkeypatch: pytest.MonkeyPatch, *watches: quotawatch.Watch) -> tuple[list[str], list[Alarm], int]:
    left = list(watches)
    monkeypatch.setattr(storage, 'judged', lambda _text: left.pop(0))
    sent: list[str] = []

    def shell(cmd: str, stdin: str | None = None) -> str:
        sent.append(cmd)
        return _DEPLOY if 'sed -n' in cmd else '[retention] deleted 0 paths' if stdin else '1'

    alarms: list[Alarm] = []
    code = retention_fleet(
        [_ALICE], (), apply=False, auto=True, say=lambda _line: None, alarm=alarms.append,
        connect=lambda _grant: shell, pin=lambda _grant, _host: shell,
    )  # fmt: skip
    return sent, alarms, code


def test_at_the_pressure_line_the_full_pass_runs_and_still_there_alarms(monkeypatch: pytest.MonkeyPatch) -> None:
    sent, alarms, _code = _auto(monkeypatch, _NEAR, _NEAR)
    assert storage.streamed_rules_command(_TARGET, apply=True, full=True) in sent
    assert [a.kind for a in alarms] == [STORAGE]


def test_the_kit_step_fails_over_on_a_fresh_runner_after_the_first_step_drained_one() -> None:
    """Ezztz 2026-12-07: the kit step reused the first step's drained failover and refused with a live host."""
    connected: list[str] = []

    def connect(_grant: Grant) -> Callable[[str, str | None], str]:
        mine = len(connected)
        connected.append('runner')

        def shell(cmd: str, stdin: str | None = None) -> str:
            if 'dev_lab.dev.retention --cluster' in cmd and mine == 0:
                msg = 'no login host answered: alice@login01.example'
                raise Unreachable(msg)
            return _DEPLOY if 'sed -n' in cmd else '[retention] deleted 0 paths' if stdin else '1'

        return shell

    said: list[str] = []
    code = retention_fleet(
        [_ALICE], (), apply=True, say=said.append, connect=connect,
        pin=lambda _grant, _host: lambda _cmd, _stdin=None: '1',
    )  # fmt: skip
    assert code == 0, said
    assert not any('refused' in line for line in said)


def test_under_the_line_the_callers_rules_apply_and_nothing_else(monkeypatch: pytest.MonkeyPatch) -> None:
    sent, alarms, code = _auto(monkeypatch, _UNDER)
    assert storage.streamed_rules_command(_TARGET, apply=True) in sent
    assert not any('dev_lab.dev.retention' in cmd for cmd in sent)
    assert (alarms, code) == ([], 0)


def test_at_the_line_the_full_pass_runs_and_getting_below_pages_nobody(monkeypatch: pytest.MonkeyPatch) -> None:
    sent, alarms, code = _auto(monkeypatch, _FULL, _UNDER)
    assert storage.streamed_rules_command(_TARGET, apply=True, full=True) in sent
    assert any('dev_lab.dev.retention --cluster --apply' in cmd for cmd in sent)
    assert (alarms, code) == ([], 0)


def test_the_alarm_fires_only_when_the_full_pass_cannot_get_below_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _sent, alarms, _code = _auto(monkeypatch, _FULL, _FULL)
    assert [(a.kind, a.repo) for a in alarms] == [(STORAGE, 'alice')]
    assert 'still at' in alarms[0].subject

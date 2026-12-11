"""AN INSTALL IS PROVEN BY THE SUPERVISOR'S FIRST CYCLE ON IT, OR THE NEXT FOLLOW TICK ROLLS IT BACK AND ALERTS.

MEASURED 2026-12-07: forge-a1's supervisor never cycled again after its own upgrade 15ce72ae -> d3f10b39 (the
self-check had passed), and nothing said so for 10.8 days.

PLANTED CONTROL: a card written and started after the install proves it; nothing is reinstalled or alerted.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from _ops_fixtures import unstaged
from test_ops_upgrade_follows_a_declared_branch import FOLLOW, Host, _line
from test_ops_upgrade_installs_the_locked_family import LOCK, OLD, TIP, _config

from dev_lab.ops import upgradefollow
from dev_lab.ops.installunits import SUPERVISE
from dev_lab.ops.upgradefollow import PROVEN, UNPROVEN, Line


class Box:
    """A follow host with a status card and a clock: the install happens at the first tick."""

    def __init__(self, tmp: Path) -> None:
        """A host at OLD, no card yet, the clock at the install."""
        self.tmp, self.host, self.card, self.restarts = tmp, Host(), None, []
        self.now = datetime.now(UTC)

    def restart(self, argv: Sequence[str]) -> tuple[int, str]:
        self.restarts.append(list(argv))
        return 0, ''

    def tick(self, line: upgradefollow.LineReader | None = None) -> tuple[int, str]:
        return upgradefollow.follow(
            _config(self.tmp, FOLLOW), line=line or self.line, install=self.host.install, probe=self.host.probe,
            alert=self.host.alert, fetch=lambda _source, ref: (ref, LOCK), candidate=lambda _config: None,
            stage=unstaged,
            card=lambda: self.card, restart=self.restart, clock=lambda: self.now,
        )  # fmt: skip

    def line(self, _source: str, _ref: str, installed: str) -> Line:
        if installed == TIP:
            return Line(tip=TIP, lock=LOCK, behind=False, fast_forward=True, on_line=True)
        return _line()(_source, _ref, installed)

    def cycled(self, *, started: timedelta, at: timedelta) -> None:
        installed = datetime.fromisoformat(self.audit()[0]['at'])
        self.card = {'at': (installed + at).isoformat(), 'started': (installed + started).isoformat()}

    def audit(self) -> list[dict[str, str]]:
        path = self.tmp / 'home' / upgradefollow.AUDIT
        return [json.loads(row) for row in path.read_text(encoding='utf-8').splitlines()]


def test_a_first_cycle_on_the_new_code_proves_the_install(tmp_path: Path) -> None:
    """The PLANTED CONTROL."""
    box = Box(tmp_path)
    assert box.tick()[0] == 0
    box.cycled(started=timedelta(seconds=30), at=timedelta(seconds=40))
    code, said = box.tick()
    assert code == 0, said
    assert [row['result'] for row in box.audit()] == ['installed', PROVEN]
    assert box.host.installs == [TIP]
    assert box.host.alerts == []
    assert box.restarts == []


def test_an_unproven_install_waits_inside_its_bound(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.tick()
    box.now += timedelta(minutes=5)
    code, said = box.tick()
    assert code == 0
    assert 'awaiting the supervisor' in said
    assert box.host.installs == [TIP]


def test_a_supervisor_silent_past_the_bound_is_rolled_back_restarted_and_alerted(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.tick()
    # the OLD process's last cycle wrote the card after the install: it did not start after it, so it proves nothing
    box.cycled(started=timedelta(days=-1), at=timedelta(seconds=10))
    box.now += timedelta(hours=2)
    code, said = box.tick()
    assert code == 1, said
    assert box.host.installs == [TIP, OLD]
    assert box.restarts == [['systemctl', 'restart', f'{SUPERVISE}.service']]
    assert [row['result'] for row in box.audit()] == ['installed', UNPROVEN]
    assert len(box.host.alerts) == 1
    assert f'restored {OLD}' in box.host.alerts[0]
    code, said = box.tick()  # the same tip is refused, quietly: it was alerted
    assert code == 2
    assert 'already failed its first-cycle proof' in said
    assert box.host.installs == [TIP, OLD]
    assert len(box.host.alerts) == 1


def test_a_host_declaring_no_card_is_not_asked_a_proof(tmp_path: Path) -> None:
    host = Host()
    for _ in range(2):
        code, said = upgradefollow.follow(
            _config(tmp_path, FOLLOW), line=_line(), install=host.install, probe=host.probe, alert=host.alert,
            fetch=lambda _source, ref: (ref, LOCK), candidate=lambda _config: None, stage=unstaged,
        )  # fmt: skip
        host.installed = OLD  # the line reader expects OLD; a second tick re-judges from it
    assert code == 0, said
    assert host.alerts == []

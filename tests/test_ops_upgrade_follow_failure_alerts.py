"""A FAILED FOLLOW ALERTS: no ``upgrade --follow`` (nor ``promote``) failure sits as a quiet failed unit.

MEASURED 2026-11-29: the follow timer failed every tick for days once the family Python moved past the host's
``[ops] python``, and nobody was told. Every failed tick -- an install uv refuses, a tick that RAISES, an alert that
reached no channel -- now alerts, once while it stands, and names its cause and door: the interpreter mismatch names
the rebuild and its one-time bootstrap, anything else the unit's journal.

PLANTED CONTROL: a green follow sends nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from _ops_fixtures import unstaged
from test_ops_promote import Outcome
from test_ops_upgrade_follows_a_declared_branch import FOLLOW, Host, _line
from test_ops_upgrade_installs_the_locked_family import LOCK, OLD, TIP, _config

from dev_lab.ops import hostverbs, upgradefollow
from dev_lab.ops.upgradefollow import Line

UV_REFUSED = (
    'Because the current Python version (3.12.3) does not satisfy Python==3.14.* and dev-lab==0.0.1 depends '
    'on Python==3.14.*, we can conclude that dev-lab==0.0.1 cannot be used.'
)


class Refusing(Host):
    """A host whose every install uv refuses (the 2026-11-29 forge host); *delivered* says whether alerts arrive."""

    def __init__(self, *, said: str = UV_REFUSED, delivered: bool = True) -> None:
        """A host at OLD whose install fails with *said*."""
        super().__init__()
        self.said, self.delivered = said, delivered

    def install(self, argv: Sequence[str]) -> tuple[int, str]:
        self.installs.append(argv[-1].rpartition('@')[2])
        return 1, self.said

    def alert(self, title: str, detail: str) -> bool:
        super().alert(title, detail)
        return self.delivered


def _tick(tmp: Path, host: Host, line: upgradefollow.LineReader | None = None) -> tuple[int, str]:
    return upgradefollow.follow(
        _config(tmp, FOLLOW), line=line or _line(), install=host.install, probe=host.probe, alert=host.alert,
        fetch=lambda _source, ref: (ref, LOCK), candidate=lambda _config: None, stage=unstaged,
    )  # fmt: skip


def test_an_install_the_interpreter_refuses_alerts_once_naming_the_rebuild(tmp_path: Path) -> None:
    host = Refusing()
    for _tick_number in range(3):
        code, said = _tick(tmp_path, host)
        assert code == 1
    assert len(host.alerts) == 1
    assert f'upgrade --follow FAILED: {TIP[:12]}' in host.alerts[0]
    assert 'Python 3.12.3' in host.alerts[0]
    assert 'dev_lab.ops.upgraderebuild' in host.alerts[0]
    assert 'uv run --no-project --python "==3.14.*"' in said  # the one-time bootstrap door


def test_any_other_failed_install_names_the_journal(tmp_path: Path) -> None:
    host = Refusing(said='error: network unreachable')
    _tick(tmp_path, host)
    assert len(host.alerts) == 1
    assert upgradefollow.LOG in host.alerts[0]
    assert 'upgraderebuild' not in host.alerts[0]


def test_a_tick_that_raises_alerts_instead_of_failing_quietly(tmp_path: Path) -> None:
    host = Host()

    def unreachable(_source: str, _branch: str, _installed: str) -> Line:
        msg = 'git fetch failed after 3 attempts'
        raise ValueError(msg)

    code, said = _tick(tmp_path, host, unreachable)
    assert code == 1
    assert 'git fetch failed' in said
    assert len(host.alerts) == 1
    assert upgradefollow.LOG in host.alerts[0]


def test_an_undelivered_alert_is_sent_again_next_tick(tmp_path: Path) -> None:
    host = Refusing(delivered=False)
    _tick(tmp_path, host)
    _tick(tmp_path, host)
    assert len(host.alerts) == 2
    host.delivered = True
    _tick(tmp_path, host)
    _tick(tmp_path, host)
    assert len(host.alerts) == 3  # delivered once, then it stands quietly


def test_a_green_follow_alerts_nothing(tmp_path: Path) -> None:
    """The PLANTED CONTROL of every alert above."""
    host = Host()
    code, said = _tick(tmp_path, host)
    assert code == 0, said
    assert host.installs == [TIP]
    assert host.alerts == []
    assert OLD != TIP


def test_a_promote_pass_that_raises_alerts_naming_the_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    alerted: list[tuple[str, str]] = []

    def broken(_config: object) -> list[Outcome]:
        msg = 'integrate: no such option --newest'
        raise RuntimeError(msg)

    monkeypatch.setattr(hostverbs.promote, 'run', broken)
    monkeypatch.setattr(hostverbs, 'alert', lambda _config, _kind, title, detail: alerted.append((title, detail)))
    assert hostverbs.promote_verb(_config(tmp_path)) == 1
    said = f'RuntimeError: integrate: no such option --newest -- the full output: {hostverbs.PROMOTE_LOG}'
    assert alerted == [('promote FAILED', said)]

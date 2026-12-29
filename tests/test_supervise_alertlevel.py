"""A FEW KINDS PAGE, EVERYTHING ELSE WAITS FOR ONE DAILY DIGEST (user ruling, toolchain ledger 2026-12-10).

Each paging kind pages once on entry and once on recovery and never on repeat; a relock failure pages nobody and is
in the next digest; email and Telegram receive the identical set; ``[alerts] page``/``digest`` moves a kind.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import pytest
from lab_commons.box import Refused

from dev_lab.dev.forgealarm import Alarm, sound
from dev_lab.dev.forgefleet import watch
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.hostalarm import pressure_kind
from dev_lab.ops import consentverbs, hostverbs
from dev_lab.ops.config import OpsConfig
from dev_lab.supervise import daemon
from dev_lab.supervise.alert import Delivery, Notifier
from dev_lab.supervise.alertlevel import (
    BACKUP_FAILED,
    CONDITIONS,
    CONSENT_LOCKOUT,
    CONSENT_LOCKOUT_SOLICITED,
    DIGEST,
    FLEET_DARK,
    HEALTH,
    PAGE,
    RELOCK_STUCK,
    SERVER_PRESSURE,
    SUPERVISE_REFUSED,
    Router,
    digest_at,
    level,
)
from dev_lab.supervise.component import CheckContext, Component, Registry
from dev_lab.supervise.config import DEFAULTS
from dev_lab.supervise.daemon import Loop
from dev_lab.supervise.loop import run_cycle
from dev_lab.supervise.notice import Notice
from dev_lab.supervise.process import SystemdProcessManager
from dev_lab.supervise.process.base import Ran
from dev_lab.supervise.state import StateStore
from dev_lab.supervise.verdict import Anomaly, CheckResult, Severity

T0 = datetime(2026, 12, 10, 9, tzinfo=UTC)  # past the digest hour: a route at T0 flushes nothing yet recorded
REPO = 'https://f/o/r.git'


class _Sent:
    """The single sender, recorded: every notice it was handed, every channel taking it."""

    def __init__(self) -> None:
        self.notices: list[Notice] = []

    def __call__(self, notice: Notice) -> list[Delivery]:
        self.notices.append(notice)
        return [Delivery('email', ok=True), Delivery('telegram', ok=True)]

    def titles(self) -> list[str]:
        return [notice.title for notice in self.notices]


@pytest.mark.parametrize(
    ('kind', 'hold'),
    [
        (HEALTH, timedelta(minutes=15)),
        (FLEET_DARK, timedelta(hours=1)),
        (SUPERVISE_REFUSED, timedelta()),
        (SERVER_PRESSURE, timedelta()),
        (CONSENT_LOCKOUT, timedelta()),
        (BACKUP_FAILED, timedelta(hours=20)),
    ],
)
def test_each_paging_kind_pages_once_on_entry_after_its_hold_and_once_on_recovery(
    kind: str, hold: timedelta, tmp_path: Path
) -> None:
    sent = _Sent()
    router = Router({}, sent, home=tmp_path)
    notice = Notice(f'{kind} is wrong', host='h')
    if hold:
        router.state(kind, notice, active=True, now=T0)
        router.state(kind, notice, active=True, now=T0 + hold - timedelta(minutes=1))
        assert sent.notices == [], 'PLANTED CONTROL: not yet held continuously'
    router.state(kind, notice, active=True, now=T0 + hold)
    router.state(kind, notice, active=True, now=T0 + hold + timedelta(minutes=5))
    router.state(kind, notice, active=True, now=T0 + hold + timedelta(hours=5))
    assert sent.titles() == [f'{kind} is wrong'], 'paged once on entry, never while it persists'
    router.state(kind, None, active=False, now=T0 + hold + timedelta(hours=6))
    router.state(kind, None, active=False, now=T0 + hold + timedelta(hours=7))
    assert sent.titles() == [f'{kind} is wrong', f'recovered: {kind} is wrong']


def test_a_condition_that_clears_inside_its_hold_pages_nothing(tmp_path: Path) -> None:
    sent = _Sent()
    router = Router({}, sent, home=tmp_path)
    router.state(HEALTH, Notice('site down'), active=True, now=T0)
    router.state(HEALTH, None, active=False, now=T0 + timedelta(minutes=10))
    router.state(HEALTH, Notice('site down'), active=True, now=T0 + timedelta(minutes=20))
    assert sent.notices == [], 'the hold restarts: it never held 15 min continuously'


def test_a_dark_platform_pages_after_an_hour_and_on_recovery_through_the_forge_alarm() -> None:
    sent = _Sent()
    dark = [HostCard('ada-a', 'x', 'linux', (T0 - timedelta(hours=2)).isoformat())]

    def alarm(at: datetime) -> Callable[[Alarm], object]:
        return lambda one: sound(one, alerts={}, send=sent, now=at)

    for minutes in (0, 30, 59):
        watch(dark, T0 + timedelta(minutes=minutes), alarm=alarm(T0 + timedelta(minutes=minutes)), repo=REPO)
    assert sent.notices == []
    for minutes in (60, 90):
        watch(dark, T0 + timedelta(minutes=minutes), alarm=alarm(T0 + timedelta(minutes=minutes)), repo=REPO)
    assert len(sent.notices) == 1
    assert 'every linux host is stale' in sent.notices[0].title
    lit = [HostCard('ada-a', 'x', 'linux', (T0 + timedelta(minutes=99)).isoformat())]
    watch(lit, T0 + timedelta(minutes=100), alarm=alarm(T0 + timedelta(minutes=100)), repo=REPO)
    watch(lit, T0 + timedelta(minutes=110), alarm=alarm(T0 + timedelta(minutes=110)), repo=REPO)
    assert sent.titles()[1].startswith('recovered: every linux host is stale')
    assert len(sent.notices) == 2


def test_supervise_refusing_every_cycle_pages_once_and_its_recovery_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _Sent()
    loop = Loop(registry=Registry(), store=StateStore(tmp_path / 'state.json'),
                config={'target': {'name': 'gitea'}, 'cycle': {'interval': 300}, 'alerts': {}},
                project=tmp_path, manager=SystemdProcessManager(runner=lambda *_: Ran(code=0)))  # fmt: skip
    loop.notifier = cast('Notifier', SimpleNamespace(send=sent))
    refusing = [True]

    def cycle(*_a: object, **_k: object) -> object:
        if refusing[0]:
            said = 'the volume is under its floor'
            raise Refused(said)
        return SimpleNamespace()

    monkeypatch.setattr(daemon, 'run_cycle', cycle)
    for _ in range(3):
        assert loop.once(T0) is None
    assert sent.titles() == ['supervise: the box refuses every cycle']
    refusing[0] = False
    loop.once(T0)
    loop.once(T0)
    assert sent.titles() == [
        'supervise: the box refuses every cycle',
        'recovered: supervise: the box refuses every cycle',
    ]


class _Checked(Component):
    """A supervision component reporting what the test planted."""

    description = 'planted'
    anomalies: ClassVar[list[Anomaly]] = []

    def check(self, ctx: CheckContext) -> CheckResult:
        """Report the planted anomalies."""
        return CheckResult(anomalies=list(type(self).anomalies))


def _cycle(component: Component, tmp_path: Path, sent: _Sent, at: datetime) -> None:
    registry = Registry()
    registry.register(component)
    config = {'target': {'name': 'gitea'}, 'cycle': {'interval': 300, 'check_timeout': 30}, 'alerts': {},
              'components': {component.name: {}}}  # fmt: skip
    notifier = cast('Notifier', SimpleNamespace(send=sent))
    run_cycle(registry, StateStore(tmp_path / 'state.json'), config, tmp_path,
              SystemdProcessManager(runner=lambda *_: Ran(code=0)), clock=at, notifier=notifier)  # fmt: skip


def test_a_failing_health_check_pages_after_15_min_and_on_recovery(tmp_path: Path) -> None:
    class _Health(_Checked):
        name = 'http_health'

    sent = _Sent()
    _Health.anomalies = [Anomaly(kind='gitea_unreachable', severity=Severity.CRITICAL, message='gitea down')]
    for minutes in (0, 5, 10):
        _cycle(_Health(), tmp_path, sent, T0 + timedelta(minutes=minutes))
    assert sent.notices == []
    for minutes in (15, 20, 25):
        _cycle(_Health(), tmp_path, sent, T0 + timedelta(minutes=minutes))
    assert len(sent.notices) == 1
    _Health.anomalies = []
    _cycle(_Health(), tmp_path, sent, T0 + timedelta(minutes=30))
    _cycle(_Health(), tmp_path, sent, T0 + timedelta(minutes=35))
    assert len(sent.notices) == 2
    assert sent.titles()[1].startswith('recovered: ')


def test_a_critically_pressed_server_pages_once_and_a_warning_waits_for_the_digest(tmp_path: Path) -> None:
    class _Pressure(_Checked):
        name = 'host_pressure'

    sent = _Sent()
    _Pressure.anomalies = [Anomaly(kind='pressure_disk', severity=Severity.CRITICAL, message='disk / 96%')]
    for minutes in (0, 5, 10):
        _cycle(_Pressure(), tmp_path, sent, T0 + timedelta(minutes=minutes))
    assert len(sent.notices) == 1
    _Pressure.anomalies = [Anomaly(kind='pressure_cpu', severity=Severity.WARNING, message='cpu busy')]
    _cycle(_Pressure(), tmp_path, sent, T0 + timedelta(minutes=15))
    assert len(sent.notices) == 2, 'the disk recovered (paged); the warning was recorded, not paged'
    assert sent.titles()[1].startswith('recovered: ')


def test_only_a_server_pressed_critically_is_a_paging_pressure() -> None:
    assert pressure_kind('integrator', {'severity': 'critical'}) == SERVER_PRESSURE
    assert pressure_kind('agents', {'severity': 'critical'}) == 'pressure', 'a workstation never pages'
    assert pressure_kind('integrator', {'severity': 'warning'}) == 'pressure'


def test_a_lockout_pages_only_when_no_grant_of_the_user_is_in_flight(tmp_path: Path) -> None:
    routed: list[str] = []
    config = cast('OpsConfig', SimpleNamespace(consent=SimpleNamespace(state=str(tmp_path))))
    said = consentverbs.routed(config, lambda kind, _title, _detail: routed.append(kind))
    said(consentverbs.LOCKED_OUT, '5 wrong codes')
    (tmp_path / 'tap').mkdir()
    (tmp_path / 'tap' / 'n.json').write_text(json.dumps({'decision': None, 'expires': 4e9}), encoding='utf-8')
    said(consentverbs.LOCKED_OUT, '5 wrong codes')
    said('consent tap refused', 'x')
    assert routed == [CONSENT_LOCKOUT, CONSENT_LOCKOUT_SOLICITED, consentverbs.CONSENT]
    assert level(CONSENT_LOCKOUT, {}) == PAGE
    assert level(CONSENT_LOCKOUT_SOLICITED, {}) == DIGEST


def test_a_relock_failure_pages_nobody_and_is_in_the_next_daily_digest(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent = _Sent()
    monkeypatch.setattr(hostverbs, 'Notifier', lambda _merged: SimpleNamespace(send=sent))
    config = cast('OpsConfig', SimpleNamespace(merged={'alerts': {}}))
    assert hostverbs.alert(config, 'relock', 'relock FAILED dev-lab', 'uv lock refused')
    assert hostverbs.alert(config, 'relock', 'relock FAILED consumer-a', 'uv lock refused')
    assert sent.notices == [], 'a relock failure pages nobody'
    line = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert (line['event'], line['kind'], line['delivered']) == (hostverbs.OPS_EVENT, 'relock', ['digest'])
    router = Router({}, sent)
    tomorrow = datetime.now(UTC).replace(hour=8, minute=0) + timedelta(days=1)
    router.flush(now=tomorrow - timedelta(hours=1))
    assert sent.notices == [], 'PLANTED CONTROL: before the declared hour'
    router.flush(now=tomorrow)
    router.flush(now=tomorrow + timedelta(hours=3))
    assert len(sent.notices) == 1, 'ONE digest a day'
    assert sent.notices[0].findings == ('relock: 2 -- latest: relock FAILED consumer-a',)
    router.flush(now=tomorrow + timedelta(days=1))
    assert len(sent.notices) == 1, 'an empty day sends no digest'


class _Wire:
    """A transport answering 200 and recording which host got which JSON body."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, _scheme: str, host: str, _timeout: float) -> object:
        wire = self

        class _Conn:
            def request(self, _m: str, _p: str, body: bytes, headers: dict[str, str]) -> None:
                wire.posts.append((host, json.loads(body)))

            def getresponse(self) -> object:
                return SimpleNamespace(status=200, read=lambda _n=None: b'{}')

            def close(self) -> None:
                pass

        return _Conn()


def test_email_and_telegram_receive_the_identical_set(tmp_path: Path) -> None:
    alerts = {
        'email': {'enabled': True, 'method': 'resend', 'sender': 's@x', 'recipients': ['u@x'], 'api_key': 'k'},
        'telegram': {'enabled': True, 'token': 't', 'chat': 'c'},
        'digest_at': '08:00 UTC',
    }
    wire = _Wire()
    router = Router(alerts, Notifier({'alerts': alerts}, transport=wire).send, home=tmp_path)
    router.state(SUPERVISE_REFUSED, Notice('box refuses'), active=True, now=T0)
    router.alert('promote', Notice('promote FAILED'), now=T0)
    router.state(SUPERVISE_REFUSED, None, active=False, now=T0 + timedelta(hours=1))
    router.flush(now=T0 + timedelta(days=1))
    email = [body['subject'] for host, body in wire.posts if host == 'api.resend.com']
    telegram = [body['text'] for host, body in wire.posts if host == 'api.telegram.org']
    assert len(email) == len(telegram) == 3, 'entry, recovery, digest -- the same three on both'
    for token, subject, text in zip(('refuses', 'recovered', 'digest'), email, telegram, strict=True):
        assert token in subject
        assert token in text


def test_hosts_config_moves_a_kind_between_page_and_digest(tmp_path: Path) -> None:
    assert level('relock', {}) == DIGEST
    assert level('relock', {'page': ['relock']}) == PAGE
    assert level(HEALTH, {}) == PAGE
    assert level(HEALTH, {'digest': [HEALTH]}) == DIGEST
    sent = _Sent()
    Router({'page': ['relock']}, sent, home=tmp_path).alert('relock', Notice('relock FAILED'), now=T0)
    assert sent.titles() == ['relock FAILED']
    demoted = Router({'digest': [HEALTH]}, sent, home=tmp_path)
    demoted.state(HEALTH, Notice('site down'), active=True, now=T0 + timedelta(hours=1))
    assert demoted.state(HEALTH, Notice('site down'), active=True, now=T0 + timedelta(hours=2))[0].channel == DIGEST
    assert sent.titles() == ['relock FAILED'], 'a demoted condition is recorded, not paged'


def test_digest_at_is_a_clock_time_with_its_zone() -> None:
    assert digest_at({}) == (8, 0, UTC)
    assert digest_at({'digest_at': '06:30 UTC'})[:2] == (6, 30)
    for bad in ('8', '25:00 UTC', '08:00', '08:00 Mars/Base', 8):
        with pytest.raises(ValueError, match='digest_at'):
            digest_at({'digest_at': bad})


def test_the_retired_digest_hour_is_refused_naming_digest_at(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r'digest_hour .*retired.*write digest_at = "08:00 UTC"'):
        Router({'digest_hour': 8}, _Sent(), home=tmp_path).flush(now=T0)


def test_the_digest_goes_out_at_the_declared_time(tmp_path: Path) -> None:
    sent = _Sent()
    router = Router({'digest_at': '09:30 UTC'}, sent, home=tmp_path)
    router.alert('relock', Notice('relock FAILED'), now=T0)
    assert router.flush(now=T0 + timedelta(minutes=29)) == []
    assert router.flush(now=T0 + timedelta(minutes=30)), 'at 09:30 UTC the day flushes'


def test_a_stuck_relock_pages_as_an_event_not_a_condition() -> None:
    """forge-a1: ~10 h of one repo's failed relock reached only the digest."""
    assert level(RELOCK_STUCK, {}) == PAGE
    assert RELOCK_STUCK not in CONDITIONS, 'its reader suppresses the repeat per (repo, cause)'


def test_the_digest_default_is_the_supervise_default() -> None:
    assert digest_at({})[:2] == tuple(map(int, DEFAULTS['alerts']['digest_at'].split()[0].split(':')))

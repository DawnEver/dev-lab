"""A FEW KINDS PAGE A HUMAN; EVERY OTHER ALERT WAITS FOR ONE DAILY DIGEST (user ruling, toolchain ledger 2026-12-10).

The servers flooded the user with email and Telegram: every forge alarm, every ops relock/promote/judge/backup/config
line and every supervision anomaly went straight to :meth:`dev_lab.supervise.alert.Notifier.send`, which sends to
every enabled channel and routes nothing. This module is the route: each alert carries a KIND, and the kind's LEVEL
says whether it pages now or is collected for the digest.

THE LEVEL IS DATA. :data:`PAGES` is the default table -- the kinds that page, on email and Telegram alike (the same
Notifier, the same set):

* :data:`HEALTH` -- a core service/site/Gitea health check failing :data:`HOLD` (15 min) continuously
  (supervision's ``http_health`` and ``shell_probe`` components);
* :data:`FLEET_DARK` -- every forge host of a platform stale for 1 h continuously (:mod:`dev_lab.dev.forgefleet`);
* :data:`SUPERVISE_REFUSED` -- the box refusing every supervision cycle (:mod:`dev_lab.supervise.daemon`);
* :data:`SERVER_PRESSURE` -- a SERVER host (never a workstation) critically pressed: disk >= 95 % or memory
  exhausted (:mod:`dev_lab.supervise.components.pressure`, :mod:`dev_lab.dev.hostalarm` for an integrator host);
* :data:`CONSENT_LOCKOUT` -- the consent issuer locked out while NO grant of the user is in flight on it
  (unsolicited); a lockout during the user's own request is :data:`CONSENT_LOCKOUT_SOLICITED`, a digest kind;
* :data:`BACKUP_FAILED` (D289) -- the forge backup of a host failing on two consecutive nights: every night failed
  for weeks as one digest line each, while the off-site copies aged out to none;
* :data:`RELOCK_STUCK` (D216) -- one repo's ops relock failing on :data:`dev_lab.ops.relockwatch.ESCALATE_AFTER`
  consecutive runs, paged once per (repo, cause) (:func:`dev_lab.ops.relockwatch.failures`): forge-a1 failed one
  repo's relock for ~10 h with only a digest line, and its ``pr/relock`` just stopped moving.

The machine's ``[alerts]`` table overrides it: ``page = [kinds]`` adds kinds to paging, ``digest = [kinds]`` moves
kinds out of it (digest wins). Any other kind is digest.

THE PAGING KINDS BUT :data:`RELOCK_STUCK` ARE CONDITIONS (:data:`CONDITIONS`), paged by :meth:`Router.state`: ONCE
on entering the state (after its :data:`HOLD`), ONCE on recovery ("recovered: ..."), never while it persists. Their
open episodes live in ``alert-pages.json`` beside the machine file. :data:`RELOCK_STUCK` is an EVENT whose repeat
its reader suppresses. Every other alert is an EVENT (:meth:`Router.alert`): a page-level one
is sent now, a digest one is appended to ``alert-digest.jsonl`` beside ``forge-alarms.json``.

THE DIGEST IS FLUSHED ONCE A DAY (:meth:`Router.flush`) at the first route at or after ``[alerts] digest_at``
(``"HH:MM <UTC or IANA zone>"``, default :data:`DIGEST_AT`, :func:`digest_at`): every route calls it, and so do the
forge serve tick and each supervision cycle, so a quiet day still flushes yesterday's lines. ONE message per day to
every enabled channel, grouped by kind with its count and its latest subject; an empty day sends nothing. Nothing is
deleted from the record: the forge's own records and the structured stderr lines keep every alert; only the paging is
demoted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Final, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from lab_commons.compute.durable import durable_text
from lab_commons.config import config_path

from dev_lab.supervise.alert import Delivery
from dev_lab.supervise.notice import Notice, host_label
from dev_lab.supervise.verdict import Anomaly, Severity

__all__ = [
    'BACKUP_FAILED',
    'CONDITIONS',
    'CONSENT_LOCKOUT',
    'CONSENT_LOCKOUT_SOLICITED',
    'DIGEST',
    'DIGEST_AT',
    'FLEET_DARK',
    'HEALTH',
    'HEALTH_COMPONENTS',
    'HOLD',
    'PAGE',
    'PAGES',
    'PRESSURE_COMPONENT',
    'RELOCK_STUCK',
    'SERVER_PRESSURE',
    'SUPERVISE_REFUSED',
    'SUPERVISION',
    'Router',
    'anomaly_kind',
    'digest_at',
    'digest_notice',
    'episodes',
    'level',
]  # fmt: skip

#: The two levels.
PAGE: Final = 'page'
DIGEST: Final = 'digest'

#: The paging kinds (module docstring).
HEALTH: Final = 'health'
FLEET_DARK: Final = 'fleet-dark'
SUPERVISE_REFUSED: Final = 'supervise-refused'
SERVER_PRESSURE: Final = 'server-pressure'
CONSENT_LOCKOUT: Final = 'consent-lockout'
BACKUP_FAILED: Final = 'backup-failed'
#: A lockout while the user's own grant is in flight: the user is typing; told in the digest.
CONSENT_LOCKOUT_SOLICITED: Final = 'consent-lockout-solicited'
#: One repo's ops relock failing run after run (D216): an event its reader pages once per (repo, cause).
RELOCK_STUCK: Final = 'relock-stuck'

#: The kinds that are a state with an entry and a recovery (paged by :meth:`Router.state`).
CONDITIONS: Final = frozenset({HEALTH, FLEET_DARK, SUPERVISE_REFUSED, SERVER_PRESSURE, CONSENT_LOCKOUT, BACKUP_FAILED})
#: The default page table; ``[alerts] page``/``digest`` override it.
PAGES: Final = CONDITIONS | {RELOCK_STUCK}
#: How long a condition must hold continuously before it pages. A backup is read once a night: past 20 h the reading
#: is the second night's, whatever the first was retried by hand.
HOLD: Final[Mapping[str, timedelta]] = {
    HEALTH: timedelta(minutes=15),
    FLEET_DARK: timedelta(hours=1),
    BACKUP_FAILED: timedelta(hours=20),
}
#: When the day's digest goes out, unless ``[alerts] digest_at`` declares another (toolchain ledger D191); the one
#: source :data:`dev_lab.supervise.config.DEFAULTS` declares it from (config imports the tomlkit-backed loader, which
#: the light merge door's verbs reaching this module must not).
DIGEST_AT: Final = '08:00 UTC'
#: The key ``digest_at`` replaced (D191: a value carries its unit and zone), refused naming its replacement.
_RETIRED_DIGEST_HOUR: Final = 'digest_hour'
#: ``HH:MM <zone>``: a 24-hour clock time and ``UTC`` or an IANA zone name.
_CLOCK: Final = re.compile(r'(?P<hour>\d{1,2}):(?P<minute>\d{2}) +(?P<zone>\S+)')

_PAGES_NAME: Final = 'alert-pages.json'
_DIGEST_NAME: Final = 'alert-digest.jsonl'
_FLUSHED_NAME: Final = 'alert-digest-flushed.json'

type Send = Callable[[Notice], list[Delivery]]


def _names(alerts: Mapping[str, Any], key: str) -> frozenset[str]:
    found: object = alerts.get(key, ())
    return frozenset(map(str, cast('list[object]', found))) if isinstance(found, (list, tuple)) else frozenset()


def level(kind: str, alerts: Mapping[str, Any]) -> str:
    """*kind*'s level: :data:`DIGEST` when ``[alerts] digest`` names it, else :data:`PAGE` when paged, else digest."""
    if kind in _names(alerts, DIGEST):
        return DIGEST
    return PAGE if kind in PAGES or kind in _names(alerts, PAGE) else DIGEST


def digest_at(alerts: Mapping[str, Any]) -> tuple[int, int, tzinfo]:
    """``[alerts] digest_at`` as ``(hour, minute, zone)``; ``"HH:MM UTC"`` or ``"HH:MM <IANA zone>"``.

    Raises:
        ValueError: the retired ``digest_hour`` is declared, or ``digest_at`` is not a clock time with its zone.

    """
    if _RETIRED_DIGEST_HOUR in alerts:
        msg = (
            f'[alerts] digest_hour = {alerts[_RETIRED_DIGEST_HOUR]!r} is retired (toolchain ledger D191: a time '
            f'carries its zone): write digest_at = "{DIGEST_AT}" (your hour as "HH:MM <UTC or IANA zone>")'
        )
        raise ValueError(msg)
    value: object = alerts.get('digest_at', DIGEST_AT)
    found = _CLOCK.fullmatch(value.strip()) if isinstance(value, str) else None
    msg = f'[alerts] digest_at = {value!r} is not a clock time with its zone: write e.g. digest_at = "{DIGEST_AT}"'
    if found is None:
        raise ValueError(msg)
    try:
        zone: tzinfo = UTC if found['zone'] == 'UTC' else ZoneInfo(found['zone'])
        when = datetime(2000, 1, 1, int(found['hour']), int(found['minute']), tzinfo=zone)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError(msg) from error
    return when.hour, when.minute, zone


def _home() -> Path:
    return config_path().parent


def _read(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return {}
    return cast('dict[str, Any]', found) if isinstance(found, dict) else {}


@dataclass(frozen=True)
class Router:
    """Route each alert by its kind's level: page through *send* now, or record it for the day's digest.

    Attributes:
        alerts: the ``[alerts]`` table (its ``page``, ``digest`` and ``digest_at`` keys).
        send: the single sender -- :meth:`dev_lab.supervise.alert.Notifier.send`, every enabled channel.
        home: where the page episodes and the digest live (default: beside the machine file).

    """

    alerts: Mapping[str, Any]
    send: Send
    home: Path = field(default_factory=_home)

    def alert(self, kind: str, notice: Notice, *, now: datetime | None = None) -> list[Delivery]:
        """One EVENT of *kind*: sent now when it pages, else recorded for the digest (one ``digest`` delivery)."""
        now = now or datetime.now(UTC)
        self.flush(now=now)
        if level(kind, self.alerts) == PAGE:
            return self.send(notice)
        self._record(kind, notice.title, now)
        return [Delivery(DIGEST, ok=True)]

    def state(
        self, kind: str, notice: Notice | None, *, active: bool, key: str = '', now: datetime | None = None
    ) -> list[Delivery]:
        """One reading of the CONDITION *kind*/*key*: paged once on entry (after its hold) and once on recovery.

        A page every channel refused is tried again on the next reading; a digest-level condition is recorded once
        per episode and its recovery is not said.
        """
        now = now or datetime.now(UTC)
        self.flush(now=now)
        ident = f'{kind}:{key}' if key else kind
        path = self.home / _PAGES_NAME
        rows = _read(path)
        row = cast('dict[str, Any] | None', rows.get(ident))
        paged = level(kind, self.alerts) == PAGE
        said: list[Delivery] = []
        if active and notice is not None:
            if not isinstance(row, dict):
                row = {'since': now.isoformat(), 'raised': False, 'title': notice.title, 'host': notice.host}
            held = now - datetime.fromisoformat(str(row['since'])) >= HOLD.get(kind, timedelta())
            if held and not row['raised']:
                if paged:
                    said = self.send(notice)
                    row['raised'] = bool(not said or any(one.ok for one in said))
                else:
                    self._record(kind, notice.title, now)
                    said, row['raised'] = [Delivery(DIGEST, ok=True)], True
            rows[ident] = row
        elif not active and isinstance(row, dict):
            if row.get('raised') and paged:
                said = self.send(_recovered(row, now))
                if said and not any(one.ok for one in said):
                    return said  # the recovery is said again on the next reading
            del rows[ident]
        else:
            return said
        path.parent.mkdir(parents=True, exist_ok=True)
        durable_text(path, json.dumps(rows, sort_keys=True))
        return said

    def settle(self, prefix: str, reading: set[str], *, now: datetime | None = None) -> list[Delivery]:
        """Recover every open condition whose key starts with *prefix* and whose ``kind:key`` *reading* lacks."""
        said: list[Delivery] = []
        for kind in sorted(CONDITIONS):
            for key in episodes(kind, self.home):
                if key.startswith(prefix) and f'{kind}:{key}' not in reading:
                    said += self.state(kind, None, active=False, key=key, now=now)
        return said

    def _record(self, kind: str, subject: str, now: datetime) -> None:
        path = self.home / _DIGEST_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as out:
            out.write(json.dumps({'at': now.isoformat(), 'kind': kind, 'subject': subject}, sort_keys=True) + '\n')

    def flush(self, *, now: datetime | None = None) -> list[Delivery]:
        """Send the day's digest once, at or after the declared hour; an empty day marks the day and sends nothing."""
        hour, minute, zone = digest_at(self.alerts)
        local = (now or datetime.now(UTC)).astimezone(zone)
        day = local.date().isoformat()
        mark = self.home / _FLUSHED_NAME
        if (local.hour, local.minute) < (hour, minute) or _read(mark).get('day') == day:
            return []
        path = self.home / _DIGEST_NAME
        lines = path.read_text(encoding='utf-8').splitlines() if path.is_file() else []
        said: list[Delivery] = []
        if lines:
            said = self.send(digest_notice(map(json.loads, filter(None, lines)), day=day, host=host_label()))
            if said and not any(one.ok for one in said):
                return said  # every channel refused: the lines stay for the next route
            rest = path.read_text(encoding='utf-8').splitlines()[len(lines) :]  # lines appended meanwhile stay
            durable_text(path, ''.join(f'{one}\n' for one in rest))
        mark.parent.mkdir(parents=True, exist_ok=True)
        durable_text(mark, json.dumps({'day': day}))
        return said


#: Supervision's components whose failure is a core service/site/Gitea health check failing (:data:`HEALTH`).
HEALTH_COMPONENTS: Final = ('http_health', 'shell_probe')
#: The prefix of supervision's own condition keys, so its recovery never closes another reader's episode.
SUPERVISION: Final = 'supervise:'
#: Supervision's host-pressure component: supervision runs on a SERVER, so its critical row is :data:`SERVER_PRESSURE`.
PRESSURE_COMPONENT: Final = 'host_pressure'


def anomaly_kind(anomaly: Anomaly) -> str:
    """The alert kind of one supervision anomaly (its ``source`` is ``<component>.<kind>``).

    A health check is :data:`HEALTH`; a CRITICAL host pressure is :data:`SERVER_PRESSURE` (supervision runs on a
    server, never a workstation); every other anomaly is its own source, a digest kind unless ``[alerts] page`` says.
    """
    component = anomaly.source.split('.', 1)[0]
    if component in HEALTH_COMPONENTS:
        return HEALTH
    if component == PRESSURE_COMPONENT and anomaly.severity is Severity.CRITICAL:
        return SERVER_PRESSURE
    return anomaly.source


def episodes(kind: str, home: Path | None = None) -> tuple[str, ...]:
    """The keys of *kind*'s open episodes, so a caller can recover the ones its reading no longer reports."""
    prefix = f'{kind}:'
    rows = _read((home or _home()) / _PAGES_NAME)
    return tuple(ident.removeprefix(prefix) for ident in rows if ident.startswith(prefix))


def digest_notice(rows: Iterable[Mapping[str, Any]], *, day: str, host: str = '') -> Notice:
    """ONE digest: each kind with its count and its latest subject, the most frequent first."""
    counts: dict[str, int] = {}
    latest: dict[str, str] = {}
    for row in rows:
        kind = str(row.get('kind', ''))
        counts[kind] = counts.get(kind, 0) + 1
        latest[kind] = str(row.get('subject', ''))
    total = sum(counts.values())
    order = sorted(counts, key=lambda kind: (-counts[kind], kind))
    return Notice(
        title=f'daily digest {day}: {total} alert(s) of {len(counts)} kind(s)',
        severity=Severity.INFO,
        host=host,
        findings=tuple(f'{kind}: {counts[kind]} -- latest: {latest[kind]}' for kind in order),
        findings_title='alerts recorded since the last digest, by kind',
    )


def _recovered(row: Mapping[str, Any], now: datetime) -> Notice:
    return Notice(
        title=f'recovered: {row.get("title", "")}',
        severity=Severity.INFO,
        host=str(row.get('host', '')),
        since=str(row.get('since', '')),
        last=now.isoformat(),
        findings=('the condition no longer holds',),
    )


__provenance__ = ('original',)

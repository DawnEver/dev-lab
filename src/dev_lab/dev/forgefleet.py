"""A DARK FLEET IS AN ALARM, ONCE PER EPISODE -- a platform or a resource with no live host, or a tick serving nothing.

Ada 2026-10-25..27: every host's tick ran with every repo unserved in each account's machine file, so nothing was
claimed and no card published; ``forge queue`` printed STALE per host, and no alarm reached anyone for two days
(HPC use fell from 67% to 1%). A per-host STALE line is read only by whoever runs the queue; a platform with NO
live host is a fact any serving host can see on the forge and must sound (:func:`watch`), and a tick that serves
nothing because the family binds no role of its ``[deploy]`` repos to it says so itself (:func:`serve_off`).

A RESOURCE GOES DARK THE SAME WAY (:func:`dark_resources`, user ruling 2026-10-28): two workstations stale for days
still read ``jmag = 1`` in the queue while the platform itself stayed lit by another host. A stale card supplies
nothing (:func:`dev_lab.dev.forgeprovides.supplied`), so a tool whose every provider is stale has no supply at all.
The cards watched are the ones the serve READS (:func:`dev_lab.dev.forgehosts.serving_cards`): a seat the family binds
no role to (a research account) stopped serving by ruling, and its last card never makes anything dark.

A DARK PLATFORM PAGES (user ruling, toolchain ledger 2026-12-10): it is read every tick as a ``fleet-dark``
condition, and :mod:`dev_lab.supervise.alertlevel` pages it once after an hour dark and once on recovery.

ONE ALARM PER EPISODE (the other fleet alarms): an episode starts when the condition first holds and ends when it no
longer does (a host of the platform ticks again; the tick serves a repo). The open episodes live in ``forge-
fleet.json`` beside the machine file; inside one nothing is raised again, whatever the alarm channel's own repeat
window.

A DEAD SERVER SUPERVISOR IS SOUNDED FROM ELSEWHERE (:func:`watch_servers`, 2026-12-07): forge-a1's supervisor stopped
cycling right after its own dev-lab upgrade and its card said STALE for 10.8 days to nobody, because a card is read
only by whoever runs ``opsserver all card`` -- and a dead supervisor cannot alarm about itself. So the elected poller
of every serving host's tick reads each ``[[server]]`` card its machine file declares
(:mod:`dev_lab.dev.opsserver`); one stale past :data:`~dev_lab.supervise.card.STALE_CYCLES` of its own intervals
opens an episode raising ONE ``fleet`` alarm -- the server, its last cycle, its last event, and the door (the ops
session, then the ops door's restart of the supervisor unit) -- and the episode's close raises one more saying it
recovered. A card that cannot be read is said and judged on a later tick; it neither opens nor closes an episode.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final

from lab_commons.compute.durable import durable_text, read_table
from lab_commons.config import config_path
from lab_commons.log import emit

from dev_lab.dev.forgealarm import FLEET, Alarm
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgeprovides import supplied
from dev_lab.dev.opsserver import Server, declared_servers
from dev_lab.ops.installunits import SUPERVISE
from dev_lab.supervise import card as status_card
from dev_lab.supervise.alertlevel import FLEET_DARK
from dev_lab.supervise.transport import fetch_json, https_only

__all__ = ['dark_platforms', 'dark_resources', 'serve_off', 'stale_supervisor', 'watch', 'watch_servers']

_CARD_TIMEOUT_S: Final = 15


def _state() -> Path:
    return config_path().parent / 'forge-fleet.json'


def _episode(key: str, *, on: bool, raise_: Callable[[], object], close: Callable[[], object] | None = None) -> bool:
    """Open *key*'s episode (raising once) while *on*; close it when not (calling *close*, if any). Returns *on*."""
    path = _state()
    open_ = dict(read_table(path))
    if on and key not in open_:
        raise_()
        open_[key] = 'open'
    elif not on and key in open_:
        if close is not None:
            close()
        del open_[key]
    else:
        return on
    durable_text(path, json.dumps(open_))
    return on


def dark_platforms(cards: Iterable[HostCard], now: datetime) -> dict[str, tuple[str, ...]]:
    """Each platform whose every card is stale, with those hosts; a platform with one live host is not dark."""
    hosts: dict[str, list[HostCard]] = {}
    for card in cards:
        hosts.setdefault(card.platform, []).append(card)
    return {
        platform: tuple(sorted(card.host for card in group))
        for platform, group in hosts.items()
        if all(card.stale(now) for card in group)
    }


def dark_resources(cards: Iterable[HostCard], now: datetime) -> dict[str, tuple[str, ...]]:
    """Each tool some card's probe found whose every such card is stale, with those hosts: declared, never supplied."""
    cards = tuple(cards)
    holders: dict[str, list[HostCard]] = {}
    for card in cards:
        for name in card.tools_present():
            holders.setdefault(name, []).append(card)
    return {
        name: tuple(sorted(card.host for card in group))
        for name, group in sorted(holders.items())
        if not any(name in supplied(card, now) for card in group)
    }


def watch(cards: Iterable[HostCard], now: datetime, *, alarm: Callable[[Alarm], object], repo: str) -> None:
    """Read each platform's darkness every tick (:data:`FLEET_DARK`); alarm once per resource going dark."""
    cards = tuple(cards)
    dark = dark_platforms(cards, now)
    for platform in sorted({card.platform for card in cards}):
        hosts = dark.get(platform, ())
        subject = f'every {platform} host is stale: nothing serves {platform} work'
        body = f'{", ".join(hosts)}: no tick published -- check `serve` in each ~/.config/lab-commons/config.toml'
        # A CONDITION READ EVERY TICK: the router pages it after an hour dark and once on recovery (ruling 2026-12-10).
        alarm(Alarm(FLEET_DARK, repo, subject, body, about=platform, cleared=not hosts))
    dark_tools = dark_resources(cards, now)
    for name in sorted({tool for card in cards for tool in card.tools_present()}):
        hosts = dark_tools.get(name, ())
        subject = f'no host supplies {name}: every host providing it is stale'
        body = (
            f'{", ".join(hosts)}: no tick published, so their {name} is no supply -- restart serve there or retire them'
        )
        _episode(f'dark-resource:{name}', on=bool(hosts), raise_=lambda s=subject, b=body, n=name: alarm(
            Alarm(FLEET, repo, s, b, about=n)
        ))  # fmt: skip


def stale_supervisor(server: Server, found: Mapping[str, Any], now: datetime) -> str:
    """Why *server*'s supervisor is dead -- its card *found* stale -- with the door; ``''`` while it cycles."""
    if not status_card.is_stale(found, now):
        return ''
    error = found.get('last_error') or {}
    event = f'{error.get("at")} {error.get("source")}: {error.get("message")}' if error else 'none recorded'
    return (
        f'last cycle {found["at"]} (interval {found["interval_s"]} s, stale past {status_card.STALE_CYCLES}); '
        f'dev-lab {found.get("dev_lab") or "unknown"}; last event: {event}; last upgrade: '
        f'{json.dumps(found.get("upgrade"), sort_keys=True)}\n'
        f'door: python -m dev_lab.dev.sshhold open {server.target} --hours 1 --code <code>, read '
        f'python -m dev_lab.dev.opsserver {server.name} logs {SUPERVISE}, then '
        f'python -m dev_lab.dev.opsserver {server.name} restart {SUPERVISE}'
    )


def _fetch_card(url: str) -> tuple[int, object, str]:
    return fetch_json(https_only, url, _CARD_TIMEOUT_S)


def watch_servers(
    file: Mapping[str, Any],
    now: datetime,
    *,
    alarm: Callable[[Alarm], object],
    repo: str,
    say: Callable[[str], None],
    fetch: Callable[[str], tuple[int, object, str]] = _fetch_card,
) -> None:
    """Alarm once per declared server whose supervisor stopped cycling; once more when it cycles again.

    *file* is the machine file (its ``[[server]]`` tables); a server declaring no ``status`` card is not watched.
    """
    for server in declared_servers(file).values():
        if not server.status:
            continue
        status, body, detail = fetch(server.status)
        if status != HTTPStatus.OK or not isinstance(body, dict) or 'at' not in body or 'interval_s' not in body:
            say(f'[serve] {server.name}: its status card was not read ({status or "no answer"}: {detail})')
            continue
        why = stale_supervisor(server, body, now)
        subject = f'{server.name}: its supervisor stopped cycling at {body["at"]}'
        back = f'{server.name}: its supervisor cycles again (last cycle {body["at"]})'
        _episode(f'supervisor:{server.name}', on=bool(why), raise_=lambda s=subject, w=why, n=server.name: alarm(
            Alarm(FLEET, repo, s, w, about=f'supervisor:{n}')
        ), close=lambda b=back, n=server.name: alarm(
            Alarm(FLEET, repo, b, 'the stale-supervisor episode is closed', about=f'supervisor-back:{n}')
        ))  # fmt: skip


def serve_off(serves: Mapping[str, bool], account: str, *, alarm: Callable[[Alarm], object], repo: str) -> bool:
    """Whether a tick of *account* serves nothing (the family binds no role of *serves* to it); says so loudly.

    The line is written every tick; the alarm once per episode, closed by a tick that serves a repo.
    """
    off = bool(serves) and not any(serves.values())
    if off:
        emit(
            f'[tick] ALARM {account} serves nothing: the family binds no role of {", ".join(sorted(serves))} here',
            err=True,
        )
    subject = f'{account} serves nothing: the family binds no role of its [deploy] repos to it'
    body = (
        "add the repos the family binds to this account's grant role to its [deploy] repos, or bind them in the "
        "family layer's [roles.<forge>] (dev_lab.dev.roles)"
    )
    return _episode(f'serve-off:{account}', on=off, raise_=lambda: alarm(
        Alarm(FLEET, repo, subject, body, about=f'serve-off:{account}')
    ))  # fmt: skip


__provenance__ = ('original',)

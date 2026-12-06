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

ONE ALARM PER EPISODE: an episode starts when the condition first holds and ends when it no longer does (a host of
the platform ticks again; the tick serves a repo). The open episodes live in ``forge-fleet.json`` beside the
machine file; inside one nothing is raised again, whatever the alarm channel's own repeat window.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path

from lab_commons.compute.durable import durable_text, read_table
from lab_commons.config import config_path
from lab_commons.log import emit

from dev_lab.dev.forgealarm import FLEET, Alarm
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgeprovides import supplied

__all__ = ['dark_platforms', 'dark_resources', 'serve_off', 'watch']


def _state() -> Path:
    return config_path().parent / 'forge-fleet.json'


def _episode(key: str, *, on: bool, raise_: Callable[[], object]) -> bool:
    """Open *key*'s episode (raising once) while *on*; close it when not. Returns *on*."""
    path = _state()
    open_ = dict(read_table(path))
    if on and key not in open_:
        raise_()
        open_[key] = 'open'
    elif not on and key in open_:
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
    """Alarm once per platform going dark; close its episode when a host of it ticks again."""
    cards = tuple(cards)
    dark = dark_platforms(cards, now)
    for platform in sorted({card.platform for card in cards}):
        hosts = dark.get(platform, ())
        subject = f'every {platform} host is stale: nothing serves {platform} work'
        body = f'{", ".join(hosts)}: no tick published -- check `serve` in each ~/.config/lab-commons/config.toml'
        _episode(f'dark:{platform}', on=bool(hosts), raise_=lambda s=subject, b=body, p=platform: alarm(
            Alarm(FLEET, repo, s, b, about=p)
        ))  # fmt: skip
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

"""The forge queue's VIEW AS TEXT -- the lines ``python -m dev_lab.dev.forge queue`` prints for a human.

:func:`dev_lab.dev.forgequeue.view` reads the forge into one JSON-shaped mapping; :func:`render` turns that mapping
into the queue, the runs in flight, the host cards (stale ones with why; one live only through its held tick
with its holder and its own stale tick), unbound seats, idle origin branches and
the starved candidates. Pure over its argument: it reads nothing and posts nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from lab_commons.compute.priority import Priority
from lab_commons.compute.serves import EVERY, Serves

from dev_lab.dev import forgerunshow
from dev_lab.dev.branchactivity import UNKNOWN
from dev_lab.dev.forgehosts import RETIRE
from dev_lab.dev.tickholder import span

__all__ = ['render']

#: How a stale card reads: the host stopped publishing, and these are why a host stops.
_STALE = '  STALE (no tick published: host down, cron line gone, or its forge credential refused -- see its cron log)'


def _stale(host: Mapping[str, Any], now: str) -> str:
    """Why a card is stale: the tick its cron line found holding the host when one said so, else :data:`_STALE`."""
    if not host['stale']:
        return ''
    if not (held := host.get('held')):
        return _STALE
    age = span((datetime.fromisoformat(now) - datetime.fromisoformat(held['since'])).total_seconds())
    return f'  tick held {age} in {held["phase"]} (pid {held["pid"]} since {held["since"]})'


def _held_only(host: Mapping[str, Any], now: str) -> str:
    """A card live only through its held tick: the holder, and the age of its own tick -- not serving this repo."""
    if not host.get('held_only'):
        return ''
    held = host['held']
    age = span((datetime.fromisoformat(now) - datetime.fromisoformat(host['ticked'])).total_seconds())
    return (
        f'  held since {held["since"]} in {held["phase"]} (seen {held["seen"]}); '
        f'own tick {age} ago: alive, not serving this repo'
    )


def _amounts(resources: Mapping[str, float] | str) -> str:
    if isinstance(resources, str):  # a whole-scope lease: 'all'
        return resources
    return ','.join(f'{name}={amount:g}' for name, amount in sorted(resources.items()))


def _holds(host: Mapping[str, Any]) -> str:
    """What a card holds; a STALE card's claims are unrenewed, so each is retaken once its lease lapses."""
    held = ', '.join(host['holds']) or 'nothing'
    return f'{held} (unrenewed: retaken once its lease lapses)' if host['stale'] and host['holds'] else held


def _flying(row: Mapping[str, Any]) -> str:
    """One in-flight line; a run that lost ids names the whole command that reads them."""
    progress = row['progress'] or 'no progress posted'
    door = f' -- read them: {forgerunshow.show_command(row["sha"])}' if forgerunshow.RERUN.search(progress) else ''
    return f'  {row["candidate"]}  {row["owner"]} ({row["login"]})  {progress}{door}'


def _idle(hours: float | None) -> str:
    """A branch's idle time; :data:`~dev_lab.dev.branchactivity.UNKNOWN` when the forge could not date it (#1433)."""
    return UNKNOWN if hours is None else f'{hours:.0f} h'


def render(view_: Mapping[str, Any]) -> list[str]:
    """The view as the lines a human reads."""
    lines = [f'forge time {view_["now"]}', '', 'queue (highest score first; * = a host orders it first):']
    lines.append(f'  {"class":<12} {"value":>8} {"cost_h":>7} {"score":>9} {"wait_h":>7}  candidate -- blocked')
    lines += [
        f'  {r["class"]:<12} {r["value"]:>8.1f} {r["cost_h"]:>7.2f} {r["score"]:>9.2f} {r["wait_h"]:>7.1f}  '
        f'{r["candidate"]} -- {r["blocked"] or "claimable"}'
        + (f'  * priority on {", ".join(r["priority"])}' if r.get('priority') else '')
        for r in view_['queue']
    ] or ['  (empty)']
    lines += ['', 'in flight:']
    lines += [_flying(r) for r in view_['in_flight']] or ['  (none)']
    lines += ['', 'hosts:']
    lines += [
        line
        for h in view_['hosts']
        for line in (
            (
                f'  {h["host"]:<20} {h["platform"]:<8} ticked {h["ticked"]}'
                f'{_stale(h, view_["now"])}{_held_only(h, view_["now"])}  '
                f'supply {"none (stale)" if h["stale"] else _amounts(h["supply"])}  holds {_holds(h)}'
            ),
            *([f'    running {", ".join(h["running"])}'] if h.get('running') else []),
            *([f'    priority {Priority.of(h["priority"]).text()}'] if any(h.get('priority', {}).values()) else []),
            *([f'    serves {Serves(h["serves"]).text()}'] if h.get('serves', EVERY) != EVERY else []),
            *(f'    ALARM {a["kind"]}: {a["subject"]} -- {a["body"]}' for a in h.get('alarms', ())),
        )
    ] or ['  (no host has published a card)']
    if view_.get('unbound'):
        lines += ['', 'unbound seats (the family binds no role of this repo to them: their cards are not read):']
        lines += [f'  {host} -- retire its card: {RETIRE} {host}' for host in view_['unbound']]
    lines += ['', 'origin branches (undeclared, idle past the grace):']
    lines += [
        f'  {b["action"]:<9} {b["ref"]}  {b["sha"][:12]}  {b["rule"]}, idle {_idle(b["idle_h"])}'
        for b in view_.get('branches', ())
    ] or ['  (none)']
    lines += ['', 'starved:']
    lines += [f'  {r["candidate"]} waited {r["wait_h"]:.1f} h -- {r["blocked"]}' for r in view_['starved']] or [
        '  (none)'
    ]
    return lines


# split from forgequeue at the module-size band: the queue view as text (2026-12-03)
__provenance__ = ('original',)

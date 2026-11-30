"""SEAT-LANE-CENSUS: each seat's live sessions, their worktrees and running subagents, published with a heartbeat.

v1 #1 (comment 57524): the forge saw only posts and pushes, so a lane that had not pushed was invisible, ``worktrees``
listed one checkout on its own host, and nothing counted a session's subagents -- a seat below its width, or a
session idle at a prompt, waited for a human to notice. Now:

* SESSIONS come from their own hooks (:mod:`dev_lab.dev.sessionpulse`): state (``busy``/``idle`` since when), and
  running subagents -- or, for a harness that fires no subagent start, the cause by name. A session whose last
  event is older than :data:`LIVE_S` is counted ``silent`` (ended without a SessionEnd, or idle past the horizon),
  never listed as live.
* WORKTREES are every linked worktree of every checkout the machine file declares (``[repos]``), each owned by its
  tip's ``Lab-Session`` (:func:`dev_lab.dev.labsession.holder`); one no live session holds is listed ``unowned``.
* THE CARD (:func:`card`) is one comment marked ``<!-- lab-commons:seat:<seat> -->`` on the thread the machine file
  declares as ``[forgefeed] census = "<forge>/<owner>/<repo>#<n>"`` (e.g. a family's ``forge hosts`` issue), edited
  in place (:func:`dev_lab.dev.forgepulls.comment_upsert`) by the machine hearer every tick (:func:`tick`). The seat
  is the declared machine name (:func:`dev_lab.dev.native_session.machine_name`); sessions go by their display
  names; a worktree by its directory name and branch -- never a path. A PUBLIC repository is refused by name.
* ``python -m dev_lab.dev.forgefeed census`` prints the same census locally, with the last publish's outcome.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons.config import section

from dev_lab.dev import labsession, native_session, sessionpulse
from dev_lab.dev.checkout import git_out
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgepulls import ListingIncomplete, Marker, comment_upsert
from dev_lab.dev.forgethreads import feed_dir, read_json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_lab.dev.forgework import Client

__all__ = ['LIVE_S', 'Census', 'Lane', 'card', 'census', 'census_target', 'last_publish', 'lines', 'tick', 'worktrees']

#: A session whose newest event is older than this is ``silent``, not live (a day: an overnight idle still shows).
LIVE_S: Final = 24 * 3600
#: The machine file key naming the thread the card is published on.
KEY: Final = 'census'
_DOOR: Final = 'declare [forgefeed] census = "<forge>/<owner>/<repo>#<n>" in the machine file (e.g. forge hosts)'


@dataclass(frozen=True)
class Lane:
    """One linked worktree: the ``[repos]`` key of its checkout, its directory name, branch and holder."""

    repo: str
    name: str
    branch: str
    holder: str = ''


@dataclass(frozen=True)
class Census:
    """One seat's census at *at*: its live sessions (with their lanes), unowned lanes and silent sessions."""

    seat: str
    at: float
    sessions: tuple[dict[str, object], ...] = ()
    unowned: tuple[Lane, ...] = ()
    silent: int = 0
    unreadable: tuple[str, ...] = field(default=())


def _iso(at: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(at)) if at else ''


def worktrees(repos: Mapping[str, object]) -> tuple[tuple[Lane, ...], tuple[str, ...]]:
    """``(lanes, unreadable)``: each declared checkout's linked worktrees, and each checkout git could not list."""
    lanes: list[Lane] = []
    unreadable: list[str] = []
    for key, raw in sorted(repos.items()):
        root = Path(str(raw))
        listed = git_out(root, 'worktree', 'list', '--porcelain') if root.is_dir() else None
        if listed is None:
            unreadable.append(key)
            continue
        for block in listed.strip().split('\n\n')[1:]:  # the first entry is the main checkout, never a lane
            rows = {name: value for name, _, value in (line.partition(' ') for line in block.splitlines())}
            branch = rows.get('branch', '').removeprefix('refs/heads/')
            holder = (labsession.holder(root, branch) or '') if branch else ''
            lanes.append(Lane(key, Path(rows.get('worktree', '')).name, branch or '(detached)', holder))
    return tuple(lanes), tuple(unreadable)


def census(*, now: float | None = None, repos: Mapping[str, object] | None = None, seat: str | None = None) -> Census:
    """The census of this machine: live session pulses joined with the declared checkouts' worktrees by holder."""
    clock = time.time() if now is None else now
    held = cast('Mapping[str, object]', section('repos') or {}) if repos is None else repos
    lanes, unreadable = worktrees(held)
    pulses = sessionpulse.pulses()
    live = [p for p in pulses if p.state != 'ended' and clock - p.last <= LIVE_S]
    machine = native_session.machine_name() if seat is None else seat
    among = [p.identity for p in live if p.identity]
    rows: list[dict[str, object]] = []
    for pulse in live:
        named = native_session.display_name(pulse.identity, machine, among) if pulse.identity else pulse.native
        mine = [lane for lane in lanes if pulse.identity and lane.holder == pulse.identity]
        rows.append({
            'session': named,
            'state': pulse.state,
            'idle_since': _iso(pulse.idle_since),
            'subagents': pulse.subagents,
            'subagents_unsupported': sessionpulse.unsupported(pulse.identity) if pulse.subagents is None else '',
            'worktrees': [f'{lane.repo}:{lane.name} ({lane.branch})' for lane in mine],
        })  # fmt: skip
    owners = set(among)
    unowned = tuple(lane for lane in lanes if lane.holder not in owners)
    silent = sum(1 for p in pulses if p.state != 'ended') - len(live)
    return Census(machine, clock, tuple(rows), unowned, silent, unreadable)


def _lanes(row: Mapping[str, object]) -> list[str]:
    """A session row's worktrees, as the census wrote them."""
    held = row['worktrees']
    return [str(lane) for lane in cast('list[object]', held)] if isinstance(held, list) else []


def _summary(found: Census) -> str:
    busy = sum(1 for row in found.sessions if row['state'] == 'busy')
    agents = sum(int(n) for row in found.sessions if isinstance(n := row['subagents'], int))
    lanes = sum(len(_lanes(row)) for row in found.sessions) + len(found.unowned)
    return (
        f'seat {found.seat} at {_iso(found.at)}: {len(found.sessions)} live session(s) ({busy} busy), '
        f'{agents} running subagent(s), {lanes} worktree(s) ({len(found.unowned)} unowned), {found.silent} silent'
    )


def lines(found: Census) -> list[str]:
    """The census as text, one line per session and per unowned worktree."""
    said = [_summary(found)]
    for row in found.sessions:
        count = row['subagents'] if row['subagents'] is not None else f'n/a ({row["subagents_unsupported"]})'
        since = f' since {row["idle_since"]}' if row['idle_since'] else ''
        lanes = ', '.join(_lanes(row)) or 'no worktree'
        said.append(f'  {row["session"]}: {row["state"]}{since}; subagents {count}; {lanes}')
    said += [f'  unowned: {lane.repo}:{lane.name} ({lane.branch})' for lane in found.unowned]
    said += [f'  unreadable checkout: [repos] {key}' for key in found.unreadable]
    return said


def card(found: Census) -> str:
    """The comment body: the summary line, then the census as one JSON block a reader parses."""
    raw = {
        'seat': found.seat, 'at': _iso(found.at), 'sessions': list(found.sessions),
        'unowned': [f'{lane.repo}:{lane.name} ({lane.branch})' for lane in found.unowned],
        'silent': found.silent, 'unreadable': list(found.unreadable),
    }  # fmt: skip
    return f'**{_summary(found)}**\n\n```json\n{json.dumps(raw, indent=1)}\n```'


def census_target(table: Mapping[str, object] | None = None) -> tuple[Forge, int]:
    """The thread ``[forgefeed] census`` names.

    Raises:
        LookupError: none is declared, or the value is no ``<forge>/<owner>/<repo>#<n>`` (named, with the door).

    """
    held = cast('Mapping[str, object]', section('forgefeed') or {}) if table is None else table
    declared = str(held.get(KEY) or '')
    repo, _, number = declared.rpartition('#')
    parts = repo.split('/')
    if len(parts) != len(('forge', 'owner', 'repo')) or not all(parts) or not number.isdigit():
        msg = f'SEAT-LANE-CENSUS: no census thread is declared ({declared or "none"}); door: {_DOOR}'
        raise LookupError(msg)
    return Forge(parts[0], parts[1], parts[2]), int(number)


def _outcome() -> Path:
    return feed_dir() / 'census.json'


def tick(clients: Callable[[Forge], Client], *, now: float | None = None) -> str:
    """Publish this seat's card on the declared thread; the outcome (or the refusal, named) is kept and returned."""
    clock = time.time() if now is None else now
    try:
        forge, number = census_target()
        client = clients(forge)
        repo = client.call('GET', client.repo)
        if not (isinstance(repo, dict) and cast('dict[str, object]', repo).get('private') is True):
            said = f'refused: {forge.identity} is public and a census names sessions; door: {_DOOR} on a private repo'
        else:
            found = census(now=clock)
            action, _ = comment_upsert(client, number, kind=Marker.SEAT, key=found.seat, text=card(found))
            said = f'{action} on {forge.identity}#{number}'
    except (LookupError, OSError, ValueError, ListingIncomplete) as failed:
        said = f'not published: {failed}'
    _outcome().parent.mkdir(parents=True, exist_ok=True)
    _outcome().write_text(json.dumps({'at': clock, 'said': said}), encoding='utf-8')
    return said


def last_publish() -> str:
    """The last tick's outcome as one line, or that no tick published yet."""
    kept = cast('dict[str, object]', read_json(_outcome()))
    at = kept.get('at')
    if not isinstance(at, int | float):
        return 'card: no hearer tick has published a census yet (python -m dev_lab.dev.forgefeed start)'
    return f'card: {kept.get("said")} at {_iso(float(at))}'

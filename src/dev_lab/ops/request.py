"""THE ONE PARSER of a break-glass request: every field typed and bounded before any state is read or code spent.

A request is one JSON line ``{"action": ..., ...}`` (:mod:`dev_lab.ops.breakglass`). Everything a client could get
wrong is refused HERE as :class:`Malformed`, so the role's own code never sees an unchecked field -- and an internal
failure deeper down is never mistaken for, or relabeled as, a bad request.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, cast

__all__ = [
    'ACTIONS',
    'BOUNDS_JUDGED',
    'FOLLOW_DOOR',
    'FOLLOW_LINE',
    'Ack',
    'Malformed',
    'Merge',
    'Open',
    'Promote',
    'Request',
    'Status',
    'follow_unreported',
    'parse',
    'server_version',
    'version_line',
]

#: Every action the role answers.
ACTIONS: Final = ('open', 'merge', 'promote', 'close', 'ack', 'status', 'follow')
_SHA: Final = re.compile(r'^[0-9a-f]{40}([0-9a-f]{24})?$')

#: The words a ``status`` answer carries when it judged a preflight's bounds; a server that ignores params lacks them.
BOUNDS_JUDGED: Final = 'bounds judged by the ceilings'


def version_line(version: str, params: object = None) -> str:
    """The line naming the dev-lab sha a server runs (``unknown`` when none is recordable) and any bounds judged."""
    said = f'break-glass server runs dev-lab {version or "unknown"}'
    return f'{said}; {BOUNDS_JUDGED}: {json.dumps(params, sort_keys=True)}' if params is not None else said


#: A seat's door to a host whose follow lags (break-glass server, consent issuer): its follow installs only the tip of
#: ``[ops.upgrade] follow`` (the trunk), so the door moves that ref -- a plain ``ci.yml`` dispatch on integration (a
#: smoke or ``pr`` dispatch skips promote), whose promote job runs ``integrate promote`` when every part passes -- and
#: the follow timer installs it. A seat's step, never a host command handed to the user (D231); the ruleset refuses a
#: seat's own push of the trunk.
FOLLOW_DOOR: Final = (
    'run ci.yml on the integration branch with no inputs: `python -m dev_lab.dev.netverb -- gh workflow run ci.yml '
    '--ref <integration branch>`; its promote job (`integrate promote --newest`) moves the trunk the follow tracks '
    'once every part passes, and the follow timer installs it within one schedule'
)


#: The marker of the ``status`` line carrying the upgrade-follow report (:mod:`dev_lab.ops.breakglassfollow`).
FOLLOW_LINE: Final = 'follow: '


def follow_unreported(said: str, action: str) -> str:
    """The line naming a ``status`` answer that carries no follow report (an older server) and the seat's door to it.

    The follow installs only the tip of ``[ops.upgrade] follow``, so re-running it on a server already at that tip
    installs nothing (2026-12-14: a host restart of the follow left forge-a1 on the same sha, its ref ``main`` not yet
    carrying the report). The door is the promote that moves the ref; the follow timer then installs it -- a seat's
    step, never the user's (D231).
    """
    if action != 'status' or any(row.startswith(FOLLOW_LINE) for row in said.splitlines()):
        return ''
    return (f'\n[breakglass] FOLLOW-UNREPORTED: the server (dev-lab {server_version(said)}) predates the follow '
            'report, so its upgrade lag is unknown here; its follow installs only the tip of [ops.upgrade] follow, '
            f'so re-running the follow changes nothing while that ref predates the report. Door: {FOLLOW_DOOR}; '
            'from then on `breakglass status` reports the follow and `breakglass follow` re-runs it')  # fmt: skip


_RUNS: Final = re.compile(r'break-glass server runs dev-lab ([0-9a-f]{7,64}|unknown)')


def server_version(said: str) -> str:
    """The dev-lab sha a server's answer names (:func:`version_line`); ``unknown`` when it names none (too old)."""
    found = _RUNS.search(said)
    return found.group(1) if found else 'unknown'


class Malformed(ValueError):
    """The request is not one the role can read; the message names the field."""


@dataclass(frozen=True)
class Open:
    """``open``: the ``breakglass.wave`` consent credential (:mod:`dev_lab.ops.consent`); its params are the bounds."""

    credential: dict[str, Any]


@dataclass(frozen=True)
class Merge:
    """``merge``: which PR, at which head, why -- and *at*, the EXACT commit that lands.

    *at* is the head or its ancestor, landed as a merge commit of that very sha; ``''``: the forge's own PR merge.
    """

    repo: str
    pr: int
    head: str
    reason: str
    at: str = ''

    @property
    def landed(self) -> str:
        """The commit this merge lands: *at* when named, else the head itself."""
        return self.at or self.head


@dataclass(frozen=True)
class Promote:
    """``promote``: which repository's trunk moves to which integration commit, and why."""

    repo: str
    sha: str
    reason: str


@dataclass(frozen=True)
class Ack:
    """``ack``: which wave (``''`` = the oldest unacknowledged), and who acknowledges it."""

    id: str
    by: str


@dataclass(frozen=True)
class Status:
    """``status``: optionally the wave bounds a preflight asks the ceilings to judge (``None`` = none)."""

    params: dict[str, Any] | None


@dataclass(frozen=True)
class Request:
    """One parsed request: its action and that action's fields (``None`` for ``close`` and ``follow``)."""

    action: str
    fields: Open | Merge | Promote | Ack | Status | None


def _str(data: dict[str, Any], key: str, *, required: bool = True) -> str:
    value = data.get(key, '' if not required else None)
    if not isinstance(value, str) or (required and not value.strip()):
        msg = f'{key} must be a non-empty string'
        raise Malformed(msg)
    return value.strip()


def _int(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        msg = f'{key} must be a positive integer'
        raise Malformed(msg)
    return value


def _sha(data: dict[str, Any], key: str) -> str:
    sha = _str(data, key)
    if not _SHA.match(sha):
        msg = f'{key} must be a full commit sha'
        raise Malformed(msg)
    return sha


def _open(data: dict[str, Any]) -> Open:
    credential = data.get('credential')
    if not isinstance(credential, dict):
        msg = 'credential must be the breakglass.wave consent credential (a JSON object)'
        raise Malformed(msg)
    return Open(credential)


def _merge(data: dict[str, Any]) -> Merge:
    head = _sha(data, 'head')
    at = _sha(data, 'at') if 'at' in data else ''
    return Merge(_str(data, 'repo'), _int(data.get('pr'), 'pr'), head, _str(data, 'reason'), at)


def _promote(data: dict[str, Any]) -> Promote:
    return Promote(_str(data, 'repo'), _sha(data, 'sha'), _str(data, 'reason'))


def _ack(data: dict[str, Any]) -> Ack:
    return Ack(_str(data, 'id', required=False), _str(data, 'by', required=False) or 'unnamed')


def _status(data: dict[str, Any]) -> Status:
    params = data.get('params')
    if params is not None and not isinstance(params, dict):
        msg = 'params must be the wave bounds (a JSON object of hours, max_merges)'
        raise Malformed(msg)
    return Status(params)


#: Each action's field reader; an action absent here (``close``, ``follow``) carries no fields.
_READERS: Final[dict[str, Callable[[dict[str, Any]], Open | Merge | Promote | Ack | Status]]] = {
    'open': _open, 'merge': _merge, 'promote': _promote, 'ack': _ack, 'status': _status,
}  # fmt: skip


def parse(line: str) -> Request:
    """The request on *line*; raises :class:`Malformed` naming the first bad field."""
    try:
        data = json.loads(line)
    except ValueError as bad:
        msg = f'not one JSON line ({bad})'
        raise Malformed(msg) from bad
    if not isinstance(data, dict) or data.get('action') not in ACTIONS:
        msg = f'action must be one of {"|".join(ACTIONS)}'
        raise Malformed(msg)
    fields = cast('dict[str, Any]', data)
    action: str = fields['action']
    read = _READERS.get(action)
    return Request(action, None if read is None else read(fields))

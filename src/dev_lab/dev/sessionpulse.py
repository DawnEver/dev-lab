"""SEAT-LANE-CENSUS, the session half: each session's busy/idle clock and running subagents, written by its own hooks.

v1 #1 (comment 57524): a session idle at a prompt, or running fewer subagents than its seat's width, was seen only
when a human noticed. Each session's hooks now record it under the machine home, beside its other records
(:data:`dev_lab.dev.native_session.SESSIONS`):

* ``<native>.pulse`` (JSON): the session's identity (``<agent>:<native id>``), its cwd, and the epoch seconds of its
  start, last prompt, last turn end and end. A prompt newer than the last stop is a turn in progress (``busy``);
  otherwise the session is ``idle`` since its last stop.
* ``<native>.agents/<agent id>``: one file per RUNNING subagent, made on ``SubagentStart`` and removed on
  ``SubagentStop`` -- one file each, so parallel subagents never race on one record. A session's end clears them.

WHAT EACH HARNESS GIVES (:data:`SUBAGENT_EVENTS`): Claude Code fires ``SubagentStart``/``SubagentStop`` with the
subagent's ``agent_id``. Codex and Antigravity (through the claude-code-config bridge) fire session start, prompt
and stop -- so their busy/idle clock is recorded -- but no subagent START, so their count is unsupported and said
so by name (:func:`unsupported`), never shown as zero.

:mod:`dev_lab.dev.seatcensus` reads these records. ``python -m dev_lab.dev.sessionpulse <verb>`` is the hook
(:data:`EVENTS`); it always exits 0. INLINE: one small file write, no git, no network (HOOK-UNDER-FIVE-SECONDS).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons import home as _home

from dev_lab.dev import native_session
from dev_lab.dev.agent_wiring import PULSE_EVENTS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ['EVENTS', 'SUBAGENT_EVENTS', 'Pulse', 'main', 'pulses', 'read', 'unsupported']

#: Each hook event this module records, and the verb its wiring row passes (the wiring table holds it).
EVENTS: Final = PULSE_EVENTS
#: Per harness: ``''`` when it fires subagent start and stop, else why the count is unsupported.
SUBAGENT_EVENTS: Final = {
    'claude': '',
    'codex': 'codex fires no subagent start event (its hooks: session start, prompt, tool use, stop)',
    'agy': 'agy fires no subagent start event (the bridge maps only a subagent Stop)',
}
_PULSE: Final = '.pulse'
_AGENTS: Final = '.agents'
_FIELDS: Final = {'start': 'started', 'prompt': 'prompt', 'stop': 'stop', 'end': 'ended'}


@dataclass(frozen=True)
class Pulse:
    """One session's record: who, where, its clock (epoch seconds, 0 when never) and its running subagents."""

    native: str
    identity: str = ''
    cwd: str = ''
    started: float = 0.0
    prompt: float = 0.0
    stop: float = 0.0
    ended: float = 0.0
    subagents: int | None = None

    @property
    def state(self) -> str:
        """``ended``, ``busy`` (a prompt newer than its last stop) or ``idle``."""
        if self.ended:
            return 'ended'
        return 'busy' if self.prompt > self.stop else 'idle'

    @property
    def idle_since(self) -> float:
        """When the session went idle (its last stop, else its start); 0 while busy or ended."""
        return (self.stop or self.started) if self.state == 'idle' else 0.0

    @property
    def last(self) -> float:
        """The newest event the session recorded."""
        return max(self.started, self.prompt, self.stop, self.ended)


def unsupported(identity: str) -> str:
    """Why *identity*'s harness cannot count subagents; ``''`` when it can. An unknown harness is named as such."""
    agent = identity.partition(':')[0]
    return SUBAGENT_EVENTS.get(agent, f'harness {agent or "(unknown)"} declares no subagent events')


def _dir() -> Path:
    return _home.home() / native_session.SESSIONS


def _agents(native: str) -> Path:
    return _dir() / f'{native}{_AGENTS}'


def _load(path: Path) -> dict[str, object]:
    try:
        raw: object = json.loads(path.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return {}
    return cast('dict[str, object]', raw) if isinstance(raw, dict) else {}


def _seconds(value: object) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def read(native: str) -> Pulse:
    """*native*'s pulse; an empty one when it recorded none."""
    raw = _load(_dir() / f'{native}{_PULSE}')
    identity = str(raw.get('identity', ''))
    clock = {key: _seconds(raw.get(key)) for key in _FIELDS.values()}
    folder = _agents(native)
    count = sum(1 for _ in folder.iterdir()) if folder.is_dir() else 0
    cwd = str(raw.get('cwd', ''))
    return Pulse(native, identity, cwd, **clock, subagents=None if unsupported(identity) else count)


def pulses() -> tuple[Pulse, ...]:
    """Every session on this machine that recorded a pulse, by native id."""
    found = _dir()
    if not found.is_dir():
        return ()
    names = sorted(p.name[: -len(_PULSE)] for p in found.glob(f'*{_PULSE}'))
    return tuple(read(name) for name in names if native_session.valid(name))


def _identity(native: str, env: Mapping[str, str] | None) -> str:
    identity = native_session.current(env)
    return identity if identity.endswith(f':{native}') else ''


def record(verb: str, payload: Mapping[str, object], *, env: Mapping[str, str] | None = None) -> None:
    """Record hook *verb* for the session *payload* names; a payload naming no valid session records nothing."""
    native, now = str(payload.get('session_id') or ''), time.time()
    if not native_session.valid(native) or verb not in EVENTS.values():
        return
    _dir().mkdir(parents=True, exist_ok=True)
    if verb.startswith('agent-'):
        agent = str(payload.get('agent_id') or '')
        if not native_session.valid(agent):
            return
        if verb == 'agent-start':
            _agents(native).mkdir(exist_ok=True)
            body = json.dumps({'type': str(payload.get('agent_type') or ''), 'at': now})
            (_agents(native) / agent).write_text(body, encoding='utf-8')
        else:
            (_agents(native) / agent).unlink(missing_ok=True)
        return
    path = _dir() / f'{native}{_PULSE}'
    held = _load(path)
    held['identity'] = _identity(native, env) or held.get('identity', '')
    if cwd := str(payload.get('cwd') or ''):
        held['cwd'] = cwd
    held[_FIELDS[verb]] = now
    if verb == 'start':
        held['ended'] = 0
    path.write_text(json.dumps(held), encoding='utf-8')
    if verb == 'end':
        shutil.rmtree(_agents(native), ignore_errors=True)


def main(
    argv: Sequence[str] | None = None, *, stdin: TextIO | None = None, env: Mapping[str, str] | None = None
) -> int:
    """The hook: ``<verb>`` (one of :data:`EVENTS`' values) with the payload on stdin; always 0."""
    args = list(sys.argv[1:] if argv is None else argv)
    with contextlib.suppress(OSError, ValueError):
        payload: object = json.load(stdin or sys.stdin)
        if isinstance(payload, dict) and args:
            record(args[0], cast('dict[str, object]', payload), env=os.environ if env is None else env)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

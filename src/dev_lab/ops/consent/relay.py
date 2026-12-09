"""THE BRIDGE RELAY: a waiting grant is announced on the user's Telegram and their reply there is its code.

User ruling 2026-12-09 (toolchain D170 (3)): the 600 s window kept expiring while the user was away from the
terminal. The session bridge (cc-config ``claude_plugins/session-bridge``) mirrors a session to a Telegram Topic and
tags a message from the machine's DECLARED user ``declared="true"`` (CHANNEL-IS-THE-USER). The relay is one machine
directory, :func:`relay_dir` (``python -m dev_lab.ops.consent relay`` prints it for the bridge), holding two files:

* ``waiting.json`` -- written by :func:`announce` the moment a grant says READY (who, what, deadline, session); the
  bridge tells the Topic which request waits and for how long. :func:`withdraw` removes it when the wait ends.
* ``code.json`` -- ``{"code", "at"}``, written ONLY by the bridge, and only for a six-digit message whose sender id is
  the declared one (an undeclared or relayed message never writes it). :func:`held_code` takes it: a code that
  arrived EARLY (before READY) is held :data:`EARLY_HOLD_S` (under one TOTP step) and used at READY; an older one
  is discarded unsent, never spent toward the issuer's lockout.

No new trust hole: the agent may already write the ``--code-from`` file; the relay only adds a writer that is a
mechanism, not an agent's judgment of who sent a chat message.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Final

from lab_commons.home import home as machine_home

from dev_lab.dev.native_session import session_of

__all__ = ['CODE', 'EARLY_HOLD_S', 'RELAY_PARTS', 'WAITING', 'announce', 'held_code', 'relay_dir', 'withdraw']

RELAY_PARTS: Final = ('state', 'consent-relay')
WAITING: Final = 'waiting.json'
CODE: Final = 'code.json'
#: How long a bridge-delivered code waits for its grant's READY: under one TOTP step (30 s). An older code would
#: be stale at the issuer, and a wrong code counts toward its lockout (:mod:`dev_lab.ops.lockout`, 5 in a row), so
#: it is discarded unsent rather than spent on a refusal.
EARLY_HOLD_S: Final = 25.0
#: A code stamped later than now by more than this is a clock fault, never a code.
_SKEW_S: Final = 60.0


def relay_dir(home: Path | None = None) -> Path:
    """The relay directory: ``<machine home>/state/consent-relay``; *home* overrides the machine home."""
    return (machine_home() if home is None else home).joinpath(*RELAY_PARTS)


def _session() -> str:
    """The harness session's native id (the bridge's own id), ``''`` when none or unreadable: every Topic is told."""
    try:
        return session_of()
    except ValueError:
        return ''


def announce(relay: Path, *, who: str, about: str, path: Path, deadline: float) -> None:
    """Say on the relay that *who* waits for a code about *about* until the epoch *deadline* (seconds)."""
    relay.mkdir(parents=True, exist_ok=True)
    doc = {'who': who, 'about': about, 'code_from': str(path), 'deadline': deadline,
           'session': _session(), 'pid': os.getpid()}  # fmt: skip
    tmp = relay / f'{WAITING}.{os.getpid()}.tmp'
    tmp.write_text(json.dumps(doc), encoding='utf-8')
    tmp.replace(relay / WAITING)


def withdraw(relay: Path) -> None:
    """The wait ended (a code came or the window closed): the announcement is removed if it is still this process's."""
    target = relay / WAITING
    try:
        if json.loads(target.read_text(encoding='utf-8')).get('pid') == os.getpid():
            target.unlink(missing_ok=True)
    except OSError, ValueError:
        pass


def held_code(relay: Path, *, now: float, hold_s: float = EARLY_HOLD_S) -> str | None:
    """The bridge-delivered code if it arrived within *hold_s* before epoch *now*; it is taken (removed) either way."""
    target = relay / CODE
    try:
        doc = json.loads(target.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return None
    target.unlink(missing_ok=True)
    at, code = doc.get('at'), doc.get('code')
    if not isinstance(at, (int, float)) or not isinstance(code, str) or not now - hold_s <= at <= now + _SKEW_S:
        return None
    return code

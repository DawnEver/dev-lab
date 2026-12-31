"""WHICH SESSIONS OF THIS MACHINE LIVE: read from the harness's own record of its processes, never from a leftover file.

A subscription (:mod:`dev_lab.dev.sessionfeed`) says what a session hears and stays when the session ends. Mail read it
as presence: on 2026-12-31 a machine told the server of 25 sessions while 8 ran, a seat had 20 of them, and one message
went to all. So a session is live

* when its harness records a running process for it: Claude Code keeps ``<config home>/sessions/<pid>.json`` with the
  session's id and start, and the pid must still be the process started then (a reused pid is another program);
* under a harness that keeps no such record, while it read its inbox within :data:`READS_S`.

A session that is not live keeps its subscription and loses nothing: its own mail waits on the server until it is back.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons import home as _home

from dev_lab.dev import native_session
from dev_lab.dev.harness import context
from dev_lab.supervise.reading import psutil_module

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ['READS_S', 'live', 'recorded']

#: How long a session whose harness records no process counts as live after it last read its inbox.
READS_S: Final = 2 * 3600.0
#: How far a process's start may stand from the one its record says: the harness writes it once it is up.
_START_S: Final = 120.0
_RECORDS: Final = 'sessions/*.json'


def _homes() -> list[Path]:
    declared = context().claude_config_dir
    return sorted({*Path.home().glob('.claude*'), *([Path(declared)] if declared else [])})


def _runs(record: dict[str, Any]) -> bool:
    if (psutil := psutil_module()) is None:  # no process can be read: the harness's record is believed
        return True
    try:
        started = psutil.Process(int(record['pid'])).create_time()
        return abs(started - float(record['startedAt']) / 1000.0) < _START_S
    except psutil.Error, KeyError, TypeError, ValueError:
        return False


def recorded(homes: Iterable[Path] | None = None) -> set[str]:
    """The sessions a harness records a running process for."""
    found: set[str] = set()
    for path in (p for home in (_homes() if homes is None else homes) for p in home.glob(_RECORDS)):
        try:
            record: object = json.loads(path.read_text(encoding='utf-8'))
        except OSError, ValueError:  # ended, or being written, as it was read
            continue
        if isinstance(record, dict) and _runs(said := cast('dict[str, Any]', record)):
            found.add(str(said.get('sessionId') or ''))
    return found - {''}


def _reads(session: str, now: float) -> bool:
    path = _home.home() / native_session.SESSIONS / f'{session}.inbox.read'
    try:
        return now - path.stat().st_mtime < READS_S
    except OSError:
        return False


def live(sessions: Iterable[str], *, homes: Iterable[Path] | None = None, now: float | None = None) -> set[str]:
    """Those of *sessions* that live (the module's two readings)."""
    runs, at = recorded(homes), time.time() if now is None else now
    return {session for session in sessions if session in runs or _reads(session, at)}


# ORIGINAL: 2026-12-31, a machine's dead sessions told the mail server they were there
__provenance__ = ('original',)

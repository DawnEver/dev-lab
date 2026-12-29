"""WHO MADE EACH SCRATCH ENTRY: the owner record a tool call leaves, its session's liveness, the entry's last touch.

Split out of :mod:`dev_lab.dev._scratch_clear` by size; :mod:`dev_lab.dev.scratch`'s docstring states the contract.

THE RECORD IS WRITTEN WHERE THE ENTRY IS MADE (2026-11-25: a snapshot diff at ``Stop`` named every entry new since
the session's start as the session's own, so a live agent's ``scratch/salvage1125`` was offered to another session's
``clear``). A tool call claims an entry it NAMES -- a write tool by its path, a shell command by spelling
``<scratch>/<name>`` -- when no session owns it and it was born within :data:`CLAIM_WINDOW_S`. The first claim wins
(an exclusive create), so a record is never overwritten by a racing session. An entry nobody named stays OWNERLESS:
never one session's, only the integrator's once it is quiet.

THE OWNED UNIT IS THE ENTRY, NOT THE DATE ABOVE IT (:func:`unit`): ``scratch/<yy>/<mm>/<dd>/<name>`` where a date path
is used, else ``scratch/<name>``. 2026-12-29: keyed by the first name under scratch, the session that wrote there first
owned ``scratch/26``, so every other session was refused its own files and that one could delete a year of them. A
DATE DIRECTORY (:func:`dated`) is nobody's: a record keyed by one names no owner.

Machine-local state, one directory per checkout: ``<state>/scratch-owners/roots/<key>/<entry>.json`` holds
``{"session", "at"}``; ``<state>/scratch-owners/sessions/<id>.json`` holds when a hook last heard the session.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons import home as _home

from dev_lab.dev.native_session import valid

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    'CLAIM_WINDOW_S',
    'LIVE_S',
    'OWNER_DIR',
    'RECENT_S',
    'Owner',
    'beat',
    'born',
    'claim',
    'dated',
    'entries',
    'heard',
    'live',
    'named',
    'owners',
    'record',
    'release',
    'spelled',
    'touched',
    'unit',
]

#: The directory, under the machine-local state, holding every checkout's owner records and every session's beat.
OWNER_DIR: Final = 'scratch-owners'
#: A session no hook heard from for this long is no longer live: its entries fall to the integrator.
LIVE_S: Final = 3600.0
#: An entry touched this recently is in use: only its owner clears it without the user's approval.
RECENT_S: Final = 1800.0
#: A command claims an entry it names only when the entry was born this recently: the longest foreground tool call
#: (ten minutes), so naming an old ownerless entry (``cat scratch/<old entry>``) never adopts it.
CLAIM_WINDOW_S: Final = 600.0
#: The date path one-offs may sit under, ``<yy>/<mm>/<dd>``, one pattern a level.
_DATE: Final = tuple(re.compile(level) for level in (r'\d\d', r'0[1-9]|1[0-2]', r'0[1-9]|[12]\d|3[01]'))


def dated(parts: Sequence[str]) -> bool:
    """Whether *parts*, a path below scratch, is a date directory: ``<yy>``, ``<yy>/<mm>`` or ``<yy>/<mm>/<dd>``."""
    return 0 < len(parts) <= len(_DATE) and all(p.fullmatch(part) for p, part in zip(_DATE, parts, strict=False))


def unit(parts: Sequence[str]) -> str:
    """The owned entry holding *parts*, a path below scratch: through its first name below the date directories."""
    depth = next((n for n in range(1, len(parts) + 1) if not dated(parts[:n])), len(parts))
    return '/'.join(parts[:depth])


def entries(scratch: Path) -> dict[str, Path]:
    """``{entry name: path}`` of every owned unit in *scratch*, looking through its date directories."""
    found: dict[str, Path] = {}
    stack = [scratch]
    while stack:
        below: list[Path] = []
        with contextlib.suppress(FileNotFoundError):  # a peer's discard just emptied and removed this date directory
            below = sorted(stack.pop().iterdir())
        for path in below:
            parts = path.relative_to(scratch).parts
            if dated(parts) and path.is_dir() and not (path.is_symlink() or path.is_junction()):
                stack.append(path)
            else:
                found['/'.join(parts)] = path
    return found


@dataclass(frozen=True, slots=True)
class Owner:
    """The session that made one scratch entry, and when it claimed it."""

    session: str
    at: float


def _state() -> Path:
    return _home.part('state') / OWNER_DIR


def _records(root: Path) -> Path:
    """*root*'s record directory, keyed by its normalized resolved path so every spelling of a checkout agrees."""
    key = hashlib.sha256(os.path.normcase(str(root.resolve())).encode()).hexdigest()[:16]
    return _state() / 'roots' / key


def _record_file(root: Path, name: str) -> Path:
    return _records(root) / f'{name}.json'


def _beat_file(session: str) -> Path | None:
    return _state() / 'sessions' / f'{session}.json' if valid(session) else None


def beat(session: str, *, now: float | None = None) -> None:
    """Record that a hook heard *session* now: the liveness :func:`live` reads."""
    path = _beat_file(session)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'seen': time.time() if now is None else now}), encoding='utf-8')


def heard(session: str) -> float | None:
    """When a hook last heard *session*; ``None`` when never (or the record is unreadable)."""
    path = _beat_file(session)
    try:
        seen = json.loads(path.read_text(encoding='utf-8'))['seen'] if path else None
    except OSError, ValueError, KeyError, TypeError:
        return None
    return float(seen) if isinstance(seen, int | float) else None


def live(session: str, *, now: float | None = None) -> bool:
    """Whether a hook heard *session* within :data:`LIVE_S`."""
    seen = heard(session)
    return seen is not None and (time.time() if now is None else now) - seen < LIVE_S


def owners(root: Path) -> dict[str, Owner]:
    """``{entry name: Owner}`` of every readable record under *root*'s scratch."""
    found: dict[str, Owner] = {}
    folder = _records(root)
    for path in folder.rglob('*.json') if folder.is_dir() else ():
        name = path.relative_to(folder).as_posix().removesuffix('.json')
        if dated(name.split('/')):
            continue
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            raw = json.loads(path.read_text(encoding='utf-8'))
            if valid(raw['session']):
                found[name] = Owner(raw['session'], float(raw['at']))
    return found


def _write(path: Path, owner: Owner, mode: str) -> None:
    with path.open(mode, encoding='utf-8') as out:
        out.write(json.dumps({'session': owner.session, 'at': owner.at}))


def claim(root: Path, name: str, session: str, *, born_at: float | None = None, now: float | None = None) -> bool:
    """Make *session* the owner of entry *name* unless a session already is; whether *session* owns it now.

    *born_at* is when the entry was born, ``None`` while it is still absent. A record claimed more than
    :data:`CLAIM_WINDOW_S` before that (before now, for an absent entry) was a former entry's of the same name --
    deleted, or a write that never landed -- so it is replaced rather than inherited.
    """
    if not valid(session):
        return False
    stamp = time.time() if now is None else now
    path = _record_file(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _write(path, Owner(session, stamp), 'x')
    except FileExistsError:
        held = owners(root).get(name)
        if held is None or held.session == session:
            return held is not None
        if held.at >= (stamp if born_at is None else born_at) - CLAIM_WINDOW_S:
            return False
        record(root, name, Owner(session, stamp))
    return True


def record(root: Path, name: str, owner: Owner) -> None:
    """Write *owner* as entry *name*'s record, replacing any."""
    path = _record_file(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, owner, 'w')


def release(root: Path, names: list[str]) -> None:
    """Drop the records of *names*: their entries are gone."""
    for name in names:
        _record_file(root, name).unlink(missing_ok=True)


def born(path: Path) -> float:
    """When *path* was created where the platform says so, else when it last changed; never following a link."""
    stat = path.lstat()
    if sys.platform == 'linux':  # Linux's stat carries no birth time
        return stat.st_mtime
    return stat.st_birthtime


def touched(path: Path) -> float:
    """The newest modification time at or under *path*, never following a link."""
    newest = path.lstat().st_mtime
    stack = [path] if path.is_dir() and not (path.is_symlink() or path.is_junction()) else []
    while stack:
        for child in stack.pop().iterdir():
            with contextlib.suppress(OSError):
                newest = max(newest, child.lstat().st_mtime)
                if child.is_dir() and not (child.is_symlink() or child.is_junction()):
                    stack.append(child)
    return newest


def spelled(command: str, scratch: str) -> set[tuple[str, str]]:
    """``(prefix, entry)`` of each ``[<prefix>/]<scratch>/<path>`` *command* spells; *prefix* is ``''`` when relative.

    The entry is the :func:`unit` of the path; a date directory spelled alone names none.

    An absolute prefix names the checkout the entry lives in (#2001: ``git -C <lane> ...`` from the main checkout's
    shell made a lane's entry, and a claim keyed by the shell's cwd never reached it). A Git Bash ``/c/...`` prefix is
    read as ``C:/...`` on Windows.
    """
    parts = r'[/\\]+'.join(re.escape(part) for part in scratch.strip('/').split('/'))
    word = r'[^\s\'"`;|&<>()*?$,]'
    name = r'[^\s\'"`/\\;|&<>()*?$,]+'
    pattern = (
        rf'(?<![\w.-])(?P<pre>(?:[A-Za-z]:)?[/\\](?:{word}*[/\\])?)?{parts}[/\\]+(?P<path>{name}(?:[/\\]+{name})*)'
    )
    found: set[tuple[str, str]] = set()
    for match in re.finditer(pattern, command):
        pre, parts = match['pre'] or '', [p for p in re.split(r'[/\\]+', match['path']) if p != '.']
        if sys.platform == 'win32' and (bash := re.match(r'^/([A-Za-z])/', pre)):
            pre = f'{bash[1].upper()}:/{pre[3:]}'
        entry = unit(parts)
        if parts and not dated(parts) and '..' not in entry.split('/'):
            found.add((pre, entry))
    return found


def named(command: str, scratch: str) -> set[str]:
    """The entry names *command* spells under *scratch* (either slash, any absolute prefix)."""
    return {name for _, name in spelled(command, scratch)}

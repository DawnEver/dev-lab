"""THE MAIL LOG (PROPOSED, toolchain 2026-12-10): the server mailbox's one append-only store and its presence table.

ONE sqlite file under the role's ``state`` directory (``mail.sqlite3``) is the single source of truth of addressed
mail: a message is appended once and never changed or deleted; its id (sqlite's monotonic rowid) IS the cursor a
reader passes back. ``origin`` is unique, so a message ingested from the Gitea fallback (``gitea:<comment id>``) is
appended at most once however often the ingest runs. Presence is the latest heartbeat of each session and seat (a
table of rows replaced by (session, seat), not part of the log; ``hears`` names what a beating hearer delivers on its
own, ``server`` when it reads this mailbox). A delivery receipt is one row per (message, session) a hearer delivered
it to, with the machine and time (toolchain B161). Each fallback inbox's ingest cursor is kept beside.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

__all__ = ['DB_NAME', 'MailStore']

#: The log's file name under the role's state directory (what the backup ``mail`` dumper copies).
DB_NAME: Final = 'mail.sqlite3'
_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, sender TEXT NOT NULL, addressee TEXT NOT NULL,
  harness TEXT NOT NULL, body TEXT NOT NULL, reply_to TEXT NOT NULL, login TEXT NOT NULL, origin TEXT UNIQUE);
CREATE INDEX IF NOT EXISTS messages_to ON messages (addressee, id);
CREATE TABLE IF NOT EXISTS presence (
  session TEXT NOT NULL, seat TEXT NOT NULL, harness TEXT NOT NULL, machine TEXT NOT NULL, login TEXT NOT NULL,
  at REAL NOT NULL, PRIMARY KEY (session, seat));
CREATE TABLE IF NOT EXISTS receipts (
  message_id INTEGER NOT NULL, session TEXT NOT NULL, machine TEXT NOT NULL, login TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (message_id, session));
CREATE TABLE IF NOT EXISTS ingested (addressee TEXT PRIMARY KEY, cursor TEXT NOT NULL);
"""
_FIELDS: Final = ('id', 'at', 'sender', 'to', 'harness', 'body', 'reply_to', 'login', 'origin')


def _stamp(now: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now))


@dataclass
class MailStore:
    """The log at *path*; one connection serialized by a lock, a condition woken on every append (the long-poll)."""

    path: Path
    clock: Any = time.time
    _lock: threading.Condition = field(default_factory=threading.Condition, init=False, repr=False)
    _db: sqlite3.Connection = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Open (and create) the log."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute('PRAGMA journal_mode=WAL')
        self._db.execute('PRAGMA synchronous=FULL')
        self._db.executescript(_SCHEMA)
        if 'hears' not in {row[1] for row in self._db.execute('PRAGMA table_info(presence)')}:  # a log made before B161
            self._db.execute("ALTER TABLE presence ADD COLUMN hears TEXT NOT NULL DEFAULT ''")

    def append(self, row: Mapping[str, str], *, login: str, origin: str | None = None) -> int | None:
        """Append one message; its id, or None when *origin* was appended before (an ingest seen twice)."""
        at = str(row.get('at') or '') or _stamp(self.clock())
        values = (at, str(row['sender']), str(row['to']), str(row.get('harness') or '?'), str(row['body']),
                  str(row.get('reply_to') or ''), login, origin)  # fmt: skip
        with self._lock:
            cur = self._db.execute(
                'INSERT OR IGNORE INTO messages (at, sender, addressee, harness, body, reply_to, login, origin) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                values,
            )
            if not cur.rowcount:
                return None
            self._lock.notify_all()
            return int(cur.lastrowid or 0)

    def _after(self, to: str, after: int) -> list[dict[str, Any]]:
        rows = self._db.execute(
            'SELECT id, at, sender, addressee, harness, body, reply_to, login, origin FROM messages '
            'WHERE addressee = ? AND id > ? ORDER BY id LIMIT 500',
            (to, after),
        ).fetchall()
        return [dict(zip(_FIELDS, row, strict=True)) | {'origin': row[-1] or ''} for row in rows]

    def since(self, to: str, after: int, *, wait: float = 0.0) -> list[dict[str, Any]]:
        """Messages to *to* with an id past *after*, oldest first; waits up to *wait* s for the first one."""
        deadline = time.monotonic() + max(wait, 0.0)
        with self._lock:
            while not (found := self._after(to, after)) and (left := deadline - time.monotonic()) > 0:
                self._lock.wait(left)
            return found

    def newest(self, names: Collection[str], after: int, *, wait: float = 0.0) -> dict[str, int]:
        """Each of *names* with mail past *after* -> its newest id; waits up to *wait* s for the first one."""
        deadline = time.monotonic() + max(wait, 0.0)
        with self._lock:
            while True:
                rows = self._db.execute(
                    'SELECT addressee, MAX(id) FROM messages WHERE id > ? GROUP BY addressee', (after,)
                ).fetchall()
                found = {name: int(top) for name, top in rows if name in names}
                if found or (left := deadline - time.monotonic()) <= 0:
                    return found
                self._lock.wait(left)

    def addressees(self) -> dict[str, str]:
        """Every addressee the log holds mail for -> ``server``."""
        with self._lock:
            return {row[0]: 'server' for row in self._db.execute('SELECT DISTINCT addressee FROM messages')}

    def harnesses(self, since: float) -> dict[str, str]:
        """Each sender of a message since *since* (epoch s) -> the harness its last message declared."""
        with self._lock:
            rows = self._db.execute(
                'SELECT sender, harness FROM messages WHERE at >= ? ORDER BY id', (_stamp(since),)
            ).fetchall()
        return dict(rows)

    def beat(self, row: Mapping[str, str], *, login: str) -> None:
        """Record *row*'s session heartbeat now (``session``; ``seat``, ``harness``, ``machine``, ``hears``)."""
        with self._lock:
            self._db.execute(
                'INSERT OR REPLACE INTO presence (session, seat, harness, machine, login, at, hears) '
                'VALUES (?, ?, ?, ?, ?, ?, ?)',
                (str(row['session']), str(row.get('seat') or ''), str(row.get('harness') or ''),
                 str(row.get('machine') or ''), login, self.clock(), str(row.get('hears') or '')),
            )  # fmt: skip

    def present(self, since: float) -> list[dict[str, Any]]:
        """Each session heard since *since* (epoch s), freshest first, with its age in seconds."""
        now = self.clock()
        with self._lock:
            rows = self._db.execute(
                'SELECT session, seat, harness, machine, login, hears, at FROM presence WHERE at >= ? ORDER BY at DESC',
                (since,),
            ).fetchall()
        keys = ('session', 'seat', 'harness', 'machine', 'login', 'hears')
        return [dict(zip(keys, row[:6], strict=True)) | {'age_s': round(now - row[6], 1)} for row in rows]

    def receipt(self, message_id: int, *, session: str, machine: str, login: str) -> bool:
        """Record that *message_id* was delivered to *session* on *machine*; False when it was recorded before."""
        with self._lock:
            cur = self._db.execute(
                'INSERT OR IGNORE INTO receipts (message_id, session, machine, login, at) VALUES (?, ?, ?, ?, ?)',
                (message_id, session, machine, login, _stamp(self.clock())),
            )
            return bool(cur.rowcount)

    def receipts(self, message_id: int) -> list[dict[str, Any]]:
        """Each delivery of *message_id*: the session, machine, hearer login and time, oldest first."""
        with self._lock:
            rows = self._db.execute(
                'SELECT session, machine, login, at FROM receipts WHERE message_id = ? ORDER BY at, session',
                (message_id,),
            ).fetchall()
        return [dict(zip(('session', 'machine', 'login', 'at'), row, strict=True)) for row in rows]

    def ingest_cursor(self, to: str) -> dict[str, Any]:
        """The fallback cursor of *to*'s Gitea inbox the last ingest left (``{}`` before any)."""
        with self._lock:
            found = self._db.execute('SELECT cursor FROM ingested WHERE addressee = ?', (to,)).fetchone()
        return json.loads(found[0]) if found else {}

    def mark_ingested(self, to: str, cursor: Mapping[str, Any]) -> None:
        """Record that *to*'s fallback inbox is ingested up to *cursor*."""
        with self._lock:
            self._db.execute('INSERT OR REPLACE INTO ingested VALUES (?, ?)', (to, json.dumps(dict(cursor))))

    def close(self) -> None:
        """Close the log."""
        self._db.close()


# the server mailbox's append-only log: devlab-host messaging slice 2 (PROPOSED)
__provenance__ = ('original',)

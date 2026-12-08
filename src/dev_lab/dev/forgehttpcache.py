"""GitHub's hourly REST budget, spent only on news: a cross-process read cache, conditional reads, and a call log.

THE INCIDENT (2026-12-08): a box of about ten sessions exhausted GitHub's 5000 requests per hour per user and every
tool hit 403. MEASURED: the machine hearer (:mod:`dev_lab.dev.forgefeed`) re-read every session's PRs every tick
(~380 reads per tick, a tick every 2 min: ~11 000 per hour alone), the same open-PR listing and the same head's
statuses once per session and per row; branch sweeps listed every open PR once per branch; each watch re-read the
same statuses. Nearly every one of those reads answered what the previous one had.

So every GitHub GET a :class:`~dev_lab.dev.forgework.Client` built by :func:`dev_lab.dev.forgeclient.stored_client`
sends goes through ONE :class:`HttpCache` per repository, shared by every process on the machine (under the machine
home):

* A read answered less than :data:`TTL_S` ago is answered from the cache: no request at all.
* An older one is sent with ``If-None-Match: <its ETag>``; a ``304`` costs nothing against the limit (GitHub's
  documented rule) and answers the held body.
* A WRITE to the repository from this machine expires every held answer (:meth:`HttpCache.expire`): the next read is
  conditional, so a tool reads what it just wrote -- never a stale answer -- and still pays nothing when unchanged.
* The forge's ``X-RateLimit-Remaining``/``Reset`` are kept per host (:meth:`HttpCache.exhausted`): while the budget
  stands at 0 before its reset, a call is refused BY NAME with the reset time and never sent -- an exhausted box does
  not hammer the forge with requests that can only answer 403.
* Every request actually sent, and every read the cache answered, is one line of the day's call log
  (``calls/<yyyy-mm-dd>.jsonl``: who, what, status, remaining budget, and ``sent`` or ``ttl``), so the next
  budget question is answered by measurement (:func:`tally`), not by reading code.

Gitea is not cached here: it sends no ``ETag`` on these listings (measured 2026-11-04) and has no hourly budget; its
pass memo is :mod:`dev_lab.dev.forgememo`. Every request sent to it is still a line of the call log (:func:`log_call`).
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from lab_commons import home as _home
from lab_commons.compute.durable import durable_text

__all__ = ['TTL_S', 'Held', 'HttpCache', 'cache_for', 'cache_root', 'log_call', 'route', 'tally']

#: How long a GitHub read is answered without asking: long enough that one pass's (and one tick's sibling
#: sessions') repeated reads cost one request, short enough that a poll still hears a change within a beat.
TTL_S: Final = 20.0

_EXPIRED: Final = '.expired'
_RATE: Final = 'rate.json'
_NUMBER: Final = re.compile(r'/\d+(?=/|$)')
_SHA: Final = re.compile(r'/[0-9a-f]{40}(?=/|$)')


def cache_root() -> Path:
    """The machine's forge read cache: under the machine home, shared by every checkout and session."""
    return _home.home() / 'forge-cache'


@dataclass(frozen=True, slots=True)
class Held:
    """One cached answer: its raw body, its ``ETag`` (``''``: none), and when the forge last vouched for it."""

    payload: bytes
    etag: str
    at: float


@dataclass
class HttpCache:
    """The read cache of one repository on one host (:func:`cache_for`), and the host's budget and call log."""

    root: Path
    host: str
    ttl_s: float = TTL_S
    clock: Callable[[], float] = time.time
    _argv: str = field(default_factory=lambda: _caller(sys.argv), init=False, repr=False)

    def _file(self, path: str) -> Path:
        return self.root / f'{hashlib.sha256(path.encode()).hexdigest()[:32]}.json'

    def held(self, path: str) -> Held | None:
        """*path*'s cached answer, ``None`` when none is held or it cannot be read."""
        try:
            saved = json.loads(self._file(path).read_text(encoding='utf-8'))
            return Held(saved['payload'].encode('utf-8'), str(saved.get('etag') or ''), float(saved['at']))
        except OSError, ValueError, KeyError, TypeError, AttributeError:
            return None

    def fresh(self, held: Held) -> bool:
        """Whether *held* may answer without asking: younger than the TTL and than this repo's last write here."""
        return self.clock() - held.at < self.ttl_s and held.at > self._expired_at()

    def store(self, path: str, payload: bytes, etag: str) -> None:
        """Hold *payload* (and its *etag*) as *path*'s answer, vouched for now."""
        text = json.dumps({'payload': payload.decode('utf-8', 'replace'), 'etag': etag, 'at': self.clock()})
        durable_text(self._file(path), text)

    def renew(self, path: str, held: Held) -> None:
        """A ``304``: *held* is still the answer, vouched for now."""
        self.store(path, held.payload, held.etag)

    def expire(self) -> None:
        """A write reached the repository: no held answer is fresh any more (each stays revalidatable by its ETag)."""
        durable_text(self.root / _EXPIRED, str(self.clock()))

    def _expired_at(self) -> float:
        try:
            return float((self.root / _EXPIRED).read_text(encoding='utf-8'))
        except OSError, ValueError:
            return 0.0

    def _rate_file(self) -> Path:
        return cache_root() / self.host / _RATE

    def observe(self, headers: Mapping[str, str]) -> None:
        """Keep the host's remaining budget and its reset from an answer's rate headers."""
        remaining, reset = headers.get('X-RateLimit-Remaining'), headers.get('X-RateLimit-Reset')
        if remaining is None or reset is None:
            return
        try:
            durable_text(self._rate_file(), json.dumps({'remaining': int(remaining), 'reset': float(reset)}))
        except ValueError, OSError:
            return

    def exhausted(self) -> float | None:
        """The reset (epoch seconds) while the host's budget stands at 0 before it; else ``None``."""
        try:
            rate = json.loads(self._rate_file().read_text(encoding='utf-8'))
            remaining, reset = int(rate['remaining']), float(rate['reset'])
        except OSError, ValueError, KeyError, TypeError:
            return None
        return reset if remaining <= 0 and self.clock() < reset else None

    def log(self, method: str, path: str, kind: str, status: int = 0, headers: Mapping[str, str] | None = None) -> None:
        """One line of the day's call log; *kind* is ``sent`` (a request, a 304 by status) or ``ttl`` (no request)."""
        log_call(self.host, method, path, kind, status=status, headers=headers, now=self.clock(), by=self._argv)


def log_call(
    host: str,
    method: str,
    path: str,
    kind: str,
    *,
    status: int = 0,
    headers: Mapping[str, str] | None = None,
    now: float | None = None,
    by: str | None = None,
) -> None:
    """One line of the day's call log for any forge *host*: a cached GitHub read, or a request sent uncached.

    Every request a :class:`~dev_lab.dev.forgework.Client` sends is a line -- Gitea's and GitHub's writes too -- so
    a budget question (how many calls per hour, by whom) is answered by :func:`tally`, never estimated.
    """
    now = time.time() if now is None else now
    row = {
        'at': round(now, 3), 'pid': os.getpid(), 'by': _caller(sys.argv) if by is None else by, 'host': host,
        'method': method, 'route': route(path), 'kind': kind, 'status': status,
        'remaining': (headers or {}).get('X-RateLimit-Remaining', ''),
    }  # fmt: skip
    day = cache_root() / 'calls' / f'{time.strftime("%Y-%m-%d", time.gmtime(now))}.jsonl'
    try:
        day.parent.mkdir(parents=True, exist_ok=True)
        with day.open('a', encoding='utf-8') as out:
            out.write(json.dumps(row) + '\n')
    except OSError:
        return


def cache_for(host: str, owner: str, repo: str) -> HttpCache:
    """The machine's read cache of ``<owner>/<repo>`` on *host*."""
    return HttpCache(cache_root() / host / owner / repo, host)


def route(path: str) -> str:
    """*path* without its query, each number and full sha generalized: the call log's grouping key."""
    bare = path.split('?', 1)[0]
    return _NUMBER.sub('/<n>', _SHA.sub('/<sha>', bare))


def _caller(argv: list[str]) -> str:
    """The tool a process runs as, ``-m`` module or script name: who spends the budget."""
    if '-m' in argv[:-1]:
        return argv[argv.index('-m') + 1]
    return Path(argv[0]).stem if argv else ''


def tally(rows: Iterable[Mapping[str, object]]) -> list[tuple[str, str, int, int]]:
    """``(caller, route, counted, free: cache or 304)`` per caller and route, the biggest spender first."""
    sent: collections.Counter[tuple[str, str]] = collections.Counter()
    saved: collections.Counter[tuple[str, str]] = collections.Counter()
    for row in rows:
        key = (str(row.get('by', '')), f'{row.get("method", "")} {row.get("route", "")}')
        counted = row.get('kind') == 'sent' and row.get('status') != 304  # noqa: PLR2004 -- a 304 is free
        (sent if counted else saved)[key] += 1
    keys = sorted(set(sent) | set(saved), key=lambda key: (-sent[key], key))
    return [(by, what, sent[(by, what)], saved[(by, what)]) for by, what in keys]


# ORIGINAL: the GitHub budget incident (2026-12-08): no cross-process cache, conditional read or call log existed.
__provenance__ = ('original',)

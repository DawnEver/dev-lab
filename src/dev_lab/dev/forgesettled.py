"""A commit whose every part is SETTLED never changes: its status history is read once and kept.

THE INCIDENT (2026-10-24): every tick of every host read ``GET .../statuses/<sha>`` for every served head
-- hundreds per repository in ten minutes -- though almost every head was long settled. A tick derives a
head's parts from its history (:func:`dev_lab.dev.platformparts.derived`) and claims what is missing; a head
whose every derived part has a settled latest status (``success``/``failure``, never a ``pending`` claim or a
retryable ``error``) has nothing left to claim, and a pushed commit cannot change. So such a history is
cached per repository (:attr:`~dev_lab.dev.forgework.Client.cache_dir`) and never asked again; every other
head is read each tick, once per tick. A claim still reads afresh (:func:`dev_lab.dev.forgeclaim.claim`), so
a stale cache can cost a refused claim, never a duplicate one.

A REQUEST CAN ARRIVE ON A SETTLED HEAD (user ruling D525: a request is a ``request/<producer>`` status on its
head). A waiting request keeps its head unsettled (:func:`settled`), and :meth:`SettledHistories.fresh` -- what
request discovery reads -- asks a kept head's NEWEST status (one short page) and reads the history again when a
post newer than the kept one exists. :meth:`SettledHistories.previous_head` remembers, per PR, the head a serve
tick last saw, so a head change carries its requests (:mod:`dev_lab.dev.forgerequestreap`).
"""

from __future__ import annotations

import copy
import dataclasses
import json
import threading
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from lab_commons.compute.durable import durable_text

from dev_lab.dev._forgebackends import GITHUB
from dev_lab.dev.forgeclaim import REFUSED_AT_COMMIT
from dev_lab.dev.forgerequest import CONTEXT_PREFIX
from dev_lab.dev.forgestatus import CommitStatus, status_history
from dev_lab.dev.platformparts import derived, parts_of

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['READERS', 'SettledHistories', 'settled']

#: How many status histories :meth:`SettledHistories.prefetch` reads at once: independent GETs, one per sha.
READERS: Final = 8

#: The settled commits kept per repository, newest last; the oldest beyond it are dropped (and read again if served).
KEPT: Final = 4096

#: The cache file's key holding each PR's last seen head (sha -> PR number); never a sha, so never a kept history.
_HEADS: Final = 'heads'


def settled(history: Sequence[CommitStatus]) -> bool:
    """Whether every part *history* derives has a settled LATEST status, and no ``tests/`` context is unsettled.

    A request still waiting (``pending``, or an ``error`` release that is no refusal at its commit) is unsettled too.
    """
    latest: dict[str, CommitStatus] = {}
    for status in sorted(history, key=lambda one: one.id):
        latest[status.context] = status
    if any(_waiting_request(one) for one in latest.values()):
        return False
    parts, problems = parts_of(tuple(latest.values()))
    return not problems and set(derived(history)) <= set(parts)


def _waiting_request(status: CommitStatus) -> bool:
    if not status.context.startswith(CONTEXT_PREFIX):
        return False
    return status.state == 'pending' or (status.state == 'error' and REFUSED_AT_COMMIT not in status.description)


class SettledHistories:
    """``history(sha)``: read once per reader, and never again once settled (module docstring)."""

    def __init__(
        self, client: Client, *, read: Callable[[Client, str], tuple[CommitStatus, ...]] = status_history
    ) -> None:
        """Load *client*'s repository cache; a client without a cache directory only memoizes."""
        self._client, self._read = client, read
        self._memo: dict[str, tuple[CommitStatus, ...]] = {}
        home = client.cache_dir
        self._path = None if home is None else home / f'settled-{client.forge.owner}-{client.forge.repo}.json'
        loaded = self._load()
        heads = loaded.pop(_HEADS, {})
        self._heads: dict[str, int] = (
            {sha: int(number) for sha, number in heads.items()} if isinstance(heads, dict) else {}
        )
        self._kept: dict[str, list[dict[str, Any]]] = loaded
        self._probed: set[str] = set()
        self._lock = threading.Lock()

    def _load(self) -> dict[str, list[dict[str, Any]]]:
        if self._path is None:
            return {}
        try:
            saved = json.loads(self._path.read_text(encoding='utf-8'))
        except OSError, ValueError:
            return {}
        return saved if isinstance(saved, dict) else {}

    def __call__(self, sha: str) -> tuple[CommitStatus, ...]:
        """The history of *sha*: memoized, from the settled cache, else read (and kept when settled)."""
        if sha in self._memo:
            return self._memo[sha]
        if sha in self._kept:
            try:
                found = tuple(_from_json(raw) for raw in self._kept[sha])
            except TypeError, ValueError:
                found = None
            if found is not None:
                self._memo[sha] = found
                return found
        return self._hold(sha, self._read(self._client, sha) if sha else ())

    def fresh(self, sha: str) -> tuple[CommitStatus, ...]:
        """The history of *sha* as :meth:`__call__` reads it, but a KEPT head is asked whether a newer post exists.

        One short page (the newest status; both forges list newest first): a post newer than the kept history --
        a request asked on a settled head -- drops the kept entry and reads the history again. Once per pass.
        """
        return self._fresh(sha, self._client)

    def prefetch_fresh(self, shas: Iterable[str]) -> None:
        """:meth:`prefetch` *shas*, then probe every kept one as :meth:`fresh` does, :data:`READERS` at once.

        v1 2026-12-08: ``forge queue`` probed 187 kept heads one by one (5.8 s of its read).
        """
        shas = list(dict.fromkeys(sha for sha in shas if sha))
        self.prefetch(shas)
        wanted = [sha for sha in shas if sha in self._kept and sha not in self._probed]
        with ThreadPoolExecutor(max_workers=READERS) as pool:
            list(pool.map(self._fresh, wanted, [copy.copy(self._client) for _ in wanted]))

    def _fresh(self, sha: str, client: Client) -> tuple[CommitStatus, ...]:
        found = self(sha)
        with self._lock:
            if not sha or sha not in self._kept or sha in self._probed:
                return found
            self._probed.add(sha)
        path = f'{client.repo}/commits/{sha}/statuses' if client.backend is GITHUB else f'{client.repo}/statuses/{sha}'
        newest: list[dict[str, Any]] = client.call('GET', f'{path}?{client.backend.page_param}=1') or []
        kept = max((one.id for one in found), default=0)
        if not any(int(raw.get('id') or 0) > kept for raw in newest):
            return found
        with self._lock:
            self._kept.pop(sha, None)
            self._memo.pop(sha, None)
        return self._hold(sha, self._read(client, sha))

    def previous_head(self, number: int, head: str) -> str:
        """The head PR *number* had when a tick last asked (``''``: never asked); *head* is remembered as its head.

        Kept beside the settled histories, keyed by the head sha it names (``heads``: sha -> PR number), so a moved
        head is told once: asked again with the same *head*, it answers *head* itself.
        """
        heads: dict[str, int] = self._heads
        before = next((sha for sha, held in heads.items() if held == number), '')
        if before != head:
            heads.pop(before, None)
            heads[head] = number
            self._save()
        return before

    def _hold(self, sha: str, found: tuple[CommitStatus, ...]) -> tuple[CommitStatus, ...]:
        with self._lock:
            self._memo[sha] = found
            if sha and settled(found):
                self._keep(sha, found)
        return found

    def prefetch(self, shas: Iterable[str]) -> None:
        """Read every history of *shas* not yet held, :data:`READERS` at once: each is its own independent GET.

        Each reader asks through its own copy of the client (a client's last answer is per-reader state);
        the copies share its memo, so what one reads the pass reads once.
        """
        wanted = sorted({sha for sha in shas if sha and sha not in self._memo and sha not in self._kept})
        if len(wanted) <= 1:  # one read gains nothing from a pool
            for sha in wanted:
                self(sha)
            return

        def read(sha: str) -> None:
            self._hold(sha, self._read(copy.copy(self._client), sha))

        with ThreadPoolExecutor(max_workers=READERS) as pool:
            list(pool.map(read, wanted))

    def _keep(self, sha: str, history: tuple[CommitStatus, ...]) -> None:
        if self._path is None:
            return
        self._kept[sha] = [_as_json(one) for one in history]
        while len(self._kept) > KEPT:
            self._kept.pop(next(iter(self._kept)))
        self._save()

    def _save(self) -> None:
        if self._path is None:
            return
        durable_text(self._path, json.dumps({**self._kept, _HEADS: self._heads}))


def _as_json(status: CommitStatus) -> dict[str, Any]:
    """One status as the cache's JSON: the forge's post time as ISO text."""
    raw = dataclasses.asdict(status)
    raw['created'] = status.created.isoformat() if status.created else None
    return raw


def _from_json(raw: dict[str, Any]) -> CommitStatus:
    """The status :func:`_as_json` kept, its post time a datetime again."""
    created = raw.get('created')
    return CommitStatus(**{**raw, 'created': datetime.fromisoformat(created) if created else None})


__provenance__ = ('original',)

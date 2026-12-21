"""THE TASK AUTHORITY STORE: one append-only JSONL history per task ledger, in machine-home state.

:func:`store` names it (keyed by the ledger's resolved path, :func:`key_of`); :func:`locked` serializes its writers,
:func:`append` adds one event and :func:`events` reads them back. :func:`fold` brings a retired rem history in
verbatim, converting rem's millisecond ``at`` to seconds. What the events MEAN is :mod:`dev_lab.dev.taskauthority`'s.

THE SHARED RECORD (user ruling D163): the history is machine-local, so a grant issued on another seat could not be
verified here. :func:`share` therefore also writes each grant's ``granted``, ``consumed`` and ``revoked`` event into
the ledger itself, ``<ledger>/.authority/<id>.jsonl`` (:data:`SHARED_DIR`), and commits it there; the ledger's
publisher carries it to every seat, where :func:`shared` reads it back. One file per grant id, written only by the
seat that holds the grant, so two seats never conflict on it. The record keeps the grant's verb, slug, session,
prompt hash and time -- never the prompt text or the local transcript path. A grant older than the shared record
heals on its first check (:func:`heal`, from :func:`dev_lab.dev.taskauthority.problem`), and
``python -m dev_lab.dev.taskgrantstore share-history`` (:func:`share_history`) shares a machine's whole history once.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final, cast

from lab_commons.home import part
from lab_commons.log import emit

__all__ = [
    'LOCK_WAIT_S', 'SHARED_DIR', 'append', 'events', 'fold', 'heal', 'key_of', 'line', 'locked', 'main',
    'share', 'share_all', 'share_history', 'shared', 'store',
]  # fmt: skip

#: A UTF-16 surrogate standing alone: UTF-8 cannot hold it, so a store line writes it escaped (:func:`line`).
_LONE_SURROGATE: Final = re.compile('[\ud800-\udfff]')
#: How long a writer waits for the store's lock, in seconds.
LOCK_WAIT_S: Final = 30.0
#: rem dated its events in epoch MILLISECONDS: an ``at`` above this is one (epoch seconds reach it in the year 5138).
MS_FLOOR: Final = 1e11
#: The ledger directory holding each grant's shared record (a leading dot: never a task slug).
SHARED_DIR: Final = '.authority'
#: The fields a shared record never carries: the user's words and this machine's transcript path.
_PRIVATE: Final = frozenset({'prompt', 'transcript'})


def key_of(ledger: Path) -> str:
    """The store's key for *ledger*: the first 16 hex of the SHA-256 of its resolved path."""
    return hashlib.sha256(str(ledger.resolve()).encode('utf-8')).hexdigest()[:16]


def store(ledger: Path) -> Path:
    """The one authority history of *ledger*: ``<machine home>/state/task-authority/<key>.jsonl``."""
    return part('state') / 'task-authority' / f'{key_of(ledger)}.jsonl'


@contextlib.contextmanager
def locked(file: Path) -> Iterator[None]:
    """Hold *file*'s store lock for the block; ``TimeoutError`` past :data:`LOCK_WAIT_S`."""
    from dev_lab.dev.servelock import held  # noqa: PLC0415 -- the prompt hook imports nothing it does not use

    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        with held(file.with_suffix('.lock')) as mine:
            if mine:
                yield
                return
        if time.monotonic() > deadline:
            msg = f'the authority store {file.as_posix()} stayed locked {LOCK_WAIT_S:g} s; retry'
            raise TimeoutError(msg)
        time.sleep(0.02)


def events(ledger: Path) -> list[dict[str, object]]:
    """Every event of *ledger*'s history, in order; an unreadable line is skipped."""
    try:
        text = store(ledger).read_text(encoding='utf-8')
    except OSError:
        return []
    out: list[dict[str, object]] = []
    for line in text.splitlines():
        with contextlib.suppress(ValueError):
            if isinstance(event := json.loads(line), dict):
                out.append(cast('dict[str, object]', event))
    return out


def line(event: dict[str, object]) -> str:
    """*event* as one JSON line, readable words kept and every lone surrogate written as its JSON escape.

    B108, measured 2026-12-19: a prompt reading ``approve <code>`` then Chinese words carried a lone surrogate
    (U+DC90), and the UTF-8 store refused it, so the approval granted nothing. The escape reads back as the same
    string, so the recorded prompt still equals the transcript's line the proof compares it with.
    """
    return _LONE_SURROGATE.sub(lambda one: f'\\u{ord(one[0]):04x}', json.dumps(event, ensure_ascii=False)) + '\n'


def append(file: Path, event: dict[str, object]) -> None:
    """Append *event* to store *file* as one JSON line (:func:`line`); the caller holds :func:`locked`."""
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open('a', encoding='utf-8', newline='\n') as out:
        out.write(line(event))


def _shared_file(ledger: Path, grant: str) -> Path:
    return ledger / SHARED_DIR / f'{grant}.jsonl'


def shared(ledger: Path, grant: str) -> list[dict[str, object]]:
    """Every event of grant *grant*'s shared record in *ledger*, in order; ``[]`` when the ledger holds none."""
    if not grant.isalnum():  # an id names one file below SHARED_DIR, never a path
        return []
    try:
        text = _shared_file(ledger, grant).read_text(encoding='utf-8')
    except OSError:
        return []
    out: list[dict[str, object]] = []
    for line in text.splitlines():
        with contextlib.suppress(ValueError):
            if isinstance(event := json.loads(line), dict):
                out.append(cast('dict[str, object]', event))
    return out


def _public(event: dict[str, object]) -> dict[str, object]:
    return {k: v for k, v in event.items() if k not in _PRIVATE}


def _commit(ledger: Path, message: str, rels: Sequence[str]) -> None:
    """Commit *rels* in *ledger*, taking its lock unless this process holds it; nothing for a ledger with no git."""
    from dev_lab.dev._task_io import commit, holding, locked  # noqa: PLC0415 -- the prompt hook loads it only to grant

    if not rels or not (ledger / '.git').exists():
        return
    if holding(ledger):
        commit(ledger, message, *rels)
        return
    with locked(ledger):
        commit(ledger, message, *rels)


def _write(ledger: Path, event: dict[str, object]) -> str:
    """Append *event*'s public fields to its grant's shared record; the record's path relative to *ledger*."""
    grant = str(event['id'])
    file = _shared_file(ledger, grant)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open('a', encoding='utf-8', newline='\n') as out:
        out.write(line(_public(event)))
    return f'{SHARED_DIR}/{grant}.jsonl'


def share(ledger: Path, event: dict[str, object]) -> None:
    """Append *event* (its private fields dropped) to its grant's shared record in *ledger* and commit it there.

    A ledger that is no git clone has no seat to share with: the record is written and nothing committed. The commit
    takes the ledger lock unless this process already holds it (a task verb spending the grant).
    """
    _commit(ledger, f'chore(tasks): authority {event["id"]} {event["event"]}', [_write(ledger, event)])


def share_all(ledger: Path, grants: Sequence[dict[str, object]]) -> None:
    """Share every grant of *grants* in ONE ledger commit; a failed commit is SAID, never raised (B162).

    The grants already stand in this machine's store, which is what a spend reads; only their shared copy waits.
    """
    from dev_lab.dev._task_io import TaskRefused  # noqa: PLC0415 -- the prompt hook loads it only to grant

    rels = list(dict.fromkeys(_write(ledger, grant) for grant in grants))
    try:
        _commit(ledger, f'chore(tasks): authority {" ".join(str(g["id"]) for g in grants)} granted', rels)
    except (TaskRefused, TimeoutError) as failed:
        cause = str(failed).partition('\n')[0]
        emit(f'[task] {len(grants)} grant(s) stand on this machine, but their shared record was not committed: '
             f'{cause}\nDoor: python -m dev_lab.dev.taskgrantstore share-history')  # fmt: skip


_SHARED_EVENTS: Final = frozenset({'granted', 'consumed', 'revoked'})


def _heal(ledger: Path, grant: str, local: Sequence[dict[str, object]]) -> list[str]:
    have = {json.dumps(e, sort_keys=True) for e in shared(ledger, grant)}
    missing = [e for e in local if e.get('id') == grant and e.get('event') in _SHARED_EVENTS
               and json.dumps(_public(e), sort_keys=True) not in have]  # fmt: skip
    return list(dict.fromkeys(_write(ledger, e) for e in missing))


def heal(ledger: Path, grant: str) -> int:
    """Share every event of *grant* this machine holds that the shared record lacks (a grant older than D163)."""
    local = events(ledger)
    before = len(shared(ledger, grant))
    _commit(ledger, f'chore(tasks): authority {grant} shared from its history', _heal(ledger, grant, local))
    return len(shared(ledger, grant)) - before


def share_history(ledger: Path) -> int:
    """Share every grant of this machine's history the ledger lacks, in one commit; how many events were added."""
    local = events(ledger)
    grants = list(dict.fromkeys(str(e['id']) for e in local if e.get('event') == 'granted' and 'id' in e))
    before = sum(len(shared(ledger, g)) for g in grants)
    rels = [rel for grant in grants if str(grant).isalnum() for rel in _heal(ledger, grant, local)]
    _commit(ledger, 'chore(tasks): authority history shared (D163)', list(dict.fromkeys(rels)))
    return sum(len(shared(ledger, g)) for g in grants) - before


def main(argv: Sequence[str] | None = None) -> int:
    """``share-history``: write this machine's grant history to the shared ledger (D163), once per event."""
    from dev_lab.dev.taskledger import ledger  # noqa: PLC0415

    args = list(sys.argv[1:] if argv is None else argv)
    if args != ['share-history']:
        emit('usage: python -m dev_lab.dev.taskgrantstore share-history')
        return 2
    emit(f'[task] {share_history(ledger())} authority event(s) shared to the ledger')
    return 0


def fold(ledger: Path, lines: Sequence[str]) -> int:
    """Append each JSON event line of a retired history not already in the store; how many were added."""
    file = store(ledger)
    with locked(file):
        have = {json.dumps(e, sort_keys=True) for e in events(ledger)}
        added = 0
        for line in lines:
            try:
                raw: object = json.loads(line)
            except ValueError:
                continue
            if not isinstance(raw, dict):
                continue
            event = cast('dict[str, object]', raw)
            if isinstance(stamp := event.get('at'), int | float) and stamp > MS_FLOOR:
                event['at'] = stamp / 1000  # rem's milliseconds, migrated once here
            if (canon := json.dumps(event, sort_keys=True)) not in have:
                append(file, event)
                have.add(canon)
                added += 1
    return added


if __name__ == '__main__':
    raise SystemExit(main())

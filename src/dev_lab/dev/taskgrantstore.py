"""THE TASK AUTHORITY STORE: one append-only JSONL history per task ledger, in machine-home state.

:func:`store` names it (keyed by the ledger's resolved path, :func:`key_of`); :func:`locked` serializes its writers,
:func:`append` adds one event and :func:`events` reads them back. :func:`fold` brings a retired rem history in
verbatim, converting rem's millisecond ``at`` to seconds. What the events MEAN is :mod:`dev_lab.dev.taskauthority`'s.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Final, cast

from lab_commons.home import part

__all__ = ['LOCK_WAIT_S', 'append', 'events', 'fold', 'key_of', 'locked', 'store']

#: How long a writer waits for the store's lock, in seconds.
LOCK_WAIT_S: Final = 30.0
#: rem dated its events in epoch MILLISECONDS: an ``at`` above this is one (epoch seconds reach it in the year 5138).
MS_FLOOR: Final = 1e11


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


def append(file: Path, event: dict[str, object]) -> None:
    """Append *event* to store *file* as one JSON line; the caller holds :func:`locked`."""
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open('a', encoding='utf-8', newline='\n') as out:
        out.write(json.dumps(event, ensure_ascii=False) + '\n')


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

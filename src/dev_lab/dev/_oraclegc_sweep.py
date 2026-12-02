"""What :mod:`dev_lab.dev.oraclegc` writes and deletes: the report, its confirmation token, the one delete.

THE DELETE IS BOUND TO ITS LIST. :func:`token` is a digest of exactly the keys (and sizes) a report lists as
unnamed; :func:`delete` recomputes it from the store as it is NOW and refuses any other token, so nothing is deleted
that the person confirming did not have listed in front of them -- and a store or a lock that moved since makes the
old token worthless. The list is :attr:`~dev_lab.dev.oraclegc.Report.unnamed` and nothing else: a key carrying a
lock-named sha256, under any prefix, is never in it.

:class:`Bucket` is the declared store whole (``[storage] objects``): every key under its path, since every byte
counts against the cap.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.objects import OBJECTS_PREFIX, RcloneObjects

from dev_lab.dev.artifactstores import RcloneStore
from dev_lab.dev.storage import lock_objects

if TYPE_CHECKING:
    from dev_lab.dev.oraclegc import Held, Report, Store

__all__ = ['DOOR', 'Bucket', 'Refused', 'by_prefix', 'delete', 'misplaced', 'render', 'summary', 'token']

DOOR: Final = 'python -m dev_lab.dev.oraclegc report'
_GIB: Final = 1 << 30
_TOKEN_HEX: Final = 16


class Refused(RuntimeError):
    """Nothing was deleted (or no store could be read); the message names why and the door."""


def _size(count: int) -> str:
    return f'{count} bytes ({count / _GIB:.2f} GiB)'


def by_prefix(found: Report) -> list[tuple[str, int, int, int, int]]:
    """``(prefix, objects, bytes, unnamed objects, unnamed bytes)`` per top-level prefix, largest first."""
    rows: dict[str, tuple[int, int, int, int]] = {}
    for item in found.held:
        count, size, loose, loose_size = rows.get(item.prefix, (0, 0, 0, 0))
        unnamed = 0 if item.named else 1
        rows[item.prefix] = (count + 1, size + item.bytes, loose + unnamed, loose_size + unnamed * item.bytes)
    return sorted(((name, *row) for name, row in rows.items()), key=lambda row: (-row[2], row[0]))


def misplaced(found: Report) -> tuple[Held, ...]:
    """Lock-named objects kept anywhere but ``sha256/<their hex>``: never deleted, to be re-homed."""
    return tuple(
        item
        for item in found.held
        if item.named and not (len(item.named) == 1 and item.key == f'{OBJECTS_PREFIX}/{item.named[0]}')
    )


def _lines(doomed: Sequence[Held]) -> Iterator[str]:
    return (f'{item.key}\t{item.bytes}' for item in sorted(doomed, key=lambda item: item.key))


def token(found: Report) -> str:
    """The confirmation token of exactly the keys and sizes *found* lists as unnamed."""
    return hashlib.sha256('\n'.join(_lines(found.unnamed)).encode('utf-8')).hexdigest()[:_TOKEN_HEX]


def summary(found: Report, *, cap: int | None) -> list[str]:
    """The totals: measured against the cap, per prefix, what no lock names, what is missing or misplaced."""
    total = sum(item.bytes for item in found.held)
    loose = sum(item.bytes for item in found.unnamed)
    against = 'no cap declared' if cap is None else f'cap {_size(cap)}, {"OVER" if total > cap else "under"} it'
    return [
        f'roots: {len(found.repos)} repos ({", ".join(found.repos)}), {found.refs} branches and archive tags',
        f'stored: {len(found.held)} objects, {_size(total)}; {against}',
        *(
            f'  {name}/: {count} objects, {_size(size)}; no lock names {loose_count} of them, {_size(loose_size)}'
            for name, count, size, loose_count, loose_size in by_prefix(found)
        ),
        f'lock-named and held: {len(found.held) - len(found.unnamed)} (outside sha256/: {len(misplaced(found))})',
        f'named by no lock: {len(found.unnamed)} objects, {_size(loose)}',
        f'named by a lock but missing: {len(found.missing)}',
    ]


def render(found: Report, *, now: datetime, cap: int | None) -> str:
    """The report as Markdown: the totals, then every list in full -- the delete list exactly."""
    lines = [
        f'# Oracle GC report -- {now:%Y-%m-%dT%H:%M:%SZ}',
        '',
        *(f'- {line.strip()}' for line in summary(found, cap=cap)),
        '',
        '## Lock-named objects outside sha256/ (never deleted; to be re-homed)',
        '',
        *(f'- `{item.key}` ({item.bytes} bytes) names {", ".join(item.named)}' for item in misplaced(found)),
        '',
        '## Named by a lock but missing',
        '',
        '| sha256 | named by |',
        '|---|---|',
        *(f'| `{m.sha256}` | {"<br>".join(m.named_by)} |' for m in found.missing),
        '',
        '## What --delete would delete',
        '',
        f'Exactly these {len(found.unnamed)} keys, which no lock on any root names. To delete them and nothing else:',
        '',
        f'    {DOOR} --delete --confirm {token(found)}',
        '',
        'The token is a digest of this list: it stops matching when the store or a lock moves.',
        '',
        '```',
        *_lines(found.unnamed),
        '```',
    ]
    return '\n'.join(lines) + '\n'


def delete(found: Report, store: Store, confirm: str, *, record: Path) -> int:
    """Delete exactly the unnamed keys of *found* through *store*; how many. *record* keeps the list handed over.

    Raises:
        Refused: no *confirm*, or one that is not the token of the current list.

    """
    doomed = found.unnamed
    want = token(found)
    if not confirm:
        msg = (
            f'--delete needs --confirm <token>: it would delete {len(doomed)} object(s), '
            f'{_size(sum(item.bytes for item in doomed))}. Read the list, then pass the token printed with it'
        )
        raise Refused(msg)
    if confirm != want:
        msg = (
            f'--confirm {confirm} is not the token of the current list of {len(doomed)} object(s): the store or a '
            'lock moved since the report that printed it, or it is another list`s. Nothing was deleted; read the '
            'fresh list'
        )
        raise Refused(msg)
    if doomed:
        store.delete([item.key for item in doomed], record)
    return len(doomed)


@dataclass(frozen=True)
class Bucket:
    """The declared object store, whole, as :class:`~dev_lab.dev.oraclegc.Store`."""

    objects: RcloneObjects

    @classmethod
    def declared(cls, tree: Path) -> Bucket:
        """The family's ``[storage] objects``, proven reached from *tree*; undeclared is :class:`Refused`."""
        try:
            objects = lock_objects(tree)
        except ValueError as unread:  # a refused [storage] declaration, or a store this machine does not reach
            raise Refused(str(unread)) from unread
        if objects is None:
            msg = (
                'the family declares no object store: there is nothing to collect -- [storage] objects = '
                '"<remote>:<path>" with objects_cap = "<n> GiB" in the family file'
            )
            raise Refused(msg)
        return cls(objects)

    def _rclone(self) -> RcloneStore:
        return RcloneStore(self.objects.remote, '', self.objects.rclone)

    def files(self) -> list[dict[str, Any]]:
        """Every file under the store's path, keys from its root."""
        return self._rclone().files('')

    def delete(self, keys: Sequence[str], record: Path) -> None:
        """Hand rclone exactly *keys* (``--files-from-raw`` *record*): no pattern, no prefix, no directory."""
        record.write_text(''.join(f'{key}\n' for key in keys), encoding='utf-8', newline='\n')
        self._rclone().run('delete', '--files-from-raw', str(record), self.objects.remote)

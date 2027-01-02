"""A FAILED VERDICT'S TESTS, READ FROM ITS RUN RECORDS -- ``forge records failures <sha> [--part <part>]``.

A ``tests/<part>`` FAIL names its first red ids (:mod:`dev_lab.dev.partfacts`); this is the door to all of
them. A part's record is its newest FINAL ``run-<sha>-<part>-<req>.json.gz`` on the records home
(:mod:`dev_lab.dev.forgerecords`), whichever forge holds it, and its red ids are its decided misses, each with its
status and its reason -- the log excerpt the run kept. An id the run never decided (cut at its wall, out of memory,
lost) is no red and is listed after them as UNANSWERED: left out, 13 of them read as answered (2026-12-29). Without
``--part`` every part held at the sha is read.

TWO SHAPES SHARE THE NAME. A finished run's record carries ``cells``; a run still in flight has only its
ledger (:func:`dev_lab.dev.forgerunshow.ledger_name`, ``run-<sha>-<part>-rounds.json.gz``), which carries the ids
its folded rounds lost so far and no cells. The ledger is mutable, so it may be the newest file of its row even
after the run ended: it is never taken for the record. A part with only a ledger prints what it lost so far; a
held file of neither shape is named with the door that prints it whole (``records get <name>``).
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lab_commons.hpc.records import cells_of
from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerecordkeep import sha_row
from dev_lab.dev.forgerecords import Attachment, listing
from dev_lab.dev.forgerunshow import ledger_name
from dev_lab.dev.partfacts import red_ids

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from lab_commons.hpc.testcells import TestCell

    from dev_lab.dev.forgework import Client

__all__ = ['cells_at', 'failures', 'main', 'record_of']

_LIST_DOOR = '`python -m dev_lab.dev.forge records list`'


def _held(client: Client, sha: str, part: str | None) -> dict[tuple[str, str], list[Attachment]]:
    """``{(full sha, row): its files, oldest first}`` of every record at *sha* (a prefix) -- of *part* when named."""
    held: dict[tuple[str, str], list[Attachment]] = {}
    for item in listing(client):
        if (row := sha_row(item.name)) and row[0].startswith(sha) and part in {None, row[1]}:
            held.setdefault(row, []).append(item)
    return held


def _final(sha: str, row: str, items: Sequence[Attachment]) -> Attachment | None:
    """The newest of *items* that is a final record, never the row's in-flight ledger."""
    finals = [item for item in items if item.name != ledger_name(sha, row)]
    return finals[-1] if finals else None


def record_of(client: Client, sha: str, part: str) -> Attachment | None:
    """The newest final run record of *part* at *sha* (a full sha or a prefix); ``None`` if none is held."""
    found = [one for (full, _row), items in _held(client, sha, part).items() if (one := _final(full, part, items))]
    return found[-1] if found else None


def _body(client: Client, item: Attachment) -> dict[str, Any]:
    return json.loads(gzip.decompress(client.download(item.url)).decode('utf-8'))


def cells_at(client: Client, sha: str, part: str) -> dict[str, TestCell] | None:
    """Every cell of *part*'s newest final record at *sha*; ``None`` when none is held."""
    item = record_of(client, sha, part)
    return None if item is None else cells_of(_body(client, item))


def _excerpt(node: str, word: str, why: str) -> str:
    """``<id>  <word>  <why>``, a multi-line why indented under its id."""
    return f'{node}  {word}  {why}'.rstrip().replace('\n', '\n    ')


def _record_lines(item: Attachment, body: Mapping[str, Any]) -> list[str]:
    cells = cells_of(dict(body))
    red = red_ids(cells)
    open_ids = [node for node, cell in cells.items() if not cell.status.decided]
    unanswered = f' and {len(open_ids)} UNANSWERED' if open_ids else ''
    head = f'{item.name}: {len(red)} red{unanswered} of {len(cells)} -- {item.url}'
    return [head] + [_excerpt(node, cells[node].status.value, cells[node].why) for node in [*red, *open_ids]]


def _ledger_lines(item: Attachment, body: Mapping[str, Any], sha: str) -> list[str]:
    lost = [one for done in body.get('rounds') or () for one in done.get('lost') or ()]
    head = (
        f'{item.name}: in flight, no final record yet -- its rounds lost {len(lost)} id(s) so far; the run '
        f'as a whole: `python -m dev_lab.dev.forge run show {sha[:12]}` -- {item.url}'
    )
    return [head] + [_excerpt(str(one.get('id')), str(one.get('kind')), str(one.get('why') or '')) for one in lost]


def _row_lines(client: Client, sha: str, row: str, items: Sequence[Attachment]) -> list[str]:
    """What *row*'s files at *sha* say: the final record's red ids, else the ledger's losses, else why neither."""
    item = _final(sha, row, items) or items[-1]
    body = _body(client, item)
    if 'cells' in body:
        return _record_lines(item, body)
    if 'rounds' in body:
        return _ledger_lines(item, body, sha)
    keys = ', '.join(sorted(body)) or 'nothing'
    door = f'`python -m dev_lab.dev.forge records get {item.name}`'
    return [
        f'{item.name}: neither a final record (no cells) nor an in-flight ledger (no rounds), it holds {keys} -- {door}'
    ]


def failures(client: Client, sha: str, part: str | None = None) -> list[str]:
    """Per part held at *sha* (only *part* when named): a heading line, then one line per red id with its excerpt.

    Raises:
        LookupError: no record of *sha* (of *part*) is held, naming the records home's door.
        ValueError: *sha* is a prefix of more than one held sha.

    """
    held = _held(client, sha, part)
    if not held:
        msg = f'no {part or "run"} record of {sha[:12]} on the records home -- list them: {_LIST_DOOR}'
        raise LookupError(msg)
    if len(shas := sorted({full for full, _row in held})) > 1:
        msg = f'{sha} is ambiguous on the records home: it starts {", ".join(one[:12] for one in shas)}; give more'
        raise ValueError(msg)
    return [line for (full, row), items in sorted(held.items()) for line in _row_lines(client, full, row, items)]


def main(argv: Sequence[str] | None = None, *, client: Client | None = None) -> int:
    """``records failures <sha> [--part <part>]``: print every red id; exit 1 naming why when none can be read."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge records failures', description=__doc__.splitlines()[0])
    parser.add_argument('verb', choices=['failures'])
    parser.add_argument('sha', help='the judged commit: a full sha or a prefix')
    parser.add_argument('--part', help='the tests/<part> whose record is read (default: every part held at the sha)')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        emit('\n'.join(failures(client or client_for(Path.cwd()), args.sha, args.part)))
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        return 1
    except KeyError as missing:
        emit(
            f'[records] a record at {args.sha[:12]} lacks the field {missing} its shape needs; find it with '
            f'{_LIST_DOOR} and print it whole: `python -m dev_lab.dev.forge records get <name>`',
            err=True,
        )
        return 1
    except (LookupError, OSError, ValueError) as failed:
        emit(f'[records] {failed}', err=True)
        return 1
    return 0

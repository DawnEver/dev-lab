"""A FAILED VERDICT'S TESTS, READ FROM ITS RUN RECORD -- ``forge records failures <sha> [--part base]``.

A ``tests/<part>`` FAIL names its first red ids (:mod:`dev_lab.dev.partfacts`); this is the door to all of
them. The record is the newest ``run-<sha>-<part>-...`` on the records home (:mod:`dev_lab.dev.forgerecords`),
whichever forge holds it, and its red ids are its decided misses, each with its status and reason.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from lab_commons.hpc.needsets import BASE
from lab_commons.hpc.records import cells_of
from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerecordkeep import sha_row
from dev_lab.dev.forgerecords import Attachment, listing
from dev_lab.dev.partfacts import red_ids

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.forgework import Client

__all__ = ['failures', 'main', 'record_of']


def record_of(client: Client, sha: str, part: str = BASE) -> Attachment | None:
    """The newest run record of *part* at *sha* (a full sha or a prefix) on the records home; ``None`` if none."""
    held = [
        item for item in listing(client) if (row := sha_row(item.name)) and row[0].startswith(sha) and row[1] == part
    ]
    return held[-1] if held else None


def failures(client: Client, sha: str, part: str = BASE) -> list[str]:
    """One line per red id of *part*'s record at *sha* (``<id>  <status>  <reason>``), after a heading line.

    Raises :class:`LookupError` naming the records home's door when no such record is stored.
    """
    found = record_of(client, sha, part)
    if found is None:
        msg = (
            f'no {part} run record of {sha[:12]} on the records home -- list them: '
            '`python -m dev_lab.dev.forge records list`'
        )
        raise LookupError(msg)
    cells = cells_of(json.loads(gzip.decompress(client.download(found.url))))
    red = red_ids(cells)
    lines = [f'{found.name}: {len(red)} red of {len(cells)} -- {found.url}']
    return lines + [f'{node}  {cells[node].status.value}  {cells[node].why}'.rstrip() for node in red]


def main(argv: Sequence[str] | None = None, *, client: Client | None = None) -> int:
    """``records failures <sha> [--part base]``: print every red id; exit 1 naming why when none can be read."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge records failures', description=__doc__.splitlines()[0])
    parser.add_argument('verb', choices=['failures'])
    parser.add_argument('sha', help='the judged commit: a full sha or a prefix')
    parser.add_argument('--part', default=BASE, help='the tests/<part> whose record is read (default: base)')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        emit('\n'.join(failures(client or client_for(Path.cwd()), args.sha, args.part)))
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        return 1
    except (LookupError, OSError, ValueError) as failed:
        emit(f'[records] {failed}', err=True)
        return 1
    return 0

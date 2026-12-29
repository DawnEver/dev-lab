"""WHAT A RECORDS PRUNE KEEPS -- the record names, the live shas and the selection, with no forge call.

A run record is named ``run-<sha>-<row>-<req>.json.gz`` and a compute unit result
``unit-<unit>-g<generation>-<result>.tar.<ext>``; :func:`doomed_of` reads only those names. A record stays while
its sha is live (:func:`kept_shas`: every ``origin`` tip, the newest first-parent commits of trunk and of integration,
and the heads those merged) and it is among
the newest :data:`RECORDS_PER_ROW` of its row; a unit result stays while it is among the newest
``unit_results``, a compile receipt (:mod:`dev_lab.dev.compilereceipt`) among the newest
:data:`COMPILE_RECEIPTS`. :mod:`dev_lab.dev.forgerecords` lists the home and deletes what this names.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.partrows import is_row

if TYPE_CHECKING:
    from dev_lab.dev.forgerecords import Attachment

__all__ = [
    'COMPILE_RECEIPT',
    'COMPILE_RECEIPTS',
    'DEFAULT_KEEP_TRUNK',
    'GENERATIONLESS_UNIT_RESULT',
    'RECORDS_PER_ROW',
    'UNIT_RESULT',
    'doomed_of',
    'generationless_of',
    'kept_shas',
    'sha_of',
    'sha_row',
]

#: How many first-parent commits of each long-lived line keep their records by default.
DEFAULT_KEEP_TRUNK: Final = 20

#: How many records one sha's row keeps, newest first: a re-run or a local verify supersedes the older one, so
#: the home grows with shas and never with re-runs (2026-11-15: one sha held a record per verify).
RECORDS_PER_ROW: Final = 2

#: ``run-<sha>-<row>-<req>.json.gz``; the row is a part or an OS-qualified row (``base@windows``), judged by
#: :func:`dev_lab.dev.partrows.is_row` -- 2026-11-15: a ``[a-z]+`` part read no row record, and none was pruned.
_RECORD_NAME: Final = re.compile(r'^run-(?P<sha>[0-9a-f]{40})-(?P<row>[^-/]+)-[^/]+\.json\.gz$')
#: A compute unit result (:func:`dev_lab.dev.forgeunit.result_name`), whatever archive it was posted as.
UNIT_RESULT: Final = re.compile(
    r'^unit-(?P<unit>[0-9a-f]{64})-g(?P<generation>\d+)-(?P<result>[0-9a-f]{64})\.tar\.[a-z]+$'
)
#: A pass of the merged result's compile (:mod:`dev_lab.dev.compilereceipt`): a cache, a lost one is compiled again.
#: Its name begins with what was compiled; one of before 2026-12-29 does not, and is still pruned.
COMPILE_RECEIPT: Final = re.compile(r'^compiled-(?:[0-9a-f]{12}-)?[0-9a-f]{64}\.json$')
#: How many of them stay, newest first: a landing asks for the pass of hours ago, never of weeks ago.
COMPILE_RECEIPTS: Final = 64
#: A unit result named before results were keyed by generation (``unit-<unit>-<result>.tar.<ext>``): the old
#: format, deleted once by ``records purge-old-format`` and never read (a stored format migrates once).
GENERATIONLESS_UNIT_RESULT: Final = re.compile(r'^unit-[0-9a-f]{64}-[0-9a-f]{64}\.tar\.[a-z]+$')
_TRACKING: Final = 'refs/remotes/origin/'


def sha_row(name: str) -> tuple[str, str] | None:
    """The ``(sha, row)`` a record's file name carries, or ``None`` for a file that is not a run record."""
    found = _RECORD_NAME.match(name)
    return (found['sha'], found['row']) if found and is_row(found['row']) else None


def sha_of(name: str) -> str | None:
    """The sha a record's file name carries, or ``None`` for a file that is not a run record."""
    found = sha_row(name)
    return found[0] if found else None


def _git(root: Path, *args: str) -> str:
    return _door.run(
        [_GIT, '-C', str(root), *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
        timeout=_GIT_TIMEOUT_S,
    ).stdout


def kept_shas(root: Path, *, lines: Collection[str], keep_trunk: int) -> frozenset[str]:
    """Every ``origin`` tip, the newest *keep_trunk* first-parent commits of each of *lines*, the heads they merged.

    *lines* are the repo's long-lived branches, trunk and integration both: integration moves many times a day and is
    where the full runs are made (measured 2026-12-23: only main's history was kept, and a run of five hours lost its
    record minutes after it was published, for integration had moved on). A MERGED HEAD COUNTS WITH ITS MERGE: the full
    run was made at that head, and it is what the next one is compared against (2026-12-29: a landed head's record went
    with its branch while the next head's comparison was still open).

    Read from the remote-tracking refs, so the caller fetches first; nothing here touches the network.
    """
    tips = _git(root, 'for-each-ref', '--format=%(objectname)', _TRACKING).split()
    refs = [f'{_TRACKING}{line}' for line in sorted(set(lines))]
    known = _git(root, 'for-each-ref', '--format=%(refname)', *refs).split() if refs else []
    newest = ('rev-list', '--first-parent', '--parents', f'-{keep_trunk}')
    lineage = [line.split() for ref in known if ref in refs for line in _git(root, *newest, ref).splitlines()]
    return frozenset(tips).union(*((commit, *parents[1:]) for commit, *parents in lineage))


def doomed_of(
    found: Sequence[Attachment], keep: Collection[str], *, unit_results: int, per_row: int
) -> tuple[Attachment, ...]:
    """What a prune deletes of *found*, oldest first; anything not named here stays.

    Records of shas not in *keep*, each kept sha's row's records but the newest *per_row*, every unit
    result but the newest *unit_results*, and every compile receipt but the newest :data:`COMPILE_RECEIPTS`.
    """
    units = [item for item in found if UNIT_RESULT.match(item.name)]
    compiled = [item for item in found if COMPILE_RECEIPT.match(item.name)]
    stale = {item.id for item in units[: max(len(units) - unit_results, 0)]}
    stale.update(item.id for item in compiled[: max(len(compiled) - COMPILE_RECEIPTS, 0)])
    rows: dict[tuple[str, str], list[int]] = {}
    for item in found:
        key = sha_row(item.name)
        if key is None:
            continue
        if key[0] not in keep:
            stale.add(item.id)
        else:
            rows.setdefault(key, []).append(item.id)
    for ids in rows.values():
        stale.update(sorted(ids)[: max(len(ids) - per_row, 0)])
    return tuple(item for item in found if item.id in stale)


def generationless_of(found: Sequence[Attachment]) -> tuple[Attachment, ...]:
    """The unit results of *found* named in the old, generation-less format; nothing else ever matches."""
    return tuple(item for item in found if GENERATIONLESS_UNIT_RESULT.match(item.name))


# the prune selection split out of forgerecords (2026-11-15)
__provenance__ = ('original',)

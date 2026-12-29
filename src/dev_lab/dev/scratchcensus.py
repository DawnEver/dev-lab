"""THE SCRATCH CENSUS: every scratch entry with its size, age, likely owner and class -- READ-ONLY, the hookless line.

RECORDS-NEVER-LAND-IN-SCRATCH (PROPOSED, :mod:`dev_lab.dev.scratchrecords`) refuses a record at the write; this is
what still finds the records a machine without hooks lets through (user ruling D500, 2026-12-04: hooks stay disabled
on one workstation) and the ones written before the rule. It NEVER moves, clears or deletes anything: routing a
record to its owner is the integrator's, and emptying scratch is :mod:`dev_lab.dev.scratch` ``discard``'s, one
entry at a time naming its reason.

Unlike ``python -m dev_lab.dev.scratch list`` (:mod:`dev_lab.dev.scratch`: untracked entries, oldest first, by the
owner record alone), the census CLASSIFIES each entry and is sorted by size:

* ``record`` -- it holds record files (:func:`~dev_lab.dev.scratchrecords.record_kind`) and no code;
* ``experiment`` -- it holds code (a record file inside it is still counted and listed);
* ``unknown`` -- neither: data, figures, an unnamed text file.

AND SUGGESTS ITS EXIT (PROPOSED 2026-12-08, :func:`dev_lab.dev._scratch_verdict.suggest`): ``promote-src``,
``promote-memory``, ``promote-log`` or ``discard:<reason>`` (pycache, regenerable-forge-dump, run-output, empty, and
regenerable when git holds every file: a spent source snapshot); ``spent-helper`` is never suggested -- only the agent
knows a step is done.

THE LIKELY OWNER is the session the scratch owner record names (:mod:`dev_lab.dev._scratch_owners`), else the tag a
seat writes as the first line of a record (``[WS5·1] ...``), else ``-``. Git cannot tell: scratch is never committed.

THREE CALLERS, one reading (:func:`census`):

* ``python -m dev_lab.dev.scratchcensus [ROOT] [--top N]`` -- the table and a summary by class;
* the ``SessionStart`` scratch notice (:func:`dev_lab.dev.scratch.scratch_reminder`) names the records found;
* the machine hearer's tick (:func:`dev_lab.dev.forgefeed.run` calls :func:`tick`) -- a daemon, so it runs where no
  hook does -- reports each NEW record of every declared checkout ONCE, at most every :data:`EVERY_S`, into the inbox
  of each integrator session (:mod:`dev_lab.dev.hpcaccount.session`, read hooklessly by ``forgefeed await``); a
  record is told again only after it left scratch and came back. With no integrator to tell, nothing is marked told.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast

from lab_commons.log import emit

from dev_lab.dev import _forgefeed_inbox
from dev_lab.dev._scratch_clear import SCRATCH_README
from dev_lab.dev._scratch_owners import entries, owners
from dev_lab.dev._scratch_verdict import held_files, suggest
from dev_lab.dev.codeplace import CODE_SUFFIXES, PRUNED_NAMES, PlacementNotDeclared, scratch_placement
from dev_lab.dev.forgethreads import feed_dir, read_json
from dev_lab.dev.scratchrecords import DOOR, RULE_ID, record_kind

__all__ = ['EVERY_S', 'Entry', 'census', 'integrator_sessions', 'main', 'summary', 'tick']

#: How often the hearer walks the declared checkouts' scratch: a record waits for a person, so half an hour is prompt.
EVERY_S: Final = 1800.0
_DAY_S: Final = 86400.0
_KIB: Final = 1024
#: A seat's tag on a record's first line: ``[WS5·1] ...``, ``[WS7 · claude · pr/x/y]``.
_TAG: Final = re.compile(r'^\[([^\]\n]{1,60})\]')
#: How many records one hearer line names before it says how many more.
_SHOWN: Final = 8

type Kind = Literal['record', 'experiment', 'unknown']


@dataclass(frozen=True, slots=True)
class Entry:
    """One scratch entry: repo-relative path, bytes, days since its newest file changed, owner, class.

    *records* holds ``(repo-relative path, bytes)`` of every record file at or under it.
    """

    rel: str
    size: int
    age_days: float
    owner: str
    kind: Kind
    records: tuple[tuple[str, int], ...]
    suggested: str = 'promote-memory'


def _files(entry: Path) -> list[Path]:
    """The regular files at or under *entry*, never following a link and skipping tool state (``.git``, venvs)."""
    if entry.is_symlink() or entry.is_junction():
        return []
    if not entry.is_dir():
        return [entry]
    return [
        path
        for path in entry.rglob('*')
        if not PRUNED_NAMES.intersection(path.relative_to(entry).parts[:-1])
        and not path.is_symlink()
        and path.is_file()
    ]


def _tag(files: Iterable[Path]) -> str | None:
    """The seat tag on the first line of the first readable record (else text) file among *files*."""
    for path in sorted(files, key=lambda p: (record_kind(p.name) is None, p.as_posix()))[:5]:
        with contextlib.suppress(OSError):
            with path.open('rb') as handle:
                head = handle.read(200).decode('utf-8', errors='replace')
            if found := _TAG.match(head):
                return found.group(1).strip()
    return None


def census(root: Path, *, now: float | None = None) -> list[Entry]:
    """Every entry of *root*'s declared scratch (never its README), largest first; ``[]`` without one."""
    try:
        scratch = root / scratch_placement(root).scratch
    except PlacementNotDeclared:
        return []
    if not scratch.is_dir():
        return []
    stamp = time.time() if now is None else now
    records = owners(root)
    found: list[Entry] = []
    held_by = {name: entry for name, entry in entries(scratch).items() if name != SCRATCH_README}
    in_git = held_files(list(held_by.values()))
    for name, entry in held_by.items():
        files = _files(entry)
        stats = {path: path.lstat() for path in files}
        newest = max((one.st_mtime for one in stats.values()), default=entry.lstat().st_mtime)
        held = tuple(
            (path.relative_to(root).as_posix(), stats[path].st_size) for path in files if record_kind(path.name)
        )
        code = any(path.suffix.casefold() in CODE_SUFFIXES for path in files)
        kind: Kind = 'experiment' if code else 'record' if held else 'unknown'
        owner = records.get(name)
        who = f'session {owner.session}' if owner else _tag(files) or '-'
        rel = entry.relative_to(root).as_posix()
        size = sum(one.st_size for one in stats.values())
        found.append(Entry(rel, size, (stamp - newest) / _DAY_S, who, kind, held, suggest(entry, in_git)))
    return sorted(found, key=lambda one: (-one.size, one.rel))


def _bytes(size: float) -> str:
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < _KIB or unit == 'GB':
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= _KIB
    return f'{size:.1f} GB'


def summary(entries: list[Entry]) -> list[str]:
    """The summary lines: entries and bytes per class, then the record files and the door."""
    lines: list[str] = []
    for kind in ('record', 'experiment', 'unknown'):
        mine = [one for one in entries if one.kind == kind]
        lines.append(f'{kind:<10}  {len(mine):>4} entries  {_bytes(sum(one.size for one in mine)):>10}')
    held = [record for one in entries for record in one.records]
    lines.append(
        f'{RULE_ID} (PROPOSED): {len(held)} record file(s), {_bytes(sum(size for _, size in held))}, under scratch. '
        f'Door: {DOOR} Read-only: nothing was moved; routing them is the integrator`s.'
    )
    return lines


def integrator_sessions() -> list[str]:
    """The sessions with an inbox on this machine whose own credential holds the integrator role."""
    from dev_lab.dev.hpcaccount.session import INTEGRATOR, held  # noqa: PLC0415 -- the consent client, only on a tick

    return [session for session in _forgefeed_inbox.sessions() if INTEGRATOR in held(session=session)]


def _store() -> Path:
    return feed_dir() / 'scratch-records.json'


def _line(root: Path, fresh: list[tuple[str, int, str]]) -> str:
    named = ', '.join(f'{rel} ({_bytes(size)}, {owner})' for rel, size, owner in fresh[:_SHOWN])
    more = f' and {len(fresh) - _SHOWN} more' if len(fresh) > _SHOWN else ''
    return (
        f'{RULE_ID}: {len(fresh)} new record(s) under {root.as_posix()}/scratch: {named}{more}. Door: {DOOR} '
        f'Census: python -m dev_lab.dev.scratchcensus {root.as_posix()} (read-only; nothing was moved).'
    )


def tick(
    checkouts: Iterable[Path],
    *,
    sessions: Callable[[], list[str]] = integrator_sessions,
    deliver: Callable[[str, str], object] = _forgefeed_inbox.deliver,
    now: float | None = None,
) -> int:
    """The hearer's census step: tell each NEW record once to every integrator session; how many were told.

    Runs at most every :data:`EVERY_S`. Read-only over the checkouts; it writes only its own told-set under the
    hearer's directory.
    """
    stamp = time.time() if now is None else now
    kept = cast('dict[str, object]', read_json(_store()))
    asked = kept.get('asked')
    if stamp - (float(asked) if isinstance(asked, int | float) else 0.0) < EVERY_S:
        return 0
    listed = kept.get('told')
    told = {str(one) for one in cast('list[object]', listed)} if isinstance(listed, list) else set[str]()
    current: set[str] = set()
    fresh: dict[Path, list[tuple[str, int, str]]] = {}
    for root in checkouts:
        with contextlib.suppress(OSError, ValueError):
            for entry in census(root, now=stamp):
                for rel, size in entry.records:
                    key = (root / rel).as_posix()
                    current.add(key)
                    if key not in told:
                        fresh.setdefault(root, []).append((rel, size, entry.owner))
    listeners = sessions() if fresh else []
    for root, found in fresh.items():
        for session in listeners:
            deliver(session, _line(root, found))
    told &= current  # a record that left scratch is told again if it comes back
    if listeners:
        told |= {(root / rel).as_posix() for root, found in fresh.items() for rel, _, _ in found}
    count = sum(len(found) for found in fresh.values()) if listeners else 0
    _store().parent.mkdir(parents=True, exist_ok=True)
    _store().write_text(json.dumps({'asked': stamp, 'told': sorted(told)}), encoding='utf-8')
    return count


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.scratchcensus [ROOT] [--top N]``: the census of ROOT's scratch (default: the cwd)."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.scratchcensus', description=main.__doc__)
    parser.add_argument('root', nargs='?', type=Path, default=Path.cwd())
    parser.add_argument('--top', type=int, default=0, help='list only the N largest entries (0: all)')
    args = parser.parse_args(argv)
    entries = census(args.root.resolve())
    for one in entries[: args.top or None]:
        inside = f'  [{len(one.records)} record file(s)]' if one.records and one.kind != 'record' else ''
        emit(
            f'{_bytes(one.size):>10}  {one.age_days:6.1f}d  {one.kind:<10}  {one.suggested:<22}  {one.owner:<14}  '
            f'{one.rel}{inside}'
        )
    for line in summary(entries):
        emit(line)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

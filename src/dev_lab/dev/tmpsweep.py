"""WRITES-STAY-IN-THE-TREE, the census and the sweep over the write-prone roots of :mod:`dev_lab.dev.writeroots`.

The shape of ``strays hook``: ONE census (:func:`census`, one level deep, never walked past a root's direct
entries), read by three callers --

* the ``Stop`` hook the stray census already rides (``python -m dev_lab.dev.strays hook``) REPORTS the scripts
  and notes written into a root within :data:`REPORT_WINDOW_S` (:func:`session_report`), blocking the stop once;
  it never deletes -- one Stop hook, two placement questions, so no second wiring. A file counts only when one of
  the SESSION'S OWN tool calls names it (:func:`tool_text`): a shared temp dir also holds what other live programs
  write (a service's port file), and laying that at the session's door asks it to break that program (#561);
* the command (``python -m dev_lab.dev.tmpsweep``) prints the census; ``--apply`` removes what :func:`sweep`
  admits, for a person or a scheduled task to run;
* :func:`sweep` itself, which removes an entry only when its root is a ``temp`` root, its name is OURS
  (:func:`dev_lab.dev.writeroots.owned_globs` -- another program's file is never touched), it is older than the age in
  EVERY file it holds (a fresh file is a live writer), it is no link or junction (never followed out of the root),
  it holds no ``.git`` (a checkout is somebody's work), and the filesystem lets go of it (an open file is kept).

Excluded paths (:func:`dev_lab.dev.writeroots.excluded_paths`: the harness ``claude/`` subtree, declared caches)
are never listed, so nothing can remove them.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import sys
import time
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from lab_commons.log import emit

from dev_lab.dev import strayleaks
from dev_lab.dev.disclosure import details_for
from dev_lab.dev.writeroots import (
    EXCLUDED_GLOBS_IN_TEMP,
    RULE_ID,
    Root,
    door_line,
    excluded_paths,
    fixed_drives,
    owned_globs,
    write_prone_roots,
)

__all__ = [
    'MAX_AGE_DAYS',
    'REPORT_WINDOW_S',
    'Entry',
    'census',
    'declared',
    'main',
    'named',
    'session_report',
    'sweep',
    'tool_text',
]

#: The age past which a ``temp`` root's entry is swept.
MAX_AGE_DAYS: Final = 7.0
#: How far back the Stop report looks: a working session's length, read as wall-clock time.
REPORT_WINDOW_S: Final = 12 * 3600.0
#: The tools whose call can write a file, and the input keys that name what it writes.
_WRITING_KEYS: Final = {
    'Write': ('file_path',),
    'Edit': ('file_path',),
    'MultiEdit': ('file_path',),
    'NotebookEdit': ('notebook_path',),
    'Bash': ('command',),
    'PowerShell': ('command',),
}
_SHOWN: Final = 5
_DAY: Final = 86400.0
#: A JSON escape in the tool-call text (``\\n``, a path's ``\\\\``): a separator, never a name's first letter.
_ESCAPE: Final = re.compile(r'\\.')
#: What cannot be part of a file name a tool call names: path separators, quotes, blanks and shell punctuation.
_SEPARATORS: Final = re.compile(r'[/"\'\s:;,|<>*?()\[\]{}=&`]+')


@dataclass(frozen=True, slots=True)
class Entry:
    """One direct entry of a write-prone root."""

    path: Path
    root: Root
    mtime: float


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _excluded(path: Path, excluded: Sequence[Path]) -> bool:
    return any(path == one or one in path.parents for one in excluded)


def _harness_named(name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, glob) for glob in EXCLUDED_GLOBS_IN_TEMP)


def _entry(child: Path, root: Root, skip: Sequence[Path]) -> Entry | None:
    """*child* of *root* as an entry, or ``None``: excluded, harness-named in temp, not a loose home file, or gone."""
    if _excluded(child, skip) or (root.kind == 'temp' and _harness_named(child.name)):
        return None
    try:
        if root.kind == 'home' and (child.name.startswith('.') or _linked(child) or not child.is_file()):
            return None
        return Entry(child, root, child.lstat().st_mtime)
    except OSError:
        return None  # absent, or gone between listing and stat


def census(roots: Iterable[Root], excluded: Iterable[Path]) -> list[Entry]:
    """Every direct entry of each root that exists, minus *excluded*; a ``home`` root lists loose non-dot files."""
    skip = tuple(excluded)
    found: list[Entry] = []
    for root in roots:
        try:
            children = sorted(root.path.iterdir())
        except OSError:
            continue  # absent or unreadable: nothing written there to name
        found.extend(entry for child in children if (entry := _entry(child, root, skip)) is not None)
    return found


def named(roots: Iterable[Root], excluded: Iterable[Path], names: Iterable[str]) -> list[Entry]:
    """The :func:`census` entries called one of *names*, found by name: one stat per name and root, no listing.

    The Stop report's half (HOOK-UNDER-FIVE-SECONDS, D24): a shared temp dir holds tens of thousands of entries, and
    listing it on every stop measured 18-33 s on a workstation; the session's own tool calls name a few files.
    """
    skip = tuple(excluded)
    wanted = sorted({name for name in names if name not in {'', '.', '..'}})
    return [entry for root in roots for name in wanted if (entry := _entry(root.path / name, root, skip)) is not None]


def _newest(path: Path) -> float:
    """The newest mtime in *path*'s tree; a link or JUNCTION is read, never entered.

    ``os.walk(followlinks=False)`` still enters a Windows junction, and a test once planted one naming its own
    parent (``alias/alias/...``): the walk then never ends.
    """
    newest = path.lstat().st_mtime
    stack = [path] if path.is_dir() and not _linked(path) else []
    while stack:
        for child in stack.pop().iterdir():
            if _linked(child):
                continue  # a link's own mtime is when it was made, not a writer's
            newest = max(newest, child.lstat().st_mtime)
            if child.is_dir():
                stack.append(child)
    return newest


def _ours(name: str, owned: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, glob) for glob in owned)


def _why_kept(entry: Entry, cutoff: float, linked: Callable[[Path], bool], owned: Sequence[str]) -> str | None:
    if entry.root.kind != 'temp':
        return f'a {entry.root.kind} root is reported, never swept'
    if not _ours(entry.path.name, owned):
        return "not ours: another program's entry is never swept"
    if linked(entry.path):
        return 'a link or junction is never followed'
    if (entry.path / '.git').exists():
        return 'a checkout'
    if _newest(entry.path) > cutoff:
        return 'written within the age: in use'
    return None


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def sweep(
    entries: Iterable[Entry],
    *,
    max_age_days: float = MAX_AGE_DAYS,
    now: float | None = None,
    linked: Callable[[Path], bool] = _linked,
    owned: Sequence[str] | None = None,
) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Remove each entry the module docstring admits; return ``(removed, [(kept, why)])``.

    *linked* says whether a path is a link or junction; a test injects it, because creating either needs a
    privilege or a platform the suite cannot assume. *owned* (default :func:`owned_globs`) names what is ours.
    """
    globs = owned_globs() if owned is None else tuple(owned)
    cutoff = (time.time() if now is None else now) - max_age_days * _DAY
    removed: list[Path] = []
    kept: list[tuple[Path, str]] = []
    for entry in entries:
        try:
            why = _why_kept(entry, cutoff, linked, globs)
            if why is None:
                _remove(entry.path)
                removed.append(entry.path)
                continue
        except OSError as exc:
            why = f'held or unreadable: {exc.strerror or exc}'
        kept.append((entry.path, why))
    return removed, kept


def tool_text(transcript: str | None) -> str:
    """Every input the session's tool calls carried, read from its transcript; ``''`` when there is none.

    Only the inputs of calls that WRITE count (:data:`_WRITING_KEYS`): prose, tool RESULTS, a Read's path or an Agent
    prompt name files the session did not write -- MEASURED 2026-12-02, a temp file another session wrote (its
    trailer another session's) was laid at this session's door because a call of this one named it.

    STREAMED one JSONL line at a time: every write of the whole session counts (a stray may be hours old), so no
    tail would do, and reading the file whole raised MemoryError in the ``strays`` Stop hook on a 250 MB transcript
    (2026-12-20), which the dispatcher then passed as "not a refusal" -- the check silently off.
    """
    if not transcript:
        return ''
    said: list[str] = []
    try:
        with Path(transcript).open(encoding='utf-8', errors='replace') as lines:
            for line in lines:
                if '"tool_use"' not in line:  # most of a long transcript is prose and results: never parsed
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                message = record.get('message') if isinstance(record, dict) else None
                content = message.get('content') if isinstance(message, dict) else None
                if isinstance(content, list):
                    said.extend(map(_written, cast('list[object]', content)))
    except OSError:
        return ''
    return '\n'.join(one for one in said if one)


def _written(item: object) -> str:
    """What of a ``tool_use`` *item* can write a file: a writing tool's target path, a shell command; else ``''``."""
    call = cast('dict[str, object]', item) if isinstance(item, dict) else {}
    given = call.get('input')
    if call.get('type') != 'tool_use' or not isinstance(given, dict):
        return ''
    table = cast('dict[str, object]', given)
    keys = _WRITING_KEYS.get(str(call.get('name') or ''), ())
    return json.dumps([table[key] for key in keys if key in table]) if keys else ''


def session_report(
    roots: Iterable[Root],
    excluded: Iterable[Path],
    *,
    since: float,
    suffixes: Collection[str],
    mentions: str,
    checkout: Path,
) -> str | None:
    """The ``WRITES-STAY-IN-THE-TREE`` report, or ``None``: *suffixes* files the session wrote into a root.

    A file counts when it was written after *since* AND the session's own tool calls (*mentions*,
    :func:`tool_text`) name it -- a file nothing of the session named is another program's. It ends on the door
    line of *checkout* (#1737: a deferred report reading "No door" taught nothing).
    """
    names = (token for token in _SEPARATORS.split(_ESCAPE.sub(' ', mentions)) if Path(token).suffix.lower() in suffixes)
    found = [entry.path.as_posix() for entry in named(roots, excluded, names) if entry.mtime >= since]
    if not found:
        return None
    shown = ', '.join(found[:_SHOWN]) + (f' (+{len(found) - _SHOWN} more)' if len(found) > _SHOWN else '')
    return (
        f'{RULE_ID}: {len(found)} file(s) written outside every checkout this session: {shown}.\n'
        f'Move each into the checkout and delete the original.\n{door_line("", checkout)}\n{details_for(RULE_ID)}'
    )


def declared() -> tuple[tuple[Root, ...], tuple[Path, ...]]:
    """The write-prone roots of this machine and their exclusions."""
    roots = write_prone_roots()
    return roots, excluded_paths(roots)


def _families(entries: Iterable[Entry]) -> dict[str, int]:
    """Our temp entries counted by family: the name less its ``mkdtemp`` suffix (``dev-lab-pytest``)."""
    owned = owned_globs()
    counts: dict[str, int] = {}
    for entry in entries:
        if entry.root.kind == 'temp' and _ours(entry.path.name, owned):
            family = entry.path.name.rsplit('-', 1)[0] if entry.path.is_dir() else entry.path.name
            counts[family] = counts.get(family, 0) + 1
    return dict(sorted(counts.items()))


def _leaks(*, apply: bool) -> int:
    """List the :mod:`dev_lab.dev.strayleaks` families on this host; with *apply*, remove those proven ours."""
    found = strayleaks.find(fixed_drives(), Path.home())
    if not apply:
        for one in found:
            emit(f'{one.family.name:20} {one.path.as_posix()} -- {one.kept or "ours: --apply removes it"}')
        emit(f'{len(found)} leak famil(y/ies) found; cause of each: dev_lab.dev.strayleaks.FAMILIES')
        return 0
    removed, kept = strayleaks.remove(found)
    for path in removed:
        emit(f'removed {path.as_posix()}')
    for path, why in kept:
        emit(f'kept    {path.as_posix()} -- {why}')
    return 0


def main(argv: list[str] | None = None) -> int:
    """The census, read-only unless ``--apply``."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.tmpsweep', description=__doc__.splitlines()[0])
    parser.add_argument('--apply', action='store_true', help='remove what the sweep admits (default: list only)')
    parser.add_argument('--max-age-days', type=float, default=MAX_AGE_DAYS, help='sweep entries older than this')
    parser.add_argument('--leaks', action='store_true', help='the leak families outside temp (strayleaks) instead')
    opts = parser.parse_args(argv)
    if opts.leaks:
        return _leaks(apply=opts.apply)
    roots, excluded = declared()
    entries = census(roots, excluded)
    if not opts.apply:
        for entry in entries:
            day = time.strftime('%Y-%m-%d', time.localtime(entry.mtime))
            emit(f'{entry.root.kind:6} {day} {entry.path.as_posix()}')
        for family, count in _families(entries).items():
            emit(f'family {family}: {count} entr(y/ies)')
        emit(f'{len(entries)} entr(y/ies) in {len(roots)} write-prone root(s); --apply sweeps the temp roots')
        return 0
    removed, kept = sweep(entries, max_age_days=opts.max_age_days)
    for path in removed:
        emit(f'removed {path.as_posix()}')
    for path, why in kept:
        emit(f'kept    {path.as_posix()} -- {why}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

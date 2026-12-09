"""BACKLOG NUMBERS NEVER COLLIDE ACROSS CLONES: :mod:`dev_lab.dev.taskpublish`'s merge renumbers a local ``B<n>``.

Two clones that number from their own copies can both mint ``B24``. ``task backlog add`` numbers from a freshly
fetched ledger; this is the backstop for the race that remains. Before publish merges origin, :func:`renumber` finds
every backlog item minted on BOTH sides since the merge base -- each side's own, so two different items -- and moves
the LOCAL, unpublished one to the next free ``B<n>``, rewriting every reference to it on the lines the local side
added under that task, in ONE commit. Each move is said in one line (``B24 renumbered to B25: origin took B24
concurrently``). Nothing is dropped or merged: origin's item stays, the local item keeps its line under its new
number. The journals' ``D<n>``/``O<n>``/``Q<n>`` are renumbered after the merge
(:func:`dev_lab.dev.taskpublish._unique_ids`).

:func:`resolve_backlog` settles the conflict two appends at a ``BACKLOG.md``'s end leave: origin's queue, the local
side's state moves of items it shares, then the local side's new items. A state both sides moved differently (two
claims of one item) stays a conflict for the merge door.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Final

from dev_lab.dev._task_io import git

__all__ = ['renumber', 'resolve_backlog']

_BACKLOG: Final = 'BACKLOG.md'  # taskbacklog.FILE: taskbacklog imports taskpublish, which imports this
_ID: Final = re.compile(r'\bB\d+\b')


def _show(root: Path, rev: str, path: str) -> str:
    code, text = git(root, 'show', f'{rev}:{path}')
    return text if code == 0 else ''


def _minted(text: str) -> list[str]:
    """The ``B<n>`` a ``BACKLOG.md`` *text* mints, in order."""
    return [m[1] for line in text.splitlines() if (m := _LINE.match(line))]


_LINE: Final = re.compile(r'^- (B\d+) ')


def _changed(root: Path, base: str, rev: str) -> set[str]:
    code, said = git(root, 'diff', '--name-only', base, rev)
    return set(said.splitlines()) if code == 0 else set()


def renumber(root: Path, base: str, upstream: str) -> list[str]:
    """Commit the renumbering of every local ``B<n>`` origin minted concurrently since *base*; the lines said."""
    ours, theirs = _changed(root, base, 'HEAD'), _changed(root, base, upstream)
    moves: dict[str, dict[str, str]] = {}
    said: list[str] = []
    for path in sorted(p for p in ours & theirs if PurePosixPath(p).name == _BACKLOG):
        was = set(_minted(_show(root, base, path)))
        mine = [i for i in _minted(_show(root, 'HEAD', path)) if i not in was]
        took = [i for i in _minted(_show(root, upstream, path)) if i not in was]
        taken = set(mine) | set(took)
        slug = str(PurePosixPath(path).parent)
        for item in mine:
            if item not in took:
                continue
            free = f'B{max(int(i[1:]) for i in taken) + 1}'
            taken.add(free)
            moves.setdefault(slug, {})[item] = free
            said.append(f'{item} renumbered to {free}: origin took {item} concurrently')
    if not moves:
        return []
    touched: list[str] = []
    for path in sorted(ours):
        slug = str(PurePosixPath(path).parent)
        if slug not in moves or not (root / path).is_file():
            continue
        kept = set(_show(root, base, path).splitlines()) | set(_show(root, upstream, path).splitlines())
        mapping = moves[slug]
        text = (root / path).read_text(encoding='utf-8')
        new = ''.join(
            line if line.rstrip('\r\n') in kept else _ID.sub(lambda m, ids=mapping: ids.get(m[0], m[0]), line)
            for line in text.splitlines(keepends=True)
        )
        if new != text:
            (root / path).write_text(new, encoding='utf-8', newline='')
            touched.append(path)
    git(root, 'add', '--', *touched)
    git(root, 'commit', '-q', '-m', 'chore(tasks): ' + '; '.join(said), '--', *touched)
    return said


def resolve_backlog(root: Path, path: str) -> bool:
    """Write the merged queue of the conflicted ``BACKLOG.md`` at *path* and stage it; ``False`` when it cannot."""
    base, ours, theirs = (_parse(_show(root, f':{n}', path)) for n in (1, 2, 3))
    if ours is None or theirs is None or base is None:
        return False
    merged = dict(theirs)
    for item_id, line in ours.items():
        if item_id not in base:
            if item_id in merged and merged[item_id] != line:
                return False  # renumber() ran first: a clash left here is not a concurrent mint
            merged[item_id] = line
        elif line != base[item_id]:
            if merged.get(item_id, base[item_id]) not in {base[item_id], line}:
                return False  # both sides moved one item differently: the merge door decides
            merged[item_id] = line
    (root / path).write_text(''.join(f'{line}\n' for line in merged.values()), encoding='utf-8', newline='\n')
    return git(root, 'add', '--', path)[0] == 0


def _parse(text: str) -> dict[str, str] | None:
    lines = [line for line in text.splitlines() if line.strip()]
    found = {m[1]: line for line in lines if (m := _LINE.match(line))}
    return found if len(found) == len(lines) else None

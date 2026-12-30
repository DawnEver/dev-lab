"""THE TOOL MOVES THE PIN (user ruling 2026-12-23): a changed frozen file never stops a commit off the trunk.

``frozen commit`` calls :func:`settle` first: every whole-file or directory row of the STAGED freeze file whose staged
object differs is re-pinned to it, and the row of a path the commit deletes leaves the file. Nothing is recorded
beside it: a row is UNRECEIPTED exactly when no receipt covers its new value, which ``frozen unreceipted`` and
``integrate promote`` read from the freeze file, the receipts and the trunk (:mod:`dev_lab.dev._frozen_unreceipted`),
so no second list can disagree with them.

A pathspec commit (``git commit -- <paths>``) is built in a temporary index: the shared index would keep the old
freeze file and later revert the moved pin, so there the lag is said and the next ordinary commit moves it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_lab.dev._frozen_apply import set_row
from dev_lab.dev._frozen_since import git, git_or_none

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['moved', 'pin', 'repinned', 'settle']


def moved(root: Path, pins: Mapping[str, str]) -> dict[str, str | None]:
    """Each row of *pins* whose object in *root*'s index is another one, with it (``None``: the path is gone).

    A path that cannot be read is left out: its state is unknown, and the judgment after this one names it.
    """
    from dev_lab.dev import frozen  # noqa: PLC0415 -- the freeze module imports this one

    found: dict[str, str | None] = {}
    for path, pin in pins.items():
        if pin == frozen.SELF:
            continue
        try:
            held = frozen.index_object(root, path)
        except frozen.InspectionFailed:
            continue
        now = held[1] if held else None
        if now != pin:
            found[path] = now
    return found


def repinned(text: str, pins: Mapping[str, str | None]) -> str:
    """*text* (a freeze file) with each row of *pins* set to its object id, or removed (``None``); CRLF stays CRLF."""
    plain = text.replace('\r\n', '\n')
    for path, oid in sorted(pins.items()):
        plain = set_row(plain, path, None if oid is None else f'"{oid}"')
    return plain.replace('\n', '\r\n') if '\r\n' in text else plain


def settle(root: Path) -> list[str]:
    """Move every lagging pin of *root*'s staged freeze file, there and in the working tree; one line per row."""
    from dev_lab.dev import frozen  # noqa: PLC0415 -- the freeze module imports this one
    from dev_lab.dev.githooks._rewrites import pathspec_commit  # noqa: PLC0415 -- only a moved pin asks

    name = frozen.FREEZE_FILE
    staged = git_or_none(root, 'show', f':{name}') if frozen.declared(root) else None
    if staged is None:
        return []
    text = staged.decode('utf-8')
    try:
        pins = moved(root, frozen.parse(text).frozen)
    except ValueError:
        return []  # the judgment after this one names the fault with its door
    if not pins:
        return []
    said = [f'{path}: {oid[:12] if oid else "deleted, its row removed"}' for path, oid in sorted(pins.items())]
    index = git(root, 'rev-parse', '--git-path', 'index').decode('utf-8').strip()  # the one this commit is built in
    if pathspec_commit({'GIT_INDEX_FILE': index}):
        return [
            f'{name} lags behind {line} -- a pathspec commit cannot move it, the next plain commit does'
            for line in said
        ]
    where = root / name
    working = where.read_bytes().decode('utf-8') if where.is_file() else None
    new = repinned(text, pins)
    frozen.parse(new)
    blob = frozen.git_with(root, new.encode('utf-8'), 'hash-object', '-w', '--stdin')
    git(root, 'update-index', '--cacheinfo', f'100644,{blob},{name}')
    if working is not None:
        where.write_bytes(repinned(working, pins).encode('utf-8'))
    return [f'{name}: pin moved to the committed {line}' for line in said]


def pin(root: Path, text: str, path: str, data: bytes | None) -> tuple[str, str, str | None]:
    """*text* (a freeze file) with *path*'s row re-pinned to *data*: ``(text, row, oid)``; it writes no record.

    ``None`` for *data* removes *path*: its own row goes (*oid* ``None``), as does a directory's once it holds nothing.
    """
    from dev_lab.dev import frozen  # noqa: PLC0415 -- frozen owns the freeze file and hands this in

    declared = frozen.parse(text)
    if path not in declared.frozen and any(path == r or path.startswith(f'{r}/') for r in declared.rows):
        msg = (
            f'{path} is frozen per row ({{ mode = "rows" }}), not drafted whole: edit it in place, then '
            f'`{frozen.python_of()} -m dev_lab.dev.frozen request --row {path}` asks for its changed rows'
        )
        raise ValueError(msg)
    rows = declared.frozen
    row = next((r for r in sorted(rows, key=len, reverse=True) if path == r or path.startswith(f'{r}/')), path)
    if rows.get(row) == frozen.SELF:
        msg = f'{frozen.FREEZE_FILE} is drafted by editing it, not through `draft`'
        raise ValueError(msg)
    if data is None and row not in rows:
        msg = f'{path} is not frozen, so its removal needs no draft: `git rm {path}`'
        raise ValueError(msg)
    blob = None if data is None else frozen.git_with(root, data, 'hash-object', '-w', '--stdin', '--path', path)
    oid: str | None
    if row == path:
        oid = blob
    else:  # a file inside a frozen directory: the directory's new tree id, built in a scratch index under .git
        index = Path(frozen.git_with(root, b'', 'rev-parse', '--absolute-git-dir')) / 'frozen-draft.index'
        index.unlink(missing_ok=True)
        frozen.git_with(root, b'', 'read-tree', rows[row], index=index)
        inner = path[len(row) + 1 :]
        change = ('--force-remove', inner) if blob is None else ('--add', '--cacheinfo', f'100644,{blob},{inner}')
        frozen.git_with(root, b'', 'update-index', *change, index=index)
        left = frozen.git_with(root, b'', 'ls-files', index=index)
        oid = frozen.git_with(root, b'', 'write-tree', index=index) if left else None
        index.unlink()
        if blob is None and oid == rows[row]:
            msg = f'{row} as frozen holds no {inner}'
            raise ValueError(msg)
    text = set_row(text, row, None if oid is None else f'"{oid}"')
    frozen.parse(text)
    return text, row, oid

"""A LOCKED DOCUMENT'S ROW NAMES ITS OWNING MODULE, NEVER A TASK OR A SEAT (user ruling D506, 2026-12-04).

Assignment has ONE home, a task's ``TASK.md`` (``modules:`` and ``seat:``); a row of a locked document -- a
consumer's ``migration/maps/*.toml`` -- that names a task or a seat in its ``owner`` is a second home, and it goes
stale the moment the integrator moves a module. So the row names the MODULE path and row -> module -> task -> seat
is derived (:func:`dev_lab.dev.taskmodules.module_owner`, the longest ``modules:`` prefix).

The check is by FORM, so it needs no ledger on the host that runs it: an ``owner`` value that is no module path
(:func:`dev_lab.dev.taskmodules.is_module_path`, e.g. ``geometry-assembly`` or ``G-1``) is a task or seat name.
The repo-shaped facts arrive with no default: the files, the key, the root the files are named against, and the
FLOOR on the owner values read (FLOOR-ON-EVERY-SCAN).
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev import floors
from dev_lab.dev.taskmodules import is_module_path

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

__all__ = ['DOOR', 'assert_owners_name_modules', 'owner_problems']

#: The door every refusal names.
DOOR: Final = 'owner names the module path; the task is derived from TASK.md modules (D506)'


def _values(node: object, where: str, key: str) -> Iterator[tuple[str, object]]:
    """``(row label, value)`` of every *key* in the TOML *node*, nested tables and arrays of tables included."""
    if isinstance(node, dict):
        table = cast('dict[str, object]', node)
        for name, value in table.items():
            if name == key and not isinstance(value, (dict, list)):
                yield where, value
            else:
                yield from _values(cast('object', value), f'{where}.{name}' if where else name, key)
    elif isinstance(node, list):
        for n, value in enumerate(cast('list[object]', node)):
            row = cast('dict[str, object]', value) if isinstance(value, dict) else {}
            ident = row.get('id')
            label = str(ident) if ident is not None and '.' not in where else f'{where}[{n}]'
            yield from _values(cast('object', value), label, key)


def owner_problems(paths: Iterable[Path], *, key: str, root: Path) -> tuple[int, list[str]]:
    """``(owner values read, one line per value naming a task or seat)`` over the TOML *paths*."""
    read, found = 0, list[str]()
    for path in paths:
        rel = path.relative_to(root).as_posix()
        for where, value in _values(cast('object', tomllib.loads(path.read_text(encoding='utf-8'))), '', key):
            read += 1
            if not (isinstance(value, str) and is_module_path(value)):
                found.append(f'{rel}: row {where}: {key} = "{value}" names a task or seat: {DOOR}')
    return read, found


def assert_owners_name_modules(*, paths: Iterable[Path], key: str, root: Path, floor: int) -> None:
    """Every *key* value in *paths* is a module path, and at least *floor* were read.

    Raises:
        dev_lab.dev.floors.FloorUnmet: fewer than *floor* owner values were read.
        AssertionError: an owner naming a task or seat, every one named.

    """
    read, found = owner_problems(paths, key=key, root=root)
    floors.assert_floor(read, floor=floor, what=f'locked-document row {key}')
    if found:
        listed = '\n'.join(f'  {one}' for one in found)
        msg = f'{len(found)} row {key}(s) name a task or seat, not the owning module:\n{listed}'
        raise AssertionError(msg)


__provenance__ = ('original',)

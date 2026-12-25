"""Whether an unreceipted change of a frozen file must be confirmed by the user, or is only told to them.

User ruling 2026-12-25 (integrator D213, amending D205). A change that drops, replaces or re-rules something, changes a
bar, a dependency or an architecture edge is CONFIRMED by the user before the trunk moves, and break-glass does not pass
it. A change that only adds a row or edits a describing text is a NOTICE: counted, summarized, never blocking.

FAILS CLOSED: :func:`must_confirm` names every change it cannot show to be a pure addition or a text, so a notice is
what is left. A renamed row is its old name gone, a constraint added to a row that stood is that row changed, and a file
that is no TOML is changed as a whole.
"""

from __future__ import annotations

import tomllib
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev import _frozen_rows

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

__all__ = ['ALWAYS', 'must_confirm']

#: The files whose every change is confirmed: what installs or locks a package, and the declared architecture.
ALWAYS: Final = frozenset(
    {'dependencies.toml', 'layout.toml', 'pyproject.toml', 'uv.lock', 'Cargo.toml', 'Cargo.lock', 'rust-toolchain.toml'}
)
#: The keys that describe a row and rule nothing.
_TEXTS: Final = frozenset({'doc', 'label', 'meaning'})
_IDENTITY: Final = ('id', 'name')
#: How much of a value a line quotes.
_QUOTED: Final = 60


def must_confirm(path: str, old: str | None, new: str | None) -> list[str]:
    """What of *path*'s change from text *old* to *new* (``None``: absent) the user must confirm; empty for a notice."""
    if PurePosixPath(path).name in ALWAYS:
        why = f'{path} declares packages or architecture: every change of it is confirmed'
        return [why, *(_changes(path, old, new) if old is not None and new is not None else ())]
    if new is None:
        return [f'{path} is no longer frozen or no longer there']
    return [] if old is None else _changes(path, old, new)


def _changes(path: str, old: str, new: str) -> list[str]:
    """Each change of *path* that is neither a row added nor a text."""
    if not path.endswith('.toml'):
        return [f'{path} is no table, so its change is read as a whole']
    try:
        before, after = tomllib.loads(old), tomllib.loads(new)
    except tomllib.TOMLDecodeError as unread:
        return [f'{path} cannot be read as TOML ({unread}), so its change is read as a whole']
    return [*_frozen_rows.row_changes(path, old, new), *_table(before, after, '')]


def _table(old: Mapping[str, Any], new: Mapping[str, Any], at: str) -> Iterator[str]:
    """Each change between two states of one table that is neither a row added to a collection nor a text."""
    collection = all(_is_rows(value) for value in old.values())  # it holds rows only, so another one alters none
    for key in [*old, *(key for key in new if key not in old)]:
        where = f'{at}.{key}' if at else key
        if key not in new:
            yield f'{where} is gone'
        elif key not in old:
            if key not in _TEXTS and not (collection and _is_rows(new[key])):
                yield f'{where} is added to a row that stood'
        elif isinstance(old[key], dict) and isinstance(new[key], dict):
            yield from _table(old[key], new[key], where)
        elif _is_rows(old[key]) and _is_rows(new[key]):
            yield from _rows(old[key], new[key], where)
        elif old[key] != new[key] and not (key in _TEXTS and isinstance(old[key], str) and isinstance(new[key], str)):
            yield f'{where} was {_said(old[key])}, is {_said(new[key])}'


def _rows(old: Sequence[Mapping[str, Any]], new: Sequence[Mapping[str, Any]], at: str) -> Iterator[str]:
    """The same for an array of tables: a row is matched by its ``id`` or ``name``, else only by being unchanged."""
    left = list(new)
    for row in old:
        if row in left:
            left.remove(row)
            continue
        key = next((key for key in _IDENTITY if key in row), None)
        twins = [one for one in left if key is not None and one.get(key) == row[key]]
        if len(twins) != 1:
            yield f'{at} {_said(row.get(key) if key else row)} is changed or gone'
            continue
        left.remove(twins[0])
        yield from _table(row, twins[0], f'{at}[{row[key]}]' if key else at)


def _is_rows(value: object) -> bool:
    if isinstance(value, list):
        listed = cast('list[object]', value)
        return bool(listed) and all(isinstance(one, dict) for one in listed)
    return isinstance(value, dict)


def _said(value: object) -> str:
    text = repr(value)
    return text if len(text) <= _QUOTED else text[:_QUOTED] + '...'


# ORIGINAL: 2026-12-25, integrator D213: what of a frozen change waits for the user
__provenance__ = ('original',)

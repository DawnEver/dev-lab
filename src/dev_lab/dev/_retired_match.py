"""How a retired row's ``old`` meets a written spelling, one function per :data:`dev_lab.dev.retired.MATCHES` mode.

``exact`` is a dictionary lookup in :class:`dev_lab.dev.retired.Registry`; the other modes live here:

- ``suffix``: ``old`` is dot-separated key segments matching the END of a written key path, whole segments only
  (``models.regime`` is found in ``models.planar.models.regime``, never in ``models.regime_count``). A ``<name>``
  segment matches any one segment and binds it; an ``old`` opening with ``[[x]]`` (TOML's root array table) must be
  ALL of the path. A path that is one of the row's own successors never matches, so the door stays writable: a
  successor's last word, its ``<name>`` segments dropped (``--set run_policy.vendor.call_timeout`` keeps that path
  live while ``call_timeout`` is refused).
- ``key-value``: ``old`` is ``<key> = <value>``; the key part matches as ``suffix``, the value (quotes stripped)
  equals the written value, a list judged element by element. A ``<name>`` inside the value matches one name and
  binds it (``operations.axis = "<frame>.radial"`` refuses ``cyl.radial`` with the successor ``cyl.radius``).
- ``glob``: ``old`` is a glob per segment (:func:`fnmatch.fnmatchcase`) against the end of the path; the last
  segment is spared when it is in the row's bound ``spares`` set.
- ``cli``: the written spelling is a typed command line; its LONGEST retired prefix of command words answers first,
  then a retired flag value (``--view x`` or ``--view=x``) after any prefix, then a flag after any prefix, then the
  bare flag. A positional argument never hides a retired flag.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from collections.abc import Set as AbstractSet

    from dev_lab.dev.retired import Row

#: A ``<name>`` placeholder: one key segment, or one name inside a value.
PLACEHOLDER: Final = re.compile(r'<[a-z_]+>')
_ARRAY: Final = re.compile(r'\[\[|\]\]')
_NAME: Final = r'[A-Za-z][A-Za-z0-9_]*'
_KEY_VALUE: Final = ' = '


@dataclass(frozen=True)
class Hit:
    """A ruled row a written spelling met, with what each ``<name>`` of its ``old`` bound to."""

    row: Row
    bindings: dict[str, str] = field(default_factory=dict)

    @property
    def refusal(self) -> str:
        """The row's refusal with every bound ``<name>`` written out."""
        said = self.row.refusal
        for name, got in self.bindings.items():
            said = said.replace(name, got)
        return said


def repeated_placeholders(spelling: str) -> list[str]:
    """Each ``<name>`` *spelling* writes more than once: a segment is named once."""
    names = PLACEHOLDER.findall(spelling)
    return sorted({name for name in names if names.count(name) > 1})


def is_key_value(spelling: str) -> bool:
    """Whether *spelling* reads ``<key> = <value>``."""
    return _KEY_VALUE in spelling


def _segments(spelling: str) -> tuple[str, ...]:
    return tuple(segment for segment in _ARRAY.sub('', spelling).split('.') if segment)


def _bind_tail(row: Row, path: tuple[str, ...]) -> dict[str, str] | None:
    key = row.old.split(_KEY_VALUE, 1)[0]
    want = _segments(key)
    if not want or len(want) > len(path) or (key.startswith('[[') and len(want) != len(path)):
        return None
    tail = path[len(path) - len(want) :]
    bound: dict[str, str] = {}
    for spelled, got in zip(want, tail, strict=True):
        if PLACEHOLDER.fullmatch(spelled):
            bound[spelled] = got
        elif spelled != got:
            return None
    return bound


def _door_paths(row: Row) -> frozenset[str]:
    """Each successor's last word as a key path, its ``<name>`` segments dropped."""
    return frozenset(
        '.'.join(part for part in new.split()[-1].split('.') if not PLACEHOLDER.fullmatch(part))
        for new in row.new
        if new.split()
    )


def suffix(row: Row, path: str) -> Hit | None:
    """The hit of a ``suffix`` *row* on the key *path*."""
    if path in _door_paths(row):
        return None
    bound = _bind_tail(row, tuple(path.split('.')))
    return None if bound is None else Hit(row, bound)


def glob(row: Row, path: str, spared: AbstractSet[str]) -> Hit | None:
    """The hit of a ``glob`` *row* on the key *path*, its last segment spared when in *spared*."""
    want, got = _segments(row.old), tuple(path.split('.'))
    if not want or len(want) > len(got) or got[-1] in spared:
        return None
    tail = got[len(got) - len(want) :]
    return Hit(row) if all(fnmatchcase(seg, pat) for pat, seg in zip(want, tail, strict=True)) else None


def key_value(row: Row, path: str, value: object) -> Hit | None:
    """The hit of a ``key-value`` *row* on *value* written at *path* (a list element by element)."""
    bound = _bind_tail(row, tuple(path.split('.')))
    if bound is None:
        return None
    spelled = row.old.split(_KEY_VALUE, 1)[1].strip().strip('"')
    names = PLACEHOLDER.findall(spelled)
    shape = re.compile(
        ''.join(f'({_NAME})' if PLACEHOLDER.fullmatch(part) else re.escape(part) for part in _split(spelled))
    )
    written: Iterable[object] = value if isinstance(value, list) else (value,)
    for one in written:
        if (found := shape.fullmatch(str(one))) is not None:
            return Hit(row, {**bound, **dict(zip(names, found.groups(), strict=True))})
    return None


def _split(spelled: str) -> list[str]:
    return [part for part in re.split(f'({PLACEHOLDER.pattern})', spelled) if part]


def cli_candidates(line: str) -> Iterator[str]:
    """Every spelling a typed command *line* is looked up as, in the order the first retired one answers."""
    tokens = line.split()
    words = list(itertools.takewhile(lambda token: not token.startswith('-'), tokens))
    prefixes = [words[:end] for end in range(len(words), 0, -1)]
    flags = [token.split('=', 1)[0] for token in tokens if token.startswith('--')]
    yield from (' '.join(prefix) for prefix in prefixes)
    yield from (' '.join([*prefix, flag, value]) for flag, value in _flag_values(tokens) for prefix in prefixes)
    yield from (' '.join([*prefix, flag]) for flag in flags for prefix in prefixes)
    yield from flags


def _flag_values(tokens: list[str]) -> Iterator[tuple[str, str]]:
    for at, token in enumerate(tokens):
        if not token.startswith('--'):
            continue
        if '=' in token:
            flag, value = token.split('=', 1)
            yield flag, value
        elif at + 1 < len(tokens) and not tokens[at + 1].startswith('-'):
            yield token, tokens[at + 1]


def first(rows: Iterable[Row], written: str, spares: Mapping[str, AbstractSet[str]], value: object) -> Hit | None:
    """The first ruled row of *rows* that *written* (and *value*, for ``key-value``) meets, mode by mode."""
    by_mode: dict[str, list[Row]] = {}
    for row in rows:
        by_mode.setdefault(row.match, []).append(row)
    if value is not None:
        return next(filter(None, (key_value(row, written, value) for row in by_mode.get('key-value', ()))), None)
    exact = {row.old: row for row in by_mode.get('exact', ())}
    cli = {row.old: row for row in by_mode.get('cli', ())}
    found = (
        (Hit(exact[written]),) if written in exact else (),
        (suffix(row, written) for row in by_mode.get('suffix', ())),
        (Hit(cli[spelled]) for spelled in cli_candidates(written) if spelled in cli) if cli else (),
        (glob(row, written, spares.get(row.spares, frozenset())) for row in by_mode.get('glob', ())),
    )
    return next(filter(None, itertools.chain.from_iterable(found)), None)

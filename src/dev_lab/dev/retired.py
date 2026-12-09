"""RETIRED-NAMES-REGISTERED (D625): one layered ``retired.toml`` registry per lab is the only source of a retired name.

THE LAYERS. The family base ships beside this module (``dev_lab/dev/retired.toml``: every name a family tool
retired); a lab adds its own rows in ``retired.toml`` at its checkout root. :func:`load` reads both; a lab row may
not restate a family row (one fact, one place). Python reads the rows here; Rust reads the same rows through the
table :func:`rust_table` renders (``python -m dev_lab.dev.retired rust --root <checkout>`` from a crate's
``build.rs``), never a hand copy.

A ROW (``[[retired]]``): ``kind`` (:data:`KINDS`), ``old`` (the retired spelling), ``class`` (:data:`CLASSES`,
keep-valuable-options), ``new`` (the successor spelling; required when renamed), ``ruling`` (the decision; for
capability-dropped it must cite the user ruling), ``since`` (YYYY-MM-DD), ``scope`` (``family`` for a name retired
everywhere, else the table, command or record it was retired in) and ``door`` (what to do instead).

ONE REFUSAL POINT. An input boundary asks :meth:`Registry.refusal` (or :meth:`Registry.refusals` over many
spellings) and raises or prints what it returns; no module keeps its own table and no fallback reads the old name.
The architecture check :mod:`dev_lab.dev.famtests.retirednames` holds the tree to it: a row's :attr:`Row.spelled`
form appears nowhere outside the registry and its tests.

PERMANENCE. Renamed and capability-dropped rows are permanent: the door must outlive every old declaration.
"""

from __future__ import annotations

import argparse
import re
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache, cached_property
from pathlib import Path
from typing import Final, NoReturn, cast

from lab_commons.log import emit

__all__ = [
    'CLASSES',
    'FAMILY',
    'KINDS',
    'LAB_FILE',
    'Registry',
    'RegistryError',
    'Row',
    'family',
    'load',
    'main',
    'row_defects',
    'rust_table',
]

KINDS: Final = ('field', 'enum', 'verb', 'option', 'public-name')
CLASSES: Final = ('renamed', 'baggage', 'capability-dropped')
#: The scope of a name retired everywhere: its bare spelling is refused and scanned.
FAMILY: Final = 'family'
#: The lab layer's file, at a checkout root.
LAB_FILE: Final = 'retired.toml'
_BASE: Final = Path(__file__).with_name(LAB_FILE)
_FIELDS: Final = frozenset({'kind', 'old', 'class', 'new', 'ruling', 'since', 'scope', 'door'})
_REQUIRED: Final = ('kind', 'old', 'class', 'since', 'scope', 'door')
_DATE: Final = re.compile(r'\d{4}-\d{2}-\d{2}')
#: A decision that may drop a capability cites the user's ruling or a numbered user decision.
_RULING: Final = re.compile(r'\buser\b|\bD\d+\b')
_DOOR: Final = 'fix the row in {origin} (schema: dev_lab.dev.retired, D625)'

# TODO(D625 B pending):  # noqa: FIX002, TD003
# the condition under which a BAGGAGE row may be pruned awaits the user; until ruled, no row
# is ever pruned and nothing here prunes. Renamed and capability-dropped rows stay permanent whatever B rules.


class RegistryError(ValueError):
    """A ``retired.toml`` is not the declared shape; the message names the file, the row and the door."""


def _refuse(msg: str) -> NoReturn:
    raise RegistryError(msg)


@dataclass(frozen=True, slots=True)
class Row:
    """One retired name and everything its refusal says."""

    kind: str
    old: str
    cls: str
    since: str
    scope: str
    door: str
    new: str = ''
    ruling: str = ''
    origin: str = ''

    @property
    def spelled(self) -> str:
        """How the name reads in the tree: bare for a family row, else ``<scope> <old>``."""
        return self.old if self.scope == FAMILY else f'{self.scope} {self.old}'

    @property
    def refusal(self) -> str:
        """The one message every boundary prints: the spelling, its class, its successor or ruling, its door."""
        said = f'`{self.spelled}` is retired ({self.cls}'
        if self.new:
            said += f', now `{self.new}`'
        if self.cls == 'capability-dropped':
            said += f', {self.ruling}'
        return f'{said}): {self.door}'


@dataclass(frozen=True)
class Registry:
    """Every row of the family base and one lab layer, keyed by ``(kind, scope, old)``."""

    rows: tuple[Row, ...]

    def refusal(self, kind: str, old: str, scope: str = FAMILY) -> str | None:
        """The refusal of *old* as a retired *kind* in *scope*; ``None`` when it is live."""
        row = self._index.get((kind, scope, old))
        return row.refusal if row else None

    def refusals(self, kind: str, spellings: Iterable[str], scope: str = FAMILY) -> list[str]:
        """The refusal of every retired one of *spellings*, in order."""
        return [said for old in spellings if (said := self.refusal(kind, old, scope)) is not None]

    def rows_in(self, kind: str, scope: str) -> tuple[Row, ...]:
        """Every row retiring a *kind* in *scope*: what a boundary that rewrites or filters reads."""
        return tuple(row for row in self.rows if row.kind == kind and row.scope == scope)

    @cached_property
    def _index(self) -> dict[tuple[str, str, str], Row]:
        return {(row.kind, row.scope, row.old): row for row in self.rows}


def _row(raw: object, origin: str, at: int) -> Row:
    where = f'{origin} row {at}'
    door = _DOOR.format(origin=origin)
    if not isinstance(raw, dict):
        _refuse(f'{where} is not a table: {door}')
    table = cast('dict[object, object]', raw)
    if unknown := sorted(str(key) for key in set(table) - _FIELDS):
        _refuse(f'{where}: unknown key(s) {unknown}: {door}')
    if missing := [key for key in _REQUIRED if not table.get(key)]:
        _refuse(f'{where}: missing {missing}: {door}')
    fields = {str(key): value for key, value in table.items() if isinstance(value, str)}
    if len(fields) != len(table):
        _refuse(f'{where}: every value is a string: {door}')
    row = Row(
        kind=fields['kind'],
        old=fields['old'],
        cls=fields['class'],
        since=fields['since'],
        scope=fields['scope'],
        door=fields['door'],
        new=fields.get('new', ''),
        ruling=fields.get('ruling', ''),
        origin=origin,
    )
    if defects := row_defects(row):
        _refuse(f'{where} ({row.old!r}): {"; ".join(defects)}: {door}')
    return row


def row_defects(row: Row) -> list[str]:
    """What breaks the schema in *row*: its kind, its class and what that class requires, its date."""
    found: list[str] = []
    if row.kind not in KINDS:
        found.append(f'kind {row.kind!r} is none of {", ".join(KINDS)}')
    if row.cls not in CLASSES:
        found.append(f'class {row.cls!r} is none of {", ".join(CLASSES)} (keep-valuable-options)')
    if row.cls == 'renamed' and not row.new:
        found.append('a renamed row names its successor in `new`')
    if row.cls != 'renamed' and row.new:
        found.append('only a renamed row has a successor `new`')
    if row.cls == 'capability-dropped' and not _RULING.search(row.ruling):
        found.append('a capability-dropped row cites the user ruling in `ruling` -- only the user drops one')
    if not _DATE.fullmatch(row.since):
        found.append(f'since {row.since!r} is not YYYY-MM-DD')
    return found


def _read(path: Path) -> tuple[Row, ...]:
    try:
        data = tomllib.loads(path.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError as exc:
        _refuse(f'{path}: {exc}: {_DOOR.format(origin=path)}')
    if unknown := sorted(set(data) - {'retired'}):
        _refuse(f'{path}: unknown table(s) {unknown}; rows are [[retired]]: {_DOOR.format(origin=path)}')
    rows = tuple(_row(raw, str(path), at) for at, raw in enumerate(data.get('retired', []), 1))
    seen: dict[tuple[str, str, str], int] = {}
    for at, row in enumerate(rows, 1):
        key = (row.kind, row.scope, row.old)
        if key in seen:
            _refuse(f'{path} rows {seen[key]} and {at} both retire {key}: keep one')
        seen[key] = at
    return rows


def load(root: Path | None, *, base: Path = _BASE) -> Registry:
    """The family base layered with *root*'s ``retired.toml`` (absent: no lab rows); a restated family row refused."""
    rows = _read(base)
    lab_file = root / LAB_FILE if root is not None else None
    if lab_file is None or not lab_file.is_file() or lab_file.resolve() == base.resolve():
        return Registry(rows)
    lab = _read(lab_file)
    family_keys = {(row.kind, row.scope, row.old) for row in rows}
    if restated := sorted(str((r.kind, r.scope, r.old)) for r in lab if (r.kind, r.scope, r.old) in family_keys):
        _refuse(f'{lab_file} restates family row(s) {restated} of {base}: delete them from the lab layer')
    return Registry(rows + lab)


@cache
def family() -> Registry:
    """The family base alone: what a family tool's own input boundaries refuse."""
    return load(None)


def _rs(text: str) -> str:
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


def rust_table(registry: Registry) -> str:
    """``retired.rs``: every row as a Rust static and the one refusal lookup, generated, never hand-edited."""
    rows = '\n'.join(
        f'    Retired {{ kind: {_rs(r.kind)}, scope: {_rs(r.scope)}, old: {_rs(r.old)}, class: {_rs(r.cls)}, '
        f'refusal: {_rs(r.refusal)} }},'
        for r in registry.rows
    )
    return f"""// retired.rs -- generated by `python -m dev_lab.dev.retired rust`; edit retired.toml, never this (D625).

/// One retired name: its kind, scope, spelling, class and the message its refusal prints.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Retired {{
    pub kind: &'static str,
    pub scope: &'static str,
    pub old: &'static str,
    pub class: &'static str,
    pub refusal: &'static str,
}}

/// Every row of the layered registry.
pub static RETIRED: [Retired; {len(registry.rows)}] = [
{rows}
];

/// The refusal of `old` as a retired `kind` in `scope` (`"{FAMILY}"`: retired everywhere); `None` when live.
pub fn refusal(kind: &str, scope: &str, old: &str) -> Option<&'static str> {{
    RETIRED.iter().find(|r| r.kind == kind && r.scope == scope && r.old == old).map(|r| r.refusal)
}}
"""


def main(argv: Sequence[str] | None = None) -> int:
    """``rust [--root R] [--out F]``: print (or write) the generated Rust table of *R*'s layered registry."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.retired', description=(__doc__ or '').partition('\n')[0]
    )
    sub = parser.add_subparsers(dest='verb', required=True)
    rust = sub.add_parser('rust', help='render retired.rs from the layered registry')
    rust.add_argument('--root', type=Path, default=None, help='the checkout whose retired.toml layers the base')
    rust.add_argument('--out', type=Path, default=None, help='write here instead of stdout (a build.rs OUT_DIR)')
    parsed = parser.parse_args(argv)
    text = rust_table(load(parsed.root))
    if parsed.out is None:
        emit(text.removesuffix('\n'))
    else:
        parsed.out.write_text(text, encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

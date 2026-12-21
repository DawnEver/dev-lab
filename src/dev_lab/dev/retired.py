"""RETIRED-NAMES-REGISTERED (D625): one layered retired-name registry per lab is the only source of a retired name.

THE LAYERS. The family base ships beside this module (``dev_lab/dev/retired.toml``: every name a family tool
retired); a lab adds its own rows in the files of the ``retired/`` folder at its checkout root, one file per owner
(``retired/<owner>.toml``, any depth: :func:`lab_files`), so no owner's rows crowd another's file toward the size
limit. :func:`load` reads the base and every lab file as ONE registry: a row in two files, a kind declared in two
files, and a lab row restating a family row are each refused naming both places (one fact, one place). Python
reads the rows here; Rust reads the same rows through the table :func:`rust_table` renders (``python -m
dev_lab.dev.retired rust --root <checkout>`` from a crate's ``build.rs``), never a hand copy.

A ROW (``[[retired]]``): ``kind`` (one of :data:`KINDS` or a layer's ``[kinds]``, or a list of them: one row
retiring the spelling as each), ``old`` (the retired spelling), ``class`` (:data:`CLASSES`, keep-valuable-options),
``new`` (the successor, or a list of them when the concept split; required when renamed), ``ruling`` (the decision;
for capability-dropped it must cite the user ruling), ``since`` (YYYY-MM-DD), ``scope`` (``family`` for a name
retired everywhere, else the table, command or record it was retired in), ``door`` (what to do instead), and
optionally ``status`` (:data:`STATUSES`; a ``proposed`` row awaits its ruling, loads and is checked, and refuses
nothing), ``match`` (:data:`MATCHES`, how ``old`` meets a written spelling: :mod:`dev_lab.dev._retired_match`),
``spares`` (a glob row's exception set, bound by name at :func:`load`) and ``meta`` (strings the registry carries
opaque for the lab that wrote them: provenance, a census exemption, the check that refuses it).

A LAB'S KINDS. A layer may declare ``[kinds]`` (``<kind> = "<what it names>"``) beyond the family :data:`KINDS`.

ONE REFUSAL POINT. An input boundary asks :meth:`Registry.refusal` (or :meth:`Registry.refusals` over many
spellings) for an exact name, or :meth:`Registry.hit` for a key path, a value or a command line, and raises or
prints what it returns; no module keeps its own table and no fallback reads the old name.
The architecture check :mod:`dev_lab.dev.famtests.retirednames` holds the tree to it: a row's :attr:`Row.spelled`
form appears nowhere outside the registry and its tests.

PERMANENCE. Renamed and capability-dropped rows are permanent: the door must outlive every old declaration.
"""

from __future__ import annotations

import argparse
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from functools import cache, cached_property
from pathlib import Path
from typing import Final, NoReturn, cast

from lab_commons.log import emit

from dev_lab.dev import _retired_match
from dev_lab.dev._retired_match import Hit

__all__ = [
    'BASE_FILE',
    'CLASSES',
    'FAMILY',
    'KINDS',
    'LAB_DIR',
    'MATCHES',
    'STATUSES',
    'Hit',
    'Registry',
    'RegistryError',
    'Row',
    'family',
    'lab_files',
    'load',
    'main',
    'row_defects',
    'rust_table',
]

KINDS: Final = ('field', 'enum', 'verb', 'option', 'public-name')
CLASSES: Final = ('renamed', 'baggage', 'capability-dropped')
#: ``ruled`` refuses; ``proposed`` awaits the user's ruling (D267) and refuses nothing.
STATUSES: Final = ('ruled', 'proposed')
#: How ``old`` meets a written spelling (:mod:`dev_lab.dev._retired_match`); ``exact`` when unsaid.
MATCHES: Final = ('exact', 'suffix', 'key-value', 'glob', 'cli')
#: The scope of a name retired everywhere: its bare spelling is refused and scanned.
FAMILY: Final = 'family'
#: The family base's file name, beside this module.
BASE_FILE: Final = 'retired.toml'
#: The lab layer's folder at a checkout root: one ``<owner>.toml`` per owner, read as one registry.
LAB_DIR: Final = 'retired'
_BASE: Final = Path(__file__).with_name(BASE_FILE)
_FIELDS: Final = frozenset(
    {'kind', 'old', 'class', 'new', 'ruling', 'since', 'scope', 'door', 'status', 'match', 'spares', 'meta'}
)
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
    new: tuple[str, ...] = ()
    ruling: str = ''
    status: str = 'ruled'
    match: str = 'exact'
    spares: str = ''
    meta: tuple[tuple[str, str], ...] = ()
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
            said += ', now ' + ' / '.join(f'`{new}`' for new in self.new)
        if self.cls == 'capability-dropped':
            said += f', {self.ruling}'
        return f'{said}): {self.door}'


@dataclass(frozen=True)
class Registry:
    """Every row of the family base and one lab layer, keyed by ``(kind, scope, old)``."""

    rows: tuple[Row, ...]
    #: The named exception sets glob rows spare, bound at :func:`load`.
    spares: Mapping[str, AbstractSet[str]] = field(default_factory=dict)

    def refusal(self, kind: str, old: str, scope: str = FAMILY) -> str | None:
        """The refusal of the exact name *old* as a retired *kind* in *scope*; ``None`` when it is live."""
        row = self._index.get((kind, scope, old))
        return row.refusal if row and row.status == 'ruled' and row.match == 'exact' else None

    def hit(self, kind: str, written: str, scope: str = FAMILY, *, value: object = None) -> Hit | None:
        """The ruled *kind* row in *scope* that *written* meets by its row's match mode; ``None`` when live.

        *written* is a name, a dotted key path or a command line; with *value*, the value written at that key path.
        """
        return _retired_match.first(self.rows_in(kind, scope), written, self.spares, value)

    def refusals(self, kind: str, spellings: Iterable[str], scope: str = FAMILY) -> list[str]:
        """The refusal of every retired one of *spellings*, in order."""
        return [said for old in spellings if (said := self.refusal(kind, old, scope)) is not None]

    def rows_in(self, kind: str, scope: str) -> tuple[Row, ...]:
        """Every RULED row retiring a *kind* in *scope*: what a boundary that rewrites or filters reads."""
        return tuple(row for row in self.rows if row.kind == kind and row.scope == scope and row.status == 'ruled')

    @cached_property
    def _index(self) -> dict[tuple[str, str, str], Row]:
        return {(row.kind, row.scope, row.old): row for row in self.rows}


def _strings(value: object) -> tuple[str, ...] | None:
    """*value* as one or more strings: a string, or a non-empty list of them; ``None`` otherwise."""
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and value and all(isinstance(one, str) for one in cast('list[object]', value)):
        return tuple(cast('list[str]', value))
    return None


def _meta(value: object) -> tuple[tuple[str, str], ...] | None:
    if not isinstance(value, dict):
        return None
    table = cast('dict[str, object]', value)
    pairs = tuple((key, one) for key, one in table.items() if isinstance(one, str))
    return pairs if len(pairs) == len(table) else None


def _rows(raw: object, origin: str, at: int, kinds: AbstractSet[str]) -> tuple[Row, ...]:
    """The rows one ``[[retired]]`` table declares: one per kind it names."""
    where = f'{origin} row {at}'
    door = _DOOR.format(origin=origin)
    if not isinstance(raw, dict):
        _refuse(f'{where} is not a table: {door}')
    table = cast('dict[str, object]', raw)
    if unknown := sorted(str(key) for key in set(table) - _FIELDS):
        _refuse(f'{where}: unknown key(s) {unknown}: {door}')
    if missing := [key for key in _REQUIRED if not table.get(key)]:
        _refuse(f'{where}: missing {missing}: {door}')
    listed = {key: _strings(table[key]) for key in ('kind', 'new') if key in table}
    meta = _meta(table['meta']) if 'meta' in table else ()
    if meta is None:
        _refuse(f'{where}: meta is a table of strings: {door}')
    fields = {key: value for key, value in table.items() if isinstance(value, str) and key not in listed}
    if None in listed.values() or len(fields) + len(listed) + ('meta' in table) != len(table):
        _refuse(f'{where}: every value is a string (`kind` and `new` may be a list of them, `meta` a table): {door}')
    rows = tuple(
        Row(
            kind=kind,
            old=fields['old'],
            cls=fields['class'],
            since=fields['since'],
            scope=fields['scope'],
            door=fields['door'],
            new=listed.get('new') or (),
            ruling=fields.get('ruling', ''),
            status=fields.get('status', 'ruled'),
            match=fields.get('match', 'exact'),
            spares=fields.get('spares', ''),
            meta=meta,
            origin=origin,
        )
        for kind in listed['kind'] or ()
    )
    for row in rows:
        defects = [] if row.kind in kinds else [f'kind {row.kind!r} is none of {", ".join(sorted(kinds))}']
        if defects := defects + row_defects(row):
            _refuse(f'{where} ({row.old!r}): {"; ".join(defects)}: {door}')
    return rows


def row_defects(row: Row) -> list[str]:
    """What breaks the schema in *row*: its class and what that class requires, its date, status, match and spares.

    Its kind is judged where the layers' ``[kinds]`` are known, at :func:`load`.
    """
    found: list[str] = []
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
    if row.status not in STATUSES:
        found.append(f'status {row.status!r} is none of {", ".join(STATUSES)}')
    if row.match not in MATCHES:
        found.append(f'match {row.match!r} is none of {", ".join(MATCHES)}')
    if (row.match == 'key-value') != _retired_match.is_key_value(row.old) and row.match != 'exact':
        found.append('a key-value row spells `<key> = <value>`, and only a key-value row does')
    if row.spares and row.match != 'glob':
        found.append('only a glob row spares a named set')
    found += [
        f'placeholder {name!r} is written twice in `old`' for name in _retired_match.repeated_placeholders(row.old)
    ]
    return found


def _read(path: Path, inherited: AbstractSet[str]) -> tuple[tuple[Row, ...], frozenset[str]]:
    """*path*'s rows and the kinds they may use: *inherited* and the file's own ``[kinds]``."""
    try:
        data = tomllib.loads(path.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError as exc:
        _refuse(f'{path}: {exc}: {_DOOR.format(origin=path)}')
    if unknown := sorted(set(data) - {'retired', 'kinds'}):
        _refuse(f'{path}: unknown table(s) {unknown}; rows are [[retired]], kinds [kinds]: {_DOOR.format(origin=path)}')
    declared = cast('dict[str, object]', data.get('kinds', {}))
    if again := sorted(set(declared) & set(inherited)):
        _refuse(f'{path} [kinds] {again} is already a family kind: delete it from [kinds]')
    if not all(isinstance(about, str) and about for about in declared.values()):
        _refuse(f'{path} [kinds]: each kind says what it names, `<kind> = "<what>"`: {_DOOR.format(origin=path)}')
    kinds = frozenset(inherited) | frozenset(declared)
    rows = tuple(row for at, raw in enumerate(data.get('retired', []), 1) for row in _rows(raw, str(path), at, kinds))
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        key = (row.kind, row.scope, row.old)
        if key in seen:
            _refuse(f'{path}: two rows retire {key}: keep one')
        seen.add(key)
    return rows, kinds


def lab_files(root: Path) -> tuple[Path, ...]:
    """*root*'s lab layer: every ``.toml`` under its :data:`LAB_DIR` folder, in path order (no folder: none)."""
    folder = root / LAB_DIR
    return tuple(sorted(folder.rglob('*.toml'))) if folder.is_dir() else ()


def _declared_kinds(path: Path) -> frozenset[str]:
    """The kinds *path*'s own ``[kinds]`` declares (an unreadable file is refused by :func:`_read`, read next)."""
    try:
        return frozenset(tomllib.loads(path.read_text(encoding='utf-8')).get('kinds', {}))
    except tomllib.TOMLDecodeError:
        return frozenset()


def _lab_layer(root: Path, base: Path, family_kinds: frozenset[str]) -> tuple[Row, ...]:
    """Every row of *root*'s lab files, each file read against the family kinds and every lab file's kinds."""
    if (stale := root / BASE_FILE).is_file() and stale.resolve() != base.resolve():
        _refuse(
            f'{stale}: a {BASE_FILE} at the checkout root is no lab layer: the lab layer is the {LAB_DIR}/ folder, one '
            f'file per owner -- move its rows into {LAB_DIR}/<owner>.toml (git mv {BASE_FILE} {LAB_DIR}/<owner>.toml '
            'for one owner) and delete it (D625)'
        )
    files = [path for path in lab_files(root) if path.resolve() != base.resolve()]
    declared: dict[str, Path] = {}
    for path in files:
        for kind in sorted(_declared_kinds(path)):
            if kind in declared:
                _refuse(f'kind {kind} is declared in {declared[kind]} and {path}: declare it in one lab file (D625)')
            declared[kind] = path
    kinds = family_kinds | frozenset(declared)
    lab: list[Row] = []
    where: dict[tuple[str, str, str], Path] = {}
    for path in files:
        rows, _ = _read(path, kinds - {kind for kind, at in declared.items() if at == path})
        for row in rows:
            key = (row.kind, row.scope, row.old)
            if key in where:
                _refuse(f"two rows retire {key} in {where[key]} and {path}: keep one, in its owner's file (D625)")
            where[key] = path
        lab += rows
    return tuple(lab)


def load(root: Path | None, *, base: Path = _BASE, spares: Mapping[str, AbstractSet[str]] | None = None) -> Registry:
    """The family base layered with *root*'s lab files (:func:`lab_files`; none: no lab rows), as one registry.

    A lab row restating a family row is refused. *spares* binds each named exception set a glob row's ``spares``
    names; an unbound name is refused.
    """
    rows, kinds = _read(base, frozenset(KINDS))
    if root is not None:
        lab = _lab_layer(root, base, kinds)
        family_keys = {(row.kind, row.scope, row.old) for row in rows}
        if restated := sorted(str((r.kind, r.scope, r.old)) for r in lab if (r.kind, r.scope, r.old) in family_keys):
            _refuse(f'{root / LAB_DIR} restates family row(s) {restated} of {base}: delete them from the lab layer')
        rows += lab
    bound = dict(spares or {})
    if unbound := sorted({row.spares for row in rows if row.spares and row.spares not in bound}):
        _refuse(f'spares {", ".join(map(repr, unbound))} is not bound: pass load(root, spares={{name: set}}) (D625)')
    return Registry(rows, bound)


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
        f'matching: {_rs(r.match)}, status: {_rs(r.status)}, refusal: {_rs(r.refusal)} }},'
        for r in registry.rows
    )
    return f"""// retired.rs -- generated by `python -m dev_lab.dev.retired rust`; edit retired.toml, never this (D625).

/// One retired name: its kind, scope, spelling, class, match mode, status and the message its refusal prints.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Retired {{
    pub kind: &'static str,
    pub scope: &'static str,
    pub old: &'static str,
    pub class: &'static str,
    pub matching: &'static str,
    pub status: &'static str,
    pub refusal: &'static str,
}}

/// Every row of the layered registry.
pub static RETIRED: [Retired; {len(registry.rows)}] = [
{rows}
];

/// The refusal of the exact name `old` as a retired `kind` in `scope` (`"{FAMILY}"`: retired everywhere);
/// `None` when live. A proposed row refuses nothing; a pattern row (`matching` other than exact) is the reader's.
pub fn refusal(kind: &str, scope: &str, old: &str) -> Option<&'static str> {{
    RETIRED
        .iter()
        .find(|r| r.matching == "exact" && r.status == "ruled" && r.kind == kind && r.scope == scope && r.old == old)
        .map(|r| r.refusal)
}}
"""


def main(argv: Sequence[str] | None = None) -> int:
    """``rust [--root R] [--out F]``: print (or write) the generated Rust table of *R*'s layered registry."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.retired', description=(__doc__ or '').partition('\n')[0]
    )
    sub = parser.add_subparsers(dest='verb', required=True)
    rust = sub.add_parser('rust', help='render retired.rs from the layered registry')
    rust.add_argument('--root', type=Path, default=None, help='the checkout whose retired/ folder layers the base')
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

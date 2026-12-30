"""THE IR SCHEMA'S METADATA GRAMMAR: a field's defaults, bounds and requirements, and a record's ``rest``/``string``.

Split out of :mod:`dev_lab.dev.irmodel` (2026-11-28, MODULE-SIZE-ALARM): that module loads the schema's types,
records and enums; this one validates the draft-grammar metadata they carry (docs-src/dev/ir-schema.md) and refuses
every malformed key by its code. Enforcing or resolving it is the generators'.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev._ir_catalogue import LOWER
from dev_lab.dev._ir_errors import refuse

if TYPE_CHECKING:
    from dev_lab.dev.irmodel import Field, TypeRef

__all__ = [
    'CONSTRAINTS', 'NUMERIC', 'PROVENANCE', 'DefaultFrom', 'check_constraints', 'check_default', 'check_metadata',
    'check_provenance', 'check_siblings', 'default_from', 'foreign', 'member', 'number', 'rest', 'signed',
    'string',
]  # fmt: skip

_DEFAULT_FROM_KEYS: Final = frozenset({'facet', 'scale', 'offset'})
_FOREIGN: Final = re.compile(r'^[a-z_][a-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$')
_FACET: Final = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$')
#: The scalar kinds a bound (``minimum``/``maximum``), a ``fill`` or a ``default_from`` applies to.
NUMERIC: Final = frozenset({'int', 'float'})


@dataclass(frozen=True)
class DefaultFrom:
    """A derived default: ``scale * <facet> + offset``, the facet a dotted path in the same record tree (D213)."""

    facet: str
    scale: int | float = 1
    offset: int | float = 0


def foreign(text: str, where: str) -> str:
    """The ``<package>.<name>`` of ``foreign:<package>.<name>``: another package's type, validated by its owner."""
    target = text.removeprefix('foreign:')
    if not _FOREIGN.match(target):
        refuse('IR-UNKNOWN-TYPE', where, f'{text!r}: a foreign type is `foreign:<package>.<name>`')
    return target


def check_default(row: dict[str, Any], where: str) -> None:
    """A ``default`` (constant) or ``default_from`` (derived) belongs to an OPTIONAL field; never both.

    Whether a constant fits the field's type is :func:`dev_lab.dev.ircheck.check`'s: any type may carry one (D213).
    """
    if 'default' not in row and 'default_consumer' in row:
        refuse('IR-FIELD-SPEC', where, '`default_consumer` names who fills a `default`, and there is none')
    if 'default' in row and 'default_from' in row:
        refuse('IR-FIELD-SPEC', where, '`default` and `default_from` are exclusive: a default is constant or derived')
    if ('default' in row or 'default_from' in row) and not row.get('optional', False):
        refuse('IR-FIELD-SPEC', where, 'a required field has no default; only an optional field carries one')


def number(value: object) -> bool:
    """*value* is an int or float, never a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def default_from(row: dict[str, Any], kind: TypeRef, where: str) -> DefaultFrom | None:
    """``default_from = {facet, scale, offset}``: an affine function of one facet, on an int or float field."""
    if 'default_from' not in row:
        return None
    spec = row['default_from']
    if not isinstance(spec, dict):
        refuse('IR-FIELD-SPEC', where, '`default_from` is a table {facet, scale, offset}')
    spec = cast('dict[str, Any]', spec)
    if extra := sorted(set(spec) - _DEFAULT_FROM_KEYS):
        refuse('IR-FIELD-SPEC', where, f'`default_from` has unknown key {extra[0]!r} (facet, scale, offset)')
    facet = spec.get('facet')
    if not isinstance(facet, str) or not _FACET.match(facet):
        refuse('IR-FIELD-SPEC', where, f'`default_from.facet` is a dotted lower_snake path, got {facet!r}')
    if kind.kind not in NUMERIC:
        refuse('IR-FIELD-SPEC', where, f'`default_from` is affine: an int or float field, not a {kind.kind}')
    scale, offset = spec.get('scale', 1), spec.get('offset', 0)
    exact = int if kind.kind == 'int' else (int, float)
    for name, value in (('scale', scale), ('offset', offset)):
        if not number(value) or not isinstance(value, exact):
            refuse('IR-FIELD-SPEC', where, f'`default_from.{name}` {value!r} is not a number of the {kind.kind} field')
    return DefaultFrom(facet, scale, offset)


def check_metadata(row: dict[str, Any], kind: TypeRef, where: str) -> None:
    """``nonempty`` and ``positional`` on a list; ``requires`` on an optional one; bounds, a difference on numbers."""
    if 'nonempty' in row and (not isinstance(row['nonempty'], bool) or kind.kind != 'list'):
        refuse('IR-FIELD-SPEC', where, '`nonempty = true` belongs to a list field')
    _check_positional(row, kind, where)
    _check_difference(row, kind, where)
    if 'requires' in row:
        if not isinstance(row['requires'], str) or not LOWER.match(row['requires']):
            refuse('IR-FIELD-SPEC', where, '`requires` names one sibling field')
        if not row.get('optional', False):
            refuse('IR-FIELD-SPEC', where, '`requires`: only an optional field is written beside another')
    for bound in ('minimum', 'maximum'):
        if bound in row and kind.kind not in NUMERIC:
            refuse('IR-FIELD-SPEC', where, f'`{bound}` bounds an int or float field, not a {kind.kind}')


def _check_positional(row: dict[str, Any], kind: TypeRef, where: str) -> None:
    """``positional = true``: a list whose identity is its position, written only as true and never beside unique_by."""
    if 'positional' not in row:
        return
    if row['positional'] is not True:
        refuse('IR-FIELD-SPEC', where, '`positional = true` or no positional key: the word is never false')
    if kind.kind != 'list':
        refuse('IR-FIELD-SPEC', where, '`positional = true` belongs to a list field')
    if 'unique_by' in row:
        refuse('IR-FIELD-SPEC', where, 'a list declares exactly one of unique_by = [fields] or positional = true')


def _check_difference(row: dict[str, Any], kind: TypeRef, where: str) -> None:
    """``difference = true``: a number that is the distance between two values of its quantity, never a value itself.

    Its reader refuses a unit with an offset there: 1 degC of tolerance is 1 K, and a reading of 1 degC is 274.15 K.
    """
    if 'difference' not in row:
        return
    if row['difference'] is not True:
        refuse('IR-FIELD-SPEC', where, '`difference = true` or no difference key: the word is never false')
    item = kind.item if kind.kind == 'list' else kind
    numbers = kind.kind == 'array' and str(row.get('dtype', '')).startswith(('int', 'float'))
    if not numbers and (item is None or item.kind not in NUMERIC):
        refuse('IR-FIELD-SPEC', where, f'`difference = true` is of a number or a list of numbers, not of a {kind.kind}')


def rest(row: dict[str, Any], by_name: dict[str, Field], where: str) -> str:
    """``rest = "foreign:<package>.<name>"``: the foreign type of every undeclared key; ``''`` when closed."""
    if 'rest' not in row:
        return ''
    text = row['rest']
    if not isinstance(text, str) or not text.startswith('foreign:'):
        refuse('IR-FIELD-SPEC', where, '`rest = "foreign:<package>.<name>"` types the undeclared keys')
    if 'rest' in by_name:
        refuse('IR-FIELD-SPEC', where, 'a record with `rest` declares no field named rest (generated code uses it)')
    return foreign(text, where)


def string(row: dict[str, Any], by_name: dict[str, Field], where: str) -> str:
    """``string = "<field>"``: the str, enum or id field a bare string written for the record is."""
    string = row.get('string', '')
    if string and (not isinstance(string, str) or string not in by_name):
        refuse('IR-FIELD-SPEC', where, f'`string` names a field of the record, got {string!r}')
    if string and (kind := by_name[string].type.kind) not in ('str', 'enum', 'id'):
        refuse('IR-FIELD-SPEC', where, f'`string` names a str, enum or id field; {string} is a {kind}')
    return string


#: A row's provenance (``decided_by``, the rulings that froze it, D401; a record's ``status``): admitted and checked in
#: shape, never generated -- it changes no type.
PROVENANCE: Final = frozenset({'decided_by', 'status'})
#: Constraint keys, in the order the generated readers apply them: checked in shape here and GENERATED as enforcement
#: by every target (``finite`` is the float rule every float already obeys, IR-NON-FINITE).
CONSTRAINTS: Final = (
    'length', 'minimum_items', 'unique_items', 'finite', 'strictly_increasing', 'exceeds',
    'exclusive_minimum', 'exclusive_maximum', 'status_of',
)  # fmt: skip
_RULING: Final = re.compile(r'^D\d+$')


def check_provenance(row: dict[str, Any], where: str) -> None:
    """``decided_by = ["D<n>", ...]`` and ``status = "<word>"``, on a field, record or enum."""
    rulings: object = row.get('decided_by', [])
    listed = cast('list[object]', rulings) if isinstance(rulings, list) else None
    if listed is None or not all(isinstance(r, str) and _RULING.match(r) for r in listed):
        refuse('IR-FIELD-SPEC', where, f'`decided_by` lists ruling ids ["D<n>", ...], got {rulings!r}')
    if 'status' in row and not (isinstance(row['status'], str) and LOWER.match(row['status'])):
        refuse('IR-FIELD-SPEC', where, f'`status` is a lower_snake word, got {row["status"]!r}')


def check_constraints(row: dict[str, Any], kind: TypeRef, where: str) -> None:
    """Each constraint key on a field of a kind it applies to; siblings (``exceeds``, ``status_of``) by the record."""
    # A 1-d numeric array is a sequence too: its entries count, are finite, increase (``row['dtype']``).
    item = kind.item.kind if kind.kind == 'list' and kind.item is not None else ''
    item = str(row.get('dtype', '')).rstrip('0123456789') if kind.kind == 'array' else item
    sequence = kind.kind in ('list', 'array')
    for key in ('length', 'minimum_items'):
        if key in row and (not sequence or not isinstance(row[key], int) or row[key] < (key == 'length')):
            refuse('IR-FIELD-SPEC', where, f'`{key}` is a count on a list or array, got {row[key]!r} on a {kind.kind}')
    flags = {'unique_items': kind.kind == 'list', 'finite': 'float' in (kind.kind, item)}
    flags['strictly_increasing'] = item in NUMERIC
    for key, applies in flags.items():
        if key in row and (row[key] is not True or not applies):
            refuse('IR-FIELD-SPEC', where, f'`{key} = true` does not apply to this {kind.kind} field')
    for key in ('exclusive_minimum', 'exclusive_maximum'):
        value = row.get(key)
        written = number(value) or (isinstance(value, str) and bool(row.get('quantity')))
        if value is not None and (kind.kind not in NUMERIC or not written):
            refuse('IR-FIELD-SPEC', where, f'`{key}` bounds an int or float field like `minimum`, got {value!r}')


def check_siblings(fields: dict[str, dict[str, Any]], by_name: dict[str, Field], where: str) -> None:
    """``exceeds`` names a sibling number of the same kind; ``status_of`` a sibling list the status list aligns with."""
    for name, row in fields.items():
        here = by_name[name].type.kind
        if 'exceeds' in row and (row['exceeds'] not in by_name or by_name[row['exceeds']].type.kind != here):
            refuse(
                'IR-FIELD-SPEC', f'{where}.{name}', f'`exceeds` names a sibling {here} field, got {row["exceeds"]!r}'
            )
        if 'status_of' in row and (
            here != 'list' or row['status_of'] not in by_name or by_name[row['status_of']].type.kind != 'list'
        ):
            refuse(
                'IR-FIELD-SPEC', f'{where}.{name}', f'`status_of` names a sibling list field, got {row["status_of"]!r}'
            )


def signed(where: str, row: dict[str, Any], enums: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    """``signed = "<Enum>"``: ``+<word>`` and ``-<word>`` for every value of that earlier enum, in its order."""
    if set(row) - {'signed', 'decided_by'}:
        refuse('IR-FIELD-SPEC', where, '`signed` derives every value; the enum declares nothing else')
    if row['signed'] not in enums:
        refuse('IR-FIELD-SPEC', where, f'`signed` names {row["signed"]!r}, no enum declared above in this module')
    return tuple(f'{sign}{v}' for v in enums[row['signed']] for sign in '+-')


def member(value: str) -> str:
    """The generated member name of an enum value: a signed ``+w``/``-w`` is ``plus_w``/``minus_w``."""
    return {'+': f'plus_{value[1:]}', '-': f'minus_{value[1:]}'}.get(value[:1], value)

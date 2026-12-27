"""THE PYTHON GENERATOR: one ``_ir_<module>.py`` per schema module, plus the shared runtime and codec.

Each record becomes a frozen slotted dataclass whose ``__post_init__`` is the runtime's validation, driven by the
record's generated field table (``_ir_fields``); the canonical JSON, the stored envelope and the import-time
freshness check are the runtime's too (:mod:`dev_lab.dev._ir_runtime`, copied verbatim). The format is
``docs-src/dev/ir-schema.md``. Every file written here is git-ignored and regenerated, never committed.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev import _ir_runtime
from dev_lab.dev._ir_errors import refuse
from dev_lab.dev._ir_metadata import member
from dev_lab.dev.ircheck import enforced
from dev_lab.dev.irmodel import CONSTANTS_MODULE

if TYPE_CHECKING:
    from dev_lab.dev.irmodel import IR, Field, Module, Record, TypeRef

__all__ = [
    'FINGERPRINT_PREFIX',
    'UNIT_LIBRARIES',
    'expected_files',
    'fingerprint',
    'generator_version',
    'refuse_unit_handling',
    'render_constants',
    'render_module',
    'write',
]

FINGERPRINT_PREFIX: Final = '# ir-schema-fingerprint: '
_HERE: Final = Path(__file__).parent
_TEMPLATES: Final = {name: _HERE / name for name in ('_ir_runtime.py', '_ir_tree.py', '_ir_surface.py', '_ir_codec.py')}
_NEWLINE: Final = chr(10)
#: The template's placeholder import, replaced by the declared ``boundary`` module: the codec's one unit door.
_BOUNDARY_PLACEHOLDER: Final = 'import _ir_unit_boundary as _boundary'
#: Unit libraries generated code never imports: a unit is read only at the consumer's declared boundary.
UNIT_LIBRARIES: Final = frozenset({'pint'})
#: Calls that convert a logarithmic (dB) value: the boundary's, never generated code's.
_UNIT_ARITHMETIC_CALLS: Final = frozenset({'log', 'log10', 'log2', 'power', 'exp', 'exp2'})
#: Field-spec references the boundary converts against: generated code passes them, never computes with them.
_UNIT_REFERENCE_ATTRIBUTES: Final = frozenset({'gauge', 'db'})
#: A module's declared dim bounds: each name to its lowest and highest extent.
_BOUNDS: Final = 'dict[str, tuple[int | None, int | None]]'
_SCALAR_HINTS: Final = {'bool': 'bool', 'int': 'int', 'float': 'float', 'complex': 'complex', 'str': 'str'}


#: A record tree's bound dims: each name to its extent and the path that bound it.
_DIMS: Final = 'dict[str, tuple[int, str]]'
#: What :func:`_table` assigns to each class once all are defined, declared in the class for a type checker.
_CLASS_TABLE: Final = (
    '    _ir_name: ClassVar[str]',
    '    _ir_version: ClassVar[str]',
    f'    _ir_bounds: ClassVar[{_BOUNDS}]',
    '    _ir_fields: ClassVar[tuple[F, ...]]',
)


def generator_version() -> str:
    """A hash of the generator's own sources: any change to them makes every generated file stale."""
    digest = hashlib.sha256()
    for source in (Path(__file__), *_TEMPLATES.values()):
        digest.update(source.read_bytes().replace(b'\r\n', b'\n'))
    return digest.hexdigest()[:16]


def _sources(ir: IR, module: str) -> tuple[str, ...]:
    declaration = ir.declaration
    if module == CONSTANTS_MODULE:
        return (declaration.quantities,)
    return (declaration.modules[module], declaration.quantities, *ir.modules[module].terms)


def fingerprint(ir: IR, module: str) -> str:
    """``<sources hash>:<generator version>`` of one generated module (``constants``: the catalogue's constants)."""
    root = ir.declaration.root
    blobs = [(root / s).read_bytes() for s in _sources(ir, module)]
    return f'{_ir_runtime.sources_hash(ir.declaration.version_text, blobs)}:{generator_version()}'


def _alias(module: str) -> str:
    return f'_m_{module}'


def _ref(target: str, here: str, suffix: str = '') -> str:
    module, name = target.split('.')
    return f'{name}{suffix}' if module == here else f'{_alias(module)}.{name}{suffix}'


def _item(ref: TypeRef) -> TypeRef:
    """A list reference's element reference; the IR model guarantees a list carries one."""
    if ref.item is None:
        msg = f'a list type reference carries no item: {ref!r}'
        raise ValueError(msg)
    return ref.item


def _hint(f: Field, ref: TypeRef, here: str, local: frozenset[str]) -> str:
    kind = ref.kind
    if kind in _SCALAR_HINTS:
        return _SCALAR_HINTS[kind]
    if kind == 'array':
        return f'NDArray[np.{f.dtype}]'
    if kind == 'list':
        return f'tuple[{_hint(f, _item(ref), here, local)}, ...]'
    if kind == 'foreign':
        return 'object'  # another package's value, kept as written; its owner validates it
    if kind == 'id' and ref.target.split('.')[0] in local:
        return f'{ref.target.split(".")[1]}Id'  # every local id lives in _ir_ids
    return _ref(ref.target, here, 'Id' if kind == 'id' else '')


def _scalar_keys(ir: IR, f: Field) -> list[str]:
    parts = [f'dtype={f.dtype!r}', f'shape={f.shape!r}'] if f.dtype else []
    if f.quantity:
        quantity = ir.quantities[f.quantity]
        parts.append(f'unit={quantity.unit!r}')
        if quantity.db:
            parts.append(f'db={quantity.db!r}')
    keys = ', '.join(f.unique_by)
    for spelled, value in (('unique_by', keys), ('csr_values', f.csr_values), ('gauge', f.gauge_reference)):
        if value:
            parts.append(f'{spelled}={value!r}')
    return parts


def _spec(ir: IR, f: Field, ref: TypeRef, here: str, *, name: str) -> str:
    parts = [repr(name), repr(ref.kind)]
    if name and f.py_name != name:
        parts.append(f'attr={f.py_name!r}')
    if name and f.optional:
        parts.append('optional=True')
    if ref.kind in ('enum', 'record'):
        parts.append(f'target={ref.target!r}')
    if ref.kind == 'list':
        parts.append(f'item={_spec(ir, f, _item(ref), here, name="")}')
    if name:
        parts += _scalar_keys(ir, f)
    elif f.quantity and ref.kind in ('float', 'complex'):  # a list of quantities: each item crosses the boundary
        parts.append(f'unit={ir.quantities[f.quantity].unit!r}')
    if name and (checks := enforced(ir, f)):
        parts.append(f'checks={checks!r}')
    if name and f.unique_by:
        parts.append(f'key=attrgetter({", ".join(repr(_py_attr(ir, ref, key)) for key in f.unique_by)})')
    return f'F({", ".join(parts)})'


def _py_attr(ir: IR, ref: TypeRef, wire: str) -> str:
    """The Python attribute of field *wire* of the record a list *ref* holds (a keyword is escaped)."""
    target = _item(ref).target if ref.kind == 'list' else ref.target
    found = [f for f in ir.record(target).fields if f.name == wire] if target else []
    return found[0].py_name if found else wire


def _comment(ir: IR, f: Field) -> str:
    notes = [ir.quantities[f.quantity].unit] if f.quantity else []
    if f.shape:
        notes.append(f'shape {tuple(f.shape)!r}')
    if f.gauge_reference:
        notes.append(f'gauge at the boundary, relative to {f.gauge_reference}')
    return f'  # {"; ".join(notes)}' if notes else ''


def _record(ir: IR, record: Record) -> list[str]:
    here = record.module
    ordered = [f for f in record.fields if not f.optional] + [f for f in record.fields if f.optional]
    lines = ['', '', '@dataclass(frozen=True, slots=True, kw_only=True, eq=False)', f'class {record.name}:']
    lines.append(f'    """{record.doc or record.name}"""')
    lines.append('')
    local = frozenset(ir.modules)
    for f in ordered:
        hint = _hint(f, f.type, here, local)
        default = ' | None = None' if f.optional else ''
        lines.append(f'    {f.py_name}: {hint}{default}{_comment(ir, f)}')
    if record.rest:
        lines.append(f'    rest: dict[str, object] | None = None  # every undeclared key, a foreign:{record.rest}')
    names = [f.py_name for f in record.fields] + (['rest'] if record.rest else [])
    lines += [
        f'    _ir_dims: {_DIMS} | None = _rt.ir_dims()',
        *_CLASS_TABLE,
        '',
        '    __post_init__ = _rt.post_init',
        '',
    ]
    lines += ['    def _ir_values(self) -> tuple[object, ...]:']
    lines += [f'        return ({"".join(f"self.{n}, " for n in names)})', '']
    lines += [f'    def _ir_set(self, values: tuple[object, ...], dims: {_DIMS}) -> None:']
    lines += [f'        object.__setattr__(self, {n!r}, values[{i}])' for i, n in enumerate(names)]
    lines.append("        object.__setattr__(self, '_ir_dims', dims)")
    return lines


def _table(ir: IR, module: Module, record: Record) -> list[str]:
    name = record.name
    specs = ''.join(f'\n    {_spec(ir, f, f.type, module.name, name=f.name)},' for f in record.fields)
    if record.rest:
        specs += f"\n    F('rest', 'rest', optional=True, target={record.rest!r}),"

    return [
        f'{name}._ir_name = {f"{module.name}.{name}"!r}',
        f'{name}._ir_version = VERSION',
        f'{name}._ir_bounds = _BOUNDS',
        f'{name}._ir_fields = ({specs}\n)',
        f'_rt.register({f"{module.name}.{name}"!r}, _surface.surface({name}))',
    ]


def _imports(ir: IR, module: Module) -> list[str]:
    used = {
        ref.target.split('.')[0]
        for record in module.records.values()
        for f in record.fields
        for ref in (f.type, f.type.item)
        if ref is not None and ref.target and ref.kind != 'foreign'
    } - {module.name}
    lines = ['# Imported last: each referenced module registers its classes, so a cycle between two modules is safe.']
    for other in sorted(used):
        if other in ir.declaration.external:
            lines.append(f'import {ir.declaration.external[other]} as {_alias(other)}')
        else:
            lines.append(f'from . import _ir_{other} as {_alias(other)}')
    return lines


def render_module(ir: IR, name: str) -> str:
    """The source of ``_ir_<name>.py``."""
    module = ir.modules[name]
    declaration = ir.declaration
    root_up = len(Path(declaration.package_dir).parts)
    sources = _sources(ir, name)
    lines = [
        f'{FINGERPRINT_PREFIX}{fingerprint(ir, name)}',
        f'"""GENERATED from {sources[0]} by dev_lab.dev.irschema; do not edit, never commit."""',
        '',
        '# ruff: noqa',
        '# pyright: reportUnusedImport=false, reportPrivateUsage=false',  # one import block; a class's own table
        'from __future__ import annotations',
        '',
        'from dataclasses import dataclass',
        'from enum import Enum',
        'from operator import attrgetter',
        'from typing import ClassVar',
        '',
        'import numpy as np',
        'from numpy.typing import NDArray',
        '',
        'from . import _ir_runtime as _rt',
        'from . import _ir_surface as _surface',
        'from ._ir_runtime import F',
        f'from ._ir_ids import {", ".join(_ids(ir)) or "__name__ as _"}',
        '',
        f'VERSION = {declaration.version_text!r}',
        f'SCHEMA_TOML = {module.source!r}',
        f'ENUM_VALUES = { ({e.name: list(e.values) for e in module.enums.values()})!r}',
        f'QUANTITIES_TOML = {ir.catalogue_source!r}',
        f'_BOUNDS: {_BOUNDS} = {module.dims!r}',
        f'_rt.check_fresh(__file__, {root_up}, VERSION, {sources!r}, {fingerprint(ir, name).split(":")[0]!r})',
        '',
    ]
    for enum in module.enums.values():
        lines += ['', '', f'class {enum.name}(Enum):', *(f'    {member(v)} = {v!r}' for v in enum.values)]
        lines.append(f'_rt.register({f"{name}.{enum.name}"!r}, {enum.name})')
    for record in module.records.values():
        lines += _record(ir, record)
    lines += ['', '']
    for record in module.records.values():
        lines += _table(ir, module, record)
    lines += ['', *_imports(ir, module)]
    return '\n'.join(lines) + '\n'


def render_constants(ir: IR) -> str:
    """The source of ``_ir_constants.py``: one absolute-SI ``Final`` float per catalogue constant, and ``CONSTANTS``.

    The value is written as ``repr`` (the shortest round-trip decimal), which Rust parses to the same ``f64``.
    """
    declaration = ir.declaration
    root_up = len(Path(declaration.package_dir).parts)
    sources = _sources(ir, CONSTANTS_MODULE)
    print_ = fingerprint(ir, CONSTANTS_MODULE)
    lines = [
        f'{FINGERPRINT_PREFIX}{print_}',
        f'"""GENERATED from {sources[0]} by dev_lab.dev.irschema: the catalogue constants; never edit or commit."""',
        '',
        '# ruff: noqa',
        'from __future__ import annotations',
        '',
        'from typing import Final',
        '',
        'from . import _ir_runtime as _rt',
        '',
        f'_rt.check_fresh(__file__, {root_up}, {declaration.version_text!r}, {sources!r}, {print_.split(":")[0]!r})',
    ]
    for c in ir.constants.values():
        lines += ['', f'{c.name.upper()}: Final = {c.value!r}', f'"""{c.expression} [{c.unit}]: {c.reason}"""']
    lines += ['', '#: name -> value (absolute SI), unit, the declared expression, citation and convention reason.']
    lines.append('CONSTANTS: Final = {')
    for c in ir.constants.values():
        row = {'value': c.value, 'unit': c.unit, 'expression': c.expression, 'citation': c.citation, 'reason': c.reason}
        lines.append(f'    {c.name!r}: {row!r},')
    lines.append('}')
    return _NEWLINE.join(lines) + _NEWLINE


def _ids(ir: IR) -> list[str]:
    return [
        f'{record.name}Id'
        for module in ir.modules.values()
        for record in module.records.values()
        if any(f.name == 'id' and f.type.kind == 'id' for f in record.fields)
    ]


def render_ids(ir: IR) -> str:
    """The source of ``_ir_ids.py``: every id type of the repo, so modules reference each other's ids freely."""
    lines = [
        f'{FINGERPRINT_PREFIX}ids:{generator_version()}:{"-".join(_ids(ir))}',
        '"""GENERATED by dev_lab.dev.irschema: the typed ids of every IR module; do not edit, never commit."""',
        '',
        'from typing import NewType',
        '',
        *(f'{n} = NewType({n!r}, str)' for n in _ids(ir)),
    ]
    return _NEWLINE.join(lines) + _NEWLINE


def _template(ir: IR, source: Path) -> str:
    text = source.read_text(encoding='utf-8')
    return text.replace(_BOUNDARY_PLACEHOLDER, f'import {ir.declaration.boundary} as _boundary')


def _called(func: ast.expr) -> str:
    """The name a call calls: ``f`` of ``f(..)`` and of ``x.f(..)``, else ``''``."""
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ''


def _unit_handling(source: str) -> list[str]:
    """What in *source* reads a unit: a unit-library import, a log/power call, or arithmetic on a gauge/dB spec."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [f'imports {a.name}' for a in node.names if a.name.split('.')[0] in UNIT_LIBRARIES]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found += [f'imports {node.module}'] if node.module.split('.')[0] in UNIT_LIBRARIES else []
        elif isinstance(node, ast.Call):
            name = _called(node.func)
            found += [f'calls {name}'] if name in _UNIT_ARITHMETIC_CALLS else []
        elif isinstance(node, ast.BinOp):
            named = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)} & _UNIT_REFERENCE_ATTRIBUTES
            found += [f'does arithmetic on spec.{n}' for n in sorted(named)]
    return sorted(set(found))


def refuse_unit_handling(files: dict[Path, str]) -> None:
    """Refuse (IR-UNIT-LIBRARY) a generated Python file that reads a unit: units cross only at the boundary."""
    for path, text in files.items():
        if path.suffix == '.py' and (found := _unit_handling(text)):
            refuse('IR-UNIT-LIBRARY', path.name, '; '.join(found))


def expected_files(ir: IR) -> dict[Path, str]:
    """Every generated file and its exact expected content (runtime first, then one module per schema)."""
    directory = ir.declaration.root / ir.declaration.package_dir
    header = f'{FINGERPRINT_PREFIX}runtime:{generator_version()}\n'
    files = {directory / name: header + _template(ir, source) for name, source in _TEMPLATES.items()}
    files[directory / '_ir_ids.py'] = render_ids(ir)
    files[directory / f'_ir_{CONSTANTS_MODULE}.py'] = render_constants(ir)
    for name in ir.modules:
        files[directory / f'_ir_{name}.py'] = render_module(ir, name)
    return files


def write(ir: IR) -> tuple[Path, ...]:
    """Write every generated file whose content differs; the paths written."""
    files = expected_files(ir)
    refuse_unit_handling(files)
    written: list[Path] = []
    for path, content in files.items():
        if not path.is_file() or path.read_text(encoding='utf-8') != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8', newline='\n')
            written.append(path)
    return tuple(written)

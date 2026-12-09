"""irmodel: a consumer's row provenance, list/number constraints, signed enums, registries and non-power port domains.

A consumer's schema writes ``decided_by`` (a D401 row freeze) and ``status`` on its rows,
constraint metadata (``length``, ``minimum_items``, ``unique_items``, ``finite``, ``strictly_increasing``,
``exceeds``, ``exclusive_minimum``/``exclusive_maximum``, ``status_of``), an enum derived ``signed`` from another,
a ``registry`` field over ``[registry.<Name>] constructors``, an ``over:<set>:<inner>`` type, a quantity on a
``list:float``, and a port domain declaring ``power_conjugate = false``.
Each loads and generates; each ill-typed one, and every genuinely unknown key, is refused by name with its door.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import _ir_fixture_repo
import pytest

from dev_lab.dev import irpython, irrust
from dev_lab.dev._ir_errors import IRSchemaError
from dev_lab.dev.ircheck import load
from dev_lab.dev.irmodel import IR

M = 'ir/rows.toml'
ROWS = r"""[enum.Axis]
decided_by = ["D103"]
values = ["x", "y"]

[enum.Sense]
signed = "Axis"

[registry.Shape]
constructors = ["record:Circle", "record:Square"]

[record.Circle]
doc = "One constructor."
[record.Circle.field.radius]
type = "float"

[record.Square]
doc = "Another."
status = "proposed"
decided_by = ["D401"]
[record.Square.field.side]
type = "float"

[record.Row]
doc = "Every constraint key."
[record.Row.field.shape]
registry = "Shape"
decided_by = ["D262", "D407"]
[record.Row.field.sense]
type = "enum:Sense"
[record.Row.field.pair]
type = "list:float"
length = 2
finite = true
[record.Row.field.names]
type = "list:str"
minimum_items = 1
unique_items = true
[record.Row.field.time]
type = "list:float"
strictly_increasing = true
[record.Row.field.start]
type = "float"
finite = true
[record.Row.field.end]
type = "float"
exceeds = "start"
[record.Row.field.share]
type = "float"
optional = true
exclusive_minimum = 0.0
exclusive_maximum = 1.0
[record.Row.field.gap]
type = "float"
quantity = "length"
optional = true
exclusive_minimum = "0 mm"
[record.Row.field.values]
type = "list:float"
[record.Row.field.radii]
type = "list:float"
quantity = "length"
optional = true
[record.Row.field.statuses]
type = "list:str"
optional = true
status_of = "values"
[record.Row.field.directions]
type = "over:segments:list:float"
optional = true
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = _ir_fixture_repo.build(tmp_path / 'repo')
    _edit(root, 'pyproject.toml', 'samples = "ir/samples.toml"', f'samples = "ir/samples.toml"\nrows = "{M}"')
    (root / M).write_text(ROWS, encoding='utf-8', newline='\n')
    (root / 'src' / 'sample_pkg').mkdir(parents=True)
    (root / 'src' / 'sample_pkg' / '__init__.py').write_text('', encoding='utf-8')
    return root


def _edit(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text(encoding='utf-8')
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding='utf-8')


def _ir(repo: Path) -> IR:
    ir = load(repo)
    assert ir is not None
    return ir


def test_the_rows_load_and_generate(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ir = _ir(repo)
    rows = ir.modules['rows']
    assert rows.enums['Sense'].values == ('+x', '-x', '+y', '-y'), 'signed: +word and -word per value, in order'
    shape = rows.records['Row'].field('shape').type
    assert (shape.kind, shape.target) == ('foreign', 'rows.Shape'), 'a registry value is kept as written'
    irpython.write(ir)
    monkeypatch.syspath_prepend(str(repo / 'src'))
    for name in [n for n in sys.modules if n.startswith('sample_pkg')]:
        del sys.modules[name]
    generated = importlib.import_module('sample_pkg._ir_rows')
    assert generated.Sense('-y') is generated.Sense.minus_y
    codec = importlib.import_module('sample_pkg._ir_codec')
    row = {'shape': {'circle': {'radius': 1.0}}, 'sense': '+x', 'pair': [0.0, 1.0], 'names': ['a'], 'time': [0.0],
           'start': 0.0, 'end': 1.0, 'values': [2.0], 'radii': ['5 mm', 0.25]}  # fmt: skip
    assert codec.from_boundary(generated.Row, row).radii == (0.005, 0.25), 'a list of quantities crosses per item'
    directions = rows.records['Row'].field('directions').type
    assert directions.kind == 'foreign', 'an over:<set>:<inner> value is kept as written'
    with_directions = codec.from_boundary(generated.Row, {**row, 'directions': {'s1': [1.0, 0.0]}})
    assert with_directions.directions == {'s1': [1.0, 0.0]}
    text = irrust.render(ir)
    assert '#[serde(rename = "+x")]\n    PlusX,' in text


def test_a_power_conjugate_false_domain_skips_the_power_check(repo: Path) -> None:
    q = 'ir/quantities.toml'
    _edit(
        repo,
        q,
        '[port_domain.electrical]',
        '[port_domain.odd]\neffort = "current"\nflow = "current"\n\n[port_domain.electrical]',
    )
    with pytest.raises(IRSchemaError, match='not a power'):
        load(repo)
    _edit(repo, q, 'flow = "current"\n\n', 'flow = "current"\npower_conjugate = false\n\n')
    assert _ir(repo).port_domains['odd'] == ('current', 'current')


REFUSALS = [
    # (old, new, what the message names)
    ('decided_by = ["D401"]', 'decided_by = "D401"', 'decided_by'),
    ('decided_by = ["D262", "D407"]', 'decided_by = ["ruled"]', 'decided_by'),
    ('status = "proposed"', 'status = 3', 'status'),
    ('length = 2', 'length = 0', 'length'),
    ('type = "list:str"\nminimum_items = 1', 'type = "str"\nminimum_items = 1', 'minimum_items'),
    ('unique_items = true', 'unique_items = 1', 'unique_items'),
    ('type = "float"\nfinite = true', 'type = "str"\nfinite = true', 'finite'),
    ('type = "list:float"\nstrictly_increasing', 'type = "list:str"\nstrictly_increasing', 'strictly_increasing'),
    ('exceeds = "start"', 'exceeds = "nowhere"', 'nowhere'),
    ('exceeds = "start"', 'exceeds = "values"', 'values'),
    ('exclusive_minimum = 0.0', 'exclusive_minimum = "low"', 'exclusive_minimum'),
    ('exclusive_minimum = 0.0', 'exclusive_minimum = 1.0', 'exclusive_minimum'),
    ('exclusive_minimum = "0 mm"', 'exclusive_minimum = "0 s"', 'exclusive_minimum'),
    ('exclusive_minimum = "0 mm"', 'exclusive_minimum = 0.0', 'exclusive_minimum'),
    ('exclusive_minimum = "0 mm"', 'exclusive_minimum = "0 mm"\nexclusive_maximum = "-1 m"', 'exclusive_minimum'),
    ('status_of = "values"', 'status_of = "start"', 'start'),
    ('signed = "Axis"', 'signed = "Nowhere"', 'Nowhere'),
    ('signed = "Axis"', 'signed = "Axis"\nvalues = ["x"]', 'signed'),
    ('registry = "Shape"', 'registry = "Nowhere"', 'Nowhere'),
    ('registry = "Shape"', 'registry = "Shape"\ntype = "str"', 'registry'),
    ('"record:Square"]', '"record:Nowhere"]', 'Nowhere'),
    ('type = "over:segments:list:float"', 'type = "over:segments"', 'over:'),
    ('type = "over:segments:list:float"', 'type = "over:segments:nowhere"', 'nowhere'),
]


@pytest.mark.parametrize(('old', 'new', 'named'), REFUSALS, ids=[f'r{i}' for i in range(len(REFUSALS))])
def test_each_ill_typed_or_unknown_key_is_refused_by_name(repo: Path, old: str, new: str, named: str) -> None:
    _edit(repo, M, old, new)
    with pytest.raises(IRSchemaError) as caught:
        load(repo)
    assert named in str(caught.value), str(caught.value)
    assert ' -- ' in str(caught.value), 'a refusal names its door after " -- "'


@pytest.mark.parametrize('section', ['field.end', ''])
def test_an_unknown_key_names_where_the_grammar_is_declared(repo: Path, section: str) -> None:
    header = f'[record.Row{"." + section if section else ""}]'
    _edit(repo, M, header, header + '\nfrozen_by = "D1"')
    with pytest.raises(IRSchemaError, match=r"unknown (record )?key 'frozen_by'.*docs-src/dev/ir-schema\.md"):
        load(repo)

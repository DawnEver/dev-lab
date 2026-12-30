"""The IR schema loader (docs-src/dev/ir-schema.md): the fixture repo loads, and every refusal names its door."""

from __future__ import annotations

import math
from pathlib import Path

import _ir_fixture_repo
import pytest

from dev_lab.dev._ir_errors import IRSchemaError
from dev_lab.dev.ircheck import load


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _ir_fixture_repo.build(tmp_path / 'repo')


def test_the_fixture_repo_loads_every_module_record_and_quantity(repo: Path) -> None:
    ir = load(repo)
    assert ir is not None
    assert ir.declaration.version == (1, 0, 0)
    assert set(ir.modules) == {'widgets', 'samples'}
    widget = ir.modules['widgets'].records['Widget']
    assert [f.name for f in widget.fields][:3] == ['id', 'finish', 'mass']
    assert widget.field('seal_pressure').gauge_reference == 'ambient_pressure'
    batch = ir.modules['samples'].records['Batch']
    widgets = batch.field('widgets')
    assert (widgets.type.kind, widgets.type.item.kind, widgets.type.item.target) == ('list', 'record', 'widgets.Widget')
    assert widgets.unique_by == ('id',)
    assert ir.modules['samples'].dims == {'n': (1, None)}
    assert ir.quantities['sound_pressure'].db == (2e-5, 20)
    assert ir.quantities['force'].dimension == (1, 1, -2, 0, 0, 0, 0)
    assert set(ir.constants) == {'mu0', 'boltzmann', 'turns_ratio'}


def test_a_constant_evaluates_its_expression_exactly(repo: Path) -> None:
    ir = load(repo)
    assert ir is not None
    mu0 = ir.constants['mu0']
    assert mu0.value == 4e-7 * math.pi
    assert (mu0.expression, mu0.unit) == ('4e-7 * pi', 'H/m')
    assert 'FEMM' in mu0.reason
    assert mu0.citation
    # Planted control: CODATA 2018's measured mu0 is a DIFFERENT float, so the equality above can say no.
    assert mu0.value != 1.25663706212e-6
    assert ir.constants['turns_ratio'].value == 2.0


def test_a_constant_named_like_a_module_is_refused(repo: Path) -> None:
    _edit(repo, 'pyproject.toml', 'widgets = ', 'constants = ')
    _edit(repo, 'ir/samples.toml', 'widgets.', 'constants.')
    with pytest.raises(IRSchemaError) as caught:
        load(repo)
    assert caught.value.code == 'IR-CONSTANT-SPEC'


def test_a_repo_without_a_declaration_has_no_ir(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    assert load(tmp_path) is None


def _edit(repo: Path, relative: str, old: str, new: str) -> None:
    path = repo / relative
    text = path.read_text(encoding='utf-8')
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding='utf-8')


W, S, Q = 'ir/widgets.toml', 'ir/samples.toml', 'ir/quantities.toml'
REFUSALS = [
    ('IR-UNKNOWN-TYPE', W, 'type = "enum:Finish"', 'type = "enum:Paint"'),
    ('IR-UNKNOWN-TYPE', S, 'type = "str"', 'type = "text"'),
    ('IR-UNKNOWN-TYPE', S, 'type = "record:widgets.Widget"', 'type = "record:nowhere.Widget"'),
    ('IR-RECORD-CYCLE', S, 'type = "record:widgets.Widget"\noptional = true', 'type = "record:Sample"'),
    ('IR-ID-WITHOUT-ID-FIELD', W, 'type = "id:Widget"', 'type = "str"'),
    ('IR-UNIT-IN-SCHEMA', W, 'quantity = "mass"', 'quantity = "kg"'),
    ('IR-UNKNOWN-QUANTITY', W, 'quantity = "mass"', 'quantity = "heft"'),
    ('IR-QUANTITY-ON-NON-FLOAT', S, 'type = "int"', 'type = "int"\nquantity = "time"'),
    ('IR-QUANTITY-ON-NON-FLOAT', S, 'csr_values = "hit_times"', 'csr_values = "hit_times"\nquantity = "time"'),
    ('IR-NON-SI-UNIT', Q, 'unit = "kg"', 'unit = "g"'),
    ('IR-NON-SI-UNIT', Q, 'unit = "K"', 'unit = "degC"'),
    ('IR-DIMENSION-MISMATCH', Q, 'unit = "m"\ndimension = "0 1 0 0 0 0 0"', 'unit = "m"\ndimension = "0 2 0 0 0 0 0"'),
    ('IR-DIMENSION-MISMATCH', Q, 'flow = "current"', 'flow = "velocity"'),
    ('IR-FIELD-SPEC', S, 'type = "bool"', 'type = "bool"\ndtype = "float64"'),
    ('IR-FIELD-SPEC', S, 'type = "bool"', 'type = "bool"\ndefault = true'),
    ('IR-FIELD-SPEC', S, 'shape = ["n"]', 'shape = ["n", 2.5]'),
    ('IR-FIELD-SPEC', S, 'unique_by = "id"', 'unique_by = "mass"'),
    ('IR-FIELD-SPEC', S, 'csr_values = "hit_times"', 'csr_values = "nowhere"'),
    ('IR-FIELD-SPEC', W, 'gauge_reference = "ambient_pressure"', 'gauge_reference = "mass"'),
    ('IR-FIELD-SPEC', S, 'type = "list:str"', 'type = "list:array"'),
    ('IR-FIELD-SPEC', W, 'values = ["raw", "painted", "anodized"]', 'values = ["raw", "class"]'),
    ('IR-CONSTANT-SPEC', Q, 'unit = "J/K"\n', ''),
    ('IR-CONSTANT-SPEC', Q, 'citation = "SI Brochure, 9th edition (BIPM 2019), Table 1"\n', ''),
    ('IR-CONSTANT-SPEC', Q, 'reason = "exact by the 2019 SI definition"\n', ''),
    ('IR-CONSTANT-SPEC', Q, 'reason = "exact by the 2019 SI definition"', 'reason = "  "'),
    ('IR-CONSTANT-SPEC', Q, 'value = 1.380649e-23\n', ''),
    ('IR-CONSTANT-SPEC', Q, 'value = 1.380649e-23', 'value = "__import__(\'os\')"'),
    ('IR-CONSTANT-SPEC', Q, 'value = 1.380649e-23', 'value = "tau"'),
    ('IR-CONSTANT-SPEC', Q, 'value = 1.380649e-23', 'value = "1e308 * 10"'),
    ('IR-CONSTANT-SPEC', Q, 'value = 1.380649e-23', 'value = true'),
    ('IR-CONSTANT-SPEC', Q, '[constant.boltzmann]', '[constant.Boltzmann]'),
    ('IR-CONSTANT-SPEC', Q, 'reason = "exact by the 2019 SI definition"', 'reason = "x"\nnote = "y"'),
    ('IR-NON-SI-UNIT', Q, 'unit = "H/m"', 'unit = "uH/m"'),
]


@pytest.mark.parametrize(
    ('code', 'relative', 'old', 'new'), REFUSALS, ids=[f'{r[0]}-{i}' for i, r in enumerate(REFUSALS)]
)
def test_each_refusal_names_its_code_and_a_door(repo: Path, code: str, relative: str, old: str, new: str) -> None:
    _edit(repo, relative, old, new)
    with pytest.raises(IRSchemaError) as caught:
        load(repo)
    assert caught.value.code == code
    assert ' -- ' in str(caught.value), 'a refusal names its door after " -- "'


def test_a_self_reference_through_an_optional_or_a_list_loads(repo: Path) -> None:
    ir = load(_ir_fixture_repo.add_node(repo))
    assert ir is not None
    node = ir.modules['samples'].records['Node']
    assert node.field('parent').type.target == 'samples.Node'
    children = node.field('children').type.item
    assert children is not None
    assert children.target == 'samples.Node'


def test_a_required_link_closed_by_an_optional_one_loads(repo: Path) -> None:
    _edit(repo, S, 'type = "record:widgets.Widget"\noptional = true', 'type = "record:Batch"')
    _edit(repo, S, 'type = "list:record:Sample"', 'type = "record:Sample"\noptional = true')
    assert load(repo) is not None


def test_an_unbounded_required_cycle_names_the_chain_and_the_fix(repo: Path) -> None:
    _edit(repo, S, 'type = "record:widgets.Widget"\noptional = true', 'type = "record:Batch"')
    _edit(repo, S, 'type = "list:record:Sample"', 'type = "record:Sample"')
    with pytest.raises(IRSchemaError) as caught:
        load(repo)
    assert caught.value.code == 'IR-RECORD-CYCLE'
    assert 'samples.Sample -> samples.Batch -> samples.Sample' in str(caught.value)
    assert 'make one link optional or a list' in str(caught.value)


def test_a_positional_list_is_admitted_and_carried_into_the_model(repo: Path) -> None:
    _edit(repo, S, 'type = "list:record:Sample"', 'type = "list:record:Sample"\npositional = true')
    _edit(repo, S, 'type = "list:str"', 'type = "list:str"\npositional = true')
    ir = load(repo)
    assert ir is not None
    samples = ir.modules['samples']
    assert samples.records['Batch'].field('samples').positional
    assert samples.records['Sample'].field('tags').positional
    assert not samples.records['Batch'].field('widgets').positional, 'a unique_by list is not positional'


def test_a_difference_is_admitted_on_a_number_without_its_quantity_too(repo: Path) -> None:
    _edit(repo, S, 'type = "int"', 'type = "int"\ndifference = true')
    assert load(repo) is not None


@pytest.mark.parametrize(
    ('old', 'new', 'named'),
    [
        ('type = "int"', 'type = "int"\ndifference = false', 'never false'),
        ('type = "list:str"', 'type = "list:str"\ndifference = true', 'a number or a list of numbers'),
    ],
    ids=['false', 'off-a-number'],
)
def test_a_misplaced_difference_is_refused_by_name(repo: Path, old: str, new: str, named: str) -> None:
    _edit(repo, S, old, new)
    with pytest.raises(IRSchemaError) as caught:
        load(repo)
    assert caught.value.code == 'IR-FIELD-SPEC'
    assert '`difference = true`' in str(caught.value)
    assert named in str(caught.value)


@pytest.mark.parametrize(
    ('old', 'new', 'named'),
    [
        ('unique_by = "id"', 'unique_by = "id"\npositional = true', 'exactly one of unique_by'),
        ('type = "list:str"', 'type = "list:str"\npositional = false', 'never false'),
        ('type = "int"', 'type = "int"\npositional = true', 'belongs to a list'),
    ],
    ids=['beside-unique-by', 'false', 'off-a-list'],
)
def test_a_misplaced_positional_is_refused_by_name(repo: Path, old: str, new: str, named: str) -> None:
    _edit(repo, S, old, new)
    with pytest.raises(IRSchemaError) as caught:
        load(repo)
    assert caught.value.code == 'IR-FIELD-SPEC'
    assert 'positional' in str(caught.value)
    assert named in str(caught.value)
    assert ' -- ' in str(caught.value), 'a refusal names its door after " -- "'

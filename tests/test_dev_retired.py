"""The layered retired-name registry (D625): its schema, its layers, its one refusal, its Rust table, its scan."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import retired
from dev_lab.dev.famtests.retirednames import RetiredSpelling, assert_no_retired_spelling, assert_rows_sound, hits

if TYPE_CHECKING:
    from pathlib import Path

_ROW = (
    '[[retired]]\nkind = "{kind}"\nold = "{old}"\nclass = "{cls}"\n{extra}since = "2026-12-07"\nscope = "{scope}"\n'
    'door = "use the successor"\n'
)


def _toml(path: Path, *rows: dict[str, str]) -> Path:
    path.write_text(
        '\n'.join(
            _ROW.format(
                kind=row.get('kind', 'public-name'),
                old=row['old'],
                cls=row.get('cls', 'baggage'),
                scope=row.get('scope', 'family'),
                extra=row.get('extra', ''),
            )
            for row in rows
        ),
        encoding='utf-8',
    )
    return path


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return _toml(
        tmp_path / 'base.toml',
        {'old': 'oldname', 'cls': 'renamed', 'extra': 'new = "newname"\n'},
        {'old': '--gone', 'kind': 'option', 'scope': 'tool deploy', 'cls': 'capability-dropped',
         'extra': 'ruling = "user ruling D1"' + chr(10)},
    )  # fmt: skip


def test_the_refusal_names_the_class_the_successor_and_the_door(base: Path) -> None:
    registry = retired.load(None, base=base)
    assert (
        registry.refusal('public-name', 'oldname') == '`oldname` is retired (renamed, now `newname`): use the successor'
    )
    assert registry.refusal('public-name', 'newname') is None
    assert registry.refusal('option', '--gone') is None, 'a scoped row is retired in its scope only'
    said = registry.refusal('option', '--gone', 'tool deploy')
    assert said == '`tool deploy --gone` is retired (capability-dropped, user ruling D1): use the successor'
    assert registry.refusals('option', ['--live', '--gone'], 'tool deploy') == [said]


def _lab(root: Path, name: str, *rows: dict[str, str]) -> Path:
    path = root / retired.LAB_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return _toml(path, *rows)


def test_a_lab_layers_its_rows_over_the_family_base(base: Path, tmp_path: Path) -> None:
    root = tmp_path / 'lab'
    root.mkdir()
    assert retired.load(root, base=base).rows == retired.load(None, base=base).rows, 'no lab layer: the base alone'
    _lab(root, 'lab.toml', {'old': 'labname'})
    registry = retired.load(root, base=base)
    assert registry.refusal('public-name', 'labname') is not None
    assert registry.refusal('public-name', 'oldname') is not None


def test_a_lab_layer_is_every_file_of_its_folder_read_as_one_registry(base: Path, tmp_path: Path) -> None:
    _lab(tmp_path, 'contracts.toml', {'old': 'contractname'})
    _lab(tmp_path, 'applications/machine.toml', {'old': 'machinename', 'scope': 'machine'})
    assert retired.lab_files(tmp_path) == (
        tmp_path / 'retired' / 'applications' / 'machine.toml',
        tmp_path / 'retired' / 'contracts.toml',
    ), 'every file under the folder, in path order'
    registry = retired.load(tmp_path, base=base)
    assert registry.refusal('public-name', 'contractname') is not None
    assert registry.refusal('public-name', 'machinename', 'machine') is not None


def test_a_kind_one_lab_file_declares_serves_every_lab_file(base: Path, tmp_path: Path) -> None:
    kinds = _lab(tmp_path, 'contracts.toml', {'old': 'contractname'})
    kinds.write_text('[kinds]\nwidget = "a widget name"\n\n' + kinds.read_text(encoding='utf-8'), encoding='utf-8')
    _lab(tmp_path, 'models.toml', {'old': 'oldwidget', 'kind': 'widget'})
    assert retired.load(tmp_path, base=base).refusal('widget', 'oldwidget') is not None


def test_a_kind_declared_in_two_lab_files_is_refused_naming_both(base: Path, tmp_path: Path) -> None:
    for name in ('a.toml', 'b.toml'):
        path = _lab(tmp_path, name, {'old': f'x{name[0]}'})
        path.write_text('[kinds]\nwidget = "a widget name"\n\n' + path.read_text(encoding='utf-8'), encoding='utf-8')
    with pytest.raises(retired.RegistryError, match=r'kind widget is declared in .*a\.toml and .*b\.toml'):
        retired.load(tmp_path, base=base)


def test_one_row_in_two_lab_files_is_refused_naming_both(base: Path, tmp_path: Path) -> None:
    _lab(tmp_path, 'a.toml', {'old': 'twice'})
    _lab(tmp_path, 'b.toml', {'old': 'twice'})
    with pytest.raises(retired.RegistryError, match=r'retire .*twice.* in .*a\.toml and .*b\.toml: keep one'):
        retired.load(tmp_path, base=base)


def test_a_root_registry_file_is_refused_with_its_door(base: Path, tmp_path: Path) -> None:
    _toml(tmp_path / 'retired.toml', {'old': 'labname'})
    with pytest.raises(retired.RegistryError, match=r'retired\.toml at the checkout root .* retired/<owner>\.toml'):
        retired.load(tmp_path, base=base)


def test_a_lab_restating_a_family_row_is_refused(base: Path, tmp_path: Path) -> None:
    _lab(tmp_path, 'lab.toml', {'old': 'oldname', 'cls': 'renamed', 'extra': 'new = "newname"\n'})
    with pytest.raises(retired.RegistryError, match='restates family row'):
        retired.load(tmp_path, base=base)


@pytest.mark.parametrize(
    ('row', 'cause'),
    [
        ({'old': 'x', 'kind': 'module'}, "kind 'module' is none of"),
        ({'old': 'x', 'cls': 'dropped'}, "class 'dropped' is none of"),
        ({'old': 'x', 'cls': 'renamed'}, 'names its successor'),
        ({'old': 'x', 'extra': 'new = "y"\n'}, 'only a renamed row'),
        ({'old': 'x', 'cls': 'capability-dropped', 'extra': 'ruling = "we felt like it"\n'}, 'cites the user ruling'),
        ({'old': 'x', 'extra': 'colour = "red"\n'}, 'unknown key'),  # spelling-ignore-line: a foreign key on purpose
    ],
)
def test_a_malformed_row_is_refused_with_its_cause_and_door(tmp_path: Path, row: dict[str, str], cause: str) -> None:
    with pytest.raises(retired.RegistryError, match=re.escape(cause)) as refused:
        retired.load(None, base=_toml(tmp_path / 'bad.toml', row))
    assert 'D625' in str(refused.value), 'the door names the schema'


def test_a_duplicate_row_is_refused(tmp_path: Path) -> None:
    with pytest.raises(retired.RegistryError, match='keep one'):
        retired.load(None, base=_toml(tmp_path / 'dup.toml', {'old': 'x'}, {'old': 'x'}))


def test_the_rust_table_carries_every_row_and_the_lookup(base: Path, tmp_path: Path) -> None:
    registry = retired.load(None, base=base)
    text = retired.rust_table(registry)
    assert f'pub static RETIRED: [Retired; {len(registry.rows)}]' in text
    assert text.count('    Retired { kind: ') == len(registry.rows)
    assert "pub fn refusal(kind: &str, scope: &str, old: &str) -> Option<&'static str>" in text
    assert '"`oldname` is retired (renamed, now `newname`): use the successor"' in text
    out = tmp_path / 'retired.rs'
    assert retired.main(['rust', '--out', str(out)]) == 0
    assert out.read_text(encoding='utf-8') == retired.rust_table(retired.family())


def test_a_quote_in_a_row_is_escaped_for_rust(tmp_path: Path) -> None:
    text = retired.rust_table(retired.load(None, base=_toml(tmp_path / 'q.toml', {'old': 'say \\"hi\\"'})))
    assert 'old: "say \\"hi\\""' in text


def test_the_scan_matches_a_word_and_names_the_successor(base: Path, tmp_path: Path) -> None:
    """PLANTED CONTROL: found in prose, any case; not inside a longer word; the scoped row as its phrase."""
    registry = retired.load(None, base=base)
    assert [row.old for row in hits(registry, 'the OldName stays')] == ['oldname']
    assert hits(registry, 'oldnames and xoldname') == []
    assert [row.old for row in hits(registry, 'run tool deploy --gone')] == ['--gone']
    assert hits(registry, 'run deploy --gone') == []
    live, exempt = tmp_path / 'live.py', tmp_path / 'registry.toml'
    live.write_text('oldname()\n', encoding='utf-8')
    exempt.write_text('oldname\n', encoding='utf-8')
    with pytest.raises(RetiredSpelling, match='now `newname`') as found:
        assert_no_retired_spelling(registry, [live, exempt], exempt=[exempt])
    assert str(exempt) not in str(found.value)


def test_a_renamed_row_whose_successor_is_said_nowhere_is_refused(base: Path) -> None:
    row = retired.load(None, base=base).rows[0]
    assert_rows_sound(row, 'call newname()')
    with pytest.raises(RetiredSpelling, match='said nowhere'):
        assert_rows_sound(row, 'nothing here')


# ---- the widened schema: several kinds and successors, proposed rows, match modes, lab kinds, meta (D625) ----

_WIDE = """
[kinds]
case_key = "a key of a case file"
case_value = "a key = value of a case file"
cli = "a typed command line"
term = "a vocabulary word"

[[retired]]
kind = ["term", "case_value"]
old = "dynamic"
class = "renamed"
new = ["small_strain", "finite_strain"]
door = "pick the strain model"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_key"
match = "suffix"
old = "models.regime"
class = "renamed"
new = "models.<name>.formulation"
door = "declare the formulation"
since = "2026-12-01"
scope = "family"
meta = {origin = "old"}

[[retired]]
kind = "case_key"
match = "suffix"
old = "[[leg]].disc"
class = "baggage"
door = "delete it"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_key"
match = "suffix"
old = "<node>.n_tooth"
class = "renamed"
new = "design.strata.<node>.count"
door = "write design.strata.<node>.count"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_key"
match = "suffix"
old = "<node>.count"
class = "renamed"
new = "design.strata.<node>.count"
door = "write design.strata.<node>.count"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_value"
match = "suffix"
old = "solver.legacy"
class = "baggage"
door = "delete it"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_key"
match = "suffix"
old = "call_timeout"
class = "renamed"
new = "--set run_policy.vendor.call_timeout"
door = "set it per run"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_key"
match = "glob"
old = "*_mm"
class = "baggage"
door = "the unit lives in the value"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_key"
match = "glob"
old = "*_min"
class = "baggage"
spares = "extremes"
door = "minimum_<term>"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_value"
match = "key-value"
old = "solver.mode = \\"direct\\""
class = "renamed"
new = "solver.mode = \\"lu\\""
door = "write lu"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "case_value"
match = "key-value"
old = "operations.axis = \\"<frame>.radial\\""
class = "renamed"
new = "<frame>.radius"
door = "write <frame>.radius"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "cli"
match = "cli"
old = "app deck"
class = "renamed"
new = "app case"
door = "use case"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "cli"
match = "cli"
old = "app material list --view material_sources"
class = "renamed"
new = "app material list --view sources"
door = "use sources"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "cli"
match = "cli"
old = "--leg"
class = "renamed"
new = "--select"
door = "use --select"
since = "2026-12-01"
scope = "family"

[[retired]]
kind = "cli"
match = "cli"
old = "app model"
class = "baggage"
status = "proposed"
door = "the case actions"
since = "2026-12-01"
scope = "family"
"""


@pytest.fixture
def wide(tmp_path: Path) -> retired.Registry:
    base = tmp_path / 'base.toml'
    base.write_text(_WIDE, encoding='utf-8')
    return retired.load(None, base=base, spares={'extremes': {'radius_min'}})


def test_a_row_retires_several_kinds_and_names_several_successors(wide: retired.Registry) -> None:
    said = '`dynamic` is retired (renamed, now `small_strain` / `finite_strain`): pick the strain model'
    assert wide.refusal('term', 'dynamic') == said
    assert wide.refusal('case_value', 'dynamic') == said
    assert wide.rows_in('term', 'family')[0].new == ('small_strain', 'finite_strain')


def test_a_lab_declared_kind_loads_and_an_undeclared_one_is_refused(tmp_path: Path) -> None:
    with pytest.raises(retired.RegistryError, match="kind 'case_key' is none of"):
        retired.load(None, base=_toml(tmp_path / 'k.toml', {'old': 'x', 'kind': 'case_key'}))
    (tmp_path / 'f.toml').write_text('[kinds]\nfield = "again"\n', encoding='utf-8')
    with pytest.raises(retired.RegistryError, match='already a family kind'):
        retired.load(None, base=tmp_path / 'f.toml')


def test_a_proposed_row_loads_and_refuses_nothing(wide: retired.Registry) -> None:
    assert wide.hit('cli', 'app model admit') is None
    assert all(row.status == 'ruled' for row in wide.rows_in('cli', 'family'))
    assert any(row.status == 'proposed' for row in wide.rows)


def test_a_suffix_row_matches_the_end_of_a_key_path(wide: retired.Registry) -> None:
    found = wide.hit('case_key', 'models.planar.models.regime')
    assert found is not None
    assert found.row.old == 'models.regime'
    assert '`models.<name>.formulation`' in found.refusal
    assert wide.hit('case_key', 'models.regime_count') is None, 'whole segments, never a word of one'
    assert wide.hit('case_key', 'leg.disc') is not None
    assert wide.hit('case_key', 'design.leg.disc') is None, '[[x]] anchors at the root'


def test_a_placeholder_binds_into_the_successor_and_a_door_path_is_live(wide: retired.Registry) -> None:
    found = wide.hit('case_key', 'design.rotor.n_tooth')
    assert found is not None
    assert found.bindings == {'<node>': 'rotor'}
    assert '`design.strata.rotor.count`' in found.refusal
    assert 'write design.strata.rotor.count' in found.refusal
    assert wide.hit('case_key', 'run_policy.vendor.call_timeout') is None, 'the --set door stays writable'
    assert wide.hit('case_key', 'vendor.call_timeout') is not None


def test_a_placeholder_successor_is_a_live_door(wide: retired.Registry) -> None:
    assert wide.hit('case_key', 'design.strata.rotor.count') is None, 'the door, <node> one segment'
    found = wide.hit('case_key', 'design.rotor.count')
    assert found is not None
    assert found.bindings == {'<node>': 'rotor'}


def test_a_placeholder_successor_is_live_on_a_path_that_drops_keyed_names(wide: retired.Registry) -> None:
    # A lab whose key walker drops a keyed table's name writes `design.strata.rotor.count` as `design.strata.count`.
    assert wide.hit('case_key', 'design.strata.count') is None, 'the door, <node> dropped as the walker drops it'
    assert wide.hit('case_key', 'plan.count') is not None, 'the old spelling stays refused'


def test_a_leading_placeholder_successor_is_not_dropped(tmp_path: Path) -> None:
    # A keyed table always sits under a named parent: dropping a leading `<node>` would make the old spelling its
    # own door (`total.count` moved under a node would never refuse).
    base = tmp_path / 'lead.toml'
    base.write_text(
        '[kinds]\ncase_key = "a key of a case file"\n\n'
        '[[retired]]\nkind = "case_key"\nmatch = "suffix"\nold = "total.count"\nclass = "renamed"\n'
        'new = "<node>.total.count"\ndoor = "write <node>.total.count"\nsince = "2026-12-01"\nscope = "family"\n',
        encoding='utf-8',
    )
    registry = retired.load(None, base=base)
    assert registry.hit('case_key', 'rotor.total.count') is None, 'the door, <node> one segment'
    assert registry.hit('case_key', 'total.count') is not None, 'the old spelling stays refused'


def test_a_value_boundary_also_judges_its_key_in_one_call(wide: retired.Registry) -> None:
    found = wide.hit('case_value', 'case.solver.legacy', value='anything')
    assert found is not None
    assert found.row.old == 'solver.legacy'
    direct = wide.hit('case_value', 'case.solver.mode', value='direct')
    assert direct is not None
    assert direct.row.match == 'key-value', 'a key-value row answers first'
    assert wide.hit('case_value', 'case.solver.mode', value='lu') is None


def test_a_glob_row_matches_a_segment_and_spares_its_named_set(wide: retired.Registry) -> None:
    assert wide.hit('case_key', 'design.slot_width_mm') is not None
    assert wide.hit('case_key', 'design.width') is None
    assert wide.hit('case_key', 'axis.angle_min') is not None
    assert wide.hit('case_key', 'axis.radius_min') is None, 'spared: an extreme'


def test_an_unbound_spares_set_is_refused_at_load(tmp_path: Path) -> None:
    (tmp_path / 'b.toml').write_text(_WIDE, encoding='utf-8')
    with pytest.raises(retired.RegistryError, match="spares 'extremes' is not bound"):
        retired.load(None, base=tmp_path / 'b.toml')


def test_a_key_value_row_matches_the_value_at_its_key(wide: retired.Registry) -> None:
    assert wide.hit('case_value', 'case.solver.mode', value='direct') is not None
    assert wide.hit('case_value', 'case.solver.mode', value='lu') is None
    assert wide.hit('case_value', 'case.solver.kind', value='direct') is None
    found = wide.hit('case_value', 'operations.axis', value=['cyl.z', 'cyl.radial'])
    assert found is not None, 'a list is judged element by element'
    assert '`cyl.radius`' in found.refusal
    assert wide.hit('case_value', 'operations.axis', value='cyl.radius') is None


def test_a_cli_row_matches_the_longest_prefix_then_a_flag_value_then_a_flag(wide: retired.Registry) -> None:
    deck = wide.hit('cli', 'app deck solve cases/x')
    assert deck is not None
    assert deck.row.old == 'app deck'
    view = wide.hit('cli', 'app material list --view=material_sources')
    assert view is not None
    assert view.row.new == ('app material list --view sources',)
    leg = wide.hit('cli', 'app case run cases/x --leg 2')
    assert leg is not None
    assert leg.row.old == '--leg'
    assert wide.hit('cli', 'app case run --select 2') is None


def test_meta_is_carried_opaque_and_a_non_string_meta_is_refused(wide: retired.Registry, tmp_path: Path) -> None:
    assert dict(wide.rows_in('case_key', 'family')[0].meta) == {'origin': 'old'}
    with pytest.raises(retired.RegistryError, match='meta'):
        retired.load(None, base=_toml(tmp_path / 'm.toml', {'old': 'x', 'extra': 'meta = {n = 1}\n'}))


@pytest.mark.parametrize(
    ('extra', 'cause'),
    [
        ('status = "maybe"\n', "status 'maybe' is none of"),
        ('match = "regex"\n', "match 'regex' is none of"),
        ('match = "key-value"\n', 'a key-value row spells `<key> = <value>`'),
        ('spares = "extremes"\n', 'only a glob row spares'),
    ],
)
def test_a_malformed_wide_row_is_refused(tmp_path: Path, extra: str, cause: str) -> None:
    with pytest.raises(retired.RegistryError, match=re.escape(cause)):
        retired.load(None, base=_toml(tmp_path / 'bad.toml', {'old': 'x', 'extra': extra}))


def test_a_placeholder_written_twice_is_refused(tmp_path: Path) -> None:
    with pytest.raises(retired.RegistryError, match='written twice'):
        retired.load(None, base=_toml(tmp_path / 'p.toml', {'old': '<a>.<a>', 'extra': 'match = "suffix"\n'}))


def test_the_scan_skips_proposed_glob_and_placeholder_rows(wide: retired.Registry) -> None:
    said = {row.old for row in hits(wide, 'app model; x_mm; <node>.n_tooth; models.regime')}
    assert said == {'models.regime'}


def test_a_proposed_rows_successor_need_not_live_yet(wide: retired.Registry) -> None:
    proposed = next(row for row in wide.rows if row.status == 'proposed')
    assert_rows_sound(proposed, '')
    templated = next(row for row in wide.rows if row.old == '<node>.n_tooth')
    assert_rows_sound(templated, 'design.strata.stator.count')


def test_the_rust_table_carries_match_and_status(wide: retired.Registry) -> None:
    text = retired.rust_table(wide)
    assert 'matching: "suffix"' in text
    assert 'status: "proposed"' in text
    assert 'r.matching == "exact" && r.status == "ruled"' in text

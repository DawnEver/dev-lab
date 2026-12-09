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


def test_a_lab_layers_its_rows_over_the_family_base(base: Path, tmp_path: Path) -> None:
    root = tmp_path / 'lab'
    root.mkdir()
    assert retired.load(root, base=base).rows == retired.load(None, base=base).rows, 'no lab file: the base alone'
    _toml(root / retired.LAB_FILE, {'old': 'labname'})
    registry = retired.load(root, base=base)
    assert registry.refusal('public-name', 'labname') is not None
    assert registry.refusal('public-name', 'oldname') is not None


def test_a_lab_restating_a_family_row_is_refused(base: Path, tmp_path: Path) -> None:
    _toml(tmp_path / retired.LAB_FILE, {'old': 'oldname', 'cls': 'renamed', 'extra': 'new = "newname"\n'})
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

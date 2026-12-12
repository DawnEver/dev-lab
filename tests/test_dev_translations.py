"""The controls for :mod:`dev_lab.dev.translations` -- the scanner, the ranges, the exemptions and the ratchet.

Planted violations through the REAL scanner, in both directions (a clean file, an exempt file, a
binary file). The scan of a repo's OWN tracked files is not here: it is the always-on family row
:mod:`dev_lab.dev.famtests.alwayson`, which every repo installing dev-lab runs, this one included.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

import pytest

from dev_lab.dev.translations import (
    CJK_RANGES,
    EXEMPT_PREFIXES,
    LANGUAGE_SCRIPTS,
    SCRIPT_RANGES,
    Occurrence,
    Translations,
    Twin,
    UnknownLanguage,
    VacuousScan,
    assert_floor,
    char_class,
    declared_translations,
    exempted,
    find_cjk,
    forbidden_ranges,
    is_cjk,
    language_scripts,
    non_ascii_distance,
    orphaned_translations,
    ratchet,
    remedy,
    scan_files,
    scan_non_ascii,
    translation_twin,
    twin_shaped_tag,
)


def test_is_cjk_matches_each_declared_range_and_nothing_else() -> None:
    for lo, hi in CJK_RANGES:
        assert is_cjk(chr(lo))
        assert is_cjk(chr(hi))
    assert not is_cjk('a')
    assert not is_cjk('-')
    assert not is_cjk('—')  # an em dash: ordinary family prose, never a violation


def test_find_cjk_locates_line_and_column_one_based() -> None:
    han1, han2 = chr(0x4E2D), chr(0x6587)
    text = f'clean line\nsecond line has {han1}{han2} in it\n'
    found = find_cjk(text)
    assert found == ((2, 17, han1), (2, 18, han2)), found


def test_an_escape_sequence_is_ascii_source_and_passes(tmp_path: Path) -> None:
    r"""The remedy for a test that must PLANT a CJK literal: write it as \\uXXXX, not the character.

    ``naming.assert_ascii('\\u76f8_br01')`` runs against the real character at runtime while its
    SOURCE is eight ASCII characters -- this scanner reads the file as written, never a decoded
    runtime string, so the escape sequence contains no code point in :data:`CJK_RANGES` and passes.
    """
    escaped = tmp_path / 'test_naming.py'
    body = "assert_ascii('\\u76f8_br01')  # non-ASCII at runtime, ASCII in source\n"
    escaped.write_text(body, encoding='utf-8')
    scan = scan_files((escaped,), root=tmp_path)
    assert scan.occurrences == ()
    assert scan.files_read == 1


def test_exempted_matches_the_declared_prefixes_and_nothing_wider() -> None:
    assert exempted('attic/motor_solver/old.py')
    assert exempted('archived/thing.py')
    assert not exempted('src/dev_lab/dev/translations.py')
    assert EXEMPT_PREFIXES == ('attic/', '/archived/')


def test_memory_and_tasks_are_english_only_d26(tmp_path: Path) -> None:
    """D26 (user, 2026-11-17): `.claude/memory/` lost its exemption, at any depth."""
    assert not exempted('.claude/memory/2026/09/16/x.md')
    assert not exempted('src/pkg/.claude/memory/x.md')
    memory = tmp_path / '.claude' / 'memory' / 'note.md'
    memory.parent.mkdir(parents=True)
    memory.write_text(chr(0x4E2D) + '\n', encoding='utf-8')
    attic = tmp_path / 'attic' / 'old.md'
    attic.parent.mkdir(parents=True)
    attic.write_text(chr(0x4E2D) + '\n', encoding='utf-8')
    scan = scan_files((memory, attic), root=tmp_path)
    assert [o.path for o in scan.occurrences] == ['.claude/memory/note.md']
    assert scan.exempted == ('attic/old.md',)
    refusal = ratchet(scan.occurrences, ())[0]
    assert '(user, translated)' in refusal, 'the refusal must name how to translate a quoted ruling'
    assert '[tool.dev_lab.translations]' in refusal, 'the refusal must name the declaration door'
    assert 'move the content under .claude/memory' not in refusal


def test_dated_memory_before_the_cutoff_is_history(tmp_path: Path) -> None:
    """User ruling 2026-12-06 (option A, D26 stands): dated memory before the cutoff is history, not scanned."""
    planted = {
        '.claude/memory/2026/11/23/old.md': False,  # before the cutoff: immutable history, passes
        '.claude/memory/2026/11/24/new.md': True,  # on the cutoff: English only, refused
        '.claude/memory/2026/12/01/new.md': True,  # after it: refused
        'src/pkg/mod.py': True,  # source: refused
    }
    paths = []
    for name in planted:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(chr(0x4E2D) + '\n', encoding='utf-8')
        paths.append(path)
    scan = scan_files(paths, root=tmp_path)
    assert sorted({o.path for o in scan.occurrences}) == sorted(name for name, refused in planted.items() if refused)
    assert scan.exempted == ('.claude/memory/2026/11/23/old.md',)
    assert '.claude/memory/2026/11/23/old.md' not in scan_non_ascii(paths, root=tmp_path).by_file


def test_exempted_matches_a_nested_directory_and_not_a_nested_lookalike() -> None:
    assert exempted('src/consumer_a/hamilton/attic/x.md')
    assert exempted('src/pkg/attic/old.py')
    assert not exempted('src/pkg/notattic/x.py')
    assert not exempted('src/lab_commons/attic_style/x.py')


def test_a_planted_violation_and_a_planted_clean_file_are_told_apart(tmp_path: Path) -> None:
    """THE PLANTED CONTROL, both directions, through the REAL scanner."""
    dirty = tmp_path / 'dirty.py'
    dirty.write_text('x = 1  # ' + chr(0x4E2D) + chr(0x6587) + '\n', encoding='utf-8')
    clean = tmp_path / 'clean.py'
    clean.write_text('x = 1  # ascii only, an em dash -- and nothing else\n', encoding='utf-8')
    memory = tmp_path / '.claude' / 'memory' / 'note.md'
    memory.parent.mkdir(parents=True)
    memory.write_text(chr(0x4E2D) + chr(0x6587) + ' lives here and is exempt\n', encoding='utf-8')

    scan = scan_files(
        (dirty, clean, tmp_path / '.claude/memory/note.md'),
        exempt_prefixes=('.claude/memory/',),
        root=tmp_path,
    )
    assert [o.path for o in scan.occurrences] == ['dirty.py', 'dirty.py']
    assert scan.exempted == ('.claude/memory/note.md',)
    assert scan.files_read == 2, 'the exempt file must not count towards files_read'


def test_a_nested_exemption_directory_is_recognized_and_a_nested_lookalike_is_not(tmp_path: Path) -> None:
    """MEASURED on consumer-a: `.claude/memory/` and `attic/` are not only root directories.

    A root-prefix-only match reported 47,521 CJK characters under `src/consumer_a/**` that were all
    inside NESTED memory files (`src/consumer_a/hamilton/.claude/memory/x.md`). Both directions are
    planted here: a nested memory file and a nested `attic/` file are exempt, while a nested file
    that merely starts with the same letters (`notattic/`) is still caught.
    """
    nested_memory = tmp_path / 'src' / 'consumer_a' / 'hamilton' / 'attic' / 'note.md'
    nested_memory.parent.mkdir(parents=True)
    nested_memory.write_text(chr(0x4E2D) + chr(0x6587) + ' nested and exempt\n', encoding='utf-8')

    nested_attic = tmp_path / 'src' / 'pkg' / 'attic' / 'old.py'
    nested_attic.parent.mkdir(parents=True)
    nested_attic.write_text('x = 1  # ' + chr(0x4E2D) + '\n', encoding='utf-8')

    lookalike = tmp_path / 'src' / 'pkg' / 'notattic' / 'x.py'
    lookalike.parent.mkdir(parents=True)
    lookalike.write_text('x = 1  # ' + chr(0x6587) + '\n', encoding='utf-8')

    scan = scan_files((nested_memory, nested_attic, lookalike), root=tmp_path)
    assert scan.exempted == (
        'src/consumer_a/hamilton/attic/note.md',
        'src/pkg/attic/old.py',
    )
    assert [o.path for o in scan.occurrences] == ['src/pkg/notattic/x.py']
    assert scan.files_read == 1, 'only the lookalike is real source; both exemptions must not be read'


def test_a_binary_file_is_named_undecodable_not_silently_clean(tmp_path: Path) -> None:
    binary = tmp_path / 'blob.bin'
    binary.write_bytes(b'\xff\xfe\x00\x01')
    scan = scan_files((binary,), root=tmp_path)
    assert scan.undecodable == ('blob.bin',)
    assert scan.occurrences == ()
    assert scan.files_read == 0, 'an undecodable file was never read as text'


def test_the_ratchet_refuses_both_an_undeclared_hit_and_an_orphaned_declaration() -> None:
    found = (Occurrence('dirty.py', 1, 10, chr(0x4E2D)),)
    undeclared = ratchet(found, frozenset())
    assert len(undeclared) == 1
    assert undeclared[0].startswith('UNDECLARED CJK -- dirty.py:1:')

    orphaned = ratchet((), frozenset({'gone.py'}))
    assert orphaned == (
        (
            "ORPHANED CJK declaration 'gone.py' -- no CJK remains in this file; remove it from the "
            'declared set in this same commit.'
        ),
    )

    assert ratchet(found, frozenset({'dirty.py'})) == ()


def test_remedy_names_the_file_line_and_code_point_and_is_itself_cjk_free() -> None:
    line = remedy(Occurrence('a.py', 3, 5, chr(0x4E2D)))
    assert 'a.py:3' in line
    assert 'U+4E2D' in line
    for lo, hi in CJK_RANGES:
        assert not any(lo <= ord(char) <= hi for char in line)


def test_an_undeclared_twin_names_the_language_line_to_add() -> None:
    """A repo adopting the table has `.zh.md` twins and no `languages`: the door is the exact config line."""
    line = remedy(Occurrence('docs/guide.zh.md', 2, 1, chr(0x4E2D)))
    assert 'docs/guide.zh.md:2' in line
    assert '[tool.dev_lab.translations] languages = ["zh"]' in line
    plain = remedy(Occurrence('docs/guide.md', 2, 1, chr(0x4E2D)))
    assert 'languages = ["' not in plain.split('declared in the repo', maxsplit=1)[0]


@pytest.mark.parametrize(
    ('name', 'tag'),
    [('a/b.zh.md', 'zh'), ('b.zh-Hant.json', 'zh-Hant'), ('b.fr.toml', 'fr'), ('b.md', ''), ('b.py.md', ''),
     ('a/.zh.md', ''), ('b.zh.py', '')],
)  # fmt: skip
def test_twin_shaped_tag_reads_the_shape_only(name: str, tag: str) -> None:
    assert twin_shaped_tag(name) == tag


def test_assert_floor_refuses_a_scan_that_read_too_little() -> None:
    with pytest.raises(VacuousScan):
        assert_floor(0, 1, 'CJK')
    assert_floor(5, 1, 'CJK')  # does not raise


def _walk_every_character(
    text: str, ranges: Collection[tuple[int, int]] = CJK_RANGES
) -> tuple[tuple[int, int, str], ...]:
    """The pre-prefilter implementation, kept as the CONTROL the fast path is judged against.

    This is the per-character walk `find_cjk` used before the derived-class prefilter landed,
    reproduced here rather than imported so the equivalence test compares two INDEPENDENT answers.
    If it is ever edited to match a new `find_cjk`, the test below stops proving anything -- it is
    the OLD behavior on purpose.
    """
    found: list[tuple[int, int, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        found.extend((line_no, col, char) for col, char in enumerate(line, start=1) if is_cjk(char, ranges))
    return tuple(found)


def test_the_prefilter_skips_work_without_changing_one_reported_occurrence(tmp_path: Path) -> None:
    """THE EQUIVALENCE PROOF: every case the two implementations must agree about, planted at once.

    The plant is a corpus of four files -- CJK at a known line and column, an EXEMPT file that still
    carries CJK, an UNDECODABLE file, and a CLEAN file -- because the fast path's whole risk is that
    it returns the empty tuple for something the walk would have reported.

    THE FLOOR COMES FIRST: the control is asserted to FIND the plant, at the exact line and column,
    before the two answers are compared. Without it, an equality between two empty tuples would read
    as success and the prefilter could be skipping everything.
    """
    han, full_width_a = chr(0x4E2D), chr(0xFF21)
    dirty = tmp_path / 'dirty.py'
    dirty.write_text(f'clean first line\nx = 1  # {han}{full_width_a}\n', encoding='utf-8')
    exempt = tmp_path / 'attic' / 'note.md'
    exempt.parent.mkdir(parents=True)
    exempt.write_text(f'{han} is allowed to live here\n', encoding='utf-8')
    undecodable = tmp_path / 'blob.bin'
    undecodable.write_bytes(b'\xff\xfe\x00\x01')
    clean = tmp_path / 'clean.py'
    clean.write_text('x = 1  # ascii only, an em dash -- and nothing else\n', encoding='utf-8')

    # THE FLOOR: the control finds the plant, so the equality below is not two empty answers agreeing.
    control = _walk_every_character(dirty.read_text(encoding='utf-8'))
    assert control == ((2, 10, han), (2, 11, full_width_a)), control
    assert _walk_every_character(exempt.read_text(encoding='utf-8')) == ((1, 1, han),)
    assert _walk_every_character(clean.read_text(encoding='utf-8')) == ()

    for planted in (dirty, exempt, clean):
        text = planted.read_text(encoding='utf-8')
        assert find_cjk(text) == _walk_every_character(text), planted.name

    scan = scan_files((dirty, exempt, clean, undecodable), root=tmp_path)
    assert scan.occurrences == (Occurrence('dirty.py', 2, 10, han), Occurrence('dirty.py', 2, 11, full_width_a))
    assert scan.exempted == ('attic/note.md',)
    assert scan.undecodable == ('blob.bin',)
    assert scan.files_read == 2


def test_the_prefilter_agrees_with_the_control_on_every_declared_range_and_line_boundary() -> None:
    r"""The endpoints of every range, and the line boundaries `splitlines()` counts but `\n` does not.

    A regex class is built from the SAME `CJK_RANGES`, so the endpoints are where a derived class and
    a comparison would first disagree if either were off by one. The boundary characters matter
    because the detailed pass still uses `splitlines()` to number lines: a form feed or `\u2028` ends
    a line for it, and a prefilter that numbered lines any other way would shift every column after it.
    """
    for lo, hi in CJK_RANGES:
        for point in (lo - 1, lo, lo + 1, hi - 1, hi, hi + 1):
            text = f'a{chr(point)}b'
            assert find_cjk(text) == _walk_every_character(text), hex(point)

    han = chr(0x4E2D)
    for boundary in ('\n', '\r\n', '\r', '\x0b', '\x0c', '\x1c', '\x85', chr(0x2028)):
        text = f'first{boundary}second {han} here'
        assert find_cjk(text) == _walk_every_character(text), repr(boundary)


def test_a_custom_range_set_still_drives_the_derived_pattern() -> None:
    """The prefilter is derived from the ARGUMENT, not from the module constant.

    A caller passing narrower ranges must get the narrower answer -- if the fast path had been built
    from `CJK_RANGES` unconditionally, this is the call that would silently over-report.
    """
    han, hiragana = chr(0x4E2D), chr(0x3042)
    text = f'{han}{hiragana}'
    narrow = ((0x4E00, 0x9FFF),)
    assert find_cjk(text, narrow) == _walk_every_character(text, narrow) == ((1, 1, han),)
    assert find_cjk(text, [(0x3040, 0x309F)]) == ((1, 2, hiragana),)


def test_archived_is_exempt_only_at_the_repo_root(tmp_path: Path) -> None:
    """THE PLANTED CONTROL for the 2026-09-23 anchoring: `archived/f.py` is exempt, `x/archived/f.py` NOT.

    Driven through the REAL scanner over a real tree, both directions at once, so a regression to the
    old segment match (which exempted both) reds here rather than opening an island nobody declared.
    """
    han = chr(0x4E2D)
    root_archived = tmp_path / 'archived' / 'f.py'
    nested_archived = tmp_path / 'x' / 'archived' / 'f.py'
    for path in (root_archived, nested_archived):
        path.parent.mkdir(parents=True)
        path.write_text(f'x = 1  # {han}\n', encoding='utf-8')
    assert exempted('archived/f.py')
    assert not exempted('x/archived/f.py')
    scan = scan_files((root_archived, nested_archived), root=tmp_path)
    assert scan.exempted == ('archived/f.py',)
    assert [o.path for o in scan.occurrences] == ['x/archived/f.py']


_ZH = Translations(languages=('zh',))
_MANY = Translations(languages=('zh', 'zh-Hant', 'fr', 'ja'), roots=('docs-src',))
_HAN, _KANA, _HANGUL, _CYRILLIC, _E_ACUTE = chr(0x4E2D), chr(0x3072), chr(0xD55C), chr(0x0416), chr(0x00E9)


def _tree(root: Path, files: dict[str, str]) -> list[Path]:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')
    return sorted(p for p in root.rglob('*') if p.is_file())


def test_a_translation_is_judged_in_its_language_only_beside_its_english_source(tmp_path: Path) -> None:
    """TRANSLATION-HAS-ITS-SOURCE, both directions: a `.zh.md` beside its `.md` passes, an orphan is English."""
    files = {'docs/page.md': 'the English source of truth\n', 'docs/page.zh.md': f'{_HAN}\n'}
    scan = scan_files(_tree(tmp_path, {**files, 'docs/lonely.zh.md': f'{_HAN}\n'}), root=tmp_path, translations=_ZH)
    assert [(o.path, o.language) for o in scan.occurrences] == [('docs/lonely.zh.md', '')]
    problems = orphaned_translations(('docs/page.md', 'docs/page.zh.md', 'docs/lonely.zh.md'), _ZH)
    assert len(problems) == 1
    assert "'docs/lonely.zh.md'" in problems[0]
    assert "'docs/lonely.md'" in problems[0], 'the refusal must name the source to add -- the remedy'
    assert orphaned_translations(('docs/page.md', 'docs/page.zh.md'), _ZH) == ()


def test_locale_data_is_a_translation_only_beside_its_source_d26(tmp_path: Path) -> None:
    """D26: `.zh.json` / `.zh.toml` are translations too -- judged in zh beside their source, refused orphaned."""
    files = {'ui.json': '{}\n', 'ui.zh.json': f'{_HAN}\n', 'lone.zh.json': f'{_HAN}\n', 'lone.zh.toml': f'{_HAN}\n'}
    scan = scan_files(_tree(tmp_path, files), root=tmp_path, translations=_ZH)
    assert [o.path for o in scan.occurrences] == ['lone.zh.json', 'lone.zh.toml']
    problems = orphaned_translations(files, _ZH)
    assert len(problems) == 2
    assert "'lone.json'" in problems[0]
    assert "'lone.toml'" in problems[1]


def test_the_twin_names_the_source_and_language_for_every_declared_tag() -> None:
    assert translation_twin('a/b.zh.md', _MANY) == Twin('a/b.md', 'zh')
    assert translation_twin('a/b.zh-Hant.md', _MANY) == Twin('a/b.md', 'zh-Hant')
    assert translation_twin('c.fr.toml', _MANY) == Twin('c.toml', 'fr')
    assert translation_twin('ui.ja.json', _MANY) == Twin('ui.json', 'ja')
    assert translation_twin('docs-src/fr/guide/a.md', _MANY) == Twin('docs-src/guide/a.md', 'fr')
    assert translation_twin('docs-src/zh-Hant/a.md', _MANY) == Twin('docs-src/a.md', 'zh-Hant')
    assert translation_twin('a/b.de.md', _MANY) is None, 'an undeclared tag is no translation'
    assert translation_twin('a/b.zh.yaml', _MANY) is None
    assert translation_twin('a/.zh.md', _MANY) is None
    assert translation_twin('a/b.md', _MANY) is None
    assert translation_twin('a/b.zh.md', Translations()) is None, 'nothing declared, nothing translated'


@pytest.mark.parametrize(
    ('tag', 'native', 'foreign'),
    [
        ('zh', _HAN, _KANA),
        ('zh-Hant', _HAN, _HANGUL),
        ('fr', _E_ACUTE, _HAN),
        ('ja', _HAN + _KANA, _CYRILLIC),
    ],
)
def test_a_translation_carries_its_own_script_and_is_refused_another(
    tmp_path: Path, tag: str, native: str, foreign: str
) -> None:
    good, bad = f'good.{tag}.md', f'bad.{tag}.md'
    files = {'good.md': 'x\n', good: f'ok {native} \u2014\n', 'bad.md': 'x\n', bad: f'{native}\n{foreign}\n'}
    scan = scan_files(_tree(tmp_path, files), root=tmp_path, translations=_MANY)
    assert [(o.path, o.line, o.language) for o in scan.occurrences] == [(bad, 2, tag)]
    refusal = remedy(scan.occurrences[0])
    assert f'outside the script of this {tag!r} translation' in refusal
    assert refusal.isascii()


def test_a_page_under_a_declared_root_is_judged_in_its_tag(tmp_path: Path) -> None:
    files = {'docs-src/a.md': 'x\n', 'docs-src/fr/a.md': f'{_E_ACUTE}\n', 'docs-src/zh/a.md': f'{_HAN}{_CYRILLIC}\n'}
    scan = scan_files(_tree(tmp_path, files), root=tmp_path, translations=_MANY)
    assert [(o.path, o.char) for o in scan.occurrences] == [('docs-src/zh/a.md', _CYRILLIC)]


def test_an_undeclared_tag_is_english_source(tmp_path: Path) -> None:
    files = {'a.md': 'x\n', 'a.de.md': f'{_E_ACUTE}\n', 'b.md': 'x\n', 'b.zh.md': f'{_HAN}\n'}
    scan = scan_files(_tree(tmp_path, files), root=tmp_path, translations=Translations(languages=('fr',)))
    assert [(o.path, o.language) for o in scan.occurrences] == [('b.zh.md', '')]
    assert orphaned_translations(files, Translations(languages=('fr',))) == ()


def test_a_tag_with_no_script_mapping_is_refused_naming_the_table() -> None:
    with pytest.raises(UnknownLanguage, match=r'LANGUAGE_SCRIPTS'):
        Translations(languages=('tlh',))
    with pytest.raises(UnknownLanguage, match=r'LANGUAGE_SCRIPTS'):
        Translations(languages=('zh/x',))
    assert language_scripts('fr-CA') == ('Latin',)
    assert forbidden_ranges('') == CJK_RANGES


def test_the_cjk_ranges_are_the_union_of_han_kana_and_hangul() -> None:
    assert set(CJK_RANGES) == {span for s in ('Han', 'Kana', 'Hangul') for span in SCRIPT_RANGES[s]}
    assert set(LANGUAGE_SCRIPTS['ja']) == {'Han', 'Kana'}


def test_the_table_is_read_and_its_retired_spelling_refused(tmp_path: Path) -> None:
    manifest = '[tool.dev_lab.translations]\nlanguages = ["zh", "fr"]\nroots = ["docs-src"]\ndeclared = ["a.md"]\n'
    (tmp_path / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    assert declared_translations(tmp_path) == (Translations(('zh', 'fr'), ('docs-src',)), ('a.md',))
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.' + 'cjk]\ndeclared = []\n', encoding='utf-8')
    with pytest.raises(UnknownLanguage, match=r'move its keys to \[tool\.dev_lab\.translations\]'):
        declared_translations(tmp_path)
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.translations]\nlanguages = "zh"\n', encoding='utf-8')
    with pytest.raises(UnknownLanguage, match=r'languages must be a list'):
        declared_translations(tmp_path)


def test_the_non_ascii_census_does_not_count_a_translations_own_script(tmp_path: Path) -> None:
    files = {'a.md': 'x\n', 'a.zh.md': f'{_HAN}{_HAN} \u2014 {_KANA}\n', 'b.md': f'{_E_ACUTE}\n'}
    scan = scan_non_ascii(_tree(tmp_path, files), root=tmp_path, translations=_ZH)
    assert dict(scan.by_file['a.zh.md']) == {'dash': 1, 'CJK': 1}
    assert dict(scan.by_file['b.md']) == {'letter (lower)': 1}
    assert 'a.md' not in scan.by_file


def test_the_non_ascii_census_counts_per_file_and_per_class_and_reports_the_distance(tmp_path: Path) -> None:
    """The final-goal reading: every non-ASCII character counted, classed, and the distance printed."""
    dirty = tmp_path / 'dirty.md'
    dirty.write_text('a \u2014 b \u00d7 c ' + chr(0x4E2D) + '\n', encoding='utf-8')
    clean = tmp_path / 'clean.md'
    clean.write_text('ascii only\n', encoding='utf-8')
    memory = tmp_path / 'attic' / 'n.md'
    memory.parent.mkdir(parents=True)
    memory.write_text('\u2014\n', encoding='utf-8')
    scan = scan_non_ascii((dirty, clean, memory), root=tmp_path)
    assert scan.files_read == 2
    assert scan.total == 3
    assert dict(scan.by_file['dirty.md']) == {'dash': 1, 'math symbol': 1, 'CJK': 1}
    report = non_ascii_distance(scan)
    assert report.startswith('3 non-ASCII character(s) remain in 1 of 2 file(s) read.')
    assert 'dirty.md' in report
    assert 'dash 1' in report
    assert report.isascii()
    assert char_class(chr(0x4E2D)) == 'CJK'
    assert char_class('\u2014') == 'dash'


def test_a_submodule_directory_among_the_tracked_paths_is_skipped_not_read(tmp_path: Path) -> None:
    """``git ls-files`` names a submodule as a path that is a DIRECTORY; reading it raises on every OS."""
    submodule = tmp_path / 'vendor' / 'sub'
    submodule.mkdir(parents=True)
    (submodule / 'inner.md').write_text('\u2014\n', encoding='utf-8')
    dirty = tmp_path / 'dirty.md'
    dirty.write_text('\u2014\n', encoding='utf-8')
    scan = scan_non_ascii((submodule, dirty), root=tmp_path)
    assert scan.files_read == 1
    assert set(scan.by_file) == {'dirty.md'}


def test_the_cjk_scan_skips_a_submodule_directory_too(tmp_path: Path) -> None:
    submodule = tmp_path / 'sub'
    submodule.mkdir()
    clean = tmp_path / 'clean.md'
    clean.write_text('ascii\n', encoding='utf-8')
    scan = scan_files((submodule, clean), root=tmp_path)
    assert scan.files_read == 1
    assert 'sub' not in scan.exempted


def test_a_kana_line_and_a_hangul_line_are_refused_and_ordinary_non_ascii_passes(tmp_path: Path) -> None:
    kana = tmp_path / 'kana.md'
    kana.write_text('ok\nsee \u3072\u30ab\u31f0\uff76\n', encoding='utf-8')
    hangul = tmp_path / 'hangul.md'
    hangul.write_text('\ud55c\u1100\u3131\ua960\ud7b0\n', encoding='utf-8')
    clean = tmp_path / 'clean.md'
    clean.write_text('20 \u00b0C, \u03b1 \u03c9 \u2014 \u00d7 \u00e9\n', encoding='utf-8')
    scan = scan_files([kana, hangul, clean], root=tmp_path)
    assert {(o.path, o.line) for o in scan} == {('kana.md', 2), ('hangul.md', 1)}
    assert len(scan.occurrences) == 9
    refused = [problem.split(':')[0] for problem in ratchet(scan.occurrences, ())]
    assert refused == ['UNDECLARED CJK -- hangul.md', 'UNDECLARED CJK -- kana.md']


def test_a_twin_admits_the_symbols_english_source_admits() -> None:
    """Greek math symbols legal in English stay legal in a zh twin; a foreign script (kana, Cyrillic) does not."""
    forbidden = forbidden_ranges('zh')
    assert find_cjk('k-\u03b5 \u6a21\u578b', forbidden) == ()
    assert find_cjk('\u03b8e', forbidden) == ()
    assert [c for _, _, c in find_cjk('\u304b \u0416', forbidden)] == ['\u304b', '\u0416']

"""The frozen-rows matcher: a ``User-Ruling`` citation is accepted only for a journal row in the user's own words."""

from __future__ import annotations

from dev_lab.dev._frozen_rows import DOOR, Citation, citation_problems, row_changes, union_problems

#: v1-migration D246 exactly as journaled (#1872): a titled row whose title is followed by ``(user, <date>; ...``.
D246 = (
    '- 2026-11-28 D246: Vendor words out of the case (user, 2026-11-28; the deck/JMAG audit C1-C6, all as'
    ' recommended): (1) The case holds physics plus vendor-neutral discretization intent only (mesh: D239'
    ' mesh.edge_length + [[mesh.at]]; time: TimeFacet.period_step_count; tolerances: '
    "Nonlinear.relative_tolerance); D239's mesh is a case-level table every leg reads, which a "
    '[discretizations.<label>] may override for its own leg; each emitter maps the intent to its '
    "program's knobs (amends D239 placement and D205 (1)). (2) refinement_factor is the ONE multiplier on"
    " the size field for every leg (native: edge lengths; an external leg's own mesher: the sizes it "
    'states; on our mesh: nested integer subdivision); a standing non-default factor is recorded on the '
    'reference row as LockRow.refinement_factor and reproduced on re-record; the factor is any integer >='
    ' 1; FemmSettings.mesh_refine, JmagSettings.mesh_refine and --set external.femm.mesh_refine retire, '
    'and the rows deck.mesh_refine, sdm.refine and femm.mesh_refine are re-doored to it (amends D181 '
    'numerics clause, D205 (1)/(2) wording). (3) A vendor-only knob that changes the result stays in '
    '[external.<program>], admitted only by a planted rule (a field enters only if it changes the result '
    "and no neutral word holds it, its doc says why); each program's settings schema is owned beside its "
    'driver (runtime/external/<program>/settings.toml), read as data from a closed list; settings that '
    'change no result go to run policy external_calls.<program> (D228 (2)); s1-problem-external (#142) is'
    ' not merged as is (amends D114 (3), D136 (2), D111 (1), Q24 point 5). (4) deck retires as a term '
    '(kind term, prose too) with the door "emitted artifact"; raw_solve is keyed by the emit hash; each '
    'format uses its true noun (FEMM script: magnetics.deck -> magnetics.script; JMAG project; spice '
    'netlist; MAPDL input file; LS-DYNA keyword file) (amends the wording of D158 B4-01, D166 (1), D154 '
    'B2-07 (p), D23). (5) BhInterpolation.jmag_smoothed retires: the JMAG-smoothed table becomes a named '
    'curve on the material card (origin vendor_library, publisher per D230 (1d)) read with linear, '
    # spelling-off -- the journal's own spelling, quoted verbatim
    'selected by the case (amends D182 (4) P-11); CoilEndShape.jmag renames to the behaviour it computes,'
    # spelling-on
    " provisionally measured, the word confirmed after JMAG's law is checked in the old code (amends D177"
    ' (7) Q4); negative_switch_loss moves from PlecsSettings into the neutral device loss model, native '
    "meaning the running program's own handling (amends D114 (3), vocab 5.5, D171 (3) N17). (6) The "
    'blanket [retired.deck] -> external.<program> row is replaced by per-subkey rows or transforms: '
    'deck.flux_map.* stay [[pending]] adsfas (D237); lambda_pm and ripple_inductance become '
    'characteristics or references, never inputs; study, period and vendor_deck_sector_deg are baggage '
    '(derived).'
)


def _problems(journal: str) -> list[str]:
    return citation_problems([Citation(None, 246)], 'v1-migration', lambda _slug: journal + chr(10))


def test_a_titled_row_followed_by_user_is_a_user_ruling() -> None:
    assert _problems(D246) == []


def test_a_row_opening_with_user_is_a_user_ruling() -> None:
    assert _problems('- 2026-11-28 D246: (user) the case holds physics only') == []


def test_a_row_not_in_the_users_words_is_refused() -> None:
    (said,) = _problems('- 2026-11-28 D246: Vendor words out of the case (agent proposal; users asked later)')
    assert 'is not a user ruling' in said


def test_a_proposed_batch_title_followed_by_user_is_a_user_ruling() -> None:
    assert _problems('- 2026-12-03 D246: PROPOSED batch 4 (user, 2026-12-03, accepted as recommended): rows 1-9') == []


def test_user_only_in_a_later_sentence_is_refused() -> None:
    (said,) = _problems('- 2026-11-28 D246: Agent proposal. The user later said (user, 2026-11-29) nothing')
    assert '(user' in said
    assert 'first sentence' in said


def test_a_quoted_user_marker_is_refused() -> None:
    (said,) = _problems("- 2026-11-28 D246: Agent quotes '(user, 2026-11-28)' from another row")
    assert 'is not a user ruling' in said
    (said,) = _problems('- 2026-11-28 D246: Agent quotes "(user) yes" from another row')
    assert 'is not a user ruling' in said


_A = '[[adm]]  # RULED (D1)\ncarrier = ["mesh"]\n'
_B = '[[adm]]  # RULED (D1)\ncarrier = ["cells"]\n'
_P = '[[adm]]  # PROPOSED\ncarrier = ["new"]\n'


def test_inserting_a_proposed_array_row_before_ruled_rows_needs_no_ruling() -> None:
    assert row_changes('s.toml', _A + _B, _P + _A + _P + _B) == []


def test_deleting_a_ruled_array_row_is_refused_naming_it() -> None:
    (need,) = row_changes('s.toml', _A + _B, _P + _B)
    assert 'carrier = ["mesh"]' in need
    assert 'deleted' in need


def test_editing_a_ruled_array_row_is_refused() -> None:
    assert len(row_changes('s.toml', _A + _B, _A + _B.replace('cells', 'tubes'))) == 1


def test_an_edited_row_with_an_id_is_named_changed() -> None:
    old = '[[t]]  # RULED\nid = "x"\nv = 1\n'
    (need,) = row_changes('s.toml', old, _P.replace('adm', 't') + old.replace('v = 1', 'v = 2'))
    assert 'id = "x"' in need
    assert 'changed' in need


def test_promoting_an_array_row_to_ruled_is_refused() -> None:
    assert len(row_changes('s.toml', _A, _A + _P.replace('PROPOSED', 'RULED (D2)'))) == 1


def test_a_ruled_rows_moved_evidence_path_needs_a_ruling_and_the_door_says_how() -> None:
    """v1 #3058: a LANDED row whose evidence moved is an edit of a RULED row (D401 freezes the row, not its meaning)."""
    old = '[[item]]  # RULED\nid = "BM-001"\nstatus = "landed"\nevidence = ["tests/a.py"]\n'
    (need,) = row_changes('m.toml', old, old.replace('tests/a.py', 'tests/b.py'))
    assert 'id = "BM-001"' in need
    assert 'changed' in need
    for door in ('User-Ruling: <task>/D<n>', 'task decide', 'task ratify', 'git merge', 'cherry-pick', 'task ask'):
        assert door in DOOR, door


# ---- row union: a sync merge of a pinned TOML file whose every row a parent receipted (user rulings D70, D78) ------

_BASE = '[a]\nx = 1\n\n[[case]]\nid = "p"\n'


def test_a_union_of_two_receipted_additions_is_accepted() -> None:
    ours = _BASE + '\n[b]\nx = 2\n\n[[case]]\nid = "q"\n'
    theirs = _BASE + '\n[c]\nx = 3\n\n[[case]]\nid = "r"\n'
    merged = _BASE + '\n[b]\nx = 2\n\n[[case]]\nid = "q"\n\n[c]\nx = 3\n\n[[case]]\nid = "r"\n'
    assert union_problems('t.toml', merged, _BASE, ours, theirs) == []


def test_a_row_changed_differently_on_both_sides_is_refused_naming_it() -> None:
    ours, theirs = _BASE.replace('x = 1', 'x = 2'), _BASE.replace('x = 1', 'x = 3')
    (said,) = union_problems('t.toml', ours, _BASE, ours, theirs)
    assert said.startswith('t.toml row [a]:')
    assert 'true conflict' in said


def test_a_row_changed_alike_on_both_sides_or_on_one_side_is_accepted() -> None:
    changed = _BASE.replace('x = 1', 'x = 2')
    assert union_problems('t.toml', changed, _BASE, changed, changed) == []
    assert union_problems('t.toml', changed, _BASE, changed, _BASE) == []
    assert union_problems('t.toml', _BASE, _BASE, changed, _BASE) == []  # the base's row is receipted too


def test_a_row_receipted_on_neither_side_is_refused_naming_it() -> None:
    ours = _BASE + '\n[b]\nx = 2\n'
    (said,) = union_problems('t.toml', ours + '\n[d]\nx = 4\n', _BASE, ours, _BASE)
    assert said.startswith('t.toml row [d]:')
    assert 'receipted on neither side' in said


def test_a_row_every_side_holds_is_refused_when_the_merge_drops_it() -> None:
    (said,) = union_problems('t.toml', '[a]\nx = 1\n', _BASE, _BASE + '[b]\ny = 1\n', _BASE)
    assert 'row [case] id = "p"' in said
    assert 'its absence' in said


def test_comment_only_lines_are_no_row_but_an_inline_comment_is_part_of_its_row() -> None:
    """Comment-only and blank lines carry no fact, so they differ freely; a comment ON a row line is that row's."""
    commented = '# a heading comment\n\n' + _BASE.replace('[[case]]', '# about the case\n[[case]]')
    assert union_problems('t.toml', commented, _BASE, _BASE, _BASE) == []
    (said,) = union_problems('t.toml', _BASE.replace('x = 1', 'x = 1  # new'), _BASE, _BASE, _BASE)
    assert 'row [a]' in said


def test_array_rows_match_by_identity_not_position() -> None:
    """Both sides appending a ``[[case]]`` is two rows, never one row changed differently (#2105's identity)."""
    ours, theirs = _BASE + '\n[[case]]\nid = "q"\n', _BASE + '\n[[case]]\nid = "r"\n'
    merged = _BASE + '\n[[case]]\nid = "r"\n\n[[case]]\nid = "q"\n'
    assert union_problems('t.toml', merged, _BASE, ours, theirs) == []

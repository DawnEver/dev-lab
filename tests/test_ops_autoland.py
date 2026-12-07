"""Auto-land on review (PROPOSED): the gate judge, the board-comment grammar and the one-notice store."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.ops.autoland import (
    CC,
    CONFLICT,
    FIX,
    FROZEN,
    HEAD,
    LAND,
    Evidence,
    Roster,
    judge,
    lines,
    tree_judge_owed,
)
from dev_lab.ops.notices import Notices, cause_key

HEAD_SHA = '1234abc' + 'd' * 33
OLD_SHA = '9876fed' + 'e' * 33
ROSTER = Roster(enabled=True, reviewers=frozenset({'rev'}), compile_check=frozenset({'cc'}))


def said(seat: str, text: str) -> str:
    """A comment body as a seat's tools post it: the provenance stamp first."""
    return f'[{seat} · claude · pr/x/integration]\n{text}'


def evidence(*bodies: str, paths: tuple[str, ...] = ('src/a.py',), author: str = 'me', conflict: str = '',
             frozen: tuple[str, ...] = ()) -> Evidence:  # fmt: skip
    return Evidence(7, HEAD_SHA, author, paths, tuple(enumerate(bodies)), conflict, frozen)


def gates(found: Evidence) -> list[str]:
    return [one.gate for one in judge(found, ROSTER)]


def test_a_land_at_the_head_by_another_declared_seat_passes_every_gate() -> None:
    assert gates(evidence(said('rev', f'LAND {HEAD_SHA[:7]}'))) == []


def test_no_land_is_the_land_gate() -> None:
    assert gates(evidence()) == [LAND]


def test_the_authors_own_land_never_counts() -> None:
    found = judge(evidence(said('rev', f'LAND {HEAD_SHA}'), author='rev'), ROSTER)
    assert [one.gate for one in found] == [LAND]
    assert 'author' in found[0].why


def test_a_pr_with_no_author_stamp_never_passes_the_land_gate() -> None:
    assert gates(evidence(said('rev', f'LAND {HEAD_SHA}'), author='')) == [LAND]


def test_a_land_by_an_undeclared_seat_never_counts() -> None:
    assert gates(evidence(said('stranger', f'LAND {HEAD_SHA}'))) == [LAND]


def test_a_land_for_an_older_head_is_the_head_gate() -> None:
    found = judge(evidence(said('rev', f'LAND {OLD_SHA}')), ROSTER)
    assert [one.gate for one in found] == [HEAD]
    assert OLD_SHA[:12] in found[0].why


def test_rust_owes_a_cc_pass_by_a_declared_compile_seat() -> None:
    land = said('rev', f'LAND {HEAD_SHA}')
    rust = ('rust/crates/a/src/lib.rs',)
    assert gates(evidence(land, paths=rust)) == [CC]
    assert gates(evidence(land, said('rev', f'CC {HEAD_SHA}: pass'), paths=rust)) == [CC]  # not a compile seat
    assert gates(evidence(land, said('cc', f'CC {HEAD_SHA}: pass'), paths=rust)) == []
    assert gates(evidence(land, said('cc', f'CC {OLD_SHA}: pass'), paths=rust)) == [CC]


def test_the_latest_cc_of_a_seat_stands() -> None:
    land, rust = said('rev', f'LAND {HEAD_SHA}'), ('Cargo.lock',)
    passed, failed = said('cc', f'CC {HEAD_SHA}: pass'), said('cc', f'CC {HEAD_SHA}: fail')
    assert gates(evidence(land, passed, failed, paths=rust)) == [CC]
    assert gates(evidence(land, failed, passed, paths=rust)) == []


def test_a_head_touching_no_compile_path_owes_no_cc() -> None:
    assert gates(evidence(said('rev', f'LAND {HEAD_SHA}'), paths=('docs-src/a.md',))) == []


def test_a_fix_for_the_head_blocks_by_anyone_and_a_fix_for_an_old_head_does_not() -> None:
    land = said('rev', f'LAND {HEAD_SHA}')
    assert gates(evidence(land, said('anyone', f'FIX {HEAD_SHA}: the loop leaks'))) == [FIX]
    assert gates(evidence(land, said('anyone', f'FIX {OLD_SHA}: the loop leaks'))) == []


def test_conflict_and_frozen_are_named() -> None:
    found = evidence(said('rev', f'LAND {HEAD_SHA}'), conflict='src/a.py', frozen=('layout.toml row changed',))
    assert gates(found) == [CONFLICT, FROZEN]


def test_the_tree_judge_is_owed_only_once_the_comment_gates_pass() -> None:
    assert not tree_judge_owed(evidence(), ROSTER)
    assert tree_judge_owed(evidence(said('rev', f'LAND {HEAD_SHA}')), ROSTER)


def test_the_grammar_reads_only_line_opening_verdicts_with_their_stamp_seat() -> None:
    body = said('rev', f'some prose LAND {HEAD_SHA}\n  LAND {HEAD_SHA}\nCC {HEAD_SHA}: PASS\nFIX {HEAD_SHA}: x')
    found = lines(body, order=3)
    assert [(one.kind, one.seat, one.verdict) for one in found] == [
        ('land', 'rev', ''),
        ('cc', 'rev', 'pass'),
        ('fix', 'rev', ''),
    ]


def test_the_roster_is_declared_and_off_by_default() -> None:
    assert not Roster.from_table({}).enabled
    roster = Roster.from_table({'enabled': True, 'reviewers': ['a'], 'compile_check': ['b']})
    assert roster.enabled
    assert roster.reviewers == {'a'}
    assert roster.compile_check == {'b'}
    with pytest.raises(ValueError, match='unknown keys'):
        Roster.from_table({'reviewer': ['a']})
    with pytest.raises(ValueError, match='reviewers'):
        Roster.from_table({'enabled': True})


def test_a_notice_is_fresh_once_per_key_and_survives_a_new_store(tmp_path: Path) -> None:
    store = Notices(tmp_path / 'notices.json')
    assert store.fresh('r#7@abc:LAND')
    assert not store.fresh('r#7@abc:LAND')
    assert not Notices(tmp_path / 'notices.json').fresh('r#7@abc:LAND')
    assert store.fresh('r#7@abd:LAND')


def test_a_cause_key_masks_shas_so_a_moved_tip_is_the_same_cause() -> None:
    one = cause_key('r', 7, HEAD_SHA, f'conflicts with integrate/main at {OLD_SHA[:12]} on a.py')
    two = cause_key('r', 7, HEAD_SHA, f'conflicts with integrate/main at {"f" * 12} on a.py')
    assert one == two
    assert one != cause_key('r', 7, OLD_SHA, f'conflicts with integrate/main at {OLD_SHA[:12]} on a.py')

"""``dev_lab.dev.famtests.countpins`` -- every arm driven GREEN and, where reachable, driven RED.

WHICH RED IS NOT PLANTABLE, SAID HERE RATHER THAN LEFT TO BE NOTICED.
:func:`~dev_lab.dev.famtests.countpins.assert_the_grader_still_convicts` computes its expected
offender set FROM the vocabulary it is handed, so no argument a caller can pass makes it fail -- by
construction, and deliberately, because a control a caller can aim is a control a caller can aim
somewhere harmless. Its red is "the grader stopped grading", which cannot be planted without
replacing the thing under test. What IS driven here instead is the layer under it:
:func:`~dev_lab.dev.famtests.countpins.count_pins` is called directly with EQUALITY on all seven
planted shapes and under two different vocabularies, which is the same claim without a stub in it.
``venvspelling`` set that precedent in this package.

THIS REPO TAKES THE READING AND NOT THE VERDICT, and the bottom of this file says why with the
measurement that decided it. A body that has only ever run on a planted ``tmp_path`` tree is a
proposal rather than a capability, so the walk IS driven over this repo's real ``tests/`` and its
floor is bound there -- but the conviction is not adopted, because going green would have required
either a fifteen-suffix vocabulary authored to fit the answer or a fourteen-file exemption list, and
both are the waiver-nobody-wrote this module exists to refuse.
"""

from __future__ import annotations

import ast
from collections.abc import Collection
from pathlib import Path

import pytest

from dev_lab.dev import floors
from dev_lab.dev.famtests.countpins import (
    Pin,
    PinScan,
    assert_no_constant_is_a_count_pin,
    assert_the_grader_still_convicts,
    count_pins,
    module_constants,
    take_scan,
)

_ROOT = Path(__file__).resolve().parents[1]

#: consumer-c's declared vocabulary, used here as the ARGUMENT this body takes rather than as a
#: constant it closes over. A consumer is free to declare fewer; it may not omit the declaration.
_SUFFIXES = ('_FLOOR', '_CEILING', '_BAND', '_DEPTH', '_MAX', '_MIN', '_LIMIT', '_HEADROOM')
_NAMES = frozenset(suffix.lstrip('_') for suffix in _SUFFIXES)

#: The seven shapes the grader must tell apart, as one planted module source.
_PLANTED = (
    'from typing import Final\n'
    'OVERSIZE_PINS: Final = 2\n'
    'RETIRED_COUNT = 11\n'
    'SOURCE_FILE_FLOOR: Final = 15\n'
    'MODULE_SIZE_BAND = 320\n'
    "NAMED_PINS: Final = frozenset({'a'})\n"
    'LAZY_IMPORT_PINS: Final[dict[str, str]] = {}\n'
    'lowercase_is_not_a_constant = 3\n'
)


def _named(
    module_source: str,
    *,
    threshold_suffixes: tuple[str, ...],
    threshold_names: Collection[str],
) -> frozenset[str]:
    """The grader's answer as a set of NAMES, so an assertion reads as the claim it is making."""
    found = count_pins(
        ast.parse(module_source),
        threshold_suffixes=threshold_suffixes,
        threshold_names=threshold_names,
    )
    return frozenset(pin.name for pin in found)


def test_the_grader_names_exactly_the_two_count_pins() -> None:
    """EQUALITY over all seven shapes. A grader that names everything passes a membership control."""
    assert _named(_PLANTED, threshold_suffixes=_SUFFIXES, threshold_names=_NAMES) == frozenset(
        {'OVERSIZE_PINS', 'RETIRED_COUNT'}
    )


def test_a_repo_declaring_no_suffixes_is_stricter_rather_than_broken() -> None:
    """THE OTHER SIDE OF THE EXEMPTION. An empty vocabulary must convict the thresholds too.

    This is what proves the exemption is doing work rather than the pattern failing to match, and it
    is the reason ``threshold_suffixes`` has no default: a kit-supplied set would silently hand this
    repo's four-name acquittal to a repo that declared nothing.
    """
    assert _named(_PLANTED, threshold_suffixes=(), threshold_names=()) == frozenset(
        {'OVERSIZE_PINS', 'RETIRED_COUNT', 'SOURCE_FILE_FLOOR', 'MODULE_SIZE_BAND'}
    )


def test_the_grader_reads_both_assignment_spellings() -> None:
    """``Final`` is this family's spelling; missing it would exempt every constant in the tree."""
    annotated = _named('from typing import Final\nPINNED: Final = 4\n', threshold_suffixes=(), threshold_names=())
    plain = _named('PINNED = 4\n', threshold_suffixes=(), threshold_names=())
    assert annotated == plain == frozenset({'PINNED'})


def test_a_bool_is_a_flag_and_not_a_pin() -> None:
    """``True`` is an ``int`` to :mod:`ast`, so the exclusion is explicit or every flag is convicted."""
    assert _named('ENABLED = True\n', threshold_suffixes=(), threshold_names=()) == frozenset()


def test_a_private_constant_is_still_read() -> None:
    """A pin does not stop being a pin by being private, and the refusal's reader is the same person."""
    assert _named('_PINNED = 4\n', threshold_suffixes=(), threshold_names=()) == frozenset({'_PINNED'})


def test_a_standalone_threshold_word_is_exempt_without_a_prefix() -> None:
    """A module whose single threshold is just ``CEILING`` makes exactly the claim a suffix makes."""
    assert _named('CEILING = 9\n', threshold_suffixes=_SUFFIXES, threshold_names=_NAMES) == frozenset()
    assert _named('CEILING = 9\n', threshold_suffixes=_SUFFIXES, threshold_names=()) == frozenset({'CEILING'})


def test_a_convicted_pin_carries_the_number_it_claims() -> None:
    """The per-item REASON. A bare name lets a test assert only on a count, which is the shape refused."""
    found = count_pins(ast.parse('RETIRED_COUNT = 11\n'), threshold_suffixes=(), threshold_names=())
    assert found == (Pin(name='RETIRED_COUNT', literal='11'),)
    assert str(found[0]) == 'RETIRED_COUNT = 11'


def test_module_constants_reads_only_the_module_level() -> None:
    """A constant inside a class or function is not a module-level pin and must not be read."""
    source = 'TOP = 1\n\n\nclass C:\n    INNER = 2\n\n\ndef f():\n    LOCAL = 3\n    return LOCAL\n'
    assert set(module_constants(ast.parse(source))) == {'TOP'}


def test_the_control_passes_under_both_vocabularies() -> None:
    """The shipped control, driven with a full vocabulary and with none at all."""
    assert_the_grader_still_convicts(threshold_suffixes=_SUFFIXES, threshold_names=_NAMES)
    assert_the_grader_still_convicts(threshold_suffixes=(), threshold_names=())


# -- the walk ------------------------------------------------------------------------------------


def _plant_tree(tmp_path: Path) -> Path:
    """A throwaway tests tree with one offender and one clean module, written so the REAL walk runs."""
    directory = tmp_path / 'tests' / 'architecture'
    directory.mkdir(parents=True)
    (directory / 'test_pinned.py').write_text('OVERSIZE_PINS = 2\nA_FLOOR = 15\n', encoding='utf-8')
    (directory / 'test_clean.py').write_text("NAMED_PINS = frozenset({'a'})\nB_CEILING = 9\n", encoding='utf-8')
    (directory / 'not_a_test.py').write_text('IGNORED_PIN = 7\n', encoding='utf-8')
    return tmp_path


def _scan(root: Path, *, exempt: tuple[str, ...] = ()) -> PinScan:
    return take_scan(
        root,
        roots=('tests',),
        threshold_suffixes=_SUFFIXES,
        threshold_names=_NAMES,
        exempt=exempt,
    )


def test_the_walk_convicts_a_planted_pin_and_reads_every_constant(tmp_path: Path) -> None:
    """EQUALITY on the offender map, and the constant count includes the modules that were clean."""
    scan = _scan(_plant_tree(tmp_path))
    assert scan.offenders == {'tests/architecture/test_pinned.py': (Pin(name='OVERSIZE_PINS', literal='2'),)}
    assert scan.modules_read == 2, 'the walk must take `test_*.py` only -- `not_a_test.py` is not a guard'
    assert scan.constants_read == 4
    assert scan.unused_exemptions == ()


def test_an_exemption_acquits_the_file_it_names(tmp_path: Path) -> None:
    """The waiver works -- and the constants in the exempt file are still COUNTED toward the floor."""
    scan = _scan(_plant_tree(tmp_path), exempt=('tests/architecture/test_pinned.py',))
    assert scan.offenders == {}
    assert scan.constants_read == 4, 'an exempt file is still READ; excluding it would shrink the floor silently'


def test_an_exemption_that_names_nothing_is_the_waiver_side_of_the_ratchet(tmp_path: Path) -> None:
    """A ratchet has two sides, and this is the one every hand-written copy of the guard omits."""
    scan = _scan(_plant_tree(tmp_path), exempt=('tests/architecture/test_renamed_away.py',))
    assert scan.unused_exemptions == ('tests/architecture/test_renamed_away.py',)
    with pytest.raises(AssertionError, match='name no module the walk reached'):
        assert_no_constant_is_a_count_pin(scan, floor=1, headroom=10)


def test_an_unparsable_module_raises_rather_than_being_skipped(tmp_path: Path) -> None:
    """A skipped file is a corpus silently lost; the floor cannot see one file going missing."""
    directory = tmp_path / 'tests'
    directory.mkdir()
    (directory / 'test_broken.py').write_text('def (\n', encoding='utf-8')
    with pytest.raises(SyntaxError):
        _scan(tmp_path)


def test_a_walk_that_reached_nothing_is_refused_rather_than_read_as_clean(tmp_path: Path) -> None:
    """THE FLOOR. An empty answer and a clean tree are the same result, and only one means anything."""
    scan = _scan(tmp_path)
    assert scan.offenders == {}, 'the empty tree is CLEAN by the offender reading -- which is the trap'
    with pytest.raises(floors.FloorUnmet):
        assert_no_constant_is_a_count_pin(scan, floor=10, headroom=10)


def test_a_floor_the_population_outgrew_is_refused(tmp_path: Path) -> None:
    """The floor's other side: a number that now refuses only a total collapse."""
    scan = _scan(_plant_tree(tmp_path))
    with pytest.raises(floors.SlackFloor):
        assert_no_constant_is_a_count_pin(scan, floor=1, headroom=1)


def test_the_floors_are_asserted_before_the_offenders(tmp_path: Path) -> None:
    """ORDER IS THE POINT: an unread tree must red as UNREAD, not pass as clean.

    Planted with an offender present AND the floor unmet, so only the ORDER can decide which refusal
    arrives. An offender-first arm would report the pin and hide the fact that the walk was partial.
    """
    scan = _scan(_plant_tree(tmp_path))
    assert scan.offenders, 'the plant must carry an offender, or this arm cannot tell the two orders apart'
    with pytest.raises(floors.FloorUnmet):
        assert_no_constant_is_a_count_pin(scan, floor=999, headroom=10)


def test_a_planted_offender_reaches_the_refusal_with_its_number(tmp_path: Path) -> None:
    """The refusal must name the pin AND what it currently claims, or a reader has to go looking."""
    scan = _scan(_plant_tree(tmp_path))
    with pytest.raises(AssertionError, match='OVERSIZE_PINS = 2'):
        assert_no_constant_is_a_count_pin(scan, floor=1, headroom=10)


# -- the walk on a REAL tree, and why this repo does not yet take the VERDICT --------------------
#
# THIS REPO DOES NOT ADOPT THE RATCHET IN THIS COMMIT, AND THE REASON IS A MEASUREMENT RATHER THAN
# AN INTENTION. Driven over `tests/` on 2026-09-19 with consumer-c's eight suffixes, the scan reads
# 115 modules and 347 constants and convicts 21 names in 14 files. Hand-read, ALMOST ALL OF THEM ARE
# GENUINE MAGNITUDES spelled with an ending this tree uses and that vocabulary does not carry --
# `SLOW_S`, `_POLL_S`, `_WAIT_S`, `NOISE_LINES`, `SUBSTANTIAL_LINE_CHARS`, `SEPARATION_FACTOR`,
# `OVERHEAD_MULTIPLE`, `_WORKER_LIFETIME_S`. That is precisely the FALSE POSITIVE class the module
# under test names in its own docstring: it reads NAMES, so a threshold spelled outside the declared
# vocabulary is convicted and `RETIRED_ROWS = 2` is invisible.
#
# The two ways to go green from here are both the defect this guard is about. Declaring fifteen
# suffixes until the tree passes is A WAIVER NOBODY WROTE, authored to fit the answer; listing
# fourteen exempt files is the same thing with paths instead of endings. Either is a real change
# with its own evidence and its own reading of each of the 21, and it is NOT this lane's.
#
# So what is asserted here is the half that IS evidence: THE WALK REACHES A REAL CORPUS. A body that
# has only ever run on a planted tmp_path tree is a proposal, and the floor below is the same floor
# an adopter will bind -- on CONSTANTS READ, never on offenders, because the offender population is
# a lower bound whose clean value is the empty set.

#: consumer-c's vocabulary, used to take the reading above. Not this repo's declaration -- this repo
#: has not made one, which is the point of the comment block.
_MEASURING_SUFFIXES = _SUFFIXES

#: MEASURED 2026-10-01: 390 constants over 141 test modules (2026-09-19: 347 over 115, floor 280).
#: Set below it with room for ordinary deletion -- the same ~80% the first reading used -- and paired
#: with a headroom so a tree that grows past it must RE-MEASURE rather than keep a number that would
#: refuse only a total collapse.
#:
#: RE-MEASURED 2026-10-03: 407 constants, after ``dev_lab.supervise``'s suite landed five
#: modules in this tree. 407 against 315 is 92 clear, past the 90 headroom, so this arm said so
#: rather than absorbing it -- which is exactly what the pair is for. Re-priced on the same ~80%
#: both earlier readings used: 325. THE HEADROOM IS UNCHANGED AT 90; raising it is how the arm is
#: kept while the guard it stands for is given up.
#:
#: RE-MEASURED 2026-10-03, HOURS LATER AND BY THE SAME ARM: 416 constants, after the supervisor's
#: notify protocol and its suite landed. 416 against 325 is 91 clear -- one past the same 90 -- so
#: it said so, which is the third time in two days that this pair has done the job it was priced for
#: instead of absorbing a growth. Re-priced ~80%: 355 (443 on 2026-10-05). Headroom unchanged, as always.
#:
#: RE-MEASURED 2026-10-06: 446 constants, after `lab_commons.viz` and its suite landed -- three
#: source modules, a shared figure description and four test modules. 446 against 355 is 91 clear,
#: one past the same 90, and the arm said so for the fourth time rather than absorbing it.
#: Re-priced on the same ~80% every earlier reading used: 357.
#:
#: RE-MEASURED 2026-10-06, HOURS LATER: 448 constants, after the viz tier split its renderer into a
#: canvas and a coordinate system and the three figure shapes that made it necessary (a panel grid, a
#: twin axis, a polar frame) landed their subjects and tests. The reading is +1 over the previous
#: one here and +2 over the 446 it was priced from -- the other was a lane's own growth, measured
#: separately; this arm counts the tree, not a diff, which is why the two are one number. Re-priced
#: on the same ~80%: 358. THE HEADROOM IS UNCHANGED AT 90, as it has been at every reading.
#:
#: RE-MEASURED 2026-10-06, AFTER THE NEXT SLICE OF THE SAME TIER: 449 constants, after the two plane
#: shapes that were still missing (`Grid`, a masked rectilinear array, and `Samples`, points that
#: carry values) landed their subjects in the shared figure description -- one figure constant each,
#: which is the whole of this reading's growth. Re-priced on the same ~80%: 359. The headroom is
#: unchanged again, and this arm is what noticed the slice needed re-pricing at all.
#:
#: RE-MEASURED 2026-10-06, AFTER THE 3D SLICE OF THE SAME TIER: 451 constants, after the shared
#: figure description gained its 3D subject (two conductor groups, the weld nodes and the cell) and
#: the gate gained the tables naming which module declares each protocol and what matplotlib's own
#: DISTRIBUTION provides. 451 against 359 is 92 clear, two past the same 90 -- so this arm said so
#: for the fifth time rather than absorbing it. Re-priced on the same ~80%: 361, headroom unchanged.
#:
#: RE-MEASURED 2026-10-06 AT 456, after the push-time arm of ONE-BRANCH-PER-SESSION landed: the new
#: guard module and its test file, whose five module-level constants are what this reading counts.
#: 456 against 361 is 95 clear, five past the same 90, and the sixth time this arm has said so. The
#: ~80% of 456 is 365 -- which is still 91 clear, one past -- so the floor is 366, and the headroom
#: does not move. A re-measurement may only TIGHTEN: 366/456 is 80.3%, inside the same band.
#:
#: RE-MEASURED 2026-10-07 AT 461, after the local-name and skip-key lanes landed: five module-level
#: constants in two test files -- the real-git-checkout plant's debris list, ignore rules and tracked
#: set, and the two node-id spellings the skip ratchet is now declared over. 461 against 366 is 95
#: clear, five past the same 90, and the seventh time this arm has said so rather than absorbing it.
#: Re-priced the way every earlier reading was: the smallest floor whose clearance fits the same 90,
#: which is 371 -- 90 clear exactly, and 80.5% of 461 against the 80.3% it replaces, so the
#: re-measurement TIGHTENS rather than widens. The headroom is unchanged at 90, as at every reading.
#:
#: RE-MEASURED 2026-10-07 AT 466, after the merge audit landed: the deviation kinds and trailer key of
#: `dev.mergeaudit` and the three destinations of `dev.pushgate`. 466 against 371 is 95 clear, five
#: past the same 90; the smallest floor whose clearance fits is 376 (80.7% of 466, TIGHTER than the
#: 80.5% it replaces). The headroom is unchanged at 90.
#:
#: RE-MEASURED 2026-10-08 AT 470, after the root-capability split and the verdict-ledger lane merged
#: (467 on main, 470 on the merge). 470 against 376 is 94 clear, four past the same 90; the smallest
#: floor whose clearance fits is 380 (80.9% of 470, TIGHTER than the 80.7% it replaces). The headroom
#: is unchanged at 90.
#:
#: RE-MEASURED 2026-10-08 AT 475, after the opt-in `lab_commons.hpc` tier (Slurm planner) and the shared
#: `lab_commons.width.fits` landed. 475 against 380 is 95 clear, five past the same 90; the smallest floor
#: whose clearance fits is 385 (81.1% of 475, TIGHTER than the 80.9% it replaces). The headroom is
#: unchanged at 90.
#:
#: RE-MEASURED 2026-10-08 AT 479, after the hpc grants/remote verdict merged and `lab_commons.config`
#: (one per-machine file) landed. 479 against 385 is 94 clear, four past the same 90; the smallest floor
#: whose clearance fits is 389 (81.2% of 479, TIGHTER than the 81.1% it replaces). The headroom is
#: unchanged at 90.
#:
#: RE-MEASURED 2026-10-09 AT 483, after `dev.family` and the standard-library base install landed. 483
#: against 389 is 94 clear, four past the same 90; the smallest floor whose clearance fits is 393 (81.4%
#: of 483, TIGHTER than the 81.2% it replaces). The headroom is unchanged at 90.
#:
#: RE-MEASURED 2026-10-09 AT 486, after the platform parts (`hpc.platforms`, `dev.platformparts`) and
#: their tests landed: 486 against 393 is 93 clear, three past the same 90, so the floor moves to 396.
#: The headroom is unchanged at 90.
#: RE-MEASURED 2026-10-09 AT 494 after the hpc verdict hardening landed: 404 keeps the same 90.
#: RE-MEASURED 2026-10-09 AT 495 after the platform-part assignment rule and its tests landed: 405 keeps 90.
#: RE-MEASURED 2026-10-10 AT 502 after the floating-tip env key and timed prep steps: 412 keeps 90.
#: RE-MEASURED 2026-10-10 AT 517 after the forge outbox, records, tick and route (and their tests): 427 keeps 90.
#: RE-MEASURED 2026-10-10 AT 519 after the claimed-part argv and its tests: 429 keeps 90.
#: RE-MEASURED 2026-10-10 AT 524 after the seats split, the run cache and forge serve: 440 keeps 84.
#: RE-MEASURED 2026-10-11 AT 532 after the branch-flow modules: 460 keeps 72.
#: RE-MEASURED 2026-10-12 AT 560 after the forge owners, issue routing and hygiene modules: 490 keeps 70.
#: RE-MEASURED 2026-10-13 AT 581 after the workstation deploy and its tests: 511 keeps 70.
#: RE-MEASURED 2026-10-13 AT 603 after the compute model, probe, learned and ledger modules: 533 keeps 70.
#: RE-MEASURED 2026-10-16 AT 696 after the launch door and the merged lock/presence lanes: 630 keeps 66.
#: RE-MEASURED 2026-10-18 AT 738 after the outcomes, compute and forge coalesce/unit modules: 672 keeps 66.
#: RE-MEASURED 2026-10-18 AT 771 after the test-cell cutover (testcells, test_outcomes, the merge): 705 keeps 66.
#: RE-MEASURED 2026-10-21 after the PR auto-sync and the PR admission (labsession, pradmit).
#: RE-MEASURED 2026-10-22 AT 708 after the split left lab-commons' trees behind: 640 keeps 68.
#: RE-MEASURED 2026-11-14 AT 1284 after the host-keyed consent grants: 1214 keeps 70.
#: RE-MEASURED 2026-12-10 AT 2429 after the held train's merged test trees: 2359 keeps 70.
CONSTANT_FLOOR = 2359
CONSTANT_HEADROOM = 90


def test_the_walk_reads_this_repos_real_test_tree() -> None:
    """THE FLOOR, BOUND ON THE LIVE TREE. The verdict is not taken; the corpus is proved reachable."""
    scan = take_scan(
        _ROOT,
        roots=('tests',),
        threshold_suffixes=_MEASURING_SUFFIXES,
        threshold_names=_NAMES,
        exempt=(),
    )
    floors.assert_floor(scan.constants_read, floor=CONSTANT_FLOOR, what='COUNT-PIN (this repo, reading only)')
    floors.assert_floor_still_binds(
        scan.constants_read,
        floor=CONSTANT_FLOOR,
        headroom=CONSTANT_HEADROOM,
        what='COUNT-PIN (this repo, reading only)',
    )
    assert scan.modules_read > 1, scan.modules_read
    assert scan.unused_exemptions == ()

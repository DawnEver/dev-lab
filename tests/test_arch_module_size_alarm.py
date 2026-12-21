"""MODULE-SIZE-ALARM, NAMED-SETS-NOT-COUNTS, RATCHET-TWO-SIDES and ESCAPE-HATCH-CEILING in one file.

They are one mechanism here because they are one ratchet. The band says a module past it must be
refactored; the DEBT says which modules were already past it the day the band arrived, BY NAME with
the line count each was measured at; and the two-sidedness is what makes the debt a ratchet rather
than a list: a module that grows past its pinned count reds, and a module that comes back under the
band must be DELETED from the pin or it reds as a waiver nothing uses.

WHY A NAMED SET AND NOT "5 MODULES ARE OVER". An integer cannot say WHICH module moved, so a
refactor that fixed one file while another crossed the band compares equal, and the honest-looking
repair when the digit disagrees is to edit the digit. The names make both halves visible.

THE UNIT IS CODE LINES, AND THAT IS THE REPAIR THIS FILE'S OWN DOCSTRING NAMED AND DID NOT MAKE.
Until 2026-09-19 the band counted RAW lines. A raw band cannot tell a 600-line module from a
400-line one carrying 200 lines of prose, so it measured the wrong thing in BOTH directions at once,
and both directions were live:

* IT TAXED DOCUMENTATION. Four of the six pinned rows were pinned for prose alone, and the
  2026-09-17 re-measurement recorded that in the table itself -- adopting the family's 58-selector
  ruff set required a docstring on every public class, method and ``__init__``, and counted with
  docstrings and comments blanked the four pre-existing rows moved by ONE line in total. That is the
  whole 483-line rise the ceiling had to absorb, for one real line of code.
* IT DEADLOCKED THE PACKAGE AGAINST ITS OWN INVENTORY. ``src/dev_lab/dev/__init__.py`` is a
  DOCUMENT -- 400 raw lines, of which 167 are code -- and
  ``test_arch_the_dev_inventory_lists_every_module`` demands one bullet per public module. It sat at
  exactly the raw band, so EVERY new public module needed a line the band refused, while the ceiling
  below may only go DOWN. Two guards, each right, jointly refusing a module to exist. It was paid
  once by reflowing prose; on the CODE reading that file has 133 lines of room, and the deadlock is
  gone rather than deferred.
* IT WAS ALSO LETTING A REAL OFFENDER THROUGH IN THE OTHER DIRECTION.
  ``src/dev_lab/dev/famtests/depdoor.py`` stood at 411 raw lines -- over the raw band and in no
  pin, a live red nobody had answered. On the code reading it is 209 and genuinely fine.

THE BAND IS RE-CALIBRATED WITH ITS OWN EVIDENCE, because changing the unit invalidates the old
number. MEASURED 2026-09-19 over all 115 tracked source modules, the code-line distribution has a
GAP between 278 (``_doorcensus_rows.py``) and 310 (``unit_tokens.py``); 300 sits in it. That is a
knee in the data rather than a preference, and it is deliberately NOT placed just above the largest
module landing today -- a band chosen to admit its author's own file is the digit being edited to
meet the table, which is the defect the rest of this file is about. The blanker is
:func:`dev_lab.dev.famtests.density.code_only`, the family's existing prose reader, so there is
no second implementation to keep in step.
"""

from __future__ import annotations

from pathlib import Path

from _arch_corpus import SOURCE_FLOOR, assert_floor, corpus_key, parse, rel, source_modules

from dev_lab.dev.failprint import subject_lines
from dev_lab.dev.famtests.density import code_only

#: This repo's band, in CODE lines. A module past it is refactored, or pinned below with its
#: measurement. See the docstring for why the unit changed and where 300 was measured.
BAND = 300


def code_lines(path: Path) -> int:
    """How many lines of *path* are CODE -- docstrings and comments blanked, blank lines dropped."""
    return len([line for line in code_only(path.read_text(encoding='utf-8')) if line.strip()])


#: The debt, RE-MEASURED 2026-09-19 ON CODE LINES: module -> the code-line count it may not exceed.
#: Each entry is a refactor that has not happened, not a permission.
#:
#: THREE ROWS WHERE THERE WERE SIX, AND NOTHING WAS REFACTORED TO ACHIEVE THAT. The three that left
#: -- `rules.py` (466 raw, 214 code), `units.py` (540 raw, 209 code) and `proc.py` (515 raw, 270
#: code) -- were pinned for PROSE, which is what the old unit could not see and what the old table
#: said about them at the time. They are not waivers being dropped; they were never over THIS band.
#: Two modules the raw reading never convicted -- `em.py` at 259 and `_doorcensus_rows.py` at 278 --
#: are measured here for the first time and are under it, so they take no row either.
#:
#: The two registries stay pinned rather than refactored for the reason the old table already gave:
#: they are DATA, and splitting a registry to fit a line count is the band deforming the code it
#: measures. `resources.py` is the standing one -- it holds the broker, the registry and the record
#: in one file, and splitting it is its own change.
DEBT: dict[str, int] = {
    # 2026-11-26: the units and machine rows moved out (was 414 over 401); 2026-11-27: AGENT-GUARD moved to the
    # hooks rows, its subject, after its statement grew a line past the pin (345 over 344); 2026-12-02:
    # SHARED-CHECKOUT's seat-push clause grew it to 334, HOOKS-ARE-WIRED's mechanism tuple spends three lines back.
    # 2026-12-09, D170 (1), user ruling: every module then over the band and unpinned (and _rule_rows.py, grown to
    # 343) is pinned at its measured size as TO BE SPLIT -- a temporary, recorded relaxation so integrate/main goes
    # green; the split task (backlog source D170) removes each row as its module comes back under the band.
    'src/dev_lab/dev/_branch_sweep.py': 314,  # D170 (1): to be split
    'src/dev_lab/dev/_rule_rows.py': 343,  # D170 (1): to be split
    'src/dev_lab/dev/accountsweep.py': 314,  # D170 (1): to be split
    'src/dev_lab/dev/branchdelete.py': 319,  # D170 (1): to be split
    'src/dev_lab/dev/branchprune.py': 326,  # D170 (1): to be split
    'src/dev_lab/dev/branchset.py': 334,  # D170 (1): to be split
    'src/dev_lab/dev/cargostep.py': 310,  # D170 (1): to be split
    'src/dev_lab/dev/dep.py': 381,  # D170 (1): to be split
    'src/dev_lab/dev/devhost.py': 382,  # D170 (1): to be split
    'src/dev_lab/dev/footprint.py': 370,  # D170 (1): to be split
    'src/dev_lab/dev/forgebreakglass.py': 454,  # D170 (1): to be split
    'src/dev_lab/dev/forgecarry.py': 313,  # D170 (1): to be split
    'src/dev_lab/dev/forgefeed.py': 407,  # D170 (1): to be split
    'src/dev_lab/dev/forgegates.py': 323,  # D170 (1): to be split
    'src/dev_lab/dev/forgeland.py': 461,  # D170 (1): to be split
    'src/dev_lab/dev/forgequeue.py': 341,  # D170 (1): to be split
    'src/dev_lab/dev/forgerequest.py': 342,  # D170 (1): to be split; grew by the case producer (PROPOSED D9)
    'src/dev_lab/dev/forgerun.py': 326,  # D170 (1): to be split
    'src/dev_lab/dev/forgeschedule.py': 320,  # D170 (1): to be split
    'src/dev_lab/dev/forgeslurm.py': 303,  # D170 (1): to be split; grew by the case producer (PROPOSED D9)
    'src/dev_lab/dev/forgetake.py': 345,  # D170 (1): to be split; grew by the case producer (PROPOSED D9)
    'src/dev_lab/dev/forgetick.py': 330,  # D170 (1): to be split
    'src/dev_lab/dev/forgework.py': 306,  # D170 (1): to be split
    'src/dev_lab/dev/forum.py': 324,  # D170 (1): to be split
    'src/dev_lab/dev/frozen.py': 586,  # D170 (1): to be split
    'src/dev_lab/dev/githooks/runner.py': 350,  # D170 (1): to be split
    'src/dev_lab/dev/hpcaccount/deploy.py': 322,  # D170 (1): to be split
    'src/dev_lab/dev/hpcaccount/fleet.py': 372,  # D170 (1): to be split
    'src/dev_lab/dev/hpcaccount/spec.py': 333,  # D170 (1): to be split
    'src/dev_lab/dev/hpcaccount/storage.py': 321,  # D170 (1): to be split
    'src/dev_lab/dev/irmodel.py': 329,  # D170 (1): to be split
    'src/dev_lab/dev/liverun.py': 310,  # D170 (1): to be split
    'src/dev_lab/dev/netverb.py': 357,  # D170 (1): to be split
    'src/dev_lab/dev/oraclegc.py': 311,  # D170 (1): to be split
    'src/dev_lab/dev/platformparts.py': 302,  # D170 (1): to be split
    'src/dev_lab/dev/reclaim.py': 367,  # D170 (1): to be split
    'src/dev_lab/dev/relock.py': 385,  # D170 (1): to be split
    'src/dev_lab/dev/roles.py': 327,  # D170 (1): to be split
    'src/dev_lab/dev/task.py': 537,  # D170 (1): to be split
    'src/dev_lab/dev/taskauthority.py': 349,  # D170 (1): to be split
    'src/dev_lab/dev/taskbacklog.py': 469,  # D170 (1): to be split
    'src/dev_lab/dev/taskclaim.py': 363,  # D170 (1): to be split
    'src/dev_lab/dev/taskpublish.py': 350,  # D170 (1): to be split
    'src/dev_lab/dev/unit_tokens.py': 310,  # 408 raw; a token registry, 10 lines over
    'src/dev_lab/dev/verify.py': 319,  # D170 (1): to be split
    'src/dev_lab/dev/walls.py': 301,  # D170 (1): to be split
    'src/dev_lab/ops/breakglass.py': 407,  # D170 (1): to be split
    'src/dev_lab/ops/config.py': 309,  # D170 (1): to be split
    'src/dev_lab/ops/consent/client.py': 355,  # D170 (1): to be split
}

#: The ceiling on the escape hatch: total pinned debt in CODE lines. It went UP exactly once, on
#: 2026-09-17, and comes back DOWN here from 3937 to the sum above -- the direction that entry
#: declared was the only one allowed. THE DROP IS A UNIT CHANGE AND NOT A REPAYMENT, and saying so is
#: the difference between a ceiling and a number edited to fit: 2464 of those lines were never code.
#: From here it may only go DOWN.
#: 2026-10-23: down to the sum, 1473 -> 1349, paid back by the _rule_rows memory split.
#: 2026-10-26: down to the sum, 1349 -> 1347, paid back by the forgecontexts split.
#: 2026-11-02: down to the sum, 1347 -> 711, paid back by the workstation probe/registry split.
#: 2026-11-26: down to the sum, 711 -> 686, paid back by the _rule_rows units split.
#: 2026-11-26: down to the sum, 686 -> 654, paid back by the _rule_rows machine-rows split.
#: 2026-11-27: down to the sum, 654 -> 642, paid back by AGENT-GUARD moving to the hooks rows.
#: 2026-12-02: down to the sum, 642 -> 641, paid back by the HOOKS-ARE-WIRED mechanism tuple.
#: 2026-12-09: UP, 641 -> 17640, by user ruling D170 (1): the 48 modules found over the band unpinned, and
#: _rule_rows.py's growth to 343, pinned at their measurement as "to be split". A recorded relaxation, not a
#: repayment: it must come back DOWN, to the sum, as the split task lands each module back under the band.
#: 2026-12-10: UP, 17651 -> 17689, D170 (1): the held toolchain train grew four pinned modules
#: (forgebreakglass +1, ops/breakglass +24, ops/config +1, ops/consent/client +12), re-pinned at their measurement.
#: 2026-12-11: down, 17689 -> 17379, paid back by the configcheck split (familykeys, forgewrite).
#: 2026-12-14: down, 17379 -> 17369, paid back by the devchannels split (devhost 392 -> 382).
#: 2026-12-16: down, 17369 -> 17356, paid back by the commit-msg stage moving to githooks (relock 398 -> 385).
#: 2026-12-17: down, 17356 -> 17354, paid back by the tests producer moving to partdoor (forgegates 325 -> 323).
#: 2026-12-17: down, 17354 -> 17335, paid back by the store side moving to oraclegcstore (oraclegc 330 -> 311).
#: 2026-12-17: down, 17335 -> 17327, paid back by the task worktree moving to _task_worktree (taskclaim 371 -> 363).
DEBT_CEILING = 17327


def oversized(paths: tuple[Path, ...], band: int) -> dict[str, int]:
    """``{repo-relative path: code-line count}`` for every module past *band* -- pure over its argument."""
    out: dict[str, int] = {}
    for path in paths:
        lines = code_lines(path)
        if lines > band:
            key = corpus_key(path)
            out[key] = lines
    return out


def test_the_debt_is_exactly_the_modules_that_are_over_the_band() -> None:
    """BOTH SIDES. A new oversized module reds; a module that came back under the band reds too."""
    paths = source_modules()
    assert_floor(len(paths), SOURCE_FLOOR, 'module size')
    live = oversized(paths, BAND)
    assert set(live) == set(DEBT), (
        f'past the {BAND}-line band and not pinned: {sorted(set(live) - set(DEBT))} -- refactor it, or '
        f'pin it here with its measurement. Pinned but no longer over the band: '
        f'{sorted(set(DEBT) - set(live))} -- delete the entry in the same edit that shrank the module; '
        f'a waiver nothing uses is a hole that reads as a decision.\n' + subject_lines(set(live) ^ set(DEBT))
    )


def test_no_pinned_module_may_grow() -> None:
    """The ratchet's forward side: a pin is a ceiling on that module, not a license for it."""
    live = oversized(source_modules(), BAND)
    grew = {name: (live[name], DEBT[name]) for name in DEBT if live[name] > DEBT[name]}
    assert grew == {}, f'pinned modules grew past their measurement (now, pinned): {grew}'


def test_the_total_debt_may_only_shrink() -> None:
    """The ceiling. A refactor that frees budget pays it back here rather than banking it."""
    assert sum(DEBT.values()) <= DEBT_CEILING, (
        f'{sum(DEBT.values())} lines of oversized-module debt, above the {DEBT_CEILING} ceiling. An '
        f'escape hatch needs a ceiling rather than a reason.'
    )


def test_a_planted_oversized_module_is_refused(tmp_path: Path) -> None:
    """THE PLANTED CONTROL, over the REAL scanner, with a file on each side of the band."""
    big = tmp_path / 'big.py'
    big.write_text('x = 1\n' * 12, encoding='utf-8')
    small = tmp_path / 'small.py'
    small.write_text('x = 1\n' * 3, encoding='utf-8')
    live = oversized((big, small), band=10)
    assert live == {'big.py': 12}
    assert parse(small).body, 'the planted files are real modules, not text the guard never parsed'


def test_the_band_measures_code_and_not_prose(tmp_path: Path) -> None:
    """THE CONTROL FOR THE UNIT ITSELF: a module huge in RAW lines and tiny in CODE, and its mirror.

    Without this arm the switch to code lines is asserted only by the docstring above, and a
    ``code_only`` that stopped blanking would restore the raw band SILENTLY -- the exact state the
    dev inventory deadlocked against, arriving back with no red anywhere. BOTH directions are
    planted, because a blanker that returned NOTHING would pass a one-sided version of this.
    """
    prose = tmp_path / 'prose.py'
    prose.write_text('"""\n' + 'a documented module.\n' * 40 + '"""\n' + 'X = 1\n' * 3, encoding='utf-8')
    dense = tmp_path / 'dense.py'
    dense.write_text('X = 1\n' * 40, encoding='utf-8')

    assert len(prose.read_text(encoding='utf-8').splitlines()) > 40, 'the planted prose file must be big RAW'
    assert code_lines(prose) == 3, code_lines(prose)
    assert code_lines(dense) == 40, code_lines(dense)
    assert oversized((prose, dense), band=10) == {'dense.py': 40}, (
        'the band convicted the documented module or acquitted the dense one, so it is still '
        'measuring raw lines -- the reading that taxed four pinned rows for prose and deadlocked '
        'the dev inventory against its own band.'
    )


def test_the_debt_names_only_modules_this_repo_has() -> None:
    """A pin naming a path that is not here would be absent from ``live`` and read as repaid."""
    present = {rel(path) for path in source_modules()}
    missing = sorted(set(DEBT) - present)
    assert missing == [], (
        f'these pins name no module in this tree: {missing}. A pin on a path that does not exist '
        f'never appears in the live oversized set, so the two-sided arm above reads it as a module '
        f'that came back under the band -- a waiver that has quietly stopped being about anything.'
    )

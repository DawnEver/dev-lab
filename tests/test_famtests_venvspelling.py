"""Adoption of the venv-spelling guard HERE, plus the arms that judge the guard itself.

The shared bodies live in :mod:`dev_lab.dev.famtests.venvspelling`; what is here is this
repo's own answers -- which tree, which floor -- and the controls that prove the reader convicts.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dev_lab.dev.failprint import subjects_of
from dev_lab.dev.famtests.venvspelling import (
    SANCTIONED_SPELLERS,
    Spelling,
    assert_a_planted_recipe_is_convicted,
    assert_only_the_resolver_spells_a_venv_interpreter,
    assert_the_resolver_is_still_consulted,
    scannable_text,
    spellings_in,
)
from dev_lab.dev.floors import FloorUnmet
from dev_lab.dev.venvpath import (
    CANDIDATE_RELATIVE_PATHS,
    VENV_INTERPRETER_GLOB,
    VENV_LAYOUTS,
    UnknownPlatform,
    current_os_name,
    hardcoded_spellings,
    portable,
    venv_interpreter,
)

#: This repo's kit source, the population the guard judges here.
SOURCE = Path(__file__).resolve().parent.parent / 'src'

#: MEASURED 2026-09-19 at 114 files under ``src``; RE-MEASURED 2026-10-01 at 131, when the forge
#: status/issue doors outgrew it -- the floor is raised rather than the margin widened. The floor is
#: on FILES READ: a walk that lost its root reports exactly what a clean tree reports, and this
#: scan's whole value is its silence.
#:
#: RE-MEASURED 2026-10-03 at 165 files (supervise landed); the floor was left at 150 then, because
#: 15 clear is inside the margin and the margin is what this arm reads.
#:
#: RE-MEASURED 2026-10-06 AT 191, after the viz tier's 3D slice landed its two modules (the protocol
#: and the shape only it draws, and the matplotlib frame that draws them). 191 against 150 is 41
#: clear -- ONE past the same 40-file margin -- so this arm said so rather than absorbing it. The
#: margin is unchanged at 40: a floor 41 files behind the tree no longer separates a clean walk from
#: a broken one, and widening the margin is how this arm is kept while the guard is given up.
#:
#: RE-MEASURED 2026-10-06 AT 192, the SAME DAY AND BY THE SAME ARITHMETIC, after the push-time branch-set hook
#: landed -- ONE-BRANCH-PER-SESSION refused AT PUSH TIME rather than only by the census that runs
#: after the push it judges. 192 against 151 is 41 clear, one past the margin again, and the answer is
#: the same one: the floor moves to 152 and the margin does not move.
#:
#: RE-MEASURED 2026-10-07 AT 193 after `dev.mergeaudit` landed: 193 against 152 is 41 clear, one past
#: the margin, so the floor moves to 153 and the margin does not move.
#:
#: RE-MEASURED 2026-10-08 AT 196 after the verdict-ledger lane merged (`dev.inflight`,
#: `dev.runcache`, `dev._deny_subagent_row`): 196 against 153 is 43 clear, three past the margin,
#: so the floor moves to 156 and the margin does not move.
#:
#: RE-MEASURED 2026-10-08 AT 204 after the opt-in `lab_commons.hpc` tier (seven modules) and
#: `lab_commons.width` landed: 204 against 156 is 48 clear, eight past the margin, so the floor moves to
#: 164 and the margin does not move.
#:
#: RE-MEASURED 2026-10-08 AT 208 after `hpc.grants`/`hpc.verdict`/`hpc.pytest_item` merged and
#: `lab_commons.config` landed: 208 against 164 is 44 clear, four past the margin, so the floor moves to
#: 168 and the margin does not move.
#:
#: RE-MEASURED 2026-10-08 AT 209 after `dev.family` landed: 209 against 168 is 41 clear, one past the
#: margin, so the floor moves to 169 and the margin does not move.
#:
#: RE-MEASURED 2026-10-09 AT 211 after `hpc.platforms` and `dev.platformparts` landed: 211 against 169 is
#: 42 clear, two past the margin, so the floor moves to 171 and the margin does not move.
#: RE-MEASURED 2026-10-09 AT 212 after the hpc verdict hardening landed: floor 172, margin unchanged.
#: RE-MEASURED 2026-10-09 AT 216 after hpc builds, collect, shell and records landed: floor 176, margin unchanged.
#: RE-MEASURED 2026-10-10 AT 218 after `hpc.retired` landed with the run/part rename: floor 178, margin unchanged.
#: RE-MEASURED 2026-10-10 AT 225 after the forge outbox, records, tick and route landed: floor 185, margin unchanged.
#: RE-MEASURED 2026-10-10 AT 226 when ``forgecli`` split out of ``forge``. 185 sat exactly 40 below
#: 225, so the next module redded; 195 leaves the band room on both sides.
#: RE-MEASURED 2026-10-11 AT 238 after the branch-flow modules: floor 205.
#: RE-TAKEN 2026-10-11 AT 248 (branch-flow plus the cluster tick): floor 220.
#: RE-TAKEN 2026-10-12 AT 262 (the forge owners, issue routing and hygiene modules): floor 230.
#: RE-TAKEN 2026-10-18 AT 328 (outcomes, compute, forge coalesce/unit): floor 317.
#: RE-TAKEN 2026-10-23 AT 261 (netverb, liverun, worktree archive, fleet deploy, automode): floor 235.
#: RE-TAKEN 2026-10-25 AT 289 (supervise moved in from lab-commons): floor 270.
#: RE-TAKEN 2026-10-31 AT 332 (affinity, unproduced, hosted parts, serial pass, run show): floor 310.
#: RE-TAKEN 2026-11-02 AT 357 (forgereview_declared, the door split, modules split by responsibility): floor 334.
#: RE-TAKEN 2026-11-04 AT 385 (blobfetch, break-glass client, reviewcode, the bundle review split): floor 360.
#: RE-MEASURED 2026-11-05: 403 kit files read (#99 adds four ops modules); the 40 margin is unchanged.
#: RE-TAKEN 2026-11-05 AT 411 (taskkeys, forgesecrets, plugin_settings, reviewcap, verdictenv): floor 385.
#: RE-TAKEN 2026-11-07 AT 426 (CI's walk; the 1106 milestones, forgemessages, ops backuprole and placement): floor 400.
#: RE-TAKEN 2026-11-07 AT 442 (CI's walk; the consent ops, forgescope, partrefs, prcurrent, locklag): floor 415.
#: RE-TAKEN 2026-11-08 AT 456 (the 11-08 wave: forgesubmit, prcontinue, agentpolicy, ops disk): floor 430.
#: RE-TAKEN 2026-11-10 AT 471 (CI's walk; the 11-09/11-10 waves: hpcaccount forget, configcheck): floor 445.
#: RE-TAKEN 2026-11-11 AT 485 (the 11-10 night wave: datadeps, dataconsumers, forgedataruns, giteaadmin, secretplace):
#: floor 460.
#: RE-TAKEN 2026-11-12 AT 501 (CI's walk; the 11-12 wave: sessionprs doors, reclaim triggers, ops protection):
#: floor 476.
#: RE-TAKEN 2026-11-12 AT 504 (the merged walk: the 11-12 wave plus the hpcaccount credential door): floor 479.
#: RE-TAKEN 2026-11-13 AT 528 (CI's walk on e2d492ff, the 11-13 wave): floor 503.
#: RE-TAKEN 2026-11-15 AT 544 (the 11-14 toolchain wave: taskgate, retention, mainsync, retentionrust): floor 519.
#: RE-TAKEN 2026-11-16 AT 580 (the toolchain wave: hookdispatch, backgroundrun, venv_resolver, codexdeny,
#: hpcaccount drift/declaration, the cicron and subagent-heavy rows): floor 555.
#: RE-TAKEN 2026-11-17 AT 596 (the 11-17 wave: repostate, hostedparts, deletejudge, pushdelete): floor 571.
#: RE-TAKEN 2026-11-19 AT 617 (the L3 refs: artifactfolder, artifactindex, artifactrestore, artifactstores): floor 592.
#: RE-TAKEN 2026-11-20 AT 631 (the 11-19 wave: roles, branch policy, storage roots, door doors): floor 606.
#: RE-TAKEN 2026-11-21 AT 656 (the 11-20 wave: ask, bringup, outputcode, a ledger carrier, size bands): floor 631.
#: RE-TAKEN 2026-11-23 AT 675 (the 11-21..23 wave: tickholder, tickwall, tickstop, look, largeobjects, msyspath):
#: floor 650 (was 631; 675 - 631 = 44 outgrew the 40 margin).
#: RE-TAKEN 2026-11-25 AT 726 (the 1124 wave: irschema, layout, writeroots, strayleaks, docrows, nativefirst):
#: floor 701 (726 - 650 = 76 outgrew the 40 margin).
#: RE-TAKEN 2026-11-27 AT 826 (CI's walk on 039122c read 825, plus hpcaccount.salvagerepo): floor 801
#: (826 - 701 = 125 outgrew the 40 margin).
#: RE-TAKEN 2026-11-30 AT 868 (the 11-28..30 waves: heavybox, forgereview_independent, writeallow, branchsetmigrate):
#: floor 843 (868 - 801 = 67 outgrew the 40 margin).
#: RE-TAKEN 2026-12-02 AT 904 (the 12-01 break-glass waves on eadc755a): floor 879 (904 - 843 = 61 outgrew the 40
#: margin).
#: RE-TAKEN 2026-12-02 AT 922 (the a03d4d14 waves: the module splits under the band, breakglassfrozen, forgebackfill):
#: floor 897 (922 - 879 = 43 outgrew the 40 margin).
#: RE-TAKEN 2026-12-03 AT 938 (the 20261202T180909Z break-glass wave on e02c9cc5): floor 913 (938 - 897 = 41
#: outgrew the 40 margin).
#: RE-TAKEN 2026-12-04 AT 957 (CI's walk on the 20261204T010923Z break-glass wave): floor 932 (957 - 913 = 44
#: outgrew the 40 margin).
#: RE-TAKEN 2026-12-09 AT 1033 (CI's walk on 98b077ed, the 12-05..06 break-glass waves): floor 1008
#: (1033 - 932 = 101 outgrew the 40 margin).
#: RE-TAKEN 2026-12-10 AT 1050 (CI's walk on the batch1-unblock PR #1880): floor 1025 (1050 - 1008 = 42 outgrew
#: the 40 margin).
#: RE-TAKEN 2026-12-11 AT 1066 (CI's walk on #1906 after the 12-11 landings): floor 1041 (1066 - 1025 = 41
#: outgrew the 40 margin).
#: RE-TAKEN 2026-12-13 AT 1082 (the walk on origin/integrate/main e4259a1e merged, #1934 and #1935 red): floor 1057
#: (1082 - 1041 = 41 outgrew the 40 margin).
#: RE-TAKEN 2026-12-14 AT 1099 (the walk on #1974 after D220 added four kit modules): floor 1074 (1099 - 1057 = 42
#: outgrew the 40 margin).
#: RE-TAKEN 2026-12-14 AT 1118 (red on integrate/main itself, ci.yml run 49389075064, blocking the nightly
#: promote; measured by CI's walk on #1986 6d951169): floor 1093 (1118 - 1074 = 44 outgrew the 40 margin).
#: RE-TAKEN 2026-12-19 AT 1134 (the walk on #2090 b72a40a28 after taskroles and cargowall): floor 1109 (1134 - 1093 =
#: 41 outgrew the 40 margin).
#: RE-TAKEN 2026-12-23 AT 1151 (the walk on #2227 after _frozen_pins and _frozen_unreceipted): floor 1126 (1151 - 1109
#: = 42 outgrew the 40 margin).
FILE_FLOOR = 1126


def _tree() -> dict[str, str]:
    """The kit as ``{repo-relative POSIX path: source}`` -- this repo's answer for the population."""
    return {path.relative_to(SOURCE).as_posix(): path.read_text(encoding='utf-8') for path in SOURCE.rglob('*.py')}


def test_only_the_resolver_spells_a_venv_interpreter() -> None:
    """THE PROPERTY. No file outside the sanctioned set spells a concrete venv interpreter."""
    assert_only_the_resolver_spells_a_venv_interpreter(files=_tree(), floor=FILE_FLOOR, what='dev-lab kit module')


def test_the_reader_convicts_a_planted_recipe_and_spares_the_narrative() -> None:
    """THE CONTROL, shared and taking no argument -- see the body for its three plants."""
    assert_a_planted_recipe_is_convicted()


def test_the_resolver_is_still_consulted() -> None:
    """THE OTHER SIDE. A resolver nothing calls is as wrong as a hardcoded path, and is silent."""
    assert_the_resolver_is_still_consulted()


def test_the_scan_has_a_floor_that_a_lost_root_trips() -> None:
    """A SCAN THAT READ NOTHING IS NOT A CLEAN SCAN -- the floor refuses, rather than passing."""
    with pytest.raises(FloorUnmet):
        assert_only_the_resolver_spells_a_venv_interpreter(files={}, floor=FILE_FLOOR, what='dev-lab kit module')


def test_the_floor_still_binds_on_the_tree_it_was_measured_against() -> None:
    """The high side, stated as the margin rather than as a second magic number."""
    read = len(_tree())
    assert read >= FILE_FLOOR, f'{read} files read, below the floor {FILE_FLOOR}'
    assert read - FILE_FLOOR <= 40, (
        f'{read} kit modules against a floor of {FILE_FLOOR}: the floor has been outgrown and no longer '
        f'separates a clean walk from a broken one. RE-MEASURE the floor; never widen this margin.'
    )


def test_the_sanctioned_set_is_named_and_is_exactly_the_resolver() -> None:
    """A NAMED SET, and EQUALITY -- a superset pin cannot say which module stopped resolving."""
    assert frozenset({'dev_lab/dev/venvpath.py'}) == SANCTIONED_SPELLERS


@pytest.mark.parametrize('os_name', sorted(VENV_LAYOUTS))
def test_both_platform_branches_resolve_on_whichever_box_runs_this(os_name: str) -> None:
    """BOTH BRANCHES, ON A WINDOWS BOX. The signal is an argument, which is the whole point.

    No macOS machine sits on a developer's desk here, so a resolver reading ``os.name`` internally
    would ship with its POSIX half never once executed locally. Taking the platform as an argument
    with no default is what makes this arm possible: it proves BOTH branches in ONE process, which
    a CI leg -- one platform per run -- cannot do however many platforms are added.

    WHAT THIS ARM DOES NOT CLAIM, and the sentence here used to overclaim by omission. It asserts
    the PATH and never opens it, so on its own it is the resolver agreeing with the table it is
    derived from. ``test_the_resolved_interpreter_is_a_file_that_exists_on_this_box`` below is the
    arm that opens the filesystem, and between them the pair is complete: this one covers every
    platform shallowly, that one covers the running platform to the disk.
    """
    resolved = venv_interpreter(os_name=os_name)
    assert resolved == '/'.join(VENV_LAYOUTS[os_name])
    assert '\\' not in resolved, 'a tracked artifact carries POSIX separators on both platforms'
    assert tuple(resolved.split('/')) in CANDIDATE_RELATIVE_PATHS


def test_an_unknown_platform_is_refused_rather_than_defaulted() -> None:
    """A guessed layout hands back a path that does not exist and reports a missing venv."""
    with pytest.raises(UnknownPlatform):
        venv_interpreter(os_name='vms')


def test_this_box_resolves_through_the_same_door() -> None:
    """``current_os_name`` is the ONE reader, so nothing else imports ``os`` to ask."""
    assert venv_interpreter(os_name=current_os_name()) in {'/'.join(p) for p in CANDIDATE_RELATIVE_PATHS}


def test_the_resolved_interpreter_is_a_file_that_exists_on_this_box() -> None:
    """THE ONE ARM THAT ASKS THE FILESYSTEM, and the only one whose answer differs by platform.

    WHAT WAS VACUOUS, and it was vacuous on every platform rather than only on macOS. Every other
    arm here compares a STRING to :data:`VENV_LAYOUTS` or to :data:`CANDIDATE_RELATIVE_PATHS` --
    the resolver agreeing with the constant it is derived from, which no venv anywhere has to exist
    for. ``test_this_box_resolves_through_the_same_door`` directly above is the sharpest of them
    and it still only checks set membership.

    WHAT IT IS AND IS NOT, under the user's ruling of 2026-09-19 that ``.venv`` and ``uv`` are a
    CONTRACT which guarantees ``bin/python`` on POSIX and ``Scripts/python.exe`` on Windows. That
    ruling means this arm is NOT discovering a layout -- the layout is promised, and
    :data:`VENV_LAYOUTS` is that promise written as data. What it does is CHECK THE PROMISE against
    the running box, which is worth exactly as much as any other declaration this family binds to
    a mechanism: ``uv`` is a third party, the guarantee is its to change, and this is the single
    place in the suite where a change to it would surface as a red rather than as a remedy string
    nobody can run. A contract with no reader is the shape this repository keeps convicting.

    SO BE PRECISE ABOUT WHAT THE CI LEGS BUY, because it is not the layout. ``ubuntu-latest`` is
    not new and has been building and running exactly ``.venv/bin/python`` all along -- ``uv sync``
    creates it and ``uv run --no-sync`` executes through it. The POSIX layout was therefore already
    exercised in CI; it was never ASSERTED, which is this arm. What the legs added to
    ``.github/workflows/ci.yml`` buy is that THIS KIT'S CODE runs on those platforms, and what had
    never run anywhere is Windows-in-CI and macOS-at-all.

    NOT CONDITIONAL, deliberately. An ``if .venv exists`` skip is how this arm would rejoin the
    vacuous set it was written to leave, and it would be greenest precisely on a runner that failed
    to build an environment. ``make verify`` is reached through this venv, so a suite running at
    all is a venv existing; a checkout where it does not is one that owes itself ``uv sync``.

    READS NO VERSION, and that is deliberate too: ``importlib.metadata.version`` and the live
    import disagree in this very checkout, because the install is editable. This arm asks the
    filesystem about a path and nothing else, so neither answer can steer it.

    ASKS THE RUNNING VENV, NOT THE CHECKOUT (2026-10-12): the cluster judges a bare per-sha tree from
    an environment kept outside it (``<root>/envs/<key>``), so ``<checkout>/.venv`` is a developer-checkout
    fact, and the contract this arm checks is the layout of whatever venv the suite is running in.
    """
    venv = Path(sys.prefix)
    assert venv != Path(sys.base_prefix), f'the suite runs outside any venv ({sys.executable}); the contract is unread'
    resolved = venv / Path(venv_interpreter(os_name=current_os_name())).relative_to('.venv')
    assert resolved.is_file(), (
        f'{resolved} does not exist. VENV_LAYOUTS says this platform (os.name='
        f'{current_os_name()!r}) keeps its venv interpreter there, and the filesystem disagrees -- '
        f'so either this checkout owes itself `uv sync`, or the uv/.venv contract has moved and '
        f'dev_lab.dev.venvpath.VENV_LAYOUTS is now wrong about this platform. Those are '
        f'different repairs and only the filesystem tells them apart, which is why this arm opens '
        f'it instead of comparing strings.'
    )


@pytest.mark.parametrize(
    ('command', 'expected'),
    [
        (
            './.venv/Scripts/python.exe -m dev_lab.dev.verify',
            f'./{VENV_INTERPRETER_GLOB} -m dev_lab.dev.verify',
        ),
        ('./.venv/bin/python -m dev_lab.dev.verify', f'./{VENV_INTERPRETER_GLOB} -m dev_lab.dev.verify'),
        ('.venv\\Scripts\\python.exe x', f'{VENV_INTERPRETER_GLOB} x'),
        ('.venv/bin/python3.12 x', f'{VENV_INTERPRETER_GLOB} x'),
        ('git push --force', 'git push --force'),
    ],
)
def test_portable_normalizes_every_spelling_and_leaves_the_rest_alone(command: str, expected: str) -> None:
    """Both layouts and both separators converge; a command naming no interpreter is untouched."""
    assert portable(command) == expected


def test_the_leading_anchor_survives_the_rewrite() -> None:
    """``./`` is the difference between THIS checkout's venv and whatever a lookup finds.

    ``glob_for``'s own rule is that nothing is prepended to a remedy; a rewriter that silently
    dropped the anchor would widen every row it touched, which is the opposite of that rule.
    """
    assert portable('./.venv/bin/python x').startswith('./')
    assert not portable('.venv/bin/python x').startswith('./')


def test_the_reader_reports_every_occurrence_and_keeps_duplicates() -> None:
    """The caller reports LINES, so two spellings on one line are two repairs rather than one."""
    both = '.venv/bin/python and .venv/Scripts/python.exe'
    assert len(hardcoded_spellings(both)) == 2
    assert hardcoded_spellings('git status') == ()


def test_a_code_site_and_a_recipe_site_are_told_apart() -> None:
    """The two carry different repairs, so a finding NAMES which rather than reporting a location."""
    windows = venv_interpreter(os_name='nt')
    code = spellings_in({'x.py': f'PATH = "{windows}"\n'})
    recipe = spellings_in({'x.py': f'"""D.\n\nRun::\n\n    PATH = "{windows}"\n"""\n'})
    assert [item.where for item in code] == ['code']
    assert [item.where for item in recipe] == ['recipe']
    assert isinstance(code[0], Spelling)


def test_an_unparsable_file_yields_nothing_rather_than_stopping_the_walk() -> None:
    """A fixture that does not parse is another guard's business, not a reason this one cannot read."""
    assert scannable_text('def (:\n') == ()


def test_a_comment_is_not_scanned_because_nobody_pastes_one_as_code() -> None:
    """Comments record the retirement; the replacement is named in ``venvpath``."""
    windows = venv_interpreter(os_name='nt')
    assert not spellings_in({'x.py': f'# it used to read {windows} here\nX = 1\n'})


def test_the_spelling_red_names_each_site_as_a_subject() -> None:
    """THE PLANTED CONTROL for the fingerprint: each convicted site is one subject line."""
    files = {'a.py': "PY = '.venv/Scripts/python.exe'\nQ = '.venv/bin/python'\n"}
    found = spellings_in(files, frozenset())
    assert len(found) == 2, found
    with pytest.raises(AssertionError) as red:
        assert_only_the_resolver_spells_a_venv_interpreter(files=files, sanctioned=(), floor=1, what='planted')
    assert subjects_of(str(red.value)) == {str(item) for item in found}

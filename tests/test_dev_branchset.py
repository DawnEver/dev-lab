"""ONE-BRANCH-PER-SESSION, driven on REAL repositories with a REAL bare origin.

The declaration, the census and the merge-and-delete candidates are each driven against
a planted repository, clean side first, so a guard that refuses everything cannot pass here.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.branchcensus import census
from dev_lab.dev.branchset import (
    BranchSet,
    BranchSetNotDeclared,
    KitOlderThanCheckout,
    branchset_from,
    declared_branchset,
    main,
    merge_candidates,
)
from dev_lab.dev.famtests.visibility import commit, plant_checkout

_GIT = shutil.which('git') or 'git'
_DECLARED = BranchSet(trunk='main', sessions=frozenset({'feat/session'}))


def _run(cwd: Path, *args: str) -> None:
    subprocess.run([_GIT, *args], cwd=cwd, check=True, capture_output=True, timeout=60)


def _manifest(root: Path, body: str) -> Path:
    (root / 'pyproject.toml').write_text(body, encoding='utf-8')
    return root


def test_the_declaration_is_read_from_the_manifest(tmp_path: Path) -> None:
    root = _manifest(tmp_path, "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = ['feat/a']\n")
    assert declared_branchset(root) == BranchSet('main', frozenset({'feat/a'}), ephemeral=('pr/*',))
    assert declared_branchset(root).declared == frozenset({'main', 'feat/a'})


@pytest.mark.parametrize(
    'body',
    [
        '',
        '[tool.dev_lab.branchset]\nsessions = []\n',
        "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = 'x'\n",
    ],
)
def test_an_undeclared_or_malformed_set_is_refused(tmp_path: Path, body: str) -> None:
    with pytest.raises(BranchSetNotDeclared):
        declared_branchset(_manifest(tmp_path, body))


def test_a_clean_checkout_reads_clean_and_planted_debris_is_named(tmp_path: Path) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    clean = census(work, _DECLARED)
    assert clean is not None
    assert (clean.undeclared_origin, clean.local_debt, clean.unpushed) == ((), (), ())

    _run(work, 'switch', '-q', '-c', 'feat/session')
    _run(work, 'push', '-q', 'origin', 'feat/session')
    _run(work, 'switch', '-q', '-c', 'feat/stray')
    commit(work, 'stray.txt')
    _run(work, 'push', '-q', 'origin', 'feat/stray')
    _run(work, 'switch', '-q', 'main')
    _run(work, 'branch', 'merged')
    _run(work, 'switch', '-q', '-c', 'wip')
    commit(work, 'wip.txt')
    _run(work, 'switch', '-q', 'main')

    found = census(work, _DECLARED)
    assert found is not None
    assert found.undeclared_origin == ('feat/stray',)
    assert found.local_debt == ('feat/stray', 'merged')
    assert found.unpushed == ('wip',)


def test_a_candidate_is_deletable_only_when_the_trunk_or_a_session_branch_holds_its_tip(tmp_path: Path) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'switch', '-q', '-c', 'feat/session')
    _run(work, 'switch', '-q', '-c', 'folded')
    commit(work, 'folded.txt')
    _run(work, 'switch', '-q', 'feat/session')
    _run(work, 'merge', '-q', '--ff-only', 'folded')
    _run(work, 'switch', '-q', '-c', 'open', 'main')
    commit(work, 'open.txt')
    _run(work, 'switch', '-q', 'main')
    _run(work, 'branch', 'landed')

    rows = {(row.name, row.where): row.deletable for row in merge_candidates(work, _DECLARED) or ()}
    assert rows == {('folded', 'local'): True, ('landed', 'local'): True, ('open', 'local'): False}


def test_the_cli_lists_the_candidates_from_the_declaration(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    _manifest(work, "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = []\n")
    _run(work, 'branch', 'landed')
    assert main(['--root', str(work)]) == 0
    assert 'delete  local   landed' in capsys.readouterr().out


def test_two_open_ephemeral_heads_are_declared_and_an_undeclared_branch_is_debt(tmp_path: Path) -> None:
    """Two open ``pr/*`` heads are declared by the namespace; PLANTED control: an unmerged ``feat/*`` is debt."""
    work = plant_checkout(tmp_path, trunk='main').work
    for name in ('pr/one', 'pr/two', 'feat/stray'):
        _run(work, 'switch', '-q', '-c', name, 'main')
        commit(work, f'{name.replace("/", "-")}.txt')
        _run(work, 'push', '-q', 'origin', name)
    _run(work, 'switch', '-q', 'main')
    with_stray = BranchSet('main', _DECLARED.sessions | {'feat/stray'}, ephemeral=('pr/*',))
    clean = census(work, with_stray)
    assert clean is not None
    assert clean.undeclared_origin == ()
    debt = census(work, BranchSet('main', _DECLARED.sessions, ephemeral=('pr/*',)))
    assert debt is not None
    assert debt.undeclared_origin == ('feat/stray',)


def test_an_omitted_ephemeral_is_the_family_pr_namespace_and_an_empty_list_opts_out() -> None:
    """``pr/*`` is the family's PR-head namespace, ruled once here rather than repeated in every manifest."""
    head = "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = ['integrate/main']\n"
    assert branchset_from(head, 'p').ephemeral == ('pr/*',)
    assert branchset_from(head + 'ephemeral = []\n', 'p').ephemeral == ()


def test_an_ephemeral_glob_is_declared_and_a_malformed_one_refused(tmp_path: Path) -> None:
    """The census reads an ephemeral-namespace branch as declared; a non-list is refused by name.

    PLANTED control: the same origin branch is debt to a set declaring no namespace.
    """
    head = "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = ['integrate/main']\n"
    found = branchset_from(head + "ephemeral = ['pr/*']\n", 'p')
    assert found.ephemeral == ('pr/*',)
    assert found.admits('pr/fix-3')
    assert not found.admits('feat/x')
    assert not found.is_ephemeral('integrate/main')
    with pytest.raises(BranchSetNotDeclared, match='ephemeral'):
        branchset_from(head + "ephemeral = 'pr/*'\n", 'p')
    work = plant_checkout(tmp_path, trunk='main').work
    _run(work, 'switch', '-q', '-c', 'pr/topic')
    commit(work, 'topic.txt')
    _run(work, 'push', '-q', 'origin', 'pr/topic')
    _run(work, 'switch', '-q', 'main')
    with_ns = BranchSet('main', _DECLARED.sessions, ephemeral=('pr/*',))
    read = census(work, with_ns)
    assert read is not None
    assert (read.undeclared_origin, read.local_debt) == ((), ())
    control = census(work, _DECLARED)
    assert control is not None
    assert control.undeclared_origin == ('pr/topic',)


def test_a_subdirectory_root_resolves_to_its_checkout(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Run from a subdirectory of a checkout, the declaration is the checkout's, not the subdirectory's."""
    work = plant_checkout(tmp_path, trunk='main').work
    _manifest(work, "[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = []\n")
    _run(work, 'branch', 'landed')
    sub = work / '.claude' / 'notes' / 'x'
    sub.mkdir(parents=True)
    assert main(['--root', str(sub)]) == 0
    assert 'delete  local   landed' in capsys.readouterr().out


def test_a_root_outside_any_checkout_is_refused_by_name(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """PLANTED CONTROL: no checkout above the root -> exit 2 naming it, never a TOML traceback."""
    assert main(['--root', str(tmp_path)]) == 2
    out = capsys.readouterr().out
    assert 'is not inside a git checkout' in out
    assert '--root' in out


def test_a_tip_the_integration_branch_holds_is_deletable_though_no_session_declares_it(tmp_path: Path) -> None:
    work = plant_checkout(tmp_path, trunk='main').work
    _manifest(work, '[tool.dev_lab.integrator]\nintegration = "integ"\n')
    _run(work, 'switch', '-q', '-c', 'integ')
    _run(work, 'switch', '-q', '-c', 'landed-on-integ')
    commit(work, 'landed.txt')
    _run(work, 'switch', '-q', 'integ')
    _run(work, 'merge', '-q', '--ff-only', 'landed-on-integ')
    _run(work, 'switch', '-q', '-c', 'open', 'main')
    commit(work, 'open.txt')
    _run(work, 'switch', '-q', 'main')

    rows = {
        (row.name, row.where): row.deletable
        for row in merge_candidates(work, BranchSet(trunk='main', sessions=frozenset())) or ()
    }
    assert rows[('landed-on-integ', 'local')] is True, 'the integration branch holds it: deletable, as on origin'
    assert rows[('open', 'local')] is False, 'PLANTED CONTROL: an unlanded branch stays'


def test_an_unknown_branchset_key_names_installed_dev_lab_and_the_venvfollow_door() -> None:
    """O97: KitOlderThanCheckout names installed dev_lab (not lab-commons) and carries one venvfollow ``Door:``."""
    with pytest.raises(KitOlderThanCheckout) as raised:
        branchset_from("[tool.dev_lab.branchset]\ntrunk = 'main'\nfuture_key = 'x'\n", 'rev:pyproject.toml')
    text = str(raised.value)
    assert 'installed dev_lab' in text, text
    assert 'lab-commons' not in text, text
    assert 'dev_lab.dev.venvfollow --root <checkout>' in text, text
    assert 'worktree' in text, text
    assert text.count('Door:') == 1, text
    assert names_its_door(text), text

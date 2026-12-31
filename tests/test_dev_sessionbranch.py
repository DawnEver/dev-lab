"""The session-branch invariants, each through a REAL ``git push`` to a bare origin and a REAL pre-push hook.

P2 PUBLISH-IS-THE-LOCAL-REF, P3 SESSION-HISTORY-ONLY-GROWS, P4 INTEGRATION-IS-MERGES-ONLY -- and P1
ONE-WRITER-PER-SESSION-BRANCH, proved to be git's own mechanisms. Every refusal has its planted control: the
same push, made the right way, lands. Names are declared non-defaults (``int/line``, ``stable``, ``feat/s``).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import _sessionbranch_task, sessionbranch, taskhead
from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.branchset import KitOlderThanCheckout, branchset_from
from dev_lab.dev.breakglass import notices
from dev_lab.dev.lanepolicy import KitOlderThanDeclaration, load_policy, policy_from
from dev_lab.dev.metrics import BYPASS, HAND_ACTION, read
from dev_lab.dev.native_session import harness_keys
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.sessionbranch import MACHINE_BRANCHES, P2, P3, P5, P6, P7, head_refusals, refusals
from dev_lab.dev.taskledger import DOOR, slug_named

_GIT = shutil.which('git') or 'git'
_BASE = 'integrate/main'  # the integration branch whose declaration names the forge
_DECL = (
    "[tool.dev_lab.branchset]\ntrunk = 'stable'\nsessions = ['int/line', 'feat/s']\n\n"
    "[tool.dev_lab.integrator]\nintegration = 'int/line'\ntrunk = 'stable'\n"
)
_TEST = 'def test_a():\n    assert True\n\n\ndef test_b():\n    assert 1\n'


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'core.hooksPath=', *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
        timeout=60,
    )
    return done.stdout.strip()


def _push(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """``git push origin <args>`` through the installed pre-push hook, as a HUMAN: no agent session (P7 unjudged)."""
    return subprocess.run(
        [_GIT, 'push', 'origin', *args],
        check=False,
        env={k: v for k, v in os.environ.items() if k not in harness_keys()},
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=120,
    )


def _remote(cwd: Path, branch: str) -> str:
    out = _git(cwd, 'ls-remote', 'origin', f'refs/heads/{branch}')
    return out.split()[0] if out else ''


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone of origin with the three declared branches published, the hook installed."""
    origin = tmp_path / 'origin.git'
    _git(tmp_path, 'init', '--bare', '-b', 'stable', str(origin))
    work = tmp_path / 'work'
    _git(tmp_path, 'clone', str(origin), str(work))
    (work / 'pyproject.toml').write_text(_DECL, encoding='utf-8')
    (work / 'tests').mkdir()
    (work / 'tests' / 'test_a.py').write_text(_TEST, encoding='utf-8')
    _git(work, 'checkout', '-b', 'stable')
    _git(work, 'add', '.')
    _git(work, 'commit', '-m', 'chore: seed')
    for branch in ('int/line', 'feat/s', 'lane/x'):
        _git(work, 'branch', branch)
    _git(work, 'push', 'origin', 'stable', 'int/line', 'feat/s')
    hooks = tmp_path / 'hooks'
    hooks.mkdir()
    python = Path(sys.executable).as_posix()
    (hooks / 'pre-push').write_text(
        f'#!/bin/sh\nexec "{python}" -m dev_lab.dev.sessionbranch "$@"\n', encoding='utf-8', newline='\n'
    )
    (hooks / 'pre-push').chmod(0o755)
    _git(work, 'config', 'core.hooksPath', hooks.as_posix())
    _git(work, 'config', 'user.name', 't')
    _git(work, 'config', 'user.email', 't@t')
    return work


# --- P2 PUBLISH-IS-THE-LOCAL-REF --------------------------------------------------------------------


@pytest.mark.parametrize('spec', ['HEAD:feat/s', 'lane/x:feat/s', 'HEAD:int/line'])
def test_a_session_branch_published_from_another_ref_is_refused(repo: Path, spec: str) -> None:
    _git(repo, 'checkout', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: unreviewed')
    done = _push(repo, spec)
    assert done.returncode != 0, done.stderr
    assert 'PUBLISH-IS-THE-LOCAL-REF' in done.stderr
    assert _remote(repo, spec.split(':')[1]) != _git(repo, 'rev-parse', 'HEAD')


def test_a_detached_head_is_refused_and_the_branches_own_ref_lands(repo: Path) -> None:
    _git(repo, 'checkout', 'feat/s')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: s')
    _git(repo, 'checkout', '--detach')
    assert 'PUBLISH-IS-THE-LOCAL-REF' in _push(repo, 'HEAD:feat/s').stderr
    _git(repo, 'checkout', 'feat/s')
    done = _push(repo, 'HEAD:feat/s')
    assert done.returncode == 0, done.stderr
    assert _remote(repo, 'feat/s') == _git(repo, 'rev-parse', 'feat/s')


def test_a_branch_needs_no_checkout_to_be_published(repo: Path) -> None:
    """Not bound to a directory: ``git push origin feat/s`` from a checkout on another branch lands."""
    _git(repo, 'branch', '-f', 'feat/s', _git(repo, 'commit-tree', 'stable^{tree}', '-p', 'stable', '-m', 'feat: s'))
    _git(repo, 'checkout', 'lane/x')
    done = _push(repo, 'feat/s')
    assert done.returncode == 0, done.stderr


def test_a_bare_tip_is_told_to_point_the_local_branch_at_it(repo: Path) -> None:
    """The door works when the branch already exists here: ``git branch -f``, never ``git switch -c``."""
    _git(repo, 'branch', 'pr/t/integration', 'stable')
    _git(repo, 'checkout', '--detach')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: y')
    sha = _git(repo, 'rev-parse', 'HEAD')
    done = _push(repo, f'{sha}:refs/heads/pr/t/integration')
    assert done.returncode != 0, done.stderr
    pushed = 'python -m dev_lab.dev.netverb -- git push origin pr/t/integration'
    assert f'`git branch -f pr/t/integration {sha}` then {pushed}' in done.stderr
    assert names_its_door(done.stderr)
    assert 'switch -c' not in done.stderr
    _git(repo, 'branch', '-f', 'pr/t/integration', sha)
    assert _push(repo, 'pr/t/integration').returncode == 0


def test_a_bare_tip_of_a_branch_checked_out_elsewhere_names_that_worktree(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / 'other'
    _git(repo, 'worktree', 'add', '-b', 'pr/t/z', str(other), 'stable')
    _git(repo, 'checkout', '--detach')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: z')
    done = _push(repo, 'HEAD:refs/heads/pr/t/z')
    assert done.returncode != 0, done.stderr
    assert other.resolve().as_posix() in done.stderr
    assert 'python -m dev_lab.dev.netverb -- git push origin pr/t/z' in done.stderr


def test_a_deleted_branch_is_restored_at_an_older_tip_its_local_branch_holds(repo: Path, tmp_path: Path) -> None:
    """#1991: origin lost a landed branch while the lane held one unpublished commit; no door restored the landed tip.

    PLANTED CONTROLS: the same bare sha onto a branch origin still holds, and a sha the local branch does not hold,
    stay refused -- and the refusal names the restore door.
    """
    _git(repo, 'checkout', '-b', 'pr/t/integration', 'stable')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: landed')
    landed = _git(repo, 'rev-parse', 'HEAD')
    assert _push(repo, 'pr/t/integration').returncode == 0
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: not yet')
    _git(repo, 'checkout', '--detach', 'stable')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: elsewhere')
    stray = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'checkout', 'pr/t/integration')
    held = _push(repo, f'{stray}:refs/heads/pr/t/integration')
    assert held.returncode != 0, held.stderr  # origin still holds it: a bare sha is no restore
    _git(tmp_path / 'origin.git', 'update-ref', '-d', 'refs/heads/pr/t/integration')
    done = _push(repo, f'{stray}:refs/heads/pr/t/integration')
    assert done.returncode != 0, done.stderr
    assert 'netverb -- git push origin <sha>:refs/heads/pr/t/integration' in done.stderr, done.stderr
    done = _push(repo, f'{landed}:refs/heads/pr/t/integration')
    assert done.returncode == 0, done.stderr
    assert _remote(repo, 'pr/t/integration') == landed


def _feature_push(said: str) -> list[str]:
    """Every ``push ... origin pr/<task>/<feature>`` (or flat ``pr/<feature>``) *said* names: a head D103 forbids."""
    pushed = re.findall(r'push(?: -u)? origin (pr/[^\s`;,]+)', said)
    return [head for head in pushed if taskhead.task_of(head.replace('<task>', 'task')) is None]


def test_a_feature_pushed_under_another_pr_name_is_told_to_fold_into_its_task_integration(repo: Path) -> None:
    """D103: the P2 door once renamed the branch to the pushed ``pr/<task>/<feature>`` name -- a head P6 refuses."""
    _git(repo, 'checkout', '-b', 'pr/t/x-sync')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    done = _push(repo, 'HEAD:pr/t/x-pinn')
    assert done.returncode != 0, done.stderr
    assert 'PUBLISH-IS-THE-LOCAL-REF' in done.stderr
    assert taskhead.fold_door('pr/t/x-sync', 'pr/t/integration') in done.stderr
    assert 'git branch -m' not in done.stderr
    assert _feature_push(done.stderr) == [], done.stderr
    assert _feature_push('`push -u origin pr/t/x-pinn`') == ['pr/t/x-pinn'], 'PLANTED: the probe sees a feature push'


def test_the_p6_door_folds_an_undeclared_branch_into_a_task_integration_branch(repo: Path) -> None:
    """D103: P6's door once renamed ``fix/z`` to ``pr/z`` (or ``pr/<task>/z``) and pushed that; it folds now."""
    [said] = _narrowed(repo, 'fix/z')
    assert 'git merge fix/z' in said
    assert re.search(r'git push origin pr/[^/\s]+/integration\b', said), said
    assert 'git branch -m' not in said
    assert _feature_push(said) == [], said


# --- P3 SESSION-HISTORY-ONLY-GROWS ------------------------------------------------------------------


def test_a_rewritten_session_branch_is_refused_even_forced(repo: Path) -> None:
    _git(repo, 'checkout', 'feat/s')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: one')
    assert _push(repo, 'feat/s').returncode == 0
    _git(repo, 'commit', '--amend', '--allow-empty', '-m', 'feat: one, rewritten')
    done = _push(repo, '--force', 'feat/s')
    assert done.returncode != 0
    assert 'SESSION-HISTORY-ONLY-GROWS' in done.stderr


def test_deleting_a_session_branch_is_refused(repo: Path) -> None:
    done = _push(repo, ':feat/s')
    assert done.returncode != 0
    assert 'SESSION-HISTORY-ONLY-GROWS' in done.stderr
    assert _remote(repo, 'feat/s')


def test_every_p3_refusal_names_its_door_on_a_line_the_wall_ledger_reads(repo: Path) -> None:
    """B38: a P3 wall reached the Stop hook recorded as naming no door -- its door was folded onto the cause line.

    Both refusals, the rewrite and the deletion, name their door on a ``Door:`` line of its own.
    """
    _git(repo, 'checkout', 'feat/s')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: one')
    assert _push(repo, 'feat/s').returncode == 0
    _git(repo, 'commit', '--amend', '--allow-empty', '-m', 'feat: one, rewritten')
    forced = _push(repo, '--force', 'feat/s').stderr
    deleted = _push(repo, ':feat/s').stderr
    for stderr in (forced, deleted):
        assert P3 in stderr
        assert names_its_door(stderr), stderr
    assert 'never force' in forced
    assert 'sessions' in deleted, 'the door of a declared branch is its retirement from the branch set'


def test_a_deletion_reads_the_branch_set_from_head_never_the_deleted_tip(repo: Path) -> None:
    """A deletion pushes no content: the deleted ref's old tip predating the table cannot refuse it.

    PLANTED control: the same HEAD declaration still refuses deleting a declared session branch.
    """
    empty = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'  # git's empty tree: no pyproject.toml at all
    _git(repo, 'branch', 'old/x', _git(repo, 'commit-tree', empty, '-m', 'chore: predates the table'))
    _git(repo.parent / 'origin.git', 'fetch', str(repo), 'old/x:refs/heads/old/x')
    assert _remote(repo, 'old/x')
    done = _push(repo, '--delete', 'old/x')
    assert done.returncode == 0, done.stderr
    assert not _remote(repo, 'old/x')
    refused = _push(repo, '--delete', 'feat/s')
    assert P3 in refused.stderr
    assert _remote(repo, 'feat/s')


def test_a_deletion_is_judged_by_the_integration_branch_never_a_stale_checkout(repo: Path) -> None:
    """The 2026-10-17 defect: a checkout whose manifest still declares a RETIRED key cannot judge a deletion.

    A deletion carries no content, so ``origin/<integration>``'s declaration judges it. PLANTED controls: the
    same stale checkout still cannot delete a session branch, and a CONTENT push of the stale tip is judged by
    that tip -- refused, naming the retired key.
    """
    _git(repo, 'checkout', '-b', 'old/x')
    stale = _DECL.replace("sessions = ['int/line', 'feat/s']", "sessions = ['int/line', 'feat/s']\nupdate = 'u/l'")
    (repo / 'pyproject.toml').write_text(stale, encoding='utf-8')
    _git(repo, 'commit', '-am', 'chore: a manifest from before the retirement')
    _git(repo.parent / 'origin.git', 'fetch', str(repo), 'old/x:refs/heads/old/x')
    done = _push(repo, '--delete', 'old/x')
    assert done.returncode == 0, done.stderr
    assert not _remote(repo, 'old/x')
    refused = _push(repo, '--delete', 'feat/s')
    assert P3 in refused.stderr
    assert _remote(repo, 'feat/s')
    _git(repo, 'branch', '-f', 'feat/s', 'HEAD')
    content = _push(repo, 'feat/s')
    assert content.returncode != 0
    assert 'update is retired' in content.stderr
    assert _remote(repo, 'feat/s') != _git(repo, 'rev-parse', 'HEAD')


# --- P4 INTEGRATION-IS-MERGES-ONLY ------------------------------------------------------------------


def _merge(repo: Path, branch: str, message: str) -> str:
    """A two-parent commit of ``int/line`` and *branch* on the merged tree, moved onto ``int/line``."""
    tree = _git(repo, 'merge-tree', '--write-tree', 'int/line', branch).splitlines()[0]
    sha = _git(repo, 'commit-tree', tree, '-p', 'int/line', '-p', branch, '-m', message)
    _git(repo, 'branch', '-f', 'int/line', sha)
    return sha


def test_a_plain_commit_on_the_integration_branch_is_refused(repo: Path) -> None:
    _git(repo, 'checkout', 'int/line')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: straight onto integration')
    done = _push(repo, 'int/line')
    assert done.returncode != 0
    assert 'INTEGRATION-IS-MERGES-ONLY' in done.stderr
    assert 'not a merge' in done.stderr


def test_a_merge_naming_its_branch_lands_and_one_naming_none_is_refused(repo: Path) -> None:
    _git(repo, 'checkout', 'lane/x')
    (repo / 'x.txt').write_text('x\n', encoding='utf-8')
    _git(repo, 'add', 'x.txt')
    _git(repo, 'commit', '-m', 'feat: x')
    _git(repo, 'checkout', 'stable')
    _merge(repo, 'lane/x', 'chore(merge): lane/x into int/line')
    done = _push(repo, 'int/line')
    assert done.returncode != 0
    assert 'Merged-Branch' in done.stderr
    _git(repo, 'branch', '-f', 'int/line', 'int/line^1')
    _merge(repo, 'lane/x', 'chore(merge): lane/x into int/line\n\nMerged-Branch: lane/x\n')
    done = _push(repo, 'int/line')
    assert done.returncode == 0, done.stderr


def test_a_merge_that_loses_a_test_unnamed_is_refused_and_lands_once_named(repo: Path) -> None:
    _git(repo, 'checkout', 'lane/x')
    (repo / 'tests' / 'test_a.py').write_text('def test_a():\n    assert True\n', encoding='utf-8')
    _git(repo, 'commit', '-am', 'test: drop b')
    _git(repo, 'checkout', 'feat/s')
    (repo / 'feat.txt').write_text('f\n', encoding='utf-8')
    _git(repo, 'add', 'feat.txt')
    _git(repo, 'commit', '-m', 'feat: f')
    _git(repo, 'checkout', 'stable')
    base = _git(repo, 'rev-parse', 'int/line')
    message = 'chore(merge): feat/s into int/line\n\nMerged-Branch: feat/s\n'
    lost = _git(repo, 'commit-tree', 'lane/x^{tree}', '-p', base, '-p', 'feat/s', '-m', message)
    _git(repo, 'branch', '-f', 'int/line', lost)
    done = _push(repo, 'int/line')
    assert done.returncode != 0
    assert 'LOST test_b' in done.stderr
    named = message + 'Merge-Audit: LOST test_b -- dropped on purpose\n'
    _git(
        repo,
        'branch',
        '-f',
        'int/line',
        _git(repo, 'commit-tree', 'lane/x^{tree}', '-p', base, '-p', 'feat/s', '-m', named),
    )
    done = _push(repo, 'int/line')
    assert done.returncode == 0, done.stderr


def test_creating_the_integration_branch_judges_only_commits_after_the_declared_start(
    repo: Path, tmp_path: Path
) -> None:
    _git(tmp_path / 'origin.git', 'update-ref', '-d', 'refs/heads/int/line')
    _git(repo, 'checkout', 'stable')
    done = _push(repo, 'int/line')
    assert done.returncode != 0
    assert 'merges_only_since' in done.stderr
    seed = _git(repo, 'rev-parse', 'stable')
    _git(repo, 'checkout', 'lane/x')
    text = (repo / 'pyproject.toml').read_text(encoding='utf-8')
    (repo / 'pyproject.toml').write_text(text + f"merges_only_since = '{seed}'\n", encoding='utf-8')
    _git(repo, 'commit', '-am', 'chore: start INTEGRATION-IS-MERGES-ONLY at the seed')
    message = 'chore(merge): lane/x into int/line\n\nMerged-Branch: lane/x\n'
    merge = _git(repo, 'commit-tree', 'lane/x^{tree}', '-p', seed, '-p', 'lane/x', '-m', message)
    _git(repo, 'branch', '-f', 'int/line', merge)
    _git(repo, 'checkout', 'stable')
    done = _push(repo, 'int/line')
    assert done.returncode == 0, done.stderr


def _fresh(tmp_path: Path) -> Path:
    """A clone of an EMPTY origin on ``int/line``, the pre-push hook installed: a new repo before its first push."""
    origin = tmp_path / 'fresh.git'
    _git(tmp_path, 'init', '--bare', '-b', 'stable', str(origin))
    work = tmp_path / 'fresh'
    _git(tmp_path, 'clone', str(origin), str(work))
    _git(work, 'checkout', '-b', 'int/line')
    hooks = tmp_path / 'hooks'
    hooks.mkdir()
    (hooks / 'pre-push').write_text(
        f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" -m dev_lab.dev.sessionbranch "$@"\n',
        encoding='utf-8',
        newline='\n',
    )
    (hooks / 'pre-push').chmod(0o755)
    _git(work, 'config', 'core.hooksPath', hooks.as_posix())
    return work


def _scaffold(work: Path, message: str, *, declares: bool) -> None:
    """A non-merge commit; *declares* writes ``merges_only_since = 'declaration'`` into its pyproject."""
    (work / 'pyproject.toml').write_text(_DECL + ("merges_only_since = 'declaration'\n" if declares else ''), 'utf-8')
    (work / f'{len(list(work.glob("*.txt")))}.txt').write_text(message, encoding='utf-8')
    _git(work, 'add', '.')
    _git(work, 'commit', '-m', message)


def test_a_lone_root_commit_declaring_declaration_creates_the_integration_branch(tmp_path: Path) -> None:
    work = _fresh(tmp_path)
    _scaffold(work, 'chore: family root', declares=True)
    done = _push(work, 'int/line')
    assert done.returncode == 0, done.stderr
    assert _remote(work, 'int/line') == _git(work, 'rev-parse', 'int/line')


def test_scaffold_commits_whose_last_declares_declaration_create_the_integration_branch(tmp_path: Path) -> None:
    work = _fresh(tmp_path)
    _scaffold(work, 'chore: family root', declares=False)
    _scaffold(work, 'feat: scaffold', declares=False)
    _scaffold(work, 'chore: start INTEGRATION-IS-MERGES-ONLY', declares=True)
    done = _push(work, 'int/line')
    assert done.returncode == 0, done.stderr


def test_a_non_merge_after_the_declaring_commit_is_refused(tmp_path: Path) -> None:
    work = _fresh(tmp_path)
    _scaffold(work, 'chore: family root', declares=True)
    _scaffold(work, 'feat: not a merge', declares=True)
    refused = _push(work, 'int/line')
    assert refused.returncode != 0
    assert 'INTEGRATION-IS-MERGES-ONLY' in refused.stderr
    assert 'is not a merge' in refused.stderr


def test_creating_the_integration_branch_with_no_start_declared_names_declaration(tmp_path: Path) -> None:
    work = _fresh(tmp_path)
    _scaffold(work, 'chore: family root', declares=False)
    refused = _push(work, 'int/line')
    assert refused.returncode != 0
    assert '"declaration"' in refused.stderr


def test_a_push_that_drops_the_integrator_table_is_judged_by_the_table_origin_held(repo: Path) -> None:
    """PLANTED: a plain commit deleting the declaration cannot switch the merges-only audit off on its own push."""
    _git(repo, 'checkout', 'int/line')
    (repo / 'pyproject.toml').write_text(_DECL.split('[tool.dev_lab.integrator]', maxsplit=1)[0], encoding='utf-8')
    _git(repo, 'commit', '-am', 'chore: drop the integrator table')
    done = _push(repo, 'int/line')
    assert done.returncode != 0
    assert 'INTEGRATION-IS-MERGES-ONLY' in done.stderr


def test_a_push_is_judged_by_its_pushed_tip_never_the_working_tree(repo: Path) -> None:
    """PLANTED: a working tree holding garbage and a retired key changes no verdict either way."""
    (repo / 'pyproject.toml').write_text('this is [not toml\n[tool.dev_lab.integrator]\nhost = "G"\n', encoding='utf-8')
    _git(repo, 'branch', '-f', 'feat/s', _git(repo, 'commit-tree', 'stable^{tree}', '-p', 'feat/s', '-m', 'feat: s'))
    done = _push(repo, 'feat/s')
    assert done.returncode == 0, done.stderr
    _git(
        repo, 'branch', '-f', 'lane/x', _git(repo, 'commit-tree', 'stable^{tree}', '-p', 'feat/s', '-m', 'feat: other')
    )
    refused = _push(repo, 'lane/x:feat/s')
    assert P2 in refused.stderr, 'the guard still judges, from the pushed tip'


def test_two_sessions_in_two_worktrees_of_one_repo_on_one_host_never_share_a_writer(repo: Path, tmp_path: Path) -> None:
    """ONE-WRITER-PER-SESSION-BRANCH is git's own: one checkout per branch locally, compare-and-swap remotely."""
    _git(repo, 'checkout', 'stable')
    first, second = tmp_path / 'wt-a', tmp_path / 'wt-b'
    _git(repo, 'worktree', 'add', str(first), 'feat/s')
    taken = subprocess.run(
        [_GIT, 'worktree', 'add', str(second), 'feat/s'],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    assert taken.returncode != 0, 'a second worktree checked out a branch another session holds'
    _git(repo, 'worktree', 'add', str(second), 'lane/x')
    _git(second, 'commit', '--allow-empty', '-m', 'feat: the other session')
    assert _push(second, 'lane/x:feat/s').returncode != 0, 'publishing onto the other session branch'
    other = tmp_path / 'other-host'
    _git(tmp_path, 'clone', '-q', '-b', 'feat/s', str(tmp_path / 'origin.git'), str(other))
    _git(other, 'commit', '--allow-empty', '-m', 'feat: a clone that went first')
    assert (
        subprocess.run([_GIT, 'push', 'origin', 'feat/s'], cwd=other, capture_output=True, check=False).returncode == 0
    )
    _git(first, 'commit', '--allow-empty', '-m', 'feat: on a stale tip')
    stale = _push(first, 'feat/s')
    assert stale.returncode != 0, 'a stale tip overwrote the other writer'
    assert P3 in stale.stderr, 'git hands the hook the real remote tip: the stale push is judged before it is sent'
    assert P3 in _push(first, '--force', 'feat/s').stderr, 'the force that would bypass it'
    _git(first, 'pull', '-q', '--no-rebase', '--no-edit', 'origin', 'feat/s')
    landed = _push(first, 'feat/s')
    assert landed.returncode == 0, landed.stderr


# --- P5 INTEGRATION-TAKES-ONLY-FORGE-MERGES ---------------------------------------------------------


def test_with_forge_merges_declared_even_an_audited_merge_push_is_refused(repo: Path, tmp_path: Path) -> None:
    """Integration moves only by the forge's server-side PR merge; a client push adding any commit is refused.

    PLANTED controls: the SAME audited merge lands when the declaration is absent (P4 alone); and once the
    forge's merge is on origin, pushing the integration branch at that tip adds nothing and passes.
    """
    seed = _git(repo, 'rev-parse', 'stable')
    _git(repo, 'checkout', 'lane/x')
    (repo / 'x.txt').write_text('x\n', encoding='utf-8')
    _git(repo, 'add', 'x.txt')
    _git(repo, 'commit', '-m', 'feat: x')
    _git(repo, 'checkout', 'stable')
    message = 'chore(merge): lane/x into int/line\n\nMerged-Branch: lane/x\n'
    control = _merge(repo, 'lane/x', message)
    assert _push(repo, 'int/line').returncode == 0, 'P4 alone admits the audited merge'
    _git(repo, 'checkout', 'lane/x')
    text = (repo / 'pyproject.toml').read_text(encoding='utf-8')
    (repo / 'pyproject.toml').write_text(text + f"pr_merges_since = '{seed}'\n", encoding='utf-8')
    _git(repo, 'commit', '-am', 'chore: integration takes only forge merges')
    _git(repo, 'checkout', 'stable')
    refused_sha = _merge(repo, 'lane/x', message.replace('lane/x into', 'lane/x again into'))
    done = _push(repo, 'int/line')
    assert done.returncode != 0
    assert P5 in done.stderr
    assert _remote(repo, 'int/line') == control
    origin = tmp_path / 'origin.git'
    _git(repo, 'push', 'origin', f'{refused_sha}:refs/forge/merged')  # the objects reach the forge ...
    _git(origin, 'update-ref', 'refs/heads/int/line', refused_sha)  # ... and it merges server-side
    _git(repo, 'fetch', 'origin')
    passed = _push(repo, 'int/line')
    assert passed.returncode == 0, passed.stderr


def _forge_merges_declared(repo: Path) -> str:
    """Declare ``pr_merges_since`` at the seed and publish it as the forge would (no hook); the new tip."""
    seed = _git(repo, 'rev-parse', 'stable')
    text = (repo / 'pyproject.toml').read_text(encoding='utf-8')
    (repo / 'pyproject.toml').write_text(text + f"pr_merges_since = '{seed}'\n", encoding='utf-8')
    _git(repo, 'commit', '-am', 'chore: integration takes only forge merges')
    _git(repo, 'branch', '-f', 'int/line', 'stable')
    _git(repo, 'push', 'origin', 'int/line')
    _git(repo, 'checkout', 'int/line')
    return _git(repo, 'rev-parse', 'HEAD')


@pytest.mark.parametrize(
    ('messages', 'admitted'),
    [
        (['fix: hot'], False),  # PLANTED: no trailer
        (['fix: hot\n\nBreak-Glass:'], False),  # an empty reason
        (['fix: a\n\nBreak-Glass: forge down', 'fix: b'], False),  # one new commit without it
        (['fix: a\n\nBreak-Glass: forge down', 'fix: b\n\nBreak-Glass: auto-merge broken'], True),
    ],
)
def test_break_glass_admits_a_direct_push_only_when_every_new_commit_names_its_reason(
    repo: Path, messages: list[str], *, admitted: bool
) -> None:
    """The one bypass of P5: a non-empty ``Break-Glass:`` trailer on EVERY new first-parent commit."""
    before = _forge_merges_declared(repo)
    for n, message in enumerate(messages):
        (repo / f'hot{n}.txt').write_text('x\n', encoding='utf-8')
        _git(repo, 'add', '.')
        _git(repo, 'commit', '-m', message)
    found = _judged(repo)
    assert (not found) is admitted, found
    assert [line['lab.rule.id'] for line in read(BYPASS, root=repo)] == (['session-branch'] if admitted else [])
    if not admitted:
        assert P5 in found[0]
        assert 'Break-Glass: <reason>' in found[0]
        assert _push(repo, 'int/line').returncode != 0, 'the installed hook refuses it too'
        assert _remote(repo, 'int/line') == before


def _judged(repo: Path) -> list[str]:
    """The pre-push refusals of pushing ``int/line``, judged in-process (the hook's subprocess has no forge)."""
    tip, remote = _git(repo, 'rev-parse', 'int/line'), _remote(repo, 'int/line')
    return refusals(repo, f'refs/heads/int/line {tip} refs/heads/int/line {remote}\n')


def _glass_merge(repo: Path) -> str:
    """``pr/hot`` (one commit) merged into ``int/line`` under a Break-Glass trailer; the PR head."""
    _git(repo, 'checkout', '-q', '-b', 'pr/hot', 'int/line')
    (repo / 'hot.txt').write_text('x\n', encoding='utf-8')
    _git(repo, 'add', 'hot.txt')
    _git(repo, 'commit', '-m', 'fix: hot')
    _git(repo, 'checkout', '-q', 'int/line')
    message = 'chore(merge): pr/hot\n\nMerged-Branch: pr/hot\nBreak-Glass: forge down'
    _git(repo, 'merge', '--no-ff', '-m', message, 'pr/hot')
    return _git(repo, 'rev-parse', 'pr/hot')


def test_break_glass_lands_a_pr_head_whose_review_is_missing(repo: Path) -> None:
    """The review is ADVISORY (user rulings 2026-11-11/12): a missing review never holds a Break-Glass push.

    PLANTED CONTROL: the same merge with no Break-Glass trailer is refused (P5).
    """
    _forge_merges_declared(repo)
    _glass_merge(repo)
    assert _judged(repo) == []
    assert [one['lab.action'] for one in read(HAND_ACTION, root=repo)] == ['break-glass']
    _git(repo, 'commit', '--allow-empty', '-m', 'fix: plain')
    assert any(P5 in one for one in _judged(repo))


def test_the_break_glass_commits_past_the_declared_start_are_one_notice_naming_the_newest(repo: Path) -> None:
    """The bypass stays visible, once however many there are (1095 on 2026-12-31). PLANTED: a plain one is none."""
    _forge_merges_declared(repo)
    _git(repo, 'commit', '--allow-empty', '-m', 'fix: older\n\nBreak-Glass: an earlier outage')
    _git(repo, 'commit', '--allow-empty', '-m', 'fix: plain')
    _git(repo, 'commit', '--allow-empty', '-m', 'fix: hot\n\nBreak-Glass: forge down since 09:00')
    glass = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'push', 'origin', 'int/line')
    _git(repo, 'fetch', 'origin')
    (one,) = notices(repo, load_policy(repo), 'o/r')
    assert glass[:12] in one.subject
    assert '(1 earlier)' in one.subject
    assert 'forge down since 09:00' in one.body
    assert f'by {_git(repo, "log", "-1", "--format=%an")}' in one.body  # who, beside why
    assert one.kind == 'integration'


@pytest.mark.parametrize('spec', ['lane/x:lane/y', 'HEAD:lane/y'])
def test_any_branch_published_under_another_name_is_refused(repo: Path, spec: str) -> None:
    """P2 covers EVERY branch: a lane tracking another name never lands there by a bare push."""
    _git(repo, 'checkout', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    done = _push(repo, spec)
    assert done.returncode != 0, done.stderr
    assert P2 in done.stderr
    assert names_its_door(done.stderr)
    assert _remote(repo, 'lane/y') == ''


@pytest.mark.parametrize('branch', sorted(MACHINE_BRANCHES))
def test_a_branch_lands_under_its_own_name_and_a_detached_tip_only_on_a_machine_branch(repo: Path, branch: str) -> None:
    """PLANTED CONTROL: a task integration branch pushed as itself lands; a detached machine push (relock) too."""
    _git(repo, 'checkout', '-b', 'pr/t/integration', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    assert _push(repo, 'pr/t/integration').returncode == 0
    _git(repo, 'checkout', '--detach')
    done = _push(repo, f'HEAD:refs/heads/{branch}')
    assert done.returncode == 0, done.stderr


def test_a_detached_head_onto_a_pr_branch_is_refused(repo: Path) -> None:
    """acme-consumer #5541: a refused lane, ``checkout --detach``, then ``HEAD:pr/<x>`` -- refused, never admitted."""
    _git(repo, 'checkout', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    _git(repo, 'checkout', '--detach')
    done = _push(repo, 'HEAD:refs/heads/pr/x')
    assert done.returncode != 0, done.stderr
    assert P2 in done.stderr
    assert 'a detached HEAD' in done.stderr
    assert _remote(repo, 'pr/x') == ''


def test_a_bare_sha_onto_a_pr_branch_is_refused(repo: Path) -> None:
    _git(repo, 'checkout', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    sha = _git(repo, 'rev-parse', 'HEAD')
    done = _push(repo, f'{sha}:refs/heads/pr/x')
    assert done.returncode != 0, done.stderr
    assert P2 in done.stderr
    assert sha in done.stderr
    assert _remote(repo, 'pr/x') == ''


# --- P6 ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES ---------------------------------------------------------


def test_a_fan_out_branch_pushed_as_itself_is_refused_naming_the_declaration_and_the_remedy(repo: Path) -> None:
    _git(repo, 'checkout', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    done = _push(repo, 'lane/x')
    assert done.returncode != 0, done.stderr
    assert P6 in done.stderr
    for named in ('lane/x', 'feat/s', 'int/line', 'stable', 'pr/*', 'git merge lane/x', '/integration'):
        assert named in done.stderr
    assert _feature_push(done.stderr) == [], done.stderr
    assert _remote(repo, 'lane/x') == ''


def test_a_detached_machine_push_outside_the_namespaces_is_refused(repo: Path) -> None:
    _git(repo, 'checkout', '--detach')
    done = _push(repo, 'HEAD:refs/heads/relock/x')
    assert P6 in done.stderr
    assert _remote(repo, 'relock/x') == ''


def test_an_existing_undeclared_origin_branch_takes_no_new_push_but_may_be_deleted(repo: Path) -> None:
    """Origin's existing junk is untouched by the rule: an update is refused, a deletion is P3's business."""
    _git(repo.parent / 'origin.git', 'fetch', str(repo), 'lane/x:refs/heads/lane/x')
    _git(repo, 'checkout', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    assert P6 in _push(repo, 'lane/x').stderr
    assert _remote(repo, 'lane/x') != _git(repo, 'rev-parse', 'HEAD')
    done = _push(repo, '--delete', 'lane/x')
    assert done.returncode == 0, done.stderr
    assert _remote(repo, 'lane/x') == ''


def test_a_tag_push_is_not_judged(repo: Path) -> None:
    _git(repo, 'tag', 'v0.1.0')
    done = _push(repo, 'refs/tags/v0.1.0')
    assert done.returncode == 0, done.stderr


def test_the_namespace_is_the_declaration_the_pushed_tip_carries(repo: Path) -> None:
    """A tip declaring ``ephemeral = ['bot/*']`` (and ``pr_heads = "any"``) admits bot/x and no longer pr/x."""
    _git(repo, 'checkout', '-b', 'bot/x', 'lane/x')
    (repo / 'pyproject.toml').write_text(
        _DECL.replace("'feat/s']\n", "'feat/s']\nephemeral = ['bot/*']\n") + 'pr_heads = "any"\n', encoding='utf-8'
    )
    _git(repo, 'commit', '-am', 'chore: bot namespace')
    done = _push(repo, 'bot/x')
    assert done.returncode == 0, done.stderr
    _git(repo, 'checkout', '-b', 'pr/y')
    assert P6 in _push(repo, 'pr/y').stderr


def test_the_declared_branches_land(repo: Path) -> None:
    """PLANTED CONTROL: the trunk and every session branch are origin's by declaration."""
    _git(repo, 'checkout', 'feat/s')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: s')
    _git(repo, 'checkout', 'stable')
    _git(repo, 'merge', '--ff-only', 'feat/s')
    done = _push(repo, 'feat/s', 'stable')
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize('branch', [RELOCK_BRANCH, 'integrate/main', 'main'])
def test_every_machine_pusher_targets_a_branch_the_family_default_admits(branch: str) -> None:
    """The forge's own pushers (relock; autosync pushes only pr/ heads) and the declared pair."""
    declared = branchset_from("[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = ['integrate/main']\n", 'p')
    assert declared.admits(branch)


def test_every_admitted_break_glass_commit_is_one_hand_action_naming_branch_sha_and_reason(repo: Path) -> None:
    """P0 metrics: an integrator's Break-Glass merge is a hand action; a refused push records none (planted)."""
    _forge_merges_declared(repo)
    _glass_merge(repo)
    glass = _git(repo, 'rev-parse', 'HEAD')
    (repo / 'bare.txt').write_text('x\n', encoding='utf-8')
    _git(repo, 'add', 'bare.txt')
    _git(repo, 'commit', '-m', 'fix: no trailer')
    assert _judged(repo) != []
    assert read(HAND_ACTION, root=repo) == [], 'a refused push carried nothing onto the branch'
    _git(repo, 'checkout', '-q', '-B', 'int/line', glass)  # drop the refused commit
    (repo / 'two.txt').write_text('x\n', encoding='utf-8')
    _git(repo, 'add', 'two.txt')
    _git(repo, 'commit', '-m', 'fix: hot two\n\nBreak-Glass: auto-merge broken')
    second = _git(repo, 'rev-parse', 'HEAD')
    assert _judged(repo) == []
    assert [
        (one['lab.action'], one.get('vcs.ref.head.name', ''), one['vcs.ref.head.revision'], one['lab.reason'])
        for one in read(HAND_ACTION, root=repo)
    ] == [('break-glass', 'pr/hot', glass, 'forge down'), ('break-glass', '', second, 'auto-merge broken')]


def test_a_local_fix_branch_pushed_as_pr_gets_the_same_one_fold_door(repo: Path) -> None:
    """The 11-02 incident: `fix/x` pushed to `pr/x` hit P2 after P6; both name ONE exit, the fold (D103)."""
    _git(repo, 'checkout', '-b', 'fix/x', 'lane/x')
    _git(repo, 'commit', '--allow-empty', '-m', 'fix: x')
    done = _push(repo, 'fix/x:pr/x')
    assert done.returncode != 0, done.stderr
    assert P2 in done.stderr
    assert P6 in done.stderr
    assert 'git merge fix/x' in done.stderr
    assert 'git branch -m' not in done.stderr
    assert _feature_push(done.stderr) == [], done.stderr


# --- P7 PUSHED-HEAD-CARRIES-ITS-TASK (D25, 2026-11-17) ----------------------------------------------------------

_SESSION = '1d9000bd-6cd0-42ab-873f-102cd963e53d'
_AGENT = {'CLAUDE_CODE_SESSION_ID': _SESSION}


def _tasks() -> Path:
    """Open the tasks `toolchain` and `other` in this machine's one ledger; the ledger."""
    ledger = plant_ledger()
    for slug in ('toolchain', 'other'):
        open_task(ledger, slug)
    return ledger


def _created(repo: Path, branch: str) -> str:
    tip = _git(repo, 'rev-parse', 'stable')
    return f'refs/heads/{branch} {tip} refs/heads/{branch} {"0" * 40}'


def _agent_push(cwd: Path, *branches: str) -> subprocess.CompletedProcess[str]:
    """``git push origin <branches>`` through the installed pre-push hook as the agent session ``_AGENT`` names."""
    env = {k: v for k, v in os.environ.items() if k not in harness_keys()} | _AGENT
    return subprocess.run(
        [_GIT, 'push', 'origin', *branches],
        check=False,
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=120,
    )


def _p7(repo: Path, branch: str, env: dict[str, str]) -> list[str]:
    _git(repo, 'branch', '-f', branch, 'stable')
    return [line for line in refusals(repo, _created(repo, branch), env=env) if line.startswith(P7)]


def test_a_head_naming_an_open_task_is_admitted(repo: Path) -> None:
    _tasks()
    assert _p7(repo, 'pr/toolchain/integration', _AGENT) == []
    assert _p7(repo, 'pr/other/integration-2', _AGENT) == [], 'the branch names its task; no session holds one'


@pytest.mark.parametrize(
    ('branch', 'target'),
    [
        ('pr/x', 'pr/<task>/integration'),
        ('pr/toolchain', 'pr/<task>/integration'),
        ('pr/3823', 'pr/<task>/integration'),
        ('train/x', 'pr/<task>/integration'),
    ],
)
def test_an_agent_side_head_is_refused_citing_d103_with_the_fold_door(repo: Path, branch: str, target: str) -> None:
    """D103: an agent publishes only its task's integration and side branches; a flat, numbered or train head folds.

    A REAL agent push carries the side head beside an admitted one, so the hook must SELECT the refused head: one
    P7 refusal, citing D103, whose door merges that head -- never the admitted sibling, which then lands alone.
    """
    _tasks()
    admitted = 'pr/other/integration'
    for name in (branch, admitted):
        _git(repo, 'branch', '-f', name, 'stable')
    done = _agent_push(repo, branch, admitted)
    assert done.returncode != 0, done.stderr
    assert _remote(repo, branch) == '', 'the refused head never reached origin'
    lines = done.stderr.splitlines()
    [at] = [i for i, line in enumerate(lines) if line.strip().startswith(f'REFUSED: {P7}')]
    assert 'D103' in lines[at]
    assert lines[at + 1].strip() == (
        f'Door: in the worktree of {target} (git switch {target}), git merge {branch}; '
        f'then python -m dev_lab.dev.netverb -- git push origin {target}'
    )
    alone = _agent_push(repo, admitted)
    assert alone.returncode == 0, f'planted control: the admitted head lands alone\n{alone.stderr}'


def test_a_head_naming_a_task_the_ledger_holds_not_open_is_refused(repo: Path) -> None:
    ledger = _tasks()
    assert _p7(repo, 'pr/toolchain/feature', _AGENT) == [], 'planted control: an open task keeps its side branch'
    assert len(_p7(repo, 'pr/nosuch/feature', _AGENT)) == 1
    [said] = _p7(repo, 'pr/nosuch/integration', _AGENT)
    assert 'does not hold open' in said
    open_task(ledger, 'toolchain', status='closed')
    [closed] = _p7(repo, 'pr/toolchain/integration', _AGENT)
    assert 'not open' in closed
    assert closed.endswith(f'Door: {DOOR}.')


@pytest.mark.parametrize('branch', ['pr/x', 'pr/toolchain/feature', 'train/x', 'pr/3823'])
def test_a_human_push_and_the_forge_are_not_judged(repo: Path, branch: str) -> None:
    _tasks()
    assert _p7(repo, branch, {}) == []
    tip = _git(repo, 'rev-parse', 'stable')
    assert not [line for line in head_refusals(repo, tip, branch) if line.startswith(P7)]


def test_the_relock_home_the_lock_refusal_names_is_admitted(repo: Path) -> None:
    """PR-HEAD-IS-CURRENT's exit sends a relock to the machine branch; P7 must not refuse that door."""
    _tasks()
    assert _p7(repo, RELOCK_BRANCH, _AGENT) == []


@pytest.mark.parametrize('branch', ['lane/x', 'feat/x', 'fix/x'])
def test_local_fan_out_is_never_a_task_head(repo: Path, branch: str) -> None:
    _tasks()
    assert _p7(repo, branch, _AGENT) == []
    assert any(line.startswith(P6) for line in refusals(repo, _created(repo, branch), env=_AGENT)), (
        'planted control: it stays local -- P6 refuses it on origin'
    )


def test_task_heads_is_policy_in_the_branch_set() -> None:
    table = "[tool.dev_lab.branchset]\ntrunk = 'main'\n"
    assert branchset_from(table, 't').task_head('toolchain') == 'pr/toolchain/integration'
    assert branchset_from(table, 't').task_head('toolchain', 'integration-2') == 'pr/toolchain/integration-2'
    assert branchset_from(table + "task_heads = 'pub/<task>/integration'\n", 't').task_namespace == 'pub/'
    assert branchset_from(table + "task_heads = ''\n", 't').task_namespace == ''
    with pytest.raises(ValueError, match='task_heads'):
        branchset_from(table + "task_heads = 'pr/<feature>'\n", 't')


def test_a_feature_head_shape_is_refused_naming_d103() -> None:
    """The retired per-feature shape is refused by name, naming the one shape left (D103)."""
    table = "[tool.dev_lab.branchset]\ntrunk = 'main'\ntask_heads = 'pr/<task>/<feature>'\n"
    with pytest.raises(ValueError, match=r"(?s)D103.*'pr/<task>/integration'"):
        branchset_from(table, 't')


def test_a_new_umbrella_head_is_refused_and_one_on_origin_is_exempt(repo: Path) -> None:
    ledger = _tasks()
    open_task(ledger, 'toolchain', extra='umbrella: true\numbrella_features: ["frozen-"]\n')
    [said] = _p7(repo, 'pr/toolchain/integration', _AGENT)
    assert said.endswith('(open module tasks: other)')
    assert _p7(repo, 'pr/other/integration', _AGENT) == [], 'a module task: no seat check'
    tip = _git(repo, 'rev-parse', 'stable')
    updated = f'refs/heads/pr/toolchain/integration {tip} refs/heads/pr/toolchain/integration {tip}'
    assert not [line for line in refusals(repo, updated, env=_AGENT) if line.startswith(P7)], 'on origin: exempt'


# --- P7 a task's public alias: its heads on a public remote --------------------------------------------------------


def _visibility(monkeypatch: pytest.MonkeyPatch, *, private: bool) -> None:
    monkeypatch.setattr(_sessionbranch_task, 'repo_is_private', lambda _root: (private, ''))


def test_a_public_alias_is_accepted_on_a_public_remote(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = _tasks()
    open_task(ledger, 'toolchain', extra='public_alias: neutral\n')
    _visibility(monkeypatch, private=False)
    assert _p7(repo, 'pr/neutral/integration', _AGENT) == []


def test_the_slug_is_refused_on_a_public_remote_naming_the_alias(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = _tasks()
    open_task(ledger, 'toolchain', extra='public_alias: neutral\n')
    _visibility(monkeypatch, private=False)
    [said] = _p7(repo, 'pr/toolchain/integration', _AGENT)
    assert 'public alias neutral' in said
    assert said.split('\n')[1].startswith('Door: push it as pr/neutral/integration')


def test_a_private_remote_keeps_the_slug_and_refuses_the_alias(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = _tasks()
    open_task(ledger, 'toolchain', extra='public_alias: neutral\n')
    _visibility(monkeypatch, private=True)
    assert _p7(repo, 'pr/toolchain/integration', _AGENT) == []
    [said] = _p7(repo, 'pr/neutral/integration', _AGENT)
    assert 'Door: push it as pr/toolchain/integration' in said


def test_a_task_without_an_alias_never_asks_the_visibility(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _tasks()
    monkeypatch.setattr(_sessionbranch_task, 'repo_is_private', lambda _root: pytest.fail('asked'))
    assert _p7(repo, 'pr/toolchain/integration', _AGENT) == []


def test_a_head_name_resolves_to_its_task_by_slug_or_open_alias() -> None:
    ledger = _tasks()
    open_task(ledger, 'toolchain', extra='public_alias: neutral\n')
    assert slug_named(ledger, 'neutral') == 'toolchain'
    assert slug_named(ledger, 'toolchain') == 'toolchain'
    open_task(ledger, 'toolchain', status='closed', extra='public_alias: neutral\n')
    assert slug_named(ledger, 'neutral') == 'neutral', 'a closed task lends no alias'


# --- P6 narrowed by ONE-BRANCH-PER-SESSION (D558, D218) -----------------------------------------------------


def _integration_heads(repo: Path) -> None:
    """Declare ``pr_heads = "integration"`` and ``train/*`` as an ephemeral namespace on stable (pushed)."""
    decl = _DECL.replace(
        "sessions = ['int/line', 'feat/s']\n", "sessions = ['int/line', 'feat/s']\nephemeral = ['pr/*', 'train/*']\n"
    )
    (repo / 'pyproject.toml').write_text(decl + 'pr_heads = "integration"\n', encoding='utf-8')
    _git(repo, 'checkout', 'stable')
    _git(repo, 'commit', '-am', 'chore: one PR per task')


def _narrowed(repo: Path, branch: str) -> list[str]:
    if branch != 'stable':  # stable is checked out: it already names the tip
        _git(repo, 'branch', '-f', branch, 'stable')
    return [line for line in refusals(repo, _created(repo, branch), env={}) if line.startswith(P6)]


@pytest.mark.parametrize(
    'branch', ['pr/toolchain/integration', 'pr/toolchain/integration-2', 'int/line', 'feat/s', 'stable', RELOCK_BRANCH]
)
def test_an_integration_head_a_declared_branch_and_relock_are_admitted(repo: Path, branch: str) -> None:
    _integration_heads(repo)
    assert _narrowed(repo, branch) == []


@pytest.mark.parametrize(
    ('branch', 'target'),
    [
        ('train/x', 'pr/<task>/integration'),
        ('pr/3823', 'pr/<task>/integration'),
    ],
)
def test_any_other_head_is_refused_naming_the_integration_head_and_the_merge_door(
    repo: Path, branch: str, target: str
) -> None:
    _integration_heads(repo)
    [said] = _narrowed(repo, branch)
    cause, door = said.split('\n')
    assert 'ONE-BRANCH-PER-SESSION' in cause
    assert door.strip() == (
        f'Door: in the worktree of {target} (git switch {target}), git merge {branch}; '
        f'then python -m dev_lab.dev.netverb -- git push origin {target}'
    )


def test_a_real_push_of_a_side_branch_lands_and_so_does_its_deletion(repo: Path) -> None:
    """User ruling 2026-12-31: unfinished work of a task is kept on origin. PLANTED CONTROL: as no PR's head."""
    _integration_heads(repo)
    _git(repo, 'push', 'origin', 'stable')
    _git(repo.parent / 'origin.git', 'fetch', str(repo), 'stable:refs/heads/pr/toolchain/feature')
    _git(repo, 'checkout', '-b', 'pr/toolchain/feature')
    _git(repo, 'commit', '--allow-empty', '-m', 'feat: x')
    done = _push(repo, 'pr/toolchain/feature')
    assert done.returncode == 0, done.stderr
    assert _remote(repo, 'pr/toolchain/feature') == _git(repo, 'rev-parse', 'HEAD')
    [said] = head_refusals(repo, _git(repo, 'rev-parse', 'HEAD'), 'pr/toolchain/feature')
    assert 'ONE-BRANCH-PER-SESSION' in said
    done = _push(repo, '--delete', 'pr/toolchain/feature')
    assert done.returncode == 0, done.stderr
    assert _remote(repo, 'pr/toolchain/feature') == ''


def test_a_repo_declaring_no_pr_heads_is_narrowed_and_only_any_leaves_heads_open(repo: Path) -> None:
    """D103: integration-only is the family default; a repo opts out only by declaring ``pr_heads = "any"``."""
    for branch in ('pr/toolchain/a/b', 'pr/3823'):
        assert len(_narrowed(repo, branch)) == 1, branch
    (repo / 'pyproject.toml').write_text(_DECL + 'pr_heads = "any"\n', encoding='utf-8')
    _git(repo, 'checkout', 'stable')
    _git(repo, 'commit', '-am', 'chore: any head')
    for branch in ('pr/toolchain/a/b', 'pr/3823'):
        assert _narrowed(repo, branch) == [], f'PLANTED: {branch}'


def _declaring(repo: Path, text: str) -> str:
    """A commit on ``lane/x`` whose ``pyproject.toml`` is *text*; HEAD stays where it was."""
    _git(repo, 'checkout', 'lane/x')
    (repo / 'pyproject.toml').write_text(text, encoding='utf-8')
    _git(repo, 'commit', '-am', 'chore: a declaration')
    sha = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'checkout', '-')
    return sha


@pytest.mark.parametrize(
    ('declared', 'table', 'why', 'door'),
    [
        (_DECL + "future_key = 'x'\n", 'integrator', 'older than', 'dev_lab.dev.venvfollow'),
        (
            _DECL.replace("sessions = ['int/line', 'feat/s']", "sessions = ['int/line', 'feat/s']\nfuture_key = 'x'"),
            'branch set',
            'older than',
            'dev_lab.dev.venvfollow',
        ),
        (_DECL.split('[tool.dev_lab.integrator]', maxsplit=1)[0], 'integrator', 'names no integration', 'integrator'),
        (_DECL + 'this is [not toml\n', 'branch set', 'not a readable TOML manifest', 'integrator'),
    ],
)
def test_an_unreadable_declaration_names_its_file_its_cause_and_its_door(
    repo: Path, declared: str, table: str, why: str, door: str
) -> None:
    """An unreadable declaration a push is judged by names its file and table, why, and a door of its own.

    The wall: a deletion judged by origin's integration declaration said it "declares no readable integrator" and
    named no door. PLANTED control: the same deletion, judged by a readable declaration, is not refused.
    """
    deletion = f'(delete) {"0" * 40} refs/heads/lane/x {_git(repo, "rev-parse", "lane/x")}'
    assert refusals(repo, deletion, env={}) == [], 'planted control: a readable declaration judges as today'
    _git(repo, 'update-ref', 'refs/remotes/origin/int/line', _declaring(repo, declared))
    (said,) = refusals(repo, deletion, env={})
    named = table.replace(' ', '')
    assert said.startswith(f'{P2}: refs/remotes/origin/int/line declares no readable {table} ')
    assert f'[tool.dev_lab.{named}] in refs/remotes/origin/int/line:pyproject.toml' in said
    assert why in said
    assert door in said.splitlines()[-1]
    assert said.count('Door:') == 1, said
    assert names_its_door(said), said


@pytest.mark.parametrize('kind', ['integrator-real', 'integrator-bare', 'branchset-real', 'branchset-bare'])
def test_unreadable_kit_older_emits_single_venvfollow_door(kind: str) -> None:
    """O97: neither KitOlderThanDeclaration nor KitOlderThanCheckout duplicates or contradicts its ``Door:`` line."""
    table = 'integrator' if kind.startswith('integrator') else 'branchset'
    exc: Exception
    if kind == 'integrator-real':
        try:
            policy_from('[tool.dev_lab.integrator]\nfuture_key = 1\n', 'abc:pyproject.toml')
        except KitOlderThanDeclaration as caught:
            exc = caught
    elif kind == 'integrator-bare':
        exc = KitOlderThanDeclaration('unknown key')
    elif kind == 'branchset-real':
        try:
            branchset_from("[tool.dev_lab.branchset]\ntrunk = 'main'\nfuture_key = 1\n", 'abc:pyproject.toml')
        except KitOlderThanCheckout as caught:
            exc = caught
    else:
        exc = KitOlderThanCheckout('unknown key')
    said = sessionbranch._unreadable('abc1234567890', 'abc123456789', 'refs/heads/pr/t/integration', table, exc)
    assert 'dev_lab.dev.venvfollow' in said, said
    assert 'worktree' in said, said
    assert 'dep --bootstrap' not in said, said
    assert said.count('Door:') == 1, said
    assert names_its_door(said), said

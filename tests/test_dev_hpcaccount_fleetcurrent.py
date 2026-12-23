"""DEPLOY-FROM-INTEGRATION: deploy-fleet refuses a checkout behind origin/<integration> or with a stale venv.

Measured 2026-12-01: two failed redeploys shipped a stale local checkout's fixes before it was pulled. Planted here:
a real repository whose HEAD lacks origin's tip is refused naming both doors; at the tip it passes; and
``--at-integration`` deploys from a worktree of origin's tip, removed afterwards.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest
from lab_commons.hpc.grants import ACCESS_RULE, AccessRefused

from dev_lab.dev.hpcaccount import fleetcurrent
from dev_lab.dev.hpcaccount import session as hpcsession
from dev_lab.dev.hpcaccount.fleetcurrent import AT_INTEGRATION, RULE, at_integration, kit_behind, role_refusal


def _git(root: Path, *argv: str) -> str:
    git = shutil.which('git')
    assert git is not None
    return subprocess.run(
        [git, '-C', str(root), *argv], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout.strip()


def _repo(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / 'kit'
    root.mkdir(parents=True)
    _git(root, 'init', '-q', '-b', 'main')
    for n in ('a', 'b'):
        (root / n).write_text(n)
        _git(root, 'add', n)
        _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', n)
    tip = _git(root, 'rev-parse', 'HEAD')
    _git(root, 'update-ref', 'refs/remotes/origin/main', tip)
    return root, _git(root, 'rev-parse', 'HEAD~1'), tip


def _behind(root: Path, *, stale: str | None = None) -> str:
    return kit_behind(root, fetch=lambda _r, _n: None, stale=lambda _r: stale, integration_of=lambda _r: 'main')


def test_a_checkout_behind_origin_integration_is_refused_naming_both_doors(tmp_path: Path) -> None:
    root, old, tip = _repo(tmp_path)
    _git(root, 'checkout', '-q', '--detach', old)
    why = _behind(root)
    assert RULE in why
    assert f'lacks origin/main {tip[:12]}' in why
    assert 'pull --ff-only' in why
    assert '--sync' in why
    assert AT_INTEGRATION in why


def test_a_stale_venv_is_refused_even_at_the_tip(tmp_path: Path) -> None:
    root, _, _ = _repo(tmp_path)
    assert 'venv is stale' in _behind(root, stale='key')


def test_planted_control_a_current_checkout_passes(tmp_path: Path) -> None:
    root, _, _ = _repo(tmp_path)
    assert _behind(root) == ''


def test_at_integration_deploys_from_a_worktree_of_the_tip_and_removes_it(tmp_path: Path) -> None:
    root, _, _ = _repo(tmp_path)
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> SimpleNamespace:
        calls.append([str(a) for a in argv])
        return SimpleNamespace(returncode=0)

    said: list[str] = []
    code = at_integration(
        root, ['--account', 'u1'], say=said.append, fetch=lambda _r, _n: None, run=run, integration_of=lambda _r: 'main'
    )
    assert code == 0
    add, bootstrap, imported, deploy, remove = calls
    assert imported[-2:] == ['-c', 'import dev_lab.dev.hpcaccount'], 'the bootstrap is proven before the deploy'
    assert add[3:6] == ['worktree', 'add', '--detach']
    assert add[-1] == _git(root, 'rev-parse', 'refs/remotes/origin/main'), 'cut at the ONE resolved sha'
    tree = add[6]
    assert bootstrap[-2:] == ['--bootstrap', tree]
    assert deploy[-5:] == ['deploy-fleet', '--account', 'u1', fleetcurrent.PINNED, add[-1]]
    assert AT_INTEGRATION not in deploy
    assert remove[3:8] == ['-c', 'core.longpaths=true', 'worktree', 'remove', '--force']
    assert remove[-1] == tree


def _deploy_where_remove_fails(tmp_path: Path) -> tuple[int, Path, list[list[str]], list[str]]:
    """An at-integration run whose ``git worktree remove`` fails ('Filename too long') and leaves the tree."""
    root, _, _ = _repo(tmp_path)
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> SimpleNamespace:
        argv = [str(a) for a in argv]
        calls.append(argv)
        if 'add' in argv:
            deep = Path(argv[argv.index('--detach') + 1]) / 'deep'
            deep.mkdir(parents=True)
            (deep / 'f').write_text('x')
        return SimpleNamespace(returncode=1 if 'remove' in argv else 0)

    said: list[str] = []
    code = at_integration(
        root, [], say=said.append, fetch=lambda _r, _n: None, run=run, integration_of=lambda _r: 'main'
    )
    add = next(c for c in calls if 'add' in c)
    return code, Path(add[add.index('--detach') + 1]), calls, said


def test_a_tree_git_could_not_remove_is_removed_by_extended_path_and_pruned(tmp_path: Path) -> None:
    code, tree, calls, said = _deploy_where_remove_fails(tmp_path)
    assert code == 0
    assert not tree.exists()
    assert calls[-1][-2:] == ['worktree', 'prune']
    assert not any('LEFTOVER' in line for line in said)


def test_a_tree_nothing_could_remove_is_reported_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fleetcurrent, 'remove_tree', lambda _p: None)
    _, tree, _, said = _deploy_where_remove_fails(tmp_path)
    assert tree.exists()
    assert any('LEFTOVER' in line and str(tree) in line for line in said)


def _project(path: Path, name: str) -> Path:
    path.mkdir(parents=True)
    (path / 'pyproject.toml').write_text(f'[project]\nname = "{name}"\n', encoding='utf-8')
    (path / 'uv.lock').write_text('', encoding='utf-8')
    return path


def test_the_kit_is_dev_lab_never_the_consumer_repo_that_installs_it(tmp_path: Path) -> None:
    """2026-12-03: run from a consumer checkout, the kit was the consumer and its worktree built its native wheel.

    dev_lab installed in a consumer's venv resolves the kit through ``[repos] dev-lab``, not running from it;
    PLANTED CONTROL: code running from a dev-lab checkout is that checkout, running.
    """
    consumer = _project(tmp_path / 'consumer', 'consumer')
    kit = _project(tmp_path / 'dev-lab', 'dev-lab')
    installed = consumer / '.venv' / 'Lib' / 'site-packages' / 'dev_lab' / 'dev' / 'hpcaccount' / 'fleetcurrent.py'
    assert fleetcurrent.kit_checkout(here=installed, repos={'dev-lab': str(kit)}) == (kit.resolve(), False)
    assert fleetcurrent.kit_checkout(here=installed, repos={}, family=tmp_path) == (tmp_path / 'dev-lab', False)
    source = kit / 'src' / 'dev_lab' / 'dev' / 'hpcaccount' / 'fleetcurrent.py'
    assert fleetcurrent.kit_checkout(here=source, repos={}) == (kit.resolve(), True)
    why = fleetcurrent.kit_checkout(here=installed, repos={}, family=tmp_path / 'nowhere')
    assert isinstance(why, str)
    assert '[repos] dev-lab' in why


def test_a_failed_or_hollow_bootstrap_fails_the_deploy_naming_the_step_and_door(tmp_path: Path) -> None:
    """A bootstrap exiting non-zero, or exiting 0 with an env that cannot import the kit, deploys nothing: 2, said.

    PLANTED CONTROL: a deploy-fleet exiting 1 from the tree is said as FAILED and its status kept.
    """
    for failing, code, word in (('--bootstrap', 2, 'did not bootstrap'), ('import', 2, 'cannot import'),
                                ('deploy-fleet', 1, 'exited 1')):  # fmt: skip
        root, _, _ = _repo(tmp_path / str(code) / word.split()[0])

        def run(argv: list[str], *, failing: str = failing, **_: object) -> SimpleNamespace:
            argv = [str(a) for a in argv]
            return SimpleNamespace(returncode=1 if any(a.split(' ')[0] == failing for a in argv) else 0)

        said: list[str] = []
        got = at_integration(root, [], say=said.append, fetch=lambda _r, _n: None, run=run,
                             integration_of=lambda _r: 'main')  # fmt: skip
        assert got == code, said
        assert any('FAILED' in line and word in line for line in said), said


def test_a_pinned_worktree_is_judged_against_its_pin_never_a_moved_origin(tmp_path: Path) -> None:
    """2026-12-03: integration moved during the worktree's env build and the inner re-read refused it (exit 0, silent).

    PLANTED CONTROL: the same moved origin, unpinned, still refuses.
    """
    root, old, tip = _repo(tmp_path)
    _git(root, 'checkout', '-q', '--detach', old)
    _git(root, 'update-ref', 'refs/remotes/origin/main', tip)  # origin moved on after the cut at *old*

    def fetch(_r: Path, _n: str) -> str | None:
        msg = 'a pinned judge never re-reads origin'
        raise AssertionError(msg)

    pinned = kit_behind(root, fetch=fetch, stale=lambda _r: None, integration_of=lambda _r: 'main', pinned=old)
    assert pinned == ''
    assert 'lacks origin/main' in _behind(root)


def test_ref_pins_a_sha_integration_holds_and_refuses_one_it_does_not(tmp_path: Path) -> None:
    root, old, _ = _repo(tmp_path)
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> SimpleNamespace:
        calls.append([str(a) for a in argv])
        return SimpleNamespace(returncode=0)

    said: list[str] = []
    kw = {'say': said.append, 'fetch': lambda _r, _n: None, 'run': run, 'integration_of': lambda _r: 'main'}
    assert at_integration(root, [], ref=old, **kw) == 0
    assert calls[0][-1] == old
    (root / 'c').write_text('c')
    _git(root, 'add', 'c')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'off integration')
    off = _git(root, 'rev-parse', 'HEAD')
    calls.clear()
    assert at_integration(root, [], ref=off, **kw) == 2
    assert not calls, 'nothing is cut for a sha integration does not hold'
    assert any('--ref' in line and 'not a commit on origin/main' in line for line in said)


def test_every_phase_says_a_line_and_the_inner_deploy_runs_unbuffered(tmp_path: Path) -> None:
    """2026-12-04: the log of a killed run ended at the bootstrap -- every later line sat in a block buffer.

    The inner run is unbuffered (``-u``), so its account lines reach the log as they are said, and each phase of
    the outer run names itself before it starts.
    """
    root, _, _ = _repo(tmp_path)
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> SimpleNamespace:
        calls.append([str(a) for a in argv])
        return SimpleNamespace(returncode=0)

    said: list[str] = []
    at_integration(root, [], say=said.append, fetch=lambda _r, _n: None, run=run, integration_of=lambda _r: 'main')
    deploy = calls[3]
    assert deploy[1:4] == ['-u', '-m', 'dev_lab.dev.hpcaccount']
    phases = [line.split(' -- ', 1)[0] for line in said]
    assert phases[:6] == [
        '[deploy] fetch',
        '[deploy] worktree',
        'deploy-fleet: deploying origin/main ' + calls[0][-1] + ' from ' + calls[0][6],
        'deploy-fleet: bootstrapping the worktree',
        'deploy-fleet: bootstrapped; starting the deploy',
        'deploy-fleet: the deploy exited 0',
    ]


def _reach_refusing_verification(accounts: Sequence[str]) -> None:
    if 'v1' in accounts:
        msg = f"v1 is a 'verification' account and this machine reaches ['research'] -- {ACCESS_RULE}"
        raise AccessRefused(msg)


def test_a_verification_account_without_the_role_is_refused_before_any_worktree(tmp_path: Path) -> None:
    root, _, _ = _repo(tmp_path)
    calls: list[object] = []
    said: list[str] = []
    code = at_integration(
        root, [], say=said.append, fetch=lambda _r, _n: None, integration_of=lambda _r: 'main',
        run=lambda argv, **_: calls.append(argv) or SimpleNamespace(returncode=0),
        refusal=lambda: role_refusal(['r1', 'v1'], reach=_reach_refusing_verification),
    )  # fmt: skip
    assert code == 2
    assert calls == [], 'refused before the slow worktree and bootstrap'
    assert ACCESS_RULE in said[-1]
    assert 'python -m dev_lab.dev.hpcaccount.session status' in said[-1]
    assert 'python -m dev_lab.dev.task request roles <task> integrator' in said[-1]


def test_a_research_only_deploy_without_the_role_proceeds(tmp_path: Path) -> None:
    root, _, _ = _repo(tmp_path)
    assert role_refusal(['r1'], reach=_reach_refusing_verification) is None
    calls: list[object] = []
    code = at_integration(
        root, [], say=lambda _l: None, fetch=lambda _r, _n: None, integration_of=lambda _r: 'main',
        run=lambda argv, **_: calls.append(argv) or SimpleNamespace(returncode=0),
        refusal=lambda: role_refusal(['r1'], reach=_reach_refusing_verification),
    )  # fmt: skip
    assert code == 0
    assert len(calls) == 5, 'worktree, bootstrap, import, deploy, remove'


def test_the_child_receives_the_parents_proving_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _, _ = _repo(tmp_path)
    monkeypatch.delenv(hpcsession.CHECKOUT_ENV, raising=False)
    parent = tmp_path / 'consumer'
    parent.mkdir()
    monkeypatch.chdir(parent)
    envs: list[object] = []

    def run(_argv: list[str], **kw: object) -> SimpleNamespace:
        envs.append(kw.get('env'))
        return SimpleNamespace(returncode=0)

    assert at_integration(root, [], say=lambda _l: None, fetch=lambda _r, _n: None, run=run,
                          integration_of=lambda _r: 'main') == 0  # fmt: skip
    deploy_env = envs[3]
    assert isinstance(deploy_env, dict)
    assert deploy_env[hpcsession.CHECKOUT_ENV] == str(parent), 'the parent checkout, not the detached worktree'

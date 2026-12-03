"""DEPLOY-FROM-INTEGRATION: deploy-fleet refuses a checkout behind origin/<integration> or with a stale venv.

Measured 2026-12-01: two failed redeploys shipped a stale local checkout's fixes before it was pulled. Planted here:
a real repository whose HEAD lacks origin's tip is refused naming both doors; at the tip it passes; and
``--at-integration`` deploys from a worktree of origin's tip, removed afterwards.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_lab.dev.hpcaccount import fleetcurrent
from dev_lab.dev.hpcaccount.fleetcurrent import AT_INTEGRATION, RULE, at_integration, kit_behind


def _git(root: Path, *argv: str) -> str:
    git = shutil.which('git')
    assert git is not None
    return subprocess.run(
        [git, '-C', str(root), *argv], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout.strip()


def _repo(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / 'kit'
    root.mkdir()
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
    add, bootstrap, deploy, remove = calls
    assert add[3:6] == ['worktree', 'add', '--detach']
    assert add[-1] == 'refs/remotes/origin/main'
    tree = add[6]
    assert bootstrap[-2:] == ['--bootstrap', tree]
    assert deploy[-3:] == ['deploy-fleet', '--account', 'u1']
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

"""BYTES BIND TOO (user order 2026-12-05): build caches of finished kept trees and superseded checkout venvs go.

PLANTED CONTROLS beside each rule: a live run's tree and a checkout holding an unpushed commit are never touched.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from lab_commons.outcomes import Cell, Reason, Status

from dev_lab.dev._retention_trees import CACHE_RULE, VENV_RULE
from dev_lab.dev.retention import unpushed_checkouts
from dev_lab.dev.retentionplan import Plan, Policy, cluster_plan
from dev_lab.dev.venvpointer import swap

NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)
OLD = NOW - timedelta(days=2)
POLICY = Policy(uv_prune=False)


def _at(path: Path, when: datetime) -> None:
    os.utime(path, (when.timestamp(), when.timestamp()))


def _built_tree(lab: Path, sha: str, *, failed: bool, done: bool = True) -> Path:
    """A run of repo ``r`` whose tree holds sources and what its jobs built, every path last touched :data:`OLD`."""
    run = lab / 'runs' / sha
    record: dict[str, object] = {}
    if failed:  # a FAIL cites it, so its tree is kept within failed_keep
        record = {'cells': {'t::a': Cell(Status.REJECTED, reason=Reason('assertion', 'x')).to_plain()}}
    state = {'sha': sha, 'repo': 'r', 'builds': {'env': 'e', 'native': 'n'}, **({'record': record} if done else {})}
    (run / 'base').mkdir(parents=True)
    (run / 'base' / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    tree = run / 'tree'
    for rel in ('src/m.py', 'rust/target/debug/big.rlib', '.lab-native/lib.so', 'src/__pycache__/m.pyc'):
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text(rel, encoding='utf-8')
    for path in sorted(run.rglob('*'), key=lambda p: -len(p.parts)):
        _at(path, OLD)
    return tree


def _plan(lab: Path, *, live: frozenset[str] = frozenset(), salvage: list[Path] | None = None) -> Plan:
    return cluster_plan(
        lab.parent, POLICY, root=lab, now=NOW, live=live, repo='r', sources=(), occupied=frozenset(),
        salvage=[] if salvage is None else salvage,
    )  # fmt: skip


def _rules(plan: Plan, lab: Path) -> dict[str, str]:
    return {d.path.relative_to(lab).as_posix(): d.rule for d in plan.doomed if not d.if_empty}


def test_a_kept_finished_tree_loses_its_build_caches_and_keeps_its_sources(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    _built_tree(lab, 'cited', failed=True)
    rules = _rules(_plan(lab), lab)
    assert rules['runs/cited/tree/rust/target'] == CACHE_RULE
    assert rules['runs/cited/tree/.lab-native'] == CACHE_RULE
    assert rules['runs/cited/tree/src/__pycache__'] == CACHE_RULE
    assert 'runs/cited/tree' not in rules, 'the cited tree itself stays'
    assert not any(path.startswith('runs/cited/tree/src/m') for path in rules), 'sources stay'


def test_planted_control_a_live_run_is_never_entered(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    _built_tree(lab, 'live', failed=True)
    _built_tree(lab, 'running', failed=False, done=False)
    rules = _rules(_plan(lab, live=frozenset({'live', 'running'})), lab)
    assert not any(path.startswith(('runs/live/', 'runs/running/')) for path in rules)


def test_a_finished_uncited_tree_still_goes_whole_once_recorded(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    _built_tree(lab, 'passed', failed=False)
    rules = _rules(_plan(lab), lab)
    assert rules['runs/passed/tree'] == 'tree-not-in-flight'
    assert not any(rule == CACHE_RULE for rule in rules.values()), 'a tree going whole is not entered first'


def _checkout(lab: Path, name: str, envs: tuple[str, ...], current: str) -> Path:
    repo = lab / 'repos' / name
    (repo / '.git').mkdir(parents=True)
    for env in envs:
        (repo / '.venvs' / env / 'lib').mkdir(parents=True)
        _at(repo / '.venvs' / env, OLD)
    swap(repo / '.venv', repo / '.venvs' / current)  # a symlink, or a junction on Windows
    return repo


def test_a_checkouts_non_current_venvs_go_and_its_current_one_stays(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    _checkout(lab, 'app', ('k1', 'k2'), current='k2')
    rules = _rules(_plan(lab), lab)
    assert rules['repos/app/.venvs/k1'] == VENV_RULE
    assert 'repos/app/.venvs/k2' not in rules


def test_planted_control_a_checkout_with_unpushed_commits_is_salvaged_not_touched(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    held = _checkout(lab, 'held', ('k1', 'k2'), current='k2')
    plan = _plan(lab, salvage=[held])
    assert not any(path.startswith('repos/held/') for path in _rules(plan, lab))
    assert any('held' in note and 'salvage' in note for note in plan.notes), 'the note names the salvaged checkout'


def test_an_unread_unpushed_check_decides_no_venv(tmp_path: Path) -> None:
    lab = tmp_path / 'lab'
    _checkout(lab, 'app', ('k1', 'k2'), current='k2')
    plan = cluster_plan(tmp_path, POLICY, root=lab, now=NOW, live=(), repo='r', sources=(), salvage=None)
    assert not any(path.startswith('repos/') for path in _rules(plan, lab))
    assert any('venv-not-current decided nothing' in note for note in plan.notes)


def _git(counts: dict[str, str]) -> object:
    def run(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        out = counts[Path(argv[2]).name]
        return subprocess.CompletedProcess(argv, 0 if out.strip().isdigit() else 128, out, '')

    return run


def test_unpushed_checkouts_names_each_checkout_holding_a_commit_on_no_remote(tmp_path: Path) -> None:
    for name in ('clean', 'ahead'):
        (tmp_path / name / '.git').mkdir(parents=True)
    assert unpushed_checkouts(tmp_path, run=_git({'clean': '0\n', 'ahead': '3\n'})) == [tmp_path / 'ahead']
    assert unpushed_checkouts(tmp_path, run=_git({'clean': '0\n', 'ahead': 'fatal'})) is None, 'unread is no proof'

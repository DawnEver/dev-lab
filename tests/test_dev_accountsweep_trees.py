"""The streamed rules take FINISHED run trees and their build caches (user rulings 2026-12-05: no approval, automatic).

MEASURED 2026-12-05: ``hpcaccount retention --account <user>`` said "would delete 0 paths" while 990 GB of finished
run trees sat under ``~/lab/runs``: only the account's deployed -- old -- kit judged trees. The caller's streamed rules
now do. PLANTED CONTROLS: a live run (a part not recorded), a run the Slurm queue names, and every run while the
queue cannot be read are never entered.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from dev_lab.dev import accountsweep
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.storage import RUNS_RULE, sweep_spec

_OLD = time.time() - 30 * 24 * 3600


def _run(root: Path, sha: str, *, recorded: bool, old: bool) -> Path:
    """``runs/<sha>`` with one part (recorded or not) and a tree holding sources and every build cache."""
    run = root / 'runs' / sha
    (run / 'unit').mkdir(parents=True)
    (run / 'unit' / 'state.json').write_text(json.dumps({'record': {}} if recorded else {}), encoding='utf-8')
    tree = run / 'tree'
    for made in ('src/pkg/__pycache__', 'rust/target/debug', '.lab-native/x', 'output/store', '.venvs/old/bin'):
        (tree / made).mkdir(parents=True)
    (tree / 'src' / 'pkg' / 'a.py').write_text('x = 1\n', encoding='utf-8')
    if old:
        for path in [*run.rglob('*'), run]:
            os.utime(path, (_OLD, _OLD))
    return tree


def _sweep(tmp_path: Path, *, apply: bool = True, full: bool = False) -> list[str]:
    home, root = tmp_path / 'home', tmp_path / 'home' / 'lab'
    spec = sweep_spec(Target('login01.example', root.as_posix()), apply=apply, full=full)
    said: list[str] = []
    accountsweep.sweep(spec, home=home, root=root, cron='', live=[], say=said.append)
    return said


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(accountsweep, 'queue', lambda: '4242 job1 /x/lab/runs/queued/tree ')
    made = tmp_path / 'home' / 'lab'
    made.mkdir(parents=True)
    return made


def test_the_spec_carries_the_tree_rule_and_its_window() -> None:
    spec = sweep_spec(Target('h', '/r'), apply=False)
    assert spec['runs_rule'] == RUNS_RULE
    assert spec['keep_hours'] == spec['cargo_hours']
    assert 'output' in spec['tree_caches']
    assert spec['full'] is False


def test_a_finished_tree_past_its_window_goes_whole(tmp_path: Path, root: Path) -> None:
    tree = _run(root, 'done', recorded=True, old=True)
    said = _sweep(tmp_path)
    assert not tree.exists()
    assert (root / 'runs' / 'done' / 'unit' / 'state.json').is_file(), 'the record stays'
    assert any(f'[retention] deleted {RUNS_RULE}: 1 paths' in line for line in said)


def test_a_finished_tree_within_its_window_loses_only_its_build_caches(tmp_path: Path, root: Path) -> None:
    tree = _run(root, 'fresh', recorded=True, old=False)
    _sweep(tmp_path)
    for gone in ('rust/target', '.lab-native', 'output', 'src/pkg/__pycache__', '.venvs/old'):
        assert not (tree / gone).exists(), gone
    assert (tree / 'src' / 'pkg' / 'a.py').is_file(), 'the sources stay'


def test_at_the_refuse_line_every_finished_tree_goes_whatever_its_age(tmp_path: Path, root: Path) -> None:
    tree = _run(root, 'fresh', recorded=True, old=False)
    _sweep(tmp_path, full=True)
    assert not tree.exists()


def test_planted_control_a_live_or_queued_run_is_never_entered(tmp_path: Path, root: Path) -> None:
    live = _run(root, 'live', recorded=False, old=True)
    queued = _run(root, 'queued', recorded=True, old=True)
    _sweep(tmp_path, full=True)
    for tree in (live, queued):
        assert (tree / 'rust' / 'target').is_dir(), tree
        assert (tree / 'src' / 'pkg' / '__pycache__').is_dir(), tree


def test_planted_control_an_unread_queue_keeps_every_tree(
    tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(accountsweep, 'queue', lambda: None)
    tree = _run(root, 'done', recorded=True, old=True)
    _sweep(tmp_path, full=True)
    assert (tree / 'rust' / 'target').is_dir()


def test_a_dry_run_deletes_nothing(tmp_path: Path, root: Path) -> None:
    tree = _run(root, 'done', recorded=True, old=True)
    said = _sweep(tmp_path, apply=False)
    assert tree.is_dir()
    assert any(f'[retention] would delete {RUNS_RULE}: 1 paths' in line for line in said)

"""THE SWEEP DELETES IN BOUNDED, PACED BATCHES (PROPOSED 2026-12-08: Ada's GPFS slowed for every user).

Measured that week: ezxmw9 held ~943 k files under ``~/lab/runs`` and the every-tick sweep removed finished trees as
one mass delete, on top of a full walk to measure each tree first. Now a pass removes at most ``[retention]
sweep_files`` entries, sleeps ``sweep_pause`` after every ``sweep_batch``, counts while it removes (no measuring
walk), names what it deferred, and a finished tree whose caches are gone is marked so it is not walked every tick.

PLANTED CONTROLS: an unbounded spec removes everything in one pass; a live run is never entered whatever the budget.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from dev_lab.dev import accountsweep, retentionplan
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.storage import sweep_spec

_OLD = time.time() - 30 * 24 * 3600


def _run(root: Path, sha: str, *, files: int, recorded: bool = True, old: bool = True) -> Path:
    run = root / 'runs' / sha
    (run / 'unit').mkdir(parents=True)
    (run / 'unit' / 'state.json').write_text(json.dumps({'record': {}} if recorded else {}), encoding='utf-8')
    tree = run / 'tree' / 'src'
    tree.mkdir(parents=True)
    for n in range(files):
        (tree / f'f{n}.py').write_text('x\n', encoding='utf-8')
    if old:
        for path in [*run.rglob('*'), run]:
            os.utime(path, (_OLD, _OLD))
    return run / 'tree'


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(accountsweep, 'queue', lambda: '')
    made = tmp_path / 'home' / 'lab'
    made.mkdir(parents=True)
    return made


def _sweep(root: Path, sleeps: list[float], **pace: object) -> list[str]:
    spec = {**sweep_spec(Target('h', root.as_posix()), apply=True), **pace}
    said: list[str] = []
    accountsweep.sweep(spec, home=root.parent, root=root, cron='', live=[], say=said.append, sleep=sleeps.append)
    return said


def test_the_policy_declares_the_budget_and_the_pace() -> None:
    policy = retentionplan.load_policy({'sweep_files': 500, 'sweep_batch': 50, 'sweep_pause': '2 s'})
    assert (policy.sweep_files, policy.sweep_batch, policy.sweep_pause) == (500, 50, 2.0)
    spec = sweep_spec(Target('h', '/r'), apply=True)
    assert spec['delete_files'] == retentionplan.Policy().sweep_files > 0
    assert spec['batch_files'] == retentionplan.Policy().sweep_batch > 0


def test_a_pass_stops_at_its_budget_and_names_what_it_deferred(root: Path) -> None:
    first, second = _run(root, 'a' * 40, files=30), _run(root, 'b' * 40, files=30)
    sleeps: list[float] = []
    said = _sweep(root, sleeps, delete_files=20, batch_files=5, batch_pause_s=0.5)
    assert first.exists(), 'twenty entries cannot take either tree whole'
    assert second.exists()
    assert sum(1 for _ in root.rglob('*.py')) == 60 - 20
    assert sleeps == [0.5] * 4, 'a pause after every batch of five'
    assert any('deferred' in line and 'sweep_files' in line for line in said)


def test_the_next_passes_finish_what_the_budget_deferred(root: Path) -> None:
    tree = _run(root, 'a' * 40, files=30)
    for _ in range(3):
        _sweep(root, [], delete_files=20, batch_files=0, batch_pause_s=0)
    assert not tree.exists()


def test_planted_control_an_unbounded_pass_removes_everything_at_once(root: Path) -> None:
    trees = [_run(root, sha * 40, files=30) for sha in 'ab']
    said = _sweep(root, [], delete_files=0, batch_files=0, batch_pause_s=0)
    assert not any(tree.exists() for tree in trees)
    assert not any('deferred' in line for line in said)


def test_planted_control_a_live_run_is_never_entered_whatever_the_budget(root: Path) -> None:
    live = _run(root, 'c' * 40, files=5, recorded=False)
    _sweep(root, [], delete_files=0, batch_files=0, batch_pause_s=0)
    assert sum(1 for _ in live.rglob('*.py')) == 5


def test_a_finished_tree_whose_caches_are_gone_is_marked_and_not_walked_again(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(root, 'd' * 40, files=3, old=False)  # within its window: only its caches would go, and it has none
    _sweep(root, [], delete_files=0, batch_files=0, batch_pause_s=0)
    walked: list[Path] = []
    real = accountsweep._tree_caches
    monkeypatch.setattr(accountsweep, '_tree_caches', lambda tree, spec: walked.append(tree) or real(tree, spec))
    _sweep(root, [], delete_files=0, batch_files=0, batch_pause_s=0)
    assert walked == []

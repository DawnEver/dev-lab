"""The ``runs`` rule: in flight is spared, a cited run keeps its newest trees per part and packs the rest."""

from __future__ import annotations

import json
import os
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from lab_commons.outcomes import Cell, Reason, Status

from dev_lab.dev.diskusage import Usage
from dev_lab.dev.retention import apply, summary
from dev_lab.dev.retentionplan import Plan, Policy, cluster_plan, load_policy

NOW = datetime(2026, 10, 13, 12, tzinfo=UTC)


def _at(path: Path, when: datetime) -> None:
    os.utime(path, (when.timestamp(), when.timestamp()))


def _run(home: Path, sha: str, when: datetime, *, failed: bool = False, done: bool = True, part: str = 'base') -> Path:
    """A run of repo ``r`` with a 3-file tree; *failed*: its recorded cell was REJECTED (a FAIL verdict cites it)."""
    run = home / 'lab' / 'runs' / sha
    record: dict[str, object] = {}
    if failed:
        rejected = Cell(Status.REJECTED, reason=Reason('assertion', 'expected 1, got 2')).to_plain()
        record = {'cells': {'tests/test_a.py::t': rejected}}
    state = {'sha': sha, 'repo': 'r', 'builds': {'env': 'e', 'native': 'n'}, **({'record': record} if done else {})}
    (run / part).mkdir(parents=True, exist_ok=True)
    (run / part / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    _at(run / part / 'state.json', when)
    tree = run / 'tree'
    (tree / 'sub').mkdir(parents=True, exist_ok=True)
    for name in ('a', 'b', 'sub/c'):
        (tree / name).write_text(name, encoding='utf-8')
        _at(tree / name, when)
    for path in (tree / 'sub', tree):
        _at(path, when)
    return run


def _plan(
    home: Path, policy: Policy, *, live: frozenset[str] = frozenset(), occupied: frozenset[str] | None = frozenset()
) -> Plan:
    return cluster_plan(home, policy, root=home / 'lab', now=NOW, live=live, repo='r', sources=(), occupied=occupied)


def _rules(plan: Plan, home: Path) -> dict[str, str]:
    return {d.path.relative_to(home / 'lab').as_posix(): d.rule for d in plan.doomed if not d.if_empty}


POLICY = Policy(runs_keep=1, uv_prune=False)


def test_runs_keep_is_declared_once_in_the_policy() -> None:
    assert Policy().runs_keep == 2
    assert load_policy({'runs_keep': 5}).runs_keep == 5


def test_a_cited_run_beyond_the_newest_per_part_is_packed_into_one_tar(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(days=2), failed=True)
    _run(tmp_path, 'old', NOW - timedelta(days=5), failed=True)
    _run(tmp_path, 'pass', NOW - timedelta(days=5))  # PLANTED CONTROL: an uncited finished tree is deleted
    rules = _rules(_plan(tmp_path, POLICY), tmp_path)
    assert 'runs/new/tree' not in rules, 'the newest cited run of its part keeps its live tree'
    assert rules['runs/old/tree'] == 'tree-packed', 'an older cited run is packed, not kept as many files'
    assert 'runs/old/base' not in rules, 'its verdict record is kept'
    assert rules['runs/pass/tree'] == 'tree-not-in-flight'


def test_the_newest_are_counted_per_part(tmp_path: Path) -> None:
    _run(tmp_path, 'x', NOW - timedelta(days=2), failed=True, part='base')
    _run(tmp_path, 'y', NOW - timedelta(days=5), failed=True, part='gpu')
    rules = _rules(_plan(tmp_path, POLICY), tmp_path)
    assert 'runs/x/tree' not in rules, 'each part keeps its own newest'
    assert 'runs/y/tree' not in rules, 'each part keeps its own newest'


def test_an_in_flight_run_is_spared_by_every_runs_rule(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(days=2), failed=True)
    _run(tmp_path, 'live', NOW - timedelta(days=5), failed=True)  # a live run file (submission intent) names it
    _run(tmp_path, 'queued', NOW - timedelta(days=6), failed=True)  # a queued Slurm job works in its tree
    _run(tmp_path, 'stale', NOW - timedelta(days=40), done=False)  # uncited, old: deleted
    _run(tmp_path, 'held', NOW - timedelta(days=40), done=False)  # uncited, old, but its job is queued
    rules = _rules(_plan(tmp_path, POLICY, live=frozenset({'live'}), occupied=frozenset({'queued', 'held'})), tmp_path)
    for sha in ('live', 'queued', 'held'):
        assert not any(path.startswith(f'runs/{sha}/') for path in rules), f'{sha} is in flight: untouched'
    assert rules['runs/stale/tree'] == 'tree-not-in-flight', 'PLANTED CONTROL: an uncited old run goes'
    assert rules['runs/stale/base'] == 'run-abandoned'


def test_apply_packs_the_tree_into_one_file_and_deletes_the_uncited(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(days=2), failed=True)
    old = _run(tmp_path, 'old', NOW - timedelta(days=5), failed=True)
    stale = _run(tmp_path, 'stale', NOW - timedelta(days=40), done=False)
    plan = _plan(tmp_path, POLICY)
    said: list[str] = []
    apply(plan, POLICY, usage=None, dry_run=True, say=said.append)
    assert (old / 'tree').is_dir(), 'a dry run mutates nothing'
    assert not (old / 'tree.tar').exists(), 'a dry run writes no tar'
    done = apply(plan, POLICY, usage=None, dry_run=False, say=said.append)
    assert not (old / 'tree').exists()
    with tarfile.open(old / 'tree.tar') as tar:
        assert sorted(m.name for m in tar.getmembers() if m.isfile()) == ['tree/a', 'tree/b', 'tree/sub/c']
    assert not stale.exists(), 'the uncited old run is gone'
    assert done.by_rule['tree-packed'][2] == 5 - 1, 'its 5 inodes (3 files, 2 dirs) less the one tar'


def test_a_packed_tree_goes_with_its_run_once_no_longer_cited(tmp_path: Path) -> None:
    run = _run(tmp_path, 'gone', NOW - timedelta(days=40), failed=True)  # past failed_keep: no longer kept
    (run / 'tree.tar').write_bytes(b'tar')
    _at(run / 'tree.tar', NOW - timedelta(days=40))
    rules = _rules(_plan(tmp_path, POLICY), tmp_path)
    assert rules['runs/gone/tree.tar'] == 'tree-not-in-flight'


def test_the_counts_are_reported_before_and_after(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(days=2), failed=True)
    _run(tmp_path, 'old', NOW - timedelta(days=5), failed=True)
    plan = _plan(tmp_path, POLICY)
    done = apply(plan, POLICY, usage=None, dry_run=True, say=lambda _: None)
    usage = Usage(used=10, limit=1000, files=1_900_000, files_limit=2_000_000)
    lines = summary(done, usage, applied=False)
    assert any(line.startswith('[retention] would delete tree-packed: 1 paths') for line in lines)
    freed = 1_900_000 - done.freed_files
    assert f'[retention] usage files 1900000/2000000 (95.0%) -> {freed} ({freed / 2_000_000:.1%})' in lines

"""The ``runs`` rule: in flight is spared, a cited run keeps its newest trees per part and packs the rest."""

from __future__ import annotations

import io
import json
import os
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from lab_commons.outcomes import Cell, Reason, Status

from dev_lab.dev import _retention_paths
from dev_lab.dev._retention_paths import Doomed, remove
from dev_lab.dev.diskusage import Usage, remove_tree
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
    home: Path,
    policy: Policy,
    *,
    live: frozenset[str] = frozenset(),
    occupied: frozenset[str] | None = frozenset(),
    stale_run_files: tuple[Path, ...] = (),
) -> Plan:
    return cluster_plan(home, policy, root=home / 'lab', now=NOW, live=live, repo='r', sources=(), occupied=occupied,
                        stale_run_files=stale_run_files)  # fmt: skip


def _rules(plan: Plan, home: Path) -> dict[str, str]:
    return {d.path.relative_to(home / 'lab').as_posix(): d.rule for d in plan.doomed if not d.if_empty}


POLICY = Policy(runs_keep=1, uv_prune=False)


def test_runs_keep_is_declared_once_in_the_policy() -> None:
    assert Policy().runs_keep == 2
    assert load_policy({'runs_keep': 5}).runs_keep == 5


def test_a_cited_run_beyond_the_newest_per_part_is_packed_into_one_tar(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(hours=40), failed=True)
    _run(tmp_path, 'old', NOW - timedelta(hours=60), failed=True)
    _run(tmp_path, 'pass', NOW - timedelta(hours=60))  # PLANTED CONTROL: an uncited finished tree is deleted
    rules = _rules(_plan(tmp_path, POLICY), tmp_path)
    assert 'runs/new/tree' not in rules, 'the newest cited run of its part keeps its live tree'
    assert rules['runs/old/tree'] == 'tree-packed', 'an older cited run is packed, not kept as many files'
    assert 'runs/old/base' not in rules, 'its verdict record is kept'
    assert rules['runs/pass/tree'] == 'tree-not-in-flight'


def test_the_newest_are_counted_per_part(tmp_path: Path) -> None:
    _run(tmp_path, 'x', NOW - timedelta(hours=40), failed=True, part='base')
    _run(tmp_path, 'y', NOW - timedelta(hours=60), failed=True, part='gpu')
    rules = _rules(_plan(tmp_path, POLICY), tmp_path)
    assert 'runs/x/tree' not in rules, 'each part keeps its own newest'
    assert 'runs/y/tree' not in rules, 'each part keeps its own newest'


def test_an_in_flight_run_is_spared_by_every_runs_rule(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(hours=40), failed=True)
    _run(tmp_path, 'live', NOW - timedelta(hours=60), failed=True)  # a live run file (submission intent) names it
    _run(tmp_path, 'queued', NOW - timedelta(hours=66), failed=True)  # a queued Slurm job works in its tree
    _run(tmp_path, 'stale', NOW - timedelta(days=40), done=False)  # uncited, old: deleted
    _run(tmp_path, 'held', NOW - timedelta(days=40), done=False)  # uncited, old, but its job is queued
    rules = _rules(_plan(tmp_path, POLICY, live=frozenset({'live'}), occupied=frozenset({'queued', 'held'})), tmp_path)
    for sha in ('live', 'queued', 'held'):
        assert not any(path.startswith(f'runs/{sha}/') for path in rules), f'{sha} is in flight: untouched'
    assert rules['runs/stale/tree'] == 'tree-not-in-flight', 'PLANTED CONTROL: an uncited old run goes'
    assert rules['runs/stale/base'] == 'run-abandoned'


def test_apply_packs_the_tree_into_one_file_and_deletes_the_uncited(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(hours=40), failed=True)
    old = _run(tmp_path, 'old', NOW - timedelta(hours=60), failed=True)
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


def test_a_packed_tree_leaves_out_what_is_made_again_and_keeps_what_diagnoses(tmp_path: Path) -> None:
    """PLANTED CONTROL: a directory named cache elsewhere, and the logs beside the caches, are packed."""
    tree = tmp_path / 'runs' / 'old' / 'tree'
    kept = ('output/logs/a.log', 'output/store/x/record.json', 'src/cache/b.py', 'nested/output/cache/c')
    gone = ('output/cache/cargo/debug/big.rlib', 'output/cache/ruff/x', 'output/store/x/field.npz', 'rust/target/a.o')
    for name in (*gone, *kept):
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text(name, encoding='utf-8')
    remove(Doomed(tree, 'tree-packed', pack=True))
    assert not tree.exists()
    with tarfile.open(tree.with_name('tree.tar')) as tar:
        files = {one.name for one in tar.getmembers() if one.isfile()}
    assert files == {f'tree/{name}' for name in kept}


def test_a_pack_written_with_its_caches_loses_them_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-25: 434 packs of older kits held 726 GiB on an account that then took no new work.

    PLANTED: the pack of an in-flight sha stays as it is, and a dry run rewrites nothing.
    """
    monkeypatch.setattr(_retention_paths, 'SLIM_FROM', 1024)
    for sha in ('new', 'old', 'live'):
        run = _run(tmp_path, sha, NOW - timedelta(hours=60), failed=True)
        remove_tree(run / 'tree')
        with tarfile.open(run / 'tree.tar', 'w') as tar:
            members = (
                ('output/cache/big.rlib', 5000),
                ('output/store/a/field.npz', 4000),
                ('output/store/a/record.json', 9),
            )
            for name, size in (*members, ('output/logs/a.log', 30), ('output/cached', 7)):
                one = tarfile.TarInfo(f'tree/{name}')
                one.size = size
                tar.addfile(one, io.BytesIO(b'x' * size))
    pack = tmp_path / 'lab' / 'runs' / 'old' / 'tree.tar'
    plan = _plan(tmp_path, POLICY, live=frozenset({'live'}))
    apply(plan, POLICY, usage=None, dry_run=True, say=lambda _line: None)
    pack.with_name('.retention-slimmed').touch()  # an older kit left the caches out of it, not the results
    before = pack.stat().st_size
    assert before > 9000
    done = apply(plan, POLICY, usage=None, dry_run=False, say=lambda _line: None)
    assert done.by_rule['pack-slimmed'] == (2, 18000, 0)
    with tarfile.open(pack) as tar:
        left = {'tree/output/logs/a.log': 30, 'tree/output/cached': 7, 'tree/output/store/a/record.json': 9}
        assert {one.name: one.size for one in tar} == left
        log = tar.extractfile('tree/output/logs/a.log')
        assert log is not None
        assert log.read() == b'x' * 30
    assert (tmp_path / 'lab' / 'runs' / 'live' / 'tree.tar').stat().st_size == before
    assert not [one for one in _plan(tmp_path, POLICY).doomed if one.path == pack], 'and it is looked into once'


def test_a_packed_tree_goes_with_its_run_once_no_longer_cited(tmp_path: Path) -> None:
    run = _run(tmp_path, 'gone', NOW - timedelta(days=40), failed=True)  # past failed_keep: no longer kept
    (run / 'tree.tar').write_bytes(b'tar')
    _at(run / 'tree.tar', NOW - timedelta(days=40))
    rules = _rules(_plan(tmp_path, POLICY), tmp_path)
    assert rules['runs/gone/tree.tar'] == 'tree-not-in-flight'


def test_the_counts_are_reported_before_and_after(tmp_path: Path) -> None:
    _run(tmp_path, 'new', NOW - timedelta(hours=40), failed=True)
    _run(tmp_path, 'old', NOW - timedelta(hours=60), failed=True)
    plan = _plan(tmp_path, POLICY)
    done = apply(plan, POLICY, usage=None, dry_run=True, say=lambda _: None)
    usage = Usage(used=10, limit=1000, files=1_900_000, files_limit=2_000_000)
    lines = summary(done, usage, applied=False)
    assert any(line.startswith('[retention] would delete tree-packed: 1 paths') for line in lines)
    freed = 1_900_000 - done.freed_files
    assert f'[retention] usage files 1900000/2000000 (95.0%) -> {freed} ({freed / 2_000_000:.1%})' in lines


def _job(home: Path, sha: str, when: datetime) -> Path:
    job = home / 'lab' / 'jobs' / sha / 'run1'
    job.mkdir(parents=True)
    (job / 'job.sh').write_text('#!/bin/sh', encoding='utf-8')
    for path in (job / 'job.sh', job, job.parent):
        _at(path, when)
    return job.parent


def test_a_job_directory_goes_once_its_sha_is_not_in_flight(tmp_path: Path) -> None:
    _job(tmp_path, 'done', NOW - timedelta(days=2))
    _job(tmp_path, 'queued', NOW - timedelta(days=2))
    _job(tmp_path, 'young', NOW - timedelta(minutes=5))
    rules = _rules(_plan(tmp_path, POLICY, occupied=frozenset({'queued'})), tmp_path)
    assert rules['jobs/done'] == 'job-not-in-flight'
    assert 'jobs/queued' not in rules, 'a queued job submits from it'
    assert 'jobs/young' not in rules, 'a submission being written is in flight'


def test_an_unreadable_queue_deletes_no_job_directory(tmp_path: Path) -> None:
    _job(tmp_path, 'done', NOW - timedelta(days=2))
    assert 'jobs/done' not in _rules(_plan(tmp_path, POLICY, occupied=None), tmp_path)


def test_a_recorded_run_closes_its_tree_at_the_next_tick_not_after_min_age(tmp_path: Path) -> None:
    """A verdict-only tree never lingers as loose files: once recorded it goes (or packs) on the tick that sees it."""
    _run(tmp_path, 'passed', NOW - timedelta(minutes=30))  # recorded half an hour ago, its job ended
    _run(tmp_path, 'n1', NOW - timedelta(minutes=1), failed=True)
    _run(tmp_path, 'failed', NOW - timedelta(minutes=30), failed=True)
    _run(tmp_path, 'running', NOW - timedelta(minutes=5), done=False)  # PLANTED CONTROL: unrecorded and young
    _run(tmp_path, 'rerun', NOW - timedelta(minutes=5))  # recorded, but a live run file names it again
    plan = _plan(tmp_path, POLICY, live=frozenset({'rerun'}))
    rules = _rules(plan, tmp_path)
    assert rules['runs/passed/tree'] == 'tree-not-in-flight'
    assert rules['runs/failed/tree'] == 'tree-packed'
    assert 'runs/running/tree' not in rules, 'an unrecorded young run is in flight'
    assert 'runs/rerun/tree' not in rules, 'a live run file keeps a recorded sha in flight'
    doomed = {d.path.parent.name: d for d in plan.doomed if d.path.name == 'tree'}
    assert doomed['passed'].idle_hours == 0.25, 'only a re-run starting before removal keeps a recorded tree'


def test_a_live_run_whose_state_names_no_builds_keeps_every_env(tmp_path: Path) -> None:
    """Measured 2026-12-01 20:22Z: envs are KEYED and REUSED, so a run in prep may be running on an env built days ago.

    Retention took a live run's no-builds state as referencing nothing and deleted ``envs/<key>`` under every prep
    reusing it: each in-flight head was released ``no part log=<root>/envs/<key>.log class=environment``.
    """
    run = _run(tmp_path, 'old', NOW - timedelta(days=2), done=False)
    (run / 'base' / 'state.json').write_text(json.dumps({'sha': 'old', 'repo': 'r'}), encoding='utf-8')
    env = tmp_path / 'lab' / 'envs' / 'e9'
    env.mkdir(parents=True)
    _at(env, NOW - timedelta(days=2))
    for live, occupied in ((frozenset({'old'}), frozenset()), (frozenset(), frozenset({'old'}))):
        plan = _plan(tmp_path, POLICY, live=live, occupied=occupied)
        assert 'envs/e9' not in _rules(plan, tmp_path), 'its prep may be reusing it: an unprovable reference'
        assert any('decided nothing' in n and 'in-flight run old (its state names no builds)' in n for n in plan.notes)


def test_a_recent_but_unproven_run_whose_state_names_no_builds_references_nothing(tmp_path: Path) -> None:
    """Measured 2026-12-01: two stale no-builds states kept every env. Neither live nor queued, they hold nothing."""
    run = _run(tmp_path, 'old', NOW - timedelta(hours=1), done=False)
    (run / 'base' / 'state.json').write_text(json.dumps({'sha': 'old', 'repo': 'r'}), encoding='utf-8')
    _at(run / 'base' / 'state.json', NOW - timedelta(hours=1))
    for name, when in (('e9', NOW - timedelta(days=2)), ('young', NOW)):
        env = tmp_path / 'lab' / 'envs' / name
        env.mkdir(parents=True)
        _at(env, when)
    plan = _plan(tmp_path, POLICY)
    rules = _rules(plan, tmp_path)
    assert rules['envs/e9'] == 'env-unreferenced'
    assert 'envs/young' not in rules, 'PLANTED CONTROL: an env younger than min_age may be the one it builds'


def test_a_pass_says_why_its_runs_are_kept(tmp_path: Path) -> None:
    _run(tmp_path, 'q', NOW - timedelta(days=2))
    _run(tmp_path, 'f', NOW - timedelta(days=2), failed=True)
    (note,) = [n for n in _plan(tmp_path, POLICY, occupied=frozenset({'q'})).notes if n.startswith('runs kept')]
    assert note == (
        'runs kept: 1 of 2 in flight (live run file 0, queued or running job 1, active within min_age 0); '
        '1 failed within failed_keep'
    )


def test_an_unrecorded_run_waiting_for_room_keeps_its_tree_until_abandon(tmp_path: Path) -> None:
    """B125: its run file names it and no job is queued -- the forge still counts it running."""
    young, stale = 'a' * 40, 'b' * 40
    _run(tmp_path, young, NOW - timedelta(days=3), done=False)
    _run(tmp_path, stale, NOW - timedelta(days=40), done=False)
    files = tuple(tmp_path / 'lab' / 'forge-runs' / f'0123456789ab-{sha}-base-full.json' for sha in (young, stale))
    files[0].parent.mkdir(parents=True)
    for file in files:
        file.write_text('{}', encoding='utf-8')
    rules = _rules(_plan(tmp_path, POLICY, stale_run_files=files), tmp_path)
    assert not any(young in path for path in rules), 'neither its tree nor its run file goes'
    assert rules[f'runs/{stale}/tree'] == 'tree-not-in-flight', 'past abandon it is reclaimed'
    assert rules[f'runs/{stale}/base'] == 'run-abandoned'
    assert rules[f'forge-runs/{files[1].name}'] == 'run-file-stale'


def test_a_superseded_run_that_never_got_a_round_loses_its_tree_past_min_age(tmp_path: Path) -> None:
    """2026-12-22: 49 such trees, 6 h to days old, held an account at 88 % of its files; nothing named them any more.

    PLANTED CONTROL: one touched within ``min_age`` stays.
    """
    _run(tmp_path, 'dropped', NOW - timedelta(hours=7), done=False)
    _run(tmp_path, 'fresh', NOW - timedelta(hours=5), done=False)
    rules = _rules(_plan(tmp_path, POLICY), tmp_path)
    assert rules['runs/dropped/tree'] == 'tree-not-in-flight'
    assert 'runs/dropped/base' not in rules, 'its small state stays until abandon'
    assert not any(path.startswith('runs/fresh/') for path in rules)


def test_past_70_percent_the_oldest_failed_run_goes_first_and_only_until_it_is_under(tmp_path: Path) -> None:
    """Integrator D292. PLANTED CONTROLS: at 70 % nothing goes, and a run still queued never does."""
    for sha, hours in (('old', 60), ('new', 40), ('live', 66)):
        run = _run(tmp_path, sha, NOW - timedelta(hours=hours), failed=True)
        remove(Doomed(run / 'tree', 'tree-packed', pack=True))
    plan = cluster_plan(
        tmp_path, Policy(uv_prune=False), root=tmp_path / 'lab', now=NOW, live={'live'}, repo='r', sources=()
    )
    packs = {sha: tmp_path / 'lab' / 'runs' / sha / 'tree.tar' for sha in ('old', 'new', 'live')}
    assert [one.path for one in plan.harder if one.path in packs.values()] == [packs['old'], packs['new']]
    size = packs['old'].stat().st_size
    for used, left in ((70 * size, {'old', 'new', 'live'}), (71 * size, {'new', 'live'})):
        apply(plan, Policy(), usage=Usage(used, 100 * size, None, None), dry_run=False, say=lambda _line: None)
        assert {sha for sha, pack in packs.items() if pack.is_file()} == left

"""Storage retention: a tree or env goes once nothing in flight needs it, every tick, each deletion logged."""

from __future__ import annotations

import importlib
import json
import os
import shlex
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from _forge_fake import git_out, run_git
from lab_commons.hpc.slurm import parse_workdirs
from lab_commons.outcomes import Cell, Reason, Status

from dev_lab.dev import _retention_home, retention, retentionheld, retentionqueue
from dev_lab.dev.diskusage import Usage, parse_mmlsquota
from dev_lab.dev.retention import apply, serve_pass
from dev_lab.dev.retentionplan import (
    Plan,
    Policy,
    carry_sources,
    cluster_plan,
    in_flight,
    load_policy,
    runs,
    workstation_plan,
)
from dev_lab.dev.retentionqueue import occupied_shas
from dev_lab.dev.servelock import held

NOW = datetime(2026, 10, 13, 12, tzinfo=UTC)
OLD = NOW - timedelta(days=10)
YOUNG = NOW - timedelta(hours=1)


def _touch(path: Path, when: datetime, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(b'x' * size)
    os.utime(path, (when.timestamp(), when.timestamp()))
    return path


def _written(path: Path, text: str, when: datetime) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return _touch(path, when)


def _dir(path: Path, when: datetime, size: int = 10) -> Path:
    _touch(path / 'f', when, size)
    os.utime(path, (when.timestamp(), when.timestamp()))
    return path


def _run(
    home: Path, sha: str, env: str, when: datetime, *, done: bool = True, repo: str = 'r', native: str = 'n4'
) -> None:
    builds = {'env': env, 'native': native}
    state = {'sha': sha, 'repo': repo, 'env': 'hash', 'builds': builds, **({'record': {}} if done else {})}
    path = home / 'lab' / 'runs' / sha / 'base' / 'state.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding='utf-8')
    _touch(path, when)
    _dir(home / 'lab' / 'runs' / sha / 'tree', when)


def _doomed(plan: Plan) -> dict[str, str]:
    """Each doomed path by name -- a tree by its sha; a run's state parts (``runs/<sha>/<part>``) are read apart."""
    return {(d.path.parent.name if d.path.name == 'tree' else d.path.name): d.rule for d in plan.doomed
             if not d.if_empty and (d.path.name == 'tree' or d.path.parent.parent.name != 'runs')}  # fmt: skip


@pytest.fixture
def home(tmp_path: Path) -> Path:
    # five finished runs of this repo; SOURCES names the three a live tip carries from
    for i, sha in enumerate(['a1', 'a2', 'a3', 'a4', 'a5']):
        _run(tmp_path, sha, 'e1', OLD + timedelta(hours=i))
    _run(tmp_path, 'b1', 'e2', OLD - timedelta(days=5), repo='other', native='n3')  # another repo's to judge
    _run(tmp_path, 'f1', 'e1', OLD - timedelta(days=1), done=False)  # in flight: no record, live file
    _run(tmp_path, 'g1', 'e1', NOW - timedelta(days=30), done=False)  # abandoned: no record, no live file
    _dir(tmp_path / 'lab' / 'runs' / 'orphan' / 'tree', OLD)
    _dir(tmp_path / 'lab' / 'runs' / 'building' / 'tree', YOUNG)
    for key in ('e1', 'e2', 'e3'):
        _dir(tmp_path / 'lab' / 'envs' / key, OLD)
        _touch(tmp_path / 'lab' / 'envs' / f'{key}.log', OLD)
    _dir(tmp_path / 'lab' / 'envs' / 'e4', YOUNG)
    for i in range(5):
        _dir(tmp_path / 'lab' / 'native' / f'n{i}', OLD + timedelta(hours=i))
    _touch(tmp_path / 'lab' / 'cache' / 'packs' / 'a1.pack', OLD)
    _touch(tmp_path / 'lab' / 'cache' / 'packs' / 'f1.pack', OLD)
    _touch(tmp_path / 'slurm-1.out', OLD)
    _touch(tmp_path / 'slurm-2.out', YOUNG)
    _touch(tmp_path / 'lab' / 'serve' / 'r.log', OLD, size=3 * 1024 * 1024)
    _touch(tmp_path / 'lab' / 'serve' / 's.log', OLD, size=10)
    return tmp_path


POLICY = Policy(log_max=1024**2, uv_prune=False)
SOURCES = {'a3', 'a4', 'a5'}
#: Each served repo's current build (``retention.current_builds``): r's next tick builds e1/n4, other's e2/n3.
CURRENT = (('repo r', {'env': 'e1', 'native': 'n4'}), ('repo other', {'env': 'e2', 'native': 'n3'}))


def _plan(home: Path, current: tuple[tuple[str, object], ...] = CURRENT) -> Plan:
    return cluster_plan(
        home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, current_builds=current
    )


def test_cluster_plan_deletes_only_the_unreferenced(home: Path) -> None:
    plan = _plan(home)
    assert _doomed(plan) == {
        'a1': 'tree-not-in-flight',  # its state goes too: run-not-a-carry-source (below)
        'a2': 'tree-not-in-flight',
        'a3': 'tree-not-in-flight',
        'a4': 'tree-not-in-flight',
        'a5': 'tree-not-in-flight',
        'b1': 'tree-not-in-flight',
        'g1': 'tree-not-in-flight',
        'orphan': 'tree-not-in-flight',
        'e3': 'env-unreferenced',
        'e3.log': 'env-unreferenced',
        'n0': 'native-unreferenced',
        'n1': 'native-unreferenced',
        'n2': 'native-unreferenced',
        'a1.pack': 'pack-not-in-flight',
        'slurm-1.out': 'slurm-out-finished',
        'r.log': 'log-over-size',
    }
    parts = [d for d in plan.doomed if d.path.parent.parent.name == 'runs' and d.path.name != 'tree']
    runs = {d.path.parent.name: d.rule for d in parts}
    assert runs == {'a1': 'run-not-a-carry-source', 'a2': 'run-not-a-carry-source', 'g1': 'run-abandoned'}
    assert (home / 'lab' / 'runs' / 'a3' / 'base') not in {d.path for d in plan.doomed}, (
        'a carry source keeps its STATE'
    )
    emptied = {d.path.name for d in plan.doomed if d.rule == 'run-emptied'}
    assert emptied == {'a1', 'a2', 'g1', 'orphan'}, 'a sha whose parts and tree all go; a3 keeps its state (control)'
    kept = {'f1', 'building'}
    assert not {d.path.parent.name for d in plan.doomed if d.path.name == 'tree'} & kept, 'in flight: kept'


def test_each_repository_cache_is_kept_and_its_worktrees_pruned(home: Path) -> None:
    ci = home / 'lab'
    caches = [ci / 'cache' / 'git' / 'o-a-00000000.git', ci / 'cache' / 'git' / 'o-b-11111111.git']
    for cache in caches:
        cache.mkdir(parents=True)
    plan = _plan(home)
    assert not {d.path for d in plan.doomed} & set(caches), "a repository's own cache is kept"
    pruned = [c[2] for c in plan.commands if c[-2:] == ('worktree', 'prune')]
    assert pruned == [str(c) for c in caches]


def test_a_cargo_target_goes_when_no_kept_run_names_its_native_key(home: Path) -> None:
    """``cache/cargo/<native key>`` follows its key; the retired shared target's dirs name no key."""
    targets = home / 'lab' / 'cache' / 'cargo'
    for name in ('n3', 'n4', 'n9', 'release'):
        _dir(targets / name, OLD)
    _touch(targets / 'n9.lock', OLD)
    _dir(targets / 'n8', YOUNG)
    doomed = {d.path.name: d.rule for d in _plan(home).doomed if d.path.parent == targets}
    assert doomed == {'n9': 'cargo-unreferenced', 'n9.lock': 'cargo-unreferenced', 'release': 'cargo-unreferenced'}
    guards = {d.path.name: d.guard for d in _plan(home).doomed if d.path.parent == targets}
    assert guards == {'n9': targets / 'n9.lock', 'n9.lock': targets / 'n9.lock', 'release': targets / 'release.lock'}


def test_a_cargo_target_a_build_holds_is_kept_and_said(home: Path) -> None:
    """B92: removal takes the build's lock without waiting (servelock.held); held, the target is kept, said once.

    Measured 2026-12-19: a rebuild reused an old key directory (its mtime never moved), the sweep removed it, and the
    native link found ``runtime_execution``'s rlib gone. The lock here is a real one, held by a second handle.
    """
    targets = home / 'lab' / 'cache' / 'cargo'
    target = _dir(targets / 'n9', OLD)
    lock = _touch(targets / 'n9.lock', OLD)
    plan = Plan(tuple(d for d in _plan(home).doomed if d.path == target))
    lines: list[str] = []
    with held(lock) as building:
        assert building
        apply(plan, POLICY, usage=None, dry_run=False, say=lines.append, run=_no_run)
    assert target.is_dir()
    assert [json.loads(line).get('kept') for line in lines] == [f'a build holds {lock}']
    apply(plan, POLICY, usage=None, dry_run=False, say=lines.append, run=_no_run)  # planted control: released
    assert not target.exists()


def test_a_target_with_no_lock_beside_it_goes_and_no_lock_is_made(home: Path) -> None:
    targets = home / 'lab' / 'cache' / 'cargo'
    target = _dir(targets / 'n9', OLD)
    plan = Plan(tuple(d for d in _plan(home).doomed if d.path == target))
    apply(plan, POLICY, usage=None, dry_run=False, say=lambda _: None, run=_no_run)
    assert not target.exists()
    assert not (targets / 'n9.lock').exists()


def test_harder_is_this_repos_carry_sources_oldest_first_never_in_flight(home: Path) -> None:
    plan = _plan(home)
    assert [d.path.parent.name for d in plan.harder] == ['a3', 'a4', 'a5'], "f1 is in flight, b1 is another repo's"
    assert {d.path.name for d in plan.harder} == {'base'}, 'their trees already went: not in flight'


def test_a_sha_whose_other_part_is_unrecorded_is_an_unrecorded_run(tmp_path: Path) -> None:
    """Every part of a sha has its own state (``runs/<sha>/<part>``); the sha's run ends with its LAST part.

    PLANTED CONTROL: the recorded base part is the newer file, so a newest-wins read would call it done.
    """
    for part, state, when in (('femm', {'sha': 's', 'repo': 'r'}, OLD), ('base', {'sha': 's', 'record': {}}, YOUNG)):
        path = tmp_path / 'runs' / 's' / part / 'state.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(state), encoding='utf-8')
        _touch(path, when)
    [(path, state, when)] = runs(tmp_path)
    assert (path.name, 'record' in state, state['repo'], when) == ('s', False, 'r', YOUNG)


def test_in_flight_is_live_occupied_ungathered_or_being_built(home: Path) -> None:
    """The ONE definition every keep-for-flight rule reads; the abandoned and the gathered are not in it."""
    flying = in_flight(home / 'lab', POLICY, now=NOW, live={'x9'}, occupied={'a2'})
    assert flying == {'x9', 'a2', 'building'}, 'f1 is past abandon: only its live run file keeps it'


def test_a_run_whose_jobs_left_the_queue_is_in_flight_only_while_it_was_just_worked_in(home: Path) -> None:
    """Integrator D291: a run with a round submitted and no job left keeps nothing for ``min_age``.

    PLANTED CONTROL: with the queue unread nothing is proven, so it stays.
    """
    _run(home, 'gone', 'e5', YOUNG, done=False)
    state = home / 'lab' / 'runs' / 'gone' / 'base' / 'state.json'
    data = json.loads(state.read_text(encoding='utf-8'))
    for worked, flies in ((NOW - timedelta(minutes=20), True), (NOW - timedelta(hours=2), False)):
        state.write_text(json.dumps({**data, 'current': 'r0'}), encoding='utf-8')
        for one in (state, state.parent, home / 'lab' / 'runs' / 'gone' / 'tree' / '.lab-ci'):
            if one.exists():
                _touch(one, worked)
        assert ('gone' in in_flight(home / 'lab', POLICY, now=NOW, live=(), occupied=())) is flies
        assert 'gone' in in_flight(home / 'lab', POLICY, now=NOW, live=(), occupied=None)


def _last_touched(run: Path, when: datetime) -> None:
    for one in (*run.rglob('*'), run / 'base'):
        _touch(one, when)


def test_a_run_prepared_and_never_submitted_is_in_flight_only_while_a_run_file_names_it(home: Path) -> None:
    """2027-01-01: 18 of an account's 96 runs had a tree, no round and no run file, and stayed for ``min_age``.

    PLANTED CONTROLS: a run file naming it, the work of the last hour, and a queue nobody read each keep it.
    """
    lab = home / 'lab'
    _run(home, 'gone', 'e5', YOUNG, done=False)
    _last_touched(lab / 'runs' / 'gone', NOW - timedelta(hours=2))
    assert 'gone' not in in_flight(lab, POLICY, now=NOW, live=(), occupied=())
    assert 'gone' in in_flight(lab, POLICY, now=NOW, live=(), occupied=(), held=('gone',))
    assert 'gone' in in_flight(lab, POLICY, now=NOW, live=(), occupied=None)
    _touch(lab / 'runs' / 'gone' / 'tree', NOW - timedelta(minutes=20))
    assert 'gone' in in_flight(lab, POLICY, now=NOW, live=(), occupied=()), 'its tree is being checked out'


def test_a_tree_the_plan_gave_up_is_not_kept_by_the_removal(home: Path) -> None:
    """The plan let a settled run go after an hour and the removal asked for six: the tree stayed, each pass."""
    run = home / 'lab' / 'runs' / 'gone'
    now = datetime.now(UTC)
    _run(home, 'gone', 'e5', YOUNG, done=False)
    _last_touched(run, now - timedelta(hours=2))
    plan = cluster_plan(home, POLICY, root=home / 'lab', now=now, live={'f1'}, repo='r', sources=SOURCES)
    mine = Plan(tuple(d for d in plan.doomed if d.path == run / 'tree'))
    assert mine.doomed
    apply(mine, POLICY, usage=None, dry_run=False, say=lambda _: None, run=_no_run)
    assert not (run / 'tree').exists()


def test_an_env_is_kept_for_a_proven_run_or_a_served_repos_current_build_only(home: Path) -> None:
    """A recorded run's env goes, newest or not: only the current build and a PROVEN in-flight run keep one."""
    for sha, env in (('a3', 'e8'), ('a5', 'e9')):
        state = home / 'lab' / 'runs' / sha / 'base' / 'state.json'
        data = json.loads(state.read_text(encoding='utf-8'))
        state.write_text(json.dumps({**data, 'builds': {'env': env, 'native': 'n4'}}), encoding='utf-8')
        _touch(state, OLD + timedelta(hours=int(sha[1])))
        _dir(home / 'lab' / 'envs' / env, OLD)
    doomed = _doomed(_plan(home))
    assert doomed['e8'] == doomed['e9'] == 'env-unreferenced', "a5 is r's newest recorded run: no reference now"
    assert 'e1' not in doomed, "PLANTED CONTROL: r's current build and f1's live run file name it"
    assert 'e2' not in doomed, "PLANTED CONTROL: the other repo's current build names it"


def test_a_run_merely_active_within_min_age_keeps_no_env(home: Path) -> None:
    """Measured 2026-12-01: failing runs re-touched each tick read as active and kept eleven 42 k-file envs.

    Active is no proof: only a live run file or a queued job keeps a run's env (#1242's rule).
    """
    _run(home, 'h1', 'e5', YOUNG, done=False)
    _dir(home / 'lab' / 'envs' / 'e5', OLD)
    assert 'h1' in in_flight(home / 'lab', POLICY, now=NOW, live=(), occupied=()), 'its tree is still kept'
    assert _doomed(_plan(home))['e5'] == 'env-unreferenced'
    kept = cluster_plan(home, POLICY, root=home / 'lab', now=NOW, live={'f1', 'h1'}, repo='r', sources=SOURCES)
    assert 'e5' not in _doomed(kept), 'PLANTED CONTROL: a live run file names it'
    queued = cluster_plan(
        home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, occupied={'h1'}
    )
    assert 'e5' not in _doomed(queued), 'PLANTED CONTROL: a queued job of it names it'


def test_a_current_build_that_cannot_be_keyed_keeps_every_env(home: Path) -> None:
    plan = _plan(home, (('the current build of r (its HEAD could not be keyed)', None),))
    assert not any(d.rule == 'env-unreferenced' for d in plan.doomed)
    assert any('the current build of r' in note for note in plan.notes), 'the undecided rule names why'


def test_current_builds_keys_each_served_checkouts_head(tmp_path: Path) -> None:
    served, bare, plain = tmp_path / 'served', tmp_path / 'undeclared', tmp_path / 'not-git'
    declared = '[project]\nname = "x"\n[tool.lab_commons.hpc]\n'
    for checkout, text in ((served, declared), (bare, '[project]\n')):
        checkout.mkdir()
        run_git(checkout, 'init', '-q')
        (checkout / 'pyproject.toml').write_text(text, encoding='utf-8')
        run_git(checkout, 'add', '.')
        run_git(checkout, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'c')
    plain.mkdir()
    [(who, builds)] = retention.current_builds([served, bare, plain])
    expected = retention.seat_builds(served, git_out(served, 'rev-parse', 'HEAD'))
    assert 'served' in who
    assert builds == {'env': expected.env_key, 'native': expected.native_key}


def test_a_job_in_a_tree_a_run_built_names_that_runs_builds(home: Path) -> None:
    """Only a job no run state explains blocks the env rules; one in a run's tree is read through its state."""
    plan = cluster_plan(
        home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, occupied={'a3'}
    )
    assert _doomed(plan)['e3'] == 'env-unreferenced'
    assert (home / 'lab' / 'runs' / 'a3' / 'tree') not in {d.path for d in plan.doomed}


def test_carry_sources_are_the_carrys_own_nearest_runs_per_tip(tmp_path: Path) -> None:
    """A linear history c0..c5 with runs at c0..c4: tip c5 reads c4 c3 c2; c0 c1 are nobody's source."""
    run_git(tmp_path, 'init', '-q')
    shas = []
    for i in range(6):
        run_git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', f'c{i}')
        shas.append(git_out(tmp_path, 'rev-parse', 'HEAD'))
    runs = shas[:5]
    assert carry_sources(tmp_path, runs, [shas[5]]) == set(shas[2:5])
    assert carry_sources(tmp_path, runs, [shas[3]]) == set(shas[0:4]), "a tip that ran is its own child's source"


def test_apply_logs_every_deletion_and_dry_run_deletes_nothing(home: Path) -> None:
    plan = _plan(home)
    lines: list[str] = []
    apply(plan, POLICY, usage=None, dry_run=True, say=lines.append, run=_no_run)
    assert (home / 'lab' / 'runs' / 'a1' / 'base').exists()
    assert all(json.loads(line)['dry_run'] for line in lines)
    done = apply(plan, POLICY, usage=None, dry_run=False, say=lines.append, run=_no_run)
    assert not (home / 'lab' / 'runs' / 'a1' / 'base').exists()
    assert (home / 'lab' / 'runs' / 'a3' / 'base').exists()
    assert (home / 'lab' / 'runs' / 'f1').exists()
    assert (home / 'lab' / 'serve' / 'r.log.1').exists()
    row = json.loads(lines[-1])
    assert {'path', 'bytes', 'rule'} <= row.keys()
    assert done.freed_bytes > 0
    assert done.over is False


def test_the_cli_is_a_dry_run_reporting_paths_bytes_and_files_per_rule(home: Path, monkeypatch) -> None:
    """Ada's binding ceiling is the FILE quota: the dry run says what goes per rule and where files would land."""
    said: list[str] = []
    quota = Usage(used=10 * 10**9, limit=1000 * 10**9, files=960_000, files_limit=2_000_000)
    monkeypatch.setattr(retention, '_plan_for', lambda *_a, **_k: _plan(home))
    monkeypatch.setenv('LAB_ROOT', (home / 'lab').as_posix())
    monkeypatch.setattr(retention, 'read_usage', lambda *_a, **_k: quota)
    monkeypatch.setattr(retention, '_run_files', lambda *_: (set(), []))
    monkeypatch.setattr(retention, 'section', lambda _name: {'log_max': '1 MiB', 'uv_prune': False})
    monkeypatch.setattr(retention, 'emit', said.append)
    assert retention.main(['--cluster']) == 0
    assert (home / 'lab' / 'runs' / 'a1' / 'base').exists(), 'without --apply nothing is touched'
    summary = [line for line in said if line.startswith('[retention]')]
    assert '[retention] would delete run-not-a-carry-source: 2 paths, 0.0 MB, 4 files' in summary
    assert any(line.startswith('[retention] would delete 19 paths') for line in summary), summary
    assert any('files 960000/2000000 (48.0%) -> ' in line for line in summary), summary
    said.clear()
    assert retention.main(['--cluster', '--apply']) == 0
    assert not (home / 'lab' / 'runs' / 'a1' / 'base').exists(), 'PLANTED CONTROL: --apply deletes'
    assert any(line.startswith('[retention] deleted run-not-a-carry-source') for line in said), said


def test_quota_pressure_prunes_harder_until_target_and_reports_still_over(home: Path) -> None:
    plan = _plan(home)
    near = Usage(used=95 * 10**9, limit=100 * 10**9, files=None, files_limit=None)
    done = apply(plan, POLICY, usage=near, dry_run=False, say=lambda _: None, run=_no_run)
    assert not (home / 'lab' / 'runs' / 'a3' / 'base').exists(), 'pressure removed the oldest carry source'
    assert (home / 'lab' / 'runs' / 'f1').exists()
    assert done.over, 'a few bytes freed cannot bring 95% under the pressure line'


def test_mmlsquota_is_read_for_blocks_and_files() -> None:
    text = (
        '                         Block Limits                                               |     File Limits\n'
        'Filesystem Fileset    type             KB      quota      limit   in_doubt    grace |    files   quota    '
        'limit in_doubt    grace  Remarks\n'
        'dss2fs01   HOME       USR        10261120 1048576000 1101004800    1643488     none |   516915 2000000  '
        '2020000      340     none \n'
    )
    usage = parse_mmlsquota(text)
    assert usage == Usage(used=10261120 * 1024, limit=1048576000 * 1024, files=516915, files_limit=2000000)
    assert usage.fraction() == pytest.approx(516915 / 2000000, abs=0.0)  # exact integers; files are the nearer ceiling
    assert parse_mmlsquota('no quota') is None


def test_workstation_plan_removes_stale_forge_trees_only(tmp_path: Path) -> None:
    checkout = tmp_path / 'repo'
    _dir(checkout / '.claude' / 'worktrees' / 'forge-aaaaaaaaaaaa', OLD)
    _dir(checkout / '.claude' / 'worktrees' / 'forge-bbbbbbbbbbbb', YOUNG)
    _dir(checkout / '.claude' / 'worktrees' / 'storage-retention', OLD)
    plan = workstation_plan([checkout], POLICY, now=NOW)
    assert _doomed(plan) == {'forge-aaaaaaaaaaaa': 'forge-tree-stale'}
    calls: list[list[str]] = []
    apply(plan, POLICY, usage=None, dry_run=False, say=lambda _: None, run=lambda argv, **_: calls.append(argv))
    assert not (checkout / '.claude' / 'worktrees' / 'forge-aaaaaaaaaaaa').exists()
    assert calls[-1][-2:] == ['worktree', 'prune'], 'git forgets the removed worktree'


def test_policy_is_data_and_an_unknown_key_is_refused() -> None:
    assert load_policy({'abandon': '5 d'}).abandon == 5 * 86400
    assert load_policy({'min_age': '90 min', 'log_max': '2 MiB'}) == Policy(min_age=5400.0, log_max=2 * 1024**2)
    with pytest.raises(ValueError, match=r'\[retention\] abandon = 5 is a bare number'):
        load_policy({'abandon': 5})
    with pytest.raises(ValueError, match=r'abandon_days = 5 is retired.*write abandon = "5 d"'):
        load_policy({'abandon_days': 5})  # FORMATS-MIGRATE-ONCE: the unit-suffixed key is never read
    assert load_policy({}) == Policy()
    with pytest.raises(ValueError, match='carry_keep'):
        load_policy({'carry_keep': 5})  # retired: the carry's own selection decides
    with pytest.raises(ValueError, match='every serve tick'):
        load_policy({'every' + '_hours': 24})  # retired: a budget read once a day is exceeded between reads


def test_serve_pass_runs_every_tick_and_prunes_only_after_a_deletion(home: Path, tmp_path: Path) -> None:
    calls: list[list[str]] = []
    kwargs = {
        'cluster': True, 'home': home, 'account': home / 'lab', 'lock': tmp_path / 'state' / 'forge-retention.lock',
        'table': {'uv_prune': False}, 'usage': lambda: None, 'live': lambda *_: ({'f1'}, []), 'say': lambda _: None,
        'run': lambda argv, **_: calls.append(argv),
        'planner': lambda _root, policy, **kw: cluster_plan(
            kw['home'], policy, root=kw['home'] / 'lab', now=kw['now'], live=kw['live'][0], repo='r', sources=SOURCES
        ),
    }  # fmt: skip
    (home / 'lab' / 'cache' / 'git' / 'o-r-00000000.git').mkdir(parents=True)
    assert serve_pass(Path(), now=NOW, **kwargs) is not None
    assert not (home / 'lab' / 'runs' / 'a1' / 'base').exists()
    assert calls, 'something went: git forgets it'
    calls.clear()
    _run(home, 'a6', 'e1', OLD)
    assert serve_pass(Path(), now=NOW + timedelta(minutes=1), **kwargs) is not None, 'the next tick: no interval'
    assert not (home / 'lab' / 'runs' / 'a6' / 'tree').exists()
    calls.clear()
    assert serve_pass(Path(), now=NOW + timedelta(minutes=2), **kwargs) is not None
    assert calls == [], 'nothing went: no prune runs'


def _no_run(*_: object, **__: object) -> None:
    return None


# ``squeue --me -h -t PENDING,RUNNING -o %Z``: a job-file job submits from its run dir under the tree
SQUEUE = '/shared/lab/runs/orphan/tree/.lab-hpc/sweep-20261015\n/shared/lab/runs/a3/tree\n/shared/home/u/scratch\n'


def test_slurm_workdirs_name_the_trees_jobs_occupy() -> None:
    assert parse_workdirs(SQUEUE) == [
        '/shared/lab/runs/orphan/tree/.lab-hpc/sweep-20261015',
        '/shared/lab/runs/a3/tree',
        '/shared/home/u/scratch',
    ]
    assert occupied_shas(parse_workdirs(SQUEUE)) == {'orphan', 'a3'}


def test_a_prep_job_in_its_part_directory_occupies_its_sha() -> None:
    """Measured 2026-12-01: every queued prep job worked in ``runs/<sha>/<part>/prep``, which counted as nothing."""
    workdirs = ['/shared/lab/runs/p1/cargo/prep', '/shared/lab/runs/p2/base/prep/', '/shared/lab/runs/p3']
    assert occupied_shas(workdirs) == {'p1', 'p2'}, 'PLANTED CONTROL: the bare runs/<sha> directory is no job dir'


def test_a_tree_a_slurm_job_runs_in_is_kept_under_every_rule(home: Path) -> None:
    occupied = occupied_shas(parse_workdirs(SQUEUE))
    plan = cluster_plan(
        home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, occupied=occupied
    )
    doomed = {d.path for d in plan.doomed}
    assert home / 'lab' / 'runs' / 'orphan' / 'tree' not in doomed, 'a job-file job runs in it'
    assert home / 'lab' / 'runs' / 'a1' / 'tree' in doomed, 'PLANTED CONTROL: an unrelated tree still goes'
    assert all(d.path.parent.name != 'a3' for d in plan.harder), 'quota pressure never takes an occupied tree'
    assert not any(d.rule == 'env-unreferenced' for d in plan.doomed), 'the job names no builds: unprovable'
    near = Usage(used=95 * 10**9, limit=100 * 10**9, files=None, files_limit=None)
    apply(plan, POLICY, usage=near, dry_run=False, say=lambda _: None, run=_no_run)
    assert (home / 'lab' / 'runs' / 'a3' / 'tree').exists()
    assert (home / 'lab' / 'runs' / 'orphan' / 'tree').exists()
    assert not (home / 'lab' / 'runs' / 'a4' / 'tree').exists(), 'PLANTED CONTROL: pressure still prunes the rest'


def test_an_unreadable_queue_still_reclaims_a_finished_runs_tree(home: Path) -> None:
    # measured 2026-11-30 on a verification account: 965,753 files under runs/, the dry run selected no tree --
    # an unreadable queue kept EVERY tree, though a recorded run's parts all ended and no job can work in its tree
    _run(home, 'live1', 'e1', OLD)  # recorded, yet named by a live run file: in flight
    plan = cluster_plan(home, POLICY, root=home / 'lab', now=NOW, live={'f1', 'live1'}, repo='r', sources=SOURCES,
                        occupied=None)  # fmt: skip
    trees = {d.path.parent.name for d in plan.doomed if d.rule == 'tree-not-in-flight'}
    assert trees == {'a1', 'a2', 'a3', 'a4', 'a5', 'b1'}, 'every finished, idle, not-live run'
    assert not trees & {'f1', 'g1', 'orphan', 'building', 'live1'}, 'unfinished or stateless trees stay unprovable'
    assert all(d.idle_hours is not None for d in plan.doomed if d.rule == 'tree-not-in-flight'), 're-read at removal'
    assert not any(d.rule.endswith('-unreferenced') for d in plan.doomed), 'builds stay unprovable'
    assert any('queue' in note and 'squeue' in note for note in plan.notes), 'the wall names its cause'


def test_a_readable_queue_says_nothing(home: Path) -> None:
    assert retentionqueue.UNREAD_QUEUE not in _plan(home).notes


def test_the_queue_read_fails_closed() -> None:
    def broken(*_: object, **__: object) -> object:
        raise FileNotFoundError(2, 'squeue')

    def answer(code: int, out: str) -> Callable[..., object]:
        return lambda *_, **__: subprocess.CompletedProcess([], code, out, '')

    assert retentionqueue.slurm_occupied(run=broken) is None, 'no squeue: unprovable'
    assert retentionqueue.slurm_occupied(run=answer(1, '')) is None, 'squeue failed: unprovable'
    assert retentionqueue.slurm_occupied(run=answer(0, SQUEUE)) == {'orphan', 'a3'}
    assert retentionqueue.slurm_occupied(run=answer(0, '')) == set(), 'an empty queue occupies nothing'


TAG: Final = '20261015-055638-r0'


def _superseded(home: Path, sha: str, env: str, when: datetime, *, streams: datetime, many: bool = False) -> Path:
    """The shape 9 run states in 10 had on the served accounts: no record, a round tag, nobody gathering it.

    *many*: the round streamed in the retired shape, a directory of one file per item (and its id list).
    """
    builds = {'env': env, 'native': 'n4'}
    state = {'sha': sha, 'repo': 'r', 'builds': builds, 'current': {'tag': TAG, 'job_id': '7'}}
    path = home / 'lab' / 'runs' / sha / 'base' / 'state.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding='utf-8')
    _touch(path, when)
    tree = _dir(home / 'lab' / 'runs' / sha / 'tree', when)
    _touch(tree / '.lab-ci' / 'env.sh', when)
    # A stream's content is written BEFORE its stamp: a write after the stamp moves the mtime to the wall clock.
    if many:
        for i in range(3):
            _written(tree / '.lab-ci' / TAG / f'{i}.jsonl', f'{{"n": {i}}}\n', streams)
            _touch(tree / '.lab-ci' / TAG / f'{i}.ids.json', streams)
        _dir(tree / '.lab-ci' / TAG, streams)
    else:
        lines = ''.join(f'{{"item": {i}, "n": {i}}}\n' for i in range(3))
        _written(tree / '.lab-ci' / f'{TAG}.jsonl', lines, streams)
    for made in (tree / '.lab-ci', tree):
        os.utime(made, (when.timestamp(), when.timestamp()))
    return tree


#: What retention keeps of the three-item round either shape streamed: the one file the reader takes.
_KEPT: Final = f'{{"round": "{TAG}"}}\n' + ''.join(f'{{"item": {i}, "n": {i}}}\n' for i in range(3))


@pytest.mark.parametrize('many', [False, True], ids=['one-file', 'many-file-in-flight'])
def test_a_superseded_run_is_not_in_flight_and_its_streams_outlive_its_tree(home: Path, *, many: bool) -> None:
    """No record is not in flight: a superseded run is never gathered. Its tree goes, its streams and state stay."""
    stale = NOW - timedelta(days=3)
    tree = _superseded(home, 's1', 'e7', stale, streams=stale, many=many)
    _dir(home / 'lab' / 'envs' / 'e7', stale)
    plan = _plan(home)
    assert 's1' not in in_flight(home / 'lab', POLICY, now=NOW, live={'f1'}, occupied=())
    doomed = {d.path: d for d in plan.doomed}
    assert doomed[tree].rule == 'tree-not-in-flight'
    assert doomed[home / 'lab' / 'envs' / 'e7'].rule == 'env-unreferenced', 'envs follow the trees'
    assert home / 'lab' / 'runs' / 's1' not in doomed, 'its state is a carry source, kept until abandon'
    apply(plan, POLICY, usage=None, dry_run=False, say=lambda _: None, run=_no_run)
    assert not tree.exists()
    run = home / 'lab' / 'runs' / 's1'
    assert sorted(p.name for p in run.iterdir()) == ['base', 'streams.jsonl'], 'ONE file per kept run'
    assert (run / 'streams.jsonl').read_text(encoding='utf-8') == _KEPT


def test_a_slow_round_beside_its_repeat_is_kept_in_the_same_file(home: Path) -> None:
    """A round whose slow shards run on (``lagging``) holds outcomes no other place does: both rounds are kept."""
    stale = NOW - timedelta(days=3)
    tree = _superseded(home, 's1', 'e7', stale, streams=stale)
    state = next((home / 'lab' / 'runs' / 's1').rglob('state.json'))
    held = json.loads(state.read_text(encoding='utf-8')) | {'lagging': [{'tag': 'slow'}]}
    state.write_text(json.dumps(held), encoding='utf-8')
    slow = tree / '.lab-ci' / 'slow.jsonl'
    slow.write_text('{"item": 0, "n": 7}\n', encoding='utf-8')
    for path in (state, slow, slow.parent, tree):  # a file added to a directory makes the directory young
        os.utime(path, (stale.timestamp(), stale.timestamp()))
    apply(_plan(home), POLICY, usage=None, dry_run=False, say=lambda _: None, run=_no_run)
    kept = (home / 'lab' / 'runs' / 's1' / 'streams.jsonl').read_text(encoding='utf-8')
    assert kept == '{"round": "slow"}\n{"item": 0, "n": 7}\n' + _KEPT


def test_a_run_kept_in_the_many_file_shape_is_upgraded_to_one_file(home: Path) -> None:
    """``runs/<sha>/streams/<tag>.txt`` is read by the carry while the run is unrecorded: upgraded, not refused."""
    stale = NOW - timedelta(days=3)
    tree = _superseded(home, 's1', 'e7', stale, streams=stale)
    shutil.rmtree(tree)
    old = home / 'lab' / 'runs' / 's1' / 'streams'
    old.mkdir()
    (old / f'{TAG}.txt').write_text(''.join(f'@@@ {i}.jsonl\n{{"n": {i}}}\n' for i in range(3)), encoding='utf-8')
    (old / '20261014-000000-r0.txt').write_text('@@@ 0.jsonl\n{"n": 9}\n', encoding='utf-8')  # an earlier round
    before = sum(1 for p in (home / 'lab' / 'runs' / 's1').rglob('*') if p.is_file())
    apply(_plan(home), POLICY, usage=None, dry_run=False, say=lambda _: None, run=_no_run)
    run = home / 'lab' / 'runs' / 's1'
    assert sorted(p.name for p in run.iterdir()) == ['base', 'streams.jsonl'], 'the old directory is gone'
    assert (run / 'streams.jsonl').read_text(encoding='utf-8') == _KEPT
    after = sum(1 for p in run.rglob('*') if p.is_file())
    assert (before, after) == (3, 2), 'PLANTED CONTROL: the state and one stream file, where three were'


def test_a_round_that_ended_within_min_age_is_still_in_flight(home: Path) -> None:
    """PLANTED CONTROL: the state is days old but a stream was written an hour ago -- the gather is due."""
    _superseded(home, 's2', 'e7', NOW - timedelta(days=3), streams=YOUNG)
    assert 's2' in in_flight(home / 'lab', POLICY, now=NOW, live=(), occupied=())


def test_a_job_file_job_names_the_env_its_env_sh_sources(home: Path) -> None:
    """A tree no run state names (a job-file job) is read through ``.lab-ci/env.sh``, not taken as unprovable."""
    tree = _dir(home / 'lab' / 'runs' / 'j1' / 'tree', OLD)
    _written(
        tree / '.lab-ci' / 'env.sh',
        'export VIRTUAL_ENV="/h/lab/envs/e3" PATH="/h/lab/envs/e3/bin:$PATH"\n'
        'export PYTHONPATH="/h/ci/trees/j1/src:/h/ci/native/n0:/h/ci/bin${PYTHONPATH:+:$PYTHONPATH}"\n',
        OLD,
    )
    plan = cluster_plan(
        home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, occupied={'j1'}
    )
    doomed = _doomed(plan)
    assert 'e3' not in doomed, 'the job sources it'
    assert 'n0' not in doomed, 'and its native build'
    assert doomed['n1'] == 'native-unreferenced', 'PLANTED CONTROL: the env rules still decide the rest'


def test_an_old_recorded_run_naming_no_builds_is_no_reference(home: Path) -> None:
    """Measured: a repo's newest recorded run predated ``builds`` -- not in flight, it references nothing."""
    state = home / 'lab' / 'runs' / 'b1' / 'base' / 'state.json'
    state.write_text(json.dumps({'sha': 'b1', 'repo': 'other', 'record': {}}), encoding='utf-8')
    _touch(state, OLD)
    doomed = _doomed(_plan(home, CURRENT[:1]))
    assert doomed['e2'] == 'env-unreferenced', 'only the old run named it, by no key'
    assert 'e1' not in doomed, 'PLANTED CONTROL: the current build still keeps its env'


def test_collect_keeps_its_newest_key_files_within_budget_and_nothing_else(home: Path) -> None:
    """``collect/`` is a cache: its newest ``collect_files`` key files stay, a young one always, the rest go."""
    store = home / 'lab' / 'cache' / 'collect'
    for i in range(4):
        _touch(store / f'k{i}.json', OLD + timedelta(hours=i))
    _dir(store / 'perfile', OLD)  # the retired one-file-per-test layout: a directory is never a key
    _touch(store / 'k9.json.123.tmp', OLD)  # a writer that died before its replace
    _touch(store / 'k8.json', YOUNG)  # being written: within min_age, kept beyond the budget
    plan = cluster_plan(
        home,
        Policy(collect_files=2, uv_prune=False),
        root=home / 'lab',
        now=NOW,
        live={'f1'},
        repo='r',
        sources=SOURCES,
    )
    doomed = {d.path.name: d.rule for d in plan.doomed if d.path.parent == store}
    over = 'collect-over-budget'
    assert doomed == {'k0.json': over, 'k1.json': over, 'k2.json': over, 'perfile': over, 'k9.json.123.tmp': over}


def test_an_artifact_goes_once_no_job_runs_it_and_it_is_not_the_newest(home: Path) -> None:
    """Phase 5: retention by liveness. A job submits from ``ci/jobs/<sha>/<run>``; its artifact stays."""
    store = home / 'lab' / 'artifacts'
    for n, sha in enumerate(['c1', 'c2', 'c3', 'c4']):
        _touch(store / f'{sha}.tar.gz', OLD + timedelta(hours=n))
    _touch(store / 'c5.tar.gz.part', YOUNG)  # being built
    occupied = occupied_shas(['/shared/lab/jobs/c2/sweep-20261018-0'])
    assert occupied == {'c2'}
    plan = cluster_plan(
        home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, occupied=occupied
    )
    gone = {d.path.name for d in plan.doomed if d.rule == 'artifact-not-live'}
    assert gone == {'c1.tar.gz', 'c3.tar.gz'}, 'c2 is run by a job, c4 is the newest done, c5 is being built'


def test_an_unreadable_queue_deletes_no_artifact(home: Path) -> None:
    for n, sha in enumerate(['c1', 'c2']):
        _touch(home / 'lab' / 'artifacts' / f'{sha}.tar.gz', OLD + timedelta(hours=n))
    plan = cluster_plan(home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, occupied=None)
    assert not any(d.rule == 'artifact-not-live' for d in plan.doomed)
    plan = cluster_plan(
        home, POLICY, root=home / 'lab', now=NOW, live={'f1'}, repo='r', sources=SOURCES, occupied=set()
    )
    assert {d.path.name for d in plan.doomed if d.rule == 'artifact-not-live'} == {'c1.tar.gz'}, 'PLANTED CONTROL'


def test_what_an_apply_frees_is_named_freed_and_the_generic_name_is_gone() -> None:
    """Plan A1.8: ``Outcome`` is the task-result word ``lab_commons.outcomes`` owns; retention's result is ``Freed``."""
    assert 'Freed' in retention.__all__
    with pytest.raises(AttributeError):
        _ = importlib.import_module(retention.__name__).Outcome


def test_a_tree_touched_between_plan_and_remove_is_kept_and_an_idle_one_goes(home: Path) -> None:
    """PLANTED CONTROL for the plan/remove race: a1 turns active after planning (a build's ``touch .lab-ci``)."""
    plan = _plan(home)
    assert _doomed(plan)['a1'] == _doomed(plan)['a2'] == 'tree-not-in-flight'
    (home / 'lab' / 'runs' / 'a1' / 'tree' / '.lab-ci').mkdir()  # touched NOW, after the plan doomed it
    lines: list[str] = []
    apply(plan, POLICY, usage=None, dry_run=False, say=lines.append, run=_no_run)
    assert (home / 'lab' / 'runs' / 'a1' / 'tree').is_dir()
    assert not (home / 'lab' / 'runs' / 'a2' / 'tree').exists()
    kept = [json.loads(line) for line in lines if 'kept' in json.loads(line)]
    assert kept == [{'event': retention.EVENT, 'path': str(home / 'lab' / 'runs' / 'a1' / 'tree'),
                     'rule': 'tree-not-in-flight', 'kept': 'became active'}]  # fmt: skip


def _failed_run(home: Path, sha: str, when: datetime) -> None:
    """A recorded run of this repo whose one cell was REJECTED: a FAIL, whose tree is kept for diagnosis."""
    _run(home, sha, 'e1', when)
    path = home / 'lab' / 'runs' / sha / 'base' / 'state.json'
    state = json.loads(path.read_text(encoding='utf-8'))
    rejected = Cell(Status.REJECTED, reason=Reason('assertion', 'expected 1, got 2')).to_plain()
    state['record'] = {'cells': {'tests/test_a.py::t': rejected}}
    path.write_text(json.dumps(state), encoding='utf-8')
    _touch(path, when)


def test_a_failed_runs_tree_and_state_stay_for_the_ruled_window_then_go(tmp_path: Path) -> None:
    """A passed run's tree goes once its part finished; a FAILED one's stays ``failed_keep`` (3 days) to diagnose."""
    _failed_run(tmp_path, 'bad', NOW - timedelta(days=2))
    _run(tmp_path, 'good', 'e1', NOW - timedelta(days=10))
    _failed_run(tmp_path, 'stale', NOW - timedelta(days=4))
    plan = cluster_plan(tmp_path, Policy(), root=tmp_path / 'lab', now=NOW, live=(), repo='r', sources=())
    gone = {d.path.relative_to(tmp_path / 'lab').as_posix(): d.rule for d in plan.doomed}
    assert 'runs/bad/tree' not in gone, 'a failed tree is kept within the window'
    assert 'runs/bad/base' not in gone, 'its record too: it is what says the tree failed'
    assert gone['runs/good/tree'] == 'tree-not-in-flight', 'PLANTED CONTROL: a passed, finished tree goes'
    assert gone['runs/stale/tree'] == 'tree-not-in-flight', 'past the window a failed tree goes too'
    assert Policy().failed_keep == 3 * 86400.0


def test_a_files_refusal_names_who_holds_the_accounts_files(tmp_path: Path) -> None:
    """v1 #1 61252: ``lacking files`` alone left the reader guessing: the holders are counted, largest first."""
    root = tmp_path / 'lab'
    for sha, count in (('a' * 40, 3), ('b' * 40, 1)):
        for i in range(count):
            _touch(root / 'runs' / sha / 'tree' / f'f{i}', OLD)
    for i in range(5):
        _touch(root / 'envs' / 'k1' / f'f{i}', OLD)
    os.utime(root / 'envs' / 'k1', (OLD.timestamp(), OLD.timestamp()))
    said = retentionheld.files_held(root, account='ezxmw9', now=NOW)
    door = retentionheld.door('ezxmw9')
    assert said.startswith(f'{door}; held by envs/k1 6 files (touched 10 d ago), runs/aaaaaaaaaaaa 5 files'), said
    empty = retentionheld.files_held(tmp_path / 'none', account='u', now=NOW)
    assert empty.startswith(retentionheld.door('u')), empty
    assert empty.endswith('; held by nothing under the account root (--census names what is outside it)'), empty


def test_a_files_refusal_names_its_door_the_accounts_own_retention() -> None:
    """v1 2026-12-07: a 6 h ``lacking files`` wait named its holder but no door; it names the reclaim verb."""
    door = retentionheld.door('ezxmw9')
    assert 'python -m dev_lab.dev.hpcaccount retention --account ezxmw9' in door, door
    assert '--apply' in door, 'the deletion after the dry run'
    assert '--census' in door, 'the census of the home, for what lies outside the account root'


def test_the_uv_cache_is_pruned_every_pass_and_cleaned_once_its_age_passed(home: Path, monkeypatch) -> None:
    """Measured 2026-12-01: ``cache/uv`` held 308,499 of an account's 310,945 cache files; prune never shrank it.

    Each pass bounds it under ``<cache>.lock`` held exclusive WITHOUT WAITING, so a build holding it shared skips the
    pass; once the last whole clean (``cache/uv.cleaned``) is older than ``uv_cache_age`` the cache is cleaned whole.
    """
    monkeypatch.setattr(_retention_home.shutil, 'which', lambda name: f'/bin/{name}')
    cache = home / 'lab' / 'cache' / 'uv'
    cache.mkdir(parents=True)
    policy = Policy(log_max=1024**2)

    def bound() -> str:
        common = {'root': home / 'lab', 'now': NOW, 'live': {'f1'}, 'repo': 'r', 'sources': SOURCES}
        assert cluster_plan(home, policy, **common).every == (), 'a job is queued or running: the cache is left'
        plan = cluster_plan(home, policy, **common, idle=True)
        [(shell, flag, script)] = plan.every
        # the tick's UV_CACHE_DIR is this same cache, so a bare `uv cache prune` is an UNLOCKED prune of it: one can
        # remove a live native build's metadata_directory under <cache>/builds-v0 (the 2026-12-22 maturin failure)
        assert not [c for c in plan.commands if 'cache' in c], 'the locked bound is the one uv command of an account'
        assert (shell, flag) == ('sh', '-c')
        assert f'exec 6> {shlex.quote(f"{cache}.lock")}; flock -xn 6 || ' in script, 'exclusive, non-waiting'
        return script

    clean = shlex.join(['/bin/uv', 'cache', 'clean', '--cache-dir', str(cache)])
    assert f'{clean} && touch {shlex.quote(str(cache.parent / "uv.cleaned"))}' in bound(), 'never cleaned'
    _touch(cache.parent / 'uv.cleaned', NOW - timedelta(days=1))
    assert 'cache prune' in bound(), 'cleaned a day ago: pruned only'
    assert 'cache clean' not in bound()
    _touch(cache.parent / 'uv.cleaned', NOW - timedelta(days=4))
    assert 'cache clean' in bound(), 'past uv_cache_age: cleaned again'
    ran: list[list[str]] = []
    plan = Plan((), commands=(('git', 'worktree', 'prune'),), every=(('sh', '-c', 'bound'),))
    apply(plan, policy, usage=None, dry_run=False, say=lambda _: None, run=lambda argv, **_: ran.append(argv))
    assert ran == [['sh', '-c', 'bound']], 'nothing went: no git prune, yet the bound runs'

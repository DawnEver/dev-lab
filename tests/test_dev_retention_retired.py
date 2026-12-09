"""A retired or undeclared repo leaves nothing behind: its runs, envs and clone go, cited or not; in flight wins."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_lab.dev import oldcopies
from dev_lab.dev.retentionplan import Policy, cluster_plan

NOW = datetime(2026, 10, 13, 12, tzinfo=UTC)
OLD = NOW - timedelta(days=2)
NEW = 'https://f/o/new.git'
GONE = 'https://f/o/gone.git'
FAMILY = {
    'new': {'remote': NEW, 'branch': 'main'},
    'gone': {'remote': GONE, 'branch': 'main', 'retired': '2026-11-26'},
}


def _at(path: Path, when: datetime) -> Path:
    os.utime(path, (when.timestamp(), when.timestamp()))
    return path


def _run(home: Path, sha: str, repo: str | None, env: str, *, record: bool = True) -> None:
    run = home / 'lab' / 'runs' / sha
    (run / 'base').mkdir(parents=True)
    state = {'sha': sha, 'builds': {'env': env, 'native': 'n'}, **({'repo': repo} if repo else {})}
    state |= {'record': {}} if record else {}
    (run / 'base' / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    _at(run / 'base' / 'state.json', OLD)
    (run / 'tree').mkdir()
    _at(run / 'tree', OLD)
    (home / 'lab' / 'envs' / env).mkdir(parents=True, exist_ok=True)
    _at(home / 'lab' / 'envs' / env, OLD)


#: The current repo's current build (``retention.current_builds``): its next tick builds ``ek``.
CURRENT = (('repo new', {'env': 'ek', 'native': 'n'}),)


def _rules(
    home: Path,
    family: dict[str, dict[str, str]] | None,
    *,
    stale_run_files: tuple[Path, ...] = (),
    **kw: frozenset[str],
) -> dict[str, str]:
    plan = cluster_plan(home, Policy(uv_prune=False), root=home / 'lab', now=NOW, repo=NEW, sources={'k1'},
                        family=family, current_builds=CURRENT, stale_run_files=stale_run_files,
                        **{'live': (), 'occupied': frozenset(), **kw})  # fmt: skip
    return {d.path.relative_to(home / 'lab').as_posix(): d.rule for d in plan.doomed if not d.if_empty}


def test_a_retired_repos_runs_and_envs_go_cited_or_not(tmp_path: Path) -> None:
    _run(tmp_path, 'g1', GONE, 'eg')  # a recorded run: its verdict cites it, still garbage
    _run(tmp_path, 'k1', NEW, 'ek')  # PLANTED CONTROL: the current repo's run and its current env stay
    rules = _rules(tmp_path, FAMILY)
    assert rules['runs/g1'] == 'run-repo-retired'
    assert rules['envs/eg'] == 'env-unreferenced', "a retired repo's run keeps no env"
    assert not any(path.startswith(('runs/k1/base', 'envs/ek')) for path in rules)


def test_an_undeclared_repos_runs_go_too(tmp_path: Path) -> None:
    _run(tmp_path, 'u1', 'https://f/o/never.git', 'eu')
    assert _rules(tmp_path, FAMILY)['runs/u1'] == 'run-repo-retired'


def test_in_flight_wins_over_a_retired_repo(tmp_path: Path) -> None:
    _run(tmp_path, 'g1', GONE, 'eg', record=False)
    rules = _rules(tmp_path, FAMILY, occupied=frozenset({'g1'}))
    assert not any(path.startswith('runs/g1') for path in rules)
    assert 'envs/eg' not in rules, 'its in-flight run still names the env'


def test_no_family_table_decides_nothing_and_says_so(tmp_path: Path) -> None:
    _run(tmp_path, 'g1', GONE, 'eg')
    assert 'runs/g1' not in _rules(tmp_path, None)
    plan = cluster_plan(tmp_path, Policy(uv_prune=False), root=tmp_path / 'lab', now=NOW, live=(), repo=NEW,
                        sources=(), occupied=frozenset(), family=None)  # fmt: skip
    assert any('run-repo-retired decided nothing' in note for note in plan.notes)


def test_a_retired_or_undeclared_clone_goes_unless_referenced(tmp_path: Path) -> None:
    for name in ('new', 'gone', 'stray', 'dev-lab'):
        (tmp_path / 'lab' / 'repos' / name).mkdir(parents=True)
    family = {**FAMILY, 'dev-lab': {'remote': 'https://g/d/dev-lab.git', 'branch': 'main'}}
    doomed, kept = oldcopies.plan(
        tmp_path, tmp_path / 'lab', cwd=tmp_path / 'lab' / 'repos' / 'dev-lab', crontab=lambda: '',
        holders=lambda _p: (), family=family,
    )  # fmt: skip
    gone = {d.path.name: d.rule for d in doomed}
    assert gone == {'gone': 'repo-retired', 'stray': 'repo-retired'}
    assert kept == []


def test_a_stale_run_file_goes_and_no_longer_holds_its_retired_run(tmp_path: Path) -> None:
    _run(tmp_path, 'r1', GONE, 'e9')
    stale = tmp_path / 'lab' / 'forge-runs' / 'x-r1-base-full.json'
    stale.parent.mkdir(parents=True)
    stale.write_text('{}', encoding='utf-8')
    rules = _rules(tmp_path, FAMILY, stale_run_files=(stale,))
    assert rules['forge-runs/x-r1-base-full.json'] == 'run-file-stale'
    assert rules['runs/r1'] == 'run-repo-retired'

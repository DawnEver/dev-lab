"""The machine's reclaim pass: merged lanes lose their environments, and it stops once the disk is comfortable.

Unlanded or live lanes keep their environments, and the pass says one census line.

Planted on a real repository: a merged clean lane, a lane with an unlanded commit, a merged lane with an edit, and a
merged lane a live session holds; the free-space reading is injected so the floor is a test parameter.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import machinereclaim
from dev_lab.dev.famtests.visibility import plant_checkout

_GIT = shutil.which('git') or 'git'
_GIB = 2**30


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout


def _env(tree: Path) -> Path:
    env = tree / '.venvs' / 'dev-lab-20261201T000000Z'
    (env / 'Scripts').mkdir(parents=True)
    (env / 'Scripts' / 'python.exe').write_bytes(b'x')
    return env


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    work = plant_checkout(tmp_path, trunk='main').work
    (work / '.gitignore').write_text('.claude/\n.venvs/\n.venv/\noutput/\n', encoding='utf-8')
    with (work / 'pyproject.toml').open('a', encoding='utf-8') as handle:
        handle.write("\n[tool.dev_lab.branchset]\ntrunk = 'main'\nsessions = []\n")
    _git(work, 'add', '.')
    _git(work, 'commit', '-q', '-m', 'plant')
    _git(work, 'push', '-q', 'origin', 'main')
    home = work / '.claude' / 'worktrees'
    for name in ('merged', 'unlanded', 'edited', 'live'):
        _git(work, 'worktree', 'add', '-q', '-b', name, str(home / name), 'origin/main')
        _env(home / name)
    (home / 'unlanded' / 'new.txt').write_text('work\n', encoding='utf-8')
    _git(home / 'unlanded', 'add', 'new.txt')
    _git(home / 'unlanded', 'commit', '-q', '-m', 'unlanded')
    (home / 'edited' / '.gitignore').write_text('changed\n', encoding='utf-8')
    return work


def test_merged_clean_lanes_lose_their_environments_and_nothing_else_does(repo: Path) -> None:
    home = repo / '.claude' / 'worktrees'
    said = machinereclaim.lane_envs(repo, occupied=lambda path: path.name == 'live', quiet_s=0.0)
    assert not (home / 'merged' / '.venvs').exists() or not any((home / 'merged' / '.venvs').iterdir()), said
    for kept in ('unlanded', 'edited', 'live'):
        assert any((home / kept / '.venvs').iterdir()), kept
    assert (home / 'merged' / '.git').exists(), 'the lane itself stays; only its environments go'
    text = '\n'.join(said)
    for why in ('unmerged', 'uncommitted', 'live'):
        assert why in text, text


def test_the_pass_stops_once_the_volume_is_comfortably_above_the_floor(repo: Path) -> None:
    calls: list[str] = []

    def phase(name: str) -> machinereclaim.Phase:
        def run(_root: Path, _budget: machinereclaim.Budget) -> tuple[str, ...]:
            calls.append(name)
            return ()

        return run

    frees = iter([10 * _GIB, 80 * _GIB, 80 * _GIB, 80 * _GIB])
    census = machinereclaim.reclaim_pass(
        {'one': repo}, floor_bytes=50 * _GIB, margin_bytes=20 * _GIB, budget_s=60.0,
        free=lambda _path: next(frees), phases=(('lanes', phase('lanes')), ('trees', phase('trees'))),
    )  # fmt: skip
    assert calls == ['lanes'], 'the trees phase is skipped once 80 GiB >= 50 + 20 GiB'
    assert census.startswith('reclaim: freed 70.0 GiB'), census
    assert 'comfortable' in census, census


def test_a_comfortable_volume_runs_nothing_and_says_so(repo: Path) -> None:
    census = machinereclaim.reclaim_pass(
        {'one': repo}, floor_bytes=50 * _GIB, margin_bytes=20 * _GIB, budget_s=60.0,
        free=lambda _path: 100 * _GIB, phases=(('lanes', lambda *_: pytest.fail('ran')),),
    )  # fmt: skip
    assert 'freed 0.0 GiB' in census, census
    assert 'comfortable' in census, census


def test_the_budget_stops_the_pass_and_the_census_says_why(repo: Path) -> None:
    calls: list[str] = []

    def slow(root: Path, budget: machinereclaim.Budget) -> tuple[str, ...]:
        calls.append(root.name)
        budget.deadline = 0.0  # the clock ran out inside this phase
        return ('kept     x  (live)',)

    census = machinereclaim.reclaim_pass(
        {'a': repo, 'b': repo}, floor_bytes=50 * _GIB, margin_bytes=20 * _GIB, budget_s=60.0,
        free=lambda _path: 10 * _GIB, phases=(('lanes', slow), ('trees', slow)),
    )  # fmt: skip
    assert len(calls) == 1, calls
    assert 'stopped: budget' in census, census
    assert 'held 1' in census, census


def test_a_missing_repo_is_skipped_and_named(tmp_path: Path) -> None:
    census = machinereclaim.reclaim_pass(
        {'gone': tmp_path / 'absent'}, floor_bytes=50 * _GIB, margin_bytes=20 * _GIB, budget_s=60.0,
        free=lambda _path: 10 * _GIB, phases=(),
    )  # fmt: skip
    assert 'gone' in census, census

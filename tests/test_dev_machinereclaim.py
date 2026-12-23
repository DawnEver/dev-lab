"""The machine's reclaim pass: merged lanes lose their environments, and it stops once the disk is comfortable.

Unlanded or live lanes keep their environments, and the pass says one census line.

Planted on a real repository: a merged clean lane, a lane with an unlanded commit, a merged lane with an edit, and a
merged lane a live session holds; the free-space reading is injected so the floor is a test parameter.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev import machinereclaim
from dev_lab.dev.famtests.visibility import plant_checkout
from dev_lab.dev.reclaimmemo import Memo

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
        def run(_root: Path, _budget: machinereclaim.Pass) -> tuple[str, ...]:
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

    def slow(root: Path, budget: machinereclaim.Pass) -> tuple[str, ...]:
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


def test_an_unchanged_kept_lane_is_not_judged_again(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    memo = Memo()
    first = machinereclaim.lane_envs(repo, occupied=lambda path: path.name == 'live', quiet_s=0.0, memo=memo)
    assert any('uncommitted' in line for line in first), first

    real = machinereclaim.unlanded_work

    def judged(tree: Path, *args: tuple[str, ...]) -> str:
        if tree.name == 'edited':  # the KEPT lane; a removable one (live here) is never remembered
            pytest.fail('a remembered lane was judged again')
        return real(tree, *args)

    monkeypatch.setattr(machinereclaim, 'unlanded_work', judged)
    again = machinereclaim.lane_envs(repo, occupied=lambda path: path.name == 'live', quiet_s=0.0, memo=memo)
    assert any('uncommitted' in line for line in again), again


def test_a_lane_env_is_moved_aside_at_once_and_drained_with_the_time_left(repo: Path) -> None:
    home = repo / '.claude' / 'worktrees'
    said = machinereclaim.lane_envs(repo, occupied=lambda _path: False, quiet_s=0.0, remove=False)
    aside = home / 'merged' / '.venvs' / 'dev-lab-20261201T000000Z.reclaiming'
    assert aside.is_dir(), said
    drained = machinereclaim.drain(repo, machinereclaim.Pass(deadline=float('inf')))
    assert not aside.exists(), drained
    assert any(line.startswith('reclaimed') for line in drained), drained


def test_a_pass_resumes_at_the_repository_its_budget_stopped_in(repo: Path) -> None:
    calls: list[str] = []
    stopped: list[str] = []

    def slow(root: Path, budget: machinereclaim.Pass) -> tuple[str, ...]:
        calls.append(str(root))
        budget.deadline = 0.0
        return ()

    machinereclaim.reclaim_pass(
        {'a': repo / 'a', 'b': repo}, floor_bytes=50 * _GIB, margin_bytes=20 * _GIB, budget_s=60.0,
        free=lambda _path: 10 * _GIB, phases=(('lanes', slow),), start='b', on_stop=stopped.append,
    )  # fmt: skip
    assert calls == [str(repo)], 'the pass starts at the repository the last one stopped in'
    assert stopped == ['b'], 'the repository not finished is where the next pass starts'


def test_a_pass_runs_below_normal_priority() -> None:
    probe = (
        'import sys, os, ctypes\n'
        'from dev_lab.dev.machinereclaim import lower_priority\n'
        'if sys.platform != "win32":\n'
        '    print(os.getpriority(os.PRIO_PROCESS, 0))\n'
        'lower_priority()\n'
        'if sys.platform == "win32":\n'
        '    k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p\n'
        '    print(k.GetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess())))\n'
        'else:\n'
        '    print(os.getpriority(os.PRIO_PROCESS, 0))\n'
    )
    out = subprocess.run(
        [sys.executable, '-c', probe], check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout
    if sys.platform == 'win32':
        assert int(out) == 0x4000, out
        return
    # Relative to what it inherited: the producer running this suite is already below normal (measured at
    # bc9444d283a1 on macOS, where an absolute 10 failed), and the kernel caps niceness at 19 (Linux) or 20 (macOS).
    before, after = map(int, out.split())
    assert after >= min(before + 10, 19), out


def test_a_posix_pass_lowers_its_niceness_by_setpriority(monkeypatch: pytest.MonkeyPatch) -> None:
    """Measured on macOS (promote run 48543095824): after ``os.nice`` the child still reported niceness 0.

    ``setpriority(PRIO_PROCESS, 0, current + 10)`` is the portable call; faked here so every OS runs the POSIX arm.
    """
    set_to: list[tuple[int, int, int]] = []
    monkeypatch.setattr(machinereclaim.sys, 'platform', 'darwin')
    monkeypatch.setattr(machinereclaim.os, 'PRIO_PROCESS', 0, raising=False)
    monkeypatch.setattr(machinereclaim.os, 'getpriority', lambda *_a: 3, raising=False)
    monkeypatch.setattr(machinereclaim.os, 'setpriority', lambda *a: set_to.append(a), raising=False)
    monkeypatch.setattr(
        machinereclaim.os, 'nice', lambda _n: pytest.fail('os.nice is not the lowering call'), raising=False
    )
    machinereclaim.lower_priority()
    assert set_to == [(0, 0, 13)], set_to


def test_an_unchanged_unlanded_tree_is_not_judged_landed_again(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dev_lab.dev import reclaim  # noqa: PLC0415

    memo = Memo()
    holders = ('origin/main',)
    first = reclaim.reclaim(repo, holders, occupied=lambda _p: False, apply=False, quiet_s=0.0, runtimes={}, memo=memo)
    assert first is not None
    assert any('unlanded' in line and 'not landed' in line for line in first), first

    real = reclaim._landed

    def judged(tree: Path, *args: object) -> bool:
        if tree.name == 'unlanded':  # the KEPT tree; a removable one (merged, live) is never remembered
            pytest.fail('a remembered tree was judged again')
        return real(tree, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(reclaim, '_landed', judged)
    again = reclaim.reclaim(repo, holders, occupied=lambda _p: False, apply=False, quiet_s=0.0, runtimes={}, memo=memo)
    assert again is not None
    assert any('unlanded' in line and 'not landed' in line for line in again), again


def test_the_pass_keeps_its_state_in_a_declared_cache_and_logs_under_output_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lock, stamp, cursor and memo live in output/cache/machinereclaim/, a directory dev-lab's layout declares.

    Written straight under output/ they were undeclared files, so DECLARED-LAYOUT refused every verify in the
    checkout the pass belongs to, and the next pass wrote them again.
    """
    import tomllib  # noqa: PLC0415

    monkeypatch.setattr(machinereclaim.home, 'repos', lambda: {'dev-lab': tmp_path})
    assert machinereclaim._state_dir() == tmp_path / 'output' / 'cache' / 'machinereclaim'
    assert machinereclaim._log_root() == tmp_path / 'output' / 'logs'
    layout = tomllib.loads((Path(__file__).parents[1] / 'layout.toml').read_text(encoding='utf-8'))['layout']
    allowed = layout['output/cache/machinereclaim']
    names = (machinereclaim._LOCK, machinereclaim._STAMP, machinereclaim._CURSOR, machinereclaim._MEMO)
    assert all(Path(name).suffix in allowed for name in names), (allowed, names)


def test_a_merged_lane_whose_environment_an_overlay_borrows_keeps_it_and_its_pointer(repo: Path) -> None:
    """Incident 2026-12-16: a merged idle donor lost its env; every overlay borrowing it lost its packages mid-run."""
    home = repo / '.claude' / 'worktrees'
    lent = home / 'merged' / '.venvs' / 'dev-lab-20261201T000000Z'
    overlay = home / 'live' / '.venvs' / 'dev-lab-20261202T000000Z'
    overlay.mkdir(parents=True)
    (overlay / 'borrowed-env.txt').write_text(str(lent.resolve()), encoding='utf-8')
    said = machinereclaim.lane_envs(repo, occupied=lambda path: path.name == 'live', quiet_s=0.0)
    assert lent.is_dir(), said
    assert any(str(home / 'merged') in line and 'lends' in line for line in said), said

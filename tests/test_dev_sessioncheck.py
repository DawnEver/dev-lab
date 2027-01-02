"""MAIN-CHECKOUT-ON-INTEGRATION (user ruling 2026-11-30) and the session's leftover lanes, said with their doors.

The main checkout of a family repo stays on its declared integration branch; lanes are worktrees. A session start
in a repo whose main checkout is detached or on another branch is told so, naming the worktree that holds the
integration branch when one does. At every stop, a lane the session touched that holds uncommitted or unpushed work
is reported.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from io import StringIO
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import machinehooks, reap, sessioncheck, sessionlanes

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_GIT = shutil.which('git') or 'git'


@pytest.fixture(autouse=True)
def reaped(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Whether each run of the machine checks let the reaper stop anything: this suite never reaps the real machine."""
    asked: list[bool] = []

    def lines(_cwd: Path, *, apply: bool) -> Iterator[str]:
        asked.append(apply)
        return iter(['reap: said'])

    monkeypatch.setattr(reap, 'lines', lines)
    return asked


_DECLARED = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
        check=True, capture_output=True, text=True, encoding='utf-8',
    ).stdout.strip()  # fmt: skip


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'integrate/main')
    (root / 'pyproject.toml').write_text(_DECLARED, encoding='utf-8')
    _git(root, 'add', 'pyproject.toml')
    _git(root, 'commit', '-q', '-m', 'c')
    _git(root, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    return root


def test_main_checkout_on_integration_is_silent(tmp_path: Path) -> None:
    assert sessioncheck.integration_wall(_repo(tmp_path)) is None


def test_detached_main_checkout_names_the_worktree_holding_integration(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _git(root, 'checkout', '-q', '--detach')
    holder = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', str(holder), 'integrate/main')
    said = sessioncheck.integration_wall(holder) or ''  # asked from the lane: the MAIN checkout is judged
    assert 'detached' in said
    assert holder.name in said
    assert 'integrate/main' in said
    assert 'Door:' in said


def test_main_checkout_on_another_branch_names_the_switch(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _git(root, 'checkout', '-q', '-b', 'pr/x/y')
    said = sessioncheck.integration_wall(root) or ''
    assert 'on pr/x/y' in said
    assert f'git -C {root.as_posix()} switch integrate/main' in said


def test_unfit_environment_names_the_bootstrap(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text('[project]\nrequires-python = ">=3.99"\n' + _DECLARED, encoding='utf-8')
    python = root / '.venv' / 'bin' / 'python'
    python.parent.mkdir(parents=True)
    python.write_text('', encoding='utf-8')
    (root / '.venv' / 'pyvenv.cfg').write_text('version_info = 3.14.0\n', encoding='utf-8')
    said = sessioncheck.env_wall(root, python) or ''
    assert '>=3.99' in said
    assert '--bootstrap' in said
    assert sessioncheck.env_wall(root, root / 'absent') is None


def test_lane_with_unpushed_and_uncommitted_work_is_reported(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text(_DECLARED + '# edit\n', encoding='utf-8')
    _git(lane, 'commit', '-q', '-am', 'c2')
    (lane / 'pyproject.toml').write_text(_DECLARED + '# edit 2\n', encoding='utf-8')
    said = sessionlanes.leftovers(root, since=0.0)
    assert any('lane' in line and 'uncommitted' in line and 'never been pushed' in line for line in said)
    _git(lane, 'checkout', '-q', '--', 'pyproject.toml')
    _git(root, 'update-ref', 'refs/remotes/origin/pr/t/f', 'pr/t/f')
    assert sessionlanes.leftovers(root, since=0.0) == []


def test_a_landed_lane_whose_branch_was_deleted_is_not_a_leftover(tmp_path: Path) -> None:
    """A lane whose commits an origin branch (integration) holds has nothing to push, whatever its own branch.

    CONTROL: the same lane before integration holds its commit is reported as never pushed.
    """
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text(_DECLARED + '# edit\n', encoding='utf-8')
    _git(lane, 'commit', '-q', '-am', 'c2')
    assert any('never been pushed' in line for line in sessionlanes.leftovers(root, since=0.0))
    _git(root, 'update-ref', 'refs/remotes/origin/integrate/main', 'pr/t/f')
    assert sessionlanes.leftovers(root, since=0.0) == []


def test_lane_untouched_since_the_session_began_is_not_this_sessions(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text('dirty\n', encoding='utf-8')
    assert sessionlanes.leftovers(root, since=4e9) == []


def test_stop_reads_untouched_stamps_without_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path)
    first = tmp_path / 'lane with spaces'
    second = tmp_path / 'second'
    for lane in (first, second):
        _git(root, 'worktree', 'add', '-q', '--detach', str(lane))
    (first / 'pyproject.toml').write_text('dirty\n', encoding='utf-8')
    original = sessionlanes.git_answer
    calls: list[Path] = []

    def counted(tree: Path, *args: str, **kwargs: float) -> tuple[str | None, str]:
        calls.append(tree)
        return original(tree, *args, **kwargs)

    monkeypatch.setattr(sessionlanes, 'git_answer', counted)
    assert sessionlanes.leftovers(root, since=4e9) == []
    assert not {first, second}.intersection(calls)
    shared = sessionlanes.leftovers(root, since=0.0, own=root)
    assert any(first.as_posix() in line and 'lane owner only' in line for line in shared)


def test_trampoline_runs_the_machine_checks_in_the_stable_interpreter(tmp_path: Path, reaped: list[bool]) -> None:
    root = _repo(tmp_path)
    _git(root, 'checkout', '-q', '-b', 'pr/x/y')
    seen: list[list[str]] = []

    def spawn(argv: list[str], payload: str) -> str:
        seen.append(argv)
        out = StringIO()
        machinehooks.run(argv[-1], json.loads(payload), out=out)
        return out.getvalue()

    out = StringIO()
    payload = json.dumps({'cwd': str(root), 'session_id': 's'})
    code = machinehooks.main(['SessionStart'], stdin=StringIO(payload), out=out, stable=lambda: '/stable/python',
                             spawn=spawn)  # fmt: skip
    assert code == 0
    assert seen == [['/stable/python', '-m', 'dev_lab.dev.machinehooks', 'run', 'SessionStart']]
    assert 'on pr/x/y' in out.getvalue()
    assert (reaped, 'reap: said' in out.getvalue()) == ([True], True)


def test_trampoline_runs_in_process_when_no_stable_interpreter(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _git(root, 'checkout', '-q', '--detach')
    out = StringIO()
    payload = json.dumps({'cwd': str(root)})
    machinehooks.main(['SessionStart'], stdin=StringIO(payload), out=out, stable=lambda: sys.executable)
    assert 'detached' in out.getvalue()


def _behind_kit(tmp_path: Path, commits: int) -> Path:
    """A kit checkout on integration whose origin ref lies *commits* ahead of it."""
    kit = _repo(tmp_path)
    for n in range(commits):
        _git(kit, 'commit', '-q', '--allow-empty', '-m', f'ahead {n}')
    _git(kit, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    _git(kit, 'reset', '-q', '--hard', f'HEAD~{commits}')
    return kit


def test_a_kit_within_the_bound_is_silent(tmp_path: Path) -> None:
    kit = _behind_kit(tmp_path, 2)
    assert sessioncheck.kit_wall(kit, tmp_path, bound=2, follow=lambda _t: None) is None


def test_a_dirty_kit_past_the_bound_is_named_and_never_touched(tmp_path: Path) -> None:
    kit = _behind_kit(tmp_path, 3)
    (kit / 'pyproject.toml').write_text(_DECLARED + '# foreign\n', encoding='utf-8')
    (kit / 'stray.txt').write_text('x', encoding='utf-8')
    head = _git(kit, 'rev-parse', 'HEAD')
    followed: list[Path] = []
    session = tmp_path / 'elsewhere'
    session.mkdir()
    said = sessioncheck.kit_wall(kit, session, bound=1, follow=followed.append) or ''
    assert 'KIT-IS-CURRENT' in said
    assert '3 commits behind origin/integrate/main' in said
    assert "2 uncommitted change(s), none of them this session's" in said
    assert 'never touched' in said
    assert 'pull --ff-only' in said
    assert '[repos] dev-lab at a clean clone' in said
    assert followed == [], 'a dirty kit is never followed'
    assert _git(kit, 'rev-parse', 'HEAD') == head
    assert '# foreign' in (kit / 'pyproject.toml').read_text(encoding='utf-8')


def test_a_clean_kit_past_the_bound_is_followed(tmp_path: Path) -> None:
    kit = _behind_kit(tmp_path, 3)
    followed: list[Path] = []
    said = sessioncheck.kit_wall(kit, kit, bound=1, follow=followed.append) or ''
    assert '3 commits behind' in said
    assert 'its follow started' in said
    assert followed == [kit]


def test_a_kit_that_cannot_run_the_checks_is_named_with_its_door(tmp_path: Path, reaped: list[bool]) -> None:
    root = _repo(tmp_path)

    def spawn(argv: list[str], _payload: str) -> str:
        err = "Traceback ...\nModuleNotFoundError: No module named 'lab_commons.quantity'\n"
        raise subprocess.CalledProcessError(1, argv, '', err)

    out = StringIO()
    payload = json.dumps({'cwd': str(root)})
    machinehooks.main(['SessionStart'], stdin=StringIO(payload), out=out, stable=lambda: '/stable/python',
                      spawn=spawn)  # fmt: skip
    said = out.getvalue()
    assert 'KIT-IMPORTS-OR-SAYS-SO' in said
    assert "No module named 'lab_commons.quantity'" in said
    assert 'refresh the kit' in said
    assert 'checking here' in said
    assert reaped == [False], "a checkout's kit stops no process of another session"


def test_a_machine_with_no_kit_of_its_own_reaps_nothing(tmp_path: Path, reaped: list[bool]) -> None:
    def stable() -> str:
        msg = 'no [repos] dev-lab'
        raise LookupError(msg)

    out = StringIO()
    machinehooks.main(['SessionStart'], stdin=StringIO(json.dumps({'cwd': str(_repo(tmp_path))})), out=out,
                      stable=stable)  # fmt: skip
    assert reaped == [False]
    assert 'no [repos] dev-lab' in out.getvalue()


def test_the_leftover_census_runs_only_read_only_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A census killed at its budget mid ``git status`` left a stale ``index.lock`` in a lane (2026-12-07).

    PLANTED CONTROL: the lane is dirty, so the census does run its status there.
    """
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text(_DECLARED + '# edit\n', encoding='utf-8')
    original = sessionlanes.git_answer
    argvs: list[tuple[str, ...]] = []

    def recorded(tree: Path, *args: str, **kwargs: float) -> tuple[str | None, str]:
        argvs.append(args)
        return original(tree, *args, **kwargs)

    monkeypatch.setattr(sessionlanes, 'git_answer', recorded)
    said = sessionlanes.leftovers(root, since=0.0, budget_s=60.0)
    assert any('uncommitted' in line for line in said), said
    assert any('status' in args for args in argvs)
    assert all(args[0] == '--no-optional-locks' for args in argvs), argvs


def _stale_lane(tmp_path: Path) -> tuple[Path, Path]:
    """A lane pr/t/f whose commit its task branch pr/t/integration holds, plus a sync merge no origin ref has."""
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text(_DECLARED + '# edit\n', encoding='utf-8')
    _git(lane, 'commit', '-q', '-am', 'c2')
    _git(root, 'update-ref', 'refs/remotes/origin/pr/t/integration', 'pr/t/f')
    (root / 'other.txt').write_text('x', encoding='utf-8')
    _git(root, 'add', 'other.txt')
    _git(root, 'commit', '-q', '-m', 'c3')
    _git(root, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    _git(lane, 'merge', '-q', '--no-edit', 'integrate/main')
    return root, lane


def test_a_lane_whose_work_its_task_branch_holds_is_told_to_delete_not_push(tmp_path: Path) -> None:
    """A closed or folded lane's leftover is only sync merges: its door is MERGE-OR-DELETE's delete, never a push.

    The push door led into NO-PUSH-ONTO-A-CLOSED-PR (v1 presentation-reports-* lanes, 2026-12-07).
    """
    root, lane = _stale_lane(tmp_path)
    said = [line for line in sessionlanes.leftovers(root, since=0.0) if 'pr/t/f' in line]
    assert len(said) == 1
    assert 'unpushed' not in said[0] or 'already holds' in said[0]
    assert 'branchset --apply' in said[0]
    assert f'worktrees --remove {lane.name}' in said[0]
    assert 'git push -u origin pr/t/f' not in said[0]


def test_a_lane_with_unlanded_work_is_told_to_merge_into_its_task_branch_never_to_push(tmp_path: Path) -> None:
    """D103: a feature lane's work is merged into pr/t/integration and that is pushed; the lane is never pushed."""
    root, lane = _stale_lane(tmp_path)
    (lane / 'new.txt').write_text('y', encoding='utf-8')
    _git(lane, 'add', 'new.txt')
    _git(lane, 'commit', '-q', '-m', 'c4')
    said = next(line for line in sessionlanes.leftovers(root, since=0.0) if 'pr/t/f' in line)
    assert 'git merge pr/t/f' in said
    assert 'git push origin pr/t/integration' in said
    assert 'origin pr/t/f' not in said
    assert 'branchset' not in said


def test_a_local_lane_with_unpushed_or_uncommitted_work_folds_into_its_task_branch(tmp_path: Path) -> None:
    """D103: ``lane/<task>/<feature>`` is never pushed; each leftover's door merges it into pr/<task>/integration."""
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'lane/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text(_DECLARED + '# edit\n', encoding='utf-8')
    dirty = next(line for line in sessionlanes.leftovers(root, since=0.0) if 'lane/t/f' in line)
    assert 'commit it, then' in dirty
    _git(lane, 'commit', '-q', '-am', 'c2')
    for said in (dirty, next(line for line in sessionlanes.leftovers(root, since=0.0) if 'lane/t/f' in line)):
        assert 'git merge lane/t/f' in said
        assert 'git push origin pr/t/integration' in said
        assert 'origin lane/t/f' not in said, said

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

from dev_lab.dev import machinehooks, sessioncheck, sessionlanes

if TYPE_CHECKING:
    from pathlib import Path

_GIT = shutil.which('git') or 'git'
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


def test_lane_untouched_since_the_session_began_is_not_this_sessions(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text('dirty\n', encoding='utf-8')
    assert sessionlanes.leftovers(root, since=4e9) == []


def test_trampoline_runs_the_machine_checks_in_the_stable_interpreter(tmp_path: Path) -> None:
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


def test_trampoline_runs_in_process_when_no_stable_interpreter(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _git(root, 'checkout', '-q', '--detach')
    out = StringIO()
    payload = json.dumps({'cwd': str(root)})
    machinehooks.main(['SessionStart'], stdin=StringIO(payload), out=out, stable=lambda: sys.executable)
    assert 'detached' in out.getvalue()


def test_lane_with_nothing_beyond_integration_has_nothing_to_publish(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/observe', str(lane), 'integrate/main')
    (lane / 'scratch').mkdir()
    (lane / 'scratch' / 'note.txt').write_text('never committed\n', encoding='utf-8')
    assert sessionlanes.leftovers(root, since=0.0) == []  # no remote branch, zero commits: not unpushed work


def test_never_pushed_lane_names_the_push_door(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    (lane / 'pyproject.toml').write_text(_DECLARED + '# edit\n', encoding='utf-8')
    _git(lane, 'commit', '-q', '-am', 'c2')
    (said,) = sessionlanes.leftovers(root, since=0.0)
    assert 'never been pushed (1 commit(s) on no remote branch)' in said
    assert 'netverb -- git push -u origin pr/t/f' in said


def test_a_lane_past_the_budget_is_cut_and_named(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    lane = tmp_path / 'lane'
    _git(root, 'worktree', 'add', '-q', '-b', 'pr/t/f', str(lane), 'integrate/main')
    said = sessionlanes.leftovers(root, since=0.0, budget_s=0.0)
    assert any(line.startswith('LEFTOVER-CUT:') and lane.as_posix() in line and 'budget' in line for line in said)


def test_trampoline_past_its_bound_names_the_cut_and_does_not_rerun(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    _git(root, 'checkout', '-q', '--detach')

    def spawn(argv: list[str], _payload: str) -> str:
        raise subprocess.TimeoutExpired(argv, 60)

    out = StringIO()
    payload = json.dumps({'cwd': str(root)})
    machinehooks.main(['SessionStart'], stdin=StringIO(payload), out=out, stable=lambda: '/stable/python', spawn=spawn)
    said = out.getvalue()
    assert 'SessionStart' in said
    assert 'cut' in said
    assert 'detached' not in said  # not rerun here: a second full run would only double the wait

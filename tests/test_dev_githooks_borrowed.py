"""A WIRED CHECKOUT WITH NO ENVIRONMENT OF ITS OWN: which rows run on the interpreter the shim borrowed.

Measured 2026-12-01 on two boxes: a second worktree held committed work, its hooks were wired, and the push was
refused because every pre-push row "runs only" in the worktree's own venv -- whose build the busy box would not
admit. No base row of a judged stage reads that environment: each is a kit module over git, the forge and tracked
text (``kit_only``), so the stage runs on the borrowed interpreter. A row a repo adds is its own until it says so.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from dev_lab.dev import walls
from dev_lab.dev.githooks._gitread import ZERO_SHA
from dev_lab.dev.githooks.runner import run_stage
from dev_lab.dev.githooks.table import ADVISORY, STAGES, Hook, base_rows, hook_table, merge

_GIT = shutil.which('git') or 'git'
_JUDGED = tuple(stage for stage in STAGES if stage not in ADVISORY)


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'config', 'user.email', 't@example.invalid')
    _git(root, 'config', 'user.name', 't')
    (root / 'pyproject.toml').write_text('[tool.dev_lab.hooks]\n', encoding='utf-8')
    return root


class _Recorder:
    def __init__(self) -> None:
        self.ran: list[str] = []

    def __call__(self, argv: list[str], cwd: Path, stdin: str | None, env: Mapping[str, str]) -> tuple[int, str]:
        self.ran.append(' '.join(argv[1:]))
        return 0, ''


def _committed(repo: Path) -> str:
    """One commit on main, and the ref line git hands pre-push for publishing it."""
    (repo / 'a.py').write_text('x = 1\n', encoding='utf-8')
    (repo / 'b.rs').write_text('fn b() {}\n', encoding='utf-8')  # selects the .rs rows (cargo-fmt) too
    _git(repo, 'add', 'a.py', 'b.rs', 'pyproject.toml')
    _git(repo, 'commit', '-qm', 'init', '--no-verify')
    return f'refs/heads/pr/t/x {_git(repo, "rev-parse", "HEAD").strip()} refs/heads/pr/t/x {ZERO_SHA}\n'


def test_a_push_of_committed_work_runs_every_base_row_on_a_borrowed_interpreter(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The measured wall: wired hooks, no venv of its own, committed work -- the push is judged, not refused."""
    seen = _Recorder()
    line = _committed(repo)
    assert run_stage('pre-push', ('origin', 'url'), root=repo, stdin=line, runner=seen, borrowed=True) == 0
    pushed = line.split()[0]
    declared = [
        ' '.join((*hook.run[1:], *(('b.rs',) if hook.pass_files else ())))  # a path row is handed its file
        for hook in hook_table(repo)['pre-push']
        if hook.refs is None or re.search(hook.refs, pushed)  # a row filtered to other refs has nothing to judge
    ]
    assert declared, 'the floor: a stage with no row would pass by judging nothing'
    assert seen.ran == declared, 'every row the pushed ref selects ran, in order, none skipped for want of a venv'
    assert 'refused' not in capsys.readouterr().err


@pytest.mark.parametrize('stage', _JUDGED)
def test_every_base_row_of_a_judged_stage_is_a_kit_module_and_says_so(stage: str) -> None:
    """The fact behind the key: a base row is ``python -m dev_lab...``, importable wherever the kit is."""
    rows = merge(base_rows(), {})[stage]
    assert rows
    for hook in rows:
        assert hook.kit_only, f'{stage} {hook.id}: a base row needing the checkout venv blocks a venv-less push'
        assert hook.run[:2] == ('python', '-m'), hook.id
        assert hook.run[2].startswith('dev_lab.'), hook.id


def test_a_row_a_repo_adds_needs_the_checkouts_own_venv_until_it_says_otherwise() -> None:
    """PLANTED CONTROL: a tool row of this repo (a linter at its locked version) is not kit-only, nor is a new row."""
    own = {hook.id: hook for hook in hook_table(Path(__file__).resolve().parents[1])['pre-commit']}
    assert not own['ruff'].kit_only
    assert not Hook(stage='pre-push', id='mine', run=('python', '-m', 'mine')).kit_only


def test_a_stage_with_a_row_needing_the_venv_is_refused_naming_that_row_and_a_door(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One row of the checkout's own environment refuses the stage: it names THAT row, never the kit rows beside it.

    The door it names is the environment build, and it says what a busy box does to it (it queues, and its refusal
    names the holder) and what needs no environment at all (a push of committed work through kit rows).
    """
    seen = _Recorder()
    kit = Hook(
        stage='pre-commit', id='filechecks', run=('python', '-m', 'dev_lab.dev.x'), always_run=True, kit_only=True
    )
    own = Hook(stage='pre-commit', id='ruff', run=('ruff', 'check'), always_run=True)
    assert run_stage('pre-commit', root=repo, hooks=(kit, own), runner=seen, borrowed=True) == 1
    assert seen.ran == [], 'a stage is judged whole or not at all'
    said = capsys.readouterr().err
    assert 'refused' in said
    assert 'ruff' in said
    assert 'filechecks' not in said
    assert f'-m dev_lab.dev.dep --bootstrap {repo.as_posix()}' in said
    assert 'queues' in said
    assert 'names the holder' in said
    assert run_stage('pre-commit', root=repo, hooks=(kit,), runner=seen, borrowed=True) == 0, 'PLANTED CONTROL'
    assert seen.ran == ['-m dev_lab.dev.x']


def _locked(repo: Path, pinned: str) -> None:
    (repo / 'uv.lock').write_text(
        'version = 1\n\n[[package]]\nname = "dev-lab"\nversion = "0.1"\n'
        f'source = {{ git = "https://forge.example.org/Team/dev-lab.git?rev={pinned}#{pinned}" }}\n',
        encoding='utf-8',
    )


@pytest.mark.parametrize(('pinned', 'launched'), [('b' * 40, ''), ('a' * 40, 'launched')])
def test_a_borrowed_kit_behind_the_targets_lock_launches_no_bootstrap(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pinned: str, launched: str
) -> None:
    """v1 #1557: a stale main kit's fallback follow detached a native build; a kit behind the lock launches nothing."""
    from dev_lab.dev import lockpins  # noqa: PLC0415

    monkeypatch.setattr(lockpins, 'installed_git', lambda: (lockpins.Installed('dev-lab', 'a' * 40),))
    _locked(repo, pinned)
    follow = Hook(
        stage='post-checkout',
        id='venv-follows-lock',
        run=('python', '-m', 'x'),
        always_run=True,
        bootstraps=True,
        isolate=True,
        advisory=True,
    )
    seen = _Recorder()
    assert run_stage('post-checkout', root=repo, hooks=(follow,), runner=seen, borrowed=True) == 0
    said = capsys.readouterr().err
    assert bool(seen.ran) is bool(launched), said
    assert ('ENV-BEHIND-LOCK' in said) is not bool(launched)
    if not launched:
        assert 'dev_lab.dev.venvfollow --root' not in said, 'the main checkout need not move first (2026-12-11)'
        assert 'dev_lab.dev.dep --bootstrap' in said
        assert '--no-native' in said


def test_the_no_venv_refusal_names_its_bootstrap_door_on_a_line_the_walls_read_as_a_door(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """dev-lab #1801: the door folded onto the cause line was recorded as a wall naming no door (UNNAMED-REFUSAL).

    The door is a line of its own after the cause, the form :func:`dev_lab.dev.walls.names_its_door` reads.
    """
    own = Hook(stage='pre-commit', id='ruff', run=('ruff', 'check'), always_run=True)
    assert run_stage('pre-commit', root=repo, hooks=(own,), runner=_Recorder(), borrowed=True) == 1
    said = capsys.readouterr().err
    assert walls.names_its_door(said), said
    door = next(line for line in said.splitlines() if 'dep --bootstrap' in line)
    assert door.startswith('[githooks] pre-commit: Door: '), door
    assert not walls.names_its_door(said.splitlines()[0]), 'PLANTED CONTROL: the cause line alone names no door'

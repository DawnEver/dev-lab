"""A HOOK THAT CANNOT START NEVER BLOCKS (dev-lab #639): the launcher turns a wiring fault into one line and exit 0.

A child's argparse usage exit or a missing module blocked every prompt (exit 2 on UserPromptSubmit) and looped every
Stop. PLANTED CONTROL: a deliberate refusal -- exit 2 naming its rule, no usage text -- still blocks.
"""

from __future__ import annotations

import os
import subprocess
import venv
from pathlib import Path

import pytest

from dev_lab.dev import dep, venvpointer
from dev_lab.dev.jsrun import node_path

LAUNCHER = Path(dep.__file__).with_name('agent_launcher.cjs')

#: Child scripts are one line of `print(..., file=sys.stderr)`: a backslash before a quote is lost in Windows argv.
_USAGE = (
    'import sys;'
    'print("usage: taskledger [-h] {show}", file=sys.stderr);'
    "print(\"taskledger: error: argument verb: invalid choice: 'bind' (choose from 'show')\", file=sys.stderr);"
    'sys.exit(2)'
)
_MISSING = 'import dev_lab_no_such_module'
_REFUSAL = (
    'import sys; print("TASK-BOUND: this session is unbound -- door: task: <slug>", file=sys.stderr); sys.exit(2)'
)


@pytest.fixture(scope='module')
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp('project')
    venv.EnvBuilder(with_pip=False).create(root / '.venv')
    return root


def _launch(root: Path, code: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, 'CLAUDE_PROJECT_DIR': str(root)}
    return subprocess.run(
        [str(node_path()), str(LAUNCHER), '-c', code],
        capture_output=True, text=True, encoding='utf-8', env=env, cwd=root, check=False,
    )  # fmt: skip


def test_a_usage_exit_lets_the_prompt_through_in_one_line_naming_the_door(project: Path) -> None:
    done = _launch(project, _USAGE)
    assert done.returncode == 0, done.stderr
    lines = done.stderr.strip().splitlines()
    assert len(lines) == 1, done.stderr
    assert 'bind' in lines[0]
    assert 'dev_lab.dev.dep --bootstrap' in lines[0]


def test_a_missing_module_lets_the_prompt_through_in_one_line(project: Path) -> None:
    done = _launch(project, _MISSING)
    assert done.returncode == 0, done.stderr
    assert done.stderr.strip().splitlines() == [line for line in done.stderr.strip().splitlines() if '[hook]' in line]
    assert 'dev_lab_no_such_module' in done.stderr


def test_a_deliberate_refusal_still_blocks_with_its_own_words(project: Path) -> None:
    """PLANTED CONTROL: exit 2 with a rule and no usage text is a decision, passed through untouched."""
    done = _launch(project, _REFUSAL)
    assert done.returncode == 2
    assert 'TASK-BOUND' in done.stderr
    assert '[hook]' not in done.stderr


def test_an_import_error_lets_the_prompt_through_naming_the_real_error_and_the_door(project: Path) -> None:
    """#825: an ImportError other than a missing module is a wiring fault too; its own line is printed."""
    done = _launch(project, 'from json import no_such_name_in_json')
    assert done.returncode == 0, done.stderr
    assert "cannot import name 'no_such_name_in_json'" in done.stderr
    assert 'dev_lab.dev.dep --bootstrap' in done.stderr


def test_a_lost_interpreter_passes_naming_its_cause_and_the_bootstrap_door(tmp_path: Path) -> None:
    """Measured 2026-12-02 (dev-lab #1288): an environment lost its interpreter and every hook said only `skipped`."""
    (tmp_path / '.venv').mkdir()
    ran = _launch(tmp_path, 'print(1)')
    assert ran.returncode == 0, ran.stderr
    assert 'VENV-HAS-ITS-INTERPRETER' in ran.stderr
    assert f'-m dev_lab.dev.dep --bootstrap {tmp_path}' in ran.stderr
    assert len(ran.stderr.strip().splitlines()) == 1
    walls = list((tmp_path / 'output' / 'logs').rglob('walls.jsonl'))
    assert len(walls) == 1
    assert '"rule":"VENV-HAS-ITS-INTERPRETER"' in walls[0].read_text(encoding='utf-8')


def _overlay(tmp_path: Path, *, lender_lives: bool) -> tuple[Path, Path]:
    """A checkout whose ``.venv`` borrows a lender environment (venvshare), and that lender's path."""
    root = tmp_path / 'consumer'
    venv.EnvBuilder(with_pip=False).create(root / '.venv')
    lender = tmp_path / 'lender' / '.venvs' / 'e60f-20261217T000000Z'
    if lender_lives:
        lender.mkdir(parents=True)
    (root / '.venv' / venvpointer.BORROWED).write_text(str(lender), encoding='utf-8')
    return root, lender


_SPAWNED = 'import pathlib; pathlib.Path("spawned").write_text("1")'


def test_an_overlay_whose_lender_is_gone_names_the_lender_and_the_door_and_never_spawns(tmp_path: Path) -> None:
    """O73 (2026-12-17): a lost lender took dev_lab with it, and every hook died on a bare ModuleNotFoundError."""
    root, lender = _overlay(tmp_path, lender_lives=False)
    ran = _launch(root, _SPAWNED)
    assert ran.returncode != 0, ran.stderr
    assert not (root / 'spawned').exists(), 'the launcher spawned python on an overlay whose lender is gone'
    assert str(lender) in ran.stderr
    assert f'-m dev_lab.dev.dep --bootstrap {root}' in ran.stderr
    assert len(ran.stderr.strip().splitlines()) == 1, ran.stderr


def test_an_overlay_whose_lender_lives_runs_as_before(tmp_path: Path) -> None:
    root, _lender = _overlay(tmp_path, lender_lives=True)
    ran = _launch(root, _SPAWNED)
    assert ran.returncode == 0, ran.stderr
    assert (root / 'spawned').exists()


def test_a_venv_that_borrows_nothing_runs_as_before(project: Path) -> None:
    ran = _launch(project, _SPAWNED)
    assert ran.returncode == 0, ran.stderr
    assert (project / 'spawned').exists()


def test_the_launcher_reads_the_borrowed_marker_by_its_one_name() -> None:
    assert f"'{venvpointer.BORROWED}'" in LAUNCHER.read_text(encoding='utf-8')

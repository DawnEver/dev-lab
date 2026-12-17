"""THE FAMILY PYTHON (user ruling 2026-11-27, dev-lab #1045): declared once, rendered and judged everywhere it reaches.

Every arm is driven through the consumer body (:func:`~dev_lab.dev.famtests.pythontoolchain.assert_the_family_python`)
against a planted repo, each paired with the planted wrong truth it must report; the live arm judges this checkout.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Final

import pytest

from dev_lab.dev import ciworkflowrefusals, ciworkflows
from dev_lab.dev.ciworkflowshape import BASE_PATH
from dev_lab.dev.famtests.pythontoolchain import ForeignPython, assert_the_family_python
from dev_lab.dev.hpcaccount.spec import DEFAULT_PYTHON
from dev_lab.dev.lockcheck import unreasoned_holds
from dev_lab.dev.pythontoolchain import (
    FAMILY_VENV,
    MACOS_PROVISION,
    PATCH_ENV,
    PATCH_GUARD,
    PATCH_MACOS_PROVISION,
    PATCH_SYNC_FLAGS,
    REQUIRES_PYTHON,
    SYNC_FLAGS,
    VERSION,
    ambient_venvs,
    drift,
    family_venv,
    main,
    unpinned_syncs,
    write,
)

ROOT: Final = Path(__file__).resolve().parents[1]

#: A consumer's manifest before the ruling: its own floor and ruff target, plus keys and a comment the render keeps.
_BEFORE: Final = (
    '[project]\nname = "consumer"\n# why this floor\nrequires-python = ">=3.12"\ndependencies = ["numpy"]\n\n'
    '[tool.ruff]\nline-length = 120\ntarget-version = "py312"\n'
)


def _repo(root: Path, manifest: str = _BEFORE) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    return root


def _workflow(root: Path, sync: str) -> Path:
    """A rendered workflow (the stamp, then JSON) whose one job syncs with *sync*."""
    path = root / '.github' / 'workflows' / 'ci.yml'
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {'jobs': {'part': {'steps': [{'name': 'Sync', 'run': sync}]}}}
    path.write_text(f'{ciworkflows.STAMP}\n{json.dumps(body, indent=2)}\n', encoding='utf-8')
    return path


def test_every_derived_fact_reads_the_one_version() -> None:
    assert f'=={VERSION}.*' == REQUIRES_PYTHON, 'the pin says what it does: this minor, any patch'
    assert f'--python {VERSION} --managed-python' == SYNC_FLAGS
    assert DEFAULT_PYTHON == VERSION, 'a cluster venv on another minor would install no family repo'


def test_a_part_row_asks_for_the_exact_patch_its_job_names_and_never_guesses() -> None:
    """dev-lab tests/base@macos 2026-12-17: Homebrew's python@3.14 resolved 3.14.10 on three shards and 3.14.11 on one.

    A row of ci.yml's matrix names the patch its ``parts`` job resolved once (:data:`PATCH_ENV`) and syncs onto
    exactly that, uv-managed on every OS -- no fallback to the minor; every other job syncs onto the family minor.
    """
    assert f'--python ${{{{ env.{PATCH_ENV} }}}} --managed-python' == PATCH_SYNC_FLAGS
    assert '||' not in PATCH_SYNC_FLAGS, 'an empty patch is refused, never replaced by a guess'
    assert f'"${PATCH_ENV}"' in PATCH_MACOS_PROVISION
    assert VERSION not in PATCH_SYNC_FLAGS + PATCH_MACOS_PROVISION
    assert f'uv python install {VERSION}' in MACOS_PROVISION
    assert 'brew' not in PATCH_MACOS_PROVISION + MACOS_PROVISION, 'no runner-image interpreter: its patch drifts'


def _bash(command: str, env: dict[str, str], path: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run *command* in bash -e (as an Actions step runs it) with *env*, *path* first on PATH."""
    bash = shutil.which('bash')
    assert bash is not None
    full = {**os.environ, **env}
    if path is not None:
        full['PATH'] = f'{path}{os.pathsep}{full["PATH"]}'
    return subprocess.run(
        [bash, '-e', '-c', command], env=full, capture_output=True, text=True, encoding='utf-8', check=False
    )


def test_an_empty_patch_fails_the_row_at_once_by_name() -> None:
    """The guard the render puts first in a row's job: no step reads an empty :data:`PATCH_ENV`. CONTROL: one set."""
    empty = _bash(PATCH_GUARD, {PATCH_ENV: ''})
    assert empty.returncode != 0
    assert 'parts job published no python; rerun parts' in empty.stdout + empty.stderr
    assert _bash(PATCH_GUARD, {PATCH_ENV: '3.14.11'}).returncode == 0


def _fake_uv(root: Path, python_exit: int) -> Path:
    """A ``uv`` whose install succeeds and whose find names a python exiting *python_exit* (a Tk import's outcome)."""
    root.mkdir(parents=True, exist_ok=True)
    python = root / 'fakepython'
    python.write_text(f'#!/usr/bin/env bash\nexit {python_exit}\n', encoding='utf-8', newline='\n')
    uv = root / 'uv'
    uv.write_text(
        f'#!/usr/bin/env bash\ncase "$2" in find) echo "{python.as_posix()}" ;; esac\n', encoding='utf-8', newline='\n'
    )
    for path in (python, uv):
        path.chmod(0o755)
    return root


def test_the_macos_row_proves_its_managed_python_carries_tk(tmp_path: Path) -> None:
    """dev-lab #1105: a managed interpreter without Tk fails the row by name. CONTROL: one with Tk passes."""
    lacking = _bash(PATCH_MACOS_PROVISION, {PATCH_ENV: '3.14.11'}, _fake_uv(tmp_path / 'lacking', 1))
    assert lacking.returncode != 0
    assert 'the managed python 3.14.11 lacks Tk (#1105)' in lacking.stdout + lacking.stderr
    assert _bash(PATCH_MACOS_PROVISION, {PATCH_ENV: '3.14.11'}, _fake_uv(tmp_path / 'tk', 0)).returncode == 0


def test_the_ci_base_types_no_python_version() -> None:
    """The workflows reach the version only through the placeholder; a literal there would be a second source."""
    base = BASE_PATH.read_text(encoding='utf-8')
    assert ciworkflowrefusals.PYTHON_PLACEHOLDER in base
    assert '--python 3' not in base
    assert VERSION not in base


def test_this_repo_runs_the_family_python() -> None:
    """The live arm: this checkout's manifest and every workflow it renders."""
    assert_the_family_python(root=ROOT)


def test_a_consumer_left_on_its_own_python_is_named_key_by_key(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'consumer')
    with pytest.raises(ForeignPython) as refused:
        assert_the_family_python(root=root)
    said = str(refused.value)
    assert "requires-python: the file says '>=3.12'" in said
    assert 'target-version: restates the version ruff infers from requires-python' in said
    assert 'python -m dev_lab.dev.pythontoolchain render' in said


def test_the_render_writes_only_the_family_keys_and_the_body_then_passes(tmp_path: Path) -> None:
    """Planted control for the arm above: the same repo, rendered, is the family's; the rest of it is untouched."""
    root = _repo(tmp_path / 'consumer')
    assert write(root) == 'pyproject.toml: rendered'
    assert_the_family_python(root=root)
    text = (root / 'pyproject.toml').read_text(encoding='utf-8')
    assert '# why this floor' in text
    assert 'dependencies = ["numpy"]' in text
    assert 'line-length = 120' in text
    assert 'target-version' not in text, 'ruff infers the target from requires-python (T45: declared once)'
    assert write(root) == 'pyproject.toml: current'


def test_the_rendered_pin_carries_its_reason(tmp_path: Path) -> None:
    """An exact-minor pin is a hold; lockcheck refuses a hold without a ``#`` reason, so the render writes one."""
    root = _repo(tmp_path / 'consumer', '[project]\nname = "consumer"\nrequires-python = ">=3.12"\n')
    write(root)
    text = (root / 'pyproject.toml').read_text(encoding='utf-8')
    assert f'requires-python = "{REQUIRES_PYTHON}"' in text
    assert unreasoned_holds(text) == ()
    assert write(root) == 'pyproject.toml: current'


def test_an_unreasoned_pin_is_drift(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'consumer', f'[project]\nname = "consumer"\nrequires-python = "{REQUIRES_PYTHON}"\n')
    assert any('reason' in line for line in drift(root)), drift(root)
    assert write(root) == 'pyproject.toml: rendered'
    assert drift(root) == []


def test_a_repo_with_no_ruff_table_gets_one(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'consumer', '[project]\nname = "consumer"\n')
    assert drift(root), 'an absent key is not agreement'
    write(root)
    assert drift(root) == []


def test_a_rendered_sync_without_the_family_interpreter_is_named(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'consumer')
    write(root)
    _workflow(root, 'uv sync --frozen --extra test')
    with pytest.raises(ForeignPython, match=r'\.github/workflows/ci\.yml: `uv sync --frozen --extra test`'):
        assert_the_family_python(root=root)
    _workflow(root, f'uv sync --frozen {SYNC_FLAGS} --extra test')
    assert_the_family_python(root=root)


def test_a_hand_written_workflow_is_not_this_bodys_to_parse(tmp_path: Path) -> None:
    """ciworkflows.drift refuses a hand-written file; this body reads only what a render stamped."""
    root = _repo(tmp_path / 'consumer')
    write(root)
    path = root / '.github' / 'workflows' / 'own.yml'
    path.parent.mkdir(parents=True)
    path.write_text('on: push\njobs: {}\n', encoding='utf-8')
    assert drift(root) == []


@pytest.mark.parametrize(
    ('workflow', 'unpinned'),
    [
        ({'run': f'uv sync --frozen {SYNC_FLAGS}'}, []),
        ({'run': f'uv sync --frozen {PATCH_SYNC_FLAGS}'}, []),
        ({'run': 'uv sync --frozen --python 3.13'}, ['uv sync --frozen --python 3.13']),
        ({'steps': [{'run': 'echo hi\nuv sync --frozen'}]}, ['uv sync --frozen']),
        ([{'run': 'uv run --no-sync python -m x'}], []),
    ],
)
def test_every_sync_line_is_read_at_any_depth(workflow: object, unpinned: list[str]) -> None:
    assert unpinned_syncs(workflow) == unpinned


def test_the_check_door_exits_by_its_verdict(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path / 'consumer')
    assert main(['check', '--repo', str(root)]) == 1
    assert 'requires-python' in capsys.readouterr().out
    assert main(['render', '--repo', str(root)]) == 0
    assert main(['check', '--repo', str(root)]) == 0


def test_the_family_venv_is_made_on_the_one_version_and_a_moved_version_moves_it() -> None:
    """A data repo's check door made its venv on the runner's python3 (older than requires-python) and failed.

    PLANTED CONTROL: the command derives from its argument, so moving :data:`VERSION` moves every rendered venv.
    """
    assert family_venv(VERSION) == FAMILY_VENV
    assert f'python install -q --no-config {VERSION} ' in FAMILY_VENV
    assert f'venv -q --no-config --clear --managed-python --python {VERSION}' in FAMILY_VENV
    moved = family_venv('3.99')
    assert moved != FAMILY_VENV
    assert '--python 3.99' in moved
    assert VERSION not in moved
    assert ambient_venvs(FAMILY_VENV + ' "$RUNNER_TEMP/door"') == [], 'its own uv bootstrap is the one allowed'


@pytest.mark.parametrize(
    ('workflow', 'ambient'),
    [
        ({'run': 'python3 -I -m venv "$RUNNER_TEMP/door"'}, ['python3 -I -m venv "$RUNNER_TEMP/door"']),
        ([{'steps': [{'run': 'x\npython3 -m venv d && y'}]}], ['python3 -m venv d && y']),
        ({'run': 'python3 -I -m venv "$RUNNER_TEMP/uv-boot"'}, []),
        ({'run': 'python -m venv .smoke'}, []),  # an interpreter its job provisioned (the wheels smoke)
    ],
)
def test_every_ambient_venv_line_is_read_at_any_depth(workflow: object, ambient: list[str]) -> None:
    assert ambient_venvs(workflow) == ambient


def test_a_rendered_venv_on_the_runner_s_python3_is_named(tmp_path: Path) -> None:
    root = _repo(tmp_path / 'consumer')
    write(root)
    _workflow(root, 'python3 -I -m venv "$RUNNER_TEMP/door"')
    with pytest.raises(ForeignPython, match=r"makes a venv on the runner's python3"):
        assert_the_family_python(root=root)
    _workflow(root, FAMILY_VENV + ' "$RUNNER_TEMP/door"')
    assert_the_family_python(root=root)

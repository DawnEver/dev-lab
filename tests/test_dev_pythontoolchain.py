"""THE FAMILY PYTHON (user ruling 2026-11-27, dev-lab #1045): declared once, rendered and judged everywhere it reaches.

Every arm is driven through the consumer body (:func:`~dev_lab.dev.famtests.pythontoolchain.assert_the_family_python`)
against a planted repo, each paired with the planted wrong truth it must report; the live arm judges this checkout.
"""

from __future__ import annotations

import json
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
    REQUIRES_PYTHON,
    RUNNER_PYTHON,
    RUNNER_SYNC_FLAGS,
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


def test_a_runner_installs_the_one_exact_interpreter_its_job_names_uv_managed_on_every_os() -> None:
    """dev-lab tests/base@macos 2026-12-17: Homebrew's python@3.14 resolved 3.14.10 on three shards and 3.14.11 on one.

    A rendered workflow asks for the exact patch its job names in :data:`PATCH_ENV` (ci.yml's ``parts`` job resolves
    it once for every shard), else the family minor, and takes it uv-managed on every OS: on macOS too, whose
    Homebrew interpreter moved with the runner image. uv's standalone build carries the Aqua Tk 9.0 a capture needs
    (measured 2026-12-17 on cpython-3.14.10+20261026-aarch64-apple-darwin), so no OS needs another provider.
    """
    assert f"${{{{ env.{PATCH_ENV} || '{VERSION}' }}}}" == RUNNER_PYTHON
    assert f'--python {RUNNER_PYTHON} --managed-python' == RUNNER_SYNC_FLAGS
    assert f'uv python install {RUNNER_PYTHON}' == MACOS_PROVISION
    assert 'brew' not in RUNNER_SYNC_FLAGS + MACOS_PROVISION, 'no runner-image interpreter: its patch drifts'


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
    _workflow(root, f'uv sync --frozen {RUNNER_SYNC_FLAGS} --extra test')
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
        ({'run': f'uv sync --frozen {RUNNER_SYNC_FLAGS}'}, []),
        ({'run': f'uv sync --frozen {SYNC_FLAGS}'}, [f'uv sync --frozen {SYNC_FLAGS}']),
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

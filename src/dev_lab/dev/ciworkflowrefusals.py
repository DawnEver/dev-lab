"""What a rendered CI workflow may not do, refused at render -- split from ciworkflows at the module-size band.

ALL-EXTRAS-REFUSED (a sync of every extra), MACOS-INTERPRETER (a sync onto an interpreter nobody provisioned) and
AMBIENT-PYTHON (a venv on the runner's own ``python3``), with the placeholders their doors name; :func:`toolchains`
renders every family-toolchain placeholder (the interpreter's and the Rust channel's), after :func:`pinned` rendered
the interpreter's in each job naming the exact patch a part row runs.
"""

from __future__ import annotations

import re
from typing import Any, Final, cast

from dev_lab.dev.pythontoolchain import (
    FAMILY_VENV,
    MACOS_PROVISION,
    PATCH_ENV,
    PATCH_GUARD,
    PATCH_MACOS_PROVISION,
    PATCH_SYNC_FLAGS,
    SYNC_FLAGS,
    UV_BOOT,
    ambient_venvs,
)
from dev_lab.dev.rusttoolchain import CHANNEL

__all__ = [
    'MACOS_PLACEHOLDER',
    'PYTHON_PLACEHOLDER',
    'RUST_CHANNEL_PLACEHOLDER',
    'VENV_PLACEHOLDER',
    'pinned',
    'refuse_ambient_venv',
    'refuse_everything',
    'refuse_foreign_python',
    'toolchains',
]

#: In any base or layer string, the family interpreter's sync flags (:data:`SYNC_FLAGS`, :func:`pinned`), at render.
PYTHON_PLACEHOLDER: Final = '@python@'
#: In any base or layer string, the step installing the macOS interpreter (:data:`MACOS_PROVISION`), at render.
MACOS_PLACEHOLDER: Final = '@macos-python@'
#: In any base or layer string, the command prefix making a venv on the family interpreter (:data:`FAMILY_VENV`).
VENV_PLACEHOLDER: Final = '@family-venv@'
#: In any base or layer string, the family Rust toolchain (:data:`dev_lab.dev.rusttoolchain.CHANNEL`), at render.
RUST_CHANNEL_PLACEHOLDER: Final = '@rust-channel@'


def toolchains(text: str) -> str:
    """*text* with every family-toolchain placeholder rendered (interpreter flags, venv, macOS, Rust). PURE."""
    text = text.replace(PYTHON_PLACEHOLDER, SYNC_FLAGS).replace(VENV_PLACEHOLDER, FAMILY_VENV)
    return text.replace(MACOS_PLACEHOLDER, MACOS_PROVISION).replace(RUST_CHANNEL_PLACEHOLDER, CHANNEL)


#: The step a job naming :data:`PATCH_ENV` runs first (:func:`pinned`).
_GUARD_STEP: Final = {'name': 'The interpreter the parts job resolved', 'shell': 'bash', 'run': PATCH_GUARD}


def _patched(value: object) -> object:
    """*value* with the interpreter's placeholders rendered as the exact patch :data:`PATCH_ENV` names. PURE."""
    if isinstance(value, str):
        return value.replace(PYTHON_PLACEHOLDER, PATCH_SYNC_FLAGS).replace(MACOS_PLACEHOLDER, PATCH_MACOS_PROVISION)
    if isinstance(value, dict):
        return {key: _patched(item) for key, item in cast('dict[str, object]', value).items()}
    if isinstance(value, list):
        return [_patched(item) for item in cast('list[object]', value)]
    return value


def _pinned(job: dict[str, Any]) -> bool:
    return PATCH_ENV in job.get('env', {})


def pinned(workflow: dict[str, Any]) -> dict[str, Any]:
    """*workflow* with each job naming :data:`PATCH_ENV` (a part row) on exactly that patch. PURE.

    Its interpreter placeholders render as :data:`PATCH_SYNC_FLAGS` and :data:`PATCH_MACOS_PROVISION` -- no fallback
    to the minor -- and :data:`PATCH_GUARD` runs first, so an empty patch fails the row by name before any step reads
    it (dev-lab tests/base@macos 2026-12-17: one run's shards resolved two patches). Every other job is untouched.
    """
    if 'jobs' not in workflow:
        return workflow
    jobs = {
        name: {**job, 'steps': [_GUARD_STEP, *cast('list[Any]', _patched(job['steps']))]}
        if _pinned(job) and 'steps' in job
        else job
        for name, job in workflow['jobs'].items()
    }
    return {**workflow, 'jobs': jobs}


#: A sync line installing every extra -- the over-install the per-need declaration ends (user, 2026-11-20).
_EVERYTHING: Final = re.compile(r'\buv sync\b[^\n]*(--all-extras|--extra[ =]all\b)')


def refuse_everything(workflow: object, origin: str) -> None:
    """ALL-EXTRAS-REFUSED: no rendered step syncs every extra; the repo declares extras and needs instead."""
    if isinstance(workflow, str):
        if _EVERYTHING.search(workflow):
            msg = (
                f'{origin}: ALL-EXTRAS-REFUSED -- {workflow!r} syncs every extra; declare [tool.dev_lab.dep] extras '
                '(every environment) and needs (need -> extra), and sync the part with `depneeds flags`'
            )
            raise ValueError(msg)
    elif isinstance(workflow, dict):
        for item in workflow.values():
            refuse_everything(item, origin)
    elif isinstance(workflow, list):
        for item in workflow:
            refuse_everything(item, origin)


def refuse_foreign_python(workflow: dict[str, Any], origin: str) -> None:
    """MACOS-INTERPRETER (dev-lab #1105): every job that syncs installs the macOS interpreter first and syncs onto it.

    A job's first ``uv sync`` must follow a step running :data:`MACOS_PROVISION`, and every sync must carry
    :data:`SYNC_FLAGS` -- in a job naming :data:`PATCH_ENV`, :data:`PATCH_MACOS_PROVISION` and
    :data:`PATCH_SYNC_FLAGS` (:func:`pinned`); otherwise a macOS runner would sync onto an interpreter nobody
    provisioned.
    """
    for job_name, job in workflow.get('jobs', {}).items():
        runs = [str(step.get('run', '')) for step in job.get('steps', [])]
        syncs = [at for at, run in enumerate(runs) if 'uv sync' in run]
        flags, provision = (PATCH_SYNC_FLAGS, PATCH_MACOS_PROVISION) if _pinned(job) else (SYNC_FLAGS, MACOS_PROVISION)
        door = (
            f"use `{PYTHON_PLACEHOLDER}` and `{MACOS_PLACEHOLDER}` (the base's `setup` steps); a repo's "
            '[tool.dev_lab.ci._steps] list replaces the base one whole, so it keeps both steps'
        )
        if syncs and not any(provision in run for run in runs[: syncs[0]]):
            msg = f'{origin} job {job_name}: MACOS-INTERPRETER -- no step installs it before it syncs; {door}'
            raise ValueError(msg)
        if bad := [runs[at] for at in syncs if flags not in runs[at]]:
            msg = f'{origin} job {job_name}: MACOS-INTERPRETER -- {bad[0]!r} syncs without the family flags; {door}'
            raise ValueError(msg)


def refuse_ambient_venv(workflow: dict[str, Any], origin: str) -> None:
    """AMBIENT-PYTHON: no rendered step makes a venv on the runner's own ``python3``, whose minor is the host's.

    A data repo's check door did (2026-11-29): its light runner's ``python3`` was older than dev-lab's
    ``requires-python``, so installing dev-lab failed every PR in seconds. :data:`VENV_PLACEHOLDER` is the door.
    """
    if bad := ambient_venvs(workflow):
        msg = (
            f"{origin}: AMBIENT-PYTHON -- {bad[0].strip()!r} makes a venv on the runner's python3; write "
            f'`{VENV_PLACEHOLDER} "<dir>"` (the family Python, pythontoolchain.FAMILY_VENV) and run uv as '
            f'{UV_BOOT}'
        )
        raise ValueError(msg)

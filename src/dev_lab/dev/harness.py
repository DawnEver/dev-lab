"""THE HARNESS CONTEXT: dev-lab's one ENV-IS-READ-ONCE entry, where the process environment is read.

Family policy 2026-11-25 (v1-migration D67/D68): a fact an external system offers only as an environment variable
(class B) is read at ONE entry and turned into a typed record at once; host and scheduler facts are lab-commons',
the agent harness's context is dev-lab's, and it is this module (``[tool.dev_lab.env] entry``). Nothing read here
may change a numeric result. Three doors, and no fourth:

* :func:`context` -- the typed :class:`Harness` record of the facts dev-lab reads by NAME: which agent project
  directory a hook runs for, which machine a forge claim names, who ran a door, which interpreter uv is told to use;
* :func:`actions_run` -- the typed :class:`ActionsRun` record of the CI run a job executes in, which a status it
  posts links (``''`` outside a run, so the link is simply absent);
* :func:`child_env` -- the environment a child process inherits, with overlays applied and keys dropped: passing
  the environment through is not reading a value from it.

A value that changes a result or a behavior (class A) is configuration, and a test switch (class C) a pytest
option; neither is added here, because this module would then be the laundering door the rule exists to close.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = [
    'ACTIONS_RUN_ENVS',
    'ANTIGRAVITY_APP_DATA_DIR_ENV',
    'CLAUDE_CONFIG_ENV',
    'CODEX_HOME_ENV',
    'MACHINE_ENV',
    'PROJECT_DIR_ENV',
    'PYTHON_ENV',
    'ROLE_CHECKOUT_ENV',
    'SEAT_ENV',
    'SHARD_ENV',
    'SUDO_USER_ENV',
    'USER_ENVS',
    'UV_PYTHON_ENV',
    'ActionsRun',
    'Harness',
    'actions_run',
    'cargo_jobs',
    'child_env',
    'context',
    'enter_project',
    'in_slurm_job',
    'item_ids',
    'shard',
]

#: The agent harness's project directory (Claude Code sets it for every hook).
PROJECT_DIR_ENV: Final = 'CLAUDE_PROJECT_DIR'
#: The agent harness's own configuration, the Codex home and the Antigravity app data directory.
CLAUDE_CONFIG_ENV: Final = 'CLAUDE_CONFIG_DIR'
CODEX_HOME_ENV: Final = 'CODEX_HOME'
ANTIGRAVITY_APP_DATA_DIR_ENV: Final = 'ANTIGRAVITY_APP_DATA_DIR'
#: The machine name a harness declares for its forge claims, over the host name.
MACHINE_ENV: Final = 'HARNESS_MACHINE'
#: The seat of the task ledger a shell speaks as (``mail send`` / ``inbox`` without ``--from`` / ``--seat``).
SEAT_ENV: Final = 'LAB_SEAT'
#: The producer's shard of a part split across runners, ``<i>/<N>`` (D179, :mod:`dev_lab.dev.partshards`).
SHARD_ENV: Final = 'DEV_LAB_SHARD'
#: The account that ran a door under ``sudo``.
SUDO_USER_ENV: Final = 'SUDO_USER'
#: The interpreter request every uv this process starts inherits (:mod:`dev_lab.dev.uvpin` judges it).
UV_PYTHON_ENV: Final = 'UV_PYTHON'
#: THE INTERPRETER HANDSHAKE. ``githooks.run_hook`` (and any tool spawning git) exports this variable and a
#: shipped script that needs
#: this package reads it: a bash hook cannot recover ``sys.executable``, and guessing one from
#: ``PATH`` would let an ImportError be reported as a policy refusal. Named here, once, because the
#: dispatcher that sets it and the script that reads it must agree, and a second spelling of the
#: name is how they stop agreeing.
PYTHON_ENV: Final = 'LAB_PYTHON'
#: THE ROLE HANDSHAKE. ``deploy-fleet --at-integration`` runs its child in a detached kit worktree whose branch names
#: no task, and passes the checkout its own task is proven by under this name. It names a PATH only: the child reads
#: the task from that checkout's branch and still verifies a signed, unexpired grant for it
#: (:mod:`dev_lab.dev.hpcaccount.session`), so it can claim nothing the parent's checkout does not already prove.
ROLE_CHECKOUT_ENV: Final = 'DEV_LAB_ROLE_CHECKOUT'

#: The login name, as POSIX then Windows spell it.
USER_ENVS: Final = ('USER', 'USERNAME')
#: The GitHub Actions run a job executes in, as the runner names it: server, ``owner/repo``, run id.
ACTIONS_RUN_ENVS: Final = ('GITHUB_SERVER_URL', 'GITHUB_REPOSITORY', 'GITHUB_RUN_ID')


@dataclass(frozen=True, slots=True)
class ActionsRun:
    """The Actions run a job executes in; ``''`` where the runner does not say (outside a run)."""

    server_url: str = ''
    repository: str = ''
    run_id: str = ''

    @property
    def url(self) -> str:
        """The run's web URL, ``''`` unless the runner named all three."""
        parts = (self.server_url, self.repository, self.run_id)
        return '{}/{}/actions/runs/{}'.format(*parts) if all(parts) else ''


def actions_run(env: Mapping[str, str] | None = None) -> ActionsRun:
    """The :class:`ActionsRun` record of *env* (default: this process's environment, read now)."""
    env = os.environ if env is None else env
    return ActionsRun(*(env.get(name, '') for name in ACTIONS_RUN_ENVS))


def cargo_jobs(env: Mapping[str, str] | None = None) -> int | None:
    """The job count ``CARGO_BUILD_JOBS`` names in *env* (default: this process's), or ``None`` when no positive one."""
    named = (os.environ if env is None else env).get('CARGO_BUILD_JOBS', '')
    return int(named) if named.isdigit() and int(named) > 0 else None


def shard(env: Mapping[str, str] | None = None) -> str:
    """The ``<i>/<N>`` shard *env* (default: this process's) names, ``''`` outside a sharded part."""
    return (os.environ if env is None else env).get(SHARD_ENV, '')


def in_slurm_job(env: Mapping[str, str] | None = None) -> bool:
    """Whether *env* (default: this process's) is a Slurm job's, whose scheduler holds it to what it asked for."""
    return bool((os.environ if env is None else env).get('SLURM_JOB_ID'))


def item_ids(env: Mapping[str, str] | None = None) -> frozenset[str] | None:
    """The test ids a cluster run handed this pytest process, one item of its hundred; ``None`` outside one."""
    from lab_commons.hpc.pytest_item import IDS_ENV  # noqa: PLC0415

    listed = (os.environ if env is None else env).get(IDS_ENV)
    return frozenset(json.loads(Path(listed).read_text(encoding='utf-8'))) if listed else None


@dataclass(frozen=True, slots=True)
class Harness:
    """The harness facts dev-lab reads by name; ``''`` where the environment does not say."""

    project_dir: str = ''
    claude_config_dir: str = ''
    codex_home: str = ''
    antigravity_app_data_dir: str = ''
    machine: str = ''
    user: str = ''
    sudo_user: str = ''
    uv_python: str = ''
    lab_python: str = ''
    role_checkout: str = ''
    seat: str = ''
    #: The agent harness this process runs under: ``claude``, ``codex``, ``agy`` or ``shell`` (:func:`agent_of`).
    agent: str = 'shell'


def context(env: Mapping[str, str] | None = None) -> Harness:
    """The :class:`Harness` record of *env* (default: this process's environment, read now)."""
    env = os.environ if env is None else env
    return Harness(
        project_dir=env.get(PROJECT_DIR_ENV, ''),
        claude_config_dir=env.get(CLAUDE_CONFIG_ENV, ''),
        codex_home=env.get(CODEX_HOME_ENV, ''),
        antigravity_app_data_dir=env.get(ANTIGRAVITY_APP_DATA_DIR_ENV, ''),
        machine=env.get(MACHINE_ENV, '').strip(),
        user=next((value for name in USER_ENVS if (value := env.get(name, ''))), ''),
        sudo_user=env.get(SUDO_USER_ENV, ''),
        uv_python=env.get(UV_PYTHON_ENV, '').strip(),
        lab_python=env.get(PYTHON_ENV, '').strip(),
        role_checkout=env.get(ROLE_CHECKOUT_ENV, '').strip(),
        seat=env.get(SEAT_ENV, '').strip(),
        agent=agent_of(env),
    )


def agent_of(env: Mapping[str, str]) -> str:
    """The agent harness *env* belongs to, read from the variables each one sets; ``shell`` when none."""
    if env.get('CLAUDECODE'):
        return 'claude'
    if any(k.startswith('CODEX_') for k in env):
        return 'codex'
    if any(k.startswith(('ANTIGRAVITY', 'AGY_')) for k in env):
        return 'agy'
    return 'shell'


def enter_project(root: str) -> None:
    """Make *root* this process's session checkout (:attr:`Harness.project_dir`).

    The resident hook service, one process serving every checkout, names each call's checkout here before the
    dispatcher and its rows read it.
    """
    os.environ[PROJECT_DIR_ENV] = root


def child_env(*overlays: Mapping[str, str], drop: Iterable[str] = ()) -> dict[str, str]:
    """The environment a child inherits from this process: *drop* removed, then each of *overlays* applied in order."""
    dropped = frozenset(drop)
    out = {name: value for name, value in os.environ.items() if name not in dropped}
    for overlay in overlays:
        out.update(overlay)
    return out

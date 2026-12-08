"""A GITEA REPO IS RELOCKED BY ITS OPS HOST (user ruling D139): the ``[ops.relock]`` duty, never a Gitea workflow.

The family binds ``[roles.gitea] relock = { host = "<name>" }`` (:mod:`dev_lab.dev.roles`); that host's
``[ops.relock] repos`` lists the repos it relocks, and the config-source check holds the list to the binding
(:func:`dev_lab.ops.configcheck.check_roles`). Each pass (the hourly timer, :mod:`dev_lab.ops.install`), per repo:

* fetches the host's clone (:func:`dev_lab.ops.clones.sync`, made on first use) with the promote credential -- the
  host's one forge identity, which the clone's own ``credential.helper`` hands both git and the forge client;
* checks out ``origin/<integration>`` in a fresh worktree under ``[ops] home`` and the family temp prefix;
* runs the SAME verb the GitHub ``relock.yml`` job runs, ``python -m dev_lab.dev.relock --root <checkout>``, bounded
  by :data:`TIMEOUT_S`: it relocks lock-only, pushes :data:`dev_lab.dev.relock.BRANCH` with a lease, opens or edits
  the rolling pull request, and sounds the ``relock`` drift alarm on a failure or a silent relock;
* removes the checkout.

The verb runs with the promote credential in its environment (:func:`credential_overlay`), not only in the clone's
config: ``uv lock`` fetches a private git dependency on the same forge from uv's own cache, where the
clone's ``credential.helper`` is not read -- forge-a1 2026-12-07, every resolution of v1 ended in ``could not read
Username ... terminal prompts disabled``.

A failed pass is an alert naming what the verb said (:func:`dev_lab.ops.hostverbs.relock_verb`); one failing repo
never stops the next.

The verb's renderers read the repo's roles from the family layer (:func:`dev_lab.dev.roles.roles_of`), yet an ops
host holds no rendered machine file: the layer is the file ``[ops.config] family`` puts at ``to``. The verb's
environment points lab-commons at a machine file naming exactly that layer (:func:`family_overlay`), so the render
reads the one roles table a workstation reads -- never a copied one.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.config import CONFIG_ENV, FAMILY_TABLE
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.ops.clones import CloneUnusable, declared, git, read_only_helper, sync
from dev_lab.ops.config import OpsConfig, repo_name

__all__ = ['TIMEOUT_S', 'Outcome', 'credential_overlay', 'family_overlay', 'run']

#: The bound on one repo's relock: twice the door's own (:data:`dev_lab.dev.relock.DOOR_TIMEOUT_S`).
TIMEOUT_S: Final = 3600.0
#: The committer the relock commit names (the push identity is the credential's).
_IDENTITY: Final = (('user.name', 'relock'), ('user.email', 'relock@localhost'))
#: How much of what a failing verb said an alert carries.
_TAIL: Final = 600


@dataclass(frozen=True)
class Outcome:
    """One repo's pass: ``relocked`` (the verb exited 0, whatever it carried) or ``failed``, with what was said."""

    repo: str
    state: str
    detail: str = ''


#: The relock verb: its interpreter arguments and the checkout -> its exit and what it said.
Relock = Callable[[list[str], Path], tuple[int, str]]


def credential_overlay(credentials: str) -> dict[str, str]:
    """The environment overlay giving every git a child starts ``credential.helper`` reading *credentials*.

    Git's ``GIT_CONFIG_COUNT`` keys, so a git anywhere -- uv's cache included -- authenticates as the promote identity;
    the helper is :func:`~dev_lab.ops.clones.read_only_helper`, so no git ever writes or locks beside the file.
    """
    return {
        'GIT_CONFIG_COUNT': '1',
        'GIT_CONFIG_KEY_0': 'credential.helper',
        'GIT_CONFIG_VALUE_0': read_only_helper(credentials),
    }


def family_overlay(family: str, held: Path) -> dict[str, str]:
    """The environment overlay pointing lab-commons at the family file *family*: a machine file in *held* naming it.

    Empty when *family* is empty (the host declares no ``[ops.config] family``): the render then refuses naming
    the missing layer (:class:`dev_lab.dev.roles.Unbound`).
    """
    if not family:
        return {}
    machine = held / 'relock-machine.toml'
    machine.write_text(f'[{FAMILY_TABLE}]\nsource = {json.dumps(family)}\n', encoding='utf-8')
    return {CONFIG_ENV: str(machine)}


def _verb(python: str, overlay: dict[str, str]) -> Relock:
    def relock(argv: list[str], tree: Path) -> tuple[int, str]:
        try:
            done = _door.run([python, *argv], cwd=tree, capture_output=True, text=True, encoding='utf-8',
                             check=False, timeout=TIMEOUT_S, env_set=overlay)  # fmt: skip
        except subprocess.TimeoutExpired:
            return 124, f'timed out after {TIMEOUT_S:.0f} s'
        return done.returncode, '\n'.join(part for part in (done.stdout.strip(), done.stderr.strip()) if part)

    return relock


def _one(config: OpsConfig, url: str, credentials: str, relock: Relock) -> Outcome:
    name = repo_name(url)
    try:
        sync(config, url, credentials=credentials)
        root, policy = declared(config, url)
    except CloneUnusable as unusable:
        return Outcome(name, 'failed', str(unusable))
    tip = git(root, 'rev-parse', '--verify', '--quiet', f'origin/{policy.integration}').stdout.strip()
    if not tip:
        return Outcome(name, 'failed', f'origin/{policy.integration} does not resolve')
    for key, value in _IDENTITY:
        git(root, 'config', key, value)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}relock-', dir=config.home) as held:
        tree = Path(held) / name
        added = git(root, 'worktree', 'add', '--detach', str(tree), tip)
        if added.returncode != 0:
            return Outcome(name, 'failed', f'checkout of {tip[:12]}: {added.stderr.strip()}')
        try:
            code, said = relock(['-I', '-m', 'dev_lab.dev.relock', '--root', str(tree)], tree)
        finally:
            git(root, 'worktree', 'remove', '--force', '--force', str(tree))
            git(root, 'worktree', 'prune')
    if code != 0:
        return Outcome(name, 'failed', f'relock exit {code}: {_cause_first(said)}')
    return Outcome(name, 'relocked', said.splitlines()[-1] if said else '')


def _cause_first(said: str) -> str:
    """What a failing verb *said*, cause first: its ``relock failed`` line (else its first error line), then the tail.

    The verb ends with the drift alarm, so a tail alone cut the RelockFailed cause off (forge-a1, 2026-12-07).
    """
    lines = said.splitlines()
    failed = next((line for line in lines if 'title=relock failed::' in line), '')
    cause = failed.partition('::')[2].partition('::')[2] if failed else ''
    cause = cause or next((line for line in lines if 'error' in line.lower() or 'Failed' in line), '')
    tail = said[-_TAIL:]
    return f'{cause.strip()} -- tail: {tail}' if cause and cause not in tail else tail


def run(config: OpsConfig, *, relock: Relock | None = None) -> list[Outcome]:
    """Relock every ``[ops.relock]`` repo, one line each; a failure in one never stops the next."""
    if config.relock is None or config.promote is None:
        msg = f'{config.path} enables no [ops.relock]'
        raise ValueError(msg)
    family = config.config_source.family.get('to', '') if config.config_source is not None else ''
    config.home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}relock-family-', dir=config.home) as held:
        overlay = {**credential_overlay(config.promote.credentials), **family_overlay(family, Path(held))}
        verb = _verb(config.python, overlay) if relock is None else relock
        outcomes = [_one(config, url, config.promote.credentials, verb) for url in config.relock.repos]
    for outcome in outcomes:
        emit(f'[ops relock] {outcome.repo}: {outcome.state} {outcome.detail}'.rstrip())
    return outcomes

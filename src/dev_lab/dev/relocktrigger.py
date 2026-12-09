"""THE LOCK-LAG FAILURE TRIGGERS THE RELOCK (user ruling D79): a stale lock is relocked by the box, never a hand PR.

Relocking every family repo to the current dev-lab / lab-commons is a default duty of every box, never a per-PR
task. So where the family's ``lock/lag`` reading (:func:`dev_lab.dev.locklag.floating_lag` at
:data:`~dev_lab.dev.locklag.LAG_WINDOW`) finds ``origin/<integration>:uv.lock`` outside its window, the SAME tick
triggers the relock through the existing door -- it never relocks itself and never opens a pull request:

* the door is the bound executor's ONE verb (:mod:`dev_lab.dev.relock`): for a GitHub repo (``relock = "ci"``,
  D129) the rendered ``relock.yml``, started by ``workflow_dispatch`` on the integration branch; it rewrites the ONE
  rolling :data:`~dev_lab.dev.relock.BRANCH` in place (force-with-lease) and opens or edits its one pull request;
* a relock already IN FLIGHT (a ``relock.yml`` run queued or running) is said, never duplicated; a run that
  started within :data:`SETTLE` already answered this lag (its rolling pull request waits to land, or the door
  alarmed its failure), so it is said too;
* a Gitea repo (``relock = "host"``, D139) relocks on its ops host's hourly ``[ops.relock]`` duty, which a tick
  cannot start from here: said, naming that duty.

ONE TRIGGER PER REPO AT A TIME. Every box's ``forge serve`` runs the step on the repo's elected poller only
(:mod:`dev_lab.dev.forgepoller`, the lease on the forge -- the one thing boxes share), the break-glass tick runs it
over every served repo (:mod:`dev_lab.ops.relockwatch`), and both read the forge's run list before they dispatch:
a dispatch is itself a queued run the next reader sees. ``relock.yml``'s ``concurrency`` group serializes whatever
two readers race into, and the door's lease and :func:`~dev_lab.dev.relock.carried` make a second run a no-op.

Every tick says ONE line: what was triggered, or why not (:func:`step`).
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

import lab_commons.launch as _door

from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.lockcheck import UNRESOLVED
from dev_lab.dev.locklag import LAG_WINDOW, floating_lag
from dev_lab.dev.relock import BRANCH
from dev_lab.dev.roles import CI, RELOCK, roles_at

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['SETTLE', 'WORKFLOW', 'ClientExecutor', 'Executor', 'Run', 'late', 'step', 'trigger']

#: The relock workflow GitHub runs (D129); the trigger dispatches it.
WORKFLOW: Final = 'relock.yml'
#: A run started this recently already answered the lag: its rolling pull request waits to land.
SETTLE: Final = timedelta(minutes=30)
#: The GitHub Actions run states of a run not yet finished.
_ACTIVE: Final = frozenset({'queued', 'in_progress', 'waiting', 'requested', 'pending'})
_GIT: Final = shutil.which('git') or 'git'


@dataclass(frozen=True)
class Run:
    """One listed run of the relock workflow: when it was created (epoch seconds), and whether it is unfinished."""

    created: float
    active: bool


class Executor(Protocol):
    """The relock executor's two calls on a repository: its run list and the one dispatch."""

    def workflow_runs(self, workflow: str) -> Sequence[Run]:
        """The newest runs of *workflow*, newest first; empty when none is listed."""
        ...

    def dispatch(self, workflow: str, ref: str) -> None:
        """Start *workflow* on *ref* (``workflow_dispatch``); raises ``OSError`` when the forge refuses."""
        ...


def runs_of(client: Client, workflow: str) -> list[Run]:
    """The newest runs of *workflow* on *client*'s repository (GitHub Actions), newest first."""
    answer: Any = client.call('GET', f'{client.repo}/actions/workflows/{workflow}/runs?per_page=5')
    body = cast('dict[str, Any]', answer) if isinstance(answer, dict) else {}
    listed: list[dict[str, Any]] = body.get('workflow_runs', [])
    return [
        Run(datetime.fromisoformat(one['created_at']).timestamp(), one.get('status') in _ACTIVE)
        for one in listed
        if one.get('created_at')
    ]


class ClientExecutor:
    """:class:`Executor` over the family forge client (GitHub Actions)."""

    def __init__(self, client: Client) -> None:
        """Dispatch and list through *client*."""
        self._client = client

    def workflow_runs(self, workflow: str) -> Sequence[Run]:
        """:func:`runs_of`."""
        return runs_of(self._client, workflow)

    def dispatch(self, workflow: str, ref: str) -> None:
        """``workflow_dispatch`` *workflow* on *ref* (the identity needs ``actions: write``)."""
        self._client.call('POST', f'{self._client.repo}/actions/workflows/{workflow}/dispatches', {'ref': ref})


def _stamp(epoch: float) -> str:
    return f'{datetime.fromtimestamp(epoch, UTC):%Y-%m-%d %H:%M} UTC'


def late(found: Sequence[str]) -> list[str]:
    """The ``lock/lag`` sentences that are a lag; an :data:`UNRESOLVED` line is no lag to relock."""
    return [one for one in found if not one.startswith(UNRESOLVED)]


def trigger(executor: Executor, integration: str, now: float) -> tuple[bool, str]:
    """Dispatch the relock on *integration* unless one is in flight or just ran; ``(triggered, the line said)``."""
    try:
        runs = list(executor.workflow_runs(WORKFLOW))
    except (OSError, ValueError) as unread:
        return False, f'the {WORKFLOW} runs could not be read, nothing triggered: {unread}'
    if active := [one for one in runs if one.active]:
        started = _stamp(max(one.created for one in active))
        return False, f'a relock is in flight ({WORKFLOW} run queued at {started}): not duplicated'
    newest = max((one.created for one in runs), default=None)
    if newest is not None and now - newest < SETTLE.total_seconds():
        return False, f'{WORKFLOW} ran at {_stamp(newest)}: its {BRANCH} pull request carries it, waiting to land'
    try:
        executor.dispatch(WORKFLOW, integration)
    except (OSError, ValueError) as refused:
        return False, f'could not trigger {WORKFLOW} on {integration}: {refused}'
    return True, f'triggered {WORKFLOW} on {integration}: the rolling {BRANCH} is rewritten in place'


def _lock_at(root: Path, ref: str) -> str:
    done = _door.run([_GIT, '-C', str(root), 'show', f'{ref}:uv.lock'], capture_output=True, text=True,
                     encoding='utf-8', check=False, timeout=120)  # fmt: skip
    if done.returncode != 0:
        msg = f'{ref}:uv.lock cannot be read: {done.stderr.strip()}'
        raise ValueError(msg)
    return done.stdout


def step(
    root: Path,
    client: Client,
    *,
    say: Callable[[str], None],
    now: datetime,
    lag: Callable[[str, timedelta], tuple[str, ...]] = floating_lag,
    executor: Callable[[Client], Executor] = ClientExecutor,
) -> bool:
    """The poller's serve step over *root*'s fetched ``origin/<integration>``: one line said; whether it triggered."""
    try:
        integration = load_policy(root).integration
        found = late(lag(_lock_at(root, f'origin/{integration}'), LAG_WINDOW))
        kind = roles_at(root).kind(RELOCK)
    except (OSError, ValueError, subprocess.SubprocessError) as unread:
        say(f'[relock] the lock/lag reading did not run: {unread}')
        return False
    if not found:
        say(f'[relock] {integration} uv.lock is within lock/lag: nothing to relock')
        return False
    if kind != CI:
        say(f'[relock] {found[0]}; relock = "{kind}": its bound executor relocks it ([ops.relock] hourly), '
            'not triggerable from this tick')  # fmt: skip
        return False
    triggered, said = trigger(executor(client), integration, now.timestamp())
    say(f'[relock] {found[0]}; {said}')
    return triggered


__provenance__ = ('original',)

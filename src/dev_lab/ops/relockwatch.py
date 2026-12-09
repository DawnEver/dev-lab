"""RELOCK-IS-CURRENT (PROPOSED): the break-glass tick relocks and alarms a served repo whose lock lags.

THE INCIDENT (2026-12-06). GitHub skipped every scheduled run of dev-lab's ``relock.yml`` after 12:12; its
``uv.lock`` fell 51.9 h behind lab-commons' integration line, every PR went red on ``lock/lag`` (window 8 h) and
nothing alerted: the drift census's silent-relock finding waits out the 2-day drift bound, and a red ``lock/lag``
is a status on a PR, never a channel.

ONE READING PER TICK, ON THE TICK THAT ALREADY SWEEPS EVERY SERVED REPO. :meth:`dev_lab.ops.breakglass.Server.tick`
calls :func:`watch` over ``[ops.breakglass] repos``. For each repo whose ``relock`` role is bound to ``ci`` (GitHub
Actions, D129) or ``host`` (an ops host's ``[ops.relock]`` duty, D139):

* its ``origin/<integration>:uv.lock`` is judged by THE ``lock/lag`` reading,
  :func:`dev_lab.dev.locklag.floating_lag` at :data:`~dev_lab.dev.locklag.LAG_WINDOW` -- never restated here;
* past the window it is ONE condition, alerted ONCE through the server's ``[alerts]`` path, naming what the tick did
  about it (below) and the door; recovery alerts once that it cleared.
  The condition is kept in ``<breakglass state>/relockwatch.json`` so an hourly tick never repeats it.

THE LAG TRIGGERS THE RELOCK (user ruling D79). For a GitHub repo, every tick the lock stands past the window
runs :func:`dev_lab.dev.relocktrigger.trigger` -- ``relock.yml`` dispatched on the integration branch through the
identity the host already holds (the GitHub App needs ``actions: write``), unless a run is in flight or just ran --
and says what it did in the tick's line and the condition's one alert. A Gitea repo relocks on its ops host (#1650):
its door is that host's duty and journal.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Protocol

from dev_lab.dev.locklag import LAG_WINDOW, floating_lag, hours
from dev_lab.dev.relocktrigger import WORKFLOW, Run, late, trigger
from dev_lab.dev.roles import CI, HOST
from dev_lab.ops.installunits import RELOCK_NOW

__all__ = ['STATE_FILE', 'WORKFLOW', 'RelockForge', 'watch']

#: The condition record, under the break-glass role's state directory.
STATE_FILE: Final = 'relockwatch.json'
#: The relock kinds this watch reads: GitHub Actions and an ops host's duty.
WATCHED: Final = frozenset({CI, HOST})

_CI_DOOR: Final = (
    'Door: the tick dispatches `relock.yml` on {integration} while the lock lags; read its newest run (Actions '
    'tab) and land the `pr/relock` PR it rolls.'
)
_HOST_DOOR: Final = (
    "Door: the ops host's `[ops.relock]` duty relocks this repo -- read its journal "
    f'(`{RELOCK_NOW}` runs it once by hand), then merge the `pr/relock` PR.'
)


class RelockForge(Protocol):
    """The reads and the one write the watch makes on a repository, as the break-glass identity."""

    def declaration(self, ref: str) -> str:
        """The ``pyproject.toml`` at *ref*."""
        ...

    def file_at(self, path: str, ref: str) -> str:
        """The text of *path* at *ref*; raises ``ValueError`` when it cannot be read."""
        ...

    def workflow_runs(self, workflow: str) -> Sequence[Run]:
        """The newest runs of *workflow*, newest first; empty when none is listed."""
        ...

    def dispatch(self, workflow: str, ref: str) -> None:
        """Start *workflow* on *ref* (``workflow_dispatch``); raises ``OSError`` when the forge refuses."""
        ...


def _stamp(epoch: float) -> str:
    return f'{datetime.fromtimestamp(epoch, UTC):%Y-%m-%d %H:%M} UTC'


def _load(state: Path) -> dict[str, dict[str, float]]:
    path = state / STATE_FILE
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def _save(state: Path, held: dict[str, dict[str, float]]) -> None:
    state.mkdir(parents=True, exist_ok=True)
    (state / STATE_FILE).write_text(json.dumps(held, indent=1, sort_keys=True), encoding='utf-8')


@dataclass(frozen=True)
class Repo:
    """One served repository the watch reads: its name, its relock kind and its forge."""

    name: str
    kind: str
    forge: RelockForge


def _cause(repo: Repo, integration: str, now: float) -> str:
    """What the tick did about *repo*'s lag: the relock triggered or why not (:func:`~.relocktrigger.trigger`)."""
    if repo.kind != CI:
        return 'relock runs as an ops host duty ([ops.relock], D139)'
    return trigger(repo.forge, integration, now)[1]


def watch(
    repos: Iterable[Repo],
    *,
    state: Path,
    now: float,
    alert: Callable[[str, str], object],
    integration_of: Callable[[RelockForge], str],
    lag: Callable[[str, timedelta], tuple[str, ...]] | None = None,
) -> list[str]:
    """Judge each repo's integration lock by ``lock/lag``; trigger its relock; alert a condition and its recovery once.

    One line each. A repo that cannot be read is said and keeps its recorded condition (an unreadable forge is no
    recovery).
    """
    lag = lag or floating_lag
    held = _load(state)
    lines: list[str] = []
    for repo in repos:
        if repo.kind not in WATCHED:
            continue
        try:
            integration = integration_of(repo.forge)
            found = late(lag(repo.forge.file_at('uv.lock', integration), LAG_WINDOW))
        except (OSError, ValueError) as unread:
            lines.append(f'[relockwatch] {repo.name}: unread: {unread}')
            continue
        if not found:
            if repo.name in held:
                del held[repo.name]
                alert(
                    f'relock current again: {repo.name}',
                    f'{repo.name} uv.lock on {integration} is within {hours(LAG_WINDOW)} of every floated line.',
                )
                lines.append(f'[relockwatch] {repo.name}: cleared')
            continue
        cause = _cause(repo, integration, now)
        if (kept := held.get(repo.name)) is not None:
            lines.append(f'[relockwatch] {repo.name}: still stale (alerted at {_stamp(kept["since"])}); {cause}')
            continue
        held[repo.name] = {'since': now}
        door = _CI_DOOR.format(integration=integration) if repo.kind == CI else _HOST_DOOR
        alert(f'RELOCK STALLED: {repo.name} uv.lock past lock/lag on {integration}', '\n'.join([*found, cause, door]))
        lines.append(f'[relockwatch] {repo.name}: alerted; {cause}')
    _save(state, held)
    return lines

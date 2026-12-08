"""RELOCK-IS-CURRENT (PROPOSED): the break-glass tick alarms when a served repo's relock stopped carrying its lock.

THE INCIDENT (2026-12-06). GitHub skipped every scheduled run of dev-lab's ``relock.yml`` after 12:12; its
``uv.lock`` fell 51.9 h behind lab-commons' integration line, every PR went red on ``lock/lag`` (window 8 h) and
nothing alerted: the drift census's silent-relock finding waits out the 2-day drift bound, and a red ``lock/lag``
is a status on a PR, never a channel.

ONE READING PER TICK, ON THE TICK THAT ALREADY SWEEPS EVERY SERVED REPO. :meth:`dev_lab.ops.breakglass.Server.tick`
calls :func:`watch` over ``[ops.breakglass] repos``. For each repo whose ``relock`` role is bound to ``ci`` (GitHub
Actions, D129) or ``host`` (an ops host's ``[ops.relock]`` duty, D139):

* its ``origin/<integration>:uv.lock`` is judged by THE ``lock/lag`` reading,
  :func:`dev_lab.dev.locklag.floating_lag` at :data:`~dev_lab.dev.locklag.LAG_WINDOW` -- never restated here;
* past the window it is ONE condition, alerted ONCE through the server's ``[alerts]`` path, naming the cause (the
  newest relock run, or "no run since <t>" when none is listed) and the door; recovery alerts once that it cleared.
  The condition is kept in ``<breakglass state>/relockwatch.json`` so an hourly tick never repeats it.

FALLBACK (GitHub). When the newest ``relock.yml`` run is older than twice its cron interval (read from the
workflow's one declaration, ``ci_base.toml``; :func:`cron_interval`), the host dispatches it ONCE per condition
(``workflow_dispatch`` on the integration branch, through the identity it already holds -- the GitHub App needs
``actions: write``) and says so in the alert. A Gitea repo already relocks on its ops host (#1650): its door is
that host's duty and journal.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Protocol

from dev_lab.dev import ciworkflows
from dev_lab.dev.lockcheck import UNRESOLVED
from dev_lab.dev.locklag import LAG_WINDOW, floating_lag, hours
from dev_lab.dev.roles import CI, HOST
from dev_lab.ops.installunits import RELOCK_NOW

__all__ = ['STATE_FILE', 'WORKFLOW', 'RelockForge', 'cron_interval', 'relock_interval', 'watch']

#: The relock workflow GitHub runs (D129) and the host dispatches as the fallback.
WORKFLOW: Final = 'relock.yml'
#: The condition record, under the break-glass role's state directory.
STATE_FILE: Final = 'relockwatch.json'
#: The relock kinds this watch reads: GitHub Actions and an ops host's duty.
WATCHED: Final = frozenset({CI, HOST})

_CI_DOOR: Final = (
    'Door: read the newest `relock.yml` run on {integration} (Actions tab); a scheduled run GitHub skipped is '
    'restarted by `workflow_dispatch` on {integration}; then merge the `pr/relock` PR it opens.'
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

    def workflow_runs(self, workflow: str) -> Sequence[float]:
        """When each run of *workflow* was created (epoch seconds), newest first; empty when none is listed."""
        ...

    def dispatch(self, workflow: str, ref: str) -> None:
        """Start *workflow* on *ref* (``workflow_dispatch``); raises ``OSError`` when the forge refuses."""
        ...


def cron_interval(cron: str) -> timedelta:
    """The interval a five-field *cron* fires at: ``*`` hours hourly, ``*/N`` every N hours, else daily."""
    fields = cron.split()
    if len(fields) != 5:  # noqa: PLR2004 -- a cron line has five fields
        msg = f'{cron!r} is not a five-field cron line'
        raise ValueError(msg)
    hour = fields[1]
    if hour == '*':
        return timedelta(hours=1)
    if hour.startswith('*/') and hour[2:].isdigit():
        return timedelta(hours=int(hour[2:]))
    return timedelta(days=1)


def relock_interval() -> timedelta:
    """The cron interval ``relock.yml`` declares in ``ci_base.toml`` -- the workflow's one declaration."""
    base = tomllib.loads((Path(ciworkflows.__file__).parent / 'ci_base.toml').read_text(encoding='utf-8'))
    return min(cron_interval(one['cron']) for one in base[WORKFLOW]['on']['schedule'])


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


def _cause(repo: Repo, integration: str, now: float, interval: timedelta, held: dict[str, float]) -> list[str]:
    """The cause lines of *repo*'s condition; a stalled GitHub relock is dispatched once (recorded in *held*)."""
    if repo.kind != CI:
        return ['relock runs as an ops host duty ([ops.relock], D139)', _HOST_DOOR]
    runs = repo.forge.workflow_runs(WORKFLOW)
    newest = max(runs, default=None)
    stalled = newest is None or now - newest > 2 * interval.total_seconds()
    if newest is None:
        lines = [f'no {WORKFLOW} run listed on the forge']
    else:
        lines = [f'no {WORKFLOW} run since {_stamp(newest)}' if stalled else f'last {WORKFLOW} run: {_stamp(newest)}']
    if stalled:
        if 'dispatched' in held:
            lines.append(f'the host dispatched {WORKFLOW} on {integration} at {_stamp(held["dispatched"])}')
        else:
            try:
                repo.forge.dispatch(WORKFLOW, integration)
            except (OSError, ValueError) as refused:
                lines.append(f'the host could not dispatch {WORKFLOW} on {integration}: {refused}')
            else:
                held['dispatched'] = now
                lines.append(f'no run within 2x its cron interval ({hours(2 * interval)}): the host dispatched '
                             f'{WORKFLOW} on {integration} now')  # fmt: skip
    lines.append(_CI_DOOR.format(integration=integration))
    return lines


def watch(
    repos: Iterable[Repo],
    *,
    state: Path,
    now: float,
    alert: Callable[[str, str], object],
    integration_of: Callable[[RelockForge], str],
    lag: Callable[[str, timedelta], tuple[str, ...]] | None = None,
    interval: timedelta | None = None,
) -> list[str]:
    """Judge each repo's integration lock by ``lock/lag``; alert a new condition and its recovery once; one line each.

    A repo that cannot be read is said and keeps its recorded condition (an unreadable forge is no recovery).
    """
    lag = lag or floating_lag
    held = _load(state)
    lines: list[str] = []
    for repo in repos:
        if repo.kind not in WATCHED:
            continue
        try:
            integration = integration_of(repo.forge)
            found = lag(repo.forge.file_at('uv.lock', integration), LAG_WINDOW)
        except (OSError, ValueError) as unread:
            lines.append(f'[relockwatch] {repo.name}: unread: {unread}')
            continue
        late = [one for one in found if not one.startswith(UNRESOLVED)] if found else []
        if not late:
            if repo.name in held:
                del held[repo.name]
                alert(
                    f'relock current again: {repo.name}',
                    f'{repo.name} uv.lock on {integration} is within {hours(LAG_WINDOW)} of every floated line.',
                )
                lines.append(f'[relockwatch] {repo.name}: cleared')
            continue
        if (kept := held.get(repo.name)) is not None:
            record: dict[str, float] = kept
            since = f'still stale (alerted at {_stamp(record["since"])})'
            if repo.kind == CI and 'dispatched' not in record:  # the run stalled after the condition was raised
                cause = _cause(repo, integration, now, interval or relock_interval(), record)
                if 'dispatched' in record:
                    alert(f'RELOCK STALLED: {repo.name} relock dispatched by the host', '\n'.join([*late, *cause]))
                    since += '; dispatched'
            lines.append(f'[relockwatch] {repo.name}: {since}')
            continue
        record = {'since': now}
        cause = _cause(repo, integration, now, interval or relock_interval(), record)
        held[repo.name] = record
        alert(f'RELOCK STALLED: {repo.name} uv.lock past lock/lag on {integration}', '\n'.join([*late, *cause]))
        lines.append(f'[relockwatch] {repo.name}: alerted')
    _save(state, held)
    return lines

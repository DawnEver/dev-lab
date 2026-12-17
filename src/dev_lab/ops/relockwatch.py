"""RELOCK-IS-CURRENT (PROPOSED): the break-glass tick alarms a served repo whose lock lags.

THE INCIDENT (2026-12-06). GitHub skipped every scheduled run of dev-lab's ``relock.yml`` after 12:12; its
``uv.lock`` fell 51.9 h behind lab-commons' integration line, every PR went red on ``lock/lag`` (window 8 h) and
nothing alerted: the drift census's silent-relock finding waits out the 2-day drift bound, and a red ``lock/lag``
is a status on a PR, never a channel. Since then every repo relocks on its ops host's hourly ``[ops.relock]`` duty
(user rulings D139, 2026-12-09: the ONE relock producer, :mod:`dev_lab.ops.relock`); ``relock.yml`` is retired.

ONE READING PER TICK, ON THE TICK THAT ALREADY SWEEPS EVERY SERVED REPO. :meth:`dev_lab.ops.breakglass.Server.tick`
calls :func:`watch` over ``[ops.breakglass] repos``; it also asks :func:`dev_lab.ops.relockred.stood_red` whether
the open relock PR has stood red past the window (RELOCK-RED-ALARMS).
For each repo whose ``relock`` role is bound to a ``host``:

* its ``origin/<integration>:uv.lock`` is judged by THE ``lock/lag`` reading,
  :func:`dev_lab.dev.locklag.floating_lag` at :data:`~dev_lab.dev.locklag.LAG_WINDOW` -- never restated here;
* past the window it is ONE condition, alerted ONCE through the server's ``[alerts]`` path, naming the duty that
  relocks it and its door -- the open relock PR first, when it pins a sibling anew
  (:func:`dev_lab.dev.locklag.relock_door`): a relock PR unlanded past the window is the one fix; recovery alerts
  once that it cleared. The alert goes through the break-glass ``alert`` kind, which waits for the daily digest
  (:func:`dev_lab.ops.hostverbs.alert`, user ruling 2026-12-10: only a consent lockout pages).
  The condition is kept in ``<breakglass state>/relockwatch.json`` so an hourly tick never repeats it.

The tick triggers nothing: the duty is hourly, and its own failure is already its alert
(:func:`dev_lab.ops.hostverbs.relock_verb`); this watch is the alarm for a duty that did not run at all.

A DUTY THAT RUNS AND FAILS RUN AFTER RUN ESCALATES (:func:`failures`, D216). Forge-a1 2026-12-13: one repo's relock
failed every hourly run for ~10 h (``uv lock --upgrade --dry-run`` refused: build-failed); each failure was one
digest line, no seat saw it, and its ``pr/relock`` just stopped moving. The duty's pass hands its outcomes here: a
repo failing :data:`ESCALATE_AFTER` consecutive runs pages through the immediate channel
(:data:`~dev_lab.supervise.alertlevel.RELOCK_STUCK`) ONCE per (repo, cause), and keeps ONE note on the forge -- a
comment on its open ``pr/relock`` PR, else an issue -- naming the cause line and its door, rewritten when the cause
changes and told :data:`RECOVERED` when a run succeeds again. The count is the run count, not a silence bound: the
duty is hourly, so two runs (one hour) is well inside the drift census's 2-day silent-relock bound
(:func:`dev_lab.dev.drift.relock_finding`), which stays the alarm for a relock that never reached the forge.
The record is ``<[ops] home>/`` :data:`FAILURES_FILE`.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Protocol

from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.lockcheck import UNRESOLVED
from dev_lab.dev.locklag import LAG_WINDOW, floating_lag, hours, relock_door
from dev_lab.dev.roles import HOST
from dev_lab.ops.installunits import RELOCK_NOW
from dev_lab.ops.relockred import stood_red

__all__ = [
    'ESCALATE_AFTER',
    'FAILURES_FILE',
    'RECOVERED',
    'STATE_FILE',
    'Pass',
    'RelockForge',
    'Repo',
    'failures',
    'late',
    'watch',
]

#: The condition record, under the break-glass role's state directory.
STATE_FILE: Final = 'relockwatch.json'
#: The record of each repo's consecutive relock failures, under ``[ops] home``.
FAILURES_FILE: Final = 'relock-failures.json'
#: The consecutive failed runs of one repo that page and note it.
ESCALATE_AFTER: Final = 2
#: How a note tells that a repo's relock succeeds again.
RECOVERED: Final = 'relock recovered'
#: What relocks a watched repo: its ops host's hourly duty.
_CAUSE: Final = "relock runs as its ops host's hourly duty ([ops.relock], D139, 2026-12-09)"
_HOST_DOOR: Final = (
    "Door: the ops host's `[ops.relock]` duty relocks this repo -- read its journal "
    f'(`{RELOCK_NOW}` runs it once by hand), then merge the `pr/relock` PR.'
)


class RelockForge(Protocol):
    """The reads the watch makes on a repository, as the break-glass identity."""

    def declaration(self, ref: str) -> str:
        """The ``pyproject.toml`` at *ref*."""
        ...

    def file_at(self, path: str, ref: str) -> str:
        """The text of *path* at *ref*; raises ``ValueError`` when it cannot be read."""
        ...

    def relock_pull(self) -> tuple[int, str] | None:
        """The open relock PR's number and head sha (:data:`dev_lab.dev.relock.BRANCH`), else ``None``."""
        ...

    def statuses(self, head: str) -> Sequence[CommitStatus]:
        """The commit statuses *head* carries, newest first."""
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


def late(found: Sequence[str]) -> list[str]:
    """The ``lock/lag`` sentences that are a lag; an :data:`UNRESOLVED` line is no lag to relock."""
    return [one for one in found if not one.startswith(UNRESOLVED)]


def _relock_door(forge: RelockForge, lock: str) -> list[str]:
    """The open relock PR as the alert's first door when it pins a sibling *lock* lags; none otherwise."""
    pull = forge.relock_pull()
    if pull is None:
        return []
    said = relock_door(pull[0], lock, forge.file_at('uv.lock', pull[1]))
    return [f'Door: {said.removeprefix("door: ")}; it stays unlanded past the lock/lag window.'] if said else []


def watch(
    repos: Iterable[Repo],
    *,
    state: Path,
    now: float,
    alert: Callable[[str, str], object],
    integration_of: Callable[[RelockForge], str],
    lag: Callable[[str, timedelta], tuple[str, ...]] | None = None,
) -> list[str]:
    """Judge each repo's integration lock by ``lock/lag``; alert a condition and its recovery once.

    One line each. A repo that cannot be read is said and keeps its recorded condition (an unreadable forge is no
    recovery).
    """
    lag = lag or floating_lag
    held = _load(state)
    lines: list[str] = []
    for repo in repos:
        if repo.kind != HOST:
            continue
        try:
            integration = integration_of(repo.forge)
            lock = repo.forge.file_at('uv.lock', integration)
            found = late(lag(lock, LAG_WINDOW))
        except (OSError, ValueError) as unread:
            lines.append(f'[relockwatch] {repo.name}: unread: {unread}')
            continue
        try:  # RELOCK-RED-ALARMS: a relock that runs yet never lands (:mod:`dev_lab.ops.relockred`)
            red = stood_red(repo.name, repo.forge, integration=integration, pins=found, state=state, now=now,
                            alert=alert)  # fmt: skip
        except (OSError, ValueError) as unread:
            red = f'[relockred] {repo.name}: unread: {unread}'
        lines += [red] if red else []
        if not found:
            if repo.name in held:
                del held[repo.name]
                alert(
                    f'relock current again: {repo.name}',
                    f'{repo.name} uv.lock on {integration} is within {hours(LAG_WINDOW)} of every floated line.',
                )
                lines.append(f'[relockwatch] {repo.name}: cleared')
            continue
        cause = _CAUSE
        if (kept := held.get(repo.name)) is not None:
            lines.append(f'[relockwatch] {repo.name}: still stale (alerted at {_stamp(kept["since"])}); {cause}')
            continue
        try:
            door = _relock_door(repo.forge, lock)
        except (OSError, ValueError) as unread:
            door = [f'the relock PR could not be read: {unread}']
        held[repo.name] = {'since': now}
        title = f'RELOCK STALLED: {repo.name} uv.lock past lock/lag on {integration}'
        alert(title, '\n'.join([*found, cause, *door, _HOST_DOOR]))
        lines.append(f'[relockwatch] {repo.name}: alerted; {cause}')
    _save(state, held)
    return lines


class Pass(Protocol):
    """One repo's relock pass, as :class:`dev_lab.ops.relock.Outcome` carries it."""

    @property
    def repo(self) -> str:
        """The repository's name."""
        ...

    @property
    def state(self) -> str:
        """``relocked`` or ``failed``."""
        ...

    @property
    def cause(self) -> str:
        """A failure's key error line."""
        ...

    @property
    def door(self) -> str:
        """The door a failure's error names, else empty."""
        ...


def _escalation(one: Pass, runs: int) -> str:
    door = one.door or _HOST_DOOR.removeprefix('Door: ')
    return '\n'.join(
        [
            f'The ops relock of {one.repo} failed {runs} consecutive runs; it is not moving `pr/relock`.',
            f'Cause: {one.cause}',
            f'Door: {door}',
        ]
    )


def failures(
    passes: Iterable[Pass],
    *,
    state: Path,
    page: Callable[[str, str], object],
    note: Callable[[str, str], object],
) -> list[str]:
    """Escalate each repo failing :data:`ESCALATE_AFTER` consecutive runs: page once per (repo, cause), note once.

    The note is rewritten when the cause changes and says :data:`RECOVERED` once the repo relocks again; a note the
    forge refuses is said and written on the next run. One line per change.
    """
    path = state / FAILURES_FILE
    held: dict[str, dict[str, object]] = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    lines: list[str] = []
    for one in passes:
        row = held.get(one.repo)
        if one.state != 'failed':
            if row is None:
                continue
            if row.get('noted'):
                try:
                    note(one.repo, f'{RECOVERED}: {one.repo} relocked again after {row["runs"]} failed run(s).')
                except (OSError, ValueError, RuntimeError) as refused:
                    lines.append(f'[relock] {one.repo}: the recovery note was refused: {refused}')
                    continue
            del held[one.repo]
            lines.append(f'[relock] {one.repo}: recovered')
            continue
        row = row or {'runs': 0, 'paged': [], 'noted': ''}
        row['runs'] = runs = int(str(row['runs'])) + 1
        paged = [str(cause) for cause in row['paged']] if isinstance(row['paged'], list) else []
        held[one.repo] = row
        if runs < ESCALATE_AFTER:
            continue
        text = _escalation(one, runs)
        if one.cause not in paged:
            page(f'RELOCK STUCK: {one.repo} failed {runs} consecutive runs', text)
            row['paged'] = [*paged, one.cause]
            lines.append(f'[relock] {one.repo}: paged')
        if row['noted'] != one.cause:
            try:
                note(one.repo, text)
            except (OSError, ValueError, RuntimeError) as refused:
                lines.append(f'[relock] {one.repo}: the forge note was refused, tried again next run: {refused}')
                continue
            row['noted'] = one.cause
            lines.append(f'[relock] {one.repo}: noted')
    state.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(held, indent=1, sort_keys=True), encoding='utf-8')
    return lines

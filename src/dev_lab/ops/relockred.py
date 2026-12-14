"""RELOCK-RED-ALARMS (PROPOSED): a relock PR whose required parts stand red past the relock window alarms once.

THE INCIDENT (cc-config #115, 2026-12-14). The newer kit a relock pins added ``::family::SCRIPT-MATCHES-LANGUAGE``,
which the repo failed; the ops relock (:mod:`dev_lab.ops.relock`) force-pushed the same red ``pr/relock`` every
hour for three days, the pins drifted ~280 h, and nothing alerted: the duty SUCCEEDED each run (so
:func:`dev_lab.ops.relockwatch.failures` never escalated), and a red part is a status on a PR, never a channel.

ONE READING PER TICK. :func:`dev_lab.ops.relockwatch.watch` calls :func:`stood_red` for each watched repo on the
break-glass tick. The open relock PR's head statuses are read; a required part (a ``tests/<part>`` context that is
not in :data:`~dev_lab.dev.forgecontexts.NOT_PARTS`) whose newest status is ``failure`` or ``error`` is red. The
first red tick is recorded; once red has stood past :data:`~dev_lab.dev.locklag.LAG_WINDOW` (a force-push keeps
the record: the PR is the same relock) ONE alarm goes through the break-glass ``[alerts]`` path, naming the repo,
the PR, each failing part and its description, the pin age (the ``lock/lag`` reading) and the door. A green, or a
missing, relock PR clears the record. The record is ``<breakglass state>/`` :data:`RED_FILE`.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Protocol

from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, NOT_PARTS
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.locklag import LAG_WINDOW, hours

__all__ = ['RED_FILE', 'RedForge', 'stood_red']

#: The red-relock record, under the break-glass role's state directory.
RED_FILE: Final = 'relockred.json'
_RED: Final = frozenset({'failure', 'error'})


class RedForge(Protocol):
    """The reads :func:`stood_red` makes on a repository, as the break-glass identity."""

    def relock_pull(self) -> tuple[int, str] | None:
        """The open relock PR's number and head sha, else ``None``."""
        ...

    def statuses(self, head: str) -> Sequence[CommitStatus]:
        """The commit statuses *head* carries, newest first."""
        ...


def _failing(statuses: Sequence[CommitStatus]) -> list[str]:
    """``<context>: <description>`` of each required part whose newest status is red."""
    newest: dict[str, CommitStatus] = {}
    for one in statuses:
        newest.setdefault(one.context, one)
    return [f'{context}: {one.description}' for context, one in sorted(newest.items())
            if context.startswith(CONTEXT_PREFIX) and context not in NOT_PARTS and one.state in _RED]  # fmt: skip


def _stamp(epoch: float) -> str:
    return f'{datetime.fromtimestamp(epoch, UTC):%Y-%m-%d %H:%M} UTC'


def stood_red(
    repo: str, forge: RedForge, *, integration: str, pins: Sequence[str], state: Path, now: float,
    alert: Callable[[str, str], object],
) -> str | None:  # fmt: skip
    """Alarm ONCE when *repo*'s relock PR has stood red past the window; the line said, else ``None``.

    *pins* are the ``lock/lag`` sentences of *repo*'s integration lock (its pin age; empty: within the window).
    Raises what the forge raises (``OSError``): an unread forge keeps the record.
    """
    path = state / RED_FILE
    held: dict[str, dict[str, float]] = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    pull = forge.relock_pull()
    failing = [] if pull is None else _failing(forge.statuses(pull[1]))
    said: str | None = None
    if pull is None or not failing:
        said = f'[relockred] {repo}: relock PR green again' if held.pop(repo, None) is not None else None
    else:
        row = held.setdefault(repo, {'since': now, 'alerted': 0.0})
        since = row['since']
        if not row['alerted'] and now - since >= LAG_WINDOW.total_seconds():
            number = pull[0]
            pinned = list(pins) or [f'uv.lock on {integration} is within the lock/lag window ({hours(LAG_WINDOW)})']
            alert(
                f'RELOCK RED: {repo} #{number} red since {_stamp(since)}',
                '\n'.join([
                    (f'The relock PR {repo} #{number} has stood red past {hours(LAG_WINDOW)}: the newer pins add a '
                     'check this repo fails, so the relock never lands and the pins keep drifting.'),
                    *(f'Failing: {one}' for one in failing),
                    *(f'Pin age: {one}' for one in pinned),
                    (f"Door: fix the failing check on {repo}'s {integration} (or take the door the check itself "
                     'names); the next relock run goes green and lands.'),
                ]),
            )  # fmt: skip
            row['alerted'] = now
            said = f'[relockred] {repo}: alerted (#{number} red since {_stamp(since)})'
    state.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(held, indent=1, sort_keys=True), encoding='utf-8')
    return said


__provenance__ = ('original',)

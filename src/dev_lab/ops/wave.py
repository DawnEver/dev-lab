"""A BREAK-GLASS WAVE: the window one cluster code opens, and the audit report it leaves behind.

User rulings 2026-11-03: the user works in waves, and a single code relayed by an agent is not bound to the PR the
human saw. So a code OPENS a wave (bounded by a duration and, optionally, a merge cap); merges inside it need no
code. When the wave ENDS -- ``close``, its merge cap reached, or expiry -- one report of every merge is written, and
it is the wave's ONE alert, sent only if the wave merged something (user rulings 2026-11-04: no alert per merge, none
for opening or an empty wave, no reminder). ``summarized`` records that a channel delivered it, so it is sent once.
Acknowledging it is a plain recorded acknowledgement (who, when), needs no code and NEVER blocks the next wave.

A merge records its head's test state at merge time (:func:`tests_at`): the wave waives the tests, so the record
names what was waived. Each wave is ``<state>/waves/<id>.json`` with its report beside it as ``<id>.md``; at most
one is open.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_lab.dev.forgemergewaits import green_waits

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from dev_lab.dev.forgestatus import CommitStatus

__all__ = ['Merge', 'Wave', 'held', 'merged_label', 'report', 'save', 'tests_at']


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat(timespec='seconds')


def tests_at(
    posted: Sequence[CommitStatus], head: str, *, tests: str, systems: Collection[str], hosted: Collection[str]
) -> str:
    """*head*'s test state at merge time: ``passed``, ``red: <contexts>; <why>`` or ``untested: <why>``.

    User ruling 2026-11-11: break-glass waives the tests as well as the review -- the open wave is the authorization
    -- so this never refuses; it names what was waived, for the audit and the notice. The reading is merge-ready's
    own, by the repo's *producer* (:func:`dev_lab.dev.forgemergewaits.green_waits`).
    """
    waits = green_waits(head, posted, tests=tests, systems=systems, hosted=hosted)
    if not waits:
        return 'passed'
    latest = {one.context: one.state for one in reversed(posted)}  # newest first: the newest write wins
    red = [ctx for ctx, state in latest.items() if state in {'failure', 'error'} and ctx.startswith('tests/')]
    return f'red: {", ".join(red)}; {"; ".join(waits)}' if red else f'untested: {"; ".join(waits)}'


def merged_label(tests: str) -> str:
    """How a merge names its test state: ``merged``, ``merged red (<contexts>)`` or ``merged untested``."""
    if tests.startswith('red: '):
        return f'merged red ({tests.removeprefix("red: ").split("; ")[0]})'
    return 'merged' if tests == 'passed' else 'merged untested'


@dataclass(frozen=True)
class Merge:
    """One merge the wave made; with *trunk* set, a PROMOTION of that trunk to *head* (``pr`` is then ``0``)."""

    repo: str
    pr: int
    head: str
    reason: str
    at: float
    #: The fingerprint of the ssh key that asked for it (:mod:`dev_lab.ops.sshkey`).
    key: str = ''
    #: The head's test state at merge time (:func:`tests_at`): passed, red or untested.
    tests: str = ''
    #: The trunk a break-glass promotion moved to *head* (``integrate promote --breakglass``); ``''`` for a merge.
    trunk: str = ''

    def line(self) -> str:
        """The entry's line in the wave's report."""
        what = f'{self.repo} {self.trunk} promoted to' if self.trunk else f'{self.repo}#{self.pr} at'
        return f'- {_iso(self.at)} {what} {self.head} by key {self.key or "unknown"}: {self.reason} ' + (
            f'(parts: {self.tests or "unrecorded"})' if self.trunk else f'(tests: {self.tests or "unrecorded"})'
        )


@dataclass
class Wave:
    """One wave; ``closed`` / ``acked`` / ``summarized`` are times, ``None`` while not yet; ``key`` opened it."""

    id: str
    opened: float
    expires: float
    max_merges: int
    merges: list[Merge] = field(default_factory=list)
    closed: float | None = None
    acked: float | None = None
    acked_by: str = ''
    summarized: float | None = None
    #: The fingerprint of the ssh key that opened it (:mod:`dev_lab.ops.sshkey`).
    key: str = ''
    #: The id of the ``breakglass.wave`` consent credential that opened it: every merge is audited under it.
    consent: str = ''
    #: ``<repo>#<pr>`` of each PR the sweep held back for its own consent, so each is logged once per wave.
    held_back: list[str] = field(default_factory=list)

    def state(self, now: float) -> str:
        """``open``, ``expired`` (closing is due), ``audit`` (closed, unacknowledged) or ``acknowledged``."""
        if self.closed is None:
            return 'open' if now < self.expires else 'expired'
        return 'audit' if self.acked is None else 'acknowledged'

    def full(self) -> bool:
        """Whether the merge cap (``0`` = none) is reached."""
        return bool(self.max_merges) and len(self.merges) >= self.max_merges


def _dir(state: Path) -> Path:
    return state / 'waves'


def held(state: Path) -> list[Wave]:
    """Every wave under *state*, oldest first."""
    found = []
    for path in sorted(_dir(state).glob('*.json')):
        data: dict[str, Any] = json.loads(path.read_text(encoding='utf-8'))
        data['merges'] = [Merge(**merge) for merge in data.get('merges', [])]
        if 'reminded' in data:  # OLD-SHAPE-READER: that format alerted on close, so a closed wave was summarized
            del data['reminded']
            data['summarized'] = data.get('closed')
        found.append(Wave(**data))
    return found


def save(state: Path, wave: Wave) -> None:
    """Write *wave* atomically under *state*."""
    _dir(state).mkdir(parents=True, exist_ok=True)
    target = _dir(state) / f'{wave.id}.json'
    partial = target.with_suffix('.partial')
    partial.write_text(json.dumps(asdict(wave), indent=1), encoding='utf-8')
    partial.replace(target)


def report(state: Path, wave: Wave) -> str:
    """The wave's audit report (Markdown), kept as ``<state>/waves/<id>.md``; returns its text."""
    lines = [
        f'# Break-glass wave {wave.id}',
        '',
        f'- opened {_iso(wave.opened)} by key {wave.key or "unknown"} under consent {wave.consent or "unknown"}, '
        f'ended {_iso(wave.closed or wave.expires)}, '
        f'{len(wave.merges)} merge(s)' + ('' if wave.merges else ': no merge'),
        '',
        *(merge.line() for merge in wave.merges),
        '',
        f'Acknowledge: `python -m dev_lab.dev.forge breakglass ack {wave.id}`.',
    ]
    text = '\n'.join(lines) + '\n'
    _dir(state).mkdir(parents=True, exist_ok=True)
    (_dir(state) / f'{wave.id}.md').write_text(text, encoding='utf-8')
    return text

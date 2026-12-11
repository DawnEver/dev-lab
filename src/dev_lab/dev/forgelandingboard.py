"""``forge landing board``: every READY pull request, its age and the ONE gate holding it (user ruling D452, #1372).

D452: a ready PR lands within 24 h. The board makes the wait visible: each open, non-draft PR of the checkout's forge
repo, its age and its CURRENT gate -- the first that holds it, in landing order:

* :data:`HELD` -- the hold label (:func:`dev_lab.dev.forgehold.is_held`); nothing else is read for it;
* :data:`CONFLICT` -- admission's merge-conflict clause;
* :data:`FIRST` -- a standing first-review changes verdict (:mod:`dev_lab.dev.forgefirstreview`);
* :data:`FINAL` -- the integrator's final review: a substantive head without a success review status;
* :data:`EVIDENCE` -- the rest of the landing gate (body evidence, the producer binding), or a
  ``tests/<part>`` status not standing ``success`` at the head (each named);
* :data:`AWAITING` -- admissible, awaiting the forge's auto-merge (its next tick lands it); never a client push.

Every gate is the existing judge's, asked read-only (:func:`dev_lab.dev.forgelanding.landing_walls`,
:func:`dev_lab.dev.forgestatus.status_list`); the board re-implements none. Reads are bounded: ONE listing (a
repeated page stops it, :func:`dev_lab.dev.forgepulls.pages`), then per-PR reads.

ORDER is oldest first, save one: while integration's lock lags (:func:`lock_lags`, THE ``lock/lag`` reading), the
rolling relock PR (:func:`dev_lab.dev.forgegates.rolling_relock`) ranks first -- landing it is the one fix of every
PR's red ``lock/lag`` (2026-12-11).

AGE is since the PR was OPENED (``created_at``): neither forge's pull JSON carries the moment it became ready, and
the board says so on every row. A PR past :data:`OVERDUE_H` is flagged; ``--post N`` keeps ONE comment on
integration thread *N* naming them, updated in place (:func:`dev_lab.dev.forgepulls.comment_upsert`, the door
``forge integration`` keeps its comment by). ``--json`` prints the rows.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, NOT_PARTS
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgefirstreview import FIRST_REVIEW
from dev_lab.dev.forgegates import CONFLICT as ADMISSION_CONFLICT
from dev_lab.dev.forgegates import rolling_relock
from dev_lab.dev.forgeheadgate import lag_verdict
from dev_lab.dev.forgehold import is_held
from dev_lab.dev.forgelanding import ADMISSION, REVIEW, landing_walls
from dev_lab.dev.forgepulls import Marker, comment_upsert, pages, pull_of
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.lanepolicy import load_policy

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_lab.dev.forgegates import Wall
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'AWAITING',
    'CONFLICT',
    'EVIDENCE',
    'FINAL',
    'FIRST',
    'HELD',
    'OVERDUE_H',
    'Row',
    'board',
    'lock_lags',
    'main',
    'text',
]

HELD: Final = 'held'
CONFLICT: Final = 'conflict'
FIRST: Final = 'first review'
FINAL: Final = 'integrator final'
EVIDENCE: Final = 'evidence/parts'
AWAITING: Final = 'admissible, awaiting auto-merge'
#: D452: a ready PR lands within this many hours; one older is flagged.
OVERDUE_H: Final = 24.0
#: What a row's age counts from: the forge's pull JSON carries no ready time on either backend.
SINCE: Final = 'opened'


@dataclass(frozen=True)
class Row:
    """One ready PR on the board: its age in hours (``None`` when the forge gave no time) and its current gate."""

    number: int
    title: str
    age_h: float | None
    since: str
    gate: str
    detail: str
    relock: bool = False

    @property
    def overdue(self) -> bool:
        """Whether it has waited past :data:`OVERDUE_H` (D452)."""
        return self.age_h is not None and self.age_h > OVERDUE_H


def _age(raw: Mapping[str, Any], now: datetime) -> float | None:
    stamp = raw.get('created_at')
    if not isinstance(stamp, str) or not stamp:
        return None
    return (now - datetime.fromisoformat(stamp)).total_seconds() / 3600


def _parts(client: Client, head: str) -> str:
    """The head's ``tests/<part>`` statuses not standing ``success``, or that none is posted; empty when all pass."""
    parts = [
        s for s in status_list(client, head) if s.context.startswith(CONTEXT_PREFIX) and s.context not in NOT_PARTS
    ]
    if not parts:
        return f'no {CONTEXT_PREFIX}<part> status at {head[:12]}'
    return ', '.join(f'{s.context}={s.state}' for s in parts if s.state != 'success')


def _first(walls: Sequence[Wall], *rules: str) -> Wall | None:
    return next((wall for wall in walls if wall.rule in rules), None)


def gate(root: Path, client: Client, pull: PullRequest) -> tuple[str, str]:
    """*pull*'s current gate and what it says: the first of the module's gates that holds it."""
    if is_held(pull.labels):
        return HELD, f'label `hold` on #{pull.number}'
    walls = landing_walls(root, client, pull, breakglass=False)
    admission = _first(walls, ADMISSION)
    if admission is not None and f'-- {ADMISSION_CONFLICT}:' in admission.cause:
        return CONFLICT, admission.cause
    for name, rule in ((FIRST, FIRST_REVIEW), (FINAL, REVIEW)):
        if (wall := _first(walls, rule)) is not None:
            return name, wall.cause
    if rest := [wall for wall in walls if wall.rule not in {FIRST_REVIEW, REVIEW}]:
        return EVIDENCE, rest[0].cause
    if missing := _parts(client, pull.head_sha):
        return EVIDENCE, missing
    return AWAITING, 'every landing wall clear; the forge merges it server-side'


def lock_lags(root: Path) -> bool:
    """Whether ``origin/<integration>``'s lock is red on ``lock/lag`` (``forgeheadgate.lag_verdict``)."""
    return lag_verdict(root, f'origin/{load_policy(root).integration}')[0] == 'failure'


def board(root: Path, client: Client, *, now: datetime, lagging: Callable[[Path], bool] = lock_lags) -> list[Row]:
    """Every open non-draft PR as a :class:`Row`, oldest first, the relock first while the lock lags."""
    rows: list[Row] = []
    for raw in pages(client, f'{client.repo}/pulls', {'state': 'open'}, bound=None):
        pull = pull_of(raw)
        if pull.draft or pull.state != 'open':
            continue
        name, detail = gate(root, client, pull)
        rows.append(Row(pull.number, pull.title, _age(raw, now), SINCE, name, detail, rolling_relock(pull)))
    first = any(row.relock for row in rows) and lagging(root)
    return sorted(rows, key=lambda row: (not (first and row.relock), -(row.age_h or 0.0), row.number))


def _hours(row: Row) -> str:
    return '?' if row.age_h is None else f'{row.age_h:.1f} h'


def text(rows: Sequence[Row]) -> str:
    """The board as printed: one line per PR, the overdue ones marked, and the age's origin said once."""
    if not rows:
        return 'landing board: no ready pull request'
    lines = [f'landing board: {len(rows)} ready PR(s); age since {SINCE} (the forge records no ready time)']
    for row in rows:
        flag = f'OVER {OVERDUE_H:g} h ' if row.overdue else ''
        lines.append(f'  {flag}#{row.number} {_hours(row)} [{row.gate}] {row.title} -- {row.detail}')
    return '\n'.join(lines)


def notice(rows: Sequence[Row]) -> str:
    """The integration-thread comment: every PR ready past :data:`OVERDUE_H`, or that none is (D452)."""
    late = [row for row in rows if row.overdue]
    if not late:
        return f'Landing board (D452): no ready PR has waited past {OVERDUE_H:g} h.'
    said = [f'Landing board (D452): {len(late)} ready PR(s) past {OVERDUE_H:g} h (age since {SINCE}):']
    said += [f'- #{row.number} {_hours(row)} held at **{row.gate}**: {row.detail}' for row in late]
    return '\n'.join(said)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='dev_lab.dev.forge landing', description='each ready PR, its age and the one gate holding it (D452)'
    )
    parser.add_argument('verb', choices=('board',))
    parser.add_argument('--json', action='store_true', help='print the rows as JSON')
    parser.add_argument(
        '--post', type=int, metavar='THREAD', help='keep ONE comment on this integration issue naming PRs past 24 h'
    )
    return parser


def main(
    argv: Sequence[str], *, cwd: Path | None = None, client: Client | None = None, now: datetime | None = None
) -> int:
    """``forge landing board [--json] [--post N]``: exit 0 said, 1 the forge refused a read or the post."""
    args = _parser().parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        client = client or client_for(root)
        rows = board(root, client, now=now or datetime.now(UTC))
        posted = comment_upsert(client, args.post, kind=Marker.LANDING_BOARD, text=notice(rows))[0] if args.post else ''
    except (ForgeCallFailed, LookupError, ValueError, OSError, subprocess.SubprocessError) as refused:
        emit(f'landing board refused: {" ".join(str(refused).split())} -- fix the named cause and rerun')
        return 1
    if args.json:
        emit(json.dumps([asdict(row) | {'overdue': row.overdue} for row in rows], indent=2))
    else:
        emit(text(rows))
    if posted:
        emit(f'landing board comment on #{args.post}: {posted}')
    return 0


__provenance__ = ('original',)

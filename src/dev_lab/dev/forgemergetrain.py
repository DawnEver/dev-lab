"""``forge train [--dry-run] [--max N]``: THE MERGE TRAIN -- a ready PR lands within 24 h, no seat stops (D452).

The livelock it ends (dev-lab #1372): every landing moved integration, voiding every other PR's freshness and per-head
verdict, so a ready PR waited for its author to sync and for a new verdict, forever. The train judges the MERGED
RESULT instead, once, which is also what no per-PR gate ever saw (dev-lab #1368):

1. THE BATCH -- every open, non-draft, unheld, same-repo PR into the declared integration branch that passes
   :func:`dev_lab.dev.forgelanding.train_walls` (admission without the per-head verdict: no conflict, no frozen
   change, the integrator's final review, no standing first-review changes), oldest first, at most ``--max``.
2. THE CANDIDATE -- each rider merged in order onto ``origin/<integration>``, from git objects alone
   (:mod:`dev_lab.dev._mergetrain_git`); a behind PR is caught up by the train, never bounced; a one-source lock
   takes the chain's side; a real conflict keeps that rider out, said on its thread.
3. ONE CHECK -- boxed cargo on the touched crates, then the claimed ``tests/<part>`` parts PRODUCED BY THE FORGE
   SERVE on the candidate published as the train branch ``pr/<task>/train-<sha12>``
   (:mod:`dev_lab.dev._mergetrain_check`).
4. GREEN -- integration is fast-forwarded to the candidate by a plain, non-forced push through the network door (git
   refuses anything but a fast-forward), and each rider is closed as landed (:func:`dev_lab.dev.prlanded.close_landed`;
   the forge marks a PR merged once its head is on its base). RED -- the chain is bisected by halving
   (:mod:`dev_lab.dev._mergetrain_core`); ONLY the culprit hears, with its failing line; the rest re-enter the next
   train.

``--dry-run`` builds the candidate and says the batch; it checks, publishes, lands and posts nothing.
"""

from __future__ import annotations

import argparse
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev._mergetrain_check import cargo_check, checks, forge_parts
from dev_lab.dev._mergetrain_core import Doors, Rider, TrainRun, run_train
from dev_lab.dev._mergetrain_git import build_candidate
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehold import is_held
from dev_lab.dev.forgelanding import train_walls
from dev_lab.dev.forgemerge import external
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.native_session import current
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.prcatchup import CatchUpError
from dev_lab.dev.prlanded import close_landed
from dev_lab.dev.trialmerge import rev

__all__ = ['DEFAULT_MAX', 'main', 'riders', 'train_doors']

#: How many riders one train takes by default: a red batch of 8 costs 1 + 3 checks to name its culprit.
DEFAULT_MAX: Final = 8
#: How long a train waits for the forge's parts of one chain commit before it calls it undecided.
DEADLINE_S: Final = 6 * 3600.0
_GIT: Final = shutil.which('git') or 'git'


def riders(root: Path, client: Client, integration: str, *, most: int) -> tuple[list[Rider], list[str]]:
    """The admitted batch, oldest first (at most *most*), and one line per open PR left out naming why."""
    batch, left = list[Rider](), list[str]()
    for pull in sorted(pr_list(client), key=lambda one: one.number):
        if pull.base != integration or pull.draft or is_held(pull.labels) or pull.fork or external(client, pull):
            continue
        if walls := train_walls(root, client, pull):
            left.append(f'#{pull.number} waits: ' + '; '.join(f'{wall.rule}: {wall.cause}' for wall in walls))
        elif rev(root, f'{pull.head_sha}^{{commit}}') is None:
            left.append(f'#{pull.number} waits: head {pull.head_sha[:12]} is not fetched here')
        elif len(batch) < most:
            batch.append(Rider(pull.number, pull.head, pull.head_sha))
        else:
            left.append(f'#{pull.number} waits: the next train (--max {most})')
    return batch, left


def _push(root: Path, refspec: str) -> str:
    """Push *refspec* to origin through the network door, never forced: ``''``, or the failure's remedy."""
    report = run_network_verb([_GIT, 'push', '--quiet', 'origin', refspec], cwd=root)
    return '' if report.ok else report.remedy


def train_doors(root: Path, client: Client, integration: str, base: str, *, task: str, deadline_s: float) -> Doors:
    """The real doors of one train run on *base*, ``origin/<integration>``'s tip."""
    published: list[str] = []

    def publish(sha: str) -> str:
        branch = f'pr/{task}/train-{sha[:12]}'
        published.append(branch)
        return _push(root, f'{sha}:refs/heads/{branch}')

    def land(sha: str, landed: Sequence[Rider]) -> str:
        if refused := _push(root, f'{sha}:refs/heads/{integration}'):
            return f'NOT landed: {integration} was not fast-forwarded to {sha[:12]} -- {refused}'
        numbers = [rider.number for rider in landed]
        close_landed(root, client, numbers, session=current(), fetch=fetch_origin, say=emit)
        for rider in landed:
            client.issue_comment(rider.number, f'MERGE TRAIN: landed -- {integration} fast-forwarded to {sha}.')
        return f'landed {" ".join(f"#{n}" for n in numbers)}: {integration} fast-forwarded to {sha[:12]}'

    def report(number: int, line: str) -> None:
        client.issue_comment(number, line)

    def finish() -> None:  # MERGE-OR-DELETE: a published train branch is landed or red, never kept
        for branch in published:
            if refused := _push(root, f':refs/heads/{branch}'):
                emit(f'[train] the train branch {branch} was not deleted: {refused}', err=True)

    check = checks(cargo_check(root, base), forge_parts(client, publish, deadline_s=deadline_s, say=emit))
    return Doors(
        build=lambda batch: build_candidate(root, base, batch, integration=integration),
        check=check,
        land=land,
        report=report,
        finish=finish,
    )


def main(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    client: Client | None = None,
    doors: Callable[[Path, Client, str, str], Doors] | None = None,
) -> int:
    """Run one merge train.

    Exit 0 when it landed or had nothing to do, 1 when it found a culprit or was undecided,
    2 refused naming why.
    """
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.forge train', description='the merge train: ready PRs, one candidate, one check'
    )
    parser.add_argument('--dry-run', action='store_true', help='build and say the candidate; check and land nothing')
    parser.add_argument('--max', type=int, default=DEFAULT_MAX, help=f'riders per train (default {DEFAULT_MAX})')
    parser.add_argument('--task', default='merge-train', help='the task slug of the train branch pr/<task>/train-*')
    parser.add_argument('--deadline', type=float, default=DEADLINE_S, help='seconds to wait for the forge parts')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        built = client or client_for(root)
        integration = load_policy(root).integration
        fetch_origin(root)
        base = rev(root, f'refs/remotes/origin/{integration}^{{commit}}')
        if base is None:
            emit(f'[train] refused: origin/{integration} is not fetched here; door: fetch origin', err=True)
            return 2
        batch, left = riders(root, built, integration, most=args.max)
        wired = doors(root, built, integration, base) if doors else train_doors(
            root, built, integration, base, task=args.task, deadline_s=args.deadline
        )  # fmt: skip
        done = run_train(batch, wired, dry_run=args.dry_run)
    except (ForgeCallFailed, ListingIncomplete, CatchUpError, OSError, ValueError) as failed:
        emit(f'[train] refused: {failed}', err=True)
        return 2
    for line in [*left, *done.lines]:
        emit(f'[train] {line}')
    return _code(done)


def _code(done: TrainRun) -> int:
    return 1 if done.culprit or done.requeued else 0

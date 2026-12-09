"""``python -m dev_lab.dev.hpcaccount pass``: A RESEARCH SEAT'S PASS STARTED FROM A DECLARED BOX, WITHOUT RE-FILING.

A research host runs no scheduled tool (user ruling 2026-12-05): a declared box claims the work and runs each pass on
the account's login host over its own transport (:func:`~dev_lab.dev.hpcaccount.runrequest.run_pass`). ``forge request
tests --seat --run`` reaches that pass only by filing the request again; this verb runs it for requests already filed:
``--request N`` (repeatable) names the PRs, ``--all`` takes every open PR whose head carries an unclaimed
``request/tests`` (a request is its head's status, D525).

The allocation check stands (:func:`~dev_lab.dev.hpcaccount.runrequest.assigned_refusal`), except that a session
holding the integrator role (:func:`~dev_lab.dev.hpcaccount.session.held`) may run any verification account.
Each PR's outcome is one line; a refusal names its door.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from lab_commons.hpc.allocation import RECORD as ALLOCATION
from lab_commons.log import emit

from dev_lab.dev._forgeschedule_requests import requests_on
from dev_lab.dev.forge import forge_from_remote
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgerecords import read_named
from dev_lab.dev.forgerequest import TESTS
from dev_lab.dev.forgestatus import status_history
from dev_lab.dev.forgework import Client
from dev_lab.dev.hpcaccount.runrequest import assigned_refusal, run_pass
from dev_lab.dev.hpcaccount.session import INTEGRATOR, held
from dev_lab.dev.taskledger import task_of

__all__ = ['main', 'pending_tests']


def pending_tests(client: Client) -> list[int]:
    """The open PRs of *client*'s repo whose head carries an unclaimed ``request/tests``, lowest number first."""
    return [
        pull.number
        for pull in pr_list(client)
        if pull.head_sha
        and any(r.producer == TESTS and r.unclaimed for r in requests_on(status_history(client, pull.head_sha)))
    ]


def _client(root: Path, repo: str) -> Client:
    """The forge client for *repo*, a sibling of *root*'s repository on the same forge and owner."""
    here = forge_from_remote(root)
    return client_for(root) if here.repo == repo else client_for(root, url=f'https://{here.host}/{here.owner}/{repo}')


def _record(client: Client) -> str | None:
    raw = read_named(client, ALLOCATION)
    return None if raw is None else raw.decode('utf-8')


def main(
    argv: Sequence[str],
    *,
    root: Path | None = None,
    client: Callable[[Path, str], Client] = _client,
    roles: Callable[[], frozenset[str]] = held,
    run: Callable[[str, str, int], int] = run_pass,
    now: datetime | None = None,
) -> int:
    """Run *account*'s pass once per named (or pending) PR; 0 every pass ran clean, 2 a refusal or a failed pass."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.hpcaccount pass')
    parser.add_argument('--account', required=True, help='the verification account whose own kit runs the pass')
    parser.add_argument('--repo', required=True, help='the repository the account serves')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--request', type=int, action='append', help='a PR whose filed request the pass serves')
    which.add_argument('--all', action='store_true', help='every open PR whose head carries an unclaimed request')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if root is None else root
    try:
        built = client(root, args.repo)
        if INTEGRATOR not in roles():
            why = assigned_refusal(_record(built), args.account, task_of(root), now=now or datetime.now(UTC))
            if why:
                emit(f'[pass] refused: {why}; or run it as the integrator', err=True)
                return 2
        numbers = pending_tests(built) if args.all else args.request
    except (ForgeCallFailed, ListingIncomplete, ValueError, OSError) as failed:
        emit(
            f'[pass] the forge could not be read for {args.repo}: {failed}; retry, or name PRs with --request', err=True
        )
        return 2
    if not numbers:
        emit(f'[pass] {args.repo}: no open PR carries an unclaimed request/{TESTS}')
        return 0
    worst = 0
    for number in numbers:
        code = run(args.account, args.repo, number)
        emit(f'[pass] {args.repo} PR #{number} on {args.account}: {"ran" if code == 0 else f"failed (exit {code})"}')
        worst = max(worst, code)
    return worst


__provenance__ = ('original',)

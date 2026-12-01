"""``forge backfill --since <date> [--limit N]`` -- queue the integration commits that carry no verdict.

Every integration commit gets a verdict (D395/D396, user rulings 2026-12-01): the serve offers the integration
branch's recent first-parent commits (:data:`dev_lab.dev.forgeschedule.INTEGRATION_HISTORY`), and an older one
that never got its parts -- landed by break-glass while no host served, say -- is asked for here. The door lists
the integration branch's first-parent commits since *date*, NEWEST FIRST (the tip's verdict covers the most
content), keeps those lacking a ``tests/<part>`` status for some part the commit declares required
(:func:`dev_lab.dev.platformparts.required_at`), takes ``--limit`` of them, and opens ONE issue labeled
:data:`dev_lab.dev.forgeschedule.BACKFILL_LABEL` naming them, one sha a line. Every serve host reads the open
backfill issues (:func:`dev_lab.dev.forgeschedule.backfilled`) and offers those shas as integration candidates,
the one path every integration commit is queued by.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev.forge import NoCredential, Transport, UnreadableRemote, fetch_origin, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelabels import add_label, ensure_labels
from dev_lab.dev.forgeschedule import BACKFILL_LABEL, first_parents
from dev_lab.dev.forgestatus import CommitStatus, status_list
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.platformparts import part_context, required_at

__all__ = ['DEFAULT_LIMIT', 'main', 'statusless']

#: How many commits one backfill queues unless ``--limit`` says otherwise.
DEFAULT_LIMIT: Final = 20
_SHA: Final = re.compile(r'^[0-9a-f]{40}$')
_SUMMARY: Final = 'queue the integration commits that carry no verdict'


def statusless(
    root: Path,
    shas: Sequence[str],
    statuses: Callable[[str], Sequence[CommitStatus]],
    *,
    limit: int,
    required: Callable[[Path, str], frozenset[str]] = required_at,
) -> list[str]:
    """The first *limit* of *shas* (newest first) lacking a status for some part each declares required."""
    found: list[str] = []
    for sha in shas:
        if len(found) >= limit:
            break
        posted = {status.context for status in statuses(sha)}
        if any(part_context(part) not in posted for part in required(root, sha)):
            found.append(sha)
    return found


def _since(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        msg = f'--since {text!r} is no date: give YYYY-MM-DD'
        raise argparse.ArgumentTypeError(msg) from None


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    fetch: Callable[[Path], None] = fetch_origin,
    client: Callable[[Path], Client] | None = None,
) -> int:
    """``backfill --since D [--limit N] [--dry-run]``: 0 queued (or nothing to), 2 refused, 1 the forge failed."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge backfill', description=_SUMMARY)
    parser.add_argument('--since', required=True, type=_since, help='the first commit date to consider, YYYY-MM-DD')
    parser.add_argument('--limit', type=int, default=DEFAULT_LIMIT, help='how many commits to queue, newest first')
    parser.add_argument('--dry-run', action='store_true', help='name the commits, open no issue')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.limit < 1:
        emit(f'[backfill] refused: --limit {args.limit} queues nothing; give 1 or more', err=True)
        return 2
    root = Path.cwd() if cwd is None else cwd
    try:
        fetch(root)
        given = dict(os.environ) if env is None else env
        built = client(root) if client is not None else client_for(root, env=given, transport=transport)
        integration = load_policy(root).integration
        # git reads a bare date as that day at the CURRENT clock time: the bound is the day's UTC midnight
        shas = first_parents(root, integration, since=f'{args.since.isoformat()}T00:00:00+00:00')
        if not shas:
            emit(f'[backfill] refused: origin/{integration} has no first-parent commit since {args.since}', err=True)
            return 2
        queued = statusless(root, shas, lambda sha: status_list(built, sha), limit=args.limit)
        if not queued:
            emit(f'[backfill] every {integration} commit since {args.since} carries its required parts')
            return 0
        emit(f'[backfill] {len(queued)} {integration} commit(s) without their parts, newest first: {" ".join(queued)}')
        if args.dry_run:
            emit(f'[backfill] dry run: {len(queued)} commit(s) would be queued, nothing opened')
            return 0
        ensure_labels(built, [BACKFILL_LABEL])
        body = '\n'.join(sha for sha in queued if _SHA.match(sha))
        issue = built.issue_create(f'backfill {integration} since {args.since}: {len(queued)} commit(s)', body)
        add_label(built, issue.number, BACKFILL_LABEL)
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as failed:
        emit(f'[backfill] {failed}', err=True)
        return 1
    emit(f'#{issue.number} {issue.url} -- {len(queued)} {integration} commit(s) queued, newest first')
    return 0

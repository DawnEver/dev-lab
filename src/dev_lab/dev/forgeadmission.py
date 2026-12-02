"""``forge admission <PR>``: a PR's admission gates computed from its live diff, posted as ONE ``admission`` status.

The record is :func:`dev_lab.dev.forgegates.admission` (v1 ruling D394): the changed paths (``pulls/N/files``), the
body, the forge's ``mergeable`` flag (a conflict; behind is never read) and whether a review approved this head,
against the repo's ``[tool.dev_lab.ready] substantive`` globs. It is said as the commit status :data:`CONTEXT` on the
head -- ``success`` when admissible, ``pending`` otherwise, its description naming exactly what is missing -- and
posted only when it differs from the one standing, so a rerun changes nothing. ``--dry-run`` prints and posts nothing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgegates import ADMISSIBLE, Admission, admission, changed_paths, reviewed_at, substantive
from dev_lab.dev.forgestatus import status_list, status_post

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.forgework import Client

__all__ = ['CONTEXT', 'admitted', 'main']

#: The one commit-status context the admission record is said in.
CONTEXT: Final = 'admission'
_SAID: Final = "a PR's admission gates from its live diff, posted as ONE admission status on its head"


def admitted(root: Path, client: Client, number: int) -> tuple[str, Admission]:
    """PR *number*'s head sha and its :class:`Admission`, read from the forge under *root*'s declared globs."""
    pull = client.pr_view(number)
    raw = cast('dict[str, object]', client.call('GET', f'{client.repo}/pulls/{number}'))
    conflict = raw.get('mergeable') is False  # absent or unknown is no conflict: only a known one sends it back
    paths = changed_paths(client, number)
    record = admission(
        paths, pull.body, conflict=conflict, substantive=substantive(root), reviewed=reviewed_at(client, pull)
    )
    return pull.head_sha, record


def _post(client: Client, head: str, record: Admission) -> str:
    state = 'success' if record.verdict == ADMISSIBLE else 'pending'
    description = record.describe()
    standing = [s for s in status_list(client, head) if s.context == CONTEXT]
    if standing and (standing[0].state, standing[0].description) == (state, description):
        return 'unchanged'
    status_post(client, head, context=CONTEXT, state=state, description=description)
    return 'posted'


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None, client: Client | None = None) -> int:
    """``forge admission <PR> [--dry-run]``. Exit 0 said, 2 refused."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge admission', description=_SAID)
    parser.add_argument('pr', type=int)
    parser.add_argument('--dry-run', action='store_true', help='print the record; post nothing')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    forge = client or client_for(root)
    try:
        head, record = admitted(root, forge, args.pr)
        done = 'dry run' if args.dry_run else _post(forge, head, record)
    except (ForgeCallFailed, ValueError) as failed:
        emit(f'[admission] refused: {failed}', err=True)
        return 2
    emit(f'[admission] #{args.pr} at {head[:12]} ({done}): verdict={record.describe()}')
    return 0

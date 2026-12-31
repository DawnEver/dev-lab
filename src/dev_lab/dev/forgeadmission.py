"""``forge admission <PR>``: a PR's admission gates computed from its live diff, posted as ONE ``admission`` status.

The record is :func:`dev_lab.dev.forgegates.admission` (v1 ruling D394) -- its evidence the forge's ``tests/<part>`` at
the head (:func:`~dev_lab.dev.forgegates.parts_gap`), a body VERDICT line only corroboration: the changed paths
(``pulls/N/files``), the body, the forge's ``mergeable`` flag (a conflict; behind is never read) and whether a review
approved this head, against the repo's ``[tool.dev_lab.ready] substantive`` globs. The flag is a cache the forge
recomputes in the background, so it lags or stays stale (#1873): a ``mergeable: false`` is checked by git itself, ``git
merge-tree --write-tree`` of the exact base and head shas (:func:`dev_lab.dev.trialmerge.trial`, fetched when absent) --
a clean merge is no conflict and the record names the stale flag and both shas; a real one names its files. It is said
as the commit status :data:`CONTEXT` on the head -- ``success`` when admissible, ``pending`` otherwise, its description
naming exactly what is missing -- and posted only when it differs from the one standing, so a rerun changes nothing.
``--dry-run`` prints and posts nothing.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgegates import (
    ADMISSIBLE,
    Admission,
    admission,
    base_reds,
    changed_paths,
    parts_gap,
    reviewed_at,
    rolling_relock,
    substantive,
)
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.trialmerge import present, rev, trial

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.forgework import Client

__all__ = ['CONTEXT', 'admitted', 'fetch_pull', 'git_merge', 'main']

#: The one commit-status context the admission record is said in.
CONTEXT: Final = 'admission'
_SAID: Final = "a PR's admission gates from its live diff, posted as ONE admission status on its head"


def admitted(root: Path, client: Client, number: int, *, at: str = '') -> tuple[str, Admission]:
    """PR *number*'s head sha and its :class:`Admission`, read from the forge under *root*'s declared globs.

    *at* (``pr breakglass N --at <sha>``) judges that ancestor of the head instead: its conflict (git's own merge,
    the forge's flag being the head's) and its review. *at* equal to the head is the head.
    """
    pull = client.pr_view(number)
    at = '' if at == pull.head_sha else at
    if at:
        pull = replace(pull, head_sha=at)
    raw = cast('dict[str, object]', client.call('GET', f'{client.repo}/pulls/{number}'))
    fork, tip = str(raw.get('merge_base') or ''), str(cast('dict[str, object]', raw.get('head') or {}).get('sha') or '')
    conflict, note = False, ''
    if raw.get('mergeable') is False or at:  # absent or unknown is no conflict; a known one is checked by git
        conflict, note = git_merge(root, raw, number, pull.head_sha)
    record = admission(
        changed_here(root, fork, tip) or changed_paths(client, number),
        pull.body,
        conflict=conflict,
        substantive=substantive(root),
        reviewed=reviewed_at(client, pull),
        conflict_note=note,
        inherited=lambda: base_reds(client, pull),
        parts=lambda: parts_gap(root, client, pull),
        relock=rolling_relock(pull),
    )
    return pull.head_sha, record


def changed_here(root: Path, fork: str, head: str) -> tuple[str, ...]:
    """The paths *head* changes since *fork*, by git where both are held; ``()`` sends the caller to the forge.

    The forge lists them in pages: 34 calls and 68 s for one pull request of 2026-12-31, which git answers at once.
    """
    if not fork or not head:
        return ()
    said = git_out(root, 'diff', '--name-only', '-z', fork, head)
    return tuple(one for one in (said or '').split('\0') if one)


def fetch_pull(root: Path, ref: str, number: int) -> None:
    """Fetch the base branch and PR *number*'s head from ``origin`` into a checkout; a failure leaves git to say so."""
    if rev(root, 'HEAD') is not None:
        wanted = [f'+refs/heads/{ref}:refs/remotes/origin/{ref}'] if ref else []
        run_network_verb(['git', 'fetch', '--quiet', 'origin', *wanted, f'refs/pull/{number}/head'], cwd=root)


def git_merge(root: Path, raw: dict[str, object], number: int, head: str) -> tuple[bool, str]:
    """The forge flagged PR *number* conflicting: whether git's merge of the exact shas conflicts, and what it says."""
    side = cast('dict[str, object]', raw.get('base') or {})
    ref = str(side.get('ref') or '')
    base = str(side.get('sha') or '')
    try:
        if not base or len(present(root, (base, head))) < len((base, head)):  # both shas held
            fetch_pull(root, ref, number)
            base = base or rev(root, f'origin/{ref}') or ''
        found = trial(root, base or f'origin/{ref}', head)
    except (ValueError, OSError, subprocess.SubprocessError) as failed:
        return True, f'the forge flags a merge conflict and git could not check it ({failed}): sync it'
    shas = f'head {head[:12]}, base {base[:12]}'
    if found.clean:
        return False, f'the forge mergeable=false flag is stale: git merges {shas} cleanly'
    return True, f'a textual merge conflict with the target in {", ".join(found.conflicts)} ({shas}): sync it'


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


# ORIGINAL: 2026-12-01, a PR's admission gates computed from its live diff (D394)
__provenance__ = ('original',)

"""The task ledger PUBLISHES its own write (v1 FAM-15): a ledger commit nobody pushes is a clone drifting silently.

* :func:`publish` -- after each ledger commit, fetch ``origin`` and MERGE (never rebase) the branch's origin tip
  into the clone, then push it, both through the netverb retry loop (:func:`dev_lab.dev.netverb.run_network_verb`).
  v1 #1 57502: a shared clone behind origin had its push ref-rejected and its writes stranded (ahead 33, behind
  90); a merge that conflicts is aborted, leaving the clone clean, and refused naming the merge door. A failed
  publish is REPORTED by name with its door and never raised: the local write already stands;
* :func:`main` -- ``python -m dev_lab.dev.taskpublish``, the publish door by hand: the one a diverged ledger
  clone is sent to (:func:`dev_lab.dev._netverb_diverged.diverged_door`);
* :func:`ahead_warning` -- every task verb names a clone ahead of its origin: the count and the same door.

A clone with no ``origin`` remote has nowhere to publish: both stay silent.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev._task_io import GIT, git
from dev_lab.dev.taskledger import ledger

__all__ = ['REMOTE', 'ahead_warning', 'door', 'main', 'publish']

#: The remote the ledger clone publishes to.
REMOTE: Final = 'origin'
_sleep = time.sleep


def door(root: Path) -> str:
    """The exact command that retries the publish of the ledger clone at *root*."""
    return f'python -m dev_lab.dev.netverb --cwd {root.as_posix()} -- git push {REMOTE} HEAD'


def _has_origin(root: Path) -> bool:
    return git(root, 'remote', 'get-url', REMOTE)[0] == 0


def publish(root: Path) -> str | None:
    """Merge origin into the ledger clone at *root*, then push it; ``None`` when published (or no origin), else why."""
    from dev_lab.dev.netverb import run_network_verb  # noqa: PLC0415 -- the retry loop, only when a write landed

    if not _has_origin(root):
        return None
    unpublished = '[task] the ledger write committed locally but was not published'
    fetched = run_network_verb([GIT, 'fetch', '-q', REMOTE], cwd=root, sleep=_sleep)
    if not fetched.ok:
        return f'{unpublished}: the fetch failed: {fetched.remedy}\nDoor: {door(root)}'
    if refused := _merged(root):
        return refused
    report = run_network_verb([GIT, 'push', '-q', REMOTE, 'HEAD'], cwd=root, sleep=_sleep)
    if report.ok:
        return None
    return f'{unpublished}: {report.remedy}\nDoor: {door(root)}'


def _merged(root: Path) -> str | None:
    """Merge the fetched origin tip of the clone's branch into it; ``None`` when it holds that tip, else the refusal.

    Nothing to merge (no branch, no origin tip yet, or the tip already contained) is ``None``. A conflicting merge
    is aborted, so the clone is left as it was, and the refusal names the merge as the door.
    """
    code, branch = git(root, 'symbolic-ref', '--short', '-q', 'HEAD')
    upstream = f'{REMOTE}/{branch}'
    if code != 0 or git(root, 'rev-parse', '--verify', '-q', upstream)[0] != 0:
        return None
    if git(root, 'merge-base', '--is-ancestor', upstream, 'HEAD')[0] == 0:
        return None
    code, said = git(root, 'merge', '-q', '--no-edit', upstream)
    if code == 0:
        return None
    git(root, 'merge', '--abort')
    reason = said.splitlines()[-1] if said else f'exit {code}'
    return (
        f'[task] the ledger {root.as_posix()} diverged from {upstream} and merging it conflicts ({reason}); '
        f'the local write stands, unpublished.\nDoor: git -C {root.as_posix()} merge {upstream} '
        f'(resolve, commit), then {door(root)}'
    )


def ahead_warning(root: Path) -> str | None:
    """The warning naming how far the ledger clone at *root* is ahead of its origin; ``None`` when in sync."""
    if not _has_origin(root):
        return None
    code, said = git(root, 'rev-list', '--count', 'HEAD', '--not', f'--remotes={REMOTE}')
    if code != 0 or not said.isdigit() or int(said) == 0:
        return None
    count = int(said)
    return (
        f'[task] the ledger {root.as_posix()} is {count} commit{"s" if count != 1 else ""} ahead of {REMOTE}: '
        f'its writes are unpublished.\nDoor: {door(root)}'
    )


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.taskpublish``: merge origin into this machine's ledger clone and push it (0), else 2."""
    del argv
    root = ledger()
    if said := publish(root):
        emit(said, err=True)
        return 2
    emit(f'[task] the ledger {root.as_posix()} is published', err=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())

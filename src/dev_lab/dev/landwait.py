"""PUSH-WAITS-FOR-ITS-LAND: a push to ``pr/<task>/integration`` waits while its open PR holds a LAND at that head.

PROPOSED (D267, D384): new vocabulary awaiting the user's review. A LAND is matched by the head sha it names
(:mod:`dev_lab.dev.forgelandverdict`, #1696). A push onto a task's integration branch after a LAND for its head and
before the merge moves the head, so the LAND no longer matches and the landing restarts (v1 #3356 five times, #3366,
#3386, #3392).

THE RULE. For each branch the push UPDATES that is a task integration branch (``pr/<task>/integration``; a creation,
a deletion and any other ref are not judged), the ``land-wait`` pre-push row reads the PR governing it into the
integration branch (:func:`dev_lab.dev.forgepulls.pr_by_head`). When that PR is open and unmerged, its thread's
verdict lines (:func:`dev_lab.dev.forgelandverdict.verdicts`) that name the REMOTE head -- the sha origin holds now,
the one the push would replace -- are read, and the push is refused when the latest of them says ``LAND``.

WHY ONLY A LAND AT THE REMOTE HEAD. A FIX (``FIRST-REVIEW: fix``) is resolved by pushing the fix, so a FIX never
blocks; a FIX posted after a LAND at the same head supersedes it and the push passes. A LAND naming an older head no
longer matches anything: the landing already restarted, and holding the push would only strand it. A sha-less LAND
is not judged: it cannot say which head it approved, and a stale one would hold the branch forever.

BOUNDED AND FAIL-OPEN. The forge read runs within :data:`DEADLINE_S` seconds; a forge that cannot be read, or does
not answer in time, PASSES the push with a warning naming the unjudged branch -- a network hiccup never strands a
push. The warning is written to the process's own stderr, so the runner shows it although the row passes.
"""

from __future__ import annotations

import re
import shutil
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgelandverdict import LAND_WORD, verdicts
from dev_lab.dev.forgepulls import comment_list, pr_by_head
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.refspec import pushed_refs

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['DEADLINE_S', 'HOOK_ID', 'RULE', 'Judged', 'judge', 'land_at', 'main']

RULE: Final = 'PUSH-WAITS-FOR-ITS-LAND'
#: The id this guard runs under in ``githooks/base.toml``.
HOOK_ID: Final = 'land-wait'
#: Seconds the forge read may take before the push passes unjudged.
DEADLINE_S: Final = 20.0

_TASK_BRANCH: Final = re.compile(r'^pr/[^/]+/integration$')
_DETAILS: Final = 'details: docs-src/dev/refusals.md#push-waits-for-its-land (dev-lab)'
_GIT: Final = shutil.which('git') or 'git'


@dataclass
class Judged:
    """What the row says: refusals fail the push, warnings only speak."""

    refusals: list[str] = field(default_factory=list[str])
    warnings: list[str] = field(default_factory=list[str])


def land_at(client: Client, pull: PullRequest, head: str) -> bool:
    """Whether the latest verdict line on *pull*'s thread naming *head* says LAND."""
    named = [
        one
        for comment in comment_list(client, pull.number)
        for one in verdicts(comment.body, thread=pull.number, order=comment.id)
        if one.sha and head.startswith(one.sha)
    ]
    return bool(named) and max(named, key=lambda one: one.order).word == LAND_WORD


def _held(client: Client, branch: str, head: str, integration: str) -> PullRequest | None:
    pull = pr_by_head(client, branch, integration)
    if pull is None or pull.state != 'open' or pull.merged:
        return None
    return pull if land_at(client, pull, head) else None


def _refusal(pull: PullRequest, branch: str, head: str) -> str:
    return (
        f'{RULE}: PR #{pull.number} holds a LAND for {branch} at {head[:12]}, the head origin holds now, and it is not '
        f'merged yet; this push would move the head, the LAND (matched by sha) would no longer match, and the landing '
        f'would restart. Door: wait for #{pull.number} to merge and keep committing locally; push once it is merged '
        f'(`python -m dev_lab.dev.forge pr view {pull.number}`). A FIX on it never holds the push that answers it.\n'
        f'  {_DETAILS}'
    )


def _unjudged(branches: Sequence[str], cause: str) -> str:
    return (
        f'{RULE}: {cause}, so whether {", ".join(branches)} holds an unmerged LAND is not judged; the push proceeds. '
        'If its PR carries a LAND for the head origin holds, this push restarts that landing.'
    )


def judge(
    root: Path,
    lines: str,
    *,
    integration: str = '',
    client: Callable[[], Client] | None = None,
    deadline_s: float = DEADLINE_S,
) -> Judged:
    """Every refusal and warning for the push *lines*; *integration* defaults to *root*'s declaration."""
    judged: list[tuple[str, str]] = [
        (ref.branch, ref.remote_sha)
        for ref in pushed_refs(lines.splitlines())
        if ref.branch and not ref.deleted and not ref.created and _TASK_BRANCH.match(ref.branch)
    ]
    if not judged:
        return Judged()
    base = integration or load_policy(root).integration
    branches = [branch for branch, _ in judged]
    answer: list[list[tuple[PullRequest, str, str]]] = []
    failure: list[BaseException] = []

    def read() -> None:
        try:
            forge = client_for(root) if client is None else client()
            answer.append(
                [
                    (pull, branch, head)
                    for branch, head in judged
                    if (pull := _held(forge, branch, head, base)) is not None
                ]
            )
        except Exception as failed:  # noqa: BLE001 -- fail OPEN on any unread answer, said in the warning
            failure.append(failed)

    worker = threading.Thread(target=read, name=HOOK_ID, daemon=True)
    worker.start()
    worker.join(deadline_s)
    if failure:
        failed = failure[0]
        return Judged(warnings=[_unjudged(branches, f'the forge cannot be read ({type(failed).__name__}: {failed})')])
    if not answer:
        return Judged(warnings=[_unjudged(branches, f'the forge did not answer within {deadline_s:g}s')])
    return Judged(refusals=[_refusal(pull, branch, head) for pull, branch, head in answer[0]])


def main(argv: Sequence[str] | None = None) -> int:
    """The pre-push hook: git's ref lines on stdin; exit 1 refuses, 0 publishes."""
    del argv  # git passes the remote name and url; the forge is origin's
    top = _door.run(
        [_GIT, 'rev-parse', '--show-toplevel'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=60,
    ).stdout.strip()
    root = Path(top or Path.cwd())
    stdin = '' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    try:
        found = judge(root, stdin)
    except (OSError, ValueError) as failed:
        found = Judged(
            warnings=[_unjudged(['the pushed branch'], f'{root} declares no readable integrator ({failed})')]
        )
    if found.warnings and sys.__stderr__ is not None:
        sys.__stderr__.write(''.join(f'  WARNING: {line}\n' for line in found.warnings))
    if found.refusals:
        emit('\n'.join(['', *(f'  REFUSED: {line}' for line in found.refusals), '']), err=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))


# ORIGINAL: 2026-12-07, pushes onto pr/<task>/integration after a LAND restarted landings (v1 #3356, #3366, #3392)
__provenance__ = ('original',)

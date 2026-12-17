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

WHY ONLY A LAND AT THE REMOTE HEAD. A LAND naming an older head no longer matches anything: the landing already
restarted, and holding the push would only strand it. A sha-less LAND is not judged: it cannot say which head it
approved, and a stale one would hold the branch forever. A FIX posted after a LAND at the same head supersedes it.

AN OPEN FIX TAKES ONLY THE FIX (D442; user ruling B37, 2026-12-10, refusing what D607 only warned). When the latest
word at the remote head is FIX, the push passes only when it IS the fix: every first-parent non-merge commit it adds
(``git rev-list --first-parent --no-merges <remote>..<new>``) has a conventional ``fix`` subject (``fix:`` or
``fix(<scope>):``); a sync merge on the first-parent line is neutral. Any other commit is a new slice stacked on the
FIX and is refused naming the PR and the door: land #N first (push the fix alone, keep the slice committed locally).
``task next`` names the same open FIX where new work is taken (:mod:`dev_lab.dev.openfix`).

BOUNDED AND FAIL-OPEN. The forge read runs within :data:`DEADLINE_S` seconds; a forge that cannot be read, or does
not answer in time, PASSES the push with a warning naming the unjudged branch -- a network hiccup never strands a
push. The warning is written to the process's own stderr, so the runner shows it although the row passes.

THE TURN END ASKS THE SAME READER (#2030). The Stop rows that demand a push of unpushed commits -- the task reminder
(:mod:`dev_lab.dev.taskremind`) and the LEFTOVER census (:mod:`dev_lab.dev.sessionlanes`) -- ask :func:`waiting`
first: when the branch's open PR holds a LAND at the head origin holds (the local remote-tracking ref, the same
:func:`_latest` this row reads), they say :data:`WAIT_LINE` and demand no push, which this row would refuse. A
forge unread within the Stop's bound says nothing, and the push demand stands.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgelandverdict import LAND_WORD, Verdict, verdicts
from dev_lab.dev.forgepulls import comment_list, pr_by_head, pr_list
from dev_lab.dev.githooks._gitread import has_commit
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.refspec import pushed_refs

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'DEADLINE_S', 'FIX_SUBJECT', 'FIX_WARNING', 'HOOK_ID', 'RULE', 'STOP_DEADLINE_S', 'WAIT_LINE', 'Judged', 'gate_of',
    'gates', 'judge', 'land_hold', 'latest_at', 'main', 'waiting',
]  # fmt: skip

RULE: Final = 'PUSH-WAITS-FOR-ITS-LAND'
#: The id this guard runs under in ``githooks/base.toml``.
HOOK_ID: Final = 'land-wait'
#: Seconds the forge read may take before the push passes unjudged.
DEADLINE_S: Final = 20.0
#: What an open FIX at the head says (D442, B37): only the fix may be pushed onto it.
FIX_WARNING: Final = (
    'D442: an open FIX takes only the fix; stacking new slices on it restarts review -- push the fix alone'
)
#: Seconds a turn-end row waits for the forge before it keeps its push demand (a Stop row never stalls the turn).
STOP_DEADLINE_S: Final = 5.0
#: What a turn-end row says instead of demanding a push this row would refuse.
WAIT_LINE: Final = "{count} commit(s) wait for #{number}'s LAND at {head}; push once it merges"
_FIX_WORD: Final = 'fix'
#: A commit subject that IS a fix: the conventional ``fix`` type.
FIX_SUBJECT: Final = re.compile(r'^fix(\([^)]*\))?!?:')

_SHOWN: Final = 3
_TASK_BRANCH: Final = re.compile(r'^pr/[^/]+/integration$')
_DETAILS: Final = 'details: docs-src/dev/refusals.md#push-waits-for-its-land (dev-lab)'
_GIT: Final = shutil.which('git') or 'git'


@dataclass
class Judged:
    """What the row says: refusals fail the push, warnings only speak."""

    refusals: list[str] = field(default_factory=list[str])
    warnings: list[str] = field(default_factory=list[str])


def _said(client: Client, pull: PullRequest) -> Iterator[Verdict]:
    """THE one LAND reader: every verdict line on *pull*'s thread that names a sha (a sha-less one is never judged)."""
    for comment in comment_list(client, pull.number):
        yield from (one for one in verdicts(comment.body, thread=pull.number, order=comment.id) if one.sha)


def latest_at(client: Client, pull: PullRequest, head: str) -> str:
    """The word of the latest verdict line on *pull*'s thread naming *head*; empty when none does."""
    named = [one for one in _said(client, pull) if head.startswith(one.sha)]
    return max(named, key=lambda one: one.order).word if named else ''


def gates(client: Client) -> dict[str, str]:
    """Every sha an open PR holds for its landing, mapped to why: its head (under review) and each LAND's sha.

    The same LAND this rule reads (:func:`_said`, the one reader :func:`latest_at` shares), plus the head every
    open PR asks a review for: a worktree sitting at one of these is a named gate, never reclaimed (v1 #705 c188472).
    """
    held: dict[str, str] = {}
    for pull in pr_list(client):
        if pull.head_sha:
            held.setdefault(pull.head_sha, f'PR #{pull.number} asks a review at its head {pull.head_sha[:12]}')
        for one in _said(client, pull):
            if one.word == LAND_WORD:
                held[one.sha] = f'PR #{pull.number} holds a LAND at {one.sha[:12]}'
    return held


def gate_of(tree: Path, gates: Mapping[str, str] | None) -> str:
    """Why *tree* is a named gate, else ``''``: its HEAD is a sha an open PR holds (:func:`gates`).

    A gate's sha may be abbreviated (a verdict line names 7 to 40 hex digits): it matches the HEAD it prefixes.
    """
    if not gates or not (head := (git_out(tree, 'rev-parse', 'HEAD') or '').strip()):
        return ''
    why = next((why for sha, why in gates.items() if head.startswith(sha)), '')
    return f'a named gate: {why} (reclaimed once it merges)' if why else ''


def _latest(client: Client, branch: str, head: str, integration: str) -> tuple[PullRequest, str] | None:
    """*branch*'s open unmerged PR and its latest verdict word at *head*, or ``None`` when it has no such PR."""
    pull = pr_by_head(client, branch, integration)
    if pull is None or pull.state != 'open' or pull.merged:
        return None
    return pull, latest_at(client, pull, head)


def land_hold(
    root: Path,
    branch: str,
    *,
    integration: str = '',
    client: Callable[[], Client] | None = None,
    deadline_s: float = STOP_DEADLINE_S,
) -> tuple[int, str] | None:
    """``(PR number, head)`` when *branch*'s open PR holds a LAND at the head origin holds; else ``None``.

    The head is *root*'s ``refs/remotes/origin/<branch>`` (no fetch). Only a task integration branch is judged; a
    forge that cannot be read, or does not answer within *deadline_s*, answers ``None``.
    """
    if not _TASK_BRANCH.match(branch):
        return None
    head = _door.run(
        [_GIT, '-C', str(root), 'rev-parse', '--verify', '--quiet', f'refs/remotes/origin/{branch}'],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=deadline_s,
    ).stdout.strip()  # fmt: skip
    if not head:
        return None
    answer: list[tuple[PullRequest, str] | None] = []

    def read() -> None:
        with contextlib.suppress(Exception):  # fail OPEN: an unread forge leaves the push demand standing
            base = integration or load_policy(root).integration
            answer.append(_latest(client_for(root) if client is None else client(), branch, head, base))

    worker = threading.Thread(target=read, name=f'{HOOK_ID}-stop', daemon=True)
    worker.start()
    worker.join(deadline_s)
    found = answer[0] if answer else None
    return (found[0].number, head) if found is not None and found[1] == LAND_WORD else None


def waiting(root: Path, branch: str, count: int | str, *, deadline_s: float = STOP_DEADLINE_S) -> str | None:
    """:data:`WAIT_LINE` for *count* commits of *branch* a LAND holds back (:func:`land_hold`); else ``None``."""
    held = land_hold(root, branch, deadline_s=deadline_s)
    return None if held is None else WAIT_LINE.format(count=count, number=held[0], head=held[1][:12])


def _refusal(pull: PullRequest, branch: str, head: str) -> str:
    return (
        f'{RULE}: PR #{pull.number} holds a LAND for {branch} at {head[:12]}, the head origin holds now, and it is not '
        f'merged yet; this push would move the head, the LAND (matched by sha) would no longer match, and the landing '
        f'would restart. Door: wait for #{pull.number} to merge and keep committing locally; push once it is merged '
        f'(`python -m dev_lab.dev.forge pr view {pull.number}`). A FIX on it never holds'
        f' the `fix:` push that answers it.\n'
        f'  {_DETAILS}'
    )


def _slices_refusal(pull: PullRequest, branch: str, head: str, slices: Sequence[str]) -> str:
    shown = '; '.join(slices[:_SHOWN]) + (f' (+{len(slices) - _SHOWN} more)' if len(slices) > _SHOWN else '')
    return (
        f'{RULE}: PR #{pull.number} is judged FIX for {branch} at {head[:12]}, and this push stacks new slices on it '
        f'({shown}). {FIX_WARNING}. Door: land #{pull.number} first -- push only `fix:`/`fix(<scope>):` commits '
        f'answering it, keep the slice committed locally, and push it once #{pull.number} is merged '
        f'(`python -m dev_lab.dev.forge pr view {pull.number}`).\n'
        f'  {_DETAILS}'
    )


def _git_subjects(root: Path) -> Callable[[str, str], list[str]]:
    def read(old: str, new: str) -> list[str]:
        # An old sha this store lacks (the forge's head is past the last fetch) cannot bound the range:
        # the remote-tracking refs bound it instead, never a git traceback.
        span = [f'{old}..{new}'] if has_commit(root, old) else [new, '--not', '--remotes']
        out = _door.run(
            [_GIT, '-C', str(root), 'rev-list', '--first-parent', '--no-merges', '--format=%s', *span],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=True,
            timeout=60,
        ).stdout
        return [line for line in out.splitlines() if line and not line.startswith('commit ')]

    return read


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
    subjects: Callable[[str, str], list[str]] | None = None,
) -> Judged:
    """Every refusal and warning for the push *lines*; *integration* defaults to *root*'s declaration.

    *subjects* reads the first-parent non-merge commit subjects of ``old..new`` (git in *root* by default).
    """
    judged: list[tuple[str, str, str]] = [
        (ref.branch, ref.remote_sha, ref.local_sha)
        for ref in pushed_refs(lines.splitlines())
        if ref.branch and not ref.deleted and not ref.created and _TASK_BRANCH.match(ref.branch)
    ]
    if not judged:
        return Judged()
    base = integration or load_policy(root).integration
    branches = [branch for branch, _, _ in judged]
    answer: list[list[tuple[PullRequest, str, str, str, str]]] = []
    failure: list[BaseException] = []

    def read() -> None:
        try:
            forge = client_for(root) if client is None else client()
            answer.append(
                [
                    (*found, branch, head, new)
                    for branch, head, new in judged
                    if (found := _latest(forge, branch, head, base)) is not None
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
    read_subjects = subjects or _git_subjects(root)
    refusals: list[str] = []
    for pull, word, branch, head, new in answer[0]:
        if word == LAND_WORD:
            refusals.append(_refusal(pull, branch, head))
        elif word == _FIX_WORD:
            slices = [one for one in read_subjects(head, new) if not FIX_SUBJECT.match(one)]
            if slices:
                refusals.append(_slices_refusal(pull, branch, head, slices))
    return Judged(refusals=refusals)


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

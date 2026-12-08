"""NO-PUSH-ONTO-A-CLOSED-PR: a push onto a branch whose PR the forge closed UNMERGED is refused.

A PR closed without merging was refused work: nothing reopens it, so a push onto its branch reaches no
integration branch while the branch reads as handled. A branch whose PR MERGED is different: the forge opens a
continuation PR from it (LANDED-BRANCH-CONTINUES, :mod:`dev_lab.dev.prcontinue`, user ruling 2026-11-07), so that
push is carried and passes here.

So the ``closed-pr`` pre-push row asks the forge ONE question per branch the push creates or updates, the
integration branch and the trunk aside -- the newest PR of that head into the integration branch
(:func:`dev_lab.dev.forgepulls.pr_by_head`), never a listing of every closed PR: when it is closed and not merged
(so no newer OPEN PR of that pair exists) the push is refused, the refusal naming the remedy -- the closed head is
kept as it stands and the new work goes to a fresh feature branch and its draft PR, never a reopen or a push onto
the closed head (v1 #1116). A deletion and a tag are not judged.

A closed PR governs only the INCARNATION of the branch it was opened on: a head deleted and then recreated
(the D620/D598 cleanup, D558's task branch) keeps its old closed PR on the pair route, yet that PR's head commit is
in no history the push carries. So a close whose head commit is not an ancestor of (or equal to) the pushed commit
passes with a warning naming it; one in the pushed history, or whose ancestry cannot be read, still refuses.

A forge that cannot be read refuses differently: the close is UNKNOWN, so nothing is pushed anywhere and the door
is the same push retried through the retry wrapper. A forge that answered but whose listing stayed incomplete
(``ListingIncomplete``: its listing and its pair route can never be reconciled) fails OPEN with a warning naming
the disagreement and the read that settles it -- a wall that can never decide has no door.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, pr_by_head
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.refspec import pushed_refs

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['HOOK_ID', 'RULE', 'closed_unmerged', 'git_ancestry', 'main', 'refusals']

RULE: Final = 'NO-PUSH-ONTO-A-CLOSED-PR'
#: The id this guard runs under in ``githooks/base.toml``.
HOOK_ID: Final = 'closed-pr'

_GIT: Final = shutil.which('git') or 'git'
_UNREADABLE: Final = (ForgeCallFailed, OSError, ValueError)


def closed_unmerged(newest: PullRequest | None) -> PullRequest | None:
    """*newest* -- the newest PR of a branch into the integration branch -- when the forge closed it unmerged.

    An open newest PR carries the push; a merged one is continued by the forge; neither is returned.
    """
    return newest if newest is not None and newest.state != 'open' and not newest.merged else None


def _refusal(pull: PullRequest, branch: str, base: str) -> str:
    """The CONFIRMED close: the head stays as the closed PR left it, the new work goes to its task's branch (D558)."""
    prefix, task, feature = ([*branch.split('/', 2), '', ''])[:3]
    task_branch = f'pr/{task}/integration' if prefix == 'pr' and task and feature else 'pr/<task>/integration'
    return (
        f'{RULE}: {branch} is the head of PR #{pull.number} into {base}, which the forge closed unmerged, and no open '
        f'PR has it; this push would reach no integration branch. Keep {branch} as the closed PR left it -- never '
        f'reopen #{pull.number} or push onto its head.\n'
        f'  Door: rescue the work under a NEW name -- '
        f'`git branch {branch}-2 {branch}` then `git push origin {branch}-2` -- and fold it into {task_branch} '
        f'(D558: the task has ONE branch; `git merge {branch}-2` from where {task_branch} is checked out, then push '
        f'{task_branch} normally; its one PR carries it). When the integrator FOLDED it '
        f'(`git merge-base --is-ancestor {branch} origin/{base}` succeeds), {branch} is spent: continue on '
        f'{task_branch} and `git branch -d {branch}` '
        f'(docs-src/dev/integration.md#a-folded-pr-continues-on-its-task-branch)'
    )


def git_ancestry(root: Path) -> Callable[[str, str], bool | None]:
    """Whether commit *old* is *new* or an ancestor of it in *root*; ``None`` when *new* itself is unknown there.

    The pushed commit is always local, so a closed PR's head missing locally is in none of its history.
    """

    def ancestor(old: str, new: str) -> bool | None:
        def git(*args: str) -> int:
            done: subprocess.CompletedProcess[bytes] = _door.run(
                [_GIT, '-C', str(root), *args], capture_output=True, check=False, timeout=60
            )
            return done.returncode

        if git('cat-file', '-e', f'{new}^{{commit}}') != 0:
            return None
        if git('cat-file', '-e', f'{old}^{{commit}}') != 0:
            return False
        answer = git('merge-base', '--is-ancestor', old, new)
        return {0: True, 1: False}.get(answer)

    return ancestor


def _previous_incarnation(pull: PullRequest, pushed: str, is_ancestor: Callable[[str, str], bool | None]) -> bool:
    """Whether closed *pull* was opened on an earlier incarnation of the branch: its head is not in *pushed*'s past."""
    return bool(pull.head_sha and pushed) and is_ancestor(pull.head_sha, pushed) is False


def refusals(
    root: Path,
    lines: str,
    *,
    integration: str = '',
    trunk: str = '',
    client: Callable[[], Client] | None = None,
    is_ancestor: Callable[[str, str], bool | None] | None = None,
) -> list[str]:
    """Every refusal for the push *lines* describe; *integration* and *trunk* default to *root*'s declaration.

    A pass this guard cannot confirm (an incomplete listing, a previous incarnation's close) is warned on stderr.
    """
    if not integration:
        policy = load_policy(root)
        integration, trunk = policy.integration, policy.trunk
    pushed = {
        ref.branch: ref.local_sha
        for ref in pushed_refs(lines.splitlines())
        if ref.branch and not ref.deleted and ref.branch not in {integration, trunk}
    }
    branches = list(pushed)
    if not branches:
        return []
    try:
        forge = client_for(root) if client is None else client()
        newest = {branch: pr_by_head(forge, branch, integration) for branch in branches}
    except ListingIncomplete as partial:
        emit(
            f'  WARNING: {RULE}: the forge answered, but its PR listing stayed incomplete (ListingIncomplete: '
            f'{partial}), so its listing and its pair route for {", ".join(branches)} cannot be reconciled; the push '
            f'proceeds UNJUDGED rather than refused forever. Settle it: `python -m dev_lab.dev.forge pr list --state '
            f'all --head {branches[0]}` (then `pr view <N>`); a PR closed unmerged on this head means the work goes '
            'to its task branch (D558)',
            err=True,
        )
        return []
    except _UNREADABLE as failed:
        return [
            (
                f'{RULE}: the forge cannot be read ({type(failed).__name__}: {failed}), so whether '
                f'{", ".join(branches)} was closed unmerged is unknown -- an incomplete lookup, not a confirmed close; '
                'nothing is pushed.\n'
                '  Door: retry this push through the retry wrapper once the forge answers (`python '
                f'-m dev_lab.dev.netverb git push origin {branches[0]}`); read the PR state yourself with `python -m '
                f'dev_lab.dev.forge pr list --state all --head {branches[0]}` (then `pr view <N>`). A merged PR passes '
                'and a deleted head is judged on the pair route (v1 #1116), so a refusal that names a listing missing '
                'a PR its pair route answered comes from a STALE checkout venv: refresh it (`python -m '
                'dev_lab.dev.dep --bootstrap <checkout>`) and push again; if it still refuses, report this line '
                'rather than pushing the work under another name'
            )
        ]
    ancestry = git_ancestry(root) if is_ancestor is None else is_ancestor
    found: list[str] = []
    for branch in branches:
        if (pull := closed_unmerged(newest[branch])) is None:
            continue
        if _previous_incarnation(pull, pushed[branch], ancestry):
            emit(
                f'  WARNING: {RULE}: PR #{pull.number} of {branch} was closed unmerged, but its head '
                f'{pull.head_sha[:12]} is not in the history of the pushed {pushed[branch][:12]}: it closed a previous '
                f'incarnation of {branch} (deleted and recreated), so it does not govern this push. Let an open PR '
                f'govern it: `python -m dev_lab.dev.forge pr create --head {branch} --base {integration} --title ...`',
                err=True,
            )
            continue
        found.append(_refusal(pull, branch, integration))
    return found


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
        found = refusals(root, stdin)
    except (OSError, ValueError) as failed:
        found = [f'{RULE}: {root} declares no readable integrator, so the push cannot be judged: {failed}']
    if found:
        emit('\n'.join(['', *(f'  REFUSED: {line}' for line in found), '']), err=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))

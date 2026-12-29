"""NO-PUSH-ONTO-A-CLOSED-PR: a push onto a branch whose PR the forge closed UNMERGED is refused.

A PR closed without merging was refused work: nothing reopens it, so a push onto its branch reaches no
integration branch while the branch reads as handled. A branch whose PR MERGED is different: the forge opens a
continuation PR from it (LANDED-BRANCH-CONTINUES, :mod:`dev_lab.dev.prcontinue`, user ruling 2026-11-07), so that
push is carried and passes here.

So the ``closed-pr`` pre-push row asks the forge ONE question per branch the push creates or updates, the
integration branch and the trunk aside -- the newest PR of that head into the integration branch
(:func:`dev_lab.dev.forgepulls.pr_by_head`), never a listing of every closed PR: when it is closed and not merged
(so no newer OPEN PR of that pair exists) the push is refused, the refusal naming the remedy. A task's
``pr/<task>/integration`` is never stranded (D103: it is the task's only branch): its door is a new PR on that SAME
head, or the closed one reopened, and once an open PR heads it the push passes. Any other head is kept as it stands
and its work goes to a fresh branch folded into the task's integration branch, never a push onto the closed head
(v1 #1116). A deletion and a tag are not judged.

A closed PR governs only the INCARNATION of the branch it was opened on: a head deleted and then recreated
(the D620/D598 cleanup, D558's task branch) keeps its old closed PR on the pair route, yet that PR's head commit is
in no history the push carries. So a close whose head commit is not an ancestor of (or equal to) the pushed commit
passes with a warning naming it; one in the pushed history, or whose ancestry cannot be read, still refuses.

A task head whose closed PR LANDED (its head on origin's integration or trunk: a break-glass landing closes it
outside the PR button) passes too and continues on the same branch (:mod:`dev_lab.dev.landedhead`, D103/D558).

A forge that cannot be read refuses differently: the close is UNKNOWN, so nothing is pushed anywhere and the door
is the same push retried through the retry wrapper. A forge that answered but whose listing stayed incomplete
(``ListingIncomplete``: its listing and its pair route can never be reconciled) fails OPEN with a warning naming
the disagreement and the read that settles it -- a wall that can never decide has no door.

A SPENT API QUOTA IS NOT AN UNREADABLE FORGE (2026-12-08: every push was refused while the GitHub quota stood at 0,
yet pushing to a seat-owned branch is an obligation, SHARED-CHECKOUT). Every close the forge confirms is written to
a small local record of PRs seen closed (``<git-common-dir>/dev-lab/closed-prs.json``, shared by every worktree of
the checkout; an answer that is not a close drops the branch from it). When the forge answers only a rate limit,
that record answers instead: a recorded close in the pushed history still refuses, naming that it is the last
answer; with no recorded close the push proceeds with a warning naming when the quota resets. (The shared forge
HTTP cache of ``pr/toolchain/github-call-budget`` would be the richer answer; it is not on integration yet.)
"""

from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, TypeGuard, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import landedhead, taskhead
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, pr_by_head
from dev_lab.dev.lanepolicy import load_policy, unreadable_door
from dev_lab.dev.netverb import Diagnosis
from dev_lab.dev.refspec import pushed_refs

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['HOOK_ID', 'RULE', 'closed_record', 'closed_unmerged', 'git_ancestry', 'main', 'refusals']

RULE: Final = 'NO-PUSH-ONTO-A-CLOSED-PR'
#: The id this guard runs under in ``githooks/base.toml``.
HOOK_ID: Final = 'closed-pr'

_GIT: Final = shutil.which('git') or 'git'
_UNREADABLE: Final = (ForgeCallFailed, OSError, ValueError)


class _Close(Protocol):
    """What judging a close reads: the forge's answer, or the local record of it."""

    @property
    def number(self) -> int: ...
    @property
    def head_sha(self) -> str: ...


def closed_unmerged(newest: PullRequest | None) -> PullRequest | None:
    """*newest* -- the newest PR of a branch into the integration branch -- when the forge closed it unmerged.

    An open newest PR carries the push; a merged one is continued by the forge; neither is returned.
    """
    return newest if newest is not None and newest.state != 'open' and not newest.merged else None


def closed_record(root: Path) -> Path | None:
    """Where *root*'s checkout records the PRs seen closed unmerged; ``None`` outside a git checkout."""
    done = _door.run(
        [_GIT, '-C', str(root), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=60,
    )
    common = done.stdout.strip()
    return Path(common) / 'dev-lab' / 'closed-prs.json' if done.returncode == 0 and common else None


def _seen(record: Path | None) -> dict[str, dict[str, object]]:
    if record is None:
        return {}
    try:
        raw = json.loads(record.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return {}
    return cast('dict[str, dict[str, object]]', raw) if isinstance(raw, dict) else {}


def _remember(record: Path | None, newest: dict[str, PullRequest | None], base: str) -> None:
    """Write each confirmed close of *newest* to *record*; drop a branch the forge answered otherwise."""
    if record is None:
        return
    seen = _seen(record)
    for branch, pull in newest.items():
        if (closed := closed_unmerged(pull)) is not None:
            seen[branch] = {'number': closed.number, 'head_sha': closed.head_sha, 'base': base, 'at': time.time()}
        else:
            seen.pop(branch, None)
    with contextlib.suppress(OSError):  # the record is a fallback: failing to write it never judges a push
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps(seen, indent=1, sort_keys=True), encoding='utf-8')


class _Recorded:
    """A close read back from the local record, shaped as the forge's answer for :func:`_refusal`."""

    def __init__(self, raw: dict[str, object]) -> None:
        self.number = int(str(raw.get('number', 0)))
        self.head_sha = str(raw.get('head_sha', ''))


def _rate_limited(failed: Exception) -> TypeGuard[ForgeCallFailed]:
    return isinstance(failed, ForgeCallFailed) and failed.report.diagnosis is Diagnosis.RATE_LIMITED


def _from_record(
    failed: ForgeCallFailed,
    pushed: dict[str, str],
    base: str,
    record: Path | None,
    is_ancestor: Callable[[str, str], bool | None],
    *,
    targets: tuple[str, ...] = (),
) -> list[str]:
    """The forge answered only a rate limit: judge by the closes it confirmed before, else pass with a warning."""
    reset = (
        time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(failed.rate.resets_at))
        if failed.rate is not None and failed.rate.resets_at is not None
        else 'its next reset (GitHub resets hourly)'
    )
    seen = _seen(record)
    found: list[str] = []
    unjudged: list[str] = []
    for branch, sha in pushed.items():
        raw = seen.get(branch)
        if not isinstance(raw, dict) or raw.get('base') != base:
            unjudged.append(branch)
            continue
        pull = _Recorded(raw)
        if _previous_incarnation(pull, sha, is_ancestor):
            unjudged.append(branch)
            continue
        if into := landedhead.landed_into(branch, pull.head_sha, targets, is_ancestor):
            emit(landedhead.note(RULE, pull.number, branch, into, base), err=True)
            continue
        found.append(
            _refusal(pull, branch, base)
            + f'\n  (the forge is rate limited until {reset}; this close is its last answered state, recorded locally)'
        )
    if unjudged:
        emit(
            f'  WARNING: {RULE}: the forge API quota is spent (rate limit, resets at {reset}), so whether '
            f'{", ".join(unjudged)} was closed unmerged cannot be asked, and no close of it was ever recorded; the '
            'push proceeds (pushing is an obligation, SHARED-CHECKOUT). Read it after the reset: '
            f'`python -m dev_lab.dev.forge pr list --state all --head {unjudged[0]}`',
            err=True,
        )
    return found


def _refusal(pull: _Close, branch: str, base: str) -> str:
    """The CONFIRMED close: a task's integration branch takes a new PR on itself (D103); any other head is kept."""
    head = f'{RULE}: {branch} is the head of PR #{pull.number} into {base}, which the forge closed unmerged, '
    keep = 'and no open PR has it; this push would reach no integration branch'
    if taskhead.outlives_landing(branch):
        return (
            f'{head}{keep}. The task keeps {branch}, its one branch (D103): a closed PR never strands it.\n'
            f'  Door: open a new PR on the SAME head -- `python -m dev_lab.dev.forge pr create --head {branch} '
            f'--base {base}` -- or reopen #{pull.number}; then push again: an open PR heading {branch} carries it'
        )
    keep += f'. Keep {branch} as the closed PR left it'
    prefix, named, feature = ([*branch.split('/', 2), '', ''])[:3]
    task_branch = taskhead.default_head(named if prefix == 'pr' and named and feature else '<task>')
    return (
        f'{head}{keep} -- never reopen #{pull.number} or push onto its head.\n'
        f'  Door: fold it into {task_branch}, the one branch pushed (D103/D558) -- where {task_branch} is checked '
        f'out, `git merge {branch}`, then `python -m dev_lab.dev.netverb -- git push origin {task_branch}`; its one '
        f'PR carries it, and no new name is pushed. When the integrator FOLDED it '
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


def _previous_incarnation(pull: _Close, pushed: str, is_ancestor: Callable[[str, str], bool | None]) -> bool:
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
    record: Path | None = None,
) -> list[str]:
    """Every refusal for the push *lines* describe; *integration* and *trunk* default to *root*'s declaration.

    A pass this guard cannot confirm (an incomplete listing, a previous incarnation's close, a spent quota with no
    recorded close) is warned on stderr. *record* is the local record of PRs seen closed (:func:`closed_record`);
    ``None`` keeps none.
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
        if _rate_limited(failed):
            ancestry = git_ancestry(root) if is_ancestor is None else is_ancestor
            return _from_record(failed, pushed, integration, record, ancestry, targets=(integration, trunk))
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
    _remember(record, newest, integration)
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
        if into := landedhead.landed_into(branch, pull.head_sha, (integration, trunk), ancestry):
            emit(landedhead.note(RULE, pull.number, branch, into, integration), err=True)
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
        found = refusals(root, stdin, record=closed_record(root))
    except (OSError, ValueError) as failed:
        cause = f'{RULE}: {root} declares no readable integrator, so the push cannot be judged: {failed}'
        door = unreadable_door(failed, at=str(root), label=str(root / 'pyproject.toml'))
        found = [f'{cause}\n  {door}' if door else cause]
    if found:
        emit('\n'.join(['', *(f'  REFUSED: {line}' for line in found), '']), err=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))

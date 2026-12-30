"""The forge's judgment of an open PR head, as commit statuses on that head; the merge requires the GATES.

User ruling 2026-10-24 (toolchain plan P3): a judgment no one read locally is said where the author reads it -- a
status on the PR head, ``failure`` naming the exact command that fixes it. User ruling 2026-11-07 (systemic): A FAMILY
CHECK NEVER DEPENDS ON A CONSUMER'S LOCAL GIT HOOK BEING CURRENT -- a stale or missing pre-push shim silently disarmed
the push rows in 4 of 5 consumers. So each push row that can be judged of a PR head is also a status here, from THE
SAME JUDGE the row calls (one judge, two callers), and the merge requires it (:data:`GATES`, :func:`gates_wait`, read
by :func:`dev_lab.dev.forgemerge.decide`); the hook stays as early feedback only:

* :data:`SESSION_BRANCH_CONTEXT` -- :func:`dev_lab.dev.sessionbranch.head_refusals`: the head is published as
  itself and admitted by the branch set its own commit declares (P2, P6). A GATE.
* :data:`PR_CURRENT_CONTEXT` -- :func:`dev_lab.dev.prcurrent.head_refusals`: a ``pr/`` head holds
  ``origin/<integration>``'s tip and integration's lock. An ALARM (W5, dev-lab#644):
  mergeability is the trial merge at merge time (:func:`dev_lab.dev.trialmerge.trial`), never a stale head's red.
* :data:`LAG_CONTEXT` -- THE ONE LOCK STATUS: the head's ``uv.lock`` does not render from its own
  ``pyproject.toml`` (:func:`dev_lab.dev.lockcheck.unrendered`, in a detached worktree, once per sha), or pins a
  floated sibling past :data:`~dev_lab.dev.locklag.LAG_WINDOW` behind that sibling's line
  (:func:`dev_lab.dev.locklag.floating_lag`). An ALARM, never a gate, and no condition of ``pr-current``
  or of ``forge pr ready``. A lock behind its siblings' heads but within the window is not a defect: A PR NEVER
  CHASES THE LOCK (user ruling 2026-10-28); the forge's relock pull request carries it (:mod:`dev_lab.dev.relock`).
  A check that cannot run is ``error`` with its diagnosis, never a pass. A lag the open relock PR fixes names that
  PR as its door (:func:`relock_door`, :func:`dev_lab.dev.locklag.relock_door`).
* :data:`HOOKS_WIRED_CONTEXT` -- HOOKS-ARE-WIRED's server-side backstop (v1 FAM-14): each commit the head adds over
  ``origin/<integration>`` carries the ``Forge-Host`` trailer the ``forge-host`` commit-msg stage stamps
  (:data:`dev_lab.dev.labsession.ORIGIN_HOST`), so one without it was made where no family stage ran -- an unwired
  checkout -- and is named by sha. An ALARM, never a gate: a commit made on the forge or cherry-picked from outside
  the family carries no stamp either. No pre-push stage can stamp the pushed commit, so the commit-msg stamp is
  the one admission mark a head carries; a family door that commits where git runs no stage (the relock, the
  ``task start`` claim's ``commit-tree``) runs that stage itself (:func:`dev_lab.dev.githooks.stamped_message`).
  A bare commit already in history cannot be re-stamped without a force push, so its door is a VOUCH: a later
  stamped commit in the same range carrying ``Stamp-Vouch: <sha> -- <cause>`` (:data:`VOUCH`), made from a
  wired checkout; an unstamped vouch, or one naming a sha outside the range, clears nothing.

The other two push rows are not head statuses, by what they judge: ``merge-resolution``
(:func:`dev_lab.dev.mergeresolution.unresolved`) is already a condition of the merge decision itself, on the same
judge; ``landed-pr`` judges new commits on a branch whose PR is CLOSED, so no open PR head exists to carry a status.

ONCE PER HEAD SHA, FOR A VERDICT: a head whose context already reads ``success`` or ``failure`` is not judged
again (a resolution is minutes of network), so a new head earns a new judgment -- save the :data:`VOLATILE`
contexts, whose verdict reads a tip that moves while the head does not (integration's, a sibling's): those are
judged every time and posted only when the verdict changed. An ``error`` or ``pending`` is not a verdict and is
judged again. Two producers, one :func:`judge`: Gitea's ``forge serve`` integration step on every open PR into
integration (:func:`dev_lab.dev.forgeintegration.tick`, oldest PR first, starting no head once :data:`TICK_BUDGET_S`
is spent), and GitHub's ``head-gates`` workflow job (``forge headgate run --pr N``, :func:`main`), which the
``merge-ready`` job needs.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import prcurrent, sessionbranch
from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import open_pr_on
from dev_lab.dev.forgestatus import DESCRIPTION_LIMIT, status_list, status_post
from dev_lab.dev.labsession import ORIGIN_HOST
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.lockcheck import LOCK, NOT_RENDERED, RESOLVE_TIMEOUT_S, UNRESOLVED, unrendered
from dev_lab.dev.locklag import LAG_WINDOW, floating_lag, hours
from dev_lab.dev.locklag import relock_door as named_door
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.reviewgate import DeclarationUnread, file_at
from dev_lab.dev.throwawaytree import detached_worktree

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import timedelta

    from dev_lab.dev.forgeintegration import Child
    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client

__all__ = [
    'ALARMS',
    'GATES',
    'HOOKS_WIRED_CONTEXT',
    'LAG_CONTEXT',
    'PR_CURRENT_CONTEXT',
    'SESSION_BRANCH_CONTEXT',
    'TERMINAL',
    'TICK_BUDGET_S',
    'VOLATILE',
    'alarms_said',
    'gates_wait',
    'judge',
    'judge_heads',
    'lag_verdict',
    'main',
    'refused_verdict',
    'relock_door',
    'render_verdict',
    'run_pull',
    'stamped_verdict',
]

LAG_CONTEXT: Final = 'lock/lag'
#: The push rows' own ids: the status a row's judge posts is named as the row is.
SESSION_BRANCH_CONTEXT: Final = sessionbranch.HOOK_ID
PR_CURRENT_CONTEXT: Final = prcurrent.HOOK_ID

#: What a stale head's status says FIRST: read as a gate, it sent a green head round its tests again (2026-12-30).
ALARM: Final = 'an alarm, not a gate: the landing catches a tested head up itself, never push or test again for it; '
#: HOOKS-ARE-WIRED: every commit the head adds was made where the family's commit stages ran.
HOOKS_WIRED_CONTEXT: Final = 'hooks-wired'
#: The trailer a stamped commit carries to vouch for a bare one already in history: ``<sha> -- <cause>``.
VOUCH: Final = 'Stamp-Vouch'
#: The shortest vouched sha prefix honored: git's own default abbreviation.
_SHORT_SHA: Final = 7
#: The statuses the merge requires ``success`` (:func:`gates_wait`).
GATES: Final = (SESSION_BRANCH_CONTEXT,)
#: The statuses said beside the merge, never waited on (:func:`alarms_said`): freshness is no merge condition.
ALARMS: Final = (PR_CURRENT_CONTEXT, LAG_CONTEXT, HOOKS_WIRED_CONTEXT)
#: The contexts judged on every pass, posted only on a change: their verdict reads a tip the head does not hold.
VOLATILE: Final = frozenset({PR_CURRENT_CONTEXT, LAG_CONTEXT})
#: The states that are a verdict; any other (``error``, ``pending``) is judged again.
TERMINAL: Final = frozenset({'success', 'failure'})
#: Seconds of a serve tick the gate may START heads within: one cold resolution's own ceiling.
TICK_BUDGET_S: Final = RESOLVE_TIMEOUT_S

Verdict = tuple[str, str]


def refused_verdict(found: Sequence[str], holds: str) -> Verdict:
    """``(state, description)`` of a push row's refusals: none is ``success`` *holds*, else ``failure`` naming them."""
    return ('failure', '; '.join(found)) if found else ('success', holds)


def lag_verdict(
    root: Path, head: str, *, limit: timedelta = LAG_WINDOW, lag: Callable[..., tuple[str, ...]] = floating_lag
) -> Verdict:
    """``(state, description)`` for *head*'s lock: ``failure`` past *limit* behind a floated sibling's line."""
    shown = _git(root, 'show', f'{head}:{LOCK}')
    if shown.returncode != 0:
        return 'success', f'no {LOCK}: nothing floats'
    found = lag(shown.stdout, limit)
    if any(one.startswith(UNRESOLVED) for one in found):
        return 'error', '; '.join(found)
    return refused_verdict(found, f'{LOCK} pins every floated sibling within {hours(limit)} of its line')


def _git(root: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    return _door.run(
        [_GIT, '-C', str(root), *argv],
        capture_output=True, text=True, encoding='utf-8', errors='replace', check=False, timeout=_GIT_TIMEOUT_S,
    )  # fmt: skip


def stamped_verdict(root: Path, head: str, integration: str) -> Verdict:
    """``failure`` naming each commit of *head* over ``origin/<integration>`` with no ``Forge-Host`` stamp.

    A bare commit already in history is cleared by a :data:`VOUCH` trailer (``<sha> -- <cause>``) on a STAMPED
    commit of the same range: an unstamped vouch, or one naming a sha outside the range, counts for nothing.
    """
    listed = _git(
        root,
        'log',
        f'--format=%H%x1f%(trailers:key={ORIGIN_HOST},valueonly,separator=%x2C)'
        f'%x1f%(trailers:key={VOUCH},valueonly,separator=%x1e)%x1d',
        f'origin/{integration}..{head}',
    )
    if listed.returncode != 0:
        return 'error', f'the commits over origin/{integration} could not be listed: {listed.stderr.strip()[-200:]}'
    rows = [record.strip('\n').split('\x1f') for record in listed.stdout.split('\x1d') if record.strip()]
    vouched = {
        said.split()[0].lower()
        for _, stamp, vouches in rows
        if stamp.strip()
        for said in vouches.split('\x1e')
        if said.strip()
    }
    bare = [
        sha[:12]
        for sha, stamp, _ in rows
        if not stamp.strip() and not any(len(one) >= _SHORT_SHA and sha.startswith(one) for one in vouched)
    ]
    if not bare:
        return 'success', f'every commit over origin/{integration} carries {ORIGIN_HOST} or a stamped {VOUCH}'
    return 'failure', (
        f'{len(bare)} commit(s) carry no {ORIGIN_HOST} trailer, made where no family commit stage ran (an unwired '
        f'checkout: hook_install --install there, or vouch each from a wired checkout: an empty commit with '
        f'`{VOUCH}: <sha> -- <cause>`): {", ".join(bare)}'
    )


def render_verdict(root: Path, head: str, *, check: Callable[[Path], str | None] = unrendered) -> Verdict | None:
    """``failure`` (or ``error``) when *head*'s lock does not render from its manifest; ``None`` when it does."""
    try:
        with detached_worktree(root, head) as tree:
            why = check(tree)
    except OSError as failed:
        return 'error', f'the head could not be checked out to check {LOCK}: {failed}'
    if why is None:
        return None
    return ('error' if why.startswith(UNRESOLVED) else 'failure'), why


def _lock_lag(root: Path, head: str, held: CommitStatus | None, render: Callable[..., Verdict | None]) -> Verdict:
    """:data:`LAG_CONTEXT`'s verdict: rendering is a fact of the sha, judged until it holds; the lag every pass."""
    if held is not None and held.state == 'failure' and held.description.startswith(NOT_RENDERED):
        return held.state, held.description
    if held is None or held.state not in TERMINAL:
        found = render(root, head)
        if found is not None:
            return found
    return lag_verdict(root, head)


def relock_door(root: Path, client: Client, head: str) -> str:
    """The open relock PR as the door of *head*'s lag when it pins a floated sibling anew; ``''`` when none does."""
    pull = open_pr_on(client, RELOCK_BRANCH)
    shown = _git(root, 'show', f'{head}:{LOCK}')
    if pull is None or shown.returncode != 0:
        return ''
    try:
        relocked = file_at(client, LOCK, pull.head_sha)
    except DeclarationUnread:
        return ''
    return named_door(pull.number, shown.stdout, relocked)


def _doored(verdict: Verdict, door: Callable[[], str]) -> Verdict:
    """A lag ``failure`` with its :func:`relock_door` said; any other verdict as it stands."""
    state, text = verdict
    if state != 'failure' or text.startswith(NOT_RENDERED) or not (said := door()):
        return verdict
    return state, f'{text} -- {said}'


def judge(
    root: Path,
    client: Client,
    head: str,
    branch: str,
    *,
    integration: str,
    render: Callable[..., Verdict | None] = render_verdict,
    door: Callable[[Path, Client, str], str] = relock_door,
) -> list[str]:
    """Post each context *head* needs judged (:data:`VOLATILE`: whenever its verdict changed); one line per post."""
    latest = {status.context: status for status in status_list(client, head)}
    rows: tuple[tuple[str, Callable[[], Verdict]], ...] = (
        (
            SESSION_BRANCH_CONTEXT,
            lambda: refused_verdict(sessionbranch.head_refusals(root, head, branch), f'{branch} is declared'),
        ),
        (
            PR_CURRENT_CONTEXT,
            lambda: refused_verdict(
                [f'{ALARM}{why}' for why in prcurrent.head_refusals(root, head, branch, integration)],
                f'{branch} holds origin/{integration} and a current lock'
                if prcurrent.judged(branch)
                else f'{branch} is not a judged pr/ head',
            ),
        ),
        (
            LAG_CONTEXT,
            lambda: _doored(_lock_lag(root, head, latest.get(LAG_CONTEXT), render), lambda: door(root, client, head)),
        ),
        (HOOKS_WIRED_CONTEXT, lambda: stamped_verdict(root, head, integration)),
    )
    lines = []
    for context, verdict in rows:
        held = latest.get(context)
        if held is not None and held.state in TERMINAL and context not in VOLATILE:
            continue
        state, text = verdict()
        if (
            context in VOLATILE
            and held is not None
            and (held.state, held.description) == (state, text[:DESCRIPTION_LIMIT])
        ):
            continue
        status_post(client, head, context=context, state=state, description=text)
        lines.append(f'{context}: {state}')
    return lines


def gates_wait(statuses: Sequence[CommitStatus]) -> str | None:
    """Why the head's :data:`GATES` do not all stand ``success``, or ``None``: what the merge decision reads."""
    latest = {status.context: status for status in statuses}
    waits = []
    for context in GATES:
        held = latest.get(context)
        if held is None:
            waits.append(f'{context} is not yet judged')
        elif held.state != 'success':
            waits.append(f'{context} is {held.state}: {held.description}')
    return '; '.join(waits) or None


def alarms_said(statuses: Sequence[CommitStatus]) -> str | None:
    """Each judged :data:`ALARMS` context not standing ``success``, named; ``None`` when none is. Never a wait."""
    latest = {status.context: status for status in statuses}
    red = [latest[c] for c in ALARMS if c in latest and latest[c].state != 'success']
    return '; '.join(f'{one.context} is {one.state}: {one.description}' for one in red) or None


def judge_heads(
    root: Path,
    origin: Client,
    children: Sequence[Child],
    gate: Callable[..., list[str]],
    monotonic: Callable[[], float],
    *,
    integration: str,
) -> list[str]:
    """*gate* on each child's head, oldest PR first, starting none once :data:`TICK_BUDGET_S` is spent.

    A gate that raises is one line for its head; the next head is still judged.
    """
    lines: list[str] = []
    start = monotonic()
    for child in sorted(children, key=lambda c: c.pr or 0):
        where = f'{child.branch} #{child.pr}'
        if monotonic() - start >= TICK_BUDGET_S:
            lines.append(f'{where}: gate waits for the next tick (budget {TICK_BUDGET_S:.0f} s spent)')
            continue
        try:
            lines += [
                f'{where}: {line}' for line in gate(root, origin, child.head, child.branch, integration=integration)
            ]
        except Exception as why:  # noqa: BLE001 -- one head's defect must not end the tick for the others
            lines.append(f'{where}: gate raised {type(why).__name__}: {why}')
    return lines


def run_pull(root: Path, client: Client, number: int, *, gate: Callable[..., list[str]] = judge) -> str:
    """:func:`judge` on PR *number*'s head: what GitHub's ``head-gates`` job runs for its event; the line said."""
    into = load_policy(root).integration
    pull = client.pr_view(number)
    if pull.base != into or not pull.head_sha:
        return f'#{number}: not judged -- only a PR into {into} is'
    lines = gate(root, client, pull.head_sha, pull.head, integration=into)
    return f'#{number} {pull.head_sha[:12]}: {"; ".join(lines) or "every head gate already judged"}'


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None, client: Client | None = None) -> int:
    """``forge headgate run --pr <N>``: post PR *N*'s head statuses. Exit 0 done, 2 refused."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge headgate', description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    running = verbs.add_parser('run', help="judge one PR's head: what a GitHub workflow job runs for its event")
    running.add_argument('--pr', type=int, required=True)
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        said = run_pull(root, client or client_for(root), args.pr)
    except (ForgeCallFailed, OSError, ValueError, subprocess.CalledProcessError) as failed:
        emit(f'[headgate] refused: {failed}', err=True)
        return 2
    emit(f'[headgate] {said}')
    return 0


# ORIGINAL: lock freshness and branch set as forge statuses on a PR head (2026-10-24).
__provenance__ = ('original',)

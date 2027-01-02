"""A SESSION BRANCH IS PROTECTED AT PUSH: three local invariants, judged on git's own pre-push lines.

User ruling 2026-10-13: every session has ONE branch it leads (``[tool.dev_lab.branchset] sessions``,
the integration branch among them), and that branch is protected for what it IS, never for where it is
checked out or which box pushes it -- both move.

``ONE-WRITER-PER-SESSION-BRANCH`` (P1) is git's own, and nothing is built for it (user ruling 2026-10-14:
no lease refs -- every push would read and write origin). LOCALLY a branch is checked out in at most one
worktree, so the sessions of one host and repo, one per worktree, never share a branch. REMOTELY a plain
push is compare-and-swap: origin refuses a non-fast-forward, so a writer working on a stale tip loses and
must merge first -- and P3 below refuses the force that would bypass it.

The invariants refused here by name, with NO network call beyond the push itself:

* ``PUBLISH-IS-THE-LOCAL-REF`` (P2) -- a push to ``refs/heads/X`` carries the local branch ``X``: its local
  ref, with ``HEAD`` resolved, IS ``refs/heads/X``. ``HEAD:X`` from another branch, ``Y:X`` and a bare sha
  are refused. Any checkout may publish ``X`` -- none needs it checked out. And EVERY local branch ``Y`` is
  published only as ``Y``: ``Y:Z`` and a bare push whose git upstream names another branch are refused, so a
  lane cut from ``origin/<integration>`` never lands there by accident. A detached HEAD and a bare sha name no
  branch, so they are refused onto EVERY branch (``git checkout --detach`` then ``HEAD:pr/x`` landed a lane on a
  ``pr/`` name, acme-consumer #5541) -- save the forge's own pushers' branches, :data:`MACHINE_BRANCHES`.
* ``SESSION-HISTORY-ONLY-GROWS`` (P3) -- the old remote tip git hands the hook is an ancestor of the new
  one; a forced non-fast-forward and a deletion are refused. ONE place: no other hook judges this.
* ``INTEGRATION-IS-MERGES-ONLY`` (P4) -- every new first-parent commit of the integration branch is a
  two-parent merge naming its branch in a ``Merged-Branch:`` trailer, and the merge audit
  (:func:`dev_lab.dev.mergeaudit.judge`, the SAME judgment the commit-msg hook makes) passes on it.
  Judged from ``[tool.dev_lab.integrator] merges_only_since`` forward: no retroactive check. ``"declaration"``
  (:data:`DECLARATION`) starts it after the first first-parent commit declaring that value -- a start no commit
  must name its own sha for: a new repo declares it in its root commit, a scaffolded one in its last scaffold
  commit before the first push.
* ``INTEGRATION-TAKES-ONLY-FORGE-MERGES`` (P5) -- once ``[tool.dev_lab.integrator] pr_merges_since`` is
  declared, the integration branch moves ONLY by the forge's server-side merge of a pull request
  (:mod:`dev_lab.dev.forgemerge`). Such a merge is on origin before any client holds it, so a client push
  that adds ANY first-parent commit past origin's tip (and past the declared start) is not one, and is refused.
  It replaces P4 for that branch. The ONE bypass is in the history: a push whose every new first-parent
  commit carries a non-empty ``Break-Glass: <reason>`` trailer is admitted (:mod:`dev_lab.dev.breakglass`), its
  heads' reviews unasked: the review is advisory (user rulings 2026-11-11/12), so it never holds a push either.
* ``ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES`` (P6) -- a push that creates or updates ``refs/heads/X`` lands only
  when the branch set admits ``X`` (:meth:`BranchSet.admits`: a declared long-lived branch, or one in an
  ``ephemeral`` namespace, default ``pr/*``). Fan-out ``lane/`` ``feat/`` ``fix/`` branches stay local; a
  task's work is published on its one ``pr/<task>/integration`` (D103). A deletion is P3's business, so origin's
  existing undeclared branches may still be deleted -- never automatically here -- and take no new push. Its door
  folds the branch into a task's ``pr/<task>/integration`` (:func:`dev_lab.dev.taskhead.fold_door`), never a rename
  to a feature head. Tags are not branches and are not judged. ``[tool.dev_lab.integrator] pr_heads =
  "integration"`` -- the FAMILY DEFAULT (user ruling D103; first D558, ONE-BRANCH-PER-SESSION, D218), which only a
  repo declaring ``"any"`` leaves -- narrows the set for EVERY pusher, human or agent, to
  :func:`dev_lab.dev.taskhead.admitted_heads`: its declared branches, each task's ``pr/<task>/integration[-<n>]``,
  ``pr/relock`` and its ``derived`` branches, and a task's SIDE branch ``pr/<task>/<name>``
  (:func:`dev_lab.dev.taskhead.side_task`, user ruling 2026-12-31: unfinished work is kept on origin) -- never as the
  head of a pull request (:func:`head_refusals`); a ``train/*`` or ``pr/<number>`` is refused naming the integration
  head to merge it into.
* ``PUSHED-HEAD-CARRIES-ITS-TASK`` (P7, user rulings D25 2026-11-17 and D103 2026-12-13) -- branch names follow
  the task, and a task publishes ONE branch: an AGENT session (:func:`~dev_lab.dev.native_session.session_of`)
  creates or updates a head in the task namespace (``[tool.dev_lab.branchset] task_heads``, default
  ``pr/<task>/integration``) only as ``<task>/integration[-<n>]`` or a side branch ``<task>/<name>`` of a task OPEN in
  the machine's task ledger (:func:`dev_lab.dev.taskledger.ledger`; user ruling 2026-11-23: the branch IS the task, no
  binding store). A flat ``pr/<feature>``, a ``pr/<number>`` and a ``train/*`` head are refused citing D103
  with the fold door, and a head naming a task the ledger does not hold open is refused naming the door. A task
  declaring a public alias (:func:`dev_lab.dev.taskledger.alias_of`) is pushed as ``<alias>/integration`` where the
  forge says the repo is public (:func:`dev_lab.dev.privatemarkers.repo_is_private`, the one visibility read;
  unreadable is public) and as ``<task>/integration`` elsewhere; the other spelling is refused naming the one to
  use. A human push and the forge (which holds no session) are not judged; local fan-out never reaches origin.

THE FORGE DECIDES; this hook is EARLY FEEDBACK (user ruling 2026-11-07: a family check never depends on a consumer's
local hook being current). The same :func:`refusals` runs on every open PR head as the forge's ``session-branch``
status (:func:`head_refusals`, :mod:`dev_lab.dev.forgeheadgate`), which the merge requires; the integration branch
itself is protected by the forge (:mod:`dev_lab.dev.forgeprotect`).

Every ref is judged by the declaration its pushed tip carries, never the working tree's; a deletion carries
no content, so it is judged by the integration branch's declaration (``origin/<integration>``, else the
trunk's, else ``HEAD``'s) -- never the deleted tip's, nor a stale checkout's. There is no bypass:
a guard that cannot judge (no branch set at that tip) refuses.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import forgerepo, metrics, sidebranch, taskhead
from dev_lab.dev._sessionbranch_task import MACHINE_BRANCHES, P7, off_task
from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.branchset import BranchSet, BranchSetNotDeclared, KitOlderThanCheckout, branchset_at
from dev_lab.dev.breakglass import BREAK_GLASS, reason
from dev_lab.dev.checkout import worktrees
from dev_lab.dev.lanepolicy import KIT_OLDER_DOOR, Policy, policy_at, unreadable_door
from dev_lab.dev.mergeaudit import MergeAuditError, judge
from dev_lab.dev.taskledger import slug_of, slug_on, task_of

__all__ = [
    'HOOK_ID',
    'MACHINE_BRANCHES',
    'MERGED_BRANCH',
    'P2',
    'P3',
    'P4',
    'P5',
    'P6',
    'P7',
    'head_refusals',
    'main',
    'merged_branch',
    'refusals',
]

P2: Final = 'PUBLISH-IS-THE-LOCAL-REF'
P3: Final = 'SESSION-HISTORY-ONLY-GROWS'
P4: Final = 'INTEGRATION-IS-MERGES-ONLY'
P5: Final = 'INTEGRATION-TAKES-ONLY-FORGE-MERGES'
P6: Final = 'ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES'
#: The id this guard runs under in ``githooks/base.toml``: its refusals are logged under it, so a bypass is too.
HOOK_ID: Final = 'session-branch'
#: The trailer an integration merge names its merged branch under.
MERGED_BRANCH: Final = 'Merged-Branch'
#: The ``merges_only_since`` value starting P4 after the first first-parent commit that declares it.
DECLARATION: Final = 'declaration'

_GIT: Final = shutil.which('git') or 'git'
_HEADS: Final = 'refs/heads/'
_REMOTES: Final = 'refs/remotes/'
_FIELDS: Final = 4
_PARENTS: Final = 2
_TRAILER: Final = re.compile(rf'^{MERGED_BRANCH}:\s*(\S+)\s*$', re.MULTILINE)

#: What every refusal here ends with: this hook is early feedback, the forge's status is the gate.
EARLY: Final = (
    f'  (early feedback: the forge posts this judgment as the {HOOK_ID!r} status on the PR head, and the merge '
    'requires it)'
)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=False, timeout=120
    )


def _zero(sha: str) -> bool:
    return set(sha) == {'0'}


def merged_branch(message: str) -> str | None:
    """The branch a merge commit's ``Merged-Branch:`` trailer names, or ``None``."""
    found = _TRAILER.findall(message)
    return found[-1] if found else None


def _declaring(root: Path, new: str) -> str:
    """The first first-parent commit of *new* whose integrator table declares ``merges_only_since = "declaration"``."""
    for sha in _git(root, 'rev-list', '--first-parent', '--reverse', new).stdout.split():
        try:
            if policy_at(root, sha).merges_only_since == DECLARATION:
                return sha
        except ValueError:
            continue
    return ''


def _merges_only(root: Path, policy: Policy, old: str, new: str) -> list[str]:
    """P4 over the first-parent commits *new* adds to the integration branch past *old* and the declared start."""
    since = policy.merges_only_since
    if _zero(old) and not since:
        return [
            (
                f'{P4}: this push CREATES {policy.integration}, so its whole history would be judged; declare '
                f'[tool.dev_lab.integrator] merges_only_since = "<sha>" to start the rule there (a new repo: '
                f'"{DECLARATION}" starts it after the first commit declaring it -- its root or last scaffold commit)'
            )
        ]
    if since == DECLARATION:
        since = _declaring(root, new)
    excluded = [f'^{sha}' for sha in (old, since) if sha and not _zero(sha)]
    listed = _git(root, 'rev-list', '--first-parent', '--reverse', new, *excluded)
    if listed.returncode != 0:
        return [f'{P4}: cannot list the new commits of {policy.integration}: {listed.stderr.strip()}']
    found = []
    for sha in listed.stdout.split():
        parents = _git(root, 'rev-list', '--parents', '-n', '1', sha).stdout.split()[1:]
        message = _git(root, 'log', '-1', '--format=%B', sha).stdout
        if len(parents) != _PARENTS:
            found.append(f'{P4}: {sha[:12]} is not a merge ({len(parents)} parent(s)); land it as a forge-merged PR')
            continue
        name = merged_branch(message)
        if name is None or name == policy.integration:
            found.append(f'{P4}: {sha[:12]} names no {MERGED_BRANCH}: <branch> trailer; land it as a forge-merged PR')
            continue
        try:
            problems = judge(root, parents, sha, message, roots=policy.test_roots, label=sha[:12])
        except MergeAuditError as error:
            problems = (str(error),)
        found += [f'{P4}: {sha[:12]} merge-audit: {problem}' for problem in problems]
    return found


def _forge_merges_only(root: Path, policy: Policy, old: str, new: str) -> list[str]:
    """P5: the first-parent commits *new* adds past origin's *old* and the declared start -- every one refused."""
    excluded = [f'^{sha}' for sha in (old, policy.pr_merges_since) if not _zero(sha)]
    listed = _git(root, 'rev-list', '--first-parent', new, *excluded)
    if listed.returncode != 0:
        return [f'{P5}: cannot list the new commits of {policy.integration}: {listed.stderr.strip()}']
    added = listed.stdout.split()
    messages = {sha: _git(root, 'log', '-1', '--format=%B', sha).stdout for sha in added}
    unglassed = [sha for sha in added if not reason(messages[sha])]
    if not unglassed:
        _record_break_glass(root, new, messages)
        return []
    return [
        (
            f'{P5}: this push adds {len(added)} commit(s) to {policy.integration}, {len(unglassed)} with no '
            f'{BREAK_GLASS}: <reason> trailer (newest {unglassed[0][:12]}); it moves only by the forge merging a '
            f'pull request. Push a pr/<topic> branch and open a PR into {policy.integration} instead -- or, '
            f'only when the forge itself is down or its auto-merge broken, give EVERY new commit a '
            f'{BREAK_GLASS}: <reason> trailer'
        )
    ]


def _record_break_glass(root: Path, new: str, messages: dict[str, str]) -> None:
    """The metrics of an admitted Break-Glass push: one bypass, and one hand action per commit it carries.

    *messages* maps each new first-parent commit to its message, newest first as ``rev-list`` lists them.
    """
    if not messages:
        return
    repo = metrics.repo_of(root)
    metrics.record(metrics.BYPASS, root=root, repo=repo, rule=HOOK_ID, reason=BREAK_GLASS, vcs_ref_head_revision=new)
    for sha, message in reversed(messages.items()):
        branch = merged_branch(message) or ''
        metrics.break_glass(root, repo=repo, sha=sha, branch=branch, reason=reason(message))


def _local(root: Path, local: str) -> str:
    if local != 'HEAD':
        return local
    done = _git(root, 'symbolic-ref', '-q', 'HEAD')
    return done.stdout.strip() if done.returncode == 0 else 'a detached HEAD'


def _judge_ref(root: Path, policy: Policy, fields: Sequence[str]) -> list[str]:
    """P2, P3 and P4 for one pre-push line whose remote ref is a guarded branch."""
    local, sha, remote, old = fields
    branch = remote[len(_HEADS) :]
    if _zero(sha):
        door = (
            f'retire {branch} from [tool.dev_lab.branchset] sessions first (a frozen change, the user receipt), '
            f'then python -m dev_lab.dev.branchprune delete {branch}'
        )
        return [f'{P3}: deleting {branch} is refused; a declared session branch only grows\n    Door: {door}']
    found = []
    if (named := _local(root, local)) != remote:
        found.append(
            f'{P2}: {branch} is published only from the local branch {branch}, not {named}; '
            f'merge into {branch} and push `{branch}`'
        )
    if not _zero(old) and _git(root, 'merge-base', '--is-ancestor', old, sha).returncode != 0:
        found.append(
            f'{P3}: {branch} at {old[:12]} on origin is not an ancestor of {sha[:12]}; history only grows\n'
            f'    Door: fetch, merge origin/{branch} into {branch}, push again (never force)'
        )
    if branch == policy.integration and policy.pr_merges_since:
        found += _forge_merges_only(root, policy, old, sha)
    elif branch == policy.integration:
        found += _merges_only(root, policy, old, sha)
    if found and (door := forgerepo.door_line(created=_zero(old) and branch in {policy.trunk, policy.integration})):
        found[-1] = f'{found[-1]}\n{door}'
    return found


def _bound_slug() -> str | None:
    """The slug of the open task the cwd's branch works on, or ``None`` (no task branch, or none open)."""
    try:
        task = task_of(Path.cwd())
    except ValueError, LookupError:
        return None
    return None if task is None else slug_of(task)


def _fold_target(*branches: str) -> str:
    """The integration branch work on *branches* folds into: the first one's task, else the cwd's, else ``<task>``."""
    return taskhead.default_head(next(filter(None, map(slug_on, branches)), None) or _bound_slug() or '<task>')


def _undeclared(root: Path, declared: BranchSet, policy: Policy | None, branch: str, *, proposed: bool) -> list[str]:
    """P6 for a create or update of *branch*: refused unless the branch set (narrowed by ``pr_heads``) admits it.

    A task's side branch is admitted as :mod:`dev_lab.dev.sidebranch` rules, and never *proposed*: the head of a pull
    request.
    """
    if declared.admits(branch) and policy is not None and policy.pr_heads == 'integration':
        if not proposed and taskhead.side_task(branch) is not None:
            return [f'{P6}: {why}' for why in sidebranch.refusal(root, branch)]
        return _not_integration_head(declared, policy, branch)
    if declared.admits(branch):
        return []
    names = ', '.join(sorted(declared.declared))
    globs = ', '.join(declared.ephemeral) or 'none'
    return [
        (
            f'{P6}: origin holds only the declared branches ({names}) and the ephemeral namespaces ({globs}), '
            f'not {branch}\n    {taskhead.fold_door(branch, _fold_target(branch))}'
        )
    ]


def _not_integration_head(declared: BranchSet, policy: Policy, branch: str) -> list[str]:
    """P6 under ``pr_heads = "integration"``: only :func:`taskhead.admitted_heads` lands; the door folds the rest."""
    machine = MACHINE_BRANCHES | {row.branch for row in policy.derived}
    if taskhead.task_of(branch) is not None or branch in taskhead.admitted_heads(declared.declared, machine):
        return []
    task, _, feature = branch.removeprefix('pr/').partition('/')
    named = task if branch.startswith('pr/') and feature else ''  # pr/<task>/<feature> names its task
    target = taskhead.default_head(named or '<task>')
    return [
        (
            f'{P6}: this repo proposes ONE branch per task (pr_heads = "integration", ONE-BRANCH-PER-SESSION, D558) '
            f'-- its declared branches, {target} and its machine branches -- not {branch}; a side branch is '
            f'pushed as pr/<task>/<name> and folded, never proposed\n    {taskhead.fold_door(branch, target)}'
        )
    ]


def _misnamed(root: Path, local: str, target: str, sha: str, old: str) -> list[str]:
    """P2 for a branch no session declares: a local branch lands only as itself, a detached tip only on a machine's.

    A bare tip RESTORES a branch origin lost (#1991): admitted when origin holds no *target* (*old* is zero) and the
    local branch *target* already contains *sha* -- an older tip of that very branch, its later commits withheld.
    """
    if _zero(old) and _git(root, 'merge-base', '--is-ancestor', sha, f'{_HEADS}{target}').returncode == 0:
        return []
    named = _local(root, local)
    if named == f'{_HEADS}{target}':
        return []
    if named.startswith(_HEADS):
        branch = named[len(_HEADS) :]
        own = f'Door: python -m dev_lab.dev.netverb -- git push origin {branch}'
        into = _fold_target(target, branch) if target.startswith('pr/') else branch
        exit_text = own if into == branch else taskhead.fold_door(branch, into)
        return [f'{P2}: the local branch {branch} is published only as {branch}, not {target}\n    {exit_text}']
    if target in MACHINE_BRANCHES:
        return []
    return [f'{P2}: {target} lands only from a local branch, not {named}\n    {_publish_door(root, target, sha)}']


#: The restore door every bare-tip refusal names (#1991): a lost branch returns at a tip its local branch holds.
_RESTORE: Final = (
    '; or, to RESTORE {target} where origin lost it at an older tip the local branch {target} already contains '
    '(its later commits withheld): python -m dev_lab.dev.netverb -- git push origin <sha>:refs/heads/{target}'
)


def _publish_door(root: Path, target: str, sha: str) -> str:
    """The door for a tip pushed bare onto *target*: point the local branch at it, or push from its worktree."""
    tree = next((tree for tree, name in worktrees(root) or () if name == target), None)
    if tree is not None:
        return (
            f'Door: {target} is checked out in the worktree {tree.as_posix()}; move it there to {sha[:12]} and push '
            f'from there: python -m dev_lab.dev.netverb -- git push origin {target}{_RESTORE.format(target=target)}'
        )
    return (
        f'Door: point the local branch at the tip and push it as itself: `git branch -f {target} {sha}` '
        f'then python -m dev_lab.dev.netverb -- git push origin {target}{_RESTORE.format(target=target)}'
    )


def _deletion_rev(root: Path) -> str:
    """The rev a deletion is judged by: ``origin/<integration>``, else ``origin/<trunk>``, else ``HEAD``.

    The names come from ``HEAD``'s ``[tool.dev_lab.integrator]``; when it cannot be read, ``HEAD`` itself is the
    rev, so the deletion is refused by name there: a stale checkout must not decide what deleting a ref means.
    """
    try:
        policy = policy_at(root, 'HEAD')
    except ValueError, OSError, subprocess.CalledProcessError:
        return 'HEAD'
    for name in (policy.integration, policy.trunk):
        rev = f'{_REMOTES}origin/{name}'
        if _git(root, 'rev-parse', '-q', '--verify', f'{rev}^{{commit}}').returncode == 0:
            return rev
    return 'HEAD'


def _trusted(root: Path, pushed: Policy | None, old: str) -> Policy | None:
    """*pushed*, unless it drops or renames the integration branch origin's tip *old* declares: then that one.

    Fail closed: a push cannot switch the integration audits off by dropping (*pushed* ``None``) or renaming
    the table it is judged by -- such a change is judged by the declaration origin already holds, and binds
    once it lands. A pushed table that keeps the name still binds at once, so a tightening applies.
    """
    if _zero(old) or _git(root, 'cat-file', '-e', f'{old}^{{commit}}').returncode != 0:
        return pushed
    try:
        held = policy_at(root, old)
    except ValueError, subprocess.CalledProcessError:
        return pushed
    return held if pushed is None or held.integration != pushed.integration else pushed


def _unreadable(at: str, label: str, ref: str, table: str, exc: Exception) -> str:
    """P2's refusal when *at*'s ``[tool.dev_lab.<table>]`` cannot be read: the file, why, and the door.

    Delegates door selection to :func:`dev_lab.dev.lanepolicy.unreadable_door` so an exception already carrying its own
    ``Door:`` line (such as :class:`~dev_lab.dev.lanepolicy.KitOlderThanDeclaration` or
    :class:`~dev_lab.dev.branchset.KitOlderThanCheckout`) never emits a duplicate second ``Door:`` line.
    """
    door = (
        KIT_OLDER_DOOR
        if isinstance(exc, KitOlderThanCheckout) and not names_its_door(str(exc))
        else unreadable_door(exc, at=at, label=label, table=table)
    )
    head = (
        f'{P2}: {label} declares no readable {table.replace("branchset", "branch set")} ([tool.dev_lab.{table}] in '
        f'{at}:pyproject.toml), so {ref} cannot be judged: {exc}'
    )
    return f'{head}\n    {door}' if door else head


def refusals(root: Path, lines: str, env: Mapping[str, str] | None = None, *, proposed: bool = False) -> list[str]:
    """Every refusal for the push *lines* describe, from local reads; *env* names the pushing session (P7).

    *proposed*: each ref is the head of an open pull request, which a task's side branch may not be.

    Each ref is judged by the declaration its PUSHED tip carries -- never the working tree's. A deletion
    pushes no content, so it is judged by the integration branch's (:func:`_deletion_rev`), never the deleted
    ref's old tip, which may predate or outlive the table.
    """
    env = os.environ if env is None else env
    found: list[str] = []
    for fields in (line.split() for line in lines.splitlines()):
        if len(fields) != _FIELDS or not fields[2].startswith(_HEADS):
            continue
        at = _deletion_rev(root) if _zero(fields[1]) else fields[1]
        label = at if _zero(fields[1]) else at[:12]
        try:
            declared = branchset_at(root, at)
        except (BranchSetNotDeclared, ValueError, subprocess.CalledProcessError) as exc:
            found.append(_unreadable(at, label, fields[2], 'branchset', exc))
            continue
        try:
            policy: Policy | None = policy_at(root, at)
        except (ValueError, subprocess.CalledProcessError) as exc:
            found.append(_unreadable(at, label, fields[2], 'integrator', exc))
            policy = None
        if not _zero(fields[1]):
            found += _undeclared(root, declared, policy, fields[2][len(_HEADS) :], proposed=proposed)
            found += off_task(root, declared, fields[2][len(_HEADS) :], env, new=_zero(fields[3]))
        if fields[2] in {f'{_HEADS}{name}' for name in declared.sessions | {declared.trunk}}:
            if (judged := _trusted(root, policy, fields[3])) is not None:
                found += _judge_ref(root, judged, fields)
        elif not _zero(fields[1]):
            found += _misnamed(root, fields[0], fields[2][len(_HEADS) :], fields[1], fields[3])
    return found


def head_refusals(root: Path, sha: str, branch: str) -> list[str]:
    """:func:`refusals` for *branch* at *sha* as a forge holds an open PR head: published as itself, created.

    The forge's ``session-branch`` status (:mod:`dev_lab.dev.forgeheadgate`) calls this, so a stale or missing
    pre-push shim never disarms the rule. The forge pushes for no session, so P7 is the pusher's alone.
    """
    ref = f'{_HEADS}{branch}'
    return refusals(root, f'{ref} {sha} {ref} {"0" * 40}', env={}, proposed=True)


def main(argv: Sequence[str] | None = None) -> int:
    """The pre-push hook: git's ref lines on stdin; exit 1 refuses, 0 publishes."""
    del argv  # git passes the remote name and url; nothing here reads the remote
    top = _git(Path.cwd(), 'rev-parse', '--show-toplevel').stdout.strip()
    found = refusals(Path(top or Path.cwd()), '' if sys.stdin.isatty() else sys.stdin.read())
    if found:
        emit('\n'.join(['', *(f'  REFUSED: {line}' for line in found), EARLY, '']), err=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))

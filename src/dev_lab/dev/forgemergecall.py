"""The forge's merge calls: merge one judged PR head, or have the forge merge it once its decision is green.

Split out of :mod:`dev_lab.dev.forgemerge` (the merge DECISION): these WRITE to the forge, on either backend.
The merge is a MERGE COMMIT (never squash or rebase: the merge audit reads merge commits), pinned to the judged head.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev import forgepr, forgestatus, sessionprs, taskhead
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgework import GITHUB
from dev_lab.dev.prcurrent import HOOK_ID, RULE, SYNC

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['MERGE_REFUSALS', 'MergeRefused', 'auto_merge', 'delete_merged_head', 'merge']

#: GitHub's answer to deleting a ref that is already gone (a repo that auto-deletes head branches on merge).
_REF_GONE: Final = 'Reference does not exist'
_NOT_FOUND: Final = 404
_UNPROCESSABLE: Final = 422
#: The statuses a forge refuses a MERGE with for a cause the PR carries (a conflict, an unmet check, a moved head):
#: Gitea 405 (a conflict reads "Please try again later"), GitHub 405 "not mergeable" and 409 "Head branch was modified".
MERGE_REFUSALS: Final = frozenset({405, 409, _UNPROCESSABLE})
#: GitHub's ``mergeable_state`` of a PR that conflicts with its base.
_DIRTY: Final = 'dirty'
_RED: Final = frozenset({'failure', 'error'})


class MergeRefused(ForgeCallFailed):
    """The forge refused a merge; its message is the cause the PR carries and its door, its report the call's.

    A :class:`ForgeCallFailed`, so every door already catching a failed merge says this line, never a traceback.
    """

    def __init__(self, said: str, refused: ForgeCallFailed) -> None:
        """Carry *refused*'s report, said as *said*."""
        super().__init__(refused.report)
        self.args = (said,)


#: GitHub's native auto-merge, as a merge commit (never squash or rebase: the merge audit reads merge commits).
_AUTO_MERGE: Final = (
    'mutation($id: ID!) { enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: MERGE}) '
    '{ clientMutationId } }'
)


def auto_merge(client: Client, number: int) -> str:
    """Have PR *number* merged once its merge decision is green; the line said. Who MERGES is the forge's.

    Gitea: nothing to ask -- the serve tick merges on the decision (:func:`dev_lab.dev.forgemerge.judged`). GitHub:
    its native auto-merge, a merge commit, which waits on the branch's required checks
    (:data:`~dev_lab.dev.forgecontexts.MERGE_READY_CONTEXT` among them). A refusal GitHub answers (auto-merge off
    for the repository, a PR already mergeable) is said, never raised: the job that posts the decision
    merges a ready PR itself (:func:`dev_lab.dev.forgemergeready.ready`).
    """
    if client.backend is not GITHUB:
        return f'#{number}: the forge serve tick merges it once its merge decision is green'
    node = client.call('GET', f'{client.repo}/pulls/{number}')['node_id']
    answer = client.call('POST', '/graphql', {'query': _AUTO_MERGE, 'variables': {'id': node}})
    if errors := answer.get('errors'):
        return f'#{number}: auto-merge NOT enabled -- {errors[0].get("message", errors[0])}'
    return f'#{number}: auto-merge enabled -- GitHub merges it (a merge commit) once its required checks are green'


def merge(client: Client, number: int, *, head: str, message: str, delete_branch: bool, force: bool = False) -> str:
    """Ask the forge to merge PR *number* at *head* with a merge commit saying *message*; the head-delete line said.

    *force* is break-glass's alone (:meth:`dev_lab.ops.breakglassforge.ClientForge.merge`): the merge is asked to
    OVERRIDE the branch's unmet required checks. Gitea overrides them only when the request says so
    (``force_merge``) AND its login is one the protection admits -- a repository admin, or its bypass allowlist
    (:mod:`dev_lab.dev._protect_gitea`); unasked, it refuses a merge whose required check is pending or red even
    from that login (measured 2026-11-22 on a repo whose one branch requires its check workflow). GitHub has no
    such flag: the ruleset's bypass actor merges past it as itself. Every other door leaves it ``False``.

    Both forges refuse a *head* that is no longer the PR's (Gitea ``head_commit_id``, GitHub ``sha``). The merged PR
    ends in every session record holding it (:func:`dev_lab.dev.sessionprs.ended`). *delete_branch* (the caller's
    branch-set judgment: an ephemeral head, never a declared long-lived branch) then deletes the head branch
    LOSSLESSLY, on both forges alike (:func:`delete_merged_head`); the forge's own delete-on-merge is never asked, as
    it deletes whatever the branch holds by then. A delete that fails or is withheld is SAID in the returned line,
    never raised and never retried: the merge stands.

    A forge's refusal of the merge request itself (:data:`MERGE_REFUSALS`; never a step after it) raises
    :class:`MergeRefused` naming its cause and door (:func:`_why`): a conflict with the base, a head that is not
    current, else the forge's own text.
    """
    _merge(client, number, head=head, message=message, force=force)
    return delete_merged_head(client, number, head=head) if delete_branch else ''


def delete_merged_head(client: Client, number: int, *, head: str) -> str:
    """Delete merged PR *number*'s head branch on origin when that loses nothing; the line said.

    LOSSLESS: the forge holds the PR merged (its ``merged`` flag and merge sha), the PR's head is the *head* that was
    merged, and the branch's tip on the forge is still that *head* -- so every commit on it is in the base through
    the merge commit. A fork's branch is never deleted, nor the PR's own base. Every open PR STACKED on the branch is
    first retargeted to the merged PR's base with one comment saying why
    (:func:`dev_lab.dev.forgepr.retarget_children`): a forge CLOSES a PR whose base branch is deleted (dev-lab #1003).
    A branch already gone is the delete done. ONE call, never a retry loop: a refusal is said, naming the branch.
    """
    landed = client.pr_view(number)
    branch = landed.head
    if (withheld := _withheld(client, landed, head)) is not None:
        return withheld
    forgepr.retarget_children(client, branch, onto=landed.base, landed=number)
    try:
        _delete_head(client, branch)
    except ForgeCallFailed as refused:
        return f'head branch {branch} NOT deleted: {refused}'
    return f'head branch {branch} deleted (its {head[:12]} is in {landed.base} by merge {landed.merge_sha[:12]})'


def _withheld(client: Client, landed: PullRequest, head: str) -> str | None:
    """Why merged *landed*'s head branch may not be deleted losslessly, or ``None``: its tip is the merged *head*.

    A task's integration branch is never deleted (O78): it outlives every landing (:func:`taskhead.outlives_landing`).
    """
    branch = landed.head
    kept = f'head branch {branch} KEPT'
    if taskhead.outlives_landing(branch):
        return f'{kept}: {taskhead.LONG_LIVED}'
    why = (
        f'the forge does not hold #{landed.number} merged, so its commits are not known in {landed.base}'
        if not landed.merged or not landed.merge_sha
        else f'{"a fork" if landed.fork else "the base"} branch is never deleted by a merge'
        if landed.fork or branch == landed.base
        else f'#{landed.number} head is {landed.head_sha[:12]}, not the merged {head[:12]}'
        if landed.head_sha != head
        else ''
    )
    if why:
        return f'{kept}: {why}'
    try:
        found = client.call('GET', f'{client.repo}/branches/{urllib.parse.quote(branch, safe="")}')
    except ForgeCallFailed as unread:
        if _gone(unread):
            return f'head branch {branch} already gone'
        return f'{kept}: its tip could not be read ({unread}); delete it with branchprune once it can'
    commit = cast('dict[str, str]', found.get('commit') or {})
    tip = commit.get('id') or commit.get('sha') or ''
    if tip != head:
        return f'{kept}: it moved to {tip[:12] or "an unread tip"} past the merged {head[:12]}; that work is unlanded'
    return None


def _asked(client: Client, method: str, number: int, head: str, body: Mapping[str, object]) -> None:
    """The merge request ITSELF; its refusal (:data:`MERGE_REFUSALS`) is :class:`MergeRefused`, never a later step's."""
    try:
        client.call(method, f'{client.repo}/pulls/{number}/merge', body)
    except ForgeCallFailed as refused:
        if refused.final not in MERGE_REFUSALS:
            raise
        raise MergeRefused(_why(client, number, head, refused), refused) from refused


def _why(client: Client, number: int, head: str, refused: ForgeCallFailed) -> str:
    """Why the forge refused merging PR *number*, read off the PR: a conflict, a stale head, else the forge's text.

    A conflict is Gitea ``mergeable: false`` or GitHub ``mergeable_state: dirty``; a stale head is a red
    PR-HEAD-IS-CURRENT status (``pr-current``) on *head*. A read failing here leaves the forge's own text.
    """
    name = f'{client.forge.owner}/{client.forge.repo}#{number}'
    try:
        pull = client.call('GET', f'{client.repo}/pulls/{number}')
        base, branch = pull['base']['ref'], pull['head']['ref']
        if pull.get('mergeable_state') == _DIRTY or (client.backend is not GITHUB and pull.get('mergeable') is False):
            return (
                f'{name} conflicts with {base}: merge {base} into {branch} -- {SYNC}, resolve, push '
                f'(the forge answered: {refused})'
            )
        stale = [one for one in forgestatus.status_list(client, head) if one.context == HOOK_ID and one.state in _RED]
    except (ForgeCallFailed, KeyError, TypeError) as unread:
        return f'{name}: the forge refused the merge: {refused} (its cause could not be read: {unread})'
    if stale:
        why = stale[0].description
        return f'{name}: its head is not current ({RULE}): {why} -- {SYNC}, push (the forge answered: {refused})'
    return f'{name}: the forge refused the merge: {refused}'


def _merge(client: Client, number: int, *, head: str, message: str, force: bool) -> None:
    title, _, body = message.partition('\n\n')
    if client.backend is GITHUB:
        _asked(
            client,
            'PUT',
            number,
            head,
            {'commit_title': title, 'commit_message': body, 'sha': head, 'merge_method': 'merge'},
        )
        sessionprs.ended(client.forge, number)
        return
    asked = {
        'Do': 'merge',
        'MergeTitleField': title,
        'MergeMessageField': body,
        'head_commit_id': head,
        'delete_branch_after_merge': False,
    }
    _asked(client, 'POST', number, head, asked | ({'force_merge': True} if force else {}))
    sessionprs.ended(client.forge, number)


def _gone(refused: ForgeCallFailed) -> bool:
    """Whether *refused* says the branch is already gone: 404, or GitHub's 422 "Reference does not exist"."""
    last = refused.report.attempts[-1] if refused.report.attempts else None
    code = last.returncode if last else 0
    return code == _NOT_FOUND or (code == _UNPROCESSABLE and _REF_GONE in (last.output if last else ''))


def _delete_head(client: Client, branch: str) -> None:
    """Delete *branch* (GitHub ``git/refs``, Gitea ``branches``); already gone is deleted, any other refusal raises."""
    quoted = urllib.parse.quote(branch, safe='')
    route = f'git/refs/heads/{branch}' if client.backend is GITHUB else f'branches/{quoted}'
    try:
        client.call('DELETE', f'{client.repo}/{route}')
    except ForgeCallFailed as refused:
        if not _gone(refused):
            raise


# ORIGINAL: split out of forgemerge inside the kit by responsibility (2026-11-13); no consumer held them.
__provenance__ = ('original',)

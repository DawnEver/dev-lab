"""``forge pr close|edit|retarget``: the pull request writes that change one PR's state, body or base, on both forges.

Split from :mod:`dev_lab.dev.forgecli` at the module-size band (2026-11-25); the door parses, this writes.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev._forge_records import draft_title, pull_of, ready_title
from dev_lab.dev.branchset import declared_branchset
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgework import GITHUB
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.prcontinue import continued

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

    from dev_lab.dev._forge_records import Issue
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'close_landed',
    'create_refused',
    'declared_bases',
    'landed_at',
    'pr_close',
    'pr_edit',
    'pr_retarget',
    'reopen',
    'retarget_children',
    'retarget_refusal',
]


def create_refused(head: str, base: str, cause: object) -> str:
    """The ONE line a ``pr create`` that opened nothing says: its cause and its door (EVERY-WALL-TEACHES).

    A head the forge does not hold (GitHub's 422 ``head invalid``, Gitea's 404/422) is the common cause, so the door
    names the push before the retry.
    """
    reason = ' '.join(str(cause).split()) or type(cause).__name__
    return (
        f'[forge] pr create REFUSED -- no PR was opened from {head} into {base}: {reason}. Door: push the head '
        f'(python -m dev_lab.dev.netverb -- git push origin {head}), check the base exists, then re-run pr create'
    )


def pr_close(client: Client, number: int, reason: str) -> PullRequest:
    """Close pull request *number*, commenting *reason* first so the record says why; its branch stays.

    An empty *reason* is refused before any call: a close nobody can explain is not a record.
    """
    if not reason.strip():
        said = f'pr close {number}: a reason is required (--reason "<why>")'
        raise ValueError(said)
    client.issue_comment(number, f'closed: {reason.strip()}')
    return pull_of(client.call('PATCH', f'{client.repo}/pulls/{number}', {'state': 'closed'}))


_GIT: Final = shutil.which('git') or 'git'
#: A sha a merge answer names (``merged untested ... at <sha> into <branch>``).
_AT_SHA: Final = re.compile(r'\bat ([0-9a-f]{7,40})\b')


def close_landed(client: Client, root: Path, pull: PullRequest, said: str, head: str) -> str:
    """Close *pull* when the fetched ``origin/<base>`` holds a sha *said* names, or *head*; that sha, else ``''``.

    For a merge the server reports done while the forge still shows the PR open: the branch is the fact.
    """
    if not run_network_verb(['git', 'fetch', '-q', 'origin', pull.base], cwd=root).ok:
        return ''
    for sha in (*_AT_SHA.findall(said), head):
        if sha and _git_in(root, 'merge-base', '--is-ancestor', sha, f'origin/{pull.base}').returncode == 0:
            pr_close(client, pull.number, f'merged as {sha} into {pull.base}: {said}')
            return sha
    return ''


def landed_at(root: Path, pull: PullRequest, at: str) -> str | None:
    """``--at``: *at* as a full sha when it is the head or an ancestor of it, else ``None``.

    Never collapsed to ``''`` when it IS the head: the PR's forge merge lands whatever head the forge holds by then
    (v1 #3364 landed a commit pushed after the review), so a named sha always takes the exact path (a merge commit
    of THAT sha, :func:`dev_lab.ops.breakglassforge.merge_at`).

    ``None`` is refused, and said with its door.

    The PR head is fetched (``refs/pull/<n>/head``, through the retry door) only when this checkout lacks a commit.
    """

    def full() -> str:
        return _git_in(root, 'rev-parse', '--verify', '--quiet', f'{at}^{{commit}}').stdout.strip()

    held = _git_in(root, 'cat-file', '-e', f'{pull.head_sha}^{{commit}}').returncode == 0
    if not (sha := full()) or not held:
        run_network_verb(['git', 'fetch', '--quiet', 'origin', f'refs/pull/{pull.number}/head'], cwd=root)
        sha = full()
    head = pull.head_sha[:12]
    if not sha:
        emit(f'[breakglass] --at {at} names no commit this checkout or #{pull.number} head {head} holds. Door: name a '
             f'commit of its branch (git log {head}), full or abbreviated', err=True)  # fmt: skip
        return None
    if _git_in(root, 'merge-base', '--is-ancestor', sha, pull.head_sha).returncode != 0:
        emit(f'[breakglass] {sha[:12]} is not an ancestor of #{pull.number} head {head}: --at lands only a commit the '
             f'PR holds. Door: name a commit of its branch (git log {head}), or push the reviewed one to it',
             err=True)  # fmt: skip
        return None
    return sha


def _git_in(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                     check=False, timeout=120)  # fmt: skip


def reopen(client: Client, number: int, reason: str, *, pull: bool) -> Issue | PullRequest:
    """Reopen issue or pull request *number*, commenting *reason* first so the record says why it came back.

    The close it undoes was a mistake someone must be able to read (a wrong fold, a wrong supersede); an empty
    *reason* is refused before any call, like a close.
    """
    if not reason.strip():
        said = f'{"pr" if pull else "issue"} reopen {number}: a reason is required (--reason "<why>")'
        raise ValueError(said)
    client.issue_comment(number, f'reopened: {reason.strip()}')
    if pull:
        return pull_of(client.call('PATCH', f'{client.repo}/pulls/{number}', {'state': 'open'}))
    client.call('PATCH', f'{client.repo}/issues/{number}', {'state': 'open'})
    return client.issue_view(number)


def pr_edit(
    client: Client, number: int, *, body: str | None = None, append: Sequence[str] = (), title: str | None = None
) -> PullRequest:
    """Retitle pull request *number* and/or set its body to *body* or add the *append* lines after the one it holds.

    The body is READ before a retitle or append, so another writer's text stays and the draft state is kept: a
    retitle never readies or drafts a PR (ready is its own decision, forge pr draft). A CONTINUATION KEEPS ITS MARK
    (:func:`~dev_lab.dev.prcontinue.continued`): its title's ``(continues #N)`` and its body's first line are what the
    merge admits it by, and a text written without them left it waiting as an external PR (2026-12-30). At most one
    body change;
    nothing to write at all is refused before any call (consumer v1 #1735: a retitle had no door).
    """
    retitle = (title or '').strip()
    if body is not None and append:
        said = f'pr edit {number}: give one body change, a body (--body B, --body-file F) or lines (--append-line L)'
        raise ValueError(said)
    if body is None and not append and not retitle:
        said = (
            f'pr edit {number}: nothing to write -- give a title (--title T), a body (--body B, --body-file F) '
            'or lines (--append-line L)'
        )
        raise ValueError(said)
    fields: dict[str, str] = {}
    held = client.pr_view(number)
    follows = continued(held)
    if retitle:
        mark = f' (continues #{follows})' if follows is not None else ''
        fields['title'] = _retitled(client, held, retitle if retitle.endswith(mark) else retitle + mark)
    if append:
        previous = held.body.rstrip('\n')
        body = '\n'.join([*([previous] if previous else []), *append]) + '\n'
    if body is not None and follows is not None and not body.startswith(f'Continues #{follows}:'):
        body = f'{held.body.partition("\n")[0]}\n\n{body}'
    if body is not None:
        fields['body'] = body
    return pull_of(client.call('PATCH', f'{client.repo}/pulls/{number}', fields))


def _retitled(client: Client, held: PullRequest, title: str) -> str:
    """Change the visible title without moving the PR through the draft gate."""
    title_draft = ready_title(held.title) != held.title
    if held.draft and (client.backend is not GITHUB or title_draft):
        return draft_title(title)
    if ready_title(title) != title:
        said = (
            f'pr edit {held.number}: remove the draft marker from --title; '
            f'use forge pr draft {held.number} to change state'
        )
        raise ValueError(said)
    return title


def pr_retarget(client: Client, number: int, base: str, *, allowed: Collection[str], reason: str) -> PullRequest:
    """Move pull request *number* onto *base*, commenting *reason* first so the record says why.

    PRS-TARGET-INTEGRATION: *base* must be one of *allowed* -- the integration branch or a declared long-lived
    branch (:attr:`~dev_lab.dev.branchset.BranchSet.declared`); any other base is refused before any call.
    """
    if said := retarget_refusal(number, base, allowed):
        raise ValueError(said)
    client.issue_comment(number, f'retargeted onto `{base}`: {reason.strip()}')
    return pull_of(client.call('PATCH', f'{client.repo}/pulls/{number}', {'base': base}))


def retarget_refusal(number: int, base: str, allowed: Collection[str]) -> str:
    """Why PR *number* may not move onto *base* (not one of *allowed*), or ``''`` when it may."""
    if base in allowed:
        return ''
    return (
        f'pr retarget {number}: {base!r} is not a declared base -- a PR targets the integration branch or a '
        f'declared branch ({", ".join(sorted(allowed))}); PRS-TARGET-INTEGRATION'
    )


def declared_bases(root: Path) -> frozenset[str]:
    """The bases *root* lets a PR target: its integration branch and its declared long-lived branches."""
    return frozenset({load_policy(root).integration}) | declared_branchset(root).declared


def retarget_children(client: Client, branch: str, *, onto: str, landed: int) -> tuple[PullRequest, ...]:
    """Retarget every open PR whose base is *branch* onto *onto*, before *branch* is deleted by landing #*landed*.

    GitHub CLOSES a PR whose base branch is deleted, and one whose base is gone cannot be reopened (dev-lab #1003):
    the landing moves the stacked children first, each with one comment saying why. *onto* is the landed PR's own
    base, where *branch*'s commits now live; the children are what was moved.
    """
    children = tuple(pull for pull in pr_list(client) if pull.base == branch)
    why = f'its base `{branch}` landed in #{landed} and is deleted; PRS-TARGET-INTEGRATION'
    return tuple(pr_retarget(client, pull.number, onto, allowed=(onto,), reason=why) for pull in children)


# ORIGINAL: pr close and pr edit, split from forgecli at the module-size band (2026-11-25)
__provenance__ = ('original',)

"""THE MERGE CANDIDATE (user ruling D125 (b)): a PR's test parts are produced ONCE, on ``merge(tip, head)``.

Two PRs each green at their own head broke integration together (dev-lab #1368): a head's verdict says nothing of
the tree the merge writes. So the forge builds that tree -- the same ``git merge-tree --write-tree`` the merge
decision already trial-merges with (:func:`dev_lab.dev.trialmerge.trial`) -- as a COMMIT whose parents are the
integration tip and the head (:func:`build`), and the decision reads the PR's ``tests/<part>`` parts there
(:func:`dev_lab.dev.forgemerge.judged`); the head keeps every other status (review, security, its push gates).

FORGE-OWNED, NEVER A LOCAL TRAIN (user ruling 2026-12-02 stands: landing is the forge's server-side merge alone).
The candidate is pushed to :data:`~dev_lab.dev.forge.CANDIDATES` -- ``refs/merge-candidates/<PR number>`` --
a ref OUTSIDE
``refs/heads``: no branch, so ORIGIN-HOLDS-ONLY-DECLARED-BRANCHES (which judges ``refs/heads/X`` alone,
:mod:`dev_lab.dev.sessionbranch`) has nothing to admit, no branch-set debt reading lists it, and the GitHub push
mirror carries no branch. It is force-moved per (tip, head) and deleted with its PR (:func:`prune`). Nothing lands
from it: the forge still merges the PR's head, and the candidate is the tree that merge writes.

DETERMINISTIC: one (tip, head) always builds the same commit -- a fixed forge identity, dated at the later of its
parents' commit times -- so a tick that rebuilds it publishes nothing and restarts no part.

SEATS CLAIM IT AS THE PR. Every host's fetch maps the namespace (:func:`dev_lab.dev.forge.fetch_origin`),
and the schedule offers a PR's CURRENT candidate in place of its head (:func:`current`,
:func:`dev_lab.dev.forgeschedule.candidates`): same ref, same class, so a newer candidate supersedes an older one
like any coalesced head. Its run is INCREMENTAL as any PR's: the tests ``tip..candidate`` reaches, the rest
carried from the tip's full run (:mod:`dev_lab.dev.forgecarry`). Before any seat runs, :func:`publish` carries the
head's own verdicts when nothing integration added reaches a test (:func:`dev_lab.dev.forgebreakglass.carry_catch_up`,
the :func:`~dev_lab.dev.forgecarry.equivalent` grain), and a rebuilt candidate whose TREE is the previous one's takes
its parts whole: so only what the merge could change re-runs.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.forge import CANDIDATES
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, NOT_PARTS
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.harness import child_env
from dev_lab.dev.netverb import run_network_verb

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client

__all__ = [
    'IDENTITY', 'build', 'current', 'is_part', 'on_candidate', 'prune', 'publish', 'ref',
]  # fmt: skip

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 120.0
#: The candidate's author and committer: the forge, never a session.
IDENTITY: Final = ('dev-lab forge', 'forge@dev-lab.invalid')


def ref(number: int) -> str:
    """PR *number*'s candidate ref."""
    return f'{CANDIDATES}{number}'


def _git(root: Path, *args: str, env: dict[str, str] | None = None) -> tuple[int, str]:
    done = _door.run([_GIT, *args], cwd=root, capture_output=True, text=True, encoding='utf-8', input='',
                     timeout=_GIT_TIMEOUT_S, check=False, env=env)  # fmt: skip
    return done.returncode, done.stdout.strip()


def build(root: Path, tip: str, head: str, tree: str, message: str) -> str:
    """The candidate commit of *tree* with parents (*tip*, *head*): deterministic (module docstring); writes no ref."""
    when = max(int(_git(root, 'show', '-s', '--format=%ct', one)[1]) for one in (tip, head))
    name, email = IDENTITY
    date = f'{when} +0000'
    env = child_env({'GIT_AUTHOR_NAME': name, 'GIT_AUTHOR_EMAIL': email, 'GIT_AUTHOR_DATE': date,
                     'GIT_COMMITTER_NAME': name, 'GIT_COMMITTER_EMAIL': email, 'GIT_COMMITTER_DATE': date})  # fmt: skip
    code, sha = _git(root, 'commit-tree', tree, '-p', tip, '-p', head, '-m', message, env=env)
    if code:
        msg = f'the candidate of {tip[:12]} and {head[:12]} could not be written (git commit-tree exited {code})'
        raise OSError(msg)
    return sha


def current(root: Path, number: int, tip: str, head: str) -> str | None:
    """PR *number*'s candidate as this host holds it, when its parents are (*tip*, *head*); else ``None``."""
    code, sha = _git(root, 'rev-parse', '--verify', '--quiet', f'{ref(number)}^{{commit}}')
    if code or not sha:
        return None
    return sha if _git(root, 'rev-list', '--parents', '-n', '1', sha)[1].split()[1:] == [tip, head] else None


def _push(root: Path, refspec: str) -> str:
    report = run_network_verb([_GIT, 'push', '--quiet', '--no-verify', 'origin', refspec], cwd=root, timeout=300)
    return '' if report.ok else report.remedy


def publish(
    root: Path,
    client: Client,
    number: int,
    *,
    head: str,
    sha: str,
    carry: Callable[[Path, Client, str, str], tuple[str, ...]],
    push: Callable[[Path, str], str] = _push,
) -> str:
    """Put candidate *sha* of PR *number* (head *head*) on origin, its carried parts posted; the line said.

    *carry* posts the head's verdicts on the candidate where they carry (the caller's
    :func:`dev_lab.dev.forgebreakglass.carry_catch_up`: this module sits below the carry, which reads the schedule).

    ``--no-verify``: the candidate is no branch and no session's push; the forge is its only writer. A push that
    fails is said and leaves the old ref: the decision then finds no current candidate and waits.
    """
    code, before = _git(root, 'rev-parse', '--verify', '--quiet', ref(number))
    before = '' if code else before
    if before == sha:
        return ''
    if why := push(root, f'+{sha}:{ref(number)}'):
        return f'its merge candidate {sha[:12]} could not be pushed: {why}'
    _git(root, 'update-ref', ref(number), sha)
    carried = _same_tree(root, client, before, sha) or carry(root, client, head, sha)
    said = f'; carried {", ".join(carried)}' if carried else ''
    return f'merge candidate {sha[:12]} = merge({_git(root, "rev-parse", f"{sha}^1")[1][:12]}, {head[:12]}){said}'


def _same_tree(root: Path, client: Client, before: str, sha: str) -> tuple[str, ...]:
    """Post *before*'s settled parts on *sha* when both candidates hold one tree: nothing could change them."""
    if not before or _git(root, 'rev-parse', f'{before}^{{tree}}')[1] != _git(root, 'rev-parse', f'{sha}^{{tree}}')[1]:
        return ()
    settled = [one for one in status_list(client, before) if is_part(one.context) and one.state != 'pending']
    for one in settled:
        said = f'{one.description} carried from {before[:12]}: same tree'
        status_post(client, sha, context=one.context, state=one.state, description=said, target_url=one.url)
    return tuple(one.context for one in settled)


def prune(root: Path, open_numbers: Sequence[int], *, push: Callable[[Path, str], str] = _push) -> tuple[int, ...]:
    """Delete every candidate whose PR is no longer open, on origin and here; the numbers deleted."""
    listed = _git(root, 'for-each-ref', '--format=%(refname)', CANDIDATES)[1].splitlines()
    gone = [int(name.removeprefix(CANDIDATES)) for name in listed if name.removeprefix(CANDIDATES).isdigit()]
    deleted: list[int] = []
    for number in sorted(set(gone) - set(open_numbers)):
        if not push(root, f':{ref(number)}'):
            _git(root, 'update-ref', '-d', ref(number))
            deleted.append(number)
    return tuple(deleted)


def is_part(context: str) -> bool:
    """Whether status *context* is a test part, which the candidate holds; every other stays the head's."""
    return context.startswith(CONTEXT_PREFIX) and context not in NOT_PARTS


def on_candidate(head: Sequence[CommitStatus], candidate: Sequence[CommitStatus]) -> tuple[CommitStatus, ...]:
    """The statuses the decision reads: the head's, its test parts replaced by the candidate's."""
    return (*(one for one in head if not is_part(one.context)), *(one for one in candidate if is_part(one.context)))

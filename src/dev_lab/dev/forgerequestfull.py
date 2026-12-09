"""``forge request full --sha <sha>`` -- re-queue an integration head's full-tier parts when its claim stalled.

User ruling D134. A part is claimed while it is OPEN (:func:`dev_lab.dev.forgeclaim.assess`); a release whose
class has spent its retries (:mod:`dev_lab.dev.requeue`), or a ``tests/security`` that is not ``success``, leaves a
promotion waiting with nobody claiming it. This door opens it again, once, on the record: it posts ``pending`` with
:data:`REQUEUED` (no claim, so the next claim pass takes it) in each context the promotion reads
(:func:`dev_lab.dev.integrate.decide`):

* every part the head derives (``tests/base`` and every posted or handed-to part) and every part its declaration
  REQUIRES (:func:`~dev_lab.dev.platformparts.required_at`) -- unless it stands PASS at scope full under the head's
  verdict policy (kept), or a live claim holds it (left to its holder);
* ``tests/security`` unless it stands ``success`` (the serve step judges a head without a settled one again).

REFUSED, nothing posted: a sha that is not the full 40 hex, not a commit of ``origin/<integration>``, or not headed by
a served ref (no serve host would read it) -- each naming its door.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lab_commons.hpc.shell import FULL
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev.forge import NoCredential, Transport, UnreadableRemote, fetch_origin, forge_transport
from dev_lab.dev.forgeclaim import holder
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import SECURITY_CONTEXT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepublish import RequestRefused, served_number
from dev_lab.dev.forgerequest import is_full_sha
from dev_lab.dev.forgestatus import CommitStatus, status_history, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.platformparts import UndeclaredPart, derived, part_context, parts_of, required_at
from dev_lab.dev.trialmerge import contains, rev
from dev_lab.dev.verdictenv import verdict_policy_at

__all__ = ['REQUEUED', 'main', 'requeue_full']

#: The description of a re-queue post: never a claim, so the context reads OPEN.
REQUEUED: Final = 'requeued by {login}: a full run asked (forge request full)'
_OFF_DOOR = (
    'name a commit of origin/{into}: an integration head is promoted, and its parts are re-queued, only there '
    '(door: git fetch origin {into}; git rev-parse origin/{into})'
)
_FULL_SHA_DOOR = 'supply the full 40-hex commit SHA to --sha (use git rev-parse <ref>)'
_UNSERVED_DOOR = 'no served ref heads {sha}, so no serve host would claim it: re-queue the integration tip instead'


def _live_claim(history: Sequence[CommitStatus], context: str, now: datetime) -> str | None:
    posts = [status for status in history if status.context == context]
    settled = max((i for i, status in enumerate(posts) if status.state != 'pending'), default=-1)
    held = holder(posts[settled + 1 :], now=now)
    return None if held is None or held.until <= now else f'{held.login}@{held.machine} until {held.until:%H:%MZ}'


def requeue_full(
    root: Path, client: Client, sha: str, *, now: datetime, served: Callable[[str], int | None] | None = None
) -> list[str]:
    """Post the re-queue on every full-tier context of *sha* that is neither PASS at full nor held; the lines.

    Raises:
        RequestRefused: *sha* is not 40 hex, not a commit of ``origin/<integration>``, not served, or its
            declaration names no part; nothing was posted.

    """
    if not is_full_sha(sha):
        raise RequestRefused(_FULL_SHA_DOOR)
    into = load_policy(root).integration
    found, published = rev(root, sha.lower()), rev(root, f'origin/{into}')
    if found is None or published is None or not contains(root, published, found):
        msg = f'{sha[:12]} is not a commit of origin/{into}; ' + _OFF_DOOR.format(into=into)
        raise RequestRefused(msg)
    number = served(found) if served is not None else served_number(root, client, found)
    if number is None:
        raise RequestRefused(_UNSERVED_DOOR.format(sha=found[:12]))
    try:
        required = required_at(root, found)
    except UndeclaredPart as why:
        raise RequestRefused(str(why)) from None
    history = status_history(client, found)
    parts, _ = parts_of(history, policy=verdict_policy_at(root, found))
    line = REQUEUED.format(login=client.whoami())
    said: list[str] = []
    for name in sorted({*derived(history), *required}):
        context = part_context(name)
        part = parts.get(name)
        if part is not None and part.result is Conclusion.PASS and part.scope == FULL:
            said.append(f'{context}: PASS at scope full, kept')
        elif held := _live_claim(history, context, now):
            said.append(f'{context}: claimed by {held}, left to its holder')
        else:
            status_post(client, found, context=context, state='pending', description=line)
            said.append(f'{context}: re-queued')
    security = [status for status in history if status.context == SECURITY_CONTEXT]
    if security and security[-1].state == 'success':
        said.append(f'{SECURITY_CONTEXT}: success, kept')
    else:
        status_post(client, found, context=SECURITY_CONTEXT, state='pending', description=line)
        said.append(f'{SECURITY_CONTEXT}: re-queued')
    return said


def main(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str],
    transport: Transport = forge_transport,
    fetch: Callable[[Path], None] = fetch_origin,
) -> int:
    """``request full --sha <sha>``; 0 done, 2 refused, 1 the forge failed."""
    parser = argparse.ArgumentParser(
        prog='dev_lab.dev.forge request full', description='re-queue an integration head full-tier parts'
    )
    parser.add_argument('--sha', required=True, help='the 40-hex integration commit whose full parts to re-queue')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    if not is_full_sha(args.sha):  # before any fetch or credential: a short sha is refused here
        emit(f'[request full] refused, nothing posted: {_FULL_SHA_DOOR}', err=True)
        return 2
    try:
        fetch(root)
        built = client_for(root, env=env, transport=transport)
        lines = requeue_full(root, built, args.sha, now=datetime.now(UTC))
    except RequestRefused as refused:
        emit(f'[request full] refused, nothing posted: {refused}', err=True)
        return 2
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as failed:
        emit(f'[request full] {failed}', err=True)
        return 1
    for one in lines:
        emit(f'[request full] {args.sha.lower()[:12]} {one}')
    return 0


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

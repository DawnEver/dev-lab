"""A serve that cannot READ a repo's declaration says so ON THE REPO'S HEADS, never in a host log alone.

MEASURED 2026-12-13 (a cluster serve host): every tick of one repo died in ``load_policy`` with ``ValueError
[tool.dev_lab.integrator] ... has unknown key(s) ['pr_heads']`` before it dispatched or posted anything -- the host's
deployed kit predated the key. The repo's heads carried NO status, the Slurm side nothing, and the only trace was the
host's serve log no seat reads.

So the repo's declaration is read once, before any dispatch (:func:`readable`), and a refusal posts an ``error``
status on every open pull request's head for each part this host claims (:class:`~lab_commons.compute.serves.Serves`),
naming the host, the one-line cause and the door, then releases the tick as a :class:`RepoUnread` (a
:class:`~dev_lab.dev.forgeservedeclared.DeclarationRefused`, so ``forge serve`` exits 2 naming it). ONCE PER HEAD:
a context already carrying any status (another host's verdict, or this notice) is never posted over. The status is
RETRYABLE under ``class=environment``, so the part is claimed again once the host can read the repo.

KIT DRIFT IS NAMED: an unknown key is the KIT being behind the repo, not the repo being wrong, so that cause names the
host kit's commit beside the dev-lab commit the repo's ``uv.lock`` pins (when readable).
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Final

from lab_commons.compute.serves import Serves
from lab_commons.hpc.account import ClusterAccount

from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgeservedeclared import DeclarationRefused
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.partrows import needs_of_row
from dev_lab.dev.platformparts import BASE, UndeclaredPart, part_context, required_at
from dev_lab.dev.producer import CLASS_FIELD, RETRYABLE, Owner
from dev_lab.supervise.card import installed_sha

__all__ = ['REDEPLOY', 'UNKNOWN_KEY', 'RepoUnread', 'lock_pin', 'post_unread', 'readable', 'unread_cause']

#: What a reader's refusal of a key it does not know says -- the kit is older than the declaration.
UNKNOWN_KEY: Final = 'unknown key(s)'

#: The door that brings a host kit to the integration tip; ``{account}`` is the serving account.
REDEPLOY: Final = 'python -m dev_lab.dev.hpcaccount deploy-fleet --account {account} --at-integration'

_KIT: Final = 'dev-lab'
_SHA: Final = 12


class RepoUnread(DeclarationRefused):
    """The serve host could not read the repo's declaration; its heads were told (:func:`readable`)."""


def readable(
    root: Path,
    client: Callable[[Path], Client],
    *,
    host: str,
    seat: ClusterAccount | None,
    serves: Serves,
    say: Callable[[str], None],
) -> None:
    """On a cluster *seat*, read *root*'s declaration; a refusal is posted on the heads and raised.

    A workstation serves from the repo's own venv, whose kit the repo's lock pins, so only a seat's host kit drifts.

    Raises:
        RepoUnread: the declaration was refused; its message is the posted cause (:func:`post_unread`).

    """
    if seat is None:
        return
    try:
        load_policy(root)
    except (ValueError, OSError) as refused:
        cause = unread_cause(root, refused, host=host, account=seat.account)
        for line in post_unread(root, client(root), serves=serves, description=cause):
            say(line)
        msg = f'released, not served this tick: {cause}'
        raise RepoUnread(msg) from refused


def unread_cause(root: Path, failure: BaseException, *, host: str, account: str) -> str:
    """The one line a head is told: the host, the cause (the kit behind for an unknown key) and the door."""
    cause = ' '.join(str(failure).split()) or type(failure).__name__
    door = REDEPLOY.format(account=account or '<account>')
    if UNKNOWN_KEY in cause:
        pin = lock_pin(root) or 'unreadable'
        kit = installed_sha()[:_SHA]
        return (
            f"serve host {host}'s dev-lab KIT is behind this repo (kit {kit}, the repo pins dev-lab {pin}): "
            f'it cannot read the declaration: {cause}; door: redeploy the kit: {door}'
        )
    return f"serve host {host} cannot read this repo's declaration: {cause}; door: redeploy the kit: {door}"


def lock_pin(root: Path) -> str:
    """The dev-lab commit *root*'s ``uv.lock`` pins (its git source's ``#<sha>``), ``''`` when none is readable."""
    try:
        lock = tomllib.loads((root / 'uv.lock').read_text(encoding='utf-8'))
    except OSError, ValueError:
        return ''
    for package in lock.get('package', []):
        if package.get('name') == _KIT and '#' in (git := str(package.get('source', {}).get('git', ''))):
            return git.rsplit('#', 1)[1][:_SHA]
    return ''


def post_unread(root: Path, client: Client, *, serves: Serves, description: str) -> list[str]:
    """Post *description* on each open head for each part this host claims there, once; the lines said."""
    said: list[str] = []
    # the class leads, never owned()'s cut: the cause and door run past one status and continue (status_post)
    text = f'{RETRYABLE} {CLASS_FIELD}{Owner.ENVIRONMENT} -- {description}'
    for pull in pr_list(client):
        if not (sha := pull.head_sha):
            continue
        held = {status.context for status in status_list(client, sha)}
        for part in _claimed(root, sha, serves):
            if (context := part_context(part)) in held:
                continue
            status_post(client, sha, context=context, state='error', description=text)
            said.append(f'[serve] told {sha[:_SHA]} {context}: this host cannot read the repo')
    return said


def _claimed(root: Path, sha: str, serves: Serves) -> list[str]:
    """The parts *sha* requires that this host claims; only the base part when the requirement is unreadable."""
    try:
        parts = required_at(root, sha)
    except UndeclaredPart, ValueError, OSError:
        parts = frozenset({BASE})
    return sorted(part for part in parts if not serves.skips(needs_of_row(part)))


__provenance__ = ('original',)

"""A red integrate/main tip is REPORTED as trunk debt on every merge decision -- never a wait (user ruling D167).

Two PRs each green against an older tip can break integrate/main together (dev-lab #1368); the red is then
nobody's. User ruling D167 ("red is never a reason to refuse a landing on integrate/main and never a reason for
break-glass") supersedes the hold D125 (a)/D163 put on it: while integrate/main's tip tracks a Cargo workspace and
its ``tests/cargo`` stands anything but ``success`` -- failing, or not yet run -- the merge decision
(:func:`dev_lab.dev.forgemerge.judged`) carries one NOTE (:func:`tip_red`) naming the tip, its state and the last
merged PR (the tip's ``Forge-Pull:`` trailer), and merges as it would on a green tip. ``integrate promote`` to main
still refuses the red commit (:mod:`dev_lab.dev.integrate`).

A tip with no Cargo workspace has no ``tests/cargo`` and says nothing here. Reads only; writes nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import cargostep
from dev_lab.dev.forgelanes import read_git
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.trialmerge import rev

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgework import Client
    from dev_lab.dev.lanepolicy import Policy

__all__ = ['tip_red']


def tip_red(root: Path, client: Client, policy: Policy) -> str | None:
    """The trunk-debt note while integrate/main's tip has ``tests/cargo`` not PASS, else ``None``; never a wait."""
    tip = rev(root, f'refs/remotes/origin/{policy.integration}')
    if not tip or not cargostep.workspaces_at(root, tip):
        return None
    context = part_context(cargostep.PART)
    posted = [one for one in status_list(client, tip) if one.context == context]
    if posted and posted[-1].state == 'success':
        return None
    stands = f'{posted[-1].state} ({posted[-1].description})' if posted else 'not yet run'
    pull = read_git(root, 'log', '-1', '--format=%(trailers:key=Forge-Pull,valueonly)', tip).strip()
    since = f'#{pull} merged it' if pull else 'its commit carries no Forge-Pull (a break-glass push)'
    return (
        f'trunk debt, never a merge condition (D167): {policy.integration} tip {tip[:12]} has {context} {stands} -- '
        f'{since}; landings continue, and `integrate promote` refuses that commit for main until it stands PASS'
    )


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

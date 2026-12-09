"""TIP-RED-STOPS-MERGES (D125 (a), D163): no PR merges while integration's tip has ``tests/cargo`` not PASS.

Two PRs each green against an older tip broke integration together (dev-lab #1368): every later merge then stacks on
a red tip, and the red is nobody's. So while the declared integration branch's tip tracks a Cargo workspace and its
``tests/cargo`` stands anything but ``success`` -- failing, or not yet run -- the merge decision
(:func:`dev_lab.dev.forgemerge.judged`) holds EVERY PR with one wall (:func:`tip_red`) naming the last merged PR (the
tip's ``Forge-Pull:`` trailer) and the two doors: revert it through the forge, or a fix PR.

A FIX PR is recognized by one line in its body, ``Fixes-Red: <tip sha>`` (:data:`FIXES_RED`, at least
:data:`_MIN_SHA` hex digits of the tip). The body, not a commit trailer: it is where the PR's other record lines
already live (``Red-On-Record:``, :mod:`dev_lab.dev.forgemergewaits`), the author edits it without rewriting
history, and it is read by the decision that holds the PR. Naming the SHA, not just "a fix", binds the door to
THIS red: once the tip moves the line no longer matches, so a stale ``Fixes-Red`` never waives the next red.
A revert is the same door -- a PR of ``git revert -m 1 <tip>`` carrying the line.

A tip with no Cargo workspace has no ``tests/cargo`` and is never held here. Reads only; writes nothing.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from dev_lab.dev import cargostep
from dev_lab.dev.forgelanes import read_git
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.platformparts import part_context
from dev_lab.dev.trialmerge import rev

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgework import Client
    from dev_lab.dev.lanepolicy import Policy

__all__ = ['FIXES_RED', 'RULE', 'tip_red']

RULE: Final = 'TIP-RED-STOPS-MERGES'
#: The PR body line that admits a fix of the red tip it names.
FIXES_RED: Final = 'Fixes-Red'
_MIN_SHA: Final = 7
_FIX: Final = re.compile(rf'^{FIXES_RED}:\s*(?P<sha>[0-9a-f]{{{_MIN_SHA},40}})\s*$', re.MULTILINE)


def fixes(record: str, tip: str) -> bool:
    """Whether the PR body *record* declares itself the fix of the red *tip* (``Fixes-Red: <sha>``)."""
    return any(tip.startswith(found.group('sha')) for found in _FIX.finditer(record))


def tip_red(root: Path, client: Client, policy: Policy, record: str) -> str | None:
    """The wall holding a PR (body *record*) while integration's tip has ``tests/cargo`` not PASS, else ``None``."""
    tip = rev(root, f'refs/remotes/origin/{policy.integration}')
    if not tip or not cargostep.workspaces_at(root, tip) or fixes(record, tip):
        return None
    context = part_context(cargostep.PART)
    posted = [one for one in status_list(client, tip) if one.context == context]
    if posted and posted[-1].state == 'success':
        return None
    stands = f'{posted[-1].state} ({posted[-1].description})' if posted else 'not yet run'
    pull = read_git(root, 'log', '-1', '--format=%(trailers:key=Forge-Pull,valueonly)', tip).strip()
    since = f'#{pull} merged it' if pull else 'its commit carries no Forge-Pull (a break-glass push)'
    revert = f'revert #{pull}' if pull else f'revert {tip[:12]}'
    return (
        f'{RULE}: {policy.integration} tip {tip[:12]} has {context} {stands} -- {since}; no PR merges until it '
        f'stands PASS. Doors: {revert} through the forge (a PR of `git revert -m 1 {tip[:12]}`), or a fix PR; '
        f'either says `{FIXES_RED}: {tip[:12]}` in its body'
    )


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

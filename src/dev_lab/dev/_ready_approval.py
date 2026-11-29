"""D299's BEFORE-MERGE GUARD: ``pr ready`` on a repo that declares it refuses a head no reviewer approved AT that head.

User ruling D299 (2026-11-29) grants every family host the allow row for ``forge pr ready`` / ``pr draft`` on one
condition: the permission moves from the client's classifier to the forge's own guard, it does not vanish. So a
repo declaring ``[tool.dev_lab.ready] approval_at_head = true`` has its ``pr ready`` refused, by name, unless a
comment on the PR carries the line :data:`APPROVAL` naming the PR's CURRENT head (D225/D226: a cross-review against
the principles, and the integrator's approval, both at that head). A push after the approval moves the head, so
the old approval no longer names it: the lane re-drafts (``forge pr draft N``) until it is approved again.

The allow row and this guard are ONE grant: :class:`dev_lab.dev._policy_door.Door` refuses a review-state door
(:data:`dev_lab.dev._policy_door.REVIEW_STATE_VERBS`) built without it, so the row never renders alone.

A LEAF: the policy table imports it, so it reads the comments with one forge call and imports no forge module.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.family import declared_table

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['APPROVAL', 'KEY', 'TABLE', 'approval_refusals', 'declares_approval']

#: ``[tool.dev_lab.<TABLE>] <KEY> = true`` turns the guard on for a repo.
TABLE: Final = 'ready'
KEY: Final = 'approval_at_head'

#: The line, alone on its own line in a PR comment, approving head ``{sha}`` (7 or more hex digits of it).
APPROVAL: Final = 'Integrator review: approved at {sha}'

_PREFIX: Final = APPROVAL.split('{', 1)[0]
_SHORTEST: Final = 7
_PAGE: Final = 100


def declares_approval(root: Path) -> bool:
    """Whether *root*'s ``pyproject.toml`` turns the guard on; a missing file declares nothing.

    Raises:
        ValueError: the key holds anything but a boolean (a planted ``"yes"`` is refused, never read as true).

    """
    path = root / 'pyproject.toml'
    if not path.is_file():
        return False
    table: dict[str, object] = declared_table(tomllib.loads(path.read_text(encoding='utf-8')), TABLE) or {}
    value = table.get(KEY, False)
    if value is True or value is False:
        return value
    msg = f'[tool.dev_lab.{TABLE}] {KEY} = {value!r}: declare true or false'
    raise ValueError(msg)


def _approves(body: str, head: str) -> bool:
    for line in body.splitlines():
        token = line.strip().removeprefix(_PREFIX).strip().strip('`')
        if line.strip().startswith(_PREFIX) and len(token) >= _SHORTEST and head.startswith(token.lower()):
            return True
    return False


def approval_refusals(root: Path, client: Client, pull: PullRequest) -> list[str]:
    """Why *pull* may not be marked ready under D299: empty when undeclared, or when its head is approved."""
    if not declares_approval(root):
        return []
    path = f'{client.repo}/issues/{pull.number}/comments?{client.backend.page_param}={_PAGE}'
    if any(_approves(raw.get('body') or '', pull.head_sha) for raw in client.call('GET', path)):
        return []
    line = APPROVAL.format(sha=pull.head_sha[:12])
    said = (
        f'D299: head {pull.head_sha[:12]} has no cross-review and integrator approval at it (no `{line}` comment) '
        '-- get the cross-review and the approval at this head, then rerun; until then it stays a draft'
    )
    return [said]

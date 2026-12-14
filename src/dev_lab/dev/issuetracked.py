"""An integrator-tracked issue: a complete plan to be tracked, a verification the refs confirm to be closed.

The integrator marks a task it tracks with the label :data:`TRACKED` (no marker existed before; this label IS the
marker). Two doors read it:

THE PLAN (INTEGRATOR-PLANS-AND-DECIDES, PRIOR-DECISIONS-FIRST, ONE-TASK-ONE-OWNER-FAN-OUT). ``forge issue create
--label integrator-tracked`` and ``forge issue label N --add integrator-tracked`` are refused unless the body holds
a non-empty line for each of :data:`PLAN_FIELDS` and exactly ONE ``Owner:`` naming one owner. Whether the cited
rulings are the latest, and whether the cut is right, is judgment no door reads.

THE CLOSE (CLOSE-ON-VERIFIED-ORIGIN). :func:`close` is the one close function. It closes such an issue only on one
line,

    Verified: <sha> on origin/<integration>; acceptance: <the acceptance test and its result>

which ``forge task verify N --close`` (:func:`dev_lab.dev.forgetaskplan.verify`) DERIVES from origin: nobody types
the claim, so ``forge issue close N`` passes none and a tracked issue is refused there, naming that door. The line's
sha must be one ``git merge-base --is-ancestor <sha> origin/<integration>`` finds on the declared integration branch
(``[tool.dev_lab.lanes] integration``). The line is posted as a comment, then the issue is closed: a relay or a
forum post never closes it. Fetch-free: the remote-tracking ref is read as it stands; the caller fetches first.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

import lab_commons.launch as _door

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Issue

__all__ = [
    'LINE_FORMAT',
    'PLAN_FIELDS',
    'TRACKED',
    'IssueDoor',
    'TrackedRefused',
    'close',
    'plan_refusal',
    'refusal',
    'tracking',
]

#: The label the integrator puts on every issue it tracks.
TRACKED: Final = 'integrator-tracked'
LINE_FORMAT: Final = 'Verified: <sha> on origin/<integration>; acceptance: <test and result>'
_LINE: Final = re.compile(r'^Verified: ([0-9a-f]{7,40}) on origin/(\S+); acceptance: (\S.*)$')
#: What a tracked issue's body states, one ``<Field>: <text>`` line each (59279: goal, rulings, decisions, acceptance,
#: the ONE owner).
PLAN_FIELDS: Final = ('Goal', 'Rulings', 'Decisions', 'Acceptance', 'Owner')
_ONE_OWNER: Final = re.compile(r'^[^\s,;&/]+$')
_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 30
_DOOR: Final = 'python -m dev_lab.dev.forge task verify {number} --close'


class IssueDoor(Protocol):
    """The three issue verbs these doors use (the forge client is one)."""

    def issue_view(self, number: int, /) -> Issue:
        """One issue, with its labels and body."""
        ...

    def issue_comment(self, number: int, body: str, /) -> object:
        """Post *body* on the issue."""
        ...

    def issue_close(self, number: int, /) -> Issue:
        """Close the issue."""
        ...


class TrackedRefused(ValueError):
    """A tracked issue's plan or close does not meet its rule; the message names the rule, the format and the door."""


@dataclass(frozen=True)
class _Line:
    sha: str
    branch: str
    acceptance: str


def _on(root: Path, sha: str, branch: str) -> bool:
    done = _door.run(
        [_GIT, 'merge-base', '--is-ancestor', sha, f'refs/remotes/origin/{branch}'],
        cwd=root,
        capture_output=True,
        timeout=_GIT_TIMEOUT_S,
        check=False,
    )
    return done.returncode == 0


def refusal(issue: Issue, verified: str | None, root: Path, integration: str) -> str | None:
    """Why closing *issue* with *verified* is refused, or ``None``: an untracked issue is never refused."""
    if TRACKED not in issue.labels:
        return None
    head = f'CLOSE-ON-VERIFIED-ORIGIN: #{issue.number} is {TRACKED}'
    remedy = (
        f'close it with `{_DOOR.format(number=issue.number)}`, which derives `{LINE_FORMAT}` from '
        f'origin/{integration} (fetch first)'
    )
    matched = _LINE.match((verified or '').strip())
    if matched is None:
        return f'{head} and carries no verification line; {remedy}'
    line = _Line(*matched.groups())
    if line.branch != integration:
        return f'{head}; the line names origin/{line.branch}, not the integration branch; {remedy}'
    if not _on(root, line.sha, integration):
        return f'{head}; {line.sha} is not on origin/{integration} (merge-base --is-ancestor); {remedy}'
    return None


def close(client: IssueDoor, root: Path, number: int, verified: str | None, integration: str) -> Issue:
    """Close issue *number*; a tracked one only after its verification line is checked and posted.

    Raises:
        TrackedRefused: the issue is tracked and *verified* is absent, malformed or names a sha off integration.

    """
    issue = client.issue_view(number)
    if said := refusal(issue, verified, root, integration):
        raise TrackedRefused(said)
    if verified:
        client.issue_comment(number, verified.strip())
    return client.issue_close(number)


def plan_refusal(number: int | str, body: str) -> str | None:
    """Why *body* is not a tracked plan, or ``None``: every :data:`PLAN_FIELDS` line non-empty, ONE owner."""
    found: dict[str, list[str]] = {}
    for line in body.splitlines():
        name, colon, text = line.strip().partition(':')
        if colon and name in PLAN_FIELDS:
            found.setdefault(name, []).append(text.strip())
    missing = [name for name in PLAN_FIELDS if not any(found.get(name, ()))]
    owners = found.get('Owner', [])
    if not missing and len(owners) == 1 and _ONE_OWNER.match(owners[0]):
        return None
    why = f'it lacks {", ".join(missing)}' if missing else f'it names owners {owners}, not exactly one'
    form = ' / '.join(f'`{name}: ...`' for name in PLAN_FIELDS)
    return (
        f'INTEGRATOR-PLANS-AND-DECIDES: {number} cannot be {TRACKED}: {why}. The body holds one line each of {form} '
        '(Rulings cite the journal rows it rests on, PRIOR-DECISIONS-FIRST; ONE owner, ONE-TASK-ONE-OWNER-FAN-OUT); '
        f'door: `forge issue create --label {TRACKED} --body-file <plan>` or edit the body, then `issue label --add`'
    )


def tracking(client: IssueDoor, number: int) -> None:
    """Refuse putting :data:`TRACKED` on issue *number* unless its body is a plan.

    Raises:
        TrackedRefused: the body is not a plan (:func:`plan_refusal`).

    """
    if said := plan_refusal(f'#{number}', client.issue_view(number).body):
        raise TrackedRefused(said)


# ORIGINAL: 2026-11-30, an integrator-tracked issue's plan and verified close (v1 #13 59279)
__provenance__ = ('original',)

"""ONE TASK, ONE ISSUE: a task issue's STATE and OWNER are labels, set through one verb, closed by its landing.

A task issue (v1 #442 extension, item 2) carries every discussion, question, ruling and VERDICT of its task. Two label
families say where it stands, each read and written only here:

    state:<state>     one of :data:`STATES`; ``blocked`` carries what it waits on, ``state:blocked:<what>``
    owner:<seat>      the seat that owns it; :mod:`dev_lab.dev.forgethreads` routes the issue's events to that seat

These labels are a deliberate exception to :mod:`dev_lab.dev.forgeissue`'s "no status labels": queued, blocked and
review are facts of the plan and its people, not of the refs, so no ref can derive them. ``landed`` is the one state
the refs DO decide, so a person never sets it: :func:`land_named` sets it when ``pr close-landed`` closes a PR that
names the issue (``Task: #N`` or a closing reference), then closes the issue with the landing line.

``forge task state N <state> [--blocked "<what>"]`` is the door (:func:`main`).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import forgelabels
from dev_lab.dev.forge import Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgethreads import OWNER_LABEL
from dev_lab.dev.issueref import CLOSING_VERBS

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, Issue, PullRequest

__all__ = [
    'BLOCKED',
    'LANDED',
    'OWNER',
    'STATE',
    'STATES',
    'land_named',
    'main',
    'named_issues',
    'owner_of',
    'set_state',
    'state_of',
]

STATE: Final = 'state:'
OWNER: Final = OWNER_LABEL
BLOCKED: Final = 'blocked'
LANDED: Final = 'landed'
#: Every state a task issue can stand in, in the order a task moves through them.
STATES: Final = ('queued', 'active', BLOCKED, 'review', LANDED)
_HAND_STATES: Final = tuple(one for one in STATES if one != LANDED)
#: ``Task: #N`` -- the line a PR names its task issue by, besides a closing reference.
_TASK_LINE: Final = re.compile(r'^\s*Task:\s*#(\d+)\b', re.IGNORECASE | re.MULTILINE)
_CLOSING: Final = re.compile(rf'(?i:\b(?:{"|".join(CLOSING_VERBS)}))\s+#(\d+)\b')

Relabel = Callable[..., None]


def state_of(labels: Iterable[str]) -> tuple[str, str]:
    """The ``(state, blocker)`` *labels* hold; ``('', '')`` when no ``state:`` label is on it."""
    for label in labels:
        if label.startswith(STATE):
            state, _, blocker = label[len(STATE) :].partition(':')
            return state, blocker
    return '', ''


def owner_of(labels: Iterable[str]) -> str:
    """The seat an ``owner:<seat>`` label names, lowercased; ``''`` when none does."""
    return next((label[len(OWNER) :].lower() for label in labels if label.startswith(OWNER)), '')


def _label(state: str, blocked: str) -> str:
    if state not in _HAND_STATES:
        why = 'landed is set only by the landing (pr close-landed)' if state == LANDED else f'no state {state!r}'
        msg = f'TASK-STATE: {why}. Door: forge task state N <{"|".join(_HAND_STATES)}>'
        raise ValueError(msg)
    if (state == BLOCKED) != bool(blocked.strip()):
        msg = 'TASK-STATE: blocked names what it waits on, and only blocked does. Door: --blocked "<what>" with blocked'
        raise ValueError(msg)
    return f'{STATE}{state}:{blocked.strip()}' if blocked.strip() else f'{STATE}{state}'


def _put(client: Client, issue: Issue, label: str, relabel: Relabel) -> None:
    stale = [one for one in issue.labels if one.startswith(STATE) and one != label]
    relabel(client, issue.number, add=[label] if label not in issue.labels else [], remove=stale)


def set_state(
    client: Client, number: int, state: str, *, blocked: str = '', relabel: Relabel = forgelabels.relabel
) -> str:
    """Put task issue *number* in *state* (one ``state:`` label replacing any other); the label now on it.

    Raises:
        ValueError: *state* is not a hand state, or ``--blocked`` is missing on blocked / given on another.

    """
    label = _label(state, blocked)
    issue = client.issue_view(number)
    if label not in issue.labels or any(one.startswith(STATE) and one != label for one in issue.labels):
        _put(client, issue, label, relabel)
    return label


def named_issues(pr: PullRequest) -> tuple[int, ...]:
    """The issues *pr*'s body names as its task: ``Task: #N`` lines and closing references, in order, once each."""
    found = [int(n) for n in _TASK_LINE.findall(pr.body)] + [int(n) for n in _CLOSING.findall(pr.body)]
    return tuple(dict.fromkeys(found))


def land_named(
    client: Client, pr: PullRequest, line: str, *, relabel: Relabel = forgelabels.relabel
) -> tuple[int, ...]:
    """Mark every open TASK issue *pr* names landed, comment *line* and close it; the numbers closed.

    Only an issue carrying a ``state:`` label is a task issue; any other the PR names is left to its own door.
    """
    closed: list[int] = []
    for number in named_issues(pr):
        issue = client.issue_view(number)
        if issue.state != 'open' or not state_of(issue.labels)[0]:
            continue
        _put(client, issue, f'{STATE}{LANDED}', relabel)
        client.issue_comment(number, f'landed via #{pr.number}: {line}')
        client.issue_close(number)
        closed.append(number)
    return tuple(closed)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge task state', description='set a task issue state')
    parser.add_argument('number', type=int)
    parser.add_argument('state', help=f'one of {", ".join(_HAND_STATES)}')
    parser.add_argument('--blocked', default='', help='what a blocked task waits on (required with blocked)')
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
) -> int:
    """``forge task state N <state> [--blocked "<what>"]``: exit 1 forge failure, 2 refusal."""
    args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        label = set_state(client_for(root, env=env, transport=transport), args.number, args.state, blocked=args.blocked)
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        return 1
    except (ValueError, LookupError, OSError) as exc:
        emit(f'[forge] {exc}', err=True)
        return 2
    emit(f'#{args.number} {label}')
    return 0

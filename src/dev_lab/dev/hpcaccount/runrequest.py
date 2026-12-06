"""ONE ON-DEMAND PASS OF A RESEARCH SEAT: ``forge request tests ... --seat <account> --run`` (user ruling D124(1)).

A research account runs no cron. The session holding the allocation that assigns the account to its task starts ONE
bounded pass for the request it just filed: through the account's own transport pinned to its declared login host
(no raw ssh, as :mod:`dev_lab.dev.hpcaccount.prepretry` does), the ACCOUNT'S OWN kit runs
``python -m dev_lab.dev.hpcaccount tick <repo> --request <n>`` -- the existing tick, refreshed, serving
only the requests on PR <n>'s head (a request is its head's status, D525; ``forge serve --only-request``) -- and
exits. No daemon is left behind.

The pass is refused before anything is filed unless the allocation record assigns the account to the requester's
task (:func:`assigned_refusal`), naming the integrator's door.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from lab_commons.hpc.allocation import assignment
from lab_commons.hpc.cluster import Runner
from lab_commons.log import emit

from dev_lab.dev.forgeseatrequest import ASSIGN_DOOR
from dev_lab.dev.hpcaccount.division import reached_machine
from dev_lab.dev.hpcaccount.fleet import declared_target, in_checkout
from dev_lab.dev.hpcaccount.lookwords import REPO_NAME
from dev_lab.dev.hpcaccount.storage import Pin, on_host
from dev_lab.dev.hpcaccount.transport import grant_runner

__all__ = ['assigned_refusal', 'pass_command', 'run_pass']


def pass_command(repo: str, number: int) -> list[str]:
    """The on-account argv of the one pass: the existing tick, narrowed to the requests on PR *number*'s head."""
    return ['-m', 'dev_lab.dev.hpcaccount', 'tick', repo, '--request', str(number)]


def assigned_refusal(record: str | None, account: str, task: str | None, *, now: datetime) -> str:
    """Why this session may not start *account*'s pass for *task* (``''``: the record assigns it, unexpired)."""
    if not task:
        return f'--run needs a task: this checkout is on no pr/<task>/<feature> branch; {ASSIGN_DOOR}'
    try:
        assigned, why = assignment(record, account, now=now)
    except (ValueError, KeyError) as unread:
        return f'the allocation record is unreadable ({unread}); {ASSIGN_DOOR}'
    if why:
        return f'research seat {account} is {why} in the allocation record; {ASSIGN_DOOR}'
    if assigned != task:
        return f'research seat {account} is assigned to task {assigned}, not {task}; {ASSIGN_DOOR}'
    return ''


def run_pass(
    user: str,
    repo: str,
    number: int,
    *,
    connect: Callable[..., Runner] = grant_runner,
    pin: Pin = on_host,
    say: Callable[[str], None] = emit,
) -> int:
    """Run the one pass for the requests on PR *number* of *repo* on *user*'s declared login host; 2 refused."""
    if not REPO_NAME.fullmatch(repo):
        say(f'--run: {repo!r} is not a repo name')
        return 2
    try:
        grant = next(g for g in reached_machine([user]).grants if g.user == user)
        target = declared_target(grant, connect(grant))
        if isinstance(target, str):
            say(target)
            return 2
        out = pin(grant, target.host)(in_checkout(target, pass_command(repo, number)) + '; echo "rc=$?"', None)
    except (PermissionError, LookupError, RuntimeError, OSError, ValueError) as refused:
        say(f'--run: {user}: refused -- {refused}')
        return 2
    lines = out.rstrip().splitlines()
    for line in lines[:-1] if lines and lines[-1].startswith('rc=') else lines:
        say(line)
    return 0 if lines and lines[-1] == 'rc=0' else 2


# ORIGINAL: 2026-12-04, one on-demand pass of a research seat (D124(1))
__provenance__ = ('original',)

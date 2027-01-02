"""ONE ON-DEMAND PASS OF A RESEARCH SEAT: ``forge request tests ... --seat <account> --run`` (user ruling D124(1)).

A research account runs no cron. The session holding the allocation that assigns the account to its task starts ONE
bounded pass for the request it just filed: through the account's own transport pinned to its declared login host
(no raw ssh, as :mod:`dev_lab.dev.hpcaccount.prepretry` does), the ACCOUNT'S OWN kit runs
``python -m dev_lab.dev.hpcaccount tick <repo> --request <n>`` -- the existing tick, refreshed, serving
only the requests on PR <n>'s head (a request is its head's status, D525; ``forge serve --only-request``) -- and
exits. No daemon is left behind.

The pass is refused before anything is filed unless the allocation record assigns the account to the requester's
task (:func:`assigned_refusal`), naming the integrator's door -- and unless the account's role may write on the forge:
a pass claims the request by a status, and a ``read_only`` role's credential can post none (measured 2027-01-02: a
request filed and two passes run on such an account, each ending "exit 2" beside a clean tick).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from lab_commons.hpc.cluster import Runner
from lab_commons.hpc.grants import load_grants
from lab_commons.log import emit

from dev_lab.dev.forgeseatrequest import ASSIGN_DOOR, assignment_refusal
from dev_lab.dev.hpcaccount.division import division_of, reached_machine
from dev_lab.dev.hpcaccount.fleet import declared_target, in_checkout
from dev_lab.dev.hpcaccount.lookwords import REPO_NAME
from dev_lab.dev.hpcaccount.storage import Pin, on_host
from dev_lab.dev.hpcaccount.transport import grant_runner

__all__ = ['assigned_refusal', 'pass_command', 'run_pass']


def pass_command(repo: str, number: int) -> list[str]:
    """The on-account argv of the one pass: the existing tick, narrowed to the requests on PR *number*'s head."""
    return ['-m', 'dev_lab.dev.hpcaccount', 'tick', repo, '--request', str(number)]


def _reads_only(account: str) -> str:
    """The role of *account* when its stored forge credential may only read, else ``''``: none, or no such grant."""
    try:
        division = division_of(load_grants())
    except LookupError, OSError, ValueError:  # a machine that reads no grant starts no pass either: run_pass says it
        return ''
    role = division.role_of(account)
    return role if division.roles.get(role, {}).get('read_only') else ''


def assigned_refusal(
    record: str | None,
    account: str,
    task: str | None,
    *,
    now: datetime,
    reads_only: Callable[[str], str] = _reads_only,
) -> str:
    """Why this session may not start *account*'s pass for *task* (``''``: assigned, unexpired, and it may claim)."""
    if not task:
        return f'--run needs a task: this checkout is on no pr/<task>/<feature> branch; {ASSIGN_DOOR}'
    if why := assignment_refusal(record, account, task, now=now):
        return why
    if role := reads_only(account):
        return (
            f'{account} is a {role} account: its forge credential may only read, and a pass must write its claim on '
            'the head, so it can serve no request. Door: the same request without --seat and --run -- a verification '
            'account takes it'
        )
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
        # a tick says why it releases a repo on stderr: without it the session read a clean tick and "exit 2"
        said = f'{{ {in_checkout(target, pass_command(repo, number))}; }} 2>&1'
        out = pin(grant, target.host)(f'{said}; echo "rc=$?"', None)
    except (PermissionError, LookupError, RuntimeError, OSError, ValueError) as refused:
        say(f'--run: {user}: refused -- {refused}')
        return 2
    lines = out.rstrip().splitlines()
    for line in lines[:-1] if lines and lines[-1].startswith('rc=') else lines:
        say(line)
    return 0 if lines and lines[-1] == 'rc=0' else 2


# ORIGINAL: 2026-12-04, one on-demand pass of a research seat (D124(1))
__provenance__ = ('original',)

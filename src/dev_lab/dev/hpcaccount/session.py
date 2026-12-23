"""THE INTEGRATOR IS A SESSION OR TASK ROLE, PROVED BY A CONSENT CREDENTIAL -- never a host's (2026-11-12, -13).

A host file declares only what its MACHINE may reach (``[dev] hpc``, rendered as ``[hpc] reach``). Verification
accounts are reached by a SESSION holding the integrator role, on a machine whose reach is not empty: the family
declares ``[hpc] session_reach = { integrator = ["verification"] }`` and ``[hpc] session_verifier`` naming
:func:`roles`, which :func:`lab_commons.hpc.grants.load_grants` calls -- so the ``lab_commons.hpc`` door and every
``dev_lab.dev.hpcaccount`` verb (all of which load through it) check the role before they touch an account.

THE ROLE IS NEVER SELF-CLAIMED. The user grants it in one of two ways:

* to a SESSION -- a consent credential of :mod:`dev_lab.ops.consent` (one TOTP code), :data:`ACTION`, subject = the
  canonical native harness identity, a day at most;
* to a TASK as its standing allocation -- the task's ``TASK.md`` ``roles:`` field, written only by ``task roles``
  under the user's ``roles`` grant (:func:`dev_lab.dev.taskledger.roles_of`; toolchain D207, 2026-12-12: the
  integrator and toolchain tasks hold the integrator role, and a refusal there is a defect -- a credential that
  expires weekly could not carry a standing ruling). The weekly task credential is retired (toolchain D256: one way
  to grant a task's standing role); :data:`TASK_DOOR` asks the user for the allocation.

A task is a directory ``<slug>/`` of the machine's one task ledger (:func:`dev_lab.dev.taskledger.ledger`) whose
``TASK.md`` the user's own task-open wrote with the ``authority`` minted then: a task closed and reopened under the
same slug is a new id, so an old grant never carries over.

A ROLE CHECKOUT is a checkout whose branch names a task holding the grant (:func:`role_checkout`): every session
started in it holds the role, so a worktree remover keeps it (issue 2026-12-11: ``reclaim`` took the integrator's
landed, quiet checkout twice and its session lost the role).

A SESSION WORKS ON THE TASK ITS BRANCH NAMES: the checkout's ``pr/<slug>/<feature>`` of a task open in the ledger
(:func:`dev_lab.dev.taskledger.task_of`, user ruling 2026-11-23), read here as the task whose grant it inherits. The
integrator task maintains the repo's declared integration branch (``[tool.dev_lab.integrator] integration``), so a
checkout on THAT branch works on task :data:`INTEGRATOR` (D207: a refusal there was a defect).

:func:`held` verifies OFFLINE on every load -- signature, registry row, expiry, subject -- and reads the allocation
of the branch's task, so an expired credential, another session's, or a branch naming no open task grants nothing.

Granting it (the code is the USER's, CONSENT-CODE-FROM-THE-USER)::

    python -m dev_lab.dev.hpcaccount.session request [--hours H] > <request.json>
    python -m dev_lab.ops.consent grant <request.json> (it says READY: only then ask for the code)
    python -m dev_lab.dev.hpcaccount.session status      # which identity gives this session the role
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from lab_commons.log import emit

from dev_lab.dev.consentguard import state_dir
from dev_lab.dev.harness import ROLE_CHECKOUT_ENV, context
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.native_session import session_of
from dev_lab.dev.taskledger import branch_of, ledger, roles_of, task_in, task_on
from dev_lab.ops.consent.actions import ACTIONS
from dev_lab.ops.consent.credential import ConsentRefused, verify

__all__ = [
    'ACTION', 'CHECKOUT_ENV', 'INTEGRATOR', 'TASK_DOOR', 'held', 'holder', 'looked_for', 'main', 'proving_checkout',
    'request', 'role_checkout', 'roles',
]  # fmt: skip

#: The role this module proves.
INTEGRATOR: Final = 'integrator'
#: The consent action granting it to one session (:data:`dev_lab.ops.consent.actions.ACTIONS`).
ACTION: Final = 'session.integrator'
#: The door granting it to a task as its standing allocation (:mod:`dev_lab.dev.taskroles`); the user approves it.
TASK_DOOR: Final = 'python -m dev_lab.dev.task request roles <task> integrator'


#: The handshake a parent passes its proving checkout by (:data:`dev_lab.dev.harness.ROLE_CHECKOUT_ENV`).
CHECKOUT_ENV: Final = ROLE_CHECKOUT_ENV


def proving_checkout() -> tuple[Path, bool]:
    """The checkout whose branch names this session's task, and whether a parent passed it (:data:`CHECKOUT_ENV`)."""
    passed = context().role_checkout
    return (Path(passed), True) if passed else (Path.cwd(), False)


def _task() -> str | None:
    """The open task the proving checkout's branch names, or ``None``: a branch naming no open task grants nothing."""
    return _task_at(proving_checkout()[0])


def _task_at(checkout: Path) -> str | None:
    """The open task *checkout* works on: its ``pr/<task>/*`` head's, or :data:`INTEGRATOR` on its integration one."""
    branch = branch_of(checkout)
    try:
        return task_in(ledger(), INTEGRATOR) if _on_integration(checkout, branch) else task_on(checkout, branch)
    except ValueError, LookupError, OSError:
        return None


def _on_integration(checkout: Path, branch: str | None) -> bool:
    """Whether *branch* is the integration branch the checkout declares; a repo declaring none has none."""
    try:
        return bool(branch) and branch == load_policy(checkout).integration
    except ValueError, OSError:
        return False


def looked_for(session: str | None = None) -> str:
    """Which identities :func:`holder` looks for, and the checkout, branch and task it read: a refusal's cause.

    A passed role checkout proving no integrator task is said so, with its door (:func:`_off_role`).
    """
    session = session_of() if session is None else session
    checkout, passed = proving_checkout()
    task = _task()
    on = f'on branch {branch}' if (branch := branch_of(checkout)) else 'on no branch'
    how = f'the role checkout {checkout} {on} ({CHECKOUT_ENV})' if passed else (
        f'this checkout {checkout} {on} -- no role checkout was passed ({CHECKOUT_ENV} unset)'
    )  # fmt: skip
    named = task or (
        f'(none: its branch names no open task -- a pr/<task>/* head, or the declared integration branch for an '
        f'open task {INTEGRATOR!r})'
    )
    said = (
        f'the integrator role was looked for as session {session or "(none)"} or task {named}, the task read from {how}'
    )
    off = _off_role(checkout, task) if passed else ''
    return said + (off or _unallocated(task))


def _unallocated(task: str | None) -> str:
    """Why the open *task* proves no role -- its ``TASK.md`` lacks ``roles:`` -- and the two doors; ``''`` when held.

    Toolchain B159: the integrator task's only grant was the retired weekly task credential, its TASK.md never gained
    ``roles:``, and the refusal named the task as if found, with no door to the allocation.
    """
    if not task or _allocated(task):
        return ''
    slug = task.split('@', 1)[0]
    return (
        f'. The task {task} holds no roles: field in its TASK.md (the standing allocation, D207).\n'
        f'Door: {TASK_DOOR.replace("<task>", slug)} (the user approves it), or a one-session grant: '
        'python -m dev_lab.dev.hpcaccount.session request'
    )


def _off_role(checkout: Path, task: str | None) -> str:
    """Why the role checkout *checkout* (working on *task*) proves no integrator, and its door; ``''`` when it does.

    Issue 2026-12-17: the role checkout was an old worktree left on another task's branch, so the lookup read that
    task, and the refusal said neither where it read nor which branch would prove the role.
    """
    try:
        integrator = task_in(ledger(), INTEGRATOR)
    except ValueError, LookupError, OSError:
        integrator = f'(none open: no task {INTEGRATOR!r} in the ledger)'
    if task == integrator or role_checkout(checkout):
        return ''
    try:
        integration = load_policy(checkout).integration
    except ValueError, OSError:
        integration = 'the declared integration branch'
    return (
        f'. That branch works on {task or "no open task"}, not the integrator task {integrator}.\n'
        f'Door: point {CHECKOUT_ENV} at a checkout of {integration} (or of a pr/{INTEGRATOR}/* head), or unset '
        f'{CHECKOUT_ENV} to read the checkout this session runs in'
    )


def holder(
    *,
    session: str | None = None,
    home: Path | None = None,
    now: float | None = None,
    table: Mapping[str, Any] | None = None,
) -> str | None:
    """Which identity gives *session* (default: this one) the role -- ``session <id>`` or ``task <id>``; fail closed.

    No session id, or neither a credential verifying for this session nor its branch's task holding the role: None.
    """
    session = session_of() if session is None else session
    if not session:
        return None
    if (task := _task()) and _allocated(task):
        return f'task {task} (roles)'
    return _granted({(ACTION, session): f'session {session}'}, home=home, now=now, table=table)


def _allocated(task: str) -> bool:
    """Whether *task* holds the role as its standing allocation (``TASK.md`` ``roles:``, D207); fail closed."""
    try:
        return INTEGRATOR in roles_of(ledger(), task)
    except LookupError, OSError:
        return False


def _granted(
    wanted: Mapping[tuple[str, str], str],
    *,
    home: Path | None,
    now: float | None,
    table: Mapping[str, Any] | None,
) -> str | None:
    """The label of the first (action, subject) of *wanted* a credential verifies for; fail closed."""
    # The consent client pulls the ops stack; this module sits on the hook path (test_dev_hook_budget).
    from dev_lab.ops.consent.client import public_key  # noqa: PLC0415

    try:
        key = public_key(table)
    except ConsentRefused:
        return None
    when = time.time() if now is None else now
    for path in sorted(state_dir(home).glob('*.json')):
        try:
            found = verify(json.loads(path.read_text(encoding='utf-8')), key, now=when)
        except ConsentRefused, ValueError, OSError:
            continue
        if (found.action, found.subject) in wanted:
            return wanted[(found.action, found.subject)]
    return None


def held(
    *,
    session: str | None = None,
    home: Path | None = None,
    now: float | None = None,
    table: Mapping[str, Any] | None = None,
) -> frozenset[str]:
    """The roles *session* holds, by its own credential or its branch's task's (:func:`holder`)."""
    found = holder(session=session, home=home, now=now, table=table)
    return frozenset({INTEGRATOR}) if found else frozenset()


def role_checkout(checkout: Path) -> str:
    """``task <id> (roles)`` when *checkout*'s branch names an open task holding the role; ``''`` otherwise."""
    task = _task_at(checkout) if checkout.is_dir() else None
    return f'task {task} (roles)' if task and _allocated(task) else ''


def roles() -> frozenset[str]:
    """The current session's verified roles -- the ``[hpc] session_verifier`` lab-commons calls."""
    return held()


def request(session: str, hours: float | None = None) -> dict[str, Any]:
    """The consent request granting the role to *session* for *hours*; a task's role is :data:`TASK_DOOR`'s."""
    if not session:
        msg = f'no native session id: the integrator role is granted to one session, never a machine. Door: {TASK_DOOR}'
        raise ValueError(msg)
    ttl = ACTIONS[ACTION].default_ttl if hours is None else hours * 3600
    return {'action': ACTION, 'subject': session, 'ttl': ttl}


def main(argv: list[str] | None = None) -> int:
    """``request [--hours H]`` prints a request; ``status`` the holder."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.hpcaccount.session', description=__doc__.splitlines()[0]
    )
    verbs = parser.add_subparsers(dest='verb', required=True)
    asking = verbs.add_parser('request')
    asking.add_argument('--hours', type=float, default=None)
    verbs.add_parser('status')
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    session = session_of()
    if args.verb == 'status':
        task = _task()
        found = holder(session=session)
        role = f'integrator, by {found}' if found else 'no session role'
        emit(f'session {session or "(none)"} (task {task or "none bound"}) holds {role}; {looked_for(session)}')
        return 0
    try:
        emit(json.dumps(request(session, args.hours)))
    except ValueError as refused:
        emit(f'hpcsession refused: {refused}', err=True)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""A TASK'S STANDING ROLES (toolchain D207, 2026-12-12): ``TASK.md`` ``roles: ["integrator"]``, under the user's grant.

The user allocated the integrator role to the integrator and toolchain tasks, and ruled a refusal there a defect. A
consent credential lives a week at most, so it could not carry that standing ruling: on 2026-12-18 the serving
workstation went offline, its grants expired with it, and both tasks were refused the verification accounts on the
remaining one. A task's roles are therefore a field of its ``TASK.md``, written here by ``task roles <slug>
<role>...`` (:func:`set_roles`) under the user's ``roles`` grant (:mod:`dev_lab.dev.taskauthority`, as ``seat`` and
``modules`` are), and read by :func:`dev_lab.dev.taskledger.roles_of`, which :mod:`dev_lab.dev.hpcaccount.session`
consults beside the credentials.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from dev_lab.dev import taskauthority
from dev_lab.dev._task_io import TaskRefused, commit, locked
from dev_lab.dev._task_record import append_line, open_record
from dev_lab.dev.taskledger import ledger

__all__ = ['ROLES', 'check_roles', 'roles_field', 'roles_of_item', 'set_roles']

#: The roles a task may hold: the session roles that reach accounts (``[hpc] session_reach``).
ROLES: Final = frozenset({'integrator'})


def roles_of_item(item: dict[str, str]) -> list[str]:
    """The roles a request item lists (stored comma-joined, as a batch file's TOML array is)."""
    return [r.strip() for r in item.get('roles', '').split(',') if r.strip()]


def check_roles(roles: Sequence[str]) -> None:
    """Refuse an empty or unknown role list, naming the roles a task may hold (:data:`ROLES`)."""
    unknown = sorted(set(roles) - ROLES)
    if not roles or unknown:
        said = f'names {", ".join(unknown)}, no role of' if roles else 'names no role; a task holds one of'
        msg = f'task roles {said} {sorted(ROLES)}'
        raise TaskRefused(msg)


def roles_field(roles: Sequence[str]) -> str:
    """The TASK.md ``roles:`` line holding *roles*."""
    return 'roles: [' + ', '.join(f'"{r}"' for r in roles) + ']'


def set_roles(slug: str, roles: Sequence[str], *, date: str | None = None, dry_run: bool = False) -> str:
    """Set task *slug*'s ``roles:`` field, spending the user's ``roles`` grant; the journal line written."""
    root = ledger()
    check_roles(roles)
    with locked(root):
        found = open_record(root, slug)
        authority = taskauthority.consume(root, 'roles', slug, dry_run=dry_run)
        said = f'roles: {", ".join(roles)} (authority {authority})'
        line = append_line(found, 'progress', said, date, dry_run=True)
        if dry_run:
            return line
        head = found.dir / 'TASK.md'
        front, sep, body = head.read_text(encoding='utf-8').partition('\n---\n')
        front = re.sub(r'(?m)^roles: .*\n?', '', front).rstrip('\n') + '\n' + roles_field(roles)
        head.write_text(front + sep + body, encoding='utf-8')
        append_line(found, 'progress', said, date)
        commit(root, f'chore(tasks): roles {slug}', slug)
    return line


__provenance__ = ('original',)

"""The preflight verdict of an unreached host's step whose stdin is here: an ``ops.secret.place`` subject derived HERE.

A fresh host admits no login without a code, and a plan asks its code only once preflight is green, so a subject only
that host could derive would deadlock. An ``ops.secret.place`` subject is its ``--path`` and the sha256 of the
``stdin_local`` bytes (:func:`dev_lab.ops.secretsubject.subject`), so it is derived on this workstation; the bytes never
enter a line. Every other stdin-fed step on an unreached host still blocks: its subject hashes stdin that never leaves.
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping
from pathlib import Path

from dev_lab.dev.planrunsteps import Step
from dev_lab.ops import secretsubject

__provenance__ = ('original',)

__all__ = ['stdin_verdict']

#: ``(verdict, blocked, what stays unchecked until the run -- '' when nothing)``.
type Checked = tuple[str, bool, str]


def stdin_verdict(grant: Mapping[str, str], step: Step) -> Checked | None:
    """The verdict of unreached *step* granting *grant* when its subject hashes stdin; ``None`` when it hashes none."""
    if grant['action'] == secretsubject.ACTION and step.stdin_local is not None:
        return _derived_here(grant, step, step.stdin_local)
    if step.stdin_local is not None or step.stdin_task is not None:
        return 'BLOCKED -- its host is unreachable and its subject hashes stdin that never leaves here', True, ''
    return None


def _derived_here(grant: Mapping[str, str], step: Step, local: str) -> Checked:
    if not Path(local).is_file():
        return f'BLOCKED -- no stdin_local file here: {local}', True, ''
    argv = list(step.argv)
    if '--path' not in argv[:-1]:
        return f'BLOCKED -- `{shlex.join(argv)}` names no --path to derive its subject from', True, ''
    derived = secretsubject.subject(argv[argv.index('--path') + 1], Path(local).read_bytes())
    if derived != grant['subject']:
        return f'BLOCKED -- derived here {derived} from {local}, the plan grants {grant["subject"]}', True, ''
    return 'green (subject derived here)', False, 'whether its host declares that path'

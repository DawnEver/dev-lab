"""The provenance stamp a created issue, PR body or comment opens with: ``[<machine> · <agent> · <branch>]``.

Read from the ``HARNESS_*`` variables and the checkout's branch; :func:`dev_lab.dev.forgeclient.client_for` stamps it,
and :func:`stamped_branch` reads the branch back (a request's ref, :func:`dev_lab.dev.forgerequest.parse_ref`).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S

__all__ = ['checkout_branch', 'provenance', 'seat_of', 'stamped_branch']

#: The separator in the provenance line, spelled once.
_DOT: Final = ' · '


def provenance(cwd: Path, env: Mapping[str, str]) -> str | None:
    """``[<machine> · <agent> · <branch>]`` when both HARNESS vars are set, else ``None``."""
    machine, agent = env.get('HARNESS_MACHINE', ''), env.get('HARNESS_AGENT', '')
    if not machine or not agent:
        return None
    return '[' + _DOT.join(part for part in (machine, agent, checkout_branch(cwd)) if part) + ']'


def checkout_branch(cwd: Path) -> str:
    """The branch checked out at *cwd*; ``''`` when its HEAD is detached."""
    done = _door.run(
        [_GIT, 'symbolic-ref', '--short', '-q', 'HEAD'],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=_GIT_TIMEOUT_S,
        check=False,
    )
    return done.stdout.strip() if done.returncode == 0 else ''


def stamped_branch(text: str) -> str:
    """The ``<branch>`` of the stamp *text* opens with; ``''`` with no stamp or one of a detached head."""
    first = (text or '').lstrip().partition('\n')[0].strip()
    if not (first.startswith('[') and first.endswith(']')):
        return ''
    machine_agent_branch = 3
    parts = first[1:-1].split(_DOT)
    return parts[2].strip() if len(parts) == machine_agent_branch else ''


def seat_of(body: str) -> str:
    """The seat (machine) of the provenance stamp opening *body*, else ``''``."""
    first = body.splitlines()[0] if body else ''
    return first.strip('[]').split(_DOT)[0] if first.startswith('[') and first.endswith(']') else ''


# ORIGINAL: split out of `forgework` inside the kit by concept; no consumer held it.
__provenance__ = ('original',)

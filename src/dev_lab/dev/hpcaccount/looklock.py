"""The ``look`` read ``locks``: whether a ``flock`` one node holds on the account's storage stops another node.

Measured 2026-12-21 on a verification account: files vanished under live builds whose only guard was a ``flock`` on
the shared filesystem, and no read could say whether that lock reaches past one node. The login host holds a probe
file's lock while a short Slurm step asks for it. The same node is asked first, as the control: a lock that does not
stop its own node proves nothing about another. Its only write is that probe file, removed on exit.
"""

from __future__ import annotations

import shlex
from typing import Final

__all__ = ['ASK', 'BLOCKED', 'EXCLUDES', 'IGNORED', 'UNPROVEN', 'holding', 'lock_rows']

BLOCKED: Final = 'BLOCKED'
_ACQUIRED: Final = 'ACQUIRED'
#: What ``flock`` exits with when another holds the lock, told apart from its own failures.
_HELD: Final = 75
#: Ask for the lock of ``$LOOK_LOCK`` without waiting and say which node was told what. A missing file is an error:
#: ``flock`` would create it and take a lock nobody holds.
ASK: Final = (
    'if [ ! -e "$LOOK_LOCK" ]; then said="ERROR the probe file is not visible here"; '
    f'else flock -xn -E {_HELD} "$LOOK_LOCK" true; rc=$?; case "$rc" in 0) said={_ACQUIRED} ;; '
    f'{_HELD}) said={BLOCKED} ;; *) said="ERROR flock exited $rc" ;; esac; fi; echo "$(uname -n) $said"'
)
#: The verdicts, one per answer, printed last.
EXCLUDES: Final = '== locks: a lock held on one node STOPS another node'
IGNORED: Final = '== locks: a lock held on one node does NOT stop another node'
UNPROVEN: Final = '== locks: not measured'


def holding(step: str, root: str) -> str:
    """Hold a probe file's lock under ``<root>/cache`` on this node, ask here (the control), then run *step*."""
    probe = shlex.quote(f'{root}/cache')
    return (
        f'LOOK_LOCK=$(mktemp {probe}/.look-lock.XXXXXX) || exit 0; export LOOK_LOCK; '
        'trap \'rm -f "$LOOK_LOCK"\' EXIT; exec 9<"$LOOK_LOCK"; flock -x 9 || exit 0; '
        'echo "filesystem $(stat -f -c %T "$LOOK_LOCK")"; '
        f'printf "same-node "; {ASK}; {step}'
    )


def lock_rows(out: str) -> list[str]:
    """What the read printed, then its ONE verdict: only a control that was stopped and a second node judge."""
    lines = out.rstrip().splitlines()
    control = next((line.split() for line in lines if line.startswith('same-node ')), [])
    asked = next((line.split() for line in lines if line.split()[1:] in ([_ACQUIRED], [BLOCKED])), [])
    if not lines:
        return []
    if control[2:] != [BLOCKED]:
        why = 'the control failed: the same node was not stopped by the held lock'
    elif not asked:
        why = 'no other node answered'
    elif asked[0] == control[1]:
        why = 'the step ran on the node holding the lock'
    else:
        return [*lines, EXCLUDES if asked[1] == BLOCKED else IGNORED]
    return [*lines, f'{UNPROVEN} -- {why}']


# ORIGINAL: 2026-12-22, the cross-node lock measurement
__provenance__ = ('original',)

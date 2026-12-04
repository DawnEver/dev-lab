"""THE DECIDER SEAT (TASK-DECIDER-DECLARED, workflow design section 1): who may record a task's decision.

A task whose ``TASK.md`` declares ``deciders: <machine or login@machine>, ...`` takes a decision only from such a seat
(:func:`refuse_undeclared_decider`, :func:`seat`); a task declaring none takes it from any session on its branch.
"""

from __future__ import annotations

import getpass

from dev_lab.dev.taskauthority import AuthorityRefused

__all__ = ['refuse_undeclared_decider', 'seat']


def seat() -> tuple[str, str]:
    """Session seat: its machine (:func:`~dev_lab.dev.native_session.machine_name`) and ``login@machine``."""
    from dev_lab.dev.native_session import machine_name  # noqa: PLC0415 -- the machine file, only for a decider check

    machine = machine_name()
    return machine, f'{getpass.getuser()}@{machine}'


def refuse_undeclared_decider(slug: str, fields: dict[str, str], here: tuple[str, str]) -> None:
    """Refuse a decision of *slug* from the seat *here* (machine, login@machine) its ``deciders`` field omits.

    Seats compare case-insensitively; a task declaring no ``deciders`` refuses nobody.
    """
    declared = [d.strip() for d in fields.get('deciders', '').split(',') if d.strip()]
    if not declared or {d.lower() for d in declared} & {h.lower() for h in here}:
        return
    queue = fields.get('queue', '')
    where = (
        f'#{queue} with python -m dev_lab.dev.forge issue comment {queue} "<question>"'
        if queue
        else 'the task\'s queue issue with python -m dev_lab.dev.forge issue comment <number> "<question>"'
    )
    msg = (
        f'task decide refused: {slug} decisions are recorded by the declared decider seat ({", ".join(declared)}); '
        f'you are {here[0]} (TASK-DECIDER-DECLARED). Door: post the question on {where} and continue with '
        'PROPOSED (D266, D267)'
    )
    raise AuthorityRefused(msg)

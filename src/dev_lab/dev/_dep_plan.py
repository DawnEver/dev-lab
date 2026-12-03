"""WHAT A DRY RUN SAYS INSTEAD OF CLAIMING: a plan takes nothing on the box, so it names what would refuse the run.

A dry run of :mod:`dev_lab.dev.dep` holds no environment seat and no cores or memory (measured 2026-12-01: a
``--bootstrap --dry-run`` asked the ledger for a native build's memory, was refused on a busy box and exited 1 with
no plan). It READS the ledger and the process census instead, and each holder becomes a line of the plan.

A REAL run whose seat was not granted gets the same reading as its refusal (:func:`held`): who holds the
environment, or the box queue ahead of it when nobody does.
"""

from __future__ import annotations

from dev_lab.dev.envseat import EnvironmentSeat

__all__ = ['blockers', 'held']


def blockers(prefix: str, in_use: str) -> tuple[str, ...]:
    """Each thing that would refuse the real change of the environment at *prefix* now; empty when nothing would.

    *in_use* is the refusal the live processes executing from it would get (``''`` for none); the seat's holders
    are read from the ledger, never claimed.
    """
    held = tuple(
        f'WOULD BE REFUSED NOW: {one.what} (pid {one.pid}) holds this environment; the real run waits for it to end'
        for one in EnvironmentSeat.holders(prefix)
    )
    return (*held, f'WOULD BE REFUSED NOW: {in_use}') if in_use else held


def held(name: str, refused: object, prefix: str, wait_s: float) -> str:
    """H1, PREVENTED: the seat was not granted; the refusal names who holds it, or the queue ahead when nobody does."""
    if not EnvironmentSeat.holders(prefix):
        return (
            f'{name}: {refused}. Nothing holds this environment: the box queue is ahead of it after waiting '
            f'{wait_s:.0f} s (its bound). `python -m lab_commons.box claims` names what holds the room; re-issue '
            f'when it drains; nothing else is required.'
        )
    return (
        f'{name}: a verdict is running in this environment ({refused}). Its env_key is '
        f'computed when the run ENDS, so mutating this environment now would make that verdict name '
        f'an environment it never tested. Wait for that run to finish and re-issue; nothing else is '
        f'required.'
    )

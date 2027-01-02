"""A VERIFICATION CLUSTER SEAT RUNS A REQUEST, BOUNDED -- user ruling 2026-12-03 ("agree to verification", translated).

A seat claims a ``forge try`` / ``forge request`` and runs it as a Slurm job through the path it runs a
``tests/<part>`` part (:mod:`dev_lab.dev.forgerun`): the request's selection is the run's ``collect``
(:func:`seat_collect`). Only the repository's own test producer (:data:`~dev_lab.dev.forgerequest.TESTS`) maps onto
that path; any other producer waits for a box. WHICH seat runs one is the family's roles binding: the seat whose
grant role executes the repo's ``tests`` (:func:`seat_runs`, #1480); a research seat runs
only a request its task pins to it (:func:`role_refusal`).

THE BOUND KEEPS PART WORK FIRST. The seat's machine file declares what one request may ask::

    [serve.requests]     # PROPOSED (2026-12-03); absent: no per-request bound beyond the roles binding
    cpu = 4
    mem = "16 GiB"
    wall = "2 h"

How many cores every running request may hold together is the seat grant's REQUEST CAP, not this table's:
:attr:`lab_commons.hpc.grants.Grant.request_cores` (user 2026-12-10, translated: "16 cores is the cap for test
requests allowed outside CI", while CI parts read the account's ``cores``; one cap on cores in use, which
subsumes a count of requests, user ruling 2026-12-03). A request over the bound, one whose cpu would lift the cores
the seat's running requests hold past the cap (the refusal names its source), or one met while a part of the
pass waits for room on the seat, waits named (:func:`seat_refusal`) -- until it is overdue
(:data:`dev_lab.dev.forgebatch.REQUEST_WAITS`). A request also waits while a run of its own
commit holds the seat: both would share the commit's cluster run tree.
``forge try`` reads the same bound off the seat's card (:meth:`RequestBound.card`).
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, cast

from lab_commons.box import GB
from lab_commons.compute.probe import OS_NAMES
from lab_commons.hpc.allocation import assignment
from lab_commons.hpc.allocation import parse as parse_allocation
from lab_commons.quantity import QuantityRefused, parse

from dev_lab.dev.forgerequest import CASE, TESTS, Declared
from dev_lab.dev.forgerequestline import MARK_LABEL, SEAT_LABEL, TASK_LABEL
from dev_lab.dev.forgeschedule import NO_HOST
from dev_lab.dev.hpcaccount.spec import RESEARCH

__all__ = [
    'ASSIGN_DOOR',
    'TABLE',
    'RequestBound',
    'assignment_refusal',
    'bound_of',
    'mark_of',
    'pinned_seat',
    'pinned_task',
    'role_refusal',
    'seat_collect',
    'seat_refusal',
    'seat_runs',
    'selected_of',
]

#: Where a seat declares its request bound: the ``requests`` key of the machine file's ``[serve]`` table.
TABLE: Final = '[serve.requests]'
#: The integrator's door that assigns a research account to a task (the allocation record's ``accounts``). The task is
#: named by its bare slug (``toolchain``, any authority) or exactly as ``<slug>@<authority>``; no expiry is needed.
ASSIGN_DOOR: Final = (
    'the integrator assigns it: python -m dev_lab.dev.hpcaccount allocate --assign <account>=<task slug> '
    '(the bare slug, e.g. toolchain, or exactly <slug>@<authority>; an account may serve several tasks)'
)
_KEYS: Final = frozenset({'cpu', 'mem', 'wall'})


@dataclass(frozen=True)
class RequestBound:
    """What one request may ask of a seat (how many cores all its requests hold together is the grant's cap)."""

    cpu: float
    mem_gb: float
    wall_s: float

    def over(self, cpu: float, mem_gb: float, wall_s: float) -> str:
        """Why a request of this size exceeds the bound, ``''`` when it fits."""
        said = [
            *([f'cpu {cpu:g} > {self.cpu:g}'] if cpu > self.cpu else []),
            *([f'mem {mem_gb:g} GiB > {self.mem_gb:g} GiB'] if mem_gb > self.mem_gb else []),
            *([f'wall {wall_s / 3600:g} h > {self.wall_s / 3600:g} h'] if wall_s > self.wall_s else []),
        ]
        return f'over the seat request bound {TABLE}: {", ".join(said)}' if said else ''

    def card(self) -> dict[str, float]:
        """The bound as a host card carries it (``forge try`` reads it there)."""
        return {'cpu': self.cpu, 'mem_gb': self.mem_gb, 'wall_s': self.wall_s}

    @classmethod
    def of_card(cls, row: Mapping[str, Any]) -> RequestBound | None:
        """The bound a card carries; ``None`` when it carries none."""
        if not row:
            return None
        return cls(float(row['cpu']), float(row['mem_gb']), float(row['wall_s']))


def bound_of(serve: Mapping[str, Any]) -> RequestBound | None:
    """``[serve.requests]`` of the machine file's *serve* table; ``None`` when absent, a bad row refused by key."""
    given: object = serve.get('requests')
    if given is None:
        return None
    row = cast('Mapping[str, object]', given if isinstance(given, Mapping) else {})  # a non-table lacks every key
    if wrong := sorted(_KEYS ^ set(row)):
        msg = f'{TABLE} declares exactly {sorted(_KEYS)}; check {", ".join(wrong)}'
        raise ValueError(msg)
    try:
        mem = parse(f'{TABLE} mem', row['mem'], 'size', positive=True)
        wall = parse(f'{TABLE} wall', row['wall'], 'duration', positive=True)
    except QuantityRefused as bad:
        raise ValueError(str(bad)) from bad
    cpu = row['cpu']
    if not isinstance(cpu, (int, float)) or isinstance(cpu, bool) or cpu <= 0:
        msg = f'{TABLE} cpu must be a positive number; got {cpu!r}'
        raise ValueError(msg)
    return RequestBound(float(cpu), mem / GB, wall)


def seat_refusal(
    bound: RequestBound | None,
    declared: Declared,
    *,
    sha: str,
    runs: Mapping[str, str],
    parts_waiting: str,
    held_cores: float = 0.0,
    cap: tuple[float, str] | None = None,
) -> str:
    """Why a verification seat does not claim the request *declared* at *sha* now, ``''`` when it does.

    *runs* is every run this seat holds, sha -> its status context; *parts_waiting* the key of a part this pass
    left waiting for room on the seat (``''``: none); *held_cores* the cores its running requests hold; *cap* the
    seat grant's request cap and its source (:attr:`lab_commons.hpc.grants.Grant.request_cores`; ``None``: none).
    """
    return _unrunnable(bound, declared) or _waiting(
        cap, declared.cpu, sha=sha, runs=runs, parts_waiting=parts_waiting, held_cores=held_cores
    )


def _unrunnable(bound: RequestBound | None, declared: Declared) -> str:
    """Why this seat never runs *declared* as it stands: a producer off the part path, or over a declared bound."""
    if declared.name not in {TESTS, CASE}:
        return (
            f'{NO_HOST} on a cluster seat runs producer {declared.name!r}: a seat runs only the {TESTS!r} producer, '
            f'and a research seat also {CASE!r} pinned to it'
        )
    return '' if bound is None else bound.over(declared.cpu, declared.mem / GB, declared.wall)


def _waiting(
    cap: tuple[float, str] | None,
    cpu: float,
    *,
    sha: str,
    runs: Mapping[str, str],
    parts_waiting: str,
    held_cores: float,
) -> str:
    """Why a request this seat can run waits now: its commit's run, the request cap, or a part waiting first."""
    if sha in runs:
        return f'waiting: a run of its commit ({runs[sha]}) holds this seat'
    if cap is not None and held_cores + cpu > cap[0]:
        return (
            f'waiting: running requests hold {held_cores:g} core(s) and this one asks {cpu:g}, past the request cap '
            f'{cap[1]} (raise it in the family declaration: [[hpc.grant]], slurm_accounts.<account> or [hpc] '
            'request_cores)'
        )
    if parts_waiting:
        return f'waiting: {parts_waiting} waits for room on this seat, and parts keep priority over requests'
    return ''


def pinned_seat(labels: Sequence[str]) -> str:
    """The research account a request job is pinned to (``forge request --seat``); ``''`` when it is unpinned."""
    return next((one.removeprefix(SEAT_LABEL) for one in labels if one.startswith(SEAT_LABEL)), '')


def pinned_task(labels: Sequence[str]) -> str:
    """The task a pinned request names (its requester's branch); ``''`` when it names none."""
    return next((one.removeprefix(TASK_LABEL) for one in labels if one.startswith(TASK_LABEL)), '')


def role_refusal(role: str, account: str, pin: str, *, task: str, record: str | None, now: datetime) -> str:
    """Why a seat of *role* under *account* claims no request pinned to *pin* (``''``: unpinned) now.

    No seat runs a request pinned to another. A research seat runs ONLY a request pinned to its own account for the
    task the allocation record assigns it (user ruling 2026-12-03, #705). Any other seat the roles binding admitted
    (:func:`seat_runs`: the repo's ``tests`` executor, #1480) runs unpinned requests and those
    pinned to itself.
    """
    if pin and pin != account:
        return f'{NO_HOST}: it is pinned to seat {pin}, not this seat ({account})'
    if role != RESEARCH:
        return ''
    return _research_refusal(account, pin, task=task, record=record, now=now)


def _research_refusal(account: str, pin: str, *, task: str, record: str | None, now: datetime) -> str:
    """Why research seat *account* claims no request pinned to *pin* for *task* (``''``: it claims it).

    The allocation record's ``accounts`` decides (:func:`assignment_refusal`): in force, it must list the request's
    task among this account's; the integrator assigns it with :data:`ASSIGN_DOOR`.
    """
    if not pin:
        return (
            f'{NO_HOST} on research seat {account} runs an unpinned request: a task pins its assigned seat with '
            '`forge request tests|case --seat <account>`'
        )
    why = assignment_refusal(record, account, task or 'no task (its branch is no pr/<task>/<feature>)', now=now)
    return f'{NO_HOST}: {why}' if why else ''


def _held_by(record: str | None, task: str) -> list[str]:
    """The research accounts *record* assigns to *task* (its bare slug or exact id), sorted."""
    accounts = parse_allocation(record).accounts if record is not None else {}
    return sorted(one for one, tasks in accounts.items() if {task, task.split('@', 1)[0]} & tasks)


def assignment_refusal(record: str | None, account: str, task: str, *, now: datetime) -> str:
    """Why the allocation record does not assign research *account* to *task* at *now* (``''``: it does).

    The record is many-to-many (user ruling 2026-12-20): *task* is admitted when it is one of the account's tasks,
    named there exactly or by its bare slug (``<slug>`` matches ``<slug>@<authority>``). Every refusal names
    :data:`ASSIGN_DOOR`.
    """
    try:
        assigned, why = assignment(record, account, now=now)
    except (ValueError, KeyError) as unread:
        return f'research seat {account} cannot read the allocation record ({unread}); {ASSIGN_DOOR}'
    if why:
        held = _held_by(record, task)  # a grant's name (ada-alice) is no account's: the record knows the login
        own = f'task {task} holds {", ".join(held)} there: name one of these, or ' if held else ''
        return f'research seat {account} is {why} in the allocation record; {own}{ASSIGN_DOOR}'
    if task in assigned or task.split('@', 1)[0] in assigned:
        return ''
    return f'research seat {account} is assigned to task(s) {", ".join(sorted(assigned))}, not {task}; {ASSIGN_DOOR}'


def mark_of(labels: Sequence[str]) -> str:
    """The marker a test request selects by (``mark`` in its line), ``''`` for its whole files."""
    return next((one.removeprefix(MARK_LABEL) for one in labels if one.startswith(MARK_LABEL)), '')


def seat_collect(paths: Sequence[str], labels: Sequence[str] = ()) -> str:
    """A request's selection as a cluster run's ``collect``: its paths, shell-quoted (a case's id and selection).

    The mark among its *labels* leads them as ``-m <mark>``; :func:`selected_of` takes it off before pytest is asked.
    """
    return shlex.join(['-m', mark, *paths] if (mark := mark_of(labels)) else paths)


def selected_of(collect: str) -> tuple[str, str]:
    """*collect* without its leading ``-m <mark>``, and the mark: pytest keeps only the last ``-m`` it is given.

    So the mark is joined to the part's own expression (``RunSpec.select``) and never handed beside it.
    """
    head, _, rest = collect.partition(' ')
    if head != '-m':
        return collect, ''
    mark, _, paths = rest.partition(' ')
    return paths, mark


def seat_runs(declared: Declared, *, runs_tests: bool, pinned_here: bool = False) -> bool:
    """Whether a cluster seat runs the request producing *declared*.

    Over a linux need-set only: :data:`TESTS` on a seat the roles binding names as the repo's ``tests`` executor
    (*runs_tests*, :func:`dev_lab.dev.roles.performs_on`), and :data:`CASE` on a research seat the request is pinned
    to (*pinned_here*, PROPOSED D9).
    """
    producer = (runs_tests and declared.name == TESTS) or (pinned_here and declared.name == CASE)
    return producer and _linux(declared.needs)


def _linux(needs: frozenset[str]) -> bool:
    """Whether *needs* names no OS but linux: what a cluster seat can satisfy."""
    return not (needs & (set(OS_NAMES.values()) - {OS_NAMES['linux']}))


# ORIGINAL: 2026-12-03, a verification cluster seat running one bounded request
__provenance__ = ('original',)

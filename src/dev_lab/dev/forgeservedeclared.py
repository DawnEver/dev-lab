"""THE DECLARATION A SERVE READS, refused by name: this host's machine file tables, read in one place.

Measured 2026-11-22: ``forge serve`` read ``[schedule]``, ``[serve]``, ``[capabilities]``, the priority table, the
account's affinity (:func:`dev_lab.dev.forgeaffinity.declared`) and its ``[deploy]`` role uncaught, so a machine file
its layered reader refuses was a ValueError traceback out of every tick. :func:`declaration` reads them all and
turns a reader's refusal into :class:`DeclarationRefused` -- the release, the cause and, on a cluster account, the
door (the re-render) -- which ``serve``'s CLI prints as one line, exit 2: the guard the cron tick has for its own
reads (:mod:`dev_lab.dev.hpcaccount.tick`).

Measured 2026-11-26: ONE ``[capabilities.<vendor>]`` row without ``seats`` raised lab-commons' ``UndeclaredSeat``
(a LookupError, so no release either) out of every tick, and one vendor's missing count stopped all serving.
:func:`supplied` WITHHOLDS that row from this host's supply and hands its cause and door to *withhold* (the tick's
``seat`` alarm); every other row still supplies. A malformed row is still a refused declaration. Whether a row is
withheld is lab-commons' one rule (``lab_commons.box.machine.withheld``), which its own seat readers -- the cluster
standing's ``account_seats`` among them -- ask too.

A FORGE TEST RUN ON A VERIFICATION ACCOUNT RUNS ONLY IN-HOUSE CODE (D510, moved here by the user ruling 2026-12-06:
an HPC account is general, so a verification account may hold the same programs and seats as a research one).
:func:`in_house` withholds every vendor row from a verification serve's supply and names its cause and door to
*withhold*: a part needing that program is never claimed there; a research account's serve runs it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from lab_commons.box.machine import VENDOR_TOOLS, provided, withheld
from lab_commons.compute.priority import PRIORITY_TABLE, Priority
from lab_commons.compute.serves import SERVE_TABLE, Serves
from lab_commons.config import config_path, section
from lab_commons.hpc.account import ClusterAccount
from lab_commons.hpc.retired import refuse_retired_keys

from dev_lab.dev import gpuneeds
from dev_lab.dev.forgeaffinity import declared
from dev_lab.dev.forgeseatrequest import bound_of
from dev_lab.dev.githubtests import github_serve_refusal
from dev_lab.dev.hpcaccount.grantslice import refused_with_door
from dev_lab.dev.hpcaccount.spec import VERIFICATION, load, schedule_tick

__all__ = ['DeclarationRefused', 'declaration', 'in_house', 'supplied']


class DeclarationRefused(ValueError):
    """The declaration of this host -- the machine file a serve reads its tables from -- was refused by its reader.

    A named release, never a traceback (the guard :mod:`dev_lab.dev.hpcaccount.tick` has for its own reads): the
    message is the release, the reader's cause and, on a cluster account, its door, the re-render.
    """


def supplied(table: Mapping[str, Any], withhold: Callable[[str], object]) -> dict[str, dict[str, Any]]:
    """:func:`provided` over *table*, each vendor row with no declared seat count withheld and named to *withhold*.

    Raises:
        ValueError: a malformed row (:func:`provided`'s refusal), never an undeclared seat.

    """
    rows = provided(table)
    for name, facts in list(rows.items()):
        if (why := withheld(name, declared='seats' in facts)) is not None:
            withhold(why)
            del rows[name]
    return rows


def in_house(
    rows: Mapping[str, dict[str, Any]], role: str, withhold: Callable[[str], object]
) -> dict[str, dict[str, Any]]:
    """*rows* a serve of *role* may run: on a VERIFICATION account every vendor row withheld, named to *withhold*."""
    if role != VERIFICATION:
        return dict(rows)
    for name in sorted(set(rows) & VENDOR_TOOLS):
        withhold(
            f'{name}: a vendor program is never run inside a forge test run on a verification account (D510) -- '
            f'its part is served by a research account declaring [capabilities.{name}]'
        )
    return {name: facts for name, facts in rows.items() if name not in VENDOR_TOOLS}


def declaration(
    repo: str,
    seat: ClusterAccount | None,
    table: Mapping[str, Any] | None,
    *,
    withhold: Callable[[str], object],
) -> tuple[Mapping[str, Any], Any, Priority, Serves, Sequence[str], str]:
    """Every read of this host's declaration: ``[schedule]``, the capabilities, priority, serves, affinity, role.

    A vendor capability with no declared seat count is withheld from the supply (:func:`supplied`), named to
    *withhold*; the rest is served.

    Raises:
        DeclarationRefused: a reader refused the machine file (or the family file under it), or a cluster seat
            was asked to serve a GitHub repo (:func:`dev_lab.dev.githubtests.github_serve_refusal`).

    """
    if seat is not None and (github := github_serve_refusal(repo)) is not None:
        msg = f'released, not served this tick: {github}'
        raise DeclarationRefused(msg)
    try:
        table = section('schedule') if table is None else table
        schedule_tick(table)  # its period, refused here by name rather than mid-tick
        refuse_retired_keys('serve', section('serve'))
        refuse_retired_keys('capabilities', section('capabilities'))
        gpuneeds.refuse_declared(section('capabilities'))
        capable = supplied(section('capabilities'), withhold)
        priority = Priority.of(section(PRIORITY_TABLE))
        serves = Serves.of(section(SERVE_TABLE))
        bound_of(section(SERVE_TABLE))  # [serve.requests], refused here by name rather than mid-tick
        verify = declared(config_path(), repo) if seat is not None else ()  # HPC account affinity
        role = deployed.role if seat is not None and (deployed := load(config_path())) else ''  # its card shows it
        capable = in_house(capable, role, withhold)
    except ValueError as unread:
        cause = refused_with_door(unread) if seat is not None else str(unread)
        msg = f'released, not served this tick: {cause}'
        raise DeclarationRefused(msg) from unread
    return table, capable, priority, serves, verify, role


# the declaration a serve reads, refused by name, split from forgeserve (2026-11-22)
__provenance__ = ('original',)

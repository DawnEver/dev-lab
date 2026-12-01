"""EVERY ACCOUNT DIRECTORY HAS A RETENTION ROW: nothing the tick writes under the account root grows unjudged.

The account layout is declared once (:mod:`lab_commons.hpc.layout`): every ``Final`` path under ``$LAB_ROOT`` is a
directory a tick, a deploy or a job writes. :data:`dev_lab.dev.retentionplan.PRODUCERS` names, per layout name,
what reclaims it -- a retention rule or the producer that releases its own. A new directory with no row fails
here, before it fills an account; a row naming no layout directory is stale and fails too.
"""

from __future__ import annotations

from lab_commons.hpc import layout

from dev_lab.dev.retentionplan import PRODUCERS


def _directories() -> set[str]:
    prefix = f'{layout.ROOT}/'
    return {name for name, value in vars(layout).items() if isinstance(value, str) and value.startswith(prefix)}


def test_every_account_directory_has_a_retention_row() -> None:
    missing = sorted(_directories() - set(PRODUCERS))
    assert not missing, f'add a retentionplan.PRODUCERS row (a rule, or the producer that releases it) for {missing}'


def test_every_row_names_a_layout_directory() -> None:
    stale = sorted(set(PRODUCERS) - _directories())
    assert not stale, f'retentionplan.PRODUCERS rows name no lab_commons.hpc.layout directory: {stale}'


def test_every_row_says_what_reclaims_it() -> None:
    assert all(why.strip() for why in PRODUCERS.values())

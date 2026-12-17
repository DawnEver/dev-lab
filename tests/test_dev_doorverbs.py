"""DOORS-NAME-LIVE-VERBS: every family deny row's door names a verb its module accepts (dev_lab.dev.doorverbs)."""

from __future__ import annotations

import pytest

from dev_lab.dev._deny_rows import DENY_ROWS
from dev_lab.dev.doorverbs import dead_verbs, verbs_of


def test_scratch_verbs_are_read_from_its_source() -> None:
    assert verbs_of('scratch') == frozenset({'list', 'discard', 'remind', 'check', 'claim', 'stop'})


def test_a_dead_scratch_verb_is_named_and_a_live_one_passes() -> None:
    assert dead_verbs('python -m dev_lab.dev.scratch clear <NAME> --yes') == [
        "dev_lab.dev.scratch has no verb 'clear' (its verbs: check, claim, discard, list, remind, stop)"
    ]
    assert dead_verbs('python -m dev_lab.dev.scratch discard <NAME> --as <reason>') == []


def test_a_module_with_no_verbs_or_no_source_is_not_judged() -> None:
    assert dead_verbs('python -m dev_lab.dev.cloneremove <path> --approved <why>') == []
    assert dead_verbs('python -m dev_lab.dev.no_such_module clear') == []


@pytest.mark.parametrize('row', DENY_ROWS, ids=lambda row: str(row['id']))
def test_every_deny_row_door_names_a_live_verb(row: dict[str, object]) -> None:
    assert dead_verbs(f'{row["hazard"]}\n{row["remedy"]}') == []

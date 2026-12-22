"""A case request on a cluster seat runs the repository's declared case entry as ONE array item (PROPOSED D9)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from test_dev_forgerequest import CASE_ENTRY, CASES
from test_dev_forgetick import _declare, _origin

from dev_lab.dev import casestep
from dev_lab.dev.forgerequest import UndeclaredRequest, request_context
from dev_lab.dev.forgeseatrequest import seat_collect
from dev_lab.dev.forgeslurm import entry_of

server = __import__('test_dev_forgetick').server  # the loopback forge fixture _origin answers through


def test_a_case_request_run_is_the_case_item_kind_and_any_other_run_is_not() -> None:
    assert entry_of('linux', request_context('case')) == {
        'entry': casestep.ITEM_ENTRY, 'items': casestep.ITEMS_ENTRY,
    }  # fmt: skip
    assert entry_of('linux', request_context('tests')) == {}, 'PLANTED CONTROL: a test request stays pytest'
    assert entry_of('linux') == {}


def test_the_item_is_the_declared_entry_over_the_collected_case(tmp_path: Path) -> None:
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, CASES)
    (item,) = casestep.items(repo, sha, seat_collect(('machines/ipm_48v', 'fea', 'quad')))
    assert item == {
        'node': 'case machines/ipm_48v --select fea,quad',
        'argv': [*CASE_ENTRY, 'machines/ipm_48v', '--select', 'fea,quad'],
    }


def test_planted_an_item_refuses_what_the_publisher_refuses(tmp_path: Path) -> None:
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, CASES)
    with pytest.raises(UndeclaredRequest, match='case id'):
        casestep.items(repo, sha, seat_collect(('--help',)))


def test_an_entry_runner_that_passes_no_collect_is_named_never_guessed(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r'items\(tree, sha, collect\)'):
        casestep.items(tmp_path, 'a' * 40)


def test_the_item_exits_as_the_entry_does_a_red_naming_its_case(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    ok = casestep.run_item({'node': 'case a', 'argv': ['-c', 'pass']})
    assert ok == {'exit': 0, 'node': 'case a'}
    red = casestep.run_item({'node': 'case b', 'argv': ['-c', 'import sys; print("diverged"); sys.exit(3)']})
    assert red['exit'] == 3
    assert red['reason']['text'].startswith('case b: exit 3')
    assert 'diverged' in red['reason']['text']
    assert sys.executable, 'the tree interpreter runs it'

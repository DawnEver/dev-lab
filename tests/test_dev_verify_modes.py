"""``verify --serial`` / ``--price`` stand for pytest arguments appended last, so they win over a configured width."""

from __future__ import annotations

import argparse

import pytest

from dev_lab.dev import _verify_args
from dev_lab.dev.selection import census_scope


@pytest.fixture(autouse=True)
def _xdist(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_verify_args, 'serial_width', lambda: ['-n', '0'])


@pytest.mark.parametrize(
    ('serial', 'price', 'expected'),
    [
        (False, False, ()),
        (True, False, ('-n', '0')),
        (False, True, ('--timeout=0', '--durations=0', '-n', '0')),
    ],
)
def test_each_mode_names_exactly_its_arguments(*, serial: bool, price: bool, expected: tuple[str, ...]) -> None:
    assert _verify_args.mode_args(argparse.Namespace(serial=serial, price=price)) == expected


@pytest.mark.parametrize(('serial', 'price'), [(True, False), (False, True)])
@pytest.mark.parametrize('node', ['tests/test_x.py::test_a', 'tests/test_x.py::test_a[slab-7]'])
def test_no_mode_makes_its_own_run_unjudgeable(*, serial: bool, price: bool, node: str) -> None:
    """The arguments a mode appends never refuse the skip census: they shape the run, not what it selects.

    Measured 2026-11-30 (a consumer): ``verify --serial -- <one node>`` passed in pytest and was answered
    INCONCLUSIVE, "cannot establish skip census scope for pytest option(s) -n" -- the door's own ``-n 0``.
    """
    mode = _verify_args.mode_args(argparse.Namespace(serial=serial, price=price))
    assert census_scope((node, *mode)) == (False, ()), 'a selected node: a scoped census, and no refusal'
    assert census_scope(mode) == (True, ()), 'the whole suite, serially: still the full census'


@pytest.mark.parametrize(
    'width', [('-n', '4'), ('-n4',), ('-nauto',), ('--numprocesses', '2'), ('--numprocesses=2',), ('--dist', 'load')]
)
def test_a_worker_width_selects_nothing(width: tuple[str, ...]) -> None:
    assert census_scope(width) == (True, ())


def test_the_census_still_refuses_what_it_cannot_read() -> None:
    """PLANTED CONTROL: an unknown option, and a width missing its value, still refuse the census."""
    assert census_scope(('--no-such-option', '-n', '0'))[1], 'an unknown option beside a width'
    assert census_scope(('tests', '-n'))[1], 'a width with no value'
    assert census_scope(('--newest-first',))[1]

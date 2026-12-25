"""Two verify runs of one worktree never share a log: the name is taken, not read off the clock (2026-12-24)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from lab_commons.box import Refused

from dev_lab.dev import datedlog, verifysteps
from dev_lab.dev._verify_coverage import coverage_data
from dev_lab.dev.envseat import EnvironmentSeat
from dev_lab.dev.test_outcomes import outcomes_dir

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


class _OneSecond(datetime):
    @classmethod
    def now(cls, tz: object = None) -> datetime:
        del tz
        return datetime(2026, 12, 24, 20, 1, 15, tzinfo=UTC)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.parts]\noutput = "out/logs"\n', encoding='utf-8')
    monkeypatch.setattr(datedlog.dt, 'datetime', _OneSecond)
    return tmp_path


def test_runs_of_one_second_each_own_their_log_and_its_companions(root: Path) -> None:
    logs = [datedlog.own_log(root, 'verify', 'verify') for _ in range(3)]
    assert [log.name for log in logs] == [f'verify-20261224T200115Z{turn}.log' for turn in ('', '-2', '-3')]
    assert len({outcomes_dir(log) for log in logs}) == len({coverage_data(root, log) for log in logs}) == len(logs)


def test_a_run_refused_before_it_wrote_leaves_no_empty_log(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def full(_seat: EnvironmentSeat) -> Iterator[None]:
        msg = 'the seat is taken'
        raise Refused(msg)
        yield

    monkeypatch.setattr(EnvironmentSeat, 'held', full)
    with pytest.raises(Refused, match='the seat is taken'):
        verifysteps.run_verify(root, ('tests',), hooks=False)
    assert not list(root.rglob('verify-*.log'))

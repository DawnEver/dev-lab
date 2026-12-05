"""The Stop census reminds a seat holding more than OPEN_PR_CAP open PRs; a reminder only (D474), never a refusal."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pytest

from dev_lab.dev import machinehooks, sessionlanes


def test_more_than_the_cap_says_one_warn_line_naming_the_count_and_the_cap() -> None:
    said = sessionlanes.cap_lines(sessionlanes.OPEN_PR_CAP + 2, seat='seat-a')
    assert len(said) == 1
    assert said[0].startswith('WARN:')
    assert f'{sessionlanes.OPEN_PR_CAP + 2} open PRs' in said[0]
    assert f'cap {sessionlanes.OPEN_PR_CAP}' in said[0]
    assert 'seat-a' in said[0]


@pytest.mark.parametrize('count', [None, 0, sessionlanes.OPEN_PR_CAP])
def test_at_or_under_the_cap_or_unknown_says_nothing(count: int | None) -> None:
    assert sessionlanes.cap_lines(count, seat='seat-a') == []


def test_the_count_is_this_seats_own_open_prs_across_every_repo() -> None:
    bodies = {'a': ['[seat-a · claude · pr/x/y]\nbody', '[seat-b · claude · pr/x/z]', ''], 'b': ['[seat-a · codex]']}
    assert sessionlanes.seat_open_prs('seat-a', bodies.values, bound_s=5) == 2


def test_a_slow_forge_is_abandoned_at_the_bound_and_counts_unknown() -> None:
    def slow() -> list[list[str]]:
        time.sleep(3)
        return [['[seat-a]'] * 9]

    started = time.monotonic()
    assert sessionlanes.seat_open_prs('seat-a', slow, bound_s=0.2) is None
    assert time.monotonic() - started < 2


def test_a_forge_failure_counts_unknown() -> None:
    def broken() -> list[list[str]]:
        msg = 'down'
        raise OSError(msg)

    assert sessionlanes.seat_open_prs('seat-a', broken, bound_s=5) is None


def test_over_the_cap_the_stop_hook_only_warns_and_exits_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessionlanes, 'own_open_prs', lambda: ('seat-a', 40))
    monkeypatch.setattr(sessionlanes, 'leftovers', lambda *_a, **_k: [])
    out = io.StringIO()
    payload = json.dumps({'cwd': str(tmp_path)})
    code = machinehooks.main(['run', 'Stop'], stdin=io.StringIO(payload), out=out)
    assert code == 0
    said = out.getvalue().splitlines()
    assert len(said) == 1
    assert said[0].startswith('WARN:')
    assert 'REFUSED' not in out.getvalue()

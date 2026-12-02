"""THE TIDY IS DUE ONCE PER PERIOD, NOT EVERY TICK -- the artifact cleanup and the full retention pass.

Ada 2026-12-02: both accounts' ticks hit their 40 min wall, one read at the wall in "tidying runs and storage"; a
15 min cron then skipped two of every three slots behind the held lock, and verdicts lagged about an hour. The tidy
lists every artifact of the account on the forge and walks the storage roots: work no verdict waits on. The quota
guard before a claim still runs every tick.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_lab.dev._forgeserve_tidy import TIDY_EVERY, tidy_due

_GIT = 'git'


def _repo(tmp_path: Path) -> Path:
    subprocess.run([_GIT, 'init', '-q', str(tmp_path)], check=True, capture_output=True, timeout=60)
    return tmp_path


def test_the_tidy_runs_once_then_waits_its_period_then_runs_again(tmp_path: Path) -> None:
    """First tick: due (and stamped). PLANTED CONTROL: a tick inside the period is not due; one past it is."""
    root = _repo(tmp_path)
    start = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    assert tidy_due(root, now=start)
    assert not tidy_due(root, now=start + TIDY_EVERY - timedelta(minutes=1))
    assert tidy_due(root, now=start + TIDY_EVERY + timedelta(minutes=1))


def test_a_root_with_no_git_directory_is_always_due(tmp_path: Path) -> None:
    """No place to keep the stamp: the tidy runs every tick, as before, never skipped forever."""
    start = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    assert tidy_due(tmp_path / 'absent', now=start)
    assert tidy_due(tmp_path / 'absent', now=start)

"""A REF'S QUEUE AGE SURVIVES ITS PUSHES -- a candidate waits since the ref first waited unverdicted, not since its tip.

Measured 2026-12-07: a branch pushed every 30-60 min in a saturated pool never got a verdict -- each push replaced
the tip, and the tip's commit time restarted the aging term, so it never climbed past the ~40 tips ahead of it.
The age is now the commit time of the OLDEST first-parent ancestor still lacking the part, walking back from the tip
until a commit carries the part's status (any state: a host reached it) or the integration branch. Real git repos.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from dev_lab.dev._forgeschedule_since import waiting_since
from dev_lab.dev.forgestatus import CommitStatus

_INTEGRATION = 'integrate/main'


def _git(repo: Path, *args: str, when: str = '2026-12-01T00:00:00+00:00') -> str:
    env = {**os.environ, 'GIT_AUTHOR_DATE': when, 'GIT_COMMITTER_DATE': when}
    done = subprocess.run(
        [shutil.which('git') or 'git', '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'core.hooksPath=/dev/null',
         *args],
        cwd=repo, env=env, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


def _commit(repo: Path, name: str, hour: int) -> str:
    when = f'2026-12-01T{hour:02d}:00:00+00:00'
    (repo / name).write_text(name, encoding='utf-8')
    _git(repo, 'add', name, when=when)
    _git(repo, 'commit', '-q', '-m', name, when=when)
    return _git(repo, 'rev-parse', 'HEAD')


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', _INTEGRATION)
    _commit(repo, 'root', 0)
    _git(repo, 'update-ref', f'refs/remotes/origin/{_INTEGRATION}', _INTEGRATION)
    _git(repo, 'checkout', '-q', '-b', 'pr/x/integration')
    return repo


def _at(hour: int) -> datetime:
    return datetime(2026, 12, 1, hour, tzinfo=UTC)


def test_a_pushed_tip_keeps_the_age_of_its_unverdicted_predecessors(tmp_path: Path) -> None:
    """Three pushes, none reached: tests/base waits since the first; tests/jmag, verdicted at the 2nd, since the 3rd.

    PLANTED CONTROL: a pending claim (any status of the part) ends the wait, so jmag does not reach back past it.
    """
    repo = _repo(tmp_path)
    first = _commit(repo, 'a', 1)
    second = _commit(repo, 'b', 2)
    tip = _commit(repo, 'c', 3)
    statuses = {second: (CommitStatus('tests/jmag', 'pending', 'claimed', ''),)}
    since = waiting_since(
        repo, tip, ('base', 'jmag'), lambda sha: statuses.get(sha, ()), integration=_INTEGRATION, tip_at=_at(3)
    )
    assert since == {'base': _at(1), 'jmag': _at(3)}
    assert first


def test_the_walk_stops_at_the_integration_branch(tmp_path: Path) -> None:
    """The root commit (on integration) lacks every status, yet the ref's age starts at its own first commit."""
    repo = _repo(tmp_path)
    tip = _commit(repo, 'a', 5)
    since = waiting_since(repo, tip, ('base',), lambda _sha: (), integration=_INTEGRATION, tip_at=_at(5))
    assert since == {'base': _at(5)}

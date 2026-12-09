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

from dev_lab.dev._forgeschedule_since import waiting_since, walks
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


def test_one_git_walk_answers_every_tip_as_the_per_tip_walk_did(tmp_path: Path) -> None:
    """v1 2026-12-08: two git processes per candidate (38 of them, 7 s); ONE walk now serves every tip.

    The integration branch's own tip (stop ``''``) walks its own history; a PR tip stops at integration.
    """
    repo = _repo(tmp_path)
    _commit(repo, 'a', 1)
    second = _commit(repo, 'b', 2)
    tip = _commit(repo, 'c', 3)
    base = _git(repo, 'rev-parse', f'refs/remotes/origin/{_INTEGRATION}')
    walked = walks(repo, {tip: _INTEGRATION, second: _INTEGRATION, base: ''}, 12)
    assert [sha for sha, _ in walked[tip]] == [second, _git(repo, 'rev-parse', 'HEAD~2')]
    assert walked[tip][0][1] == _at(2)
    assert [sha for sha, _ in walked[second]] == [_git(repo, 'rev-parse', 'HEAD~2')]
    assert walked[base] == []
    statuses: dict[str, tuple[CommitStatus, ...]] = {}
    since = waiting_since(
        repo, tip, ('base',), lambda sha: statuses.get(sha, ()), integration=_INTEGRATION, tip_at=_at(3),
        walked=walked[tip],
    )  # fmt: skip
    assert since == {'base': _at(1)}

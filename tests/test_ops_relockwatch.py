"""RELOCK-IS-CURRENT (PROPOSED): the break-glass tick alarms a served repo whose lock lags.

The incident (2026-12-06): GitHub skipped dev-lab's hourly ``relock.yml`` after 12:12, the lock fell 51.9 h behind
lab-commons and every PR went red on ``lock/lag`` -- and nothing alerted. Every repo now relocks on its ops host's
``[ops.relock]`` (user ruling 2026-12-09); the watch alarms a duty that did not run, and triggers nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.lockcheck import UNRESOLVED
from dev_lab.ops.relockwatch import STATE_FILE, Repo, failures, watch

HOUR = 3600.0
NOW = 1_800_000_000.0
STALE = ('uv.lock pins lab-commons 3 landings (51.9 h) behind its integrate/main (window 8.0 h)',)


@dataclass
class Fake:
    lock: str = 'LOCK'
    #: The open relock PR's number, head and lock; none by default.
    relock: tuple[int, str, str] | None = None

    def declaration(self, ref: str) -> str:
        raise AssertionError(ref)

    def file_at(self, path: str, ref: str) -> str:
        assert path == 'uv.lock'
        if self.relock is not None and ref == self.relock[1]:
            return self.relock[2]
        assert ref == 'integrate/main'
        return self.lock

    def statuses(self, head: str) -> list[CommitStatus]:
        del head
        return []

    def relock_pull(self) -> tuple[int, str] | None:
        return None if self.relock is None else self.relock[:2]


def _run(tmp_path: Path, repos: list[Repo], lagged: tuple[str, ...], *, now: float = NOW) -> list[tuple[str, str]]:
    alerts: list[tuple[str, str]] = []
    watch(repos, state=tmp_path, now=now, alert=lambda t, b: alerts.append((t, b)),
          integration_of=lambda _forge: 'integrate/main', lag=lambda _lock, _w: lagged)  # fmt: skip
    return alerts


def test_a_lagging_lock_alerts_once_naming_its_host_duty(tmp_path: Path) -> None:
    repo = Repo('dev-lab', 'host', Fake())
    [(title, body)] = _run(tmp_path, [repo], STALE)
    assert 'RELOCK STALLED: dev-lab' in title
    assert STALE[0] in body, 'the lock/lag reading is the cause, not restated'
    assert '[ops.relock]' in body
    assert 'Door:' in body
    assert 'relock.yml' not in body, 'no workflow relocks (user ruling 2026-12-09)'
    assert _run(tmp_path, [repo], STALE, now=NOW + HOUR) == [], 'an hourly tick never repeats the alert'


def test_recovery_clears_once(tmp_path: Path) -> None:
    repo = Repo('dev-lab', 'host', Fake())
    _run(tmp_path, [repo], STALE)
    [(title, _)] = _run(tmp_path, [repo], ())
    assert title == 'relock current again: dev-lab'
    assert _run(tmp_path, [repo], ()) == []
    assert (tmp_path / STATE_FILE).read_text(encoding='utf-8').strip() == '{}'


def test_other_relock_kinds_and_unresolved_readings_raise_nothing(tmp_path: Path) -> None:
    assert _run(tmp_path, [Repo('h', 'hpc', Fake())], STALE) == []
    assert _run(tmp_path, [Repo('r', 'host', Fake())], (f'{UNRESOLVED}: lab-commons: fetch failed',)) == []


def _lock(sha: str) -> str:
    return (
        '[[package]]\nname = "lab-commons"\nversion = "1"\n'
        f'source = {{ git = "https://example.invalid/lab-commons?branch=integrate/main#{sha}" }}\n'
    )


def test_a_relock_pr_unlanded_past_the_window_is_the_alerts_first_door(tmp_path: Path) -> None:
    """2026-12-11: a relock PR sat unlanded for hours; the integrator is told once that landing it is the fix.

    PLANTED CONTROL: a relock PR pinning what integration pins already is no door; the host duty's door remains.
    """
    old, new = 'b' * 40, 'c' * 40
    [(_, body)] = _run(tmp_path, [Repo('consumer', 'host', Fake(_lock(old), (3632, 'h' * 40, _lock(new))))], STALE)
    assert f'Door: land the relock PR #3632 (it pins {new[:12]})' in body
    assert '[ops.relock]' in body
    [(_, same)] = _run(tmp_path / 'b', [Repo('m', 'host', Fake(_lock(old), (1, 'h' * 40, _lock(old))))], STALE)
    assert 'relock PR #' not in same, 'CONTROL: a relock pinning the same commit is no door'


@dataclass(frozen=True)
class Pass:
    repo: str
    state: str
    cause: str = ''
    door: str = ''


CAUSE = 'uv lock --upgrade --dry-run refused: build-failed: Failed to build `pyfoo==1.0`'
DOOR = 'help: `pyfoo` was included because ... pass `--no-build-isolation`'


def _fail(tmp_path: Path, passes: list[Pass]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    pages: list[tuple[str, str]] = []
    notes: list[tuple[str, str]] = []
    failures(passes, state=tmp_path, page=lambda t, b: pages.append((t, b)), note=lambda r, t: notes.append((r, t)))
    return pages, notes


def test_a_relock_failing_on_consecutive_runs_pages_once_and_notes_its_pr_once(tmp_path: Path) -> None:
    """forge-a1, ~10 h: the same failure each hour reached only the digest, and pr/relock just stopped moving."""
    failed = Pass('v1', 'failed', CAUSE, DOOR)
    assert _fail(tmp_path, [failed]) == ([], []), 'one failed run is the digest line only'
    pages, notes = _fail(tmp_path, [failed])
    [(title, body)] = pages
    assert 'v1' in title
    assert CAUSE in body
    assert DOOR in body, 'the door the error names'
    [(repo, text)] = notes
    assert repo == 'v1'
    assert CAUSE in text
    assert DOOR in text
    assert _fail(tmp_path, [failed]) == ([], []), 'repeat suppressed per (repo, cause)'


def test_a_changed_cause_pages_and_updates_the_note_again(tmp_path: Path) -> None:
    for _ in range(3):
        _fail(tmp_path, [Pass('v1', 'failed', CAUSE, DOOR)])
    pages, notes = _fail(tmp_path, [Pass('v1', 'failed', 'the push lost its lease')])
    assert len(pages) == 1
    assert 'the push lost its lease' in pages[0][1]
    assert [repo for repo, _ in notes] == ['v1']


def test_a_recovered_relock_notes_its_recovery_once(tmp_path: Path) -> None:
    """PLANTED CONTROL: a relock that never failed notes nothing."""
    _fail(tmp_path, [Pass('v1', 'failed', CAUSE), Pass('ok', 'relocked')])
    _fail(tmp_path, [Pass('v1', 'failed', CAUSE), Pass('ok', 'relocked')])
    pages, notes = _fail(tmp_path, [Pass('v1', 'relocked'), Pass('ok', 'relocked')])
    assert pages == []
    [(repo, text)] = notes
    assert repo == 'v1'
    assert 'relock recovered' in text
    assert _fail(tmp_path, [Pass('v1', 'relocked')]) == ([], [])
    assert _fail(tmp_path, [Pass('v1', 'failed', CAUSE)]) == ([], []), 'the count starts afresh after a recovery'


def test_a_note_the_forge_refuses_is_said_and_tried_again(tmp_path: Path) -> None:
    def refused(_repo: str, _text: str) -> None:
        down = 'forge down'
        raise OSError(down)

    failed = Pass('v1', 'failed', CAUSE)
    failures([failed], state=tmp_path, page=lambda _t, _b: None, note=refused)
    lines = failures([failed], state=tmp_path, page=lambda _t, _b: None, note=refused)
    assert any('forge down' in line for line in lines)
    assert _fail(tmp_path, [failed])[1], 'the unwritten note is written on the next run'

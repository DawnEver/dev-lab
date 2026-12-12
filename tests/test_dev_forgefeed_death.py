"""HEARER-DIED: the machine hearer's unplanned death is said at the next prompt, with its re-arm door (v1 #705).

Each test plants the hearer's leftovers (lock, beat, crash) and reads the UserPromptSubmit hook's answer.
"""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev import _forgefeed_death, forgefeed, forgefeedstatus, reap

_VENV = 'C:/tool/.venvs/abc-20261201T000000Z/Scripts/python.exe'


def _plant(name: str, body: dict[str, object]) -> None:
    path = forgefeedstatus.beat_path().with_name(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body), encoding='utf-8')


def _prompt(capsys: pytest.CaptureFixture[str]) -> str:
    assert forgefeed.main(['inbox'], stdin=io.StringIO(json.dumps({'session_id': ''}))) == 0
    out = capsys.readouterr().out
    return json.loads(out)['hookSpecificOutput']['additionalContext'] if out else ''


def test_a_killed_hearer_is_said_at_the_next_prompt_with_its_re_arm(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Killed (reaper, signal): its lock still names a pid that no longer runs."""
    monkeypatch.setattr(forgefeedstatus, 'still_the_same_process', lambda _pid, _created: False)
    _plant('lock.json', {'pid': 4242, 'created': 1.0, 'at': time.time() - 900})
    _plant('beat.json', {'pid': 4242, 'at': time.time() - 600})
    said = _prompt(capsys)
    assert said.startswith(f'{_forgefeed_death.WALL}: the hearer (pid 4242) was killed')
    assert '; re-arm: ' in said
    assert said.endswith('-m dev_lab.dev.forgefeed start')


def test_a_raised_hearer_is_said_and_an_old_crash_or_a_clean_end_is_not(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    now = time.time()
    assert _prompt(capsys) == '', 'PLANTED CONTROL: never started, nothing to say'
    _plant('crash.json', {'at': now - 60, 'error': 'OSError: boom'})
    _plant('beat.json', {'pid': 1, 'at': now - 120})
    assert 'HEARER-DIED: the hearer raised OSError: boom' in _prompt(capsys)
    _plant('beat.json', {'pid': 1, 'at': now - 10})
    assert _prompt(capsys) == '', 'a crash before the last beat is an old one; a yield after it left no trace'
    monkeypatch.setattr(forgefeedstatus, 'still_the_same_process', lambda _pid, _created: True)
    _plant('lock.json', {'pid': 7, 'created': 1.0, 'at': now})
    _plant('crash.json', {'at': now, 'error': 'OSError: boom'})
    assert _forgefeed_death.death() is None, 'PLANTED CONTROL: a running hearer is no death'


def test_the_reaper_spares_the_hearer_its_lock_names_and_reaps_a_stray_one(tmp_path: Path) -> None:
    """v1 #705 c170248: ``forgefeed run`` (parent gone by design) was reaped as a 600 s family-module orphan.

    The hearer's own lock (pid and creation stamp) marks the one launched on purpose; a ``forgefeed run`` no lock
    names -- a stray second hearer -- is a true orphan and is still reaped.
    """
    hearer = Process(60, 999, _VENV, f'{_VENV} -m dev_lab.dev.forgefeed run', 7 * 3600.0, '')
    real = Process(62, 60, 'C:/py/python.exe', 'C:/py/python.exe -m dev_lab.dev.forgefeed run', 7 * 3600.0, '')
    now = time.time()
    assert reap.find([hearer, real], me=1, transcripts=tmp_path, now=now, kept=[62]) == []
    assert [hit.process.pid for hit in reap.find([hearer, real], me=1, transcripts=tmp_path, now=now)] == [60], (
        'PLANTED CONTROL: a hearer no lock names is an orphan like any other'
    )


def test_the_hearer_lock_names_the_live_hearer_only(monkeypatch: pytest.MonkeyPatch) -> None:
    _plant('lock.json', {'pid': 4242, 'created': 1.0, 'at': time.time()})
    monkeypatch.setattr(forgefeedstatus, 'still_the_same_process', lambda _pid, _created: True)
    assert reap.long_lived() == {4242}
    monkeypatch.setattr(forgefeedstatus, 'still_the_same_process', lambda _pid, _created: False)
    assert reap.long_lived() == set(), 'a recycled pid marks nothing'

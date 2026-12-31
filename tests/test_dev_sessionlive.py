"""A session is there while its process runs; a subscription left behind is no presence (2026-12-31: 25 told, 8 ran)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from lab_commons import home

from dev_lab.dev import _forgefeed_mail, native_session, sessionfeed, sessionlive
from dev_lab.supervise.reading import psutil_module

HERE, GONE, REUSED, CODEX = (f'00000000-0000-4000-8000-00000000000{n}' for n in range(1, 5))


def _record(where: Path, session: str, pid: int, started: float) -> None:
    path = where / 'sessions' / f'{session}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'pid': pid, 'sessionId': session, 'startedAt': started * 1000}), encoding='utf-8')


@pytest.fixture
def harness(tmp_path: Path) -> Path:
    started = psutil_module().Process(os.getpid()).create_time()
    _record(tmp_path, HERE, os.getpid(), started + 5)
    _record(tmp_path, GONE, 99999999, started)
    _record(tmp_path, REUSED, os.getpid(), started - 86400)
    (tmp_path / 'sessions' / 'half.json').write_text('{"pid": 1', encoding='utf-8')
    return tmp_path


def test_a_session_lives_while_the_process_its_harness_records_runs(harness: Path) -> None:
    """PLANTED CONTROL: a dead pid, and a live pid that is another program by its start, are no session."""
    assert sessionlive.recorded([harness]) == {HERE}
    assert sessionlive.live([HERE, GONE, REUSED], homes=[harness]) == {HERE}


def test_a_session_without_a_process_record_lives_while_it_reads(harness: Path) -> None:
    read = home.home() / native_session.SESSIONS / f'{CODEX}.inbox.read'
    read.parent.mkdir(parents=True, exist_ok=True)
    read.write_text('1', encoding='utf-8')
    assert sessionlive.live([CODEX], homes=[harness]) == {CODEX}
    later = time.time() + sessionlive.READS_S + 60
    assert sessionlive.live([CODEX], homes=[harness], now=later) == set()


def test_only_living_sessions_are_told_to_the_mail_server(harness: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for session in (HERE, GONE):
        sessionfeed.subscribe(session, seats=['WSx-toolchain'])
    monkeypatch.setattr(sessionlive, '_homes', lambda: [harness])
    monkeypatch.setattr(_forgefeed_mail, 'ledger_seats', dict)
    assert _forgefeed_mail._held() == {HERE: {'WSx-toolchain'}}

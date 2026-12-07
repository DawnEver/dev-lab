"""ASKS REACH THE USER BY HOOK (PROPOSED): an integrator session hears every due question and cannot stop over one.

conftest gives each test its own machine home, so the ledger planted here is never the machine's.
"""

from __future__ import annotations

import contextlib
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import agent_wiring, asksurface, taskasks, taskjournal

_NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x', 'CLAUDE_CODE_SESSION_ID': 's'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    root = plant_ledger()
    open_task(root, 'toolchain')
    open_task(root, 'docs')
    return root


def _ask(slug: str, at: datetime) -> None:
    taskasks.ask(slug, 'Keep the old flag?', options=('keep it', 'drop it'), recommend='a', now=at)


def _row(verb: str, *, integrator: bool = True, now: datetime = _NOW) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = asksurface.main([verb], stdin=io.StringIO('{}'), now=now, integrator=lambda: integrator)
    assert code == 0
    return out.getvalue()


def test_a_question_is_due_past_half_an_hour_unpresented_or_four_hours_presented(ledger: Path) -> None:
    _ask('toolchain', _NOW - timedelta(minutes=31))
    _ask('docs', _NOW - timedelta(minutes=29))
    assert [f'{s}:Q{a.n}' for s, a in asksurface.due(ledger, now=_NOW)] == ['toolchain:Q1']
    taskasks.present(ledger, now=_NOW)
    assert not asksurface.due(ledger, now=_NOW + timedelta(hours=3, minutes=59)), 'a presented question waits 4 h'
    later = asksurface.due(ledger, now=_NOW + timedelta(hours=4))
    assert [f'{s}:Q{a.n}' for s, a in later] == ['toolchain:Q1', 'docs:Q1'], 'oldest first'


def test_present_re_presents_a_question_still_unruled_after_four_hours(ledger: Path) -> None:
    _ask('toolchain', _NOW - timedelta(hours=1))
    taskasks.present(ledger, now=_NOW)
    assert 'no asked question' in taskasks.present(ledger, now=_NOW + timedelta(hours=1))
    again = _NOW + timedelta(hours=4)
    assert '1. toolchain:Q1' in taskasks.present(ledger, now=again)
    found = taskjournal.record(ledger / 'toolchain')
    assert found is not None
    (only,) = found.journal.asks
    assert (only.state, only.presented_at) == ('presented', again), 'the re-presenting is stamped'
    assert not asksurface.due(ledger, now=again)


@pytest.mark.usefixtures('ledger')
def test_the_prompt_row_injects_the_due_batch_for_the_integrator_only() -> None:
    assert _row('prompt') == '', 'nothing due, nothing said'
    _ask('toolchain', _NOW - timedelta(hours=1))
    said = json.loads(_row('prompt'))['hookSpecificOutput']
    assert said['hookEventName'] == 'UserPromptSubmit'
    assert 'toolchain:Q1' in said['additionalContext']
    assert 'Keep the old flag?' in said['additionalContext']
    assert asksurface.DOOR in said['additionalContext']
    assert _row('prompt', integrator=False) == '', 'a seat never hears it'


def test_the_stop_row_holds_the_integrator_until_present_has_run(ledger: Path) -> None:
    assert _row('stop') == ''
    _ask('toolchain', _NOW - timedelta(hours=1))
    held = json.loads(_row('stop'))
    assert held['decision'] == 'block'
    assert asksurface.DOOR in held['reason']
    assert 'toolchain:Q1' in held['reason']
    assert json.loads(_row('stop'))['decision'] == 'block', 'held on every stop, not once per turn'
    assert _row('stop', integrator=False) == ''
    taskasks.present(ledger, now=_NOW)
    assert _row('stop') == '', 'present releases it'


@pytest.mark.usefixtures('ledger')
def test_the_role_is_never_proved_while_nothing_is_due() -> None:
    def never() -> bool:
        raise AssertionError

    _ask('toolchain', _NOW)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert asksurface.main(['stop'], stdin=io.StringIO('{}'), now=_NOW, integrator=never) == 0
    assert out.getvalue() == ''


def test_no_ledger_is_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    def gone() -> Path:
        raise LookupError

    monkeypatch.setattr(asksurface, 'ledger', gone)
    assert _row('stop') == ''


def test_the_rows_are_wired_inline_on_prompt_and_stop() -> None:
    rows = {(w.events, w.argv, w.may_block) for w in agent_wiring.WIRING if w.module == 'dev_lab.dev.asksurface'}
    assert rows == {(('UserPromptSubmit',), ('prompt',), False), (('Stop',), ('stop',), True)}

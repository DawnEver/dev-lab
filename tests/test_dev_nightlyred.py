"""D178: a full run's red row opens a FIX loudly -- macOS read red every night from 12-01 and nobody heard it."""

from __future__ import annotations

import json

import pytest
from _forge_state import StateForge

from dev_lab.dev import nightlyred
from dev_lab.dev.forgealarm import NIGHTLY, Alarm
from dev_lab.dev.forgestatus import status_post

SHA = 'c' * 40
MATRIX = {
    'include': [
        {'part': 'base', 'runs-on': 'ubuntu-latest'},
        {'part': 'base@macos', 'runs-on': 'macos-latest', 'shard': '1/2'},
        {'part': 'base@macos', 'runs-on': 'macos-latest', 'shard': '2/2'},
        {'part': 'base@windows', 'runs-on': 'windows-latest'},
    ]
}


@pytest.fixture
def sounded(monkeypatch) -> list[Alarm]:
    heard: list[Alarm] = []
    monkeypatch.setattr(nightlyred, 'sound', lambda alarm, **_kwargs: heard.append(alarm) or ())
    return heard


def _post(forge: StateForge, **states: str) -> None:
    for row, state in states.items():
        status_post(forge, SHA, context=f'tests/{row}', state=state, description=f'{state} x')


def test_each_red_row_opens_one_defect_fix_and_sounds_an_alarm_and_a_green_row_opens_none(sounded) -> None:
    forge = StateForge()
    _post(forge, base='success', **{'base@macos': 'failure', 'base@windows': 'pending'})
    red = nightlyred.raise_reds(forge, SHA, MATRIX, url='https://run/1')
    assert red == ['tests/base@macos', 'tests/base@windows'], 'absent (pending) is not green: a missing leg is red'
    for context in red:
        (number,) = forge.titled(nightlyred.title(context))
        assert (number, 'kind:defect') in forge.labeled
        assert 'https://run/1' in forge.issues_by_number[number]['body']
    assert not forge.titled(nightlyred.title('tests/base')), 'PLANTED CONTROL: a green row opens nothing'
    assert [(alarm.kind, alarm.about) for alarm in sounded] == [
        (NIGHTLY, 'tests/base@macos'),
        (NIGHTLY, 'tests/base@windows'),
    ]


def test_a_row_still_red_comments_on_its_open_fix_never_a_second_issue(sounded) -> None:
    forge = StateForge()
    _post(forge, base='success', **{'base@macos': 'failure', 'base@windows': 'success'})
    nightlyred.raise_reds(forge, SHA, MATRIX, url='u1')
    nightlyred.raise_reds(forge, SHA, MATRIX, url='u2')
    (number,) = forge.titled(nightlyred.title('tests/base@macos'))
    assert ['u2' in comment['body'] for comment in forge.comments[number]] == [True]
    assert len(sounded) == 2, 'every night it stays red, the alarm sounds again'


@pytest.mark.usefixtures('sounded')
def test_a_fix_whose_row_is_green_again_is_commented_and_closed() -> None:
    forge = StateForge()
    _post(forge, base='success', **{'base@macos': 'failure', 'base@windows': 'success'})
    nightlyred.raise_reds(forge, SHA, MATRIX, url='u1')
    (number,) = forge.titled(nightlyred.title('tests/base@macos'))
    _post(forge, **{'base@macos': 'success'})
    assert nightlyred.raise_reds(forge, SHA, MATRIX, url='u3') == []
    assert forge.titled(nightlyred.title('tests/base@macos'), state='closed') == [number]
    assert 'green again' in forge.comments[number][-1]['body']


@pytest.mark.usefixtures('sounded')
def test_the_command_fails_on_any_red_so_the_nightly_run_reads_red(monkeypatch) -> None:
    forge = StateForge()
    _post(forge, base='success', **{'base@macos': 'error', 'base@windows': 'success'})
    monkeypatch.setattr(nightlyred, 'client_for', lambda _root: forge)
    assert nightlyred.main([SHA, '--matrix', json.dumps(MATRIX)]) == 1
    _post(forge, **{'base@macos': 'success'})
    assert nightlyred.main([SHA, '--matrix', json.dumps(MATRIX)]) == 0, 'PLANTED CONTROL: all green exits 0'

"""SLEEP-POLL: a sleep loop over the forge is refused through the REAL engine, naming ``forgefeed await`` as its door.

D285 (b), D319 (3): sessions polled the forge with ``sleep`` loops; one machine hearer already reads every repository
once per tick and queues each changed thread for the sessions listening to it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from lab_commons.quantity import parse

from dev_lab.dev import agenthooks, disclosure
from dev_lab.dev._deny_background_row import SLEEP_POLL
from dev_lab.dev.hook_adoption import HookAdoption, render
from dev_lab.dev.hooks import DENY_RULES, rules_by_id


@pytest.fixture(scope='module')
def rules(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The registry rendered exactly as a repo ships it."""
    path = tmp_path_factory.mktemp('rules') / 'deny-rules.json'
    path.write_text(render(HookAdoption(app_name='suite', remedies={})), encoding='utf-8')
    return path


@pytest.mark.parametrize(
    'command',
    [
        'sleep 60; python -m dev_lab.dev.forge pr view 9',
        'while true; do python -m dev_lab.dev.forge issue view 7; sleep 30; done',
        'until gh pr view 9 --json state | grep MERGED; do sleep 30; done',
        'sleep 120 && curl -s https://forge.example/api/v1/repos/o/r/issues/7/comments',
    ],
)
def test_sleep_loop_over_forge_refused(rules: Path, command: str) -> None:
    """REFUSAL-NAMES-THE-REMEDY: the refusal names the rule and the ``forgefeed await`` door."""
    reason = agenthooks.decide(command, rules)
    assert reason is not None, f'not refused: {command!r}'
    assert 'SLEEP-POLL' in reason
    assert 'dev_lab.dev.forgefeed await' in reason


@pytest.mark.parametrize(
    'command',
    [
        'timeout 30m python -m dev_lab.dev.forgefeed await --session s1 --timeout "25 min"',
        'python -m dev_lab.dev.forge issue view 7',
        'sleep 5',
    ],
)
def test_the_door_a_single_read_and_a_bare_sleep_pass(rules: Path, command: str) -> None:
    """PLANTED CONTROL: the door itself, one forge read and a sleep over nothing are not the polling shape."""
    reason = agenthooks.decide(command, rules)
    assert reason is None or 'SLEEP-POLL' not in reason, command


def test_the_refusal_is_progressive() -> None:
    """INJECTED-TEXT-IS-PROGRESSIVE: the row's detail lives in the refusals page, under its id."""
    rule = rules_by_id(DENY_RULES)['SLEEP-POLL']
    root = Path(__file__).resolve().parents[1]
    assert 'sleep-poll' in disclosure.anchors((root / disclosure.REFUSALS_DOC).read_text(encoding='utf-8'))
    assert rule.needs is None


def test_the_remedy_spells_a_timeout_await_itself_accepts() -> None:
    """Measured 2026-12-02: the remedy said ``--timeout 25m``, which await refused as a length (25 meters)."""
    remedy = str(SLEEP_POLL['remedy'])
    spelled = re.search(r'--timeout ("[^"]+"|\S+)', remedy)
    assert spelled is not None, remedy
    assert parse('--timeout', spelled[1].strip('"'), 'duration', positive=True) == 25 * 60

"""A CODE THAT NEVER CAME REFUSES BY ITS OWN DOOR: ``sshhold open --plan`` never crashes on a host's thread.

Incident: a host's opener waited on ``--code-from`` and no code arrived, so it raised :class:`ConsentRefused`
inside its thread; the thread died without a line and the plan open crashed with ``KeyError <dest>``. Every
host's outcome is now collected, and the open refuses with the refusal's own message and door.
PLANTED CONTROL: an opener that succeeds yields its line.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from dev_lab.dev import sshholdplan
from dev_lab.dev.sshholdwire import HoldRefused
from dev_lab.ops.consent.credential import ConsentRefused

DEST = 'ops@fake.example'
NEVER = 'no code reached x within 600 s, so none was spent; door: run the same sshhold command again'


def _plan(tmp_path: Path) -> Path:
    plan = tmp_path / 'plan.json'
    grant = {'host': DEST, 'action': 'ops.config', 'subject': 'a' * 64}
    plan.write_text(json.dumps({'hosts': [DEST], 'grants': [grant]}), encoding='utf-8')
    return plan


def _open(plan: Path, opener: Callable[..., str]) -> tuple[bool, list[str]]:
    return sshholdplan.open_planned(
        1, '123456', plan, 'abc', grant=lambda *_a: [], routes=lambda _d: (), opener=opener, held=lambda _d: False
    )


def test_a_code_that_never_came_refuses_with_its_own_message_and_door(tmp_path: Path) -> None:
    def opener(*_a: object, **_k: object) -> str:
        raise ConsentRefused(NEVER)

    with pytest.raises(HoldRefused) as refused:
        _open(_plan(tmp_path), opener)
    assert NEVER in str(refused.value)
    assert DEST in str(refused.value)


def test_planted_control_an_opened_host_yields_its_line(tmp_path: Path) -> None:
    done, lines = _open(_plan(tmp_path), lambda dest, *_a, **_k: f'{dest}: open')
    assert done
    assert lines[0] == f'{DEST}: open'

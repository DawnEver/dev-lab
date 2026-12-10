"""A failed family row names its door even when it crashed before its own refusal (toolchain B42).

MEASURED 2026-12-09: merge-audit crashed (``Traceback (most recent call last):``) and its wall was recorded naming no
door: the row declares no ``remedy`` and the runner knew no door for it. Every merge row now names its form.
"""

from __future__ import annotations

import pytest

from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.githooks._rowdoor import door_lines, known_door
from dev_lab.dev.githooks.table import Hook
from dev_lab.dev.mergeaudit import TRAILER

_CRASH = 'Traceback (most recent call last):\n  File "x.py", line 1\nRuntimeError: boom\n'


@pytest.mark.parametrize(
    ('module', 'named'),
    [('dev_lab.dev.mergeaudit', f'{TRAILER}: <KIND> <test> -- <reason>'), ('dev_lab.dev.mergeresolution', '<class>')],
)
def test_a_crashed_merge_row_names_its_door(module: str, named: str) -> None:
    hook = Hook(stage='commit-msg', id=module.rsplit('.', 1)[1], run=('python', '-m', module))
    assert named in known_door(hook, ()), 'the runner appends a door only when it knows one'
    assert names_its_door(_CRASH + door_lines('commit-msg', hook))


def test_a_row_the_family_knows_no_door_for_gets_none_invented() -> None:
    """PLANTED CONTROL: a consumer's own row with no remedy gets no door from the family."""
    assert known_door(Hook(stage='commit-msg', id='own', run=('python', '-m', 'acme.own')), ()) == ''

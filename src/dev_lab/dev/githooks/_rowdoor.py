"""A failed hook row's door line: the row's declared remedy, else the family tool's own door (#842, #1240)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.githooks.table import Hook


def known_door(hook: Hook, paths: Sequence[str]) -> str:
    """The door of a family tool row that declares none (ruff, commitmsg, the merge rows), else ``''`` (#1240)."""
    tool = hook.run[2:] if hook.run[:2] == ('python', '-m') else hook.run
    python, named = Path(sys.executable).as_posix(), ' '.join(paths) or '<paths>'
    if tool[:2] == ('ruff', 'check'):
        return (
            f'{python} -m ruff check --fix {named}; findings ruff prints without [*] are not auto-fixable -- fix '
            f'those by hand at the named line; then git add {named} and commit again'
        )
    if tool[:2] == ('ruff', 'format'):
        return f'{python} -m ruff format {named}, then git add {named} and commit again'
    if tool[:1] == ('dev_lab.dev.commitmsg',):  # any failure of it, a crash included, still names the form
        from dev_lab.dev.commitmsg import EXPECTED  # noqa: PLC0415 -- read only when that row failed

        return f'reword the message: {EXPECTED} (git commit --amend for the last commit, else commit again)'
    if tool[:1] == ('dev_lab.dev.mergeaudit',):  # B42: a crash before its own Remedy line still names the form
        from dev_lab.dev.mergeaudit import TRAILER  # noqa: PLC0415 -- read only when that row failed

        return (
            f'restore what the resolution dropped, or name each deviation as `{TRAILER}: <KIND> <test> -- <reason>` '
            'in the message, then commit again; a crash above that recurs names what the audit could not read'
        )
    if tool[:1] == ('dev_lab.dev.mergeresolution',):
        return (
            'declare each conflicted file in MERGE_MSG (git rev-parse --git-path MERGE_MSG) as '
            '`<path>: <class> -- <why>`, then git commit --no-edit'
        )
    return ''


def door_lines(stage: str, hook: Hook, paths: Sequence[str] = ()) -> str:
    """A failed row's door: ``<RULE>: <stage> row <id> failed`` and ``Door: <remedy> [paths]`` (#842).

    A family tool row declaring no ``remedy`` (a consumer's ruff row) names the tool's own door
    (:func:`known_door`, #1240); a row with neither prints none, and its wall is recorded doorless.
    """
    door = ' '.join([hook.remedy, *paths]) if hook.remedy else known_door(hook, paths)
    return f'{hook.wall_rule()}: {stage} row {hook.id} failed on the findings above\n  Door: {door}'

"""THE NIGHTLY SELECTION: once a night the tests a repository keeps out of every round run on integration's tip.

A consumer ruling (2026-12-31) takes each test over fifteen minutes out of the rounds a merge waits for. They still run
once a night, or nothing would ever run them. The repository declares which::

    [tool.dev_lab.nightly]                    # PROPOSED
    at = "22:00 UTC"                          # when the night begins
    tests = ["tests/cases/test_cases.py"]     # the files the selection is made from
    mark = "runs_nightly"                     # the ONE pytest marker it selects by

The elected poller (:func:`dev_lab.dev.forgeservesteps.repo_wide`) asks for it as an ordinary test request, context
``request/tests:nightly`` on the tip (:mod:`dev_lab.dev.forgerequest`): claimed by whichever cluster account is free,
its verdict a status of its own that no merge reads. The record is the forge's alone: the night is asked for when no
commit of the branch carries an ask of tonight that a host took or that still stands on the tip. An ask nobody took
before the tip moved on is asked again there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev._forgeschedule_requests import requests_on
from dev_lab.dev.checkout import git_out
from dev_lab.dev.fetchedrefs import commit_times
from dev_lab.dev.forgealarm import NIGHTLY, Alarm
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerequest import TESTS, request_context
from dev_lab.dev.forgerequestline import request_line
from dev_lab.dev.forgestatus import status_history, status_post
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.platformparts import declared_tables

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client

__all__ = ['CONTEXT', 'TABLE', 'Night', 'night_of', 'serve_step', 'step']

TABLE: Final = 'nightly'
#: The one context the night is asked, claimed and settled in.
CONTEXT: Final = request_context(TESTS, TABLE)
_KEYS: Final = frozenset({'at', 'tests', 'mark'})
_AT: Final = re.compile(r'([01][0-9]|2[0-3]):([0-5][0-9]) UTC')
#: How many commits below the tip are read for tonight's ask: a branch moves far less often in one day.
_DEPTH: Final = 40


@dataclass(frozen=True)
class Night:
    """A repository's nightly selection: when it begins (hour, minute, UTC), its files and its marker."""

    hour: int
    minute: int
    tests: tuple[str, ...]
    mark: str

    def begun(self, now: datetime) -> datetime:
        """When the latest night began."""
        today = now.astimezone(UTC).replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)
        return today if today <= now else today - timedelta(days=1)


def night_of(table: Mapping[str, Any] | None) -> Night | None:
    """The :class:`Night` a ``[tool.dev_lab.nightly]`` *table* declares; ``None`` without one."""
    if not table:
        return None
    at, tests, mark = (table.get(key) for key in ('at', 'tests', 'mark'))
    clock = _AT.fullmatch(at) if isinstance(at, str) else None
    files = tuple(str(one) for one in cast('list[object]', tests) if one) if isinstance(tests, list) else ()
    if set(table) - _KEYS or clock is None or not files or not isinstance(mark, str) or not mark.isidentifier():
        msg = (
            f'[tool.dev_lab.{TABLE}] = {dict(table)!r}: declare at = "HH:MM UTC", tests = ["<test file>", ...] and '
            'mark = "<one pytest marker>", nothing else'
        )
        raise ValueError(msg)
    return Night(int(clock[1]), int(clock[2]), files, mark)


def step(
    root: Path,
    client: Client,
    night: Night,
    integration: str,
    repo: str,
    *,
    now: datetime,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
    history: Callable[[Client, str], Sequence[CommitStatus]] = status_history,
) -> None:
    """Ask for tonight's selection on *integration*'s tip unless it was; a red night is one alarm naming its verdict."""
    said = git_out(root, 'rev-list', '--first-parent', '-n', str(_DEPTH), f'origin/{integration}')
    if not (line := (said or '').split()):
        return
    begun, times = night.begun(now), commit_times(root, line)
    for sha in line:
        for one in requests_on(history(client, sha)):
            asked = one.asking.created
            if one.context != CONTEXT or asked is None or asked < begun:
                continue
            if one.latest.state in {'failure', 'error'}:
                alarm(Alarm(NIGHTLY, repo, f'the nightly selection is red at {sha[:12]}', one.latest.description))
            if sha == line[0] or not one.unclaimed:
                return
        if (made := times.get(sha)) is not None and made < begun:
            break  # the tip the night began on: nothing below it was asked tonight
    text = request_line(client.whoami(), night.tests, mark=night.mark)
    status_post(client, line[0], context=CONTEXT, state='pending', description=text)
    say(f'[serve] nightly: asked {CONTEXT} at {line[0][:12]}')


def serve_step(
    root: Path,
    client: Client,
    repo: str,
    *,
    now: datetime,
    say: Callable[[str], None],
    alarm: Callable[[Alarm], object],
) -> None:
    """:func:`step` for the night the served checkout declares: what keeps it from asking is said, the sweep goes on."""
    try:
        if (root / 'pyproject.toml').is_file() and (night := night_of(declared_tables(root, name=TABLE))) is not None:
            step(root, client, night, load_policy(root).integration, repo, now=now, say=say, alarm=alarm)
    except (ForgeCallFailed, OSError, ValueError) as failed:
        say(f'[serve] the nightly selection was not asked: {failed}')


# ORIGINAL: 2026-12-31, the tests a consumer took out of its rounds still run once a night
__provenance__ = ('original',)

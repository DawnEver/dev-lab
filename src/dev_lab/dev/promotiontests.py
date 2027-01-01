"""THE TESTS ONLY A PROMOTION ASKS FOR: slow ones no round holds, run on the commit the trunk is to move to.

A consumer ruling (2026-12-31) keeps each case over fifteen minutes out of every round: it runs before a promotion of
the trunk and when it is named. The repository declares which::

    [tool.dev_lab.promotion]                  # PROPOSED
    tests = ["tests/cases/test_cases.py"]     # the files the selection is made from
    mark = "before_promotion"                 # the ONE pytest marker it selects by

``integrate promote`` (:mod:`dev_lab.dev.integrate`) asks for it once everything else admits the commit, as an ordinary
test request in the context ``request/tests:promotion`` (:mod:`dev_lab.dev.forgerequest`): whichever cluster account is
free runs it, no round and no merge reads it. The promotion then needs it GREEN; the user's emergency door, which
waives a red, needs an ANSWER, red or green: a selection nobody ran is no waived failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev._forgeschedule_requests import requests_on
from dev_lab.dev.forgepublish import served_number
from dev_lab.dev.forgerequest import TESTS, request_context
from dev_lab.dev.forgerequestline import request_line
from dev_lab.dev.forgestatus import status_history, status_post
from dev_lab.dev.platformparts import declared_tables

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client

__all__ = ['CONTEXT', 'TABLE', 'Selection', 'held', 'selection_of']

TABLE: Final = 'promotion'
#: The one context the selection is asked, claimed and settled in.
CONTEXT: Final = request_context(TESTS, TABLE)
_GREEN: Final = 'success'
_RED: Final = 'failure'


@dataclass(frozen=True)
class Selection:
    """What a promotion runs beside the parts: test files, and the marker that selects among their tests."""

    tests: tuple[str, ...]
    mark: str


def selection_of(table: Mapping[str, Any]) -> Selection | None:
    """The :class:`Selection` a ``[tool.dev_lab.promotion]`` *table* declares; ``None`` for an empty one."""
    if not table:
        return None
    tests, mark = table.get('tests'), table.get('mark')
    files = tuple(str(one) for one in cast('list[object]', tests) if one) if isinstance(tests, list) else ()
    if set(table) - {'tests', 'mark'} or not files or not isinstance(mark, str) or not mark.isidentifier():
        msg = (
            f'[tool.dev_lab.{TABLE}] = {dict(table)!r}: declare tests = ["<test file>", ...] and '
            'mark = "<one pytest marker>", nothing else'
        )
        raise ValueError(msg)
    return Selection(files, mark)


def held(
    root: Path,
    client: Client | Callable[[Path], Client],
    sha: str,
    *,
    answered: bool = False,
    ask: bool = False,
    history: Callable[[Client, str], Sequence[CommitStatus]] = status_history,
    served: Callable[[Path, Client, str], int | None] = served_number,
) -> str:
    """Why *sha* may not be promoted for its declared selection; ``''`` when nothing is declared or it stands.

    It stands green, or with *answered* once it has any answer. With *ask* one nobody asked for is asked for here. The
    forge is read only for a declared selection: *client* may be what opens it on *root*.
    """
    if (wanted := selection_of(declared_tables(root, sha, TABLE))) is None:
        return ''
    if callable(client):
        client = client(root)
    found = next((one for one in requests_on(history(client, sha)) if one.context == CONTEXT), None)
    if found is not None and found.latest.state != 'error':  # released with no answer: asked for again
        return _said(found.latest, answered=answered)
    why = f'no answer to {CONTEXT}: the tests marked {wanted.mark}, which no round holds'
    if not ask:
        return f'{why}; python -m dev_lab.dev.integrate promote {sha} asks for them'
    if served(root, client, sha) is None:
        return f'{why}, and no host reads a request at {sha[:12]}: it heads no served branch; promote the tip'
    line = request_line(client.whoami(), wanted.tests, mark=wanted.mark)
    status_post(client, sha, context=CONTEXT, state='pending', description=line)
    return f'{why}; asked for now: promote again once it has one'


def _said(latest: CommitStatus, *, answered: bool) -> str:
    """What the selection's *latest* post holds a promotion for; ``''`` when it stands (see :func:`held`)."""
    if latest.state == _GREEN or (answered and latest.state == _RED):
        return ''
    if latest.state == _RED:
        return f'{CONTEXT} is red: {latest.description}'
    return f'{CONTEXT} has no answer yet: {latest.description}; promote again once it has'


# ORIGINAL: 2026-12-31, what a consumer took out of its rounds still runs before its trunk moves
__provenance__ = ('original',)

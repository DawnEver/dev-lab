"""v1 #442 extension item 2 -- #13 becomes a generated index: one comment, regenerated from the task issues."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from dev_lab.dev import taskindex
from dev_lab.dev.forgeissue import IssueComment
from dev_lab.dev.forgepulls import Marker
from dev_lab.dev.forgework import Issue

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_lab.dev.forgework import Client

_NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


class _Forge:
    def __init__(self, *issues: Issue) -> None:
        self.issues = issues
        self.upserted: list[tuple[int, Marker, str]] = []
        self.comments: dict[int, list[IssueComment]] = {}

    def issue_list(self, *, state: str = 'open', limit: int = 30, labels: Sequence[str] = ()) -> tuple[Issue, ...]:
        del limit, labels
        return tuple(one for one in self.issues if one.state == state)

    def read(self, client: object, number: int) -> list[IssueComment]:
        del client
        return self.comments.get(number, [])

    def upsert(self, client: object, number: int, *, kind: Marker, text: str) -> tuple[str, None]:
        del client
        self.upserted.append((number, kind, text))
        return 'created', None


def _issue(number: int, *labels: str) -> Issue:
    return Issue(number, f'task {number}', 'open', '', f'u/{number}', 'me', labels)


def test_the_index_is_one_generated_comment_of_seat_task_state_blocker_waiting_and_pending() -> None:
    forge = _Forge(
        _issue(13, 'state:active'),
        _issue(1, 'owner:toolchain', 'state:active'),
        _issue(2, 'owner:g1', 'state:blocked:user decision on litz'),
        _issue(3, 'state:queued'),
        _issue(4),
    )
    stamp = '[box · agent · pr/t/a]'
    forge.comments[1] = [IssueComment(1, 9, 'me', f'{stamp}\n\nclaim pr/t/a until=2026-12-01T12:00:00Z', '')]
    said = taskindex.render_index(
        cast('Client', forge), 13, pending=('v1 O3: which litz model',), now=_NOW, read=forge.read, upsert=forge.upsert
    )
    assert said == 'created'
    ((number, kind, text),) = forge.upserted
    assert (number, kind) == (13, Marker.QUEUE)
    assert 'forge queue --render 13' in text
    assert '| toolchain | #1 task 1 | active |  | toolchain | pr/t/a until 2026-12-01T12:00:00Z |' in text
    assert '| g1 | #2 task 2 | blocked | user decision on litz | user | unclaimed |' in text
    assert '| (none) | #3 task 3 | queued |  | integrator | unclaimed |' in text
    assert '- v1 O3: which litz model' in text
    assert '#4 ' not in text, 'PLANTED CONTROL: an issue with no state label is not a task'
    assert '#13 ' not in text, 'the queue issue is not its own row'


def test_whom_a_task_waits_on() -> None:
    assert taskindex.waiting_on('review', '', 'g1') == 'integrator'
    assert taskindex.waiting_on('active', '', 'g1') == 'g1'
    assert taskindex.waiting_on('blocked', 'train bk', 'g1') == 'train bk'

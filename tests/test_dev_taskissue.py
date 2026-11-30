"""v1 #442 extension item 2 -- one task, one issue: its state and owner seat are labels, and its landing closes it.

#13 carried every assignment, question, ruling and verdict in one thread, and an issue's state was nowhere a person
could set (queued, blocked on a decision) nor did its landing close it. A task issue now carries ``state:<state>`` and
``owner:<seat>``; ``forge task state`` sets the one state label, and ``pr close-landed`` closes the issues a PR names.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, cast

import pytest

from dev_lab.dev import taskissue
from dev_lab.dev.forgework import Comment, Issue, PullRequest
from dev_lab.dev.issuetracked import TRACKED

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_lab.dev.forgework import Client


class _Forge:
    """Issues in memory; :meth:`relabel` stands in for :func:`dev_lab.dev.forgelabels.relabel`."""

    def __init__(self, *issues: Issue) -> None:
        self.issues = {one.number: one for one in issues}
        self.said: list[tuple[int, str]] = []
        self.calls: list[tuple[int, list[str], list[str]]] = []

    def issue_view(self, number: int) -> Issue:
        return self.issues[number]

    def issue_comment(self, number: int, body: str) -> Comment:
        self.said.append((number, body))
        return Comment(len(self.said), body, f'u/{number}')

    def issue_close(self, number: int) -> Issue:
        self.issues[number] = dataclasses.replace(self.issues[number], state='closed')
        return self.issues[number]

    def relabel(self, client: object, number: int, *, add: Iterable[str], remove: Iterable[str]) -> None:
        del client
        adding, removing = list(add), list(remove)
        self.calls.append((number, adding, removing))
        kept = [one for one in self.issues[number].labels if one not in removing]
        self.issues[number] = dataclasses.replace(self.issues[number], labels=(*kept, *adding))


def _issue(number: int, *labels: str, state: str = 'open') -> Issue:
    return Issue(number, f'task {number}', state, '', f'u/{number}', 'me', labels)


def _pr(body: str) -> PullRequest:
    return PullRequest(77, 'feat', 'open', body, 'u/77', 'me', 'pr/t/f', 'integrate/main')


def test_state_replaces_the_one_state_label_and_keeps_the_owner() -> None:
    forge = _Forge(_issue(5, 'owner:toolchain', 'state:queued'))
    client = cast('Client', forge)
    label = taskissue.set_state(client, 5, 'blocked', blocked='user decision on litz', relabel=forge.relabel)
    assert label == 'state:blocked:user decision on litz'
    assert forge.issues[5].labels == ('owner:toolchain', 'state:blocked:user decision on litz')
    assert taskissue.state_of(forge.issues[5].labels) == ('blocked', 'user decision on litz')
    assert taskissue.owner_of(forge.issues[5].labels) == 'toolchain'


def test_an_unchanged_state_writes_nothing() -> None:
    forge = _Forge(_issue(5, 'state:active'))
    taskissue.set_state(cast('Client', forge), 5, 'active', relabel=forge.relabel)
    assert forge.calls == []


@pytest.mark.parametrize(
    ('state', 'blocked', 'said'),
    [
        ('landed', '', 'landed is set only by the landing'),
        ('done', '', "no state 'done'"),
        ('blocked', '', 'blocked names what it waits on'),
        ('active', 'x', 'blocked names what it waits on'),
    ],
)
def test_a_refused_state_names_its_cause_and_door(state: str, blocked: str, said: str) -> None:
    forge = _Forge(_issue(5))
    with pytest.raises(ValueError, match=f'TASK-STATE: {said}.*Door'):
        taskissue.set_state(cast('Client', forge), 5, state, blocked=blocked, relabel=forge.relabel)
    assert forge.calls == []


def test_a_pr_names_its_issues_by_task_line_and_closing_reference() -> None:
    assert taskissue.named_issues(_pr('Task: #12\n\nCloses #9, refs #3\nTask: #12')) == (12, 9)


def test_landing_marks_the_named_task_issue_landed_comments_and_closes_it() -> None:
    forge = _Forge(_issue(12, 'owner:toolchain', 'state:review'), _issue(9), _issue(4, 'state:active', state='closed'))
    pr = _pr('Task: #12\nCloses #9\nTask: #4')
    closed = taskissue.land_named(cast('Client', forge), pr, 'landed: head abc', relabel=forge.relabel)
    assert closed == (12,)
    assert forge.issues[12].state == 'closed'
    assert 'state:landed' in forge.issues[12].labels
    assert 'state:review' not in forge.issues[12].labels
    assert forge.said == [(12, 'landed via #77: landed: head abc')]
    assert forge.issues[9].state == 'open', 'PLANTED CONTROL: an issue with no state label is not a task issue'


def test_a_tracked_task_issue_is_marked_landed_but_stays_open_for_its_verified_close() -> None:
    forge = _Forge(_issue(12, 'state:review', TRACKED), _issue(13, 'state:review'))
    pr = _pr('Task: #12\nTask: #13')
    closed = taskissue.land_named(cast('Client', forge), pr, 'landed: head abc', relabel=forge.relabel)
    assert closed == (13,), 'only the untracked task issue is closed by the landing'
    assert forge.issues[12].state == 'open', 'CLOSE-ON-VERIFIED-ORIGIN: a tracked issue waits for its Verified: line'
    assert 'state:landed' in forge.issues[12].labels
    assert (12, 'landed via #77: landed: head abc') in forge.said
    assert forge.issues[13].state == 'closed'


def test_a_text_reaches_the_user_when_it_starts_with_user_or_decision() -> None:
    assert taskissue.reaches_user('User: pick the litz model')
    assert taskissue.reaches_user('decision on end winding')
    assert not taskissue.reaches_user('train bk to land')

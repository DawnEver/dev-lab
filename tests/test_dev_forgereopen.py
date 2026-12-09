"""``forge issue reopen`` / ``forge pr reopen``: a wrong close comes back with its reason on record."""

from __future__ import annotations

from typing import Any

import pytest

from dev_lab.dev import forgepr


class _Client:
    repo = 'repos/o/r'

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def issue_comment(self, number: int, body: str) -> None:
        self.calls.append(('comment', str(number), body))

    def call(self, method: str, path: str, body: object = None) -> dict[str, Any]:
        self.calls.append((method, path, str(body)))
        return {'number': 7, 'state': 'open', 'title': 't', 'head': {'ref': 'pr/a/b'}, 'base': {'ref': 'main'}}

    def issue_view(self, number: int) -> str:
        self.calls.append(('view', str(number)))
        return f'issue {number}'


def test_an_issue_reopens_after_its_reason_is_posted() -> None:
    client = _Client()
    assert forgepr.reopen(client, 705, 'closed by a wrong fold', pull=False) == 'issue 705'  # type: ignore[arg-type]
    assert client.calls[0] == ('comment', '705', 'reopened: closed by a wrong fold')
    assert client.calls[1] == ('PATCH', 'repos/o/r/issues/705', "{'state': 'open'}")


def test_a_pull_reopens_through_the_pulls_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forgepr, 'pull_of', lambda record: record)
    client = _Client()
    forgepr.reopen(client, 2340, 'a stack base, not a copy', pull=True)  # type: ignore[arg-type]
    assert client.calls[1][:2] == ('PATCH', 'repos/o/r/pulls/2340')


def test_a_reopen_without_a_reason_is_refused_before_any_call() -> None:
    client = _Client()
    with pytest.raises(ValueError, match='a reason is required'):
        forgepr.reopen(client, 1, '  ', pull=False)  # type: ignore[arg-type]
    assert client.calls == []

"""OPEN FIX AT TASK NEXT (D442, PROPOSED): ``task next`` names an open FIX at the task's integration head.

The verdict is read by :func:`dev_lab.dev.landwait.latest_at` (the one reader). Each voice has its planted control: a
later LAND at the same head says nothing, as does a FIX naming an older head or no open PR; an unreadable or
hanging forge says the named could-not-read line, within its bound.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from dev_lab.dev import forgepulls, landwait, openfix
from dev_lab.dev.forgework import Comment, PullRequest

_HEAD = 'abc1234def5678'


def _pull(state: str = 'open') -> PullRequest:
    return PullRequest(number=7, title='t', state=state, body='', url='u', author='a', head='pr/t/integration',
                       base='integrate/main', head_sha=_HEAD + '0' * 26)  # fmt: skip


def _forge(monkeypatch: pytest.MonkeyPatch, *bodies: str, pull: PullRequest | None = None) -> None:
    found = _pull() if pull is None else pull
    monkeypatch.setattr(forgepulls, 'pr_by_head', lambda _c, head, _base: found if head == found.head else None)
    comments = [Comment(id=i, body=b, url=f'https://forge/pr/7#c{i}') for i, b in enumerate(bodies, 1)]
    monkeypatch.setattr(landwait, 'comment_list', lambda _c, _n: comments)


def _line(slug: str = 't', **kw: object) -> str:
    return openfix.task_line(Path(), slug, integration='integrate/main', client=object, **kw)  # type: ignore[arg-type]


def test_a_fix_at_the_head_names_pr_head_and_the_one_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    _forge(monkeypatch, f'FIRST-REVIEW: land {_HEAD}', f'FIRST-REVIEW: fix {_HEAD}')
    assert _line() == f'[open-fix] pr/t/integration: PR #7 judged FIX at {_HEAD[:12]} -- {landwait.FIX_WARNING}'


def test_land_older_head_no_pr_or_closed_say_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED control: the same thread ending on fix at the head speaks."""
    _forge(monkeypatch, f'FIRST-REVIEW: fix {_HEAD}', f'FIRST-REVIEW: land {_HEAD}')
    assert _line() == ''
    _forge(monkeypatch, 'FIRST-REVIEW: fix 9999999')
    assert _line() == ''
    _forge(monkeypatch, f'FIRST-REVIEW: fix {_HEAD}')
    assert _line('other') == ''
    _forge(monkeypatch, f'FIRST-REVIEW: fix {_HEAD}', pull=_pull('closed'))
    assert _line() == ''
    _forge(monkeypatch, f'FIRST-REVIEW: fix {_HEAD}')
    assert _line() != ''


def test_a_failing_or_hanging_forge_fails_open_named_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object) -> None:
        msg = 'down'
        raise RuntimeError(msg)

    monkeypatch.setattr(forgepulls, 'pr_by_head', boom)
    assert _line().startswith('[open-fix] pr/t/integration: could not read the review (RuntimeError: down)')
    gate = threading.Event()
    monkeypatch.setattr(forgepulls, 'pr_by_head', lambda *_a: gate.wait(30))
    start = time.monotonic()
    said = _line(deadline_s=0.2)
    gate.set()
    assert time.monotonic() - start < 5
    assert 'could not read the review' in said
    assert 'timed out' in said

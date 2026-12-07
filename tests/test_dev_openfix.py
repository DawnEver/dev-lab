"""OPEN FIX AT PUSH (D442, PROPOSED): a push or ``task next`` on a head the reviewer judged FIX names it -- warn only.

Each voice has its planted control: the same head after a later ``FIRST-REVIEW: land`` says nothing, as does a head
with no verdict or no open PR; an unreadable or hanging forge says the named could-not-read line, within its bound.
"""

from __future__ import annotations

import threading
import time

from dev_lab.dev import openfix
from dev_lab.dev.forgeland import land_verdict
from dev_lab.dev.forgework import Comment, PullRequest


def _pull(head: str = 'pr/t/integration') -> PullRequest:
    return PullRequest(
        number=7, title='t', state='open', body='', url='u', author='a', head=head, base='integrate/main'
    )


def _c(cid: int, body: str) -> Comment:
    return Comment(id=cid, body=body, url=f'https://forge/pr/7#c{cid}')


def _reader(*comments: Comment, pulls: tuple[PullRequest, ...] = (_pull(),)) -> openfix.Reader:
    return lambda head: next(((p, comments) for p in pulls if p.head == head), None)


def test_the_shared_reader_takes_the_latest_verdict() -> None:
    """PLANTED control: no FIRST-REVIEW line reads as none."""
    assert land_verdict([_c(1, 'hello')]) is None
    found = land_verdict([_c(1, 'FIRST-REVIEW: fix'), _c(2, 'x'), _c(3, 'FIRST-REVIEW: land')])
    assert found is not None
    assert (found[0], found[1].id) == ('land', 3)


def test_a_head_judged_fix_names_head_comment_and_door() -> None:
    said = openfix.line('pr/t/integration', reader=_reader(_c(1, 'FIRST-REVIEW: land'), _c(2, 'FIRST-REVIEW: fix')),
                        new_commits=3)  # fmt: skip
    assert said == (
        '[open-fix] pr/t/integration: PR #7 judged FIX (https://forge/pr/7#c2) -- '
        'address the FIX on pr/t/integration first; this push adds 3 new commits'
    )


def test_land_no_verdict_or_no_pr_say_nothing() -> None:
    """PLANTED control: the same thread ending on fix speaks."""
    landed = _reader(_c(1, 'FIRST-REVIEW: fix'), _c(2, 'FIRST-REVIEW: land'))
    assert openfix.line('pr/t/integration', reader=landed) == ''
    assert openfix.line('pr/t/integration', reader=_reader(_c(1, 'no verdict'))) == ''
    assert openfix.line('pr/other', reader=_reader(_c(1, 'FIRST-REVIEW: fix'))) == ''
    assert openfix.line('pr/t/integration', reader=_reader(_c(1, 'FIRST-REVIEW: fix'))) != ''


def test_without_a_push_the_door_has_no_count() -> None:
    said = openfix.line('pr/t/integration', reader=_reader(_c(2, 'FIRST-REVIEW: fix')))
    assert said.endswith('address the FIX on pr/t/integration first')


def test_a_failing_or_hanging_forge_fails_open_named_and_bounded() -> None:
    def boom(_head: str) -> None:
        msg = 'down'
        raise RuntimeError(msg)

    assert openfix.line('pr/x', reader=boom).startswith('[open-fix] pr/x: could not read the review')
    gate = threading.Event()
    start = time.monotonic()

    def hang(_head: str) -> None:
        gate.wait(30)

    said = openfix.line('pr/x', reader=hang, deadline=0.2)
    gate.set()
    assert time.monotonic() - start < 5
    assert 'could not read the review' in said
    assert 'timed out' in said


def test_the_pre_push_hook_reads_git_lines_and_exits_zero(monkeypatch, capsys) -> None:
    monkeypatch.setattr(openfix, '_count', lambda _root, _ref: 2)
    monkeypatch.setattr(openfix, '_forge_reader', lambda _root: _reader(_c(2, 'FIRST-REVIEW: fix')))
    lines = [f'refs/heads/pr/t/integration {"a" * 40} refs/heads/pr/t/integration {"1" * 40}',
             f'refs/heads/l {"a" * 40} refs/heads/lane/x {"1" * 40}']  # fmt: skip
    assert openfix.run('.', lines) == 0
    err = capsys.readouterr().err
    assert 'this push adds 2 new commits' in err
    assert len(err.strip().splitlines()) == 1

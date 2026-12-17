"""The board rolls over past its comment limit: one successor, the label moved, the old one told and retired.

A retired board stays retired (2026-12-17, a consumer: the predecessor stood closed, NOT locked, 11002 comments): a
post on it is refused naming the live board, every roll re-locks a predecessor left unlocked, a refused lock is a
NOT LOCKED line the session start says, and the session start names the live board.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_lab.dev import _forgecli_args, boardroll, rulingcomment
from dev_lab.dev.forgework import Issue

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forge import Transport
    from dev_lab.dev.forgework import Client


class _Forge:
    """A fake forge: issues by number, comments per issue, the lock and label writes recorded."""

    repo = 'repos/o/r'

    def __init__(self, count: int) -> None:
        self.issues = {705: Issue(705, 'Board', 'open', 'standing header', 'u/705', 'a', ('board',))}
        self.count, self.comments, self.locked = count, {}, []
        self.racer: Issue | None = None
        self.lock_refused = ''

    def issue_list(self, *, state: str = 'open', limit: int = 30, labels: tuple[str, ...] = ()) -> tuple[Issue, ...]:
        del limit
        return tuple(i for i in self.issues.values() if i.state == state and set(labels) <= set(i.labels))

    def issue_create(self, title: str, body: str) -> Issue:
        if self.racer is not None:  # another host created one between our read and our write
            self.issues[self.racer.number] = self.racer
        made = Issue(max(self.issues) + 1, title, 'open', body, 'u', 'a')
        self.issues[made.number] = made
        return made

    def issue_comment(self, number: int, body: str) -> None:
        self.comments.setdefault(number, []).append(body)

    def issue_close(self, number: int) -> None:
        self.issues[number] = replace(self.issues[number], state='closed')

    def issue_view(self, number: int) -> Issue:
        return self.issues[number]

    def call(self, method: str, path: str, payload: Any = None) -> Any:  # noqa: ANN401
        del payload
        if method == 'GET':
            one = self.issues[int(path.rsplit('/', maxsplit=1)[-1])]
            locked = one.number in self.locked
            return {'comments': self.count, 'state': one.state, 'body': one.body, 'is_locked': locked}
        if path.endswith('/lock'):
            if self.lock_refused:
                raise OSError(self.lock_refused)
            self.locked.append(int(path.split('/')[-2]))
        return None


@pytest.fixture(autouse=True)
def _labels(monkeypatch: pytest.MonkeyPatch) -> None:
    def add(forge: _Forge, number: int, name: str) -> None:
        forge.issues[number] = replace(forge.issues[number], labels=(*forge.issues[number].labels, name))

    def remove(forge: _Forge, number: int, name: str) -> None:
        forge.issues[number] = replace(
            forge.issues[number], labels=tuple(x for x in forge.issues[number].labels if x != name)
        )

    monkeypatch.setattr(boardroll, 'add_label', add)
    monkeypatch.setattr(boardroll, 'remove_label', remove)


def test_within_the_limit_nothing_happens() -> None:
    forge = _Forge(1000)
    assert boardroll.roll(forge, apply=True) == ()  # type: ignore[arg-type]
    assert list(forge.issues) == [705]


def test_past_the_limit_the_board_rolls_over() -> None:
    forge = _Forge(1001)
    boardroll.roll(forge, apply=True)  # type: ignore[arg-type]
    new = forge.issues[706]
    assert new.title == 'Board (continued)'
    assert '#705' in new.body
    assert 'standing header' in new.body
    assert boardroll.marker(705) in new.body
    assert new.labels == ('board',)
    assert 'board' not in forge.issues[705].labels
    assert forge.comments[705] == ['This board is full; it is continued at #706.']
    assert forge.locked == [705]


def test_a_dry_run_writes_nothing() -> None:
    forge = _Forge(1001)
    assert 'rolls over with --apply' in boardroll.roll(forge)[0]  # type: ignore[arg-type]
    assert list(forge.issues) == [705]


def test_two_hosts_racing_leave_one_successor() -> None:
    forge = _Forge(1001)
    forge.racer = Issue(706, 'Board (continued)', 'open', boardroll.marker(705), 'u', 'a')
    boardroll.roll(forge, apply=True)  # type: ignore[arg-type]
    assert forge.issues[707].state == 'closed'
    assert forge.issues[706].labels == ('board',)


def test_a_rerun_after_rollover_is_a_no_op() -> None:
    forge = _Forge(1001)
    boardroll.roll(forge, apply=True)  # type: ignore[arg-type]
    forge.count = 0  # the new board's own count
    assert boardroll.roll(forge, apply=True) == ()  # type: ignore[arg-type]
    assert len(forge.issues) == 2


def _retired(*, locked: bool = True) -> _Forge:
    """#705 rolled into #706, which rolled into #707 (the live board); #9 an ordinary closed issue, #8 an open one."""
    forge = _Forge(0)
    forge.issues = {
        8: Issue(8, 'A task', 'open', 'work', 'u/8', 'a'),
        9: Issue(9, 'Done', 'closed', 'done', 'u/9', 'a'),
        705: Issue(705, 'Board', 'closed', 'standing header', 'u/705', 'a'),
        706: Issue(706, 'Board (continued)', 'closed', boardroll.marker(705), 'u/706', 'a'),
        707: Issue(707, 'Board (continued)', 'open', boardroll.marker(706), 'u/707', 'a', ('board',)),
    }
    forge.locked = [705, 706] if locked else []
    return forge


def _client(forge: _Forge) -> Client:
    return cast('Client', forge)


def test_the_predecessors_are_the_chain_the_markers_name() -> None:
    forge = _retired()
    assert boardroll.predecessors(_client(forge), forge.issues[707]) == (706, 705)


def test_a_post_on_a_retired_board_is_refused_naming_the_live_board() -> None:
    """v1 2026-12-17: the closed predecessor took 494 comments in a day; the board lives at the label, not a number."""
    forge = _retired()
    for number in (705, 706):
        said = boardroll.post_refusal(_client(forge), number)
        assert said is not None
        assert said.startswith(f'{boardroll.RETIRED}: #{number} is a retired board; the board continues at #707')
        assert 'Door: forge issue comment 707 --body' in said
    for number in (707, 9, 8):
        assert boardroll.post_refusal(_client(forge), number) is None, f'PLANTED CONTROL: #{number} posts as today'
    forge.issues[707] = replace(forge.issues[707], labels=())
    assert boardroll.post_refusal(_client(forge), 706) is None, 'no board label: nothing to name, so it admits'


def test_the_forge_comment_and_reopen_doors_ask_the_board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    forge = _retired()
    monkeypatch.setattr(_forgecli_args, 'client_for', lambda *_a, **_kw: forge)
    monkeypatch.setattr(rulingcomment, 'door_refusal', lambda *_a, **_kw: None)
    monkeypatch.setattr(_forgecli_args.queuecomment, 'comment_refusal', lambda _root, _n: None)
    monkeypatch.setattr(_forgecli_args.privatemarkers, 'repo_is_private', lambda *_a, **_kw: (True, ''))
    no_forge = cast('Transport', None)
    for verb, extra in (('comment', {'body': 'hello', 'body_file': None}), ('reopen', {'reason': 'back'})):
        args = argparse.Namespace(noun='issue', verb=verb, number=706, repo='', **extra)
        said = _forgecli_args.refused(argparse.ArgumentParser(), args, tmp_path, None, no_forge)
        assert said is not None, verb
        assert said.startswith(boardroll.RETIRED), said
        args.number = 9
        assert _forgecli_args.refused(argparse.ArgumentParser(), args, tmp_path, None, no_forge) is None, 'CONTROL'


def test_every_roll_relocks_a_predecessor_left_unlocked_once() -> None:
    forge = _retired(locked=False)
    forge.issues[706] = replace(forge.issues[706], state='open')
    assert boardroll.roll(_client(forge), apply=True) == ('closed   #706', 'locked   #706', 'locked   #705')
    assert forge.issues[706].state == 'closed'
    assert sorted(forge.locked) == [705, 706]
    assert boardroll.roll(_client(forge), apply=True) == (), 'idempotent: a retired board is left as it stands'


def test_a_dry_run_says_the_unlocked_predecessor_and_writes_nothing() -> None:
    forge = _retired(locked=False)
    said = boardroll.roll(_client(forge))
    assert said == (
        '#706 is a retired board not locked; locks with --apply',
        '#705 is a retired board not locked; locks with --apply',
    )
    assert forge.locked == []


def test_a_refused_lock_is_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    """The lock error once became a "not locked" line nobody read: now a NOT LOCKED line, exit 1, said at start."""
    forge = _retired(locked=False)
    forge.lock_refused = 'HTTP 404 on PUT .../issues/706/lock'
    said = boardroll.roll(_client(forge), apply=True)
    assert said == (
        f'{boardroll.NOT_LOCKED} #706: HTTP 404 on PUT .../issues/706/lock',
        f'{boardroll.NOT_LOCKED} #705: HTTP 404 on PUT .../issues/706/lock',
    )
    monkeypatch.setattr('dev_lab.dev.forgeclient.client_for', lambda _root: forge)
    assert boardroll.main(['--apply']) == 1
    forge.lock_refused = ''
    assert boardroll.main(['--apply']) == 0, 'CONTROL: once the lock holds the door is green'


def test_the_tick_remembers_the_live_board_for_the_session_start(tmp_path: Path) -> None:
    forge = _retired()
    assert boardroll.tick(tmp_path, lambda _root: _client(forge)) == ()
    said = boardroll.banner(tmp_path)
    assert said is not None
    assert said.startswith('[board] the board is #707')
    assert 'forge issue comment 707 --body' in said
    forge.issues[707] = replace(forge.issues[707], labels=())
    boardroll.tick(tmp_path, lambda _root: _client(forge))
    assert boardroll.banner(tmp_path) is None, 'PLANTED CONTROL: no board label, no banner line and no error'

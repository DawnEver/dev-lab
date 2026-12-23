"""The board rolls over past its comment limit: one successor, the label moved, the old one told and retired.

A retired board stays retired (2026-12-17, a consumer: the predecessor stood closed, NOT locked, 11002 comments): a
post on it is refused naming the live board, every roll re-locks a predecessor left unlocked, a refused lock is a
NOT LOCKED line the session start says, and the session start names the live board.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_lab.dev import _forgecli_args, _forgecli_stop, boardroll, forgeissuepr
from dev_lab.dev.forgework import Issue

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgework import Client


class _Forge:
    """A fake forge: issues by number, comments per issue, the lock and label writes recorded."""

    repo = 'repos/o/r'

    def __init__(self, count: int) -> None:
        self.issues = {705: Issue(705, 'Board', 'open', 'standing header', 'u/705', 'a', ('board',))}
        self.count, self.comments, self.locked = count, {}, []
        self.racer: Issue | None = None
        self.lock_refused = ''
        self.counts: dict[int, int] = {}  # an issue's own count, else *count*
        self.labeled: set[int] = set()  # issues whose timeline puts the board's label on them
        self.admin = True
        self.closes = True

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
        if not self.closes:  # the forge answers and leaves it open
            return
        self.issues[number] = replace(self.issues[number], state='closed')

    def issue_view(self, number: int) -> Issue:
        return self.issues[number]

    def call(self, method: str, path: str, payload: Any = None) -> Any:  # noqa: ANN401
        del payload
        if method == 'GET' and path == self.repo:
            return {'permissions': {'admin': self.admin}}
        if method == 'GET' and '/timeline' in path:
            number = int(path.split('/')[-2])
            return [
                {'type': 'comment'},
                *([{'type': 'label', 'label': {'name': 'board'}}] if number in self.labeled else []),
            ]
        if method == 'GET' and '?' in path:
            page = int(path.rsplit('=', maxsplit=1)[-1])
            opened = [one for one in self.issues.values() if one.state == 'open']
            return [
                {
                    'number': one.number,
                    'title': one.title,
                    'comments': self.counts.get(one.number, self.count),
                    'labels': [{'name': name} for name in one.labels],
                }
                for one in opened[(page - 1) * 50 : page * 50]
            ]
        if method == 'GET':
            one = self.issues[int(path.rsplit('/', maxsplit=1)[-1])]
            locked = one.number in self.locked
            return {
                'comments': self.counts.get(one.number, self.count),
                'state': one.state,
                'body': one.body,
                'is_locked': locked,
            }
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
        assert 'Door: forge issue comment board --body' in said
    for number in (707, 9, 8):
        assert boardroll.post_refusal(_client(forge), number) is None, f'PLANTED CONTROL: #{number} posts as today'
    forge.issues[707] = replace(forge.issues[707], labels=())
    assert boardroll.post_refusal(_client(forge), 706) is None, 'no board label: nothing to name, so it admits'


def test_a_hand_rolled_board_left_open_is_still_retired() -> None:
    """v1 2026-12-23: #705 rolled by hand (its successor opens `Continues #705`, no marker) and was never closed.

    A post on it was admitted for 16 days -- 6964 comments no seat read: the chain stopped at the unmarked successor
    and an open predecessor was let through. A predecessor is retired whatever its state; a roll closes and locks it.
    """
    forge = _retired(locked=False)
    forge.issues[705] = replace(forge.issues[705], state='open')
    forge.issues[706] = replace(forge.issues[706], body='Continues #705 (https://forge/o/r/issues/705), which passed.')
    assert boardroll.predecessors(_client(forge), forge.issues[707]) == (706, 705)
    said = boardroll.post_refusal(_client(forge), 705)
    assert said is not None
    assert said.startswith(f'{boardroll.RETIRED}: #705 is a retired board; the board continues at #707')
    for number in (707, 8, 9):
        assert boardroll.post_refusal(_client(forge), number) is None, f'PLANTED CONTROL: #{number} posts as today'
    boardroll.roll(_client(forge), apply=True)
    assert forge.issues[705].state == 'closed'
    assert 705 in forge.locked


def test_board_names_the_one_open_issue_labeled_board() -> None:
    """D656: `board` stands for the number; a number still works and builds no client for a read."""
    forge = _retired()
    assert boardroll.door(lambda: _client(forge), boardroll.BOARD, posts=True) == 707
    assert boardroll.door(lambda: _client(forge), boardroll.BOARD, posts=False) == 707
    assert boardroll.door(lambda: _client(forge), 9, posts=True) == 9, 'PLANTED CONTROL: a number still works'

    def unbuilt() -> Client:
        pytest.fail('a read naming a number asks no forge')

    assert boardroll.door(unbuilt, 8, posts=False) == 8


@pytest.mark.parametrize('labeled', [(), (8, 707)], ids=['zero', 'two'])
def test_zero_or_two_boards_refuse_by_name_with_the_label_door(labeled: tuple[int, ...]) -> None:
    forge = _retired()
    for number, one in forge.issues.items():
        forge.issues[number] = replace(one, labels=('board',) if number in labeled else ())
    with pytest.raises(boardroll.BoardRefused) as refused:
        boardroll.door(lambda: _client(forge), boardroll.BOARD, posts=True)
    said = str(refused.value)
    assert said.startswith(f'board: {len(labeled)} open issues carry `board`'), said
    assert 'Door: forge issue label <N> --add board / --remove board' in said


def test_a_post_on_a_retired_board_is_refused_by_the_door() -> None:
    forge = _retired()
    for posts in (True, False):
        if posts:
            with pytest.raises(boardroll.BoardRefused, match=r'^BOARD-IS-RETIRED: #706 .*forge issue comment board'):
                boardroll.door(lambda: _client(forge), 706, posts=posts)
        else:
            assert boardroll.door(lambda: _client(forge), 706, posts=posts) == 706, 'CONTROL: a read of it admits'


def test_comment_view_and_lock_take_board_close_does_not() -> None:
    parse = _forgecli_args.parser().parse_args
    for verb, extra in (('comment', ['--body', 'x']), ('view', []), ('lock', [])):
        assert parse(['issue', verb, 'board', *extra]).number == 'board'
        assert parse(['issue', verb, '705', *extra]).number == 705, 'PLANTED CONTROL: a number still parses'
    with pytest.raises(SystemExit):
        parse(['issue', 'close', 'board'])
    with pytest.raises(SystemExit):
        parse(['issue', 'comment', 'boards', '--body', 'x'])


def _door(monkeypatch: pytest.MonkeyPatch, forge: _Forge) -> list[str]:
    said: list[str] = []
    monkeypatch.setattr(forgeissuepr, 'client_for', lambda *_a, **_kw: forge)
    monkeypatch.setattr(forgeissuepr, 'emit', lambda line, **_kw: said.append(line))
    monkeypatch.setattr(_forgecli_stop, 'emit', lambda line, **_kw: said.append(line))
    monkeypatch.setattr(forgeissuepr.walls, 'refused_text', lambda *_a, **_kw: None)
    monkeypatch.setattr(_forgecli_args.rulingcomment, 'door_refusal', lambda *_a, **_kw: None)
    monkeypatch.setattr(_forgecli_args.privatemarkers, 'repo_is_private', lambda *_a, **_kw: (True, ''))
    return said


def test_the_lock_verb_is_boardroll_lock_and_a_refusal_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _retired(locked=False)
    said = _door(monkeypatch, forge)
    assert forgeissuepr.issue_and_pr(['issue', 'lock', 'board'], cwd=tmp_path) == 0
    assert forge.locked == [707]
    assert forgeissuepr.issue_and_pr(['issue', 'lock', '9'], cwd=tmp_path) == 0, 'PLANTED CONTROL: a number'
    assert forge.locked == [707, 9]
    forge.lock_refused = 'HTTP 403'
    assert forgeissuepr.issue_and_pr(['issue', 'lock', '706'], cwd=tmp_path) == 1
    assert f'[forge] {boardroll.NOT_LOCKED} #706: HTTP 403' in said, said


def test_the_comment_door_refuses_a_retired_board_before_any_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    forge = _retired()
    said = _door(monkeypatch, forge)
    assert forgeissuepr.issue_and_pr(['issue', 'comment', '706', '--body', 'hi'], cwd=tmp_path) == 1
    assert said[0].startswith(boardroll.RETIRED), said
    assert forge.comments == {}, 'nothing was posted'
    forge.issues = {n: replace(one, labels=()) for n, one in forge.issues.items()}
    assert forgeissuepr.issue_and_pr(['issue', 'comment', 'board', '--body', 'hi'], cwd=tmp_path) == 1
    assert said[-1].startswith('board: 0 open issues carry `board`'), said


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
    assert said == '[board] the board is #707 -- post with: forge issue comment board --body "<text>"'
    forge.issues[707] = replace(forge.issues[707], labels=())
    boardroll.tick(tmp_path, lambda _root: _client(forge))
    assert boardroll.banner(tmp_path) is None, 'PLANTED CONTROL: no board label, no banner line and no error'


def _measured() -> _Forge:
    """The consumer's forge of 2026-12-22: #3408 opened by hand names no predecessor, so no chain reaches #705."""
    forge = _Forge(3)
    forge.issues = {
        8: Issue(8, 'A task', 'open', 'work', 'u/8', 'a'),
        705: Issue(705, 'Board', 'open', 'standing header', 'u/705', 'a'),
        3408: Issue(3408, 'Board (continued)', 'open', 'by hand, no marker', 'u/3408', 'a'),
        3906: Issue(3906, 'Board (continued)', 'open', boardroll.marker(3408), 'u/3906', 'a', ('board',)),
    }
    forge.counts = {705: 11662, 3408: 1061, 3906: 184}
    return forge


def _open_boards(forge: _Forge) -> list[int]:
    return [n for n, one in forge.issues.items() if one.state == 'open' and n != 8]


@pytest.mark.parametrize('admin', [True, False], ids=['may-lock', 'may-not-lock'])
def test_one_tick_leaves_one_open_board_and_every_old_one_refuses_a_post(tmp_path: Path, *, admin: bool) -> None:
    """The whole failure, end to end: a board without a marker, one still open past the limit, no right to lock."""
    forge = _measured()
    forge.admin, forge.lock_refused = admin, '' if admin else 'HTTP 403 permission-refused'
    said = boardroll.tick(tmp_path, lambda _root: _client(forge))
    assert _open_boards(forge) == [3906]
    assert [line for line in said if line.startswith((boardroll.PROBLEM, boardroll.NOT_LOCKED))] == [], said
    assert sorted(forge.locked) == ([705, 3408] if admin else []), 'a login that may not lock does not try'
    for old in (705, 3408):
        refusal = boardroll.post_refusal(_client(forge), old)
        assert refusal is not None
        assert refusal.startswith(boardroll.RETIRED)
        assert '#3906' in refusal
    assert boardroll.post_refusal(_client(forge), 3906) is None, 'PLANTED CONTROL: the live board takes a post'
    assert boardroll.post_refusal(_client(forge), 8) is None, 'PLANTED CONTROL: so does any other issue'
    assert forge.issues[8].state == 'open'
    assert boardroll.tick(tmp_path, lambda _root: _client(forge)) == (), 'the second tick has nothing to do'


def test_a_reopened_board_refuses_a_post_at_once_and_is_closed_by_the_next_tick(tmp_path: Path) -> None:
    """No tick lies between the reopening and the post: the refusal reads the title, not the state."""
    forge = _measured()
    boardroll.tick(tmp_path, lambda _root: _client(forge))
    forge.issues[705] = replace(forge.issues[705], state='open')
    assert boardroll.post_refusal(_client(forge), 705) is not None
    boardroll.tick(tmp_path, lambda _root: _client(forge))
    assert _open_boards(forge) == [3906]


def test_a_successor_opened_by_hand_with_the_label_still_on_both_is_the_board(tmp_path: Path) -> None:
    forge = _measured()
    forge.issues[3408] = replace(forge.issues[3408], labels=('board',))
    boardroll.tick(tmp_path, lambda _root: _client(forge))
    assert _open_boards(forge) == [3906], 'the newest of one line'
    assert forge.issues[3408].labels == ()
    forge.issues[9] = Issue(9, 'Another thing', 'open', '', 'u/9', 'a', ('board',))
    (line, *_) = boardroll.roll(_client(forge), apply=True)
    assert line.startswith(boardroll.PROBLEM), 'two different lines: which is the board is not guessed'
    assert forge.issues[9].state == 'open'


def test_a_renamed_board_past_the_limit_is_known_by_its_timeline() -> None:
    forge = _measured()
    forge.issues[705] = replace(forge.issues[705], title='Old coordination')
    forge.labeled = {705}
    boardroll.roll(_client(forge), apply=True)
    assert forge.issues[705].state == 'closed'


def test_what_a_tick_cannot_mend_reaches_the_live_board_once(tmp_path: Path) -> None:
    """A long thread that is no board, and a close the forge answers and does not do."""
    forge = _measured()
    forge.counts[8], forge.closes = 1500, False
    said = boardroll.tick(tmp_path, lambda _root: _client(forge))
    assert f'{boardroll.PROBLEM} #705 was a board and is still open' in said
    assert any(line.startswith(f'{boardroll.PROBLEM} #8 holds 1500 comments') for line in said)
    (told,) = forge.comments[3906]
    assert '#705 was a board' in told
    assert '#8 holds' in told
    forge.counts[8] = 1501
    boardroll.tick(tmp_path, lambda _root: _client(forge))
    assert len(forge.comments[3906]) == 1, 'said once by a host, however often it ticks'
    assert forge.issues[8].state == 'open', 'a thread that is no board is said, never closed'


def test_two_hosts_ticking_at_once_leave_one_open_board(tmp_path: Path) -> None:
    forge = _measured()
    forge.counts[3906] = 1001
    forge.racer = Issue(3907, 'Board (continued)', 'open', boardroll.marker(3906), 'u', 'a')
    boardroll.tick(tmp_path, lambda _root: _client(forge))
    boardroll.tick(tmp_path / 'other', lambda _root: _client(forge))
    assert _open_boards(forge) == [3907]
    assert forge.issues[3907].labels == ('board',)

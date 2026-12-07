"""D586 M1: inside an open wave the tick lands a PR whose review-seat LAND on the board names its current head.

Planted controls, each landing nothing: no wave, a LAND naming an older head, a newer FIX, a LAND pending a Rule 6
ack, a LAND posted by another seat. Each refusal is posted to the board ONCE, naming its cause and its door.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from _ops_fixtures import GLASS, NOW, config
from test_ops_breakglass import FakeForge, Host

from dev_lab.ops.boardland import FIX, LAND, LANDS, PENDING, judge, seat_lines
from dev_lab.ops.breakglassforge import Posted
from dev_lab.ops.config import Board
from dev_lab.ops.wavesweep import Pull

HEAD = '1a2b3c4d5e' * 4
OLD = '9f8e7d6c5b' * 4
SEAT = '[Rev·2·claude · v1-migration/first-review]'
BOARD = f'[ops.breakglass.board]\nrepo = "{GLASS[0]}"\nissue = 705\nreview_seat = "Rev-2"\n'


def _post(line: str, seat: str = SEAT) -> str:
    return f'[Rev · claude · integrate/main]\n\n{seat} {line}\nhttps://claude.ai/code/session_x'


def _pull(head: str = HEAD) -> Pull:
    return Pull(3390, 'integrate/main', head, draft=False, branch='pr/presentation-reports/integration')


def test_the_review_seats_lines_are_read_by_word_and_sha() -> None:
    said = seat_lines([
        _post(f'presentation-reports {HEAD[:9]}: **LAND**.'),
        _post(f'circuits-signals {OLD[:9]}: **LAND, pending one Rule 6 ack**'),
        _post(f'Verdict: **FIX, pending only the Rule 6 acks** (c159753) at {OLD[:9]}'),
        _post(f'x {HEAD[:9]}: **LAND**', seat='[Q4 · machine-application-cli]'),
    ], 'Rev-2')  # fmt: skip
    assert [(one.word, one.shas) for one in said] == [(LAND, (HEAD[:9],)), (PENDING, (OLD[:9],)), (FIX, (OLD[:9],))]


def test_a_land_naming_the_head_lands() -> None:
    assert judge(_pull(), seat_lines([_post(f'presentation-reports {HEAD[:9]}: **LAND**.')], 'Rev-2')) == LANDS


@pytest.mark.parametrize(
    ('posts', 'cause'),
    [
        ([f'presentation-reports {OLD[:9]}: **LAND**.'], 'not the head'),
        ([f'presentation-reports {HEAD[:9]}: **LAND**.', f'presentation-reports {HEAD[:9]}: **FIX**: a test'], 'FIX'),
        ([f'presentation-reports {HEAD[:9]}: **LAND, pending one Rule 6 ack**'], 'Rule 6 ack'),
    ],
)
def test_an_older_head_a_newer_fix_and_a_pending_ack_are_refused_with_their_door(posts: list[str], cause: str) -> None:
    found = judge(_pull(), seat_lines([_post(one) for one in posts], 'Rev-2'))
    assert found not in {None, LANDS}
    assert found is not None
    assert cause in found[0]
    assert found[1]


def test_a_pr_the_review_seat_never_named_is_not_judged() -> None:
    assert judge(_pull(), seat_lines([_post(f'other-task {OLD[:9]}: **LAND**')], 'Rev-2')) is None


def test_the_board_table_is_refused_without_its_seat(tmp_path) -> None:
    with pytest.raises(ValueError, match='review_seat'):
        config(tmp_path, [], extra=f'[ops.breakglass.board]\nrepo = "{GLASS[0]}"\nissue = 705\n')
    role = config(tmp_path, [], extra=BOARD).breakglass
    assert role is not None
    assert role.board_of() == Board(GLASS[0], 705, 'Rev-2')


@dataclass
class BoardForge(FakeForge):
    threads: dict[int, list[str]] = field(default_factory=dict)
    at: float = NOW

    def open_pulls(self) -> list[Pull]:
        return [_pull(self.head)]

    def posts(self, number: int) -> list[Posted]:
        return [Posted(body, self.at) for body in self.threads.get(number, [])]


def _host(tmp_path, posts: list[str]) -> tuple[Host, BoardForge]:
    forge = BoardForge(head=HEAD, threads={705: [_post(one) for one in posts]})
    return Host(config(tmp_path, [], extra=BOARD), forge=forge), forge


def _merges(forge: BoardForge) -> list[tuple[str, int, str]]:
    return [c for c in forge.calls if c[0] == 'merge']


def _board(forge: BoardForge) -> list[str]:
    return [c[2] for c in forge.calls if c[0] == 'comment' and c[1] == 705 and 'NOT landed' in c[2]]


def test_inside_a_wave_the_tick_lands_the_head_the_review_seat_marked_land(tmp_path) -> None:
    host, forge = _host(tmp_path, [f'presentation-reports {HEAD[:9]}: **LAND**.'])
    host.open()
    said = host.server.tick()
    assert [c[1] for c in _merges(forge)] == [3390], said
    assert 'Rev-2' in _merges(forge)[0][2]


def test_without_a_wave_nothing_lands(tmp_path) -> None:
    host, forge = _host(tmp_path, [f'presentation-reports {HEAD[:9]}: **LAND**.'])
    host.server.tick()
    assert not _merges(forge)


def test_a_refusal_is_posted_to_the_board_once_naming_cause_and_door(tmp_path) -> None:
    host, forge = _host(tmp_path, [f'presentation-reports {OLD[:9]}: **LAND**.'])
    host.open()
    host.server.tick()
    host.server.tick()
    assert not _merges(forge)
    (posted,) = _board(forge)
    assert '#3390' in posted
    assert 'not the head' in posted
    assert 'door:' in posted

"""D586 M2/M3: expiry, owed-ack and idle alarms, each posted on the board ONCE with its cause and door.

Planted controls: a role renewed past the lead raises nothing; an ack that names the sha clears the owed ack; a
seat silent past a day is retired, not idle.
"""

from __future__ import annotations

import json

from _ops_fixtures import GLASS, NOW, config
from test_ops_boardland import BOARD, SEAT, BoardForge, _post
from test_ops_breakglass import Host

from dev_lab.ops.boardalarm import Grant, expiring, idle_seats, integrator_grants, owed_acks, seat_of
from dev_lab.ops.breakglassforge import Posted
from dev_lab.ops.config import Board
from dev_lab.ops.wave import Wave

H = 3600.0
B = Board(GLASS[0], 705, 'Rev-2')
SHA = 'c524386a6'


def _grant(expires: float, ident: str = 'g1') -> Grant:
    return Grant(ident, 'task.integrator', 'toolchain@abc', expires)


def test_the_integrator_role_alarms_a_day_before_its_last_grant_lapses() -> None:
    (alarm,) = expiring(NOW, 24 * H, waves=[], grants=[_grant(NOW + 20 * H)])
    assert alarm.key == 'expiry:g1'
    assert alarm.alert
    assert 'expires in 20.0 h' in alarm.text
    assert 'door:' in alarm.text


def test_a_role_renewed_past_the_lead_raises_nothing() -> None:
    assert expiring(NOW, 24 * H, waves=[], grants=[_grant(NOW + 20 * H), _grant(NOW + 70 * H, 'g2')]) == []


def test_an_open_wave_alarms_a_day_before_it_expires_and_a_closed_one_never() -> None:
    open_ = Wave('w1', NOW, NOW + 5 * H, 3)
    closed = Wave('w2', NOW, NOW + 5 * H, 3, closed=NOW)
    (alarm,) = expiring(NOW, 24 * H, waves=[open_, closed], grants=[])
    assert alarm.key == 'wave:w1'
    assert 'forge breakglass open' in alarm.text


def test_the_ledger_counts_only_integrator_grants_that_record_expiry(tmp_path) -> None:
    ledger = tmp_path / 'ledger.jsonl'
    rows = [
        {'event': 'granted', 'id': 'a', 'action': 'task.integrator', 'subject': 's', 'expires': NOW},
        {'event': 'granted', 'id': 'b', 'action': 'task.integrator', 'subject': 's'},
        {'event': 'granted', 'id': 'c', 'action': 'breakglass.wave', 'subject': 's', 'expires': NOW},
        {'event': 'used', 'id': 'a', 'action': 'task.integrator', 'subject': 's'},
    ]
    ledger.write_text('\n'.join(json.dumps(row) for row in rows) + '\nnot json\n', encoding='utf-8')
    assert [one.id for one in integrator_grants(ledger)] == ['a']


def test_a_seat_is_read_from_the_last_tag_line() -> None:
    assert seat_of('[Q5 · agy · pr/runtime-execution/integration]\n\n[Q5-1 · runtime-execution] ok') == (
        'Q5-1', 'runtime-execution')  # fmt: skip
    assert seat_of(_post('x'))[0] == 'Rev-2'  # type: ignore[index]
    assert seat_of('Integrator:\n- G-1, first') is None


PENDING_POST = _post(f'presentation-reports {SHA}: **LAND, pending one Rule 6 ack**\n- G-1 (geometry), please ack.')


def test_an_ack_owed_past_an_hour_names_the_seat_the_sha_and_the_door() -> None:
    (alarm,) = owed_acks([Posted(PENDING_POST, NOW - 2 * H)], B, NOW)
    assert alarm.key.startswith(f'ack:{SHA}:')
    assert 'G-1' in alarm.text
    assert 'door:' in alarm.text
    assert owed_acks([Posted(PENDING_POST, NOW - 0.5 * H)], B, NOW) == []


def test_an_ack_naming_the_sha_clears_it() -> None:
    ack = Posted(f'[G1 · claude · x]\n\n[G-1 · geometry-assembly] ack Rev-1 {SHA} models/geometry: no change', NOW)
    assert owed_acks([Posted(PENDING_POST, NOW - 2 * H), ack], B, NOW) == []


def test_a_silent_seat_is_idle_and_a_day_silent_one_retired() -> None:
    posts = [
        Posted('[Q4 · claude · b]\n\n[Q4 · machine-application-cli] report', NOW - 3 * H),
        Posted('[Q9 · claude · b]\n\n[Q9 · old-task] report', NOW - 30 * H),
        Posted(f'[Rev · claude · b]\n\n{SEAT} status', NOW - 0.1 * H),
    ]
    (alarm,) = idle_seats(posts, B, NOW)
    assert alarm.key.startswith('idle:Q4:')
    assert 'machine-application-cli' in alarm.text


def test_the_tick_posts_each_alarm_once_and_alerts_the_integrator_on_expiry(tmp_path) -> None:
    forge = BoardForge(threads={705: [PENDING_POST]}, at=NOW - 2 * H)
    host = Host(config(tmp_path, [], extra=BOARD), forge=forge)
    host.open(hours=4)
    host.server.tick()
    host.server.tick()
    posted = [c[2] for c in forge.calls if c[0] == 'comment' and c[1] == 705]
    assert sum('Rule 6 ack is owed' in one for one in posted) == 1
    assert sum('break-glass wave' in one for one in posted) == 1
    assert [title for title, _ in host.alerts if 'expir' in title.lower()]

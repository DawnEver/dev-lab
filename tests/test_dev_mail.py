"""MAIL (PROPOSED, toolchain 2026-12-10): any session sends to any seat; the seat's sessions hear it WHOLE.

One inbox issue per seat (label :data:`mailgitea.MAILBOX`, title ``inbox: <SEAT>``), created on the first send; each
message is one comment headed ``[<from> -> <to> · <harness>]``. Fakes of the forge client only; each test plants its
control.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import _forgefeed_hear, _forgefeed_inbox, forum, harness, mail, mailgitea, mailverbs, sessionfeed
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgework import Issue

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgework import Client

HOST = 'gitea.example'
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


class MailForge:
    """One repository holding issues and their comments, written through ``issue_create``/``issue_comment``."""

    def __init__(self) -> None:
        """An empty repository."""
        self.forge = Forge(HOST, 'o', 'r')
        self.backend = SimpleNamespace(api_root='/api/v1', page_param='limit', list_query='type=issues')
        self.repo = '/api/v1/repos/o/r'
        self.issues: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.writes: list[str] = []
        self.clock = 0

    def issue_list(self, *, state: str = 'open', limit: int = 30, labels: tuple[str, ...] = ()) -> tuple[Issue, ...]:
        rows = [i for i in self.issues.values() if set(labels) <= set(i['labels'])]
        return tuple(_issue(r) for r in rows)

    def issue_create(self, title: str, body: str) -> Issue:
        number = 100 + len(self.issues)
        self.issues[number] = {'number': number, 'title': title, 'body': body, 'labels': []}
        self.writes.append(f'create {title}')
        return _issue(self.issues[number])

    def issue_comment(self, number: int, body: str) -> SimpleNamespace:
        self.clock += 1
        ident = 500 + sum(len(v) for v in self.comments.values())
        row = {'id': ident, 'issue_url': f'/repos/o/r/issues/{number}', 'user': {'login': 'bot'}, 'body': body,
               'created_at': f'2026-12-10T11:{self.clock:02d}:00Z'}  # fmt: skip
        self.comments.setdefault(number, []).append(row)
        self.writes.append(f'comment #{number}')
        return SimpleNamespace(id=ident)

    def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
        route, _, query = path.partition('?')
        if method == 'POST' and route.endswith('/labels'):
            number = int(route.split('/issues/')[1].split('/')[0])
            self.issues[number]['labels'] += [str(x) for x in cast('dict[str, list[object]]', body)['labels']]
            return []
        assert method == 'GET', path
        if route.endswith('/labels'):
            return [{'id': 7, 'name': mailgitea.MAILBOX}]
        if route == f'{self.repo}/issues/comments':
            return sorted((c for rows in self.comments.values() for c in rows), key=lambda c: c['id'])
        number = int(route.removeprefix(f'{self.repo}/issues/').split('/')[0])
        since = dict(p.split('=', 1) for p in query.split('&') if '=' in p).get('since', '')
        return [c for c in self.comments.get(number, []) if c['created_at'] >= since.replace('%3A', ':')]


def _box(forge: MailForge) -> mailgitea.GiteaMailbox:
    return mailgitea.GiteaMailbox(cast('Client', forge))


def _issue(row: dict) -> Issue:
    return Issue(number=row['number'], title=row['title'], body=row['body'], state='open', url='', author='',
                 labels=tuple(row['labels']))  # fmt: skip


@pytest.fixture(autouse=True)
def _labels_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mailgitea, 'ensure_labels', lambda _c, names: dict.fromkeys(names, 7))
    monkeypatch.setattr(mailgitea, 'add_label', lambda c, n, name: c.call('POST', f'{c.repo}/issues/{n}/labels',
                                                                          {'labels': [name]}))  # fmt: skip


def test_the_first_send_opens_the_seats_inbox_and_the_next_reuses_it() -> None:
    forge = MailForge()
    one = _box(forge).send('G', 'please merge #12\nline two', sender='WSa', harness='codex')
    two = _box(forge).send('G', 'again', sender='WSb', harness='claude')
    assert forge.writes.count('create inbox: G') == 1, 'PLANTED CONTROL: a second send never opens a second inbox'
    (number,) = forge.issues
    assert mailgitea.MAILBOX in forge.issues[number]['labels']
    first = forge.comments[number][0]['body']
    assert first.startswith('[WSa -> G · codex]')
    assert 'line two' in first
    assert (one, two) == ('500', '501')


def test_a_reply_names_the_message_it_answers() -> None:
    forge = MailForge()
    _box(forge).send('WSa', 'done', sender='G', harness='claude', reply_to='500')
    (rows,) = forge.comments.values()
    assert rows[0]['body'].splitlines()[0] == '[G -> WSa · claude] re: c500'


def test_the_inbox_prints_every_message_whole_once_with_its_id_sender_and_time() -> None:
    forge = MailForge()
    _box(forge).send('G', 'alpha\nbeta', sender='WSa', harness='codex')
    _box(forge).send('WSc', 'not for G', sender='WSa', harness='codex')
    said = mailverbs.inbox_once(_box(forge), 'G', where='w')
    assert len(said) == 1
    assert said[0].startswith('#### c500 from WSa to G (codex) at 2026-12-10T11:01:00Z')
    assert 'alpha\nbeta' in said[0], 'the body whole, never its first line'
    assert 'not for G' not in said[0], "PLANTED CONTROL: another seat's mail"
    assert mailverbs.inbox_once(_box(forge), 'G', where='w') == [], 'PLANTED CONTROL: read once'
    _box(forge).send('G', 'gamma', sender='WSb', harness='claude')
    assert ['gamma' in m for m in mailverbs.inbox_once(_box(forge), 'G', where='w')] == [True]


def test_a_seat_with_no_inbox_yet_reads_nothing_and_opens_none() -> None:
    forge = MailForge()
    assert mailverbs.inbox_once(_box(forge), 'G', where='w') == []
    assert forge.writes == [], 'reading never writes'


def test_the_head_is_read_by_the_forum_as_its_sender() -> None:
    body = mailgitea.head('WSa-2', 'G', 'codex') + '\nhello'
    assert forum.seat_of(body, ['G']) == 'WSa-2'
    assert forum.seat_of('[G -> WSa · claude]\nx', ['G', 'WSa']) == 'G', 'a bare ledger seat is known by name'
    assert forum.seat_of('[WSx -> G · claude]\nx') == '', 'PLANTED CONTROL: an unknown bare word is no seat'
    assert mailgitea.parse_head(body) == ('WSa-2', 'G', 'codex', '')


def test_send_refuses_without_a_sender_naming_its_door(capsys: pytest.CaptureFixture[str]) -> None:
    forge = MailForge()
    code = mail.main(['send', 'G', '--body-file', '-'], client=cast('Client', forge), env={}, stdin='hi', server='')
    assert code == 2
    err = capsys.readouterr().err
    assert '--from' in err
    assert harness.SEAT_ENV in err
    assert forge.writes == [], 'PLANTED CONTROL: a refused send writes nothing'


def test_send_through_main_reads_the_body_from_stdin_and_says_the_id(capsys: pytest.CaptureFixture[str]) -> None:
    forge = MailForge()
    env = {harness.SEAT_ENV: 'WSd', 'CODEX_HOME': 'x'}
    assert (
        mail.main(['send', 'G', '--body-file', '-'], client=cast('Client', forge), env=env, stdin='hi G', server='')
        == 0
    )
    assert '[WSd -> G · codex]' in forge.comments[100][0]['body']
    assert 'c500' in capsys.readouterr().out


def test_the_hearer_delivers_a_seats_mail_whole_to_each_of_its_sessions_once() -> None:
    ledger = plant_ledger()
    open_task(ledger, 'integrate', extra='seat: G\n')
    open_task(ledger, 't-wsa', extra='seat: WSa\n')
    sessionfeed.subscribe('s_g', tasks=('integrate',))
    sessionfeed.subscribe('s_ws1', tasks=('t-wsa',))
    forge = MailForge()
    _box(forge).send('G', 'merge #12 please\nsecond line', sender='WSa', harness='codex')
    _box(forge).send('s_ws1', 'to a session id', sender='G', harness='claude')
    subs = sessionfeed.subscribers()
    for number, row in forge.issues.items():
        thread = _forgefeed_hear.Thread(forge.forge, number, 'issue', row['title'], '2026-12-10T11:00:00Z',
                                        (mailgitea.MAILBOX,))  # fmt: skip
        _forgefeed_hear.hear_mailbox(_box(forge), thread, _forgefeed_hear.ledger_seats(), subs)
    (got,) = _forgefeed_inbox.take_unread('s_g')
    assert 'c500 from WSa to G' in got
    assert 'second line' in got, 'WHOLE, never the first line'
    (direct,) = _forgefeed_inbox.take_unread('s_ws1')
    assert 'to a session id' in direct
    thread = _forgefeed_hear.Thread(forge.forge, 100, 'issue', 'inbox: G', '2026-12-10T11:05:00Z', (mailgitea.MAILBOX,))
    _forgefeed_hear.hear_mailbox(_box(forge), thread, _forgefeed_hear.ledger_seats(), subs)
    assert _forgefeed_inbox.take_unread('s_g') == [], 'PLANTED CONTROL: a message reaches a session once'


def test_who_lists_ledger_seats_with_their_inbox_and_last_harness() -> None:
    forge = MailForge()
    _box(forge).send('G', 'x', sender='WSa', harness='codex')
    rows = mailverbs.who(_box(forge), {'t-wsa': 'WSa', 'integrate': 'G'}, now=NOW)
    by = {r['seat']: r for r in rows}
    assert by['G']['inbox'] == '#100'
    assert by['WSa']['harness'] == 'codex', 'the harness its last message declared'
    assert by['WSa']['tasks'] == ['t-wsa']
    assert by['G']['harness'] == '', 'PLANTED CONTROL: a seat that never sent declares no harness'


def test_a_message_already_printed_is_read_again_and_the_cursor_stays(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(mailverbs, 'feed_dir', lambda: tmp_path)
    forge = MailForge()
    box = _box(forge)
    ids = [box.send('G', body, sender='WSa', harness='codex') for body in ('one', 'two\nits end', 'three')]
    assert len(mailverbs.inbox_once(box, 'G', where=HOST)) == len(ids)
    assert mailverbs.inbox_once(box, 'G', where=HOST) == [], 'PLANTED CONTROL: an ordinary read prints it once'
    late = box.send('G', 'four', sender='WSa', harness='codex')

    client = cast('Client', forge)
    assert mail.main(['inbox', '--seat', 'G', '--again', f'c{ids[1]}'], client=client, env={}, server='') == 0
    said = capsys.readouterr().out
    assert 'its end' in said
    assert 'three' not in said
    assert mail.main(['inbox', '--seat', 'G', '--again', 'c9'], client=client, env={}, server='') == 1
    assert 'c9: no message to G' in capsys.readouterr().err
    (unread,) = mailverbs.inbox_once(box, 'G', where=HOST)
    assert f'c{late}' in unread

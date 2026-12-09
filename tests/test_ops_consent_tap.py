"""The Telegram tap door: one press from the declared user on the posted message grants exactly that request, once.

Every refusal has its planted control: the approved press of :func:`test_an_approve_press_grants_the_request_once`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from _ops_fixtures import NOW, RFC_KEY

from dev_lab.ops.consent import __main__ as consent_cli
from dev_lab.ops.consent import serve
from dev_lab.ops.consent.client import redeem
from dev_lab.ops.consent.credential import ConsentRefused, public_text
from dev_lab.ops.consent.door import hello
from dev_lab.ops.consent.issuer import Issuer, keygen
from dev_lab.ops.consent.tap import TapDoor
from dev_lab.ops.consent.tapgrant import tap_grant

USER = 4242
CHAT = '-55'
WAVE = {'action': 'breakglass.wave', 'subject': 'dev-lab wave', 'params': {'hours': 4, 'max_merges': 3}}


@dataclass
class FakeBot:
    """A Telegram Bot API double: records every call, answers posts with message ids, serves queued updates."""

    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    updates: list[dict[str, Any]] = field(default_factory=list)
    next_id: int = 100

    def __call__(self, method: str, payload: Mapping[str, Any]) -> object:
        self.calls.append((method, dict(payload)))
        if method == 'sendMessage':
            self.next_id += 1
            return {'message_id': self.next_id}
        if method == 'getUpdates':
            return [update for update in self.updates if update['update_id'] >= payload['offset']]
        return True

    def press(self, choice: str, nonce: str, *, user: int = USER, message: int | None = None, chat: str = CHAT) -> None:
        on = {'message_id': self.next_id if message is None else message, 'chat': {'id': int(chat)}}
        press = {'id': f'cb{len(self.updates)}', 'from': {'id': user}, 'data': f'{choice}:{nonce}', 'message': on}
        self.updates.append({'update_id': len(self.updates) + 1, 'callback_query': press})

    def answered(self) -> list[str]:
        return [payload['text'] for method, payload in self.calls if method == 'answerCallbackQuery']


@dataclass
class Host:
    tmp: Path
    clock: list[float] = field(default_factory=lambda: [NOW])
    bot: FakeBot = field(default_factory=FakeBot)

    def __post_init__(self) -> None:
        """Enroll the TOTP secret and make the signing key."""
        (self.tmp / 'totp').write_text(RFC_KEY + '\n', encoding='utf-8')
        keygen(self.tmp / 'consent.key')

    @property
    def issuer(self) -> Issuer:
        return Issuer(self.tmp / 'totp', self.tmp / 'consent.key', self.tmp / 'state', 'test issuer',
                      lambda: self.clock[0])  # fmt: skip

    @property
    def door(self) -> TapDoor:
        def sleep(seconds: float) -> None:
            self.clock[0] += seconds

        return TapDoor(self.issuer, self.bot, CHAT, USER, window=300.0, sleep=sleep)

    def ledger(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in (self.tmp / 'state' / 'ledger.jsonl').read_text().splitlines()]


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def test_an_approve_press_grants_the_request_once(host: Host) -> None:
    nonce = host.door.ask(WAVE, 'session s1')['nonce']
    posted = host.bot.calls[0][1]
    assert posted['chat_id'] == CHAT
    assert 'breakglass.wave dev-lab wave requested by session s1 -- Approve / Deny' in posted['text']
    assert [b['callback_data'] for b in posted['reply_markup']['inline_keyboard'][0]] == [f'a:{nonce}', f'd:{nonce}']
    host.bot.press('a', nonce)
    answer = host.door.wait(nonce, 0)
    assert answer['approver'] == f'telegram:{USER}'
    found = redeem(answer['credential'], action='breakglass.wave', subject=None, key=host.issuer.public(),
                   register=host.issuer.register, now=host.clock[0])  # fmt: skip
    assert found.params == WAVE['params']
    granted = [line for line in host.ledger() if line['event'] == 'granted']
    assert granted == [granted[0] | {'via': 'telegram', 'approver': f'telegram:{USER}'}]
    host.bot.press('a', nonce)  # a replay: the first decision stands, nothing granted twice
    assert host.door.wait(nonce, 0)['credential'] == answer['credential']
    assert host.bot.answered() == ['Approved', 'refused: already approved (the first decision stands)']
    assert len([line for line in host.ledger() if line['event'] == 'granted']) == 1


def test_a_deny_press_grants_nothing(host: Host) -> None:
    nonce = host.door.ask(WAVE, 's1')['nonce']
    host.bot.press('d', nonce)
    with pytest.raises(ConsentRefused, match='DENIED'):
        host.door.wait(nonce, 0)
    assert [line['event'] for line in host.ledger()] == ['tap-denied']


@pytest.mark.parametrize(('fault', 'cause'), [
    ({'user': 7}, 'user 7 is not the declared approver'),
    ({'message': 1}, 'not on the message posted'),
    ({'chat': '-99'}, 'not on the message posted'),
])  # fmt: skip
def test_a_press_from_elsewhere_is_refused_by_name(host: Host, fault: dict[str, Any], cause: str) -> None:
    nonce = host.door.ask(WAVE, 's1')['nonce']
    host.bot.press('a', nonce, **fault)
    assert host.door.wait(nonce, 0)['pending'] == nonce
    assert cause in host.bot.answered()[0]
    assert [line['event'] for line in host.ledger()] == ['tap-refused']
    host.bot.press('a', nonce)  # the control: the declared user's press on the message still decides
    assert 'credential' in host.door.wait(nonce, 0)


def test_a_late_press_is_refused_and_the_wait_names_the_expiry(host: Host) -> None:
    nonce = host.door.ask(WAVE, 's1')['nonce']
    host.clock[0] += 301
    host.bot.press('a', nonce)
    with pytest.raises(ConsentRefused, match='expired undecided'):
        host.door.wait(nonce, 0)
    assert host.bot.answered() == ['refused: the request expired before the press']


def test_an_unknown_nonce_is_refused(host: Host) -> None:
    nonce = host.door.ask(WAVE, 's1')['nonce']
    host.bot.press('a', 'x' * 22)
    assert host.door.wait(nonce, 0)['pending'] == nonce
    with pytest.raises(ConsentRefused, match='no such tap request'):
        host.door.wait('x' * 22, 0)
    assert host.bot.answered() == ['refused: unknown request']


def test_a_request_the_issuer_refuses_posts_nothing(host: Host) -> None:
    with pytest.raises(ConsentRefused):
        host.door.ask(WAVE | {'ttl': 10**9}, 's1')
    assert host.bot.calls == []


def test_the_wait_is_bounded(host: Host) -> None:
    nonce = host.door.ask(WAVE, 's1')['nonce']
    assert host.door.wait(nonce, 10)['pending'] == nonce
    assert NOW + 10 <= host.clock[0] < NOW + 13


def test_serve_refuses_the_tap_verbs_without_a_declared_door(host: Host) -> None:
    with pytest.raises(ConsentRefused, match='declares no Telegram tap door'):
        serve.handle(host.issuer, json.dumps({'verb': 'tap-ask', 'request': WAVE}))


def test_grant_via_telegram_waits_for_the_press_and_writes_the_credential(host: Host, tmp_path: Path) -> None:
    door = host.door

    def send(_table: Mapping[str, Any], request: dict[str, Any]) -> tuple[int, str]:
        if request['verb'] == 'hello':
            return 0, json.dumps(hello())
        if request['verb'] == 'tap-wait' and not host.bot.updates:  # the user taps while the client waits
            host.bot.press('a', request['nonce'])
        try:
            return 0, serve.handle(host.issuer, json.dumps(request), tap=door)
        except ConsentRefused as refused:
            return 2, str(refused)

    table = {'endpoint': 'consent@issuer', 'public_key': public_text(host.issuer.public())}
    written, approver = tap_grant(WAVE, table=table, send=send, home=tmp_path / 'home', now=lambda: host.clock[0],
                                  sleep=lambda _s: None)  # fmt: skip
    assert json.loads(written.read_text(encoding='utf-8'))['action'] == 'breakglass.wave'
    assert approver == f'telegram:{USER}'


def test_the_grant_verb_refuses_a_code_beside_a_tap(tmp_path: Path) -> None:
    request_file = tmp_path / 'request.json'
    request_file.write_text(json.dumps(WAVE), encoding='utf-8')
    argv = ['grant', str(request_file), '--via', 'telegram', '--code-from', str(tmp_path / 'code')]
    assert consent_cli.main(argv, table={'endpoint': 'consent@issuer'}, send=lambda *_: (0, '')) == 2

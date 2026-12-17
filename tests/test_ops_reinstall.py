"""A consented reinstall: the user's code grants ``ops.install``, the issuer's inbox holds it, the tick runs it ONCE.

Planted controls: no code (or a code with no preflight) delivers nothing; a valid request installs exactly once; a
replayed credential is refused at delivery, and a ticket planted back after its run is refused by the ledger.
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from _ops_fixtures import NOW, RFC_KEY, code

from dev_lab.dev import forgehost
from dev_lab.ops import reinstall
from dev_lab.ops.consent import serve
from dev_lab.ops.consent.client import grant, preflight
from dev_lab.ops.consent.credential import ConsentRefused, public_text
from dev_lab.ops.consent.inbox import deliver, folder, pending
from dev_lab.ops.consent.issuer import Issuer, keygen
from dev_lab.ops.totp import STEP

if TYPE_CHECKING:
    from dev_lab.ops.config import OpsConfig

REASON = 'the break-glass family copy is stale (core_hours retired)'


@dataclass
class Host:
    tmp: Path
    clock: list[float] = field(default_factory=lambda: [NOW])
    installs: list[int] = field(default_factory=list)
    alerts: list[tuple[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Enroll the TOTP secret and make the signing key."""
        (self.tmp / 'totp').write_text(RFC_KEY + '\n', encoding='utf-8')
        keygen(self.tmp / 'consent.key')

    @property
    def issuer(self) -> Issuer:
        return Issuer(self.tmp / 'totp', self.tmp / 'consent.key', self.tmp / 'state', 'test issuer',
                      lambda: self.clock[0])  # fmt: skip

    def code(self) -> str:
        return code(int((self.clock[0] - NOW) // STEP))

    def send(self, _table: object, line: dict[str, Any]) -> tuple[int, str]:
        """The issuer's ForceCommand, in process: exit 2 is its refusal."""
        try:
            return 0, serve.handle(self.issuer, json.dumps(line))
        except ConsentRefused as refused:
            return 2, f'refused: {refused}'

    @property
    def table(self) -> dict[str, str]:
        return {'endpoint': 'consent@forge', 'public_key': public_text(self.issuer.public())}

    def client(self, *argv: str) -> int:
        def now() -> float:  # one clock for issuer, receipt and verify
            return self.clock[0]

        return forgehost.main(
            ['reinstall', *argv], table=self.table, send=self.send, home=self.tmp / 'home',
            grant_=functools.partial(grant, now=now), preflight_=functools.partial(preflight, now=now()),
        )  # fmt: skip

    def install(self) -> int:
        self.installs.append(1)
        return 0

    def tick(self) -> int:
        issuer = self.issuer
        return reinstall.drain(
            folder(issuer.state), key=issuer.public(), register=issuer.register, now=lambda: self.clock[0],
            install=self.install, alert=lambda title, detail: self.alerts.append((title, detail)),
        )  # fmt: skip

    def granted(self, capsys: pytest.CaptureFixture[str]) -> str:
        """Preflight, then the code: the delivered ticket's id."""
        assert self.client('--preflight', '--reason', REASON) == 0
        capsys.readouterr()
        assert self.client('--code', self.code(), '--reason', REASON) == 0
        said = capsys.readouterr().out
        return said.split('reinstall ', 1)[1].split(' delivered', 1)[0]


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def test_no_code_delivers_nothing(host: Host) -> None:
    with pytest.raises(SystemExit):  # neither --preflight, --code nor --status: argparse refuses
        host.client('--reason', REASON)
    assert host.client('--code', host.code(), '--reason', REASON) == 2  # a code with no preflight receipt
    assert not pending(folder(host.issuer.state))
    assert host.tick() == 0
    assert host.installs == []


def test_a_valid_request_installs_once_and_reports(host: Host, capsys: pytest.CaptureFixture[str]) -> None:
    ident = host.granted(capsys)
    assert host.client('--status', ident) == 0
    assert json.loads(capsys.readouterr().out)['state'] == 'queued'
    assert host.tick() == 0
    assert host.installs == [1]
    assert host.tick() == 0  # nothing pending: the second tick installs nothing
    assert host.installs == [1]
    assert host.client('--status', ident) == 0
    settled = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (settled['state'], settled['exit'], settled['reason']) == ('settled', 0, REASON)
    assert host.alerts == [('reinstall done', f'{ident} ({REASON}): installed')]


def test_a_replayed_request_is_refused(host: Host, capsys: pytest.CaptureFixture[str]) -> None:
    ident = host.granted(capsys)
    ticket = folder(host.issuer.state) / f'{ident}.json'
    credential = json.loads(ticket.read_text(encoding='utf-8'))
    with pytest.raises(ConsentRefused, match='already delivered'):
        deliver(host.issuer, credential)
    assert host.tick() == 0
    with pytest.raises(ConsentRefused, match='already used'):
        deliver(host.issuer, credential)
    ticket.with_name(f'{ident}.result.json').unlink()  # plant the ticket back as unrun
    assert host.tick() == 2
    assert host.installs == [1]
    assert 'already used' in json.loads(ticket.with_name(f'{ident}.result.json').read_text(encoding='utf-8'))['outcome']


def test_only_an_inbox_action_is_delivered(host: Host) -> None:
    wave = host.issuer.issue({'action': 'breakglass.wave', 'subject': 'w', 'params': {'hours': 1, 'max_merges': 1}},
                             host.code())  # fmt: skip
    with pytest.raises(ConsentRefused, match='not delivered to its host'):
        deliver(host.issuer, wave)
    assert not pending(folder(host.issuer.state))


@pytest.mark.parametrize('ident', ['../ledger', 'x', ''])
def test_a_status_names_only_a_credential_id(host: Host, ident: str) -> None:
    status, said = host.send(None, {'verb': 'delivered', 'id': ident})
    assert status == 2
    assert 'not a credential id' in said


def test_a_host_that_is_not_the_issuer_holds_no_inbox() -> None:
    config = cast('OpsConfig', SimpleNamespace(consent=None))
    assert reinstall.drain_verb(config, alert=lambda *_: None, install=lambda: pytest.fail('installed')) == 0

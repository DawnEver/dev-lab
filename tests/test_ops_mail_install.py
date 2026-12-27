"""``[ops.mail]`` is loaded, rendered (unit, Caddy paths, steps) and backed up; the hearer beats presence on it."""

from __future__ import annotations

import io
import sqlite3
import tarfile
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from _ops_fixtures import config

from dev_lab.dev import mailserver
from dev_lab.dev.forge import Forge
from dev_lab.ops.backup import export
from dev_lab.ops.backuprole import Backup
from dev_lab.ops.install import _steps, files, https_doors
from dev_lab.ops.mailstore import MailStore

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client
    from dev_lab.dev.mailtransport import MailTransport

MAIL = """
[ops.mail]
port = 8461
state = "/var/lib/dev-lab-ops/mail"
site = "forge-a1.example"
ingest_every = "2 min"
fallback_repo = "https://forge-a1.example/owner/inbox.git"
fallback_token_file = "/etc/dev-lab/ops/mail.token"
"""


def test_the_mail_role_renders_its_unit_paths_and_steps(tmp_path: Path) -> None:
    host = config(tmp_path, [], extra=MAIL)
    assert host.mail is not None
    assert (host.mail.port, host.mail.ingest_every, host.mail.user) == (8461, 120.0, 'dev-lab-mail')
    unit = files(host)['etc/systemd/system/dev-lab-ops-mail.service']
    assert 'User=dev-lab-mail' in unit
    assert '-m dev_lab.ops.mailserve --port 8461 --state /var/lib/dev-lab-ops/mail' in unit
    assert '--fallback-repo https://forge-a1.example/owner/inbox.git --fallback-token-file' in unit
    assert '--ingest-every 120' in unit
    routed = {(d.site, d.path, d.port) for d in https_doors(host)}
    assert {('forge-a1.example', '/dev-lab/mail', 8461), ('forge-a1.example', '/dev-lab/presence', 8461),
            ('forge-a1.example', '/dev-lab/receipts', 8461)} <= routed  # fmt: skip
    steps = _steps(host, tmp_path / 'root', [], None)
    assert 'install -d -o dev-lab-mail -g dev-lab-mail -m 0750 /var/lib/dev-lab-ops/mail' in steps
    assert 'systemctl enable dev-lab-ops-mail.service && systemctl restart dev-lab-ops-mail.service' in steps


def test_no_mail_role_renders_nothing(tmp_path: Path) -> None:
    host = config(tmp_path, [])
    assert host.mail is None
    assert not any('mail' in path for path in files(host))


def test_an_unknown_mail_key_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r'\[ops.mail\] has unknown keys'):
        config(tmp_path, [], extra=MAIL + 'portt = 1\n')


def test_the_backup_exports_one_snapshot_of_the_mail_log(tmp_path: Path) -> None:
    state = tmp_path / 'mail'
    store = MailStore(state / 'mail.sqlite3')
    store.append({'to': 'S', 'body': 'kept', 'sender': 'x'}, login='alice')
    out = io.BytesIO()
    names = export(Backup(dumpers=('mail',), tmp=str(tmp_path), mail_state=str(state)), out)
    store.close()
    assert names == ['mail.sqlite3']
    with tarfile.open(fileobj=io.BytesIO(out.getvalue())) as tar:
        tar.extractall(tmp_path / 'out', filter='data')
    copy = sqlite3.connect(tmp_path / 'out' / 'mail.sqlite3')
    try:
        assert copy.execute('SELECT body FROM messages').fetchall() == [('kept',)]
    finally:
        copy.close()


@pytest.mark.parametrize('declared', [{'dumpers': ('mail',)}, {'mail_state': '/var/lib/x'}])
def test_mail_dumper_and_state_go_together(declared: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match='go together'):
        Backup(**declared)


class _Beats:
    def __init__(self) -> None:
        self.token = 'tok'  # noqa: S105 -- a fake


def test_the_hearer_reads_a_server_only_when_declared_and_a_repo_lives_on_its_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mailserver, 'server_url', lambda: '')
    assert mailserver.server_for(lambda _f: cast('Client', _Beats()), []) is None
    monkeypatch.setattr(mailserver, 'server_url', lambda: 'https://forge-a1.example/dev-lab')
    with pytest.raises(ValueError, match='door: declare a checkout'):
        mailserver.server_for(lambda _f: cast('Client', _Beats()), [Forge('other.example', 'o', 'r')])
    found = mailserver.server_for(lambda _f: cast('Client', _Beats()), [Forge('forge-a1.example', 'o', 'r')])
    assert found is not None
    assert (found.base, found.token) == ('https://forge-a1.example/dev-lab', 'tok')


def _client(forge: Forge, held: str) -> Client:
    return cast('Client', SimpleNamespace(forge=forge, token=held))


def test_the_mail_door_presents_the_token_of_the_servers_own_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-27: from a checkout of another forge its secret went to the mail server, which refused it (401)."""
    asked: list[Forge] = []

    def stored(forge: Forge, *, cwd: Path) -> Client:
        assert cwd == Path.cwd()
        asked.append(forge)
        return _client(forge, 'the-servers')

    monkeypatch.setattr(mailserver, 'stored_client', stored)
    gitea = cast('MailTransport', object())

    def token_from(host: str) -> str:
        client = _client(Forge(host, 'o', 'r'), 'the-checkouts')
        found = mailserver.transport_for(client, gitea, server='https://forge-a1.example/dev-lab')
        assert isinstance(found, mailserver.FallbackTransport)
        return cast('mailserver.ServerTransport', found.primary).token

    assert token_from('github.example') == 'the-servers'
    assert [forge.host for forge in asked] == ['forge-a1.example']
    assert token_from('forge-a1.example') == 'the-checkouts'
    assert len(asked) == 1, 'PLANTED CONTROL: a checkout of the server host asks for no second credential'

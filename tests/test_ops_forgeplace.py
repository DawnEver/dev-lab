"""``ops forge token mint --into PATH | --into-role R``: the minted token written into its host file, never printed."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import cast

import pytest

from dev_lab.ops import forgeaccounts, forgeplace
from dev_lab.ops.forgerequests import TokenRequest
from dev_lab.ops.giteaadmin import ForgeRefused, GiteaCli
from tests.test_ops_forgeaccounts import FakeGitea, _consent, _role


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    forgeaccounts.add_parser(parser.add_subparsers(dest='verb'))
    return parser


def _mint_args(*extra: str) -> argparse.Namespace:
    return _parser().parse_args(['forge', 'token', 'mint', '--login', 'server-reader', '--name', 'host-a',
                                 '--scope', 'read:repository', *extra])  # fmt: skip


def _run(tmp_path: Path, args: argparse.Namespace, into: forgeplace.Placement | None, gitea: FakeGitea) -> int:
    credential = tmp_path / 'credential.json'
    credential.write_text('{}', encoding='utf-8')
    args.credential, args.subject = str(credential), False
    request = TokenRequest('server-reader', 'host-a', 'read:repository', rotate=args.rotate, into=into)
    return forgeaccounts.run_verb(_role(tmp_path), args, lambda _a: _consent(request.subject()),
                                  admin=lambda _r: cast('GiteaCli', gitea), into=into)  # fmt: skip


def test_the_token_is_placed_atomically_and_only_its_place_is_said(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / 'judge.token'
    into = forgeplace.Placement(str(target), mode=0o640)
    assert _run(tmp_path, _mint_args('--into', str(target)), into, FakeGitea(users={'server-reader'})) == 0
    out = capsys.readouterr()
    assert out.out.strip() == f'placed {target} for server-reader'
    assert 'secret-host-a' not in out.out + out.err  # PLANTED CONTROL: the token never reaches stdout
    assert target.read_text(encoding='utf-8') == 'secret-host-a\n'
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith('.tmp')] == []
    if sys.platform != 'win32':
        assert target.stat().st_mode & 0o777 == 0o640


def test_an_existing_file_is_refused_before_the_consent_is_spent_unless_rotated(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / 'judge.token'
    target.write_text('old\n', encoding='utf-8')
    gitea = FakeGitea(users={'server-reader'})
    assert _run(tmp_path, _mint_args('--into', str(target)), forgeplace.Placement(str(target)), gitea) == 2
    assert 'exists; --rotate' in capsys.readouterr().err
    assert gitea.tokens == {}  # nothing minted
    assert target.read_text(encoding='utf-8') == 'old\n'
    rotated = _mint_args('--into', str(target), '--rotate')
    assert _run(tmp_path, rotated, forgeplace.Placement(str(target)), gitea) == 0
    assert target.read_text(encoding='utf-8') == 'secret-host-a\n'


def test_the_digest_covers_the_destination() -> None:
    plain = TokenRequest('server-reader', 'host-a', 'read:repository', rotate=False)
    here = TokenRequest('server-reader', 'host-a', 'read:repository', rotate=False,
                        into=forgeplace.Placement('/etc/a'))  # fmt: skip
    there = TokenRequest('server-reader', 'host-a', 'read:repository', rotate=False,
                         into=forgeplace.Placement('/etc/b'))  # fmt: skip
    wider = TokenRequest('server-reader', 'host-a', 'read:repository', rotate=False,
                         into=forgeplace.Placement('/etc/a', mode=0o644))  # fmt: skip
    assert len({plain.subject(), here.subject(), there.subject(), wider.subject()}) == 4


def test_a_credential_for_another_file_places_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / 'a.token'
    args = _mint_args('--into', str(target))
    credential = tmp_path / 'credential.json'
    credential.write_text('{}', encoding='utf-8')
    args.credential, args.subject = str(credential), False
    granted = TokenRequest('server-reader', 'host-a', 'read:repository', rotate=False,
                           into=forgeplace.Placement(str(tmp_path / 'b.token'))).subject()  # fmt: skip
    gitea = FakeGitea(users={'server-reader'})

    def admin(_r: object) -> GiteaCli:
        return cast('GiteaCli', gitea)

    into = forgeplace.Placement(str(target))
    assert forgeaccounts.run_verb(_role(tmp_path), args, lambda _a: _consent(granted), admin=admin, into=into) == 2
    assert 'another request' in capsys.readouterr().err
    assert not target.exists()


def test_a_store_form_writes_one_credential_line(tmp_path: Path) -> None:
    into = forgeplace.from_args(_mint_args('--into', str(tmp_path / 's'), '--form', 'store', '--host', 'g.test',
                                           '--owner', 'root:judge', '--file-mode', '0640'), lambda *_: '')  # fmt: skip
    assert into == forgeplace.Placement(str(tmp_path / 's'), 'root:judge', 0o640, 'store', 'g.test')
    owned: list[tuple[str, str]] = []
    assert into is not None
    said = forgeplace.place(into, 'forge-judge', 'tok', chown=lambda path, owner: owned.append((path, owner)))
    assert said == f'placed {tmp_path / "s"} for forge-judge'
    assert (tmp_path / 's').read_text(encoding='utf-8') == 'https://forge-judge:tok@g.test\n'
    assert [owner for _, owner in owned] == ['root:judge']
    with pytest.raises(ForgeRefused, match='--host'):
        forgeplace.from_args(_mint_args('--into', 'x', '--form', 'store'), lambda *_: '')


def test_into_role_reads_the_roles_declared_file(tmp_path: Path) -> None:
    asked: list[tuple[str, str | None]] = []

    def role_file(role: str, forge: str | None) -> str:
        asked.append((role, forge))
        return str(tmp_path / 'judge.token')

    into = forgeplace.from_args(_mint_args('--into-role', 'judge', '--forge', 'g.test'), role_file)
    assert into == forgeplace.Placement(str(tmp_path / 'judge.token'))
    assert asked == [('judge', 'g.test')]
    with pytest.raises(ForgeRefused, match='bare token'):
        forgeplace.from_args(_mint_args('--into-role', 'judge', '--form', 'store'), role_file)
    assert forgeplace.from_args(_mint_args(), role_file) is None  # PLANTED CONTROL: no option prints, as before


def test_a_failed_write_leaves_no_temporary(tmp_path: Path) -> None:
    def refuse(_path: str, _owner: str) -> None:
        msg = 'no such group'
        raise PermissionError(msg)

    with pytest.raises(PermissionError):
        forgeplace.place(forgeplace.Placement(str(tmp_path / 't'), 'root:nobody'), 'x', 'tok', chown=refuse)
    assert list(tmp_path.iterdir()) == []


def test_into_role_promote_replaces_only_its_forges_store_line(tmp_path: Path) -> None:
    store = tmp_path / 'promote.credentials'
    store.write_text('https://old-bot:old@g.test\nhttps://gh-bot:keep@github.test\n', encoding='utf-8')
    into = forgeplace.from_args(_mint_args('--into-role', 'promote', '--host', 'g.test'), lambda *_: str(store))
    assert into is not None
    assert into == forgeplace.Placement(str(store), '', 0o600, 'store', 'g.test')
    with pytest.raises(ForgeRefused, match='holds a line for g'):
        into.admits(rotate=False)
    into.admits(rotate=True)
    forgeplace.place(into, 'promote-bot', 'new', chown=lambda *_: None)
    assert store.read_text(encoding='utf-8') == 'https://gh-bot:keep@github.test\nhttps://promote-bot:new@g.test\n'
    assert forgeplace.store_logins(str(store)) == [('github.test', 'gh-bot'), ('g.test', 'promote-bot')]
    with pytest.raises(ForgeRefused, match='--host'):  # PLANTED CONTROL: a store line needs its forge
        forgeplace.from_args(_mint_args('--into-role', 'promote'), lambda *_: str(store))
    fresh = forgeplace.Placement(str(store), form='store', host='other.test')
    fresh.admits(rotate=False)  # a forge the store holds no line for needs no --rotate


def test_into_role_config_is_a_bare_token(tmp_path: Path) -> None:
    into = forgeplace.from_args(_mint_args('--into-role', 'config'), lambda *_: str(tmp_path / 'token'))
    assert into == forgeplace.Placement(str(tmp_path / 'token'))

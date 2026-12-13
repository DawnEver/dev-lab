"""``ops forge accounts audit [--retiring L]``: which login each role's token file is; refuse retiring a used one."""

from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from dev_lab.ops import forgeaccounts, forgeaudit
from tests.test_ops_forge_whoami import PLANTED_VALUE
from tests.test_ops_forge_whoami import _transport as _fake

if TYPE_CHECKING:
    from dev_lab.dev.forge import Transport
    from dev_lab.ops.config import OpsConfig


def _transport(login: str | None, readable: set[str], seen: list[dict[str, str]]) -> Transport:
    return cast('Transport', _fake(login, readable, seen))


def _config(tmp_path: Path, *, source: str = '', store: str = '', **tokens: dict[str, str]) -> OpsConfig:
    tables = {role: SimpleNamespace(tokens=tokens.get(role, {}), repos=()) if role in tokens else None
              for role in ('breakglass', 'probe', 'judge')}  # fmt: skip
    config_source = SimpleNamespace(source='https://g.test/owner/hosts.git', token_file=source) if source else None
    promote = SimpleNamespace(credentials=store) if store else None
    return cast('OpsConfig', SimpleNamespace(path=str(tmp_path / 'ops.toml'), config_source=config_source,
                                             promote=promote, **tables))  # fmt: skip


def _file(tmp_path: Path, name: str) -> str:
    path = tmp_path / name
    path.write_text(PLANTED_VALUE + '\n', encoding='utf-8')
    return str(path)


def _args(*extra: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    forgeaccounts.add_parser(parser.add_subparsers(dest='verb'))
    return parser.parse_args(['forge', 'accounts', 'audit', *extra])


def test_each_role_file_names_its_login_never_its_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path, judge={'g.test': _file(tmp_path, 'judge')}, probe={'g.test': _file(tmp_path, 'p')})
    assert forgeaudit.run(config, _args(), transport=_transport('old-bot', set(), [])) == 0
    out = capsys.readouterr().out
    assert f'g.test probe {tmp_path / "p"}: login old-bot' in out
    assert f'g.test judge {tmp_path / "judge"}: login old-bot' in out
    assert PLANTED_VALUE not in out


def test_retiring_a_login_a_file_still_uses_is_refused_naming_host_file_and_role(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path, judge={'g.test': _file(tmp_path, 'judge')})
    assert forgeaudit.run(config, _args('--retiring', 'old-bot'), transport=_transport('old-bot', set(), [])) == 2
    err = capsys.readouterr().err
    assert 'retiring old-bot: on host ' in err
    assert f'g.test judge {tmp_path / "judge"}: login old-bot' in err
    # PLANTED CONTROL: a login no file uses retires
    assert forgeaudit.run(config, _args('--retiring', 'other-bot'), transport=_transport('old-bot', set(), [])) == 0


def test_an_unreadable_file_blocks_a_retirement(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path, breakglass={'g.test': str(tmp_path / 'absent')})
    assert forgeaudit.run(config, _args('--retiring', 'old-bot'), transport=_transport('x', set(), [])) == 2
    assert 'unread' in capsys.readouterr().err


def test_the_config_token_and_the_promote_store_are_audited(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = tmp_path / 'promote.credentials'
    store.write_text(f'https://promote-bot:{PLANTED_VALUE}@g.test\nhttps://gh-bot:x@github.test\n', encoding='utf-8')
    config = _config(tmp_path, source=_file(tmp_path, 'forge-hosts-token'), store=str(store))
    assert forgeaudit.run(config, _args('--retiring', 'old-bot'), transport=_transport('old-bot', set(), [])) == 2
    said = capsys.readouterr()
    assert f'g.test config {tmp_path / "forge-hosts-token"}: login old-bot' in said.err  # the file that broke hosts
    assert f'g.test promote {store}: login promote-bot' in said.out
    assert f'github.test promote {store}: login gh-bot' in said.out
    assert PLANTED_VALUE not in said.out + said.err
    # PLANTED CONTROL: a store line's login blocks its own retirement
    assert forgeaudit.run(config, _args('--retiring', 'promote-bot'), transport=_transport('x', set(), [])) == 2
    assert 'login promote-bot' in capsys.readouterr().err


def _declared(config: OpsConfig, **accounts: str) -> OpsConfig:
    """*config* on the forge host: ``[ops.forge.accounts]`` declaring each login with its role."""
    forge = SimpleNamespace(accounts={login: {'role': role} for login, role in accounts.items()})
    return cast('OpsConfig', SimpleNamespace(**vars(config), forge=forge))


def test_the_standing_audit_finds_an_undeclared_login_with_the_door_and_never_an_unread_file(tmp_path: Path) -> None:
    config = _declared(_config(tmp_path, breakglass={'g.test': _file(tmp_path, 'glass')},
                               judge={'g.test': str(tmp_path / 'absent')}), **{'glass-bot': 'breakglass'})  # fmt: skip
    found = forgeaudit.findings(config, transport=_transport('old-bot', set(), []))
    by_role = {one.key.split('|')[2]: one for one in found}
    assert set(by_role) == {'breakglass'}  # PLANTED: the unread judge file is no standing alert (#1936)
    assert 'old-bot is not a declared breakglass account (glass-bot)' in by_role['breakglass'].mark
    assert '--into-role breakglass --rotate' in by_role['breakglass'].detail
    assert PLANTED_VALUE not in ''.join(one.detail + one.title for one in found)
    # PLANTED CONTROL: the declared login stands clean
    clean = _declared(_config(tmp_path, breakglass={'g.test': _file(tmp_path, 'glass')}), **{'old-bot': 'breakglass'})
    assert forgeaudit.findings(clean, transport=_transport('old-bot', set(), [])) == []


def test_a_login_the_forge_holds_disabled_is_a_finding_even_where_nothing_is_declared(tmp_path: Path) -> None:
    class _Disabled:
        def request(self, *_args: object, **_kw: object) -> None:
            pass

        def getresponse(self) -> object:
            return SimpleNamespace(status=200, read=lambda: b'{"login": "old-bot", "prohibit_login": true}')

        def close(self) -> None:
            pass

    config = cast('OpsConfig', SimpleNamespace(**vars(_config(tmp_path, probe={'g.test': _file(tmp_path, 'p')})),
                                               forge=None))  # fmt: skip
    (found,) = forgeaudit.findings(config, transport=cast('Transport', lambda _host, _timeout: _Disabled()))
    assert found.mark == 'login old-bot is DISABLED on the forge'
    assert '(DISABLED on the forge)' in found.detail

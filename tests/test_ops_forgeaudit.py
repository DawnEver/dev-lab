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


def _config(tmp_path: Path, **tokens: dict[str, str]) -> OpsConfig:
    tables = {role: SimpleNamespace(tokens=tokens.get(role, {}), repos=()) if role in tokens else None
              for role in ('breakglass', 'probe', 'judge')}  # fmt: skip
    return cast('OpsConfig', SimpleNamespace(path=str(tmp_path / 'ops.toml'), **tables))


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

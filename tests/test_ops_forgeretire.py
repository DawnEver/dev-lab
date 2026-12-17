"""``ops forge account retire --login L`` (PROPOSED): refused while a token file here still is L, with the evidence."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from dev_lab.ops import forgeaccounts, forgeretire
from dev_lab.ops.consent.actions import ACTIONS, STANDING
from dev_lab.ops.forgeaudit import Holding
from dev_lab.ops.giteaadmin import Forge, ForgeRefused


class _Gitea:
    def __init__(self, *users: str) -> None:
        self.users, self.calls = set(users), []

    def user_exists(self, login: str) -> bool:
        return login in self.users

    def api(self, method: str, path: str, *, body: Mapping[str, Any] | None = None) -> tuple[int, Any]:
        self.calls.append((method, path, dict(body or {})))
        return 200, {}

    def close(self) -> None:
        pass


def _role(tmp_path: Path, **accounts: Mapping[str, Any]) -> Forge:
    return Forge(api='http://127.0.0.1:3000', admin='site-admin', accounts=accounts, log=str(tmp_path / 'a.jsonl'))


def _spent(seen: list[str]) -> Callable[[object, str], None]:
    return lambda _credential, subject: seen.append(subject)


HELD = [Holding('config', 'g.test', '/etc/dev-lab-ops/forge-token', 'old-bot')]


def test_retire_is_a_single_use_consent_row_read_by_its_subject() -> None:
    row = ACTIONS[forgeretire.ACTION]
    assert row.reads == ('forge', 'account', 'retire')


def test_a_login_a_token_file_still_is_is_refused_before_the_consent_naming_the_file(tmp_path: Path) -> None:
    gitea, spent = _Gitea('old-bot'), []
    with pytest.raises(ForgeRefused, match='still uses it or is unread') as refused:
        forgeretire.retire(_role(tmp_path), gitea, forgeretire.RetireRequest('old-bot'), found=HELD,
                           redeem=_spent(spent), credential={}, by='ops')  # fmt: skip
    assert 'g.test config /etc/dev-lab-ops/forge-token: login old-bot' in str(refused.value)
    assert '--into-role ROLE --rotate' in str(refused.value)
    assert (spent, gitea.calls) == ([], [])


def test_a_login_still_declared_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ForgeRefused, match=r'still declared in \[ops.forge.accounts\]'):
        forgeretire.standing(_role(tmp_path, **{'old-bot': {'role': 'read'}}), _Gitea('old-bot'), 'old-bot', [])


def test_an_unused_undeclared_login_is_prohibited_once_consented_and_audited(tmp_path: Path) -> None:
    """PLANTED CONTROL: with no file on it and no declaration, the retire runs."""
    gitea, spent = _Gitea('old-bot'), []
    request = forgeretire.RetireRequest('old-bot')
    said = forgeretire.retire(_role(tmp_path), gitea, request, found=[Holding('judge', 'g.test', '/j', 'new-bot')],
                              redeem=_spent(spent), credential={}, by='ops')  # fmt: skip
    assert said == 'retired old-bot: its login is prohibited on this forge'
    assert spent == [request.subject()]
    assert gitea.calls == [('PATCH', '/admin/users/old-bot',
                            {'login_name': 'old-bot', 'source_id': 0, 'prohibit_login': True})]  # fmt: skip
    assert '"login": "old-bot"' in (tmp_path / 'a.jsonl').read_text(encoding='utf-8')


def test_the_subject_read_says_the_standing_refusal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    parser = argparse.ArgumentParser()
    forgeaccounts.add_parser(parser.add_subparsers(dest='verb'))
    args = parser.parse_args(['forge', 'account', 'retire', '--login', 'old-bot', '--subject'])
    source = SimpleNamespace(source='https://g.test/o/h.git', token_file=str(tmp_path / 'absent'))
    config = cast('Any', SimpleNamespace(path='ops.toml', forge=_role(tmp_path), breakglass=None, probe=None,
                                         judge=None, promote=None, config_source=source))  # fmt: skip
    assert forgeretire.run(config, args, lambda: _spent([]), admin=lambda _role: _Gitea('old-bot')) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f'{STANDING}retiring old-bot: a token file on this host still uses it or is unread')
    assert out[1] == forgeretire.RetireRequest('old-bot').subject()

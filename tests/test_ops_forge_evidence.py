"""A refused break-glass git call carries its evidence: the forge's own words, who the token is, and the door.

Incident 2026-12-12: a refused break-glass push said only "failed to push some refs", and the gap was filled by a
guess (a team whitelist) that sent the user to change forge settings; the cause was a token of a retired account.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import git_out

from dev_lab.ops.breakglassforge import fast_forward, token_evidence

if TYPE_CHECKING:
    from dev_lab.dev.forge import Transport

PLANTED_VALUE = 'gitea' + 'EVIDENCE' * 5  # a token-shaped value, built so no scanner reads a literal
URL = 'https://gitea.example.test/owner/alpha.git'


class _Answer:
    def __init__(self, status: int, body: object) -> None:
        self.status, self._body = status, json.dumps(body).encode()

    def read(self) -> bytes:
        return self._body


class _Gitea:
    """A Gitea answering ``/api/v1/user`` with *status* and *user*; it records the Authorization it was shown."""

    def __init__(self, status: int, user: dict[str, object], seen: list[str]) -> None:
        self.status, self.user, self.seen = status, user, seen

    def request(self, _method: str, _path: str, headers: dict[str, str]) -> None:
        self.seen.append(headers['Authorization'])

    def getresponse(self) -> _Answer:
        return _Answer(self.status, self.user if self.status == 200 else {'message': 'user is prohibited from login'})

    def close(self) -> None:
        pass


def _transport(status: int, **user: object) -> tuple[Transport, list[str]]:
    seen: list[str] = []
    return cast('Transport', lambda _host, _timeout: _Gitea(status, user, seen)), seen


def test_a_refused_token_names_the_disabled_account_and_the_re_place_door() -> None:
    transport, seen = _transport(403)
    said = token_evidence(URL, PLANTED_VALUE, declared=('glass-bot',), transport=transport)
    assert 'REFUSED by the forge' in said
    assert '403' in said
    assert '--into-role breakglass --rotate' in said
    assert '--login glass-bot' in said
    assert seen == [f'token {PLANTED_VALUE}']  # presented ...
    assert PLANTED_VALUE not in said  # ... never said


def test_a_disabled_or_undeclared_login_is_named_with_the_re_place_door() -> None:
    disabled, _ = _transport(200, login='glass-bot', active=True, prohibit_login=True)
    said = token_evidence(URL, PLANTED_VALUE, declared=('glass-bot',), transport=disabled)
    assert 'authenticates as glass-bot, which the forge holds DISABLED' in said
    assert '--into-role breakglass --rotate' in said
    retired, _ = _transport(200, login='old-glass', active=True)
    said = token_evidence(URL, PLANTED_VALUE, declared=('glass-bot',), transport=retired)
    assert 'authenticates as old-glass, NOT a declared break-glass login (glass-bot)' in said
    assert '--into-role breakglass --rotate' in said


def test_the_declared_live_login_points_at_the_protection_door_not_at_the_token() -> None:
    """PLANTED CONTROL: the right login sends the reader to the protection declaration, not to a new token."""
    right, _ = _transport(200, login='glass-bot', active=True)
    said = token_evidence(URL, PLANTED_VALUE, declared=('glass-bot',), transport=right)
    assert 'authenticates as glass-bot, enabled and declared for break-glass' in said
    assert 'forge protect apply' in said
    assert '--rotate' not in said
    unjudged = token_evidence(URL, PLANTED_VALUE, declared=None, transport=right)
    assert 'enabled (no declaration here)' in unjudged


def test_an_unreachable_forge_says_so_and_names_whoami() -> None:
    def down(_host: str, _timeout: float) -> _Gitea:
        unreached = 'connection refused'
        raise OSError(unreached)

    said = token_evidence(URL, PLANTED_VALUE, declared=('glass-bot',), transport=cast('Transport', down))
    assert 'could not be read (connection refused)' in said
    assert 'forge token whoami --role breakglass' in said


def test_a_push_the_forge_refuses_carries_its_remote_words_and_the_evidence(tmp_path: Path) -> None:
    """Against a real bare repository whose pre-receive refuses: the whole stderr, on one line, and the evidence."""
    bare, work = clone_pair(tmp_path)
    tip = advance(work, 'integrate/main', 'i1.txt', 'i\n')
    hook = bare / 'hooks' / 'pre-receive'
    hook.write_text('#!/bin/sh\necho "user old-glass is prohibited from login" >&2\nexit 1\n', encoding='utf-8')
    hook.chmod(0o755)
    old = git_out(bare, 'rev-parse', 'main')
    with pytest.raises(OSError, match='main did not take') as refused:
        fast_forward(bare.as_uri(), '', 'main', 'integrate/main', tip, evidence=lambda: 'EVIDENCE-LINE')
    said = str(refused.value)
    assert '\n' not in said  # one line: the PR's NOT MERGED cause keeps its first line only
    assert 'user old-glass is prohibited from login' in said  # the forge's own words, never cut away
    assert 'failed to push some refs' in said
    assert said.endswith('; EVIDENCE-LINE')
    assert git_out(bare, 'rev-parse', 'main') == old

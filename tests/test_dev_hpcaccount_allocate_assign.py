"""``allocate --assign <account>=<task>``: the integrator assigns a research account to a task (#705).

PLANTED CONTROL: a record written without ``--assign`` carries no ``accounts``; ``--clear`` removes the record.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev_lab.dev.forge import Forge
from dev_lab.dev.forgehome import home
from dev_lab.dev.hpcaccount import allocate as allocating


class _Store:
    def __init__(self) -> None:
        self.text: str | None = None

    def read(self) -> str | None:
        return self.text

    def write(self, text: str) -> None:
        self.text = text

    def clear(self) -> None:
        self.text = None


class _Client:
    """One repo's forge: PR ``n`` there has the head ``pr/<repo>-<n>``; PR 404 is unreadable."""

    def __init__(self, forge: Forge) -> None:
        self.forge = forge

    def pr_view(self, number: int) -> SimpleNamespace:
        if number == 404:
            msg = 'no such pull request'
            raise OSError(msg)
        return SimpleNamespace(head=f'pr/{self.forge.repo}-{number}')


#: The family layer's catalogue: ``alias`` is its name of Repo-B, and it names no ``typo``.
CATALOGUE = {
    'family_repos': {
        'alias': {'remote': 'https://forge.example.org/o/Repo-B.git'},
        'repo-c': {'remote': 'https://forge.example.org/o/repo-c.git'},
    }
}


def _client_for(root: Path, *, repo: str = '', live: Mapping[str, object] | None = None) -> _Client:
    """The checkout is repo-a; with no *live* the machine file alone is read, which holds no catalogue."""
    return _Client(home(root, Forge('forge.example.org', 'o', 'repo-a'), live or {}, repo=repo).forge)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    held = _Store()
    monkeypatch.setattr(allocating, 'allocation_store', lambda: held)
    monkeypatch.setattr(allocating, 'client_for', _client_for)
    monkeypatch.setattr(allocating, 'section', lambda name: CATALOGUE[name])
    return held


UNTIL = ['--until', '2099-01-01T00:00Z']


def test_a_claim_names_a_repo_and_its_pr_is_read_there(store: _Store, capsys: pytest.CaptureFixture[str]) -> None:
    words = ['acct1/repo-c=#7', '/alias=#8', 'acct1=none', '#9']
    assert allocating.allocate([*UNTIL, '--claims', *words]) == 0
    assert json.loads(store.text or '{}')['claims']['refs'] == {
        'acct1/repo-c': ['pr/repo-c-7'],
        '*/repo-b': ['pr/Repo-B-8'],
        'acct1': ['none'],
        '*': ['pr/repo-a-9'],
    }
    said = capsys.readouterr().err
    assert '#8 is pr/Repo-B-8 of o/Repo-B' in said
    assert '#9 is pr/repo-a-9 of o/repo-a' in said, 'a PR with no repo is read in this checkout, and said so'


def test_show_prints_the_claims_in_force_with_their_end(store: _Store, capsys: pytest.CaptureFixture[str]) -> None:
    assert allocating.allocate([*UNTIL, '--claims', 'acct1/repo-c=none']) == 0
    capsys.readouterr()
    assert allocating.allocate(['--show']) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown['claims'] == {'until': '2099-01-01T00:00:00+00:00', 'refs': {'acct1/repo-c': ['none']}}
    # PLANTED CONTROL: once they end, they are no longer shown.
    store.text = (store.text or '').replace('2099', '2001')
    assert allocating.allocate(['--show']) == 0
    assert 'acct1/repo-c' not in capsys.readouterr().out


@pytest.mark.parametrize(
    ('words', 'why'),
    [
        (['/typo=none'], 'name one of alias, repo-c'),
        (['/typo=#7'], 'name one of alias, repo-c'),
        (['/repo-c=#404'], '/repo-c=<branch>'),
        (['#404'], 'no such pull request'),
        (['acct1=none', 'acct1=main'], 'stands alone'),
        (['/alias=none', '/repo-b=main'], 'stands alone'),
    ],
)
def test_a_claim_no_forge_answers_or_none_beside_a_branch_is_refused(
    store: _Store, capsys: pytest.CaptureFixture[str], words: list[str], why: str
) -> None:
    with pytest.raises(SystemExit):
        allocating.allocate([*UNTIL, '--claims', *words])
    assert why in capsys.readouterr().err
    assert store.text is None, 'nothing is written'


def test_assign_writes_the_accounts_map_shows_it_and_clear_removes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _Store()
    monkeypatch.setattr(allocating, 'allocation_store', lambda: store)
    assert (
        allocating.allocate(['--assign', 'rsa1=toolchain', '--assign', 'rsa1=ingest', '--assign', 'rsa2=toolchain'])
        == 0
    )
    assert store.text is not None
    record = json.loads(store.text)
    assert record['accounts'] == {'rsa1': ['ingest', 'toolchain'], 'rsa2': ['toolchain']}, 'many-to-many (2026-12-20)'
    assert 'expires' not in record, 'no --until: the allocation holds until --clear'
    assert allocating.allocate(['--show']) == 0
    assert allocating.allocate(['--clear']) == 0
    assert store.text is None
    assert allocating.allocate(['--until', '2099-01-01T00:00Z', 'a=1/2']) == 0
    assert 'accounts' not in json.loads(store.text or '{}'), 'PLANTED CONTROL: no --assign, no accounts'


def test_claims_end_alone_and_no_other_write_drops_them(store: _Store) -> None:
    """User ruling 2026-12-23. PLANTED CONTROL: the assignment made before stays, with no expiry of its own."""
    assert allocating.allocate(['--assign', 'rsa1=toolchain']) == 0
    assert allocating.allocate(['--until', '2099-01-01T00:00Z', '--claims', 'integrate/main', 'v2=#39']) == 0
    record = json.loads(store.text or '{}')
    assert record['claims']['refs'] == {'*': ['integrate/main'], 'v2': ['pr/repo-a-39']}
    assert record['accounts'] == {'rsa1': ['toolchain']}
    assert 'expires' not in record, '--until ends the claims, never the assignments beside them'
    assert allocating.allocate(['--assign', 'rsa2=toolchain']) == 0
    assert json.loads(store.text or '{}')['claims'] == record['claims'], 'another write keeps them'
    assert allocating.allocate(['--claims']) == 0
    assert 'claims' not in json.loads(store.text or '{}'), 'with no word they end now'
    assert set(json.loads(store.text or '{}')['accounts']) == {'rsa1', 'rsa2'}


@pytest.mark.parametrize(
    ('argv', 'why'),
    [
        (['--claims', 'integrate/main'], 'name its end with --until'),
        (['--until', '2099-01-01T00:00Z', '--claims', 'a', '--assign', 'r=t'], 'written alone'),
        (['--until', '2099-01-01T00:00Z', '--claims', '=a'], 'write each claim'),
        (['--until', '2000-01-01T00:00Z', '--claims', 'a'], 'already past'),
    ],
)
def test_a_narrowing_without_an_end_or_beside_another_write_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str], why: str
) -> None:
    store = _Store()
    monkeypatch.setattr(allocating, 'allocation_store', lambda: store)
    with pytest.raises(SystemExit):
        allocating.allocate(argv)
    assert why in capsys.readouterr().err
    assert store.text is None, 'nothing is written'

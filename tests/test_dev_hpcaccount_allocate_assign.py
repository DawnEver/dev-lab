"""``allocate --assign <account>=<task>``: the integrator assigns a research account to a task (#705).

PLANTED CONTROL: a record written without ``--assign`` carries no ``accounts``; ``--clear`` removes the record.
"""

from __future__ import annotations

import json

import pytest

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


def test_claims_end_alone_and_no_other_write_drops_them(monkeypatch: pytest.MonkeyPatch) -> None:
    """User ruling 2026-12-23. PLANTED CONTROL: the assignment made before stays, with no expiry of its own."""
    store = _Store()
    monkeypatch.setattr(allocating, 'allocation_store', lambda: store)
    monkeypatch.setattr(allocating, 'branch_of', lambda number: f'pr/task{number}/integration')
    assert allocating.allocate(['--assign', 'rsa1=toolchain']) == 0
    assert allocating.allocate(['--until', '2099-01-01T00:00Z', '--claims', 'integrate/main', 'v2=#39']) == 0
    record = json.loads(store.text or '{}')
    assert record['claims']['refs'] == {'*': ['integrate/main'], 'v2': ['pr/task39/integration']}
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

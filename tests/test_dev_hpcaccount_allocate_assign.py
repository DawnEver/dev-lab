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
    assert allocating.allocate(['--until', '2099-01-01T00:00Z', '--assign', 'rsa1=toolchain']) == 0
    assert store.text is not None
    assert json.loads(store.text)['accounts'] == {'rsa1': 'toolchain'}
    assert allocating.allocate(['--show']) == 0
    assert allocating.allocate(['--clear']) == 0
    assert store.text is None
    assert allocating.allocate(['--until', '2099-01-01T00:00Z', 'a=1/2']) == 0
    assert 'accounts' not in json.loads(store.text or '{}'), 'PLANTED CONTROL: no --assign, no accounts'

"""A failed bootstrap sync ENDS on one refusal naming uv's cause and the door, never on uv's warning (2026-12-05)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import _dep_bootstrap, _dep_network, _dep_project, _dep_python
from dev_lab.dev.netverb import Attempt, Diagnosis, Report

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_UV_SAID = 'warning: Failed to bytecode-compile Python file in: .venv\n  Caused by: received: ""\n'


def test_a_failed_resolving_child_leaves_its_last_line(monkeypatch: pytest.MonkeyPatch) -> None:
    tried = (Attempt(1, 2, _UV_SAID, Diagnosis.UNCLASSIFIED),)
    failed = Report(argv=('uv', 'sync'), attempts=tried, allowed_attempts=1)
    monkeypatch.setattr(_dep_network, 'run_network_verb', lambda *_a, **_k: failed)
    code = _dep_network.run_change(['uv', 'sync'], run=lambda *_a, **_k: None, timeout=1, cwd=None, environment=None)
    assert code == 2
    assert _dep_network.failure_line() == 'Caused by: received: ""'


def test_a_failed_sync_ends_on_one_refusal_and_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_dep_bootstrap, 'publish_built', lambda *_a, **_k: 0)
    monkeypatch.setattr(_dep_project, 'name_a_stale_lock', lambda *_a, **_k: None)
    monkeypatch.setattr(_dep_python, 'name_an_unfit_python', lambda *_a, **_k: None)
    monkeypatch.setattr(_dep_bootstrap, 'failure_line', lambda: 'error: Failed to bytecode-compile Python file')
    prefix = tmp_path / '.venv-new'
    code = _dep_bootstrap.settle(
        tmp_path, prefix, tmp_path / '.venv', ['uv', 'sync'], 2, dry_run=False, relocked=False, python='py',
        run=lambda *_a, **_k: None, environment={}, census=None,  # type: ignore[arg-type]
    )  # fmt: skip
    assert code == 2
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last.startswith('REFUSED: uv sync exited 2')
    assert 'cause: error: Failed to bytecode-compile Python file' in last
    assert 'door: re-run `dep --bootstrap' in last
    assert 'endpoint-protection exclusion' in last


def test_another_cause_names_its_own_door(tmp_path: Path) -> None:
    """PLANTED CONTROL: the refusal is the failure's alone; another cause names its own door."""
    said = _dep_bootstrap.sync_refusal(tmp_path, tmp_path / 'p', 1, 'error: No solution found')
    assert 'endpoint-protection' not in said
    assert 'fix the cause uv named above' in said

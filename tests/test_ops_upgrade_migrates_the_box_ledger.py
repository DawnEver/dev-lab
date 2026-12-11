"""An upgrade or install migrates the box ledger itself (LEDGER-MIGRATES-ON-INSTALL).

THE INCIDENT, 2026-12-07: after the 2026-11-26 upgrade the forge supervisor (root) found its ledger at schema
version 0 under a lab-commons writing 1 and refused every cycle for 10.8 days. The upgrade now migrates through
the one step (:func:`dev_lab.dev.boxmigrate.migrate`) and fails loudly when it cannot; ``ops install`` names it
as a live step before any unit is (re)started.
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from pathlib import Path

import pytest
from _ops_fixtures import config, unstaged
from test_ops_upgrade_installs_the_locked_family import LOCK, OLD, TIP, _config

from dev_lab.dev import boxmigrate
from dev_lab.ops import upgrade
from dev_lab.ops.install import install


def _run(host: object, calls: list[str]) -> tuple[int, str]:
    commits = iter([OLD, TIP])

    def install_(_argv: Sequence[str]) -> tuple[int, str]:
        calls.append('install')
        return 0, ''

    return upgrade.run(
        host,  # type: ignore[arg-type]
        install=install_,
        probe=lambda argv: (0, next(commits, TIP)) if '-c' in argv and 'direct_url' in argv[-1] else (0, ''),
        fetch=lambda _source, _ref: (TIP, LOCK),
        follow=lambda _c, _p: '',
        stage=unstaged,
    )


def test_the_upgrade_migrates_the_ledger_with_the_new_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    host = _config(tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(boxmigrate, 'migrate', lambda python: (calls.append(f'migrate {python}'), 0)[1])
    code, said = _run(host, calls)
    assert code == 0, said
    assert calls == ['install', f'migrate {host.python}']


def test_a_failed_migration_fails_the_upgrade_naming_its_rerun(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    host = _config(tmp_path)
    monkeypatch.setattr(boxmigrate, 'migrate', lambda _python: 3)
    code, said = _run(host, [])
    assert code == 3
    assert 'box ledger migration FAILED' in said
    assert ' '.join(boxmigrate.command(host.python)) in said


def test_install_names_the_migration_before_any_unit_starts(tmp_path: Path) -> None:
    host = config(tmp_path, ['https://forge.example/owner/alpha.git'])
    steps = install(host, tmp_path / 'root').next_steps
    migration = shlex.join(boxmigrate.command(host.python))
    assert migration in steps
    starts = [i for i, step in enumerate(steps) if 'systemctl' in step and ('start' in step or '--now' in step)]
    assert all(steps.index(migration) < i for i in starts)

"""A run that cannot advance is not marked reached.

Measured 2026-12-01 on a cluster account, every stuck cargo run's
file read 0 h old each tick with its jobs gone, so retention's min_age was fed by the tick's own writes.
"""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from lab_commons.config import CONFIG_ENV

from dev_lab.dev import _forgeserve_advance, forgerun, forgerunstate

SHA = 'c' * 40


def _advance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, step: object) -> float:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'config.toml'))
    run = forgerunstate.Run('https://f/o/r.git', SHA, 'main', 'c', 'o', 'm l h', phase='submitted', job_ids=('1',))
    path = forgerunstate.save(run)
    os.utime(path, (1.0, 1.0))
    monkeypatch.setattr(forgerun, 'advance', step)
    monkeypatch.setattr(_forgeserve_advance, 'forge_now', lambda _c: __import__('datetime').datetime.now())
    _forgeserve_advance.advance_runs(
        tmp_path, [run], client=lambda _r: cast(Any, SimpleNamespace(whoami=lambda: 'me')), machine='m', seat=None,
        lease=timedelta(hours=1), slurm=cast(Any, object()), why='', say=lambda _l: None, alarm=lambda _a: None,
    )  # fmt: skip
    return path.stat().st_mtime


def test_a_run_that_cannot_advance_keeps_its_mtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def stuck(*_a: object, **_k: object) -> None:
        msg = "an entry part's collected item names no 'node'"
        raise ValueError(msg)

    assert _advance(monkeypatch, tmp_path, stuck) == 1.0


def test_planted_control_an_advanced_run_is_marked_reached(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert _advance(monkeypatch, tmp_path, lambda _root, run, **_k: run) > 1.0

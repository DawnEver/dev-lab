"""WHICH FAILED RUNS KEEP THEIR TREE -- the ``failed_keep`` window of retention (ruled 30 days, v1 #1 61252).

A passed run's tree goes once its parts finished (:mod:`dev_lab.dev.retentionplan`, ``tree-not-in-flight``); a run
whose recorded part concluded FAIL keeps its tree and its state -- the state is what says it failed -- for the window
after its last touch, so its failure can be diagnosed where it ran.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from lab_commons.hpc.testcells import TestCell, conclude
from lab_commons.outcomes import Conclusion

__all__ = ['failed_shas']


def failed_shas(ci: Path, keep: timedelta, *, now: datetime) -> set[str]:
    """The ``runs/<sha>`` under *ci* a recorded part of which concluded FAIL, its state touched within *keep*."""
    runs = sorted((ci / 'runs').iterdir()) if (ci / 'runs').is_dir() else []
    out: set[str] = set()
    for run in runs:
        for state in sorted(run.glob('*/state.json')):
            try:
                read: dict[str, Any] = json.loads(state.read_text(encoding='utf-8'))
                record: dict[str, Any] = read.get('record') or {}
                plains: dict[str, dict[str, Any]] = record.get('cells') or {}
                cells = [TestCell.from_plain(plain) for plain in plains.values()]
                touched = datetime.fromtimestamp(state.stat().st_mtime, UTC)
            except OSError, ValueError, AttributeError, KeyError:
                continue
            if cells and conclude(cells) is Conclusion.FAIL and now - touched < keep:
                out.add(run.name)
    return out


# ORIGINAL: 2026-11-30, a failed run's tree kept the ruled 30 days (v1 #1 61252)
__provenance__ = ('original',)

"""A run file is live only while the queue proves it.

Measured 2026-12-01 on a verification account, a retired repo's
run file 150 h old, its 32 jobs long gone, kept a 926 k-file run "in flight" and retention deleted nothing.

"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from dev_lab.dev.retentionqueue import live_run_files, queued_ids

NOW = datetime(2026, 12, 1, tzinfo=UTC)
SHA = 'a' * 40


def _file(store: Path, sha: str, phase: str, jobs: list[str], hours: float) -> Path:
    store.mkdir(parents=True, exist_ok=True)
    path = store / f'0a8e97f67747-{sha}-base-full.json'
    path.write_text(json.dumps({'sha': sha, 'phase': phase, 'job_ids': jobs}), encoding='utf-8')
    stamp = NOW.timestamp() - hours * 3600
    os.utime(path, (stamp, stamp))
    return path


def test_a_run_file_whose_jobs_are_all_gone_is_stale(tmp_path: Path) -> None:
    path = _file(tmp_path, SHA, 'submitted', ['8125770', '8125772'], 150)
    assert live_run_files(tmp_path, queued=set(), now=NOW, bound=6 * 3600) == (set(), [path])


def test_a_run_file_with_a_queued_job_is_live(tmp_path: Path) -> None:
    _file(tmp_path, SHA, 'submitted', ['1', '8125772'], 0)
    assert live_run_files(tmp_path, queued={'8125772'}, now=NOW, bound=6 * 3600) == ({SHA}, [])


def test_a_young_run_file_before_its_submit_is_live_an_old_one_is_stale(tmp_path: Path) -> None:
    young = _file(tmp_path / 'y', SHA, 'submitting', [], 1)
    old = _file(tmp_path / 'o', SHA, 'claimed', [], 134)
    assert live_run_files(young.parent, queued=set(), now=NOW, bound=6 * 3600) == ({SHA}, [])
    assert live_run_files(old.parent, queued=set(), now=NOW, bound=6 * 3600) == (set(), [old])


def test_a_young_run_file_whose_prep_just_ended_is_live(tmp_path: Path) -> None:
    """Its prep job left the queue; the next tick plans its round 0 from the prep's output: not stale yet."""
    _file(tmp_path, SHA, 'submitted', ['8630632'], 0.5)
    assert live_run_files(tmp_path, queued=set(), now=NOW, bound=6 * 3600) == ({SHA}, [])


def test_an_unread_queue_keeps_every_run_file_live(tmp_path: Path) -> None:
    _file(tmp_path, SHA, 'submitted', ['1'], 150)
    assert live_run_files(tmp_path, queued=None, now=NOW, bound=6 * 3600) == ({SHA}, [])


def test_queued_ids_reads_array_tasks_as_their_job() -> None:
    class Done:
        returncode, stdout = 0, '8125770\n8125772_[1-4]\n8125773_2\n'

    assert queued_ids(lambda *_a, **_k: Done()) == {'8125770', '8125772', '8125773'}

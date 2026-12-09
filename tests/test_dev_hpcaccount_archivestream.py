"""The account half of ``hpcaccount archive-clean``: every file named by a lock, or the rest declared regenerable.

User ruling 2026-12-03 (option \u7532): Oracle holds lock-named objects only, so the release is proved by sha256
against the family's declared locks, not by an archive. The planted control: an unpublished file refuses, named,
with both doors.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev.hpcaccount import archivestream


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home holding ``work/data``: a published curve and a solver scratch file."""
    data = tmp_path / 'home' / 'work' / 'data'
    (data / 'deep').mkdir(parents=True)
    (data / 'curve.csv').write_bytes(b'1,2,3\n')
    (data / 'deep' / 'scratch.bin').write_bytes(b'regenerable')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    return tmp_path / 'home'


def test_every_file_named_by_a_lock_is_released(home: Path) -> None:
    said: list[str] = []
    spec = {'path': 'work/data', 'locked': [_sha(b'1,2,3\n'), _sha(b'regenerable')], 'regenerable': ''}
    verdict = archivestream.release(spec, said.append)
    assert verdict['verdict'] == 'released'
    assert (verdict['parent'], verdict['name']) == (str(home / 'work'), 'data')
    assert (verdict['published'], verdict['regenerable']) == (2, 0)


@pytest.mark.usefixtures('home')
def test_planted_control_an_unpublished_file_refuses_naming_it_and_both_doors() -> None:
    spec = {'path': 'work/data', 'locked': [_sha(b'1,2,3\n')], 'regenerable': ''}
    with pytest.raises(archivestream.Refused) as refused:
        archivestream.release(spec, print)
    words = str(refused.value)
    assert 'deep/scratch.bin' in words
    assert 'curve.csv' not in words, 'a published file is not named'
    assert 'baselines put' in words
    assert '--lock' in words
    assert "--regenerable '<why>'" in words


@pytest.mark.usefixtures('home')
def test_the_rest_declared_regenerable_is_released_and_its_reason_said() -> None:
    said: list[str] = []
    spec = {'path': 'work/data', 'locked': [_sha(b'1,2,3\n')], 'regenerable': 'solver scratch, rerun from case'}
    verdict = archivestream.release(spec, said.append)
    assert (verdict['published'], verdict['regenerable']) == (1, 1)
    assert 'solver scratch, rerun from case' in said[-1]


@pytest.mark.usefixtures('home')
def test_a_missing_directory_refuses() -> None:
    with pytest.raises(archivestream.Refused, match='not a directory'):
        archivestream.release({'path': 'work/none', 'locked': [], 'regenerable': 'x'}, print)


def test_the_streamed_file_runs_alone_and_ends_with_its_verdict(home: Path) -> None:
    """Streamed as the workstation streams it: ``python - <spec>``, isolated, nothing of dev-lab importable."""
    source = Path(archivestream.__file__).read_text(encoding='utf-8')
    imported = {
        alias.name.split('.')[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(node.module or '')])
    }
    assert imported <= set(sys.stdlib_module_names) | {'__future__'}, imported
    env = {**os.environ, 'HOME': str(home), 'USERPROFILE': str(home)}
    spec = {'path': 'work/data', 'locked': [], 'regenerable': ''}
    done = subprocess.run(
        [sys.executable, '-I', '-', json.dumps(spec)], input=source, capture_output=True, text=True,
        encoding='utf-8', env=env, check=True,
    )  # fmt: skip
    head, _, verdict = done.stdout.strip().splitlines()[-1].partition(' ')
    assert head + ' ' == archivestream.VERDICT
    assert json.loads(verdict)['verdict'] == 'refused'

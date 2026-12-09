"""The vocabulary of MANY commits in ONE git process, answering as ``vocabulary_at`` / ``declared_at`` do."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from lab_commons.hpc.needsets import declared_at, vocabulary_at

from dev_lab.dev import vocabularies

_GIT = shutil.which('git') or 'git'
_DECLARED = '[tool.lab_commons.tests]\nresources = ["jmag", "gpu"]\nscarce = ["jmag"]\n'


def _commit(root: Path, files: dict[str, str]) -> str:
    def git(*args: str) -> str:
        done = subprocess.run([_GIT, '-C', str(root), '-c', 'user.email=t@t', '-c', 'user.name=t', *args],
                              capture_output=True, text=True, encoding='utf-8', check=True, timeout=60)  # fmt: skip
        return done.stdout.strip()

    if not (root / '.git').exists():
        git('init', '-q')
    for rel, text in files.items():
        (root / rel).write_text(text, encoding='utf-8')
    git('add', '-A')
    git('commit', '-q', '--allow-empty', '-m', 'c')
    return git('rev-parse', 'HEAD')


def test_every_shas_vocabulary_is_read_in_one_git_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A consumer 2026-12-03: two git spawns per served sha (~1.4 s each sha on Windows) for the same answer.

    PLANTED CONTROL: each answer equals lab-commons' own reading -- a declaring sha, one with no table, one with no
    pyproject at all, and one whose declaration is refused.
    """
    root = tmp_path / 'r'
    root.mkdir()
    bare = _commit(root, {'README': 'x'})
    plain = _commit(root, {'pyproject.toml': '[project]\nname = "p"\n'})
    declaring = _commit(root, {'pyproject.toml': _DECLARED})
    broken = _commit(root, {'pyproject.toml': '[tool.lab_commons.tests]\nresources = "jmag"\n'})
    shas = [bare, plain, declaring, broken]
    spawned: list[object] = []
    real = subprocess.run

    def counted(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401 -- subprocess.run's own signature
        spawned.append(args[0])
        return real(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, 'run', counted)
        vocabularies.prefetch(root, shas)
        answers = [vocabularies.declared(root, sha) for sha in shas]
    assert len(spawned) == 1, spawned
    assert answers == [declared_at(root, sha) for sha in shas]
    assert vocabularies.vocabulary(root, declaring) == vocabulary_at(root, declaring)
    assert answers[3][1], 'the refused declaration names why'

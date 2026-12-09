"""RETIRED-TABLE: a forge verb in a repo whose pyproject keeps a retired table is a named wall, not a traceback.

numerics-lab, 2026-12-06: ``forge pr view 161`` died on a raw ``RetiredTable`` traceback because its pyproject still
declared ``[tool.lab_commons.doors]``. The forge boundary now says one line naming the cause, the file and the
rename door, and exits non-zero.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import forgecli, forgeissuepr
from dev_lab.dev.family import declared_table


def _repo(root: Path) -> Path:
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(root)], check=True)
    (root / 'pyproject.toml').write_text('[tool.lab_commons.doors]\nX = "y"\n', encoding='utf-8')
    return root


def test_a_retired_table_is_one_refusal_line_naming_file_and_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path)
    monkeypatch.chdir(root)

    def crash(_args: list[str]) -> int:
        declared_table({'tool': {'lab_commons': {'doors': {}}}}, 'doors')
        return 0

    monkeypatch.setattr(forgeissuepr, 'issue_and_pr', crash)
    assert forgecli.main(['pr', 'view', '161']) == 2
    err = capsys.readouterr().err
    assert 'Traceback' not in err
    want = (
        f'RETIRED-TABLE: {root.resolve().as_posix()}/pyproject.toml declares [tool.lab_commons.doors], retired; '
        'door: rename the table to [tool.dev_lab.doors] and commit'
    )
    assert want in err.replace('\\', '/')

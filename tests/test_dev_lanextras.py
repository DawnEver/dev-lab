"""THE EXTRAS A LANE NEEDS ARE DERIVED (v1 #13 65208): planted lanes on a real git repo, both directions."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from dev_lab.dev import lanextras

_GIT = shutil.which('git') or 'git'
_MANIFEST = (
    '[project]\nname="example"\nversion="0"\n'
    '[project.optional-dependencies]\nlearn=["torch"]\nsimba=["aesim.simba"]\n'
    '[tool.dev_lab.dep]\nextras=[]\nneeds={simba="simba"}\n'
)


def _git(root: Path, *args: str) -> None:
    subprocess.run([_GIT, '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True)


def _repo(tmp_path: Path) -> Path:
    """An integration commit holding a learn test, a simba-marked test and a plain one; the lane branches off it."""
    root = tmp_path / 'repo'
    (root / 'tests').mkdir(parents=True)
    (root / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    (root / 'tests' / 'test_learn.py').write_text(
        'from dev_lab.dev.needs import needs\n@needs("extra:learn")\ndef test_a():\n    pass\n', encoding='utf-8'
    )
    (root / 'tests' / 'test_sim.py').write_text(
        'import pytest\n@pytest.mark.simba\ndef test_b():\n    pass\n', encoding='utf-8'
    )
    (root / 'tests' / 'test_plain.py').write_text('def test_c():\n    pass\n', encoding='utf-8')
    _git(root, 'init', '-q')
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'integration')
    _git(root, 'branch', 'integration')
    return root


def test_a_lane_touching_no_learn_test_resolves_no_learn_extra(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / 'tests' / 'test_plain.py').write_text('def test_c():\n    assert True\n', encoding='utf-8')
    touched = lanextras.lane_tests(root, 'integration')
    assert touched == ('tests/test_plain.py',)
    assert lanextras.extras_of_tests(root, touched) == ()


def test_a_lane_touching_a_learn_test_resolves_it_and_a_mapped_marker_too(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / 'tests' / 'test_learn.py').write_text(
        'from dev_lab.dev.needs import needs\n@needs("extra:learn")\ndef test_a():\n    assert True\n',
        encoding='utf-8',
    )
    touched = lanextras.lane_tests(root, 'integration')
    assert lanextras.extras_of_tests(root, touched) == ('learn',)
    assert lanextras.extras_of_tests(root, ('tests/test_sim.py',)) == ('simba',)

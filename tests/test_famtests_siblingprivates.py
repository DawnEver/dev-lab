"""Controls for :mod:`dev_lab.dev.famtests.siblingprivates`: a sibling's private is named, a public or own one is not.

PLANTED CONTROLS over fixture packages: ``sib`` is a sibling family package owned by ``sib-lab``; ``mine`` is the
checkout's own. Each import shape of ``sib._x`` is refused by line; ``mine._x`` and ``sib.public`` pass.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dev_lab.dev.famtests import siblingprivates
from dev_lab.dev.famtests.siblingprivates import Borrow, audit, borrows, own_packages

_OWNERS = {'sib': 'sib-lab'}
_GIT = 'git'


@pytest.mark.parametrize(
    ('source', 'found'),
    [
        ('from sib.mod import _x\n', [Borrow(1, 'sib-lab', 'sib.mod._x')]),
        ('import sib._mod\n', [Borrow(1, 'sib-lab', 'sib._mod')]),
        ('from sib._mod import y\n', [Borrow(1, 'sib-lab', 'sib._mod.y')]),
        ('import sib.mod as m\n\nm._x()\n', [Borrow(3, 'sib-lab', 'sib.mod._x')]),
        ('from sib import mod\n\nmod.sub._x\n', [Borrow(3, 'sib-lab', 'sib.mod.sub._x')]),
        ('import sib\n\nsib._x.y\n', [Borrow(3, 'sib-lab', 'sib._x')]),
    ],
)
def test_a_sibling_private_is_named_with_line_and_owner(source: str, found: list[Borrow]) -> None:
    assert list(borrows(source, _OWNERS)) == found


@pytest.mark.parametrize(
    'source',
    [
        'from sib.mod import public\n',
        'import sib.mod\n\nsib.mod.__version__\n',
        'from mine.mod import _x\n',
        'import mine._mod\n',
        'from ._mod import _x\n',
        'import other\n\nother._x\n',
    ],
)
def test_a_public_own_or_relative_import_passes(source: str) -> None:
    assert borrows(source, _OWNERS) == ()


def _checkout(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    subprocess.run([_GIT, 'init', '-q'], cwd=root, check=True, timeout=60)
    subprocess.run([_GIT, 'add', '--', '.'], cwd=root, check=True, timeout=60)
    return root


def test_own_packages_follow_the_declared_python_source(tmp_path: Path) -> None:
    src = _checkout(tmp_path / 'a', {'pyproject.toml': '[tool.dev_lab]\n', 'src/mine/__init__.py': ''})
    native = _checkout(
        tmp_path / 'b',
        {'pyproject.toml': '[tool.maturin]\npython-source = "python"\n', 'python/nat/__init__.py': ''},
    )
    assert own_packages(src) == frozenset({'mine'})
    assert own_packages(native) == frozenset({'nat'})


def test_the_audit_names_each_borrow_with_its_proposed_public_name(tmp_path: Path) -> None:
    manifest = '[tool.dev_lab]\n'
    sib = _checkout(tmp_path / 'sib-lab', {'pyproject.toml': manifest, 'src/sib/__init__.py': ''})
    user = _checkout(
        tmp_path / 'user-lab',
        {
            'pyproject.toml': manifest,
            'src/mine/__init__.py': '',
            'src/mine/a.py': 'from sib.mod import _factor\nfrom mine._own import y\n',
        },
    )
    assert audit({'sib-lab': sib, 'user-lab': user}) == [
        'user-lab:src/mine/a.py:1 imports sib.mod._factor -- proposed owner: sib-lab (expose sib.mod.factor)',
    ]


def test_the_findings_key_each_borrow_by_file_and_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _checkout(tmp_path, {'pyproject.toml': '[tool.dev_lab]\n', 'src/mine/__init__.py': ''})
    monkeypatch.setattr(siblingprivates, 'family_owners', lambda: {'sib': 'sib-lab', 'mine': 'user-lab'})
    found = siblingprivates.findings(root, 'from sib import _a\nfrom mine import _b\nimport sib\nsib._a\n')
    assert found == {'::sib._a': 'line 1, line 4: private sib._a of sib-lab'}

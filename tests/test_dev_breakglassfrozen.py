"""USER-FROZEN-FILES at break-glass: a PR changing a frozen path without the user's receipt is refused before merge.

Planted: a head changing a frozen file with no receipt is refused naming the path; the same change carried by a
re-pinned freeze file with its receipt passes; a head touching nothing frozen passes; an undeclared repo is unaffected.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from dev_lab.dev import _frozen_receipts, breakglassfrozen, frozen
from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.forgegates import frozen_walls
from dev_lab.ops.consent.credential import params_hash, sign

_KEPT = 'layout.toml'
_REPO = 'acme-repo'
_ISSUER = Ed25519PrivateKey.generate()


@pytest.fixture(autouse=True)
def issuer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frozen, 'issuer_key', _ISSUER.public_key)


_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run([_GIT, *args], cwd=root, check=True, capture_output=True, text=True, encoding='utf-8')
    return done.stdout.strip()


def _credential(subject: str) -> bytes:
    issued = time.time() - 86400
    fields = {
        'id': str(uuid.uuid4()), 'action': frozen.ACTION, 'subject': subject, 'params': {},
        'params_hash': params_hash({}), 'scope': 'single', 'cap': None, 'plan': None, 'issued': issued,
        'expires': issued + 900, 'issuer': 'test',
    }  # fmt: skip
    return json.dumps(sign(fields, _ISSUER)).encode()


def _pin(root: Path) -> None:
    """Freeze :data:`_KEPT` at its current content, with the user's receipt, and commit."""
    _git(root, 'add', '.')
    oid = _git(root, 'rev-parse', f':{_KEPT}')
    text = f'[frozen]\n"{_KEPT}" = "{oid}"\n"{frozen.FREEZE_FILE}" = "{frozen.SELF}"\n'
    (root / frozen.FREEZE_FILE).write_text(text, encoding='utf-8')
    credential = json.loads(_credential(frozen.subject(_REPO, text.encode())))
    (root / frozen.RECEIPT_FILE).write_bytes(_frozen_receipts.add(None, {'freeze': text, 'credential': credential}))
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'pin')


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A declared repo freezing layout.toml on main (its origin/main), checked out on a PR branch."""
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    manifest = f'[project]\nname = "x"\n\n[tool.dev_lab.freeze]\nrepo = "{_REPO}"\n'
    (tmp_path / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    (tmp_path / _KEPT).write_text('[layout]\n', encoding='utf-8')
    (tmp_path / 'free.txt').write_text('a\n', encoding='utf-8')
    _pin(tmp_path)
    _git(tmp_path, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _git(tmp_path, 'switch', '-qc', 'pr/x/y')
    return tmp_path


def _commit(root: Path, path: str, text: str) -> str:
    (root / path).write_text(text, encoding='utf-8')
    _git(root, 'commit', '-qam', f'change {path}')
    return _git(root, 'rev-parse', 'HEAD')


def _problems(root: Path, head: str) -> list[str]:
    return breakglassfrozen.problems(root, 'main', head, fetch=lambda _root: None)


def test_a_head_changing_a_frozen_file_without_a_receipt_is_refused_naming_it(repo: Path) -> None:
    head = _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    (problem,) = _problems(repo, head)
    assert _KEPT in problem


def test_the_change_carried_by_a_receipted_freeze_passes(repo: Path) -> None:
    (repo / _KEPT).write_text('[layout]\nnew = 1\n', encoding='utf-8')
    _pin(repo)
    assert _problems(repo, _git(repo, 'rev-parse', 'HEAD')) == []


def test_a_head_touching_nothing_frozen_passes(repo: Path) -> None:
    assert _problems(repo, _commit(repo, 'free.txt', 'b\n')) == []


def test_an_undeclared_repo_is_unaffected(repo: Path) -> None:
    (repo / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    assert _problems(repo, _commit(repo, _KEPT, '[layout]\nnew = 1\n')) == []


def test_frozen_walls_refuse_it_naming_rule_paths_and_door(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = _commit(repo, _KEPT, '[layout]\nnew = 1\n')
    monkeypatch.setattr(breakglassfrozen, 'fetch_origin', lambda _root: None)
    pull = PullRequest(7, 'x', 'open', '', 'u', 'a', 'pr/x/y', 'main', head_sha=head)
    (wall,) = frozen_walls(repo, pull)
    assert wall.rule == frozen.RULE_ID
    assert _KEPT in wall.cause
    assert 'receipt' in wall.door
    assert 'User-Ruling' in wall.door

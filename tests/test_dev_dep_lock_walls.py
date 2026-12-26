"""Two walls a seat hit relocking (every-wall-teaches): a lock failing on a pending frozen manifest, and no pin.

* A ``--lock-upgrade`` whose ``uv lock`` fails while a frozen ``Cargo.toml`` awaits its grant (uv builds the
  maturin metadata from it) said only that the build failed: it now names the pending manifest and its door.
* ``--pin NAME=REV`` (PROPOSED) holds one package at an exact, non-head revision through the same uv path: a
  registry package by uv's own ``--upgrade-package NAME==REV``, a git-sourced one by its locked commit, as a PLAIN
  relock that moves nothing else.
"""

from __future__ import annotations

import functools
import shutil
import subprocess
import tomllib
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from _venv_fake import uv_child

from dev_lab.dev import _dep_pin, _dep_project, dep, frozen

_OLD, _NEW = 'a' * 40, 'b' * 40
_LOCK = (
    'version = 1\n\n[[package]]\nname = "peer"\nversion = "0.1"\n'
    f'source = {{ git = "https://example.invalid/peer.git#{_OLD}" }}\n\n'
    '[[package]]\nname = "pint"\nversion = "0.25"\nsource = { registry = "https://pypi.org/simple" }\n'
)


def _project(root: Path) -> None:
    (root / 'pyproject.toml').write_text('[project]\nname="empty"\nversion="0"\n', encoding='utf-8')
    (root / 'uv.lock').write_text(_LOCK, encoding='utf-8')


def _recording() -> tuple[list[tuple[str, ...]], Callable[..., SimpleNamespace]]:
    calls: list[tuple[str, ...]] = []

    def run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append(tuple(argv))
        return uv_child(argv, kwargs)

    return calls, run


def test_a_pin_holds_each_package_at_its_rev_as_a_plain_relock(tmp_path: Path) -> None:
    _project(tmp_path)
    calls, run = _recording()
    upgrade = functools.partial(_dep_project.lock_upgrade, tmp_path, 'py', dry_run=False, environment={}, run=run)
    assert upgrade(pins={'peer': _NEW, 'pint': '0.24'}) == 0
    (lock,) = calls
    assert lock[1] == 'lock'
    assert '--upgrade' not in lock, 'a pin is a plain relock: nothing else moves'
    assert lock[2:4] == ('--upgrade-package', 'pint==0.24')
    assert not any('peer' in part for part in lock), 'a git pin moves by its locked commit, not a uv flag'
    text = (tmp_path / 'uv.lock').read_text(encoding='utf-8')
    assert f'peer.git#{_NEW}' in text
    assert 'registry = "https://pypi.org/simple"' in text


@pytest.mark.parametrize(
    ('recorded', 'left'),
    [('[\n    { name = "a" },\n    { name = "peer", git = "u" },\n]', '[\n    { name = "peer", git = "u" },\n]'),
     ('[{ name = "a", extras = ["x"] }, { name = "peer" }]', '[{ name = "peer" }]'),
     ('[{ name = "peer", git = "u" }]', '[]')],
)  # fmt: skip
def test_a_git_pin_spoils_the_locks_record_of_the_manifest_so_uv_reads_the_new_commit(
    tmp_path: Path, recorded: str, left: str
) -> None:
    """2026-12-26: a satisfied lock was kept as it stood, with the old commit's version beside the new commit."""
    _project(tmp_path)
    lock = tmp_path / 'uv.lock'
    text = lock.read_text(encoding='utf-8')
    lock.write_bytes(f'{text}\n[[package]]\nname = "root"\n\n[package.metadata]\nrequires-dist = {recorded}\n'.encode())
    assert _dep_pin.pin_git(tmp_path, {'peer': _NEW}, write=False) == []
    assert recorded in lock.read_text(encoding='utf-8'), 'PLANTED CONTROL: a dry run writes nothing'
    assert _dep_pin.pin_git(tmp_path, {'peer': _NEW}, write=True) == []
    spoiled = lock.read_text(encoding='utf-8')
    held = tomllib.loads(spoiled)['package'][-1]['metadata']['requires-dist']
    assert held == tomllib.loads(f'x = {left}')['x']
    assert f'peer.git#{_NEW}' in spoiled


def test_a_git_pin_that_is_not_a_full_commit_is_refused_before_anything_runs(tmp_path, capsys) -> None:
    """PLANTED CONTROL for the case above: an abbreviated commit is refused naming the door; the lock is untouched."""
    _project(tmp_path)
    calls, run = _recording()
    assert _dep_project.lock_upgrade(tmp_path, 'py', dry_run=False, environment={}, run=run, pins={'peer': 'abc1'}) == 1
    assert calls == []
    assert 'full 40-hex commit' in capsys.readouterr().out
    assert (tmp_path / 'uv.lock').read_text(encoding='utf-8') == _LOCK


def test_a_pin_outside_a_lock_upgrade_or_without_a_rev_is_refused(tmp_path) -> None:
    _project(tmp_path)
    for argv in (['--root', str(tmp_path), '--sync', '--pin', 'peer=1'], ['--lock-upgrade', '--pin', 'peer']):
        with pytest.raises(SystemExit):
            dep.main(argv, cwd=tmp_path, run=_recording()[1])


def _git(root: Path, *argv: str) -> str:
    done = subprocess.run(
        [shutil.which('git') or 'git', '-c', 'user.name=t', '-c', 'user.email=t@t', *argv],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    return done.stdout.strip()


def test_a_lock_failing_on_a_pending_frozen_manifest_names_it_and_its_door(tmp_path, capsys) -> None:
    """PLANTED CONTROL: the same failure with the manifest at its pin says nothing about it."""
    (tmp_path / 'pyproject.toml').write_text(
        '[project]\nname="empty"\nversion="0"\n[tool.dev_lab.freeze]\nrepo = "acme"\n', encoding='utf-8'
    )
    (tmp_path / 'rust').mkdir()
    manifest = tmp_path / 'rust' / 'Cargo.toml'
    manifest.write_text('[workspace]\nmembers = ["a"]\n', encoding='utf-8')
    _git(tmp_path, 'init', '-q')
    pin = _git(tmp_path, 'hash-object', 'rust/Cargo.toml')
    (tmp_path / frozen.FREEZE_FILE).write_text(
        f'[frozen]\n"rust/Cargo.toml" = "{pin}"\n"{frozen.FREEZE_FILE}" = "self"\n', encoding='utf-8'
    )

    def failing(_argv, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=1, stdout='', stderr='maturin metadata failed')

    upgrade = functools.partial(_dep_project.lock_upgrade, tmp_path, 'py', dry_run=False, environment={}, run=failing)
    assert upgrade() == 1
    assert 'FROZEN-MANIFEST-PENDING' not in capsys.readouterr().out
    manifest.write_text('[workspace]\nmembers = ["b"]\n', encoding='utf-8')
    assert upgrade() == 1
    said = capsys.readouterr().out
    assert 'FROZEN-MANIFEST-PENDING' in said
    assert 'rust/Cargo.toml is frozen' in said
    assert 'dev_lab.dev.frozen request' in said
    assert '--lock-upgrade' in said

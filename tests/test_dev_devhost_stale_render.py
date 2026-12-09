"""A machine file rendered from sources that have since moved is named at session start, cheaply, with its door.

2026-12-08: the rendered machine file went stale against the hosts-config source on two workstations and was noticed
only when some refusal tripped. The render header records the sha256 of family.toml and the host file, and
``[devhost] source_sha`` the clone's commit: comparing those with the clone on this box costs two file hashes and one
local git read -- no render. PLANTED CONTROL: the untouched render says nothing.
"""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from test_dev_devhost import FAMILY, HOST, LOCAL, _clone

from dev_lab.dev import devhost


def _rendered(tmp_path: Path, clone: Path) -> Path:
    machine = tmp_path / 'machine.toml'
    machine.write_text(devhost.render(clone, 'ws', tomllib.loads(LOCAL)), encoding='utf-8')
    return machine


def _git(clone: Path, *args: str) -> None:
    subprocess.run([shutil.which('git') or 'git', '-C', str(clone), *args], check=True, capture_output=True)


def test_an_untouched_render_is_not_stale(tmp_path: Path) -> None:
    machine = _rendered(tmp_path, _clone(tmp_path))
    assert devhost.stale_render(machine.read_text(encoding='utf-8')) == []


@pytest.mark.parametrize(
    ('changed', 'text'), [('hosts/ws.toml', HOST + '\n# edited\n'), ('family.toml', FAMILY + '\n')]
)
def test_a_source_file_changed_since_the_render_names_it_and_the_render_door(
    tmp_path: Path, changed: str, text: str
) -> None:
    clone = _clone(tmp_path)
    machine = _rendered(tmp_path, clone)
    (clone / changed).write_text(text, encoding='utf-8')
    said = devhost.stale_render(machine.read_text(encoding='utf-8'))
    assert len(said) == 1
    assert f'{changed} changed since the render' in said[0]
    assert 'devhost render --host ws --write' in said[0]


def test_a_source_clone_moved_past_the_recorded_commit_is_stale(tmp_path: Path) -> None:
    """The digests agree but the clone's HEAD is not ``[devhost] source_sha``: another source file moved."""
    clone = _clone(tmp_path)
    _git(clone, 'init', '-q', '-b', 'main')
    _git(clone, '-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '-A')
    _git(clone, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'one')
    machine = _rendered(tmp_path, clone)
    assert devhost.stale_render(machine.read_text(encoding='utf-8')) == []
    (clone / 'README').write_text('x', encoding='utf-8')
    _git(clone, '-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '-A')
    _git(clone, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'two')
    said = devhost.stale_render(machine.read_text(encoding='utf-8'))
    assert len(said) == 1
    assert 'rendered from' in said[0]
    assert 'devhost render --host ws --write' in said[0]


def test_session_start_says_the_stale_render_first(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = _clone(tmp_path)
    machine = _rendered(tmp_path, clone)
    (clone / 'hosts/ws.toml').write_text(HOST + '\n# edited\n', encoding='utf-8')
    assert devhost.main(['--machine', str(machine), 'session-start']) == 0
    said = capsys.readouterr().out
    assert 'HOST-CONFIG STALE: hosts/ws.toml changed since the render' in said
    assert 'until re-rendered' in said  # what refuses meanwhile (v1 c165917)
    assert 'Oracle uploads' in said


def test_a_drift_that_raises_is_said_never_silent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A crash inside the drift check once left the session-start notice silent: it names the failure and the door."""
    machine = _rendered(tmp_path, _clone(tmp_path))

    def broken(*_a: object, **_k: object) -> list[str]:
        msg = 'boom'
        raise RuntimeError(msg)

    monkeypatch.setattr(devhost, 'drift', broken)
    said = devhost.notice(tomllib.loads(machine.read_text(encoding='utf-8')))
    assert said is not None
    assert 'boom' in said
    assert 'devhost drift' in said

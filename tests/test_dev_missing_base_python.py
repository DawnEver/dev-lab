"""A VENV WHOSE BASE PYTHON IS GONE NAMES THE REINSTALL DOOR (2026-12-03).

After a reboot an endpoint scanner removed uv's managed ``python.exe``; every venv on it failed with the uv
trampoline's bare ``entity not found``, and the doors printed named a bootstrap that could not run either. The
venv's ``pyvenv.cfg`` ``home`` names the base: when it lacks its interpreter, the refusal names it and the door
(``uv python install <version> --reinstall``, then ``venvfollow``). PLANTED CONTROL: a present base answers None.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import dep
from dev_lab.dev.jsrun import node_path
from dev_lab.dev.venvpath import checkout_interpreter, current_os_name, missing_base

LAUNCHER = Path(dep.__file__).with_name('agent_launcher.cjs')
RESOLVER = Path(dep.__file__).with_name('venv_resolver.cjs')


def _venv(root: Path, home: Path) -> Path:
    env = root / '.venv'
    scripts = env / ('Scripts' if os.name == 'nt' else 'bin')
    scripts.mkdir(parents=True)
    (scripts / ('python.exe' if os.name == 'nt' else 'python')).write_bytes(b'')
    (env / 'pyvenv.cfg').write_text(f'home = {home}\nimplementation = CPython\nuv = 0.13.7\nversion_info = 3.14.10\n')
    return env


def test_a_missing_base_names_the_reinstall_door_and_venvfollow(tmp_path: Path) -> None:
    home = tmp_path / 'uv' / 'cpython-3.14.10'
    home.mkdir(parents=True)
    env = _venv(tmp_path / 'co', home)
    said = missing_base(env, root=tmp_path / 'co')
    assert said is not None
    assert 'is missing (removed or quarantined)' in said
    assert 'dev_lab.dev.netverb -- uv python install 3.14.10 --reinstall' in said
    assert f'dev_lab.dev.venvfollow --root {(tmp_path / "co").as_posix()}' in said


def test_planted_control_a_present_base_answers_none(tmp_path: Path) -> None:
    home = tmp_path / 'base'
    home.mkdir()
    (home / ('python.exe' if os.name == 'nt' else 'python')).write_bytes(b'')
    assert missing_base(_venv(tmp_path / 'co', home), root=tmp_path / 'co') is None


def test_checkout_interpreter_refuses_with_the_reinstall_door(tmp_path: Path) -> None:
    root = tmp_path / 'co'
    _venv(root, tmp_path / 'gone')
    with pytest.raises(FileNotFoundError, match=r'uv python install 3.14.10 --reinstall'):
        checkout_interpreter(root, os_name=current_os_name())


def test_the_js_resolver_gives_the_same_answer(tmp_path: Path) -> None:
    root = tmp_path / 'co'
    _venv(root, tmp_path / 'gone')
    code = f'process.stdout.write(require({str(RESOLVER)!r}).missingBase({str(root)!r}) || "")'
    said = subprocess.run(
        [str(node_path()), '-e', code], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout
    assert said == missing_base(root / '.venv', root=root)


def test_the_hook_launcher_names_the_door_instead_of_spawning(tmp_path: Path) -> None:
    root = tmp_path / 'co'
    _venv(root, tmp_path / 'gone')
    done = subprocess.run(
        [str(node_path()), str(LAUNCHER), '-c', 'pass'], capture_output=True, text=True, encoding='utf-8',
        env={**os.environ, 'CLAUDE_PROJECT_DIR': str(root)}, cwd=root, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert 'BASE-PYTHON-QUARANTINED' in done.stderr
    assert 'uv python install 3.14.10 --reinstall' in done.stderr

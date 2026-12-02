"""DEP-SURVIVES-A-STALE-COMMONS: ``dep --sync`` rebuilds a venv whose lab-commons lacks names dep imports.

Measured 2026-12-02: a lab-commons bump removed ``TREE`` / ``UV_CACHE_LOCK_FD``, and the venv's own ``dep --sync``
died at import before it could sync. Planted here: a fake lab_commons missing every name dep needs shadows the real
one, and ``dep --root R --sync`` still rebuilds R's venv from its lock (a fake uv) and publishes it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from dev_lab.dev._dep_rescue import RULE, rescue_argv
from dev_lab.dev.venvpointer import HOME, POINTER, named

_FAKE_UV = """import os, sys
from pathlib import Path
assert sys.argv[1:] == ['sync', '--frozen'], sys.argv
env = Path(os.environ['UV_PROJECT_ENVIRONMENT'])
python = env.joinpath(*(('Scripts', 'python.exe') if os.name == 'nt' else ('bin', 'python')))
python.parent.mkdir(parents=True)
python.write_text('')
"""


def _plant(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    stale = tmp_path / 'stale'
    (stale / 'lab_commons').mkdir(parents=True)
    (stale / 'lab_commons' / '__init__.py').write_text('')
    (stale / 'lab_commons' / 'launch.py').write_text('')  # present, but every name dep imports next is gone
    tools = tmp_path / 'tools'
    tools.mkdir()
    (tools / 'fake_uv.py').write_text(_FAKE_UV)
    if os.name == 'nt':
        (tools / 'uv.cmd').write_text(f'@"{sys.executable}" "{tools / "fake_uv.py"}" %*\r\n')
    else:
        (tools / 'uv').write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tools / "fake_uv.py"}" "$@"\n')
        (tools / 'uv').chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in {'VIRTUAL_ENV', 'PYTHONPATH'}}
    env |= {'PYTHONPATH': str(stale), 'PATH': f'{tools}{os.pathsep}{env.get("PATH", "")}'}
    return tools, env


def test_a_sync_under_a_stale_commons_rebuilds_and_publishes(tmp_path: Path) -> None:
    _, env = _plant(tmp_path)
    root = tmp_path / 'checkout'
    root.mkdir()
    (root / 'uv.lock').write_text('version = 1\n')
    (root / 'pyproject.toml').write_text('[project]\nname = "x"\n')
    ran = subprocess.run(
        [sys.executable, '-m', 'dev_lab.dev.dep', '--root', str(root), '--sync'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        env=env,
        check=False,
        timeout=120,
    )
    assert ran.returncode == 0, ran.stderr
    assert RULE in ran.stderr
    assert 'lab_commons' in ran.stderr
    published = named(root)
    assert published is not None
    assert published.parent == root / HOME
    assert f'{root / POINTER} -> {published}' in ran.stderr


def test_planted_control_other_modes_keep_the_refusal(tmp_path: Path) -> None:
    """PLANTED CONTROL: a relock or a dry run is not served -- the commons-floor refusal stands."""
    assert rescue_argv(['--lock-upgrade', str(tmp_path)]) is None
    assert rescue_argv(['--root', str(tmp_path), '--sync', '--dry-run']) is None
    assert rescue_argv(['--root', str(tmp_path), '--sync']) == tmp_path.resolve()
    assert rescue_argv(['--bootstrap', str(tmp_path)]) == tmp_path.resolve()

"""What compiled once is not compiled again: the local receipt of MERGED-RESULT-COMPILES.

A verdict is a fact about (tree, environment, command), produced once and read afterwards (VERDICTS-FROM-THE-FORGE).
:func:`write` records a PASS of one workspace; :func:`held` finds it for the same inputs, workspace, command, Rust and
Python only. A red, a tree that was not judged and an unreadable receipt are all no pass, so whoever asks compiles. The
inputs are :func:`dev_lab.dev.compileinputs.digest`'s, the lock and the toolchain pin among them.

The receipts lie in the git COMMON directory (:func:`path_of`), so every worktree of the repository on this host
shares them.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.compute.durable import durable_text

from dev_lab.dev.backgroundrun import common_dir
from dev_lab.dev.harness import child_env

__all__ = ['held', 'key', 'path_of', 'write']

#: What changes how rustc compiles without being in the tree.
_FLAGS: Final = ('RUSTFLAGS', 'CARGO_ENCODED_RUSTFLAGS')


def key(root: Path, inputs: str, manifest: str, command: Sequence[str]) -> dict[str, object]:
    """Everything the pass of *command* on workspace *manifest* over *inputs* depends on, on this host."""
    said = ''
    if rustc := shutil.which('rustc'):  # without one nothing compiles here, so no receipt is ever written
        said = _door.run([rustc, '-vV'], cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=120,
                         check=True).stdout  # fmt: skip
    env = child_env({})  # what the compile itself is given
    return {
        'inputs': inputs,
        'manifest': manifest,
        'command': list(command),
        'rustc': said,
        'python': f'{sys.version} {platform.machine()}',
        'flags': {name: env.get(name, '') for name in _FLAGS},
    }


def path_of(root: Path, asked: dict[str, object]) -> Path:
    """Where the receipt of *asked* lies: one file per key, shared by every worktree of *root*'s repository."""
    name = hashlib.sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()
    return common_dir(root) / 'dev-lab' / 'compiled' / f'{name}.json'


def held(root: Path, asked: dict[str, object]) -> str:
    """When *asked* passed here, as UTC text; ``''`` when no readable receipt of exactly this key says so."""
    try:
        found: object = json.loads(path_of(root, asked).read_text(encoding='utf-8'))
    except OSError, ValueError:
        return ''
    if not isinstance(found, dict) or found.get('key') != asked:
        return ''
    return str(found.get('at', ''))


def write(root: Path, asked: dict[str, object]) -> None:
    """Record that *asked* passed; whole or not at all, so a reader never sees half a receipt."""
    path = path_of(root, asked)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {'key': asked, 'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    durable_text(path, json.dumps(row, indent=1) + '\n')


# ORIGINAL: 2026-12-24, integrator request: a landing compiles no tree its lane has compiled
__provenance__ = ('original',)

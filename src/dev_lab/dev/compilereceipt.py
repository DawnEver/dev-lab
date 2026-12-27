"""What compiled once is not compiled again: the receipt of MERGED-RESULT-COMPILES.

A verdict is a fact about (tree, environment, command), produced once and read afterwards (VERDICTS-FROM-THE-FORGE).
:func:`write` records a PASS of one workspace; :func:`held` finds it for the same inputs, workspace, command, Rust and
Python only. A red, a tree that was not judged and an unreadable receipt are all no pass, so whoever asks compiles. The
inputs are :func:`dev_lab.dev.compileinputs.digest`'s, the lock and the toolchain pin among them.

The receipts lie in the git COMMON directory (:func:`path_of`), so every worktree of the repository on this host
shares them.

ANOTHER HOST'S PASS COUNTS (:func:`publish`, :func:`fetched`): a pass goes to the forge's records home under its key's
name, and a host that holds none of its own asks there before it compiles. The key names the Rust host triple, what
the build reads of the Python (:func:`interpreter`) and the flags, so a pass on another system or toolchain answers
nothing here. Measured 2026-12-26: a landing waited over an hour for 3.4 GB of memory on one host, and no pass from a
host with room could stand in. A forge that does not answer costs one line, never a verdict: the caller compiles as
before.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import struct
import sys
import sysconfig
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.compute.durable import durable_text
from lab_commons.log import emit

from dev_lab.dev.backgroundrun import common_dir
from dev_lab.dev.forgeoutbox import unprompted_client
from dev_lab.dev.forgerecordkeep import COMPILE_RECEIPT
from dev_lab.dev.forgerecords import read_named, replace_named
from dev_lab.dev.harness import child_env

__all__ = ['fetched', 'held', 'interpreter', 'key', 'path_of', 'publish', 'write']

#: What changes how rustc compiles without being in the tree.
_FLAGS: Final = ('RUSTFLAGS', 'CARGO_ENCODED_RUSTFLAGS')
#: What pyo3-build-config 0.30 asks sysconfig for and turns into a ``cfg`` of the crates.
_PYTHON_CONFIG: Final = (
    'Py_GIL_DISABLED', 'Py_DEBUG', 'Py_REF_DEBUG', 'Py_TRACE_REFS', 'COUNT_ALLOCS', 'Py_ENABLE_SHARED', 'LDVERSION',
    'EXT_SUFFIX', 'PYTHONFRAMEWORK',
)  # fmt: skip


def interpreter() -> dict[str, object]:
    """The running Python as a crate's build reads it: implementation, version, pointer width, ABI, debug.

    NEVER ``sys.version``: it names the day this copy was built, which no build reads. Measured 2026-12-27: the pass of
    a host with the same CPython 3.14.10 of another day could not stand in for a landing. The library's directory and
    the executable are this host's paths and serve linking, which a check never does.
    """
    return {
        'implementation': platform.python_implementation(),
        'version': '.'.join(map(str, sys.version_info)),
        'machine': platform.machine(),
        'platform': sysconfig.get_platform(),
        'pointer': struct.calcsize('P'),
        'config': {name: sysconfig.get_config_var(name) for name in _PYTHON_CONFIG},
    }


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
        'python': interpreter(),
        'flags': {name: env.get(name, '') for name in _FLAGS},
    }


def path_of(root: Path, asked: dict[str, object]) -> Path:
    """Where the receipt of *asked* lies: one file per key, shared by every worktree of *root*'s repository."""
    name = hashlib.sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()
    return common_dir(root) / 'dev-lab' / 'compiled' / f'{name}.json'


def held(root: Path, asked: dict[str, object]) -> str:
    """When *asked* passed here, as UTC text; ``''`` when no readable receipt of exactly this key says so."""
    try:
        return _said(path_of(root, asked).read_bytes(), asked)
    except OSError:
        return ''


def _said(text: bytes, asked: dict[str, object]) -> str:
    """When the receipt *text* says exactly *asked* passed; ``''`` for any other key and for what no one can read."""
    try:
        found: object = json.loads(text)
    except ValueError:
        return ''
    return str(found.get('at', '')) if isinstance(found, dict) and found.get('key') == asked else ''


def _shared_name(root: Path, asked: dict[str, object]) -> str:
    name = f'compiled-{path_of(root, asked).name}'
    if not COMPILE_RECEIPT.match(name):
        msg = f'{name} is no name the records prune knows, so it would never be deleted'
        raise ValueError(msg)
    return name


def fetched(root: Path, asked: dict[str, object]) -> str:
    """When *asked* passed on ANY host, its receipt now held here too; ``''`` when the forge holds or says none."""
    try:
        text = read_named(unprompted_client(root), _shared_name(root, asked))
    except (OSError, ValueError) as failed:
        emit(f'[compiled] no other host asked, the forge did not answer: {failed}', err=True)
        return ''
    if text is None or not (at := _said(text, asked)):
        return ''
    path = path_of(root, asked)
    path.parent.mkdir(parents=True, exist_ok=True)
    durable_text(path, text.decode('utf-8'))
    return at


def publish(root: Path, asked: dict[str, object]) -> None:
    """Give the pass of *asked* recorded here to every other host; a forge that refuses it costs one line.

    What the forge already holds is not sent again, so a caller asks for every pass it relies on: one recorded before
    the forge was asked, or while it did not answer, is known to this host alone (2026-12-27: a lane that had passed
    could not hand its pass to the landing on another host without compiling again).
    """
    try:
        client, name = unprompted_client(root), _shared_name(root, asked)
        if read_named(client, name) is None:
            replace_named(client, name, path_of(root, asked).read_bytes())
    except (OSError, ValueError) as failed:
        emit(f'[compiled] the pass is recorded on this host alone, the forge did not take it: {failed}', err=True)


def write(root: Path, asked: dict[str, object]) -> None:
    """Record that *asked* passed; whole or not at all, so a reader never sees half a receipt."""
    path = path_of(root, asked)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {'key': asked, 'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    durable_text(path, json.dumps(row, indent=1) + '\n')


# ORIGINAL: 2026-12-24, integrator request: a landing compiles no tree its lane has compiled
__provenance__ = ('original',)

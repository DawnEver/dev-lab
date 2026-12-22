"""THE CRATES OF A CLUSTER RUN'S CARGO TASKS ARE UNPACKED ONCE, by the prep job that lists the tasks, before any starts.

``clippy``, ``doc`` and ``test`` of one commit are array tasks, often on different nodes at the same moment, and each
would unpack a missing crate into the ONE ``~/.cargo``. Cargo guards it with ``flock``, and a lock held on one node does
not stop another on the cluster's shared filesystem (measured on Ada 2026-12-22, ``hpcaccount look locks``). Their
target directories are kept apart by the account's runner (``lab_commons.hpc.entry_item``), for a tree of any kit.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

__all__ = ['cargo_here', 'unpack']

_FETCH_TIMEOUT_S: Final = 1800.0


def cargo_here() -> str:
    """The node's cargo.

    Raises:
        FileNotFoundError: there is none; the message names the toolchain.

    """
    if (cargo := shutil.which('cargo')) is None:
        msg = 'no cargo on this compute node -- install the toolchain rust-toolchain.toml pins (rustup)'
        raise FileNotFoundError(msg)
    return cargo


def unpack(tree: Path, manifests: Iterable[str]) -> None:
    """``cargo fetch --locked`` each workspace: its crates downloaded and unpacked by one process.

    A fetch that fails is said and stops nothing: the task that needs the crate fails by its own name.
    """
    if (cargo := shutil.which('cargo')) is None:
        return
    for manifest in manifests:
        line = [cargo, 'fetch', '--locked', '--manifest-path', manifest]
        try:
            done = _door.run(line, cwd=tree, capture_output=True, text=True, encoding='utf-8', errors='replace',
                             check=False, timeout=_FETCH_TIMEOUT_S)  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as failed:
            emit(f'[cargo] {manifest}: its crates were not unpacked before the tasks: {failed}', err=True)
            continue
        if done.returncode:
            emit(f'[cargo] {manifest}: its crates were not unpacked before the tasks: {done.stderr[-600:]}', err=True)


# ORIGINAL: 2026-12-22, the one unpacking of a cargo run
__provenance__ = ('original',)

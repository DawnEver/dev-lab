"""THE KEY COUNTS WHAT THE STAMP COUNTS: a cluster native's key names every input its build identity reads.

The cluster keeps one native per key (lab-commons ``[tool.lab_commons.hpc]``): the derived cargo workspace and the
declared ``native.inputs``. Its stamp is :func:`dev_lab.dev.buildidentity.identity`, which also counts the files
outside the workspace the binary holds. A file only the stamp counts makes two commits share a directory that serves
one of them: every run of the other is refused, and no rebuild follows. Measured 2026-12-30: a commit that changed
three schema tables and no Rust. A repo opts in from its own suite::

    from dev_lab.dev.famtests.nativekey import assert_the_native_key_counts_every_input

    def test_the_cluster_native_is_keyed_by_every_file_it_is_built_from() -> None:
        assert_the_native_key_counts_every_input(ROOT)
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path, PurePosixPath

from dev_lab.dev.buildidentity import inputs_root, outside, sources

__all__ = ['NativeKeyIncomplete', 'assert_the_native_key_counts_every_input', 'uncounted']


class NativeKeyIncomplete(AssertionError):
    """A file the native is built from is in its stamp and not in its key."""


def uncounted(root: Path) -> list[str]:
    """Each file outside the cargo workspace of a native of *root* that no ``native.inputs`` entry covers."""
    doc = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    native = doc.get('tool', {}).get('lab_commons', {}).get('hpc', {}).get('native', {})
    if 'stamp' not in native or 'build' in native:  # nothing is gated, or the repo keys its own build whole
        return []
    named = {PurePosixPath(str(one)) for one in native.get('inputs', ())}
    found: set[str] = set()
    for source, _ in sources(root).values():
        workspace, _ = inputs_root(source)
        for name in outside(workspace):
            path = PurePosixPath(Path(os.path.normpath(workspace / name)).relative_to(root).as_posix())
            if not named & {path, *path.parents}:
                found.add(str(path))
    return sorted(found)


def assert_the_native_key_counts_every_input(root: Path) -> None:
    """Raise :class:`NativeKeyIncomplete` naming each file :func:`uncounted` finds in *root*."""
    if missing := uncounted(root):
        msg = (
            'the cluster keys the native without: ' + ', '.join(missing) + '. A commit changing one of them alone '
            'is refused on the cluster and never rebuilt. Door: name it, or its directory, in [tool.lab_commons.hpc] '
            'native = { inputs = [...], stamp, check }'
        )
        raise NativeKeyIncomplete(msg)

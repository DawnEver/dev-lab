"""THE CLUSTER'S NATIVE SPEC, derived from what the repo already declares (user ruling D196 A).

A cluster run shares one lock-keyed env across shas, so a consumer's native cannot live in it: it is built per
native key into a flat directory and stamped there (lab-commons ``[tool.lab_commons.hpc] native``). The spec is
DERIVED, never redeclared: the native is the editable path source (or the root project) whose build is maturin
(:func:`dev_lab.dev.buildidentity.inputs_root`), its inputs are the root :func:`~dev_lab.dev.buildidentity.identity`
hashes (the whole cargo workspace, its ``Cargo.lock`` included), and its stamp and check are the ``buildidentity``
``--stamp-target`` / ``--check-target`` doors. ``python -m dev_lab.dev.nativespec [--at REV]`` prints it as JSON
(``{}`` for a repo with no native) -- read at a commit through git, so lab-commons keys a sha it never checked out.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import shutil
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.buildidentity import built_by_maturin

__all__ = ['NotDerivable', 'main', 'native_spec']

_Read = Callable[[str], str | None]
_STAMP = 'python -m dev_lab.dev.buildidentity --stamp-target "$LAB_CI_NATIVE"'
_CHECK = 'python -m dev_lab.dev.buildidentity --check-target "$LAB_CI_NATIVE"'


class NotDerivable(ValueError):
    """The repo has natives, but no one cluster spec follows from them."""


def _inputs(read: _Read, source: str) -> tuple[str, bool]:
    """:func:`dev_lab.dev.buildidentity.inputs_root` over *read*: the workspace (or *source*), and whether native."""
    native = built_by_maturin(read(posixpath.join(source, 'pyproject.toml') if source != '.' else 'pyproject.toml'))
    here = source
    while True:
        manifest = read(posixpath.join(here, 'Cargo.toml') if here != '.' else 'Cargo.toml')
        if manifest is not None and '[workspace]' in manifest:
            return here, native
        if here == '.':
            break
        here = posixpath.dirname(here) or '.'
    return source, native


def native_spec(read: _Read) -> dict[str, Any]:
    """The cluster spec of the one native *read*'s repo declares; ``{}`` when none. *read* maps a repo path to text."""
    text = read('pyproject.toml')
    if text is None:
        return {}
    doc = tomllib.loads(text)
    uv: dict[str, Any] = doc.get('tool', {}).get('uv', {})
    candidates: dict[str, str] = {}
    if isinstance(own := doc.get('project', {}).get('name'), str) and uv.get('package', True) is not False:
        candidates[own] = '.'
    for name, row in uv.get('sources', {}).items():
        entry = cast('dict[str, Any]', row) if isinstance(row, dict) else {}
        if entry.get('editable') and isinstance(path := entry.get('path'), str):
            candidates[name] = posixpath.normpath(path)
    natives = {
        name: (source, root)
        for name, source in candidates.items()
        for root, native in [_inputs(read, source)]
        if native
    }
    if len(natives) > 1:
        msg = (
            f'{len(natives)} editable natives ({", ".join(sorted(natives))}): the cluster builds one native per run, '
            'so no spec follows. Door: declare [tool.lab_commons.hpc] native explicitly (lab-commons hpc builds)'
        )
        raise NotDerivable(msg)
    if not natives:
        return {}
    ((package, (source, root)),) = natives.items()
    return {
        'package': package,
        'inputs': [root],
        'build': f'uv pip install -q --no-deps --target "$LAB_CI_NATIVE" ./{source}',
        'stamp': _STAMP,
        'check': _CHECK,
    }


def _git_reader(rev: str) -> _Read:
    def read(path: str) -> str | None:
        done = _door.run(
            [shutil.which('git') or 'git', 'show', f'{rev}:{path}'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
        )
        return None if done.returncode else str(done.stdout)

    return read


def _file_reader(root: Path) -> _Read:
    def read(path: str) -> str | None:
        return (root / path).read_text(encoding='utf-8') if (root / path).is_file() else None

    return read


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.nativespec [--at REV]``: print the cwd repo's :func:`native_spec` as JSON."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.nativespec', description=native_spec.__doc__)
    parser.add_argument('--at', help='read the repo at this commit (default: the working tree)')
    args = parser.parse_args(argv)
    try:
        spec = native_spec(_git_reader(args.at) if args.at else _file_reader(Path.cwd()))
    except NotDerivable as why:
        emit(f'REFUSED: nativespec: {why}')
        return 2
    emit(json.dumps(spec, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""What a Rust build can read of a git tree, as one digest: two trees with the same digest compile alike.

A compile was recorded by its whole tree, so a merge that touched Python alone compiled everything again and waited an
hour for memory (2026-12-25). :func:`digest` covers every tracked file but those :func:`unread` names. That list says
what is SAFE to leave out, never what is Rust: a build script generates code from TOML schemas, a crate may include any
file, so a path nothing is known of is an input.

PYTHON IS LEFT OUT UNLESS RUST NAMES IT. A crate does include one Python file as text, so :func:`named_python` reads the
names out of the string literals of every ``.rs`` file: an include spells its file there. FAILS CLOSED: a literal being
the bare suffix (``".py"``, ``"py"``) is code that picks Python files by their kind, then all are inputs.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Set as AbstractSet
from pathlib import Path, PurePosixPath
from typing import Final

import lab_commons.launch as _door

__all__ = ['digest', 'named_python', 'unread']

#: Directories holding agent, editor and CI configuration or prose: no build reads them.
_UNREAD_ROOTS: Final = frozenset({'.claude', '.codex', '.gitea', '.github', '.vscode', 'docs-src'})
#: A string literal naming a Python file, or the bare suffix.
_NAMED: Final = r'"([^"]*\.)?py"'
_SPLIT: Final = re.compile(r'[/\\]')


def named_python(root: Path, tree: str) -> frozenset[str] | None:
    """The file names of the Python the Rust text of *tree* names in a string; ``None`` when any Python may be read."""
    done = _door.run(['git', 'grep', '-hoE', _NAMED, tree, '--', '*.rs'], cwd=root, capture_output=True, text=True,
                     encoding='utf-8', errors='replace', timeout=120, check=False)  # fmt: skip
    if done.returncode > 1:  # 1 is git's word for no match
        raise OSError((done.stderr or 'git grep failed').strip()[:300])
    names = frozenset(_SPLIT.split(line.strip().strip('"'))[-1] for line in done.stdout.splitlines())
    return None if names & {'py', '.py'} else names


def unread(path: str, named: AbstractSet[str] | None) -> bool:
    """Whether no Rust build can read *path*, *named* being the tree's :func:`named_python`."""
    where = PurePosixPath(path)
    if where.suffix == '.py':
        return named is not None and where.name not in named
    return where.name == 'uv.lock' or where.suffix == '.md' or where.parts[0] in _UNREAD_ROOTS


def digest(root: Path, tree: str) -> str:
    """The sha256 over the mode, object and path of every file of git tree *tree* a Rust build can read."""
    named = named_python(root, tree)
    done = _door.run(['git', 'ls-tree', '-r', '-z', tree], cwd=root, capture_output=True, text=True, encoding='utf-8',
                     timeout=120, check=True)  # fmt: skip
    entries = (entry for entry in done.stdout.split('\0') if entry)
    read = sorted(entry for entry in entries if not unread(entry.split('\t', 1)[1], named))
    return hashlib.sha256('\0'.join(read).encode()).hexdigest()


# ORIGINAL: 2026-12-25, integrator request: a landing compiles again only what a build can read
__provenance__ = ('original',)

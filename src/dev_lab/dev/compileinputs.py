"""What a Rust build can read of a git tree, as one digest: two trees with the same digest compile alike.

A compile was recorded by its whole tree, so a merge that touched Python alone compiled everything again and waited an
hour for memory (2026-12-25). :func:`digest` covers every tracked file but those :func:`unread` names. That list says
what is SAFE to leave out, never what is Rust: a build script generates code from TOML schemas, a crate may include any
file, so a path nothing is known of is an input.

PYTHON AND THE DATA TREE ARE LEFT OUT UNLESS RUST NAMES THEM. A crate does include one Python file and a few tables of
``data/`` as text, so :func:`named` reads the names out of the string literals of every ``.rs`` file: an include spells
its file there. FAILS CLOSED: a literal being the bare suffix (``".py"``, ``"py"``) is code that picks Python files by
their kind, then all are inputs; a path under ``data/`` counts up to its first placeholder, so ``"data/{name}"`` and a
``join("data")`` make the whole tree an input.

A LANDING'S OWN BOOKKEEPING IS NO INPUT: the freeze file with its receipts, and the test budget of ``pyproject.toml``,
which nearly every landing moves. The rest of that file is one: a build script may generate from a table declared there.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final, cast

import lab_commons.launch as _door

__all__ = ['Named', 'digest', 'named', 'unread']

#: Directories holding agent, editor and CI configuration or prose: no build reads them.
_UNREAD_ROOTS: Final = frozenset({'.claude', '.codex', '.gitea', '.github', '.vscode', 'docs-src'})
#: What the family's own tools write and read: the Python lock, and the freeze with its receipts.
_UNREAD_NAMES: Final = frozenset({'uv.lock', 'freeze.toml', 'freeze.receipt.json'})
_PYPROJECT: Final = 'pyproject.toml'
#: A string literal naming a Python file or the bare suffix, or reaching into the data tree.
_LITERALS: Final = r'"([^"]*\.)?py"|"([^"]*/)?data/[^"]*"|(join|push)\("([^"]*/)?data"\)'
_DATA: Final = 'data/'
_SPLIT: Final = re.compile(r'[/\\]')


@dataclass(frozen=True, slots=True)
class Named:
    """What the Rust text of one tree names in its strings.

    Attributes:
        python: The file names of Python; ``None`` when any Python may be read.
        data: The paths, or their beginnings, under ``data/``.

    """

    python: frozenset[str] | None
    data: tuple[str, ...]


def named(root: Path, tree: str) -> Named:
    """What every ``.rs`` file of git tree *tree* names of Python and of the data tree."""
    done = _door.run(['git', 'grep', '-hoE', _LITERALS, tree, '--', '*.rs'], cwd=root, capture_output=True, text=True,
                     encoding='utf-8', errors='replace', timeout=120, check=False)  # fmt: skip
    if done.returncode > 1:  # 1 is git's word for no match
        raise OSError((done.stderr or 'git grep failed').strip()[:300])
    python: set[str] = set()
    data: set[str] = set()
    for line in cast('str', done.stdout).splitlines():
        said = line.split('"')[1]
        if line.endswith(')'):
            data.add(_DATA)
        elif said.endswith('py') and _DATA not in said:
            python.add(_SPLIT.split(said)[-1])
        else:
            data.add(_DATA + f'/{said}'.split(f'/{_DATA}', 1)[1].split('{', 1)[0])
    return Named(None if python & {'py', '.py'} else frozenset(python), tuple(sorted(data)))


def unread(path: str, names: Named) -> bool:
    """Whether no Rust build can read *path*, *names* being the tree's :func:`named`."""
    where = PurePosixPath(path)
    if path.startswith(_DATA):
        return not path.startswith(names.data)
    if where.suffix == '.py':
        return names.python is not None and where.name not in names.python
    return where.name in _UNREAD_NAMES or where.suffix == '.md' or where.parts[0] in _UNREAD_ROOTS


def digest(root: Path, tree: str) -> str:
    """The sha256 over the mode, object and path of every file of git tree *tree* a Rust build can read."""
    names = named(root, tree)
    done = _door.run(['git', 'ls-tree', '-r', '-z', tree], cwd=root, capture_output=True, text=True, encoding='utf-8',
                     timeout=120, check=True)  # fmt: skip
    entries = (entry.split('\t', 1) for entry in cast('str', done.stdout).split('\0') if entry)
    read = {path: held for held, path in entries if not unread(path, names)}
    if _PYPROJECT in read:
        read[_PYPROJECT] = _declared(root, f'{tree}:{_PYPROJECT}')
    return hashlib.sha256(json.dumps(sorted(read.items())).encode()).hexdigest()


def _declared(root: Path, blob: str) -> str:
    """What the ``pyproject.toml`` *blob* declares, its test budget left out; the text itself where it is no TOML."""
    done = _door.run(['git', 'show', blob], cwd=root, capture_output=True, text=True, encoding='utf-8',
                     timeout=60, check=True)  # fmt: skip
    text = cast('str', done.stdout)
    try:
        declared = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return text
    declared.get('tool', {}).get('dev_lab', {}).get('tests', {}).pop('budget', None)
    return json.dumps(declared, sort_keys=True, default=str)


# ORIGINAL: 2026-12-25, integrator request: a landing compiles again only what a build can read
__provenance__ = ('original',)

"""The vocabulary MANY commits declare, read in ONE git process and held for the process.

:func:`lab_commons.hpc.needsets.vocabulary_at` reads one sha's ``pyproject.toml`` with two git spawns (``ls-tree``
then ``show``). A reader judging every open PR -- ``forge queue`` asks the scarce resources, the waived parts and the
declaration of every served sha -- paid those spawns per sha: about 1.4 s a sha on a large Windows checkout
(a consumer, 2026-12-03). :func:`prefetch` reads every sha's ``pyproject.toml`` in one ``git cat-file --batch``;
:func:`pyproject`, :func:`vocabulary` and :func:`declared` then answer from it, and read one sha alone only when
it was never prefetched.

A full object id names immutable content, so an answer is held for the process, as ``pyproject_at`` holds its own.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.hpc.declared import OutdatedKit, pyproject_at
from lab_commons.hpc.needsets import Vocabulary, read_vocabulary

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

__all__ = ['declared', 'prefetch', 'pyproject', 'vocabulary']

#: Words in a ``cat-file --batch`` header that a body follows: ``<oid> blob <size>``.
_BLOB_HEADER: Final = 3
#: The one git read's bound, seconds.
_GIT_TIMEOUT_S: Final = 60.0
_TEXTS: dict[tuple[str, str], str] = {}  # (root, sha) -> its pyproject text ('' when it has none)


def prefetch(root: Path, shas: Iterable[str], *, timeout_s: float = _GIT_TIMEOUT_S) -> None:
    """Read the ``pyproject.toml`` of every one of *shas* not yet held, in ONE ``git cat-file --batch``.

    A sha carrying no pyproject is held as ``''``; when git cannot answer at all, nothing is held and each sha is
    read alone when asked.
    """
    asked = [sha for sha in dict.fromkeys(shas) if sha and (str(root), sha) not in _TEXTS]
    if not asked:
        return
    try:
        done = _door.run([shutil.which('git') or 'git', '-C', str(root), 'cat-file', '--batch'],
                         input=''.join(f'{sha}:pyproject.toml\n' for sha in asked).encode(),
                         capture_output=True, timeout=timeout_s, check=False)  # fmt: skip
    except subprocess.TimeoutExpired:
        return
    out: bytes = done.stdout
    if done.returncode:
        return
    at = 0
    for sha in asked:  # one answer per line asked, in order
        end = out.find(b'\n', at)
        if end < 0:
            return
        header, at = out[at:end].decode().split(), end + 1
        if len(header) != _BLOB_HEADER:  # '<name> missing': no pyproject at that sha
            _TEXTS[str(root), sha] = ''
            continue
        size = int(header[2])
        _TEXTS[str(root), sha] = out[at : at + size].decode('utf-8', errors='replace')
        at += size + 1


def pyproject(root: Path, sha: str) -> str:
    """The ``pyproject.toml`` text commit *sha* carries (``''`` when none), prefetched or read alone."""
    if (str(root), sha) not in _TEXTS:
        return pyproject_at(root, sha)  # never prefetched: read alone (raises when git cannot read the sha)
    return _TEXTS[str(root), sha]


def vocabulary(root: Path, sha: str) -> Vocabulary:
    """What :func:`~lab_commons.hpc.needsets.vocabulary_at` answers for *sha*, from the prefetched text."""
    return read_vocabulary(pyproject(root, sha))


def declared(root: Path, sha: str) -> tuple[Vocabulary, str]:
    """What :func:`~lab_commons.hpc.needsets.declared_at` answers for *sha*, from the prefetched text."""
    try:
        return vocabulary(root, sha), ''
    except OutdatedKit as why:
        msg = f'declaration at {sha[:12]} refused: {why}'
        raise OutdatedKit(msg) from why
    except ValueError as why:
        return Vocabulary(), f'declaration at {sha[:12]} refused: {why}'


# ORIGINAL: 2026-12-03, the vocabulary many commits declare, read in one git process
__provenance__ = ('original',)

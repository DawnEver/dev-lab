"""The git reads of one promotion's frozen judgment, each kind asked in ONE process.

A process for each object, each commit's paths and each pin's writer made the list of 104 frozen changes take 666 s
over 875 processes, too long to be told from a hang (measured 2026-12-25, a busy Windows box).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path
from subprocess import TimeoutExpired

from lab_commons.launch import run

from dev_lab.dev._frozen_since import GitFailed, GitTimedOut

__all__ = ['Reads']

#: The budget of one read: it answers for the whole span, so it is longer than one object's.
_TIMEOUT_S = 600


class Reads:
    """The objects of *root*, kept once read: :meth:`load` asks for many at once, :meth:`at` answers one."""

    def __init__(self, root: Path) -> None:
        """Nothing is read until it is asked for."""
        self.root = root
        self._held: dict[str, tuple[str, str, bytes] | None] = {}

    def _git(self, *args: str, stdin: bytes = b'') -> bytes:
        argv = ['git', '-c', 'core.quotepath=off', *args]
        try:
            done = run(argv, cwd=self.root, input=stdin, capture_output=True, check=False, timeout=_TIMEOUT_S)
        except TimeoutExpired as expired:
            msg = f'`git {" ".join(args[:3])}` timed out after {_TIMEOUT_S} s in {self.root}'
            raise GitTimedOut(msg) from expired
        if done.returncode != 0:
            said = done.stderr.decode('utf-8', 'replace').strip() or f'exit {done.returncode}, no word from git'
            msg = f'`git {" ".join(args[:3])}` failed in {self.root}: {said}'
            raise GitFailed(msg)
        return done.stdout

    def load(self, names: Iterable[str]) -> None:
        """Read each object of *names* (``<commit>:<path>`` or an id) not held yet, all in one process."""
        asked = [name for name in dict.fromkeys(names) if name not in self._held]
        if not asked:
            return
        out = self._git('cat-file', '--batch', stdin=''.join(f'{name}\n' for name in asked).encode())
        at = 0
        for name in asked:
            end = out.index(b'\n', at)
            head = out[at:end].decode('utf-8', 'replace').rsplit(' ', 2)
            at = end + 1
            match head:
                case [oid, kind, size] if size.isdigit():
                    self._held[name] = (kind, oid, out[at : at + int(size)])
                    at += int(size) + 1
                case _:  # git says it is missing
                    self._held[name] = None

    def at(self, name: str) -> bytes | None:
        """The bytes of *name*; ``None`` when there is no such object."""
        self.load([name])
        held = self._held[name]
        return None if held is None else held[2]

    def found(self, name: str) -> tuple[str, str] | None:
        """The ``(kind, id)`` of *name*; ``None`` when there is no such object."""
        self.load([name])
        held = self._held[name]
        return None if held is None else held[:2]

    def changed(self, commits: Collection[str]) -> dict[str, list[str]]:
        """The paths each of *commits* changes against its parent; a merge's own diff is no change here."""
        paths: dict[str, list[str]] = {commit: [] for commit in commits}
        if not paths:
            return paths
        asked = ''.join(f'{commit}\n' for commit in paths).encode()
        here: list[str] = []
        listed = self._git('diff-tree', '--stdin', '-r', '--root', '--name-only', '--no-renames', stdin=asked)
        for line in listed.decode('utf-8', 'replace').splitlines():
            if line in paths:
                here = paths[line]
            elif line:
                here.append(line)
        return paths

    def writers(self, span: Iterable[str], path: str, words: Collection[str]) -> dict[str, str]:
        """``word -> "<who>, <day>, <commit>: <subject>"``: the newest commit of *span* that wrote it in *path*.

        A commit wrote a word when it changes how often *path* holds it, as ``git log -S`` counts.
        """
        found: dict[str, str] = {}
        if not words:
            return found
        shown = self._git('log', '--full-history', '-p', '-U0', '--format=%x01%an, %as, %h: %s', *span, '--', path)
        for entry in shown.decode('utf-8', 'replace').split('\x01')[1:]:
            said, _, patch = entry.partition('\n')
            lines = [line for line in patch.splitlines() if not line.startswith(('+++ ', '--- '))]
            added = '\n'.join(line[1:] for line in lines if line.startswith('+'))
            removed = '\n'.join(line[1:] for line in lines if line.startswith('-'))
            for word in words:
                if word not in found and added.count(word) != removed.count(word):
                    found[word] = said.strip()
        return found


# ORIGINAL: 2026-12-25, the promotion's list of frozen changes took 11 min in 875 git processes
__provenance__ = ('original',)

"""THE TRAIN'S ENVIRONMENT AND NATIVE STEPS: a reused lock-identical venv, a native rebuild by build identity, cargo.

v1 #442 item 1, steps 1, 4 and 5 (2026-11-30):

* VENV REUSE (:func:`train_venv`): the train worktree takes a LOCK-IDENTICAL environment instead of building one.
  A donor is another worktree of the repository whose current venv is stamped at the train's env key
  (:func:`dev_lab.dev.venvfollow.env_key` over ``pyproject.toml`` and ``uv.lock``) and whose native was built at the
  train's build identity; the train's ``.venv`` pointer is then linked to the donor's published environment
  (:func:`dev_lab.dev.venvcurrent.link_env`). No donor: the tree bootstraps its own
  (:func:`dev_lab.dev.scratchtree.bootstrap`). A linked venv is never rebuilt into -- a donor whose native differs is
  no donor -- and landing unlinks it before the tree goes, so the donor is never touched.
* NATIVE REBUILD BY BUILD IDENTITY (:class:`NativeSeam`): the NARROW seam the build-identity lane plugs into. Its
  three doors are the tree's identity (``None``: the tree builds no native), the identity its venv's native was built
  at, and the rebuild. :func:`native_seam` is the one wiring: the identity is git's own hash of the committed native
  inputs (:data:`NATIVE_INPUTS`), never a name, version or mtime; the rebuild is the stale-native door ``dep --sync``,
  after which the identity is stamped in the venv (:data:`NATIVE_STAMP`).
* CARGO (:func:`cargo_counts`): ``cargo test --workspace`` and ``cargo clippy --workspace --all-targets`` in every
  workspace of the train head, their counts RECORDED as a git note on the head (:data:`NOTES_REF`) -- the record is
  git itself, read back by ``train show`` and the PR body. A failing test refuses the train; clippy is counted.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Final, cast

import lab_commons.launch as _door

from dev_lab.dev.cargostep import workspaces_at
from dev_lab.dev.checkout import git_out, worktrees
from dev_lab.dev.scratchtree import bootstrap
from dev_lab.dev.venvcurrent import link_env
from dev_lab.dev.venvfollow import env_key, stale, venv_python
from dev_lab.dev.venvpointer import POINTER, current

__all__ = [
    'NATIVE_INPUTS',
    'NATIVE_STAMP',
    'NOTES_REF',
    'CargoCounts',
    'NativeSeam',
    'cargo_counts',
    'donor',
    'native_seam',
    'native_step',
    'parse_cargo',
    'read_counts',
    'record_counts',
    'train_venv',
]

#: The committed paths whose git hash IS the native build identity: the Rust tree (its ``Cargo.lock`` inside).
NATIVE_INPUTS: Final = ('rust',)
#: The file in a venv naming the build identity its native was built at.
NATIVE_STAMP: Final = '.native-identity'
#: The notes ref the train's cargo counts are recorded on, one note per train head.
NOTES_REF: Final = 'refs/notes/train'
_CARGO: Final = shutil.which('cargo') or 'cargo'
_RESULT: Final = re.compile(r'test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored')
_LINT: Final = re.compile(r'^\S.*?:\d+:\d+: (warning|error):', re.MULTILINE)


@dataclass(frozen=True)
class NativeSeam:
    """The build-identity doors the train composes; :func:`native_seam` wires the real ones."""

    #: The tree's native build identity; ``None`` when it builds no native.
    identity: Callable[[Path], str | None]
    #: The identity the native in a checkout's venv was built at; ``None`` when unrecorded.
    installed: Callable[[Path], str | None]
    #: Rebuild the native into the tree's OWN venv; its exit code.
    rebuild: Callable[[Path], int]


def _identity(tree: Path) -> str | None:
    found = [(git_out(tree, 'rev-parse', '--verify', '--quiet', f'HEAD:{one}') or '').strip() for one in NATIVE_INPUTS]
    return '+'.join(found) if any(found) else None


def _installed(checkout: Path) -> str | None:
    stamp = current(checkout) / NATIVE_STAMP
    return stamp.read_text(encoding='utf-8').strip() if stamp.is_file() else None


def _rebuild(tree: Path) -> int:
    argv = [str(venv_python(tree)), '-m', 'dev_lab.dev.dep', '--sync']
    done = cast('subprocess.CompletedProcess[bytes]', _door.run(argv, cwd=tree, check=False))
    if done.returncode == 0 and (identity := _identity(tree)):
        (current(tree) / NATIVE_STAMP).write_text(identity, encoding='utf-8')
    return done.returncode


def native_seam() -> NativeSeam:
    """The real doors: git's hash of the native inputs, the venv's stamp, ``dep --sync``."""
    return NativeSeam(identity=_identity, installed=_installed, rebuild=_rebuild)


def donor(root: Path, tree: Path, seam: NativeSeam) -> Path | None:
    """The published environment of another worktree at *tree*'s env key and native identity; ``None`` when none."""
    key, identity = env_key(tree), seam.identity(tree)
    for path, _ in worktrees(root) or ():
        if path.resolve() == tree.resolve() or stale(path) is not None or env_key(path) != key:
            continue
        if identity is None or seam.installed(path) == identity:
            return current(path).resolve()
    return None


def train_venv(
    root: Path, seam: NativeSeam | None = None, make: Callable[[Path], int] = bootstrap
) -> Callable[[Path], int]:
    """The lane's venv step for a train: link a lock-identical donor's environment, else *make* the tree's own."""

    def venv(tree: Path) -> int:
        if (found := donor(root, tree, seam or native_seam())) is None:
            return make(tree)
        link_env(tree / POINTER, found)
        return 0

    return venv


def native_step(tree: Path, seam: NativeSeam) -> str:
    """Rebuild the tree's native when its venv's identity differs from the tree's; ``''`` done, else the refusal."""
    identity = seam.identity(tree)
    if identity is None or seam.installed(tree) == identity:
        return ''
    if (tree / POINTER).is_symlink() or (tree / POINTER).is_junction():
        return f'{tree}: its venv is a reused donor`s, whose native differs; nothing rebuilds into it. Door: rebuild'
    if code := seam.rebuild(tree):
        return f'the native rebuild exited {code} in {tree}. Door: python -m dev_lab.dev.dep --sync (in {tree})'
    return ''


@dataclass(frozen=True)
class CargoCounts:
    """The train head's cargo record: tests passed, failed, ignored; clippy warnings and errors."""

    passed: int = 0
    failed: int = 0
    ignored: int = 0
    warnings: int = 0
    errors: int = 0

    def line(self) -> str:
        """The counts as one line."""
        return (
            f'cargo test: {self.passed} passed, {self.failed} failed, {self.ignored} ignored; '
            f'clippy: {self.warnings} warning(s), {self.errors} error(s)'
        )


def parse_cargo(test_out: str, clippy_out: str) -> CargoCounts:
    """The counts in ``cargo test`` and ``cargo clippy --message-format=short`` output."""
    results = [tuple(map(int, one)) for one in _RESULT.findall(test_out)]
    lints = _LINT.findall(clippy_out)
    return CargoCounts(
        passed=sum(one[0] for one in results),
        failed=sum(one[1] for one in results),
        ignored=sum(one[2] for one in results),
        warnings=lints.count('warning'),
        errors=lints.count('error'),
    )


def _cargo(command: Sequence[str], cwd: Path) -> tuple[int, str]:
    done = cast(
        'subprocess.CompletedProcess[str]',
        _door.run(
            list(command), cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False
        ),
    )
    return done.returncode, done.stdout + done.stderr


def cargo_counts(
    tree: Path, run: Callable[[Sequence[str], Path], tuple[int, str]] = _cargo
) -> tuple[CargoCounts | None, str]:
    """Test and lint every workspace of the train head: ``(counts, '')``, ``(None, '')`` with none, or the refusal."""
    total, refused = CargoCounts(), ''
    places = [tree / PurePosixPath(ws).parent for ws in workspaces_at(tree, 'HEAD')]
    if not places:
        return None, ''
    for cwd in places:
        tested, test_out = run([_CARGO, 'test', '--workspace'], cwd)
        _, lint_out = run([_CARGO, 'clippy', '--workspace', '--all-targets', '--message-format=short'], cwd)
        found = parse_cargo(test_out, lint_out)
        total = CargoCounts(*(a + b for a, b in zip(asdict(total).values(), asdict(found).values(), strict=True)))
        if tested and not refused:
            refused = f'`cargo test --workspace` exited {tested} in {cwd}. Door: fix the member, rebuild'
    return total, refused


def record_counts(tree: Path, counts: CargoCounts) -> None:
    """Record *counts* on the train head as a note under :data:`NOTES_REF`, replacing an earlier one."""
    text = json.dumps(asdict(counts), sort_keys=True)
    if git_out(tree, 'notes', f'--ref={NOTES_REF}', 'add', '-f', '-m', text, 'HEAD') is None:
        msg = f'git could not record the cargo counts on the train head in {tree}'
        raise OSError(msg)


def read_counts(tree: Path) -> CargoCounts | None:
    """The counts recorded on the train head, or ``None``."""
    text = git_out(tree, 'notes', f'--ref={NOTES_REF}', 'show', 'HEAD')
    return CargoCounts(**json.loads(text)) if text and text.strip() else None

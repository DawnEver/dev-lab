"""REVIEW-WAIVED-FOR-TEST-OR-FORMAT (user ruling D219, after D218 (3)): a break-glass landing the review cannot change.

Break-glass asks a contracts-tier head for a non-author forge review at that head
(:func:`dev_lab.dev.forgegates.breakglass_walls`). A landing whose every change is under ``tests/`` or is exactly what
the family's formatter writes cannot change behavior, so :func:`waived` lifts that ask for it; anything else keeps
the review as before.

What lands is everything the landed sha holds that its base does not (``merge-base..sha``): a test-only tip never
carries a source commit below it. A ``.py`` / ``.rs`` change is format-only when ``ruff format`` / ``rustfmt``,
re-run here on the merge-base text, reproduces the new text EXACTLY; a new or deleted file outside ``tests/`` never is.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.netverb import run_network_verb

if TYPE_CHECKING:
    from dev_lab.dev.forgework import PullRequest

__all__ = ['RULE', 'beyond', 'formatted', 'waived']

_GIT: Final = shutil.which('git') or 'git'

#: The rule a waived landing names (docs-src/dev/refusals.md#review-waived-for-test-or-format).
RULE: Final = 'REVIEW-WAIVED-FOR-TEST-OR-FORMAT'

#: A formatter: (checkout, repository path, old text) -> the formatted text, or ``None`` when it could not run.
Formatter = Callable[[Path, str, str], 'str | None']


def _run(root: Path, argv: list[str], given: str | None = None) -> subprocess.CompletedProcess[str]:
    return _door.run(argv, cwd=root, input=given, capture_output=True, text=True, encoding='utf-8', check=False,
                     timeout=120)  # fmt: skip


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(root, [_GIT, '-C', str(root), *args])


def _edition(root: Path) -> str:
    """The Cargo edition rustfmt formats by (D219 (2): the edition plus the pinned toolchain is the style)."""
    try:
        cargo = tomllib.loads((root / 'Cargo.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return '2021'
    package = cargo.get('workspace', {}).get('package', cargo.get('package', {}))
    return str(package.get('edition', '2021'))


def formatted(root: Path, path: str, text: str) -> str | None:
    """*text* of *path* as the family's formatter writes it (ruff for ``.py``, rustfmt for ``.rs``), else ``None``."""
    if path.endswith('.py'):
        argv = [sys.executable, '-m', 'ruff', 'format', '--stdin-filename', path, '-']
    elif path.endswith('.rs'):
        argv = [shutil.which('rustfmt') or 'rustfmt', '--edition', _edition(root), '--emit', 'stdout']
    else:
        return None
    done = _run(root, argv, text)
    return done.stdout if done.returncode == 0 else None


def beyond(root: Path, base: str, sha: str, *, formatter: Formatter = formatted) -> tuple[str, ...] | None:
    """The paths *sha* changes over *base* that are neither under ``tests/`` nor formatter output.

    ``None`` when the two share no history (nothing can be judged, so nothing is waived).
    """
    if (fork := _git(root, 'merge-base', base, sha)).returncode != 0:
        return None
    parent = fork.stdout.strip()
    listed = _git(root, 'diff', '--name-status', '--no-renames', '-z', parent, sha).stdout.split('\0')
    found: list[str] = []
    for status, path in zip(listed[0::2], listed[1::2], strict=False):
        if path.startswith('tests/'):
            continue
        new = _git(root, 'show', f'{sha}:{path}').stdout if status == 'M' else None
        if new is None or formatter(root, path, _git(root, 'show', f'{parent}:{path}').stdout) != new:
            found.append(path)
    return tuple(sorted(found))


def waived(root: Path, pull: PullRequest) -> bool:
    """Whether *pull*'s head (an ``--at`` pull: that sha) lands only tests and formatter output over its base.

    A head this checkout does not hold is never waived (nothing fetched, nothing judged); otherwise the base is
    fetched fresh through the retry door first.
    """
    if _git(root, 'cat-file', '-e', f'{pull.head_sha}^{{commit}}').returncode != 0:
        return False
    ref = f'refs/remotes/origin/{pull.base}'
    run_network_verb([_GIT, 'fetch', '--quiet', 'origin', f'+refs/heads/{pull.base}:{ref}'], cwd=root)
    return beyond(root, ref, pull.head_sha) == ()


__provenance__ = ('original',)

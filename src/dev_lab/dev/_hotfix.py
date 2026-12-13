"""The hotfix door's two judgments (user ruling D218 (3)): ``forge pr breakglass N --hotfix`` (PROPOSED).

A HOTFIX lands a test-only or format-only commit onto integration FROM the task's integration branch, never from a
side branch (D558 forbids the side heads small fixes used to ride). It is a MODE of break-glass, never a second
merge path: once both judgments pass, the commit lands exactly as ``pr breakglass N --at <sha>`` lands one
(:mod:`dev_lab.dev.forgebreakglass`, the wave server's merge of that sha); ``--hotfix`` therefore needs ``--at``.

* :func:`gated` -- the break-glass landing gate with both walls in front, each a :data:`RULE` wall.
* :func:`source_refusal` -- the PR's head must be ``pr/<task>/integration``; any other names itself and the door.
* :func:`scope_refusal` -- what lands is everything *sha* holds that integration does not (``merge-base..sha``):
  each changed path is under ``tests/``, or is a Python / Rust file whose new text the formatter reproduces EXACTLY
  from its text at the merge-base (``ruff format`` / ``rustfmt``, re-run here). Anything else is refused naming the
  normal door, the task PR.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgework import Client, PullRequest
from dev_lab.dev.netverb import run_network_verb

__all__ = ['NORMAL_DOOR', 'RULE', 'formatted', 'gated', 'scope_refusal', 'source_refusal']

_GIT: Final = shutil.which('git') or 'git'

#: The one source branch a hotfix lands from (ONE-BRANCH-PER-SESSION, D558).
_SOURCE: Final = re.compile(r'pr/[^/]+/integration')

#: The rule every hotfix wall names (docs-src/dev/refusals.md#hotfix-scope).
RULE: Final = 'HOTFIX-SCOPE'

#: Where a commit the hotfix door refuses goes instead.
NORMAL_DOOR: Final = (
    'Door: land it by the normal door, the task PR (mark it ready: python -m dev_lab.dev.forge pr ready <n>; the '
    'integrator lands it), or split the test-only / format-only part into its own commit'
)

#: A formatter: (checkout, repository path, old text) -> the formatted text, or ``None`` when it could not run.
Formatter = Callable[[Path, str, str], 'str | None']
#: A landing gate (:func:`dev_lab.dev.forgelanding.breakglass_landing`'s shape).
Gates = Callable[[Path, Client, PullRequest], Sequence[Wall]]


def source_refusal(head: str) -> str | None:
    """``None`` when *head* is a task's integration branch, else the refusal naming it."""
    if _SOURCE.fullmatch(head):
        return None
    return (
        f"--hotfix lands only from a task integration branch pr/<task>/integration, and this PR's head is {head} "
        f'(D218 (3); a side head is what D558 forbids): commit the fix on pr/<task>/integration and name that PR'
    )


def _run(root: Path, argv: list[str], given: str | None = None) -> subprocess.CompletedProcess[str]:
    return _door.run(argv, cwd=root, input=given, capture_output=True, text=True, encoding='utf-8', check=False,
                     timeout=120)  # fmt: skip


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(root, [_GIT, '-C', str(root), *args])


def _edition(root: Path) -> str:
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


def _blob(root: Path, rev: str, path: str) -> str:
    return _git(root, 'show', f'{rev}:{path}').stdout


def scope_refusal(root: Path, base: str, sha: str, *, formatter: Formatter = formatted) -> str | None:
    """``None`` when all *sha* brings over *base* is under ``tests/`` or formatter output, else the refusal."""
    if (fork := _git(root, 'merge-base', base, sha)).returncode != 0:
        return f'{sha[:12]} shares no history with {base}: nothing to judge'
    parent = fork.stdout.strip()
    listed = _git(root, 'diff', '--name-status', '--no-renames', '-z', parent, sha).stdout.split('\0')
    beyond: list[str] = []
    for status, path in zip(listed[0::2], listed[1::2], strict=False):
        if path.startswith('tests/'):
            continue
        new = _blob(root, sha, path) if status == 'M' else None
        if new is None or formatter(root, path, _blob(root, parent, path)) != new:
            beyond.append(path)
    if not beyond:
        return None
    return (
        f'--hotfix lands only test-only (tests/**) or format-only (ruff format / rustfmt output, re-run on the '
        f'merge-base {parent[:12]}) changes, and {sha[:12]} also changes {", ".join(sorted(beyond))}'
    )


def gated(gates: Gates) -> Gates:
    """*gates* behind the hotfix walls: the PR's head must be ``pr/<task>/integration`` and the landed sha in scope.

    The landed sha is the one the gates judge (``--at`` hands them the PR with ``head_sha`` set to it); integration
    is fetched fresh, through the retry door, before the scope is read against it.
    """

    def judged(root: Path, client: Client, pull: PullRequest) -> Sequence[Wall]:
        if (cause := source_refusal(pull.head)) is None:
            ref = f'refs/remotes/origin/{pull.base}'
            run_network_verb([_GIT, 'fetch', '--quiet', 'origin', f'+refs/heads/{pull.base}:{ref}'], cwd=root)
            cause = scope_refusal(root, ref, pull.head_sha)
        return [Wall(RULE, cause, NORMAL_DOOR)] if cause else gates(root, client, pull)

    return judged


__provenance__ = ('original',)

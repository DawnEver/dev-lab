"""``dep --lock-upgrade``'s pins and its frozen-manifest cause (PROPOSED ``--pin``, a seat's walls 2026-12-11).

:func:`pin_git` holds a git-sourced package at an exact commit through the lock itself, so a plain ``uv lock`` keeps
it; :func:`pending_frozen_manifests` names the frozen ``Cargo.toml`` a failed lock waited on, with its door.
"""

from __future__ import annotations

import re
import sys
import tomllib
from typing import TYPE_CHECKING, Any, Final

import lab_commons.launch as _door

from dev_lab.dev import frozen

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

__all__ = ['frozen_manifest_note', 'git_locked', 'pending_frozen_manifests', 'pin_git']

#: A git source line of ``uv.lock``: ``source = { git = "<url>#<commit>" }``.
_GIT_SOURCE: Final = re.compile(r'^(source = \{ git = "[^"#]*#)([0-9a-f]{40})(" \})$', re.MULTILINE)
_FULL_SHA: Final = re.compile(r'[0-9a-f]{40}')
#: The first requirement a lock row records of a project's own manifest (:func:`pin_git` drops it).
_FIRST_REQUIREMENT: Final = re.compile(r'(requires-dist = \[)(?:\n[^\n\]]*(?=\n)|\{[^}]*\}(?:, )?)')


def _lock_rows(root: Path) -> list[dict[str, Any]]:
    try:
        rows = tomllib.loads((root / 'uv.lock').read_text(encoding='utf-8')).get('package', [])
    except OSError, ValueError:
        return []
    return [row for row in rows if isinstance(row, dict)]


def git_locked(root: Path) -> frozenset[str]:
    """The packages *root*'s ``uv.lock`` sources from git."""
    return frozenset(str(row.get('name')) for row in _lock_rows(root) if 'git' in row.get('source', {}))


def pin_git(root: Path, pins: Mapping[str, str], *, write: bool) -> list[str]:
    """Point each git-sourced *pins* row of *root*'s lock at its REV; the refusals (a REV not a full commit).

    A plain ``uv lock`` then keeps that commit (uv prefers the locked revision), so the pin needs no hand edit. The
    lock's record of the manifest is spoiled too, for uv takes a lock that satisfies the manifest as it stands and
    never reads the new commit: its row kept the old commit's version and requirements (measured 2026-12-26: a
    version two commits old beside the new commit, and a kit that called its own environment stale). uv writes the
    record again as it resolves.
    Nothing is written when *write* is false (a dry run) or anything is refused.
    """
    git = git_locked(root)
    problems = [
        f'--pin {name}={rev}: {name} is git-sourced, so REV must be the full 40-hex commit (git rev-parse {rev} '
        f'in its checkout names it)'
        for name, rev in sorted(pins.items())
        if name in git and not _FULL_SHA.fullmatch(rev)
    ]
    if problems or not write or not any(name in git for name in pins):
        return problems
    lock = root / 'uv.lock'
    text = lock.read_text(encoding='utf-8')
    for name, rev in pins.items():
        if name in git:
            head, sep, rest = text.partition(f'[[package]]\nname = "{name}"\n')
            block, nxt, tail = rest.partition('\n[[package]]')
            text = head + sep + _GIT_SOURCE.sub(lambda m, r=rev: f'{m[1]}{r}{m[3]}', block, count=1) + nxt + tail
    lock.write_bytes(_FIRST_REQUIREMENT.sub(r'\1', text).encode('utf-8'))
    return []


def pending_frozen_manifests(root: Path) -> list[str]:
    """Each frozen ``Cargo.toml`` of *root* whose working copy left its pin: a change awaiting the user's grant.

    uv builds a maturin project's metadata from that manifest, so a lock run fails while it is pending.
    """
    try:
        freeze = (
            frozen.parse((root / frozen.FREEZE_FILE).read_text(encoding='utf-8')) if frozen.declared(root) else None
        )
    except OSError, ValueError:
        return []
    frozen_rows: Mapping[str, str] = freeze.frozen if freeze is not None else {}
    manifests = {path: oid for path, oid in frozen_rows.items() if path.endswith('Cargo.toml')}

    def blob(path: str) -> tuple[str, str] | None:
        found = _door.run(['git', '-C', str(root), 'hash-object', '--', path], capture_output=True, text=True,
                          encoding='utf-8', check=False, timeout=30)  # fmt: skip
        return ('blob', found.stdout.strip()) if (root / path).is_file() and not found.returncode else None

    return frozen.judge(frozen.Freeze(manifests), blob)


def frozen_manifest_note(root: Path, pending: Sequence[str]) -> str:
    """The cause and door of a lock that failed while frozen manifests await their grant."""
    return (
        f'REFUSED (FROZEN-MANIFEST-PENDING): the lock could not be built while {"; ".join(pending)} -- uv builds the '
        'project metadata (maturin) from that manifest, so the relock waits on the change. Door: grant it '
        f'(`{sys.executable} -m dev_lab.dev.frozen request`, the user`s code through `dev_lab.ops.consent grant`, '
        f'then `frozen receipt <credential>`), then relock: {sys.executable} -m dev_lab.dev.dep --lock-upgrade '
        f'{root}; or restore the manifest to its pin and relock now'
    )

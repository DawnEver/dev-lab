"""USER-FROZEN-FILES before a break-glass merge: a PR head changing a frozen path needs the user's receipt.

Break-glass bypasses the forge's tests, so the frozen-files pre-commit (:mod:`dev_lab.dev.frozen`) would only meet
an unreceipted frozen change AFTER it landed, refusing every later commit on integration. :func:`problems` judges the
PR head with frozen's own predicate -- the head's ``freeze.toml`` parsed by :func:`dev_lab.dev.frozen.parse`, its
changed rows against the receipts it holds by :func:`dev_lab.dev.frozen.consent_problems` (per-row receipts), every
pinned object by :func:`dev_lab.dev.frozen.judge`, and rows-mode rows by :mod:`dev_lab.dev._frozen_rows` against a
covering receipt or the ``User-Ruling`` trailers the PR's commits carry -- and
only when the PR's diff touches a frozen path. A repo declaring no freeze is unaffected.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from lab_commons.launch import run

from dev_lab.dev import _frozen_receipts, _frozen_rows, frozen
from dev_lab.dev.forge import fetch_origin

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ['DOOR', 'problems']

#: How a refused PR passes: the user's receipt for a pinned path, a cited ruling for a rows-mode row.
DOOR = (
    f'get the user`s receipt for the change -- re-pin {frozen.FREEZE_FILE} on the PR branch, `python -m '
    f'dev_lab.dev.frozen request`, the user`s code, then `python -m dev_lab.dev.frozen receipt <credential.json>` and '
    f'commit {frozen.FREEZE_FILE} with {frozen.RECEIPT_FILE}; for a rows-mode row, {_frozen_rows.DOOR} -- or revert '
    'the frozen change; push, then rerun break-glass'
)


def _git(root: Path, *args: str) -> str | None:
    done = run(['git', '-c', 'core.quotepath=off', *args], cwd=root, capture_output=True, check=False, timeout=60)
    return done.stdout.decode('utf-8') if done.returncode == 0 else None


def _covers(paths: frozenset[str], name: str) -> bool:
    return any(name == p or name.startswith(f'{p.rstrip("/")}/') for p in paths)


def problems(root: Path, base: str, head: str, *, fetch: Callable[[Path], None] | None = None) -> list[str]:
    """Why PR *head* (into branch *base*) may not land in *root*; empty when nothing frozen moved unreceipted."""
    if not frozen.declared(root):
        return []
    (fetch or fetch_origin)(root)
    since = _git(root, 'merge-base', f'refs/remotes/origin/{base}', head)
    if since is None:
        return [f'{head[:12]} cannot be judged: no merge base with origin/{base} in {root}']
    since = since.strip()

    def at(ref: str, path: str) -> str | None:
        return _git(root, 'show', f'{ref}:{path}')

    try:
        before: frozen.Freeze | None = frozen.parse(at(since, frozen.FREEZE_FILE) or '')
    except ValueError:
        before = None
    text = at(head, frozen.FREEZE_FILE)
    try:
        after = frozen.parse(text or '')
    except ValueError as exc:
        return [f'{frozen.FREEZE_FILE} at {head[:12]}: {exc}']
    pinned = frozenset({*(before.frozen if before else ()), *after.frozen, frozen.RECEIPT_FILE})
    names = (_git(root, 'diff', '--name-only', '-z', since, head) or '').split('\0')
    repo = frozen.repo_name(root)
    held_text = at(head, frozen.RECEIPT_FILE)
    receipt = None if held_text is None else held_text.encode()
    found: list[str] = []
    if any(_covers(pinned, n) for n in names if n):
        found += frozen.consent_problems(repo, before, after, receipt)
        found += frozen.judge(after, lambda p: _object(root, head, p))
    rowed = frozenset(after.rows)
    held, _ = _frozen_receipts.covered(repo, receipt, frozen.issuer_key())
    needs = [
        need
        for name in sorted(n for n in names if n.endswith('.toml') and _covers(rowed, n))
        for need, key, digest in _frozen_rows.changes(name, at(since, name), at(head, name))
        if _frozen_receipts.Row(name, key, digest) not in held
    ]
    if needs and not _frozen_rows.citations((_git(root, 'log', '--format=%B', f'{since}..{head}') or '',)):
        found += needs
    return found


def _object(root: Path, head: str, path: str) -> tuple[str, str] | None:
    oid = _git(root, 'rev-parse', '--verify', '-q', f'{head}:{path}')
    if oid is None:
        return None
    kind = _git(root, 'cat-file', '-t', oid.strip())
    return (kind or 'blob').strip(), oid.strip()

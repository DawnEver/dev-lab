"""After a successful environment change: migrate the ledger, refresh auto-mode, write the IR, re-render on a relock.

LEDGER-MIGRATES-ON-INSTALL runs before anything in the new environment opens the ledger; the auto-mode prose is
rendered in its own process so this door imports nothing of the forge it does not need.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Any

from lab_commons.log import emit

from dev_lab.dev._dep_network import CHILD_WALL_S
from dev_lab.dev.boxmigrate import migrate as migrate_box

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__all__ = ['after_sync', 'generate_ir', 'refresh_automode', 'rerender', 'retire_anchors']


def after_sync(root: Path, python: str, *, run: Callable[..., Any], relocked: bool = False) -> int:
    """Migrate *python*'s box ledger, refresh *root*'s auto-mode, write its declared IR; after a relock, re-render.

    The exit code is the migration's, else the generation's, else the re-render's.
    """
    migrated = migrate_box(python, run=run)
    refresh_automode(root, python, run=run)
    return migrated or generate_ir(root, python, run=run) or (rerender(root, python, run=run) if relocked else 0)


def generate_ir(root: Path, python: str, *, run: Callable[..., Any]) -> int:
    """Write *root*'s generated IR (``irschema generate``) under *python* when *root* declares an IR schema.

    The generated package is git-ignored, so a fresh worktree has none, and a package that imports it dies on every
    verb, ``help`` included (2026-12-17: ``ModuleNotFoundError: <pkg>.contracts.generated`` after bootstrap and
    sync). It runs under the environment just made: its dev-lab is the generator the fingerprints name. The writer
    rewrites only a file whose content differs, so a current tree is left untouched. A repo declaring no
    ``[tool.dev_lab.ir_schema]`` runs nothing.
    """
    try:
        manifest = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return 0  # no readable manifest declares nothing; the sync itself names a malformed one
    if 'ir_schema' not in manifest.get('tool', {}).get('dev_lab', {}):
        return 0
    argv = [python, '-m', 'dev_lab.dev.irschema', '--root', str(root), 'generate']
    code = run(argv, check=False, timeout=CHILD_WALL_S, cwd=root).returncode
    if code:
        door = ' '.join(argv)
        emit(
            f'REFUSED: `{door}` exited {code}: {root} declares [tool.dev_lab.ir_schema] and its generated IR is not '
            'written, so its package cannot import -- fix the refusal it printed above, then rerun that door',
            flush=True,
        )
    return code


def rerender(root: Path, python: str, *, run: Callable[..., Any]) -> int:
    """Re-render *root*'s family files (the one door, :data:`~dev_lab.dev.famfiles.RENDER_COMMAND`) under *python*.

    The rendered files (``deny-rules.json`` among them) depend on the dev-lab the lock now pins, so a relock that
    left them stale reds the repo's own suite (2026-11-28: a consumer relocked dev-lab through this door
    and its deny rules were re-rendered by hand a commit later). *python* is the environment the sync just made,
    which holds the NEW pin; the caller's interpreter holds the old one. The renders are left in the tree beside
    the lock, to be committed with it.
    """
    from dev_lab.dev.famfiles import RENDER_COMMAND  # noqa: PLC0415 -- the render door, only on a relock

    argv = [python, '-m', RENDER_COMMAND.split()[-1], '--repo', str(root)]
    code = run(argv, check=False, timeout=CHILD_WALL_S, cwd=root).returncode
    if code:
        emit(
            f'REFUSED: the relock moved the lock, but `{RENDER_COMMAND} --repo {root}` exited {code} under {python}: '
            'the family files are stale against the new pin -- fix the renderer it names, then rerun that door',
            flush=True,
        )
    else:
        emit(
            f'[dep] relock: re-rendered the family files under the new pin ({RENDER_COMMAND}); commit them with it',
            flush=True,
        )
    return code


def refresh_automode(root: Path, python: str, *, run: Callable[..., Any]) -> None:
    """Render the checkout's machine-local auto-mode prose (:mod:`dev_lab.dev.automode`), in its own process.

    It runs under *python*, the environment the sync just made: the caller's interpreter may live in an env that
    sync has retired (a missing executable is FileNotFoundError, which killed ``forge sync`` on 2026-11-20). It
    always exits 0 and prints why it wrote nothing when a fleet source is unreadable here, so it never fails the sync.
    """
    run(
        [python, '-m', 'dev_lab.dev.automode', 'write', '--repo', str(root)],
        check=False,
        timeout=CHILD_WALL_S,
        cwd=root,
    )


def retire_anchors(paths: Sequence[Path]) -> tuple[str, ...]:
    """H2, REMEDIED. Delete every anchor that exists, and return what was retired.

    DELETED rather than rewritten to FAIL: a missing anchor cannot be mistaken for a verdict about
    anything, whereas a synthetic FAIL line would put on record a result that no run produced.
    """
    retired = [path for path in paths if path.exists()]
    for path in retired:
        path.unlink()
    return tuple(str(path) for path in retired)

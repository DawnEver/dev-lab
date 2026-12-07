"""SESSION-WORKTREE-CAP: one agent session holds at most ``[dev] session_worktrees`` linked worktrees of a repository.

User design 2026-12-07: a session that cuts a tree per idea and never reclaims one fills the disk and the reclaim
budget for every session on the box. The limit is the effective ``[dev] session_worktrees`` of this machine
(:func:`dev_lab.dev.devdeclared.this_machine`: the family's default, a host file's override); undeclared, nothing is
capped. A human shell (no native session, :func:`dev_lab.dev.native_session.current`) is never capped.

WHICH TREES ARE THE SESSION'S (:func:`held`), each read without running the tree's own git:

* the MARKER -- the file :data:`MARKER` in the tree's git admin directory, holding the session identity, written by
  every door that makes a tree (``worktrees --add``, ``task start``/take) the moment it is made;
* the TRAILER -- the tree's tip commit carries this session's ``Lab-Session`` (:data:`TRAILER`), which covers a tree
  a raw ``git worktree add`` made once the session committed in it. One ``git log --no-walk`` reads every tip.

WHERE IT IS CHECKED: ``worktrees --add`` (:func:`dev_lab.dev.scratchtree.lane`) and ``task start``/take
(:mod:`dev_lab.dev.taskclaim`) refuse before they write; the agent guard's row
(:mod:`dev_lab.dev._deny_sessiontrees_row`) prefilters a raw ``git worktree add`` and asks ``--admit`` here. Every
refusal names the count, the limit, the trees, and the door: remove a landed tree through the cleanup verb
(:mod:`dev_lab.dev.worktrees`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Final

from dev_lab.dev import devdeclared, harness
from dev_lab.dev.checkout import git_answer
from dev_lab.dev.native_session import current

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['KEY', 'MARKER', 'RULE', 'TRAILER', 'cap', 'check', 'held', 'main', 'mark', 'marker', 'refusal']

RULE: Final = 'SESSION-WORKTREE-CAP'
#: The ``[dev]`` key declaring the cap (a positive int; family default, a host may override).
KEY: Final = 'session_worktrees'
#: The file in a linked tree's git admin directory naming the session that made it.
MARKER: Final = 'lab-session'
#: The commit trailer naming a commit's session (:data:`dev_lab.dev.labsession.TRAILER`, spelled here to keep this
#: hook-path module off labsession's forge imports).
TRAILER: Final = 'Lab-Session'
HAZARD: Final = 'every tree a session keeps costs the box its disk and every session its reclaim budget.'


def cap() -> int | None:
    """The effective ``[dev] session_worktrees`` of this machine; ``None`` when undeclared or unreadable (no cap)."""
    try:
        value = devdeclared.this_machine().get(KEY)
    except OSError, ValueError:
        return None
    return value if type(value) is int and value > 0 else None


def _admin(tree: Path) -> Path | None:
    """The git admin directory of linked tree *tree*, from its ``.git`` file; ``None`` for none."""
    try:
        line = (tree / '.git').read_text(encoding='utf-8').strip()
    except OSError:
        return None
    if not line.startswith('gitdir:'):
        return None
    admin = Path(line.removeprefix('gitdir:').strip())
    return admin if admin.is_absolute() else (tree / admin).resolve()


def mark(tree: Path, session: str) -> None:
    """Record *session* as the maker of linked tree *tree*; nothing for a human shell or an unreadable tree."""
    admin = _admin(tree)
    if session and admin is not None and admin.is_dir():
        (admin / MARKER).write_text(session + '\n', encoding='utf-8')


def marker(tree: Path) -> str:
    """The session that made *tree* per its marker; ``''`` when none."""
    admin = _admin(tree)
    try:
        return (admin / MARKER).read_text(encoding='utf-8').strip() if admin is not None else ''
    except OSError:
        return ''


def _linked(root: Path) -> list[tuple[Path, str]]:
    """``(path, HEAD sha)`` of every LINKED worktree of *root* that stands on disk."""
    out, _ = git_answer(root, 'worktree', 'list', '--porcelain')
    found: list[tuple[Path, str]] = []
    path, head = None, ''
    for line in [*(out or '').splitlines(), '']:
        if line.startswith('worktree '):
            path, head = Path(line.removeprefix('worktree ').strip()), ''
        elif line.startswith('HEAD '):
            head = line.removeprefix('HEAD ').strip()
        elif not line and path is not None:
            found.append((path, head))
            path = None
    return [(p, h) for p, h in found[1:] if p.is_dir()]


def _signers(root: Path, heads: list[str]) -> dict[str, set[str]]:
    """Each tip sha in *heads* -> the sessions its ``Lab-Session`` trailers name; one ``git log`` for all."""
    if not heads:
        return {}
    form = f'--format=%H%x1f%(trailers:key={TRAILER},valueonly,separator=%x1f)%x1e'
    out, _ = git_answer(root, 'log', '--no-walk=unsorted', form, *heads)
    signed: dict[str, set[str]] = {}
    for record in (out or '').split('\x1e'):
        sha, _, values = record.strip().partition('\x1f')
        if sha:
            signed[sha] = {value.strip() for value in values.split('\x1f') if value.strip()}
    return signed


def held(root: Path, session: str) -> tuple[Path, ...]:
    """The linked worktrees of *root* that are *session*'s: its marker, or its tip's ``Lab-Session``."""
    if not session:
        return ()
    trees = _linked(root)
    signed = _signers(root, sorted({head for _, head in trees if head}))
    return tuple(path for path, head in trees if marker(path) == session or session in signed.get(head, set()))


def refusal(root: Path, session: str, *, limit: int | None) -> str | None:
    """The refusal of one more tree for *session* in *root* at *limit*; ``None`` below it, uncapped or no session."""
    if limit is None or not session:
        return None
    trees = held(root, session)
    if len(trees) < limit:
        return None
    names = ', '.join(sorted(tree.name for tree in trees))
    return (
        f'{RULE}: this session ({session}) holds {len(trees)} of its {limit} worktrees of {root.as_posix()}: {names}. '
        f'{HAZARD}\nDoor: remove a landed one, `python -m dev_lab.dev.worktrees --remove <name>` (or `--prune` '
        'to reclaim every landed tree), then make the new one. The limit is [dev] '
        f'{KEY} (hosts-config: the family default, a host file may override).\n'
        'details: docs-src/dev/refusals.md#session-worktree-cap (dev-lab)'
    )


def check(root: Path) -> str | None:
    """:func:`refusal` for the running session at this machine's :func:`cap`: the doors' one call."""
    return refusal(root, current(), limit=cap())


def _payload_refusal(payload: Mapping[str, object]) -> str | None:
    tool_input = payload.get('tool_input')
    command = str(tool_input.get('command', '')) if isinstance(tool_input, dict) else ''
    if 'worktree' not in command or ' add' not in command:
        return None
    where = Path(harness.context().project_dir or str(payload.get('cwd') or Path.cwd()))
    out, _ = git_answer(where, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not out:
        return None
    return check(Path(out.strip()).parent)


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``--admit``: judge the hook payload on stdin; exit 1 with the refusal on stdout, else 0 (unreadable: 0)."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.sessiontrees', description=main.__doc__)
    parser.add_argument('--admit', action='store_true', required=True)
    parser.parse_args(argv)
    try:
        payload = json.loads((stdin or sys.stdin.buffer).read().decode('utf-8'))
        reason = _payload_refusal(payload) if isinstance(payload, dict) else None
    except ValueError, OSError, RuntimeError:
        return 0
    if reason is None:
        return 0
    out = stdout or sys.stdout.buffer
    out.write(reason.encode('utf-8'))
    out.flush()
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

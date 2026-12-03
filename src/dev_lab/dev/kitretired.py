"""The files the agent kit's EARLIER layouts wrote into a checkout, and the one door that removes them.

Before the ``.cjs`` rename the kit (:mod:`dev_lab.dev.agent_guard`) installed ``deny-commands.js``, ``py.js`` and
``venv_resolver.js`` under ``.claude/hooks/``. ``.claude/hooks/*`` is gitignored, so a later install never saw them
and they stayed in every checkout and worktree that ran the old one: DECLARED-LAYOUT refused them and the code
placement scan counted them, while a session may not delete them (consumer v1 #1829, dev-lab #1306).

THE PRODUCER CLEANS ITS OWN LEFTOVERS: :data:`RETIRED` names exactly what an earlier layout wrote, and
:func:`retire` -- run by the checkout follow (:mod:`dev_lab.dev.venvfollow`) and by every ``agent_guard --install``
-- deletes those names alone, and only while git does not track them: a tracked copy is a branch's content, moved
by a commit, never by a follow. An unknown file is never touched. A refusal naming one of them names
:func:`door`, the follow that runs :func:`retire`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from dev_lab.dev.agent_wiring import LAUNCHER_REL
from dev_lab.dev.checkout import git_out

__all__ = ['RETIRED', 'door', 'leftovers', 'retire']

#: The hooks directory the kit installs into, read off the launcher's own path.
_HOOKS: Final = Path(LAUNCHER_REL).parent.as_posix()
#: The stems of the files the pre-``.cjs`` layout installed there as ``<stem>.js``.
_JS_STEMS: Final = ('deny-commands', 'py', 'venv_resolver')
#: Every repo-relative file an earlier kit layout installed and the current one no longer writes.
RETIRED: Final = frozenset(f'{_HOOKS}/{stem}.js' for stem in _JS_STEMS)


def door(root: Path) -> str:
    """The command that removes *root*'s retired kit files: the checkout follow, through the kit's own launcher."""
    return f'node "{root.as_posix()}/{LAUNCHER_REL}" -m dev_lab.dev.venvfollow --root "{root.as_posix()}"'


def leftovers(root: Path) -> tuple[str, ...]:
    """The :data:`RETIRED` files present in *root*, sorted; git is not asked (a cheap check for the follow's gate)."""
    return tuple(sorted(rel for rel in RETIRED if (root / rel).is_file()))


def retire(root: Path) -> str:
    """Delete *root*'s untracked :data:`RETIRED` files; say what went and what was kept, ``''`` when none is there."""
    present = leftovers(root)
    if not present:
        return ''
    tracked = git_out(root, 'ls-files', '--', *present)
    if tracked is None:
        return f'retired kit files kept (git could not say which are tracked): {", ".join(present)}'
    kept = set(tracked.split())
    gone = [rel for rel in present if rel not in kept]
    for rel in gone:
        (root / rel).unlink(missing_ok=True)
    said = [f'retired kit files removed: {", ".join(gone)}'] if gone else []
    if kept:
        said.append(f'tracked, kept for a commit to remove: {", ".join(sorted(kept))}')
    return '; '.join(said)

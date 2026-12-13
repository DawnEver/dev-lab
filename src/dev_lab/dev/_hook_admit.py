"""HOOKS-ARE-WIRED, the REFUSING half: a git verb that writes history never runs from an unwired checkout.

:mod:`dev_lab.dev.hook_install` REPORTS a checkout whose declared stages are not live; nothing refused a
commit there (v1 FAM-14, 2026-11-27: under ``extensions.worktreeConfig`` every ``git worktree add`` started
with no ``core.hooksPath``, and every lane committed, merged and pushed with zero family stages). This module
is the judge the agent guard's ``HOOKS-ARE-WIRED`` row (:mod:`dev_lab.dev._deny_hookswired_row`) asks through
``python -m dev_lab.dev.hook_install --admit`` with the hook payload; :func:`payload_refusal` names the tree.

A tree git or the table cannot read is never refused here (:func:`dev_lab.dev.hook_install.unwired`).

A PROBE of which rule owns a shape (:func:`dev_lab.dev.famtests.agentguard.decision_for`) states every tree wired
with :data:`ASSUME_WIRED`: wiring is the state of the box the probe runs on -- a hosted checkout declares stages it
never installs -- as a live run is, and a sanctioned shape must not turn on it (dev-lab fa9d6f2b, every consumer's
hosted famtest). The tool never sends the key, so no agent command can.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev._writeroots_shell import command_segments

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['ASSUME_WIRED', 'RULE_ID', 'WRITE_VERBS', 'git_calls', 'payload_refusal', 'refusal', 'write_targets']

RULE_ID: Final = 'HOOKS-ARE-WIRED'
#: The payload key a PROBE sets (``run_engine(assume_wired=True)``): every tree its verb targets is taken as wired.
ASSUME_WIRED: Final = 'dev_lab_assume_wired'
#: The git verbs that write history or publish it: each runs a declared stage (commit-msg, merge audit, pre-push).
WRITE_VERBS: Final = ('commit', 'merge', 'push', 'cherry-pick', 'rebase')
HAZARD: Final = 'its declared git hook stages are not live, so this verb would run none of the family checks.'

#: A line's separators, CAPTURED: an ``&&`` chain gates a verb on the segment before it, nothing else does.
_SEGMENTS: Final = re.compile(r'(&&|\|\||[;|\n])')
_INSTALLER: Final = 'dev_lab.dev.hook_install'
_GIT: Final = re.compile(r'(?:.*[/\\])?git(?:\.exe)?', re.IGNORECASE)
_NETVERB: Final = 'dev_lab.dev.netverb'


def refusal(tree: Path, python: str) -> str:
    """The refusal for an unwired *tree*: its cause and its door, spelled with *python*.

    The door is the hook install alone, from the interpreter at hand: wiring writes shims into the git dir and needs
    no environment of *tree* (measured 2026-12-01: a second checkout's wiring queued behind a native build's memory
    claim, so committed work could not be pushed from it).
    """
    where = tree.as_posix()
    return (
        f'{RULE_ID}: {where} -- {HAZARD} Run this door, then the verb again (or lead the same line with it and '
        '&&); any interpreter that imports dev_lab runs it, and it builds no environment:\n'
        f'{python} -m dev_lab.dev.hook_install --repo {where} --install\n'
        'These are git hooks, not the agent harness hooks: a harness disable (disableAllHooks) neither turns them '
        'off nor bars wiring them, so a box with harness hooks off still wires and runs them.\n'
        'details: docs-src/dev/refusals.md#hooks-are-wired (dev-lab)'
    )


def _git_call(words: list[str], base: Path) -> tuple[list[str], Path] | None:
    """``(verb and its arguments, dir)`` when *words* invoke git (``-C``/``-c`` options read); else ``None``."""
    if not words or not _GIT.fullmatch(words[0]):
        return None
    at = 1
    while at + 1 < len(words) and words[at] in {'-C', '-c'}:
        if words[at] == '-C':
            base = base / words[at + 1]
        at += 2
    return (words[at:], base) if at < len(words) else None


def _netverb_git(words: list[str], base: Path) -> tuple[list[str], Path] | None:
    """The git call a ``python -m dev_lab.dev.netverb [--cwd D] [--] git ...`` line forwards, in its directory."""
    if _NETVERB not in words:
        return None
    rest = words[words.index(_NETVERB) + 1 :]
    while rest and rest[0] != 'git' and not _GIT.fullmatch(rest[0]):
        if rest[0] in {'--cwd', '--repo'} and len(rest) > 1:
            base = base / rest[1]
            rest = rest[1:]
        rest = rest[1:]
    return _git_call(rest, base)


def _installed_tree(words: list[str], base: Path) -> Path | None:
    """The tree a ``python -m dev_lab.dev.hook_install [--repo R] --install`` line wires; else ``None``."""
    if _INSTALLER not in words or '--install' not in words:
        return None
    at = words.index('--repo') + 1 if '--repo' in words else 0
    return (base / words[at]) if 0 < at < len(words) else base


def _same(one: Path, other: Path) -> bool:
    return one.resolve() == other.resolve()


def write_targets(command: str, cwd: Path) -> list[Path]:
    """Every directory a history-writing git verb on *command* runs in.

    The segment's directory is :func:`~dev_lab.dev._writeroots_shell.command_segments`' (a ``cd`` chain, inside a
    bounded ``bash -c`` too); git's ``-C`` and netverb's ``--cwd``/``--repo`` then move it. A tree the line wires
    FIRST -- the door ``hook_install --install`` whose success gates the verb through an unbroken ``&&`` chain -- is
    wired by the time the verb runs, so the verb there is not a target (v1 #1 comments 60738/59598). A ``;``, ``||``
    or pipe breaks the chain: the verb then runs whether or not the door succeeded.
    """
    found: list[Path] = []
    wired: list[Path] = []
    where = ''
    parts = _SEGMENTS.split(command) if _INSTALLER in command else [command]
    for at in range(0, len(parts), 2):
        if at and parts[at - 1] != '&&':
            wired = []
        segments = command_segments(parts[at] + '\n:', where)
        where = segments[-1][1]
        for words, seg_where in segments[:-1]:
            here = cwd / seg_where
            if (tree := _installed_tree(words, here)) is not None:
                wired.append(tree)
                continue
            call = _git_call(words, here) or _netverb_git(words, here)
            if call is not None and call[0][0] in WRITE_VERBS and not any(_same(call[1], tree) for tree in wired):
                found.append(call[1])
    return found


def git_calls(command: str, cwd: Path) -> list[tuple[list[str], Path]]:
    """Every git call on *command*: its verb and arguments, and the directory it runs in.

    The segment's directory is :func:`~dev_lab.dev._writeroots_shell.command_segments`' (a ``cd`` chain, inside a
    bounded ``bash -c`` too); git's ``-C`` and netverb's ``--cwd``/``--repo`` then move it.
    """
    found: list[tuple[list[str], Path]] = []
    for words, where in command_segments(command):
        here = cwd / where
        call = _git_call(words, here) or _netverb_git(words, here)
        if call is not None:
            found.append(call)
    return found


def payload_refusal(payload: object, unwired: Callable[[Path], bool], python: str) -> str | None:
    """The refusal of a shell hook *payload* whose write verb targets an *unwired* tree; ``None`` admits."""
    if not isinstance(payload, dict):
        return None
    fields = cast('dict[str, object]', payload)
    if fields.get(ASSUME_WIRED) is True:
        return None
    tool_input = fields.get('tool_input')
    if not isinstance(tool_input, dict):
        return None
    command = cast('dict[str, object]', tool_input).get('command', '')
    cwd = Path(str(fields.get('cwd') or Path.cwd()))
    for target in write_targets(str(command), cwd):
        if target.is_dir() and unwired(target):
            return refusal(target.resolve(), python)
    return None

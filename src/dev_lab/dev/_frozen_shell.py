"""The paths a SHELL line may write -- the shell half of the USER-FROZEN-FILES judge (:mod:`dev_lab.dev.frozen`).

A command is split into its segments; each segment's redirect targets and the operands of a verb that writes, moves
or removes are candidates, joined by the interpreter half (:func:`dev_lab.dev._frozen_python.python_targets`).
:func:`dev_lab.dev.frozen.refuse_write` refuses only a frozen one, so over-reading costs nothing.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from dev_lab.dev._frozen_python import python_targets
from dev_lab.dev._writeroots_shell import command_segments

__all__ = ['shell_targets']

_REMOVERS: Final = frozenset({'mv', 'rm', 'touch', 'tee', 'truncate', 'Move-Item', 'Remove-Item', 'New-Item'})
_SETTERS: Final = frozenset({'Set-Content', 'Out-File', 'Add-Content', 'Clear-Content'})


def _operands(words: list[str]) -> list[str]:
    return [w for w in words if not w.startswith('-')]


def _redirects(words: list[str]) -> tuple[list[str], list[str]]:
    """The redirect targets among *words*, and the words left once the redirect operators are taken out."""
    targets: list[str] = []
    rest: list[str] = []
    for i, word in enumerate(words):
        match = re.fullmatch(r'\d?>>?(.*)', word)
        if match is None:
            rest.append(word)
        elif match.group(1) and not match.group(1).startswith('&'):
            targets.append(match.group(1))
        elif not match.group(1) and i + 1 < len(words):
            targets.append(words[i + 1])
    return targets, rest


def _verb_targets(words: list[str]) -> list[str]:
    """The operands a write verb at the head of *words* writes, moves or removes."""
    verb, args = words[0].rsplit('/', 1)[-1], words[1:]
    if verb == 'git' and args[:1] in (['rm'], ['mv']):
        verb, args = args[0], args[1:]
    if verb in _REMOVERS or verb in _SETTERS:
        return _operands(args)
    if verb == 'sed' and any(re.fullmatch(r'-[a-zA-Z]*i\S*', a) for a in args):
        return _operands(args)[1:]
    if verb in {'cp', 'Copy-Item'}:
        return _operands(args)[-1:]
    return []


def _git_dir(words: list[str], here: Path) -> tuple[list[str], Path]:
    """*words* without git's ``-C <dir>`` options, and the directory they move *here* to."""
    while words[:1] and words[0].rsplit('/', 1)[-1] == 'git' and words[1:2] == ['-C'] and words[2:3]:
        here, words = here / words[2], ['git', *words[3:]]
    return words, here


def shell_targets(command: str, cwd: Path) -> list[Path]:
    """The paths *command* writes, moves or removes, run from *cwd*: redirect targets and the write verbs' operands.

    Each is read from the directory its segment runs in (:func:`~dev_lab.dev._writeroots_shell.command_segments`:
    a ``cd`` chain, inside a bounded ``bash -c`` too, then git's ``-C``), so the tree judged is the one the line
    TARGETS (#1199). An interpreter's literals are read from the directory its line runs in: the one a leading
    ``cd <dir> &&`` moves to, else *cwd* -- so a heredoc writing another repo's file is judged in THAT repo, never
    against a same-named frozen path of the session's own checkout.
    """
    found: list[Path] = []
    segments = command_segments(command)
    for spelled, where in segments:
        words, here = _git_dir(spelled, cwd / where)
        targets, rest = _redirects(words)
        found.extend(here / Path(token).expanduser() for token in [*targets, *(_verb_targets(rest) if rest else [])])
    moved = next((where for spelled, where in segments if spelled[:1] not in (['cd'], ['pushd'], ['Set-Location'])), '')
    return [*found, *(cwd / moved / Path(token).expanduser() for token in python_targets(command))]

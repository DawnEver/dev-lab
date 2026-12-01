"""The paths a SHELL line may write -- the shell half of the USER-FROZEN-FILES judge (:mod:`dev_lab.dev.frozen`).

A command is split into its segments; each segment's redirect targets and the operands of a verb that writes, moves
or removes are candidates, joined by the interpreter half (:func:`dev_lab.dev._frozen_python.python_targets`).
:func:`dev_lab.dev.frozen.refuse_write` refuses only a frozen one, so over-reading costs nothing.
"""

from __future__ import annotations

import re
import shlex
from typing import Final

from dev_lab.dev._frozen_python import python_targets

__all__ = ['shell_targets']

_SEGMENTS: Final = re.compile(r'&&|\|\||[;|\n]')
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


def shell_targets(command: str) -> list[str]:
    """The paths *command* writes, moves or removes: redirect targets and the write verbs' operands."""
    found: list[str] = []
    for segment in _SEGMENTS.split(command):
        try:
            words = [w.strip('"\'') for w in shlex.split(segment, posix=False)]
        except ValueError:
            continue
        targets, rest = _redirects(words)
        found.extend(targets)
        if rest:
            found.extend(_verb_targets(rest))
    return [*found, *python_targets(command)]

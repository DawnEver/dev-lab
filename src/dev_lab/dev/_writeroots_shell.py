"""The SHELL half of :mod:`dev_lab.dev.writeroots`: every target a shell line writes, as spelled.

Split out of :mod:`dev_lab.dev.writeroots` (2026-11-25, MODULE-SIZE-ALARM) along its own seam: that module judges
a path against the machine's writable roots; this one only READS a line -- tokens, heredocs, redirects, the cwd a
``cd`` moves -- and places nothing.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ['command_segments', 'shell_assignments', 'shell_targets', 'shell_writes']

_TOKEN: Final = re.compile(r"""\d?>>?|&>>?|\|\||&&|[|;&\n]|<<?|(?:"(?:[^"\\]|\\.)*"|'[^']*'|[^\s|;&<>"'])+""")
_HEREDOC: Final = re.compile(r"""<<-?\s*(["']?)([A-Za-z_][A-Za-z0-9_]*)\1""")
_REDIRECT: Final = re.compile(r'\d?>>?|&>>?')
#: A redirect's target word up to an unquoted ``)`` or backtick, which closes a command substitution and is no part
#: of the word (#1006: ``x=$(cmd 2>/dev/null)`` was read as a write to ``/dev/null)``; #1122: ``x=`cmd 2>/dev/null```
#: as one to ``/dev/null```).
_TARGET_WORD: Final = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|[^)`"'])*""")
_SEPARATORS: Final = frozenset({'|', '||', '&&', ';', '&', '\n'})
_DISCARDS: Final = frozenset({'/dev/null', '/dev/stdout', '/dev/stderr', '/dev/tty', 'nul', '$null'})
#: A shell whose ``-c`` script is a line of its own, read for its targets too.
_SHELLS: Final = frozenset({'bash', 'sh', 'zsh', 'dash'})
#: Shell keywords that may open a segment before its verb (``for ...; do cp a b; done``): skipped to the verb.
_KEYWORDS: Final = frozenset({'do', 'then', 'else', 'elif', '{', '!', 'time'})
_CD: Final = frozenset({'cd', 'pushd', 'set-location', 'sl', 'chdir'})
_EACH_OPERAND: Final = frozenset({'mkdir', 'touch', 'tee'})
_LAST_OPERAND: Final = frozenset({'cp', 'mv', 'copy', 'move', 'rsync', 'install', 'copy-item', 'move-item'})
_PS_WRITERS: Final = frozenset({'new-item', 'ni', 'out-file', 'set-content', 'add-content'})
#: A verb or option that APPENDS to its target rather than replacing it (``tee -a``, ``Add-Content``, ``-Append``).
_APPENDS: Final = frozenset({'-a', '--append', '-append'})
_PS_PATH: Final = frozenset({'-path', '-filepath', '-literalpath', '-destination'})
#: PowerShell writer options that take a value, which is no target.
_PS_VALUED: Final = frozenset({'-itemtype', '-type', '-value', '-encoding', '-inputobject', '-name'})


def _without_heredoc_bodies(command: str) -> str:
    """*command* without its heredoc BODIES; the opening line stays whole, a redirect after ``<<EOF`` included."""
    out, index = '', 0
    for match in _HEREDOC.finditer(command):
        if match.start() < index:
            continue
        body = command.find('\n', match.end())
        if body == -1:
            break
        closer = re.compile(rf'^[ \t]*{re.escape(match.group(2))}[ \t]*$', re.MULTILINE)
        end = closer.search(command, body + 1)
        out += command[index:body] + '\n'
        index = len(command) if end is None else end.end()
    return out + command[index:]


def _unquote(token: str) -> str:
    return ''.join(
        part[1:-1] if part[:1] in '"\'' else part for part in re.findall(r'"[^"]*"|\'[^\']*\'|[^"\']+', token)
    )


def _absolute(text: str) -> bool:
    return bool(re.match(r'^(?:[A-Za-z]:[\\/]|[\\/]|~|\$|%)', text))


def _join(cwd: str, where: str) -> str:
    """The cwd a nested script's *where* names, seen from the outer *cwd*."""
    if not where:
        return cwd
    return where if not cwd or _absolute(where) else f'{cwd}/{where}'


def _shell_script(words: list[str]) -> str | None:
    """The script a ``[launcher ...] bash|sh|zsh|dash -c '<script>'`` segment runs, else ``None``.

    MEASURED 2026-11-27: ``timeout 5m bash -c 'cmd > /tmp/x.log' &`` -- the bounded form BACKGROUND-SHELL-IS-BOUNDED
    asks for -- wrote to /tmp unrefused, because the write lived inside one quoted word.
    """
    for index, word in enumerate(words[:-2]):
        name = word.replace('\\', '/').rsplit('/', 1)[-1].casefold().removesuffix('.exe')
        if name in _SHELLS:
            for flag, script in zip(words[index + 1 : -1], words[index + 2 :], strict=True):
                if re.fullmatch(r'-[a-z]*c[a-z]*', flag):
                    return script
                if not flag.startswith('-'):
                    break
            return None
    return None


def _segment_targets(words: list[str], cwd: str, found: list[tuple[str, str, bool]]) -> str:
    """Append the (target, cwd, appends) one command segment (*words*) writes to *found*; return the cwd after it."""
    while words and words[0] in _KEYWORDS:
        words = words[1:]
    if not words:
        return cwd
    script = _shell_script(words)
    if script is not None:
        found.extend((target, _join(cwd, where), appends) for target, where, appends in shell_writes(script))
    verb = words[0].replace('\\', '/').rsplit('/', 1)[-1].casefold()
    operands = [one for one in words[1:] if not one.startswith('-')]
    appends = verb == 'add-content' or any(one.casefold() in _APPENDS for one in words[1:])
    if verb in _CD and operands:
        return operands[0] if not cwd or _absolute(operands[0]) else f'{cwd}/{operands[0]}'
    if verb in _EACH_OPERAND:
        found.extend((one, cwd, appends and verb == 'tee') for one in operands)
    elif verb in _LAST_OPERAND and len(operands) > 1:
        found.append((operands[-1], cwd, False))
    elif verb == 'dd':
        found.extend((one[3:], cwd, False) for one in words[1:] if one.startswith('of='))
    elif verb in _PS_WRITERS:
        named = [words[i + 1] for i, one in enumerate(words[:-1]) if one.casefold() in _PS_PATH]
        valued = {i + 1 for i, one in enumerate(words) if one.casefold() in _PS_VALUED}
        positional = [one for i, one in enumerate(words) if i and i not in valued and not one.startswith('-')]
        found.extend((one, cwd, appends) for one in (named or positional[:1]))
    return cwd


def shell_targets(command: str) -> list[tuple[str, str]]:
    """Each (target, the cwd it is relative to -- ``''`` for the call's own) a shell line writes, as spelled.

    Read: a redirect (``>``, ``>>``, ``2>``, ``&>``), ``tee``/``mkdir``/``touch`` operands, the last operand of a
    copy or move, ``dd of=``, a PowerShell writer's ``-Path``/``-FilePath``/``-Destination`` or first operand; a
    ``cd``/``pushd``/``Set-Location`` moves the cwd later targets are relative to. A discard (``/dev/null``) is none.
    """
    return [(target, where) for target, where, _ in shell_writes(command)]


def shell_writes(command: str) -> list[tuple[str, str, bool]]:
    """:func:`shell_targets` with whether each write APPENDS: ``>>``/``&>>``, ``tee -a``, ``Add-Content``, ``-Append``.

    An append grows a file across calls -- a log, a queue, a poll state -- which is what RECORDS-NEVER-LAND-IN-SCRATCH
    (:mod:`dev_lab.dev.scratchrecords`) reads it for.
    """
    found: list[tuple[str, str, bool]] = []
    cwd = ''
    segment: list[str] = []
    redirect = ''
    for token in [*_TOKEN.findall(_without_heredoc_bodies(command)), '\n']:
        if redirect:
            appends, redirect = redirect.endswith('>>'), ''
            if not token.startswith('&'):
                word = _TARGET_WORD.match(token)  # a `*` pattern: it always matches, possibly empty
                found.append((_unquote(word.group(0) if word else token), cwd, appends))
        elif _REDIRECT.fullmatch(token):
            redirect = token
        elif token in _SEPARATORS:
            cwd = _segment_targets([_unquote(one) for one in segment], cwd, found)
            segment = []
        elif token not in ('<', '<<'):
            segment.append(token)
    return [
        (target, where, appends) for target, where, appends in found if target and target.casefold() not in _DISCARDS
    ]


def command_segments(command: str, cwd: str = '') -> list[tuple[list[str], str]]:
    """Each command segment of *command* as (its unquoted words, the directory it runs in), in order.

    The ONE reading of which tree a line targets (#1199), for every row that judges "the checkout": a leading
    ``cd``/``pushd``/``Set-Location`` moves the directory later segments run in, and a ``[launcher ...] bash -c
    '<script>'`` segment (``timeout 50m bash -c '...'``, BACKGROUND-SHELL-IS-BOUNDED's form) is followed by its
    script's own segments, read from the directory it was launched in. A redirect stays a word of its segment
    (``>`` and its target), so a caller reads it; ``2>&1`` is dropped. The directory is as spelled, joined onto
    *cwd*; ``''`` is the call's own.
    """
    found: list[tuple[list[str], str]] = []
    segment: list[str] = []
    duplicating = False
    for word in [*_TOKEN.findall(_without_heredoc_bodies(command)), '\n']:
        if duplicating:
            duplicating = False
            if word.isdigit() or word == '-':
                continue
        if word == '&' and segment and _REDIRECT.fullmatch(segment[-1]):
            segment.pop()
            duplicating = True
        elif word in _SEPARATORS:
            cwd = _segment(segment, cwd, found)
            segment = []
        elif word not in ('<', '<<'):
            segment.append(_unquote(word))
    return found


def _segment(words: list[str], cwd: str, found: list[tuple[list[str], str]]) -> str:
    """Append one segment (and its ``bash -c`` script's) to *found*; return the directory after it."""
    if not words:
        return cwd
    found.append((words, cwd))
    script = _shell_script(words)
    if script is not None:
        found.extend(command_segments(script, cwd))
    verb = words[0].replace('\\', '/').rsplit('/', 1)[-1].casefold()
    operands = [one for one in words[1:] if not one.startswith('-')]
    return _join(cwd, operands[0]) if verb in _CD and operands else cwd


#: ``NAME=value`` opening a segment: an assignment a later target of the same line may name (#1070).
_ASSIGNMENT: Final = re.compile(
    r"""(?:^|[;&|\n]\s*)([A-Za-z_]\w*)=("[^"$`]*"|'[^']*'|[^\s;&|<>"'$`()]*)(?=[\s;&|]|$)"""
)


def shell_assignments(command: str) -> dict[str, str]:
    """Each variable *command* assigns a LITERAL value, last one winning; a computed one (``$(...)``) is absent.

    ``f=out.txt; echo x > "$f"`` writes ``out.txt``: the variable is held by the line itself, not the session.
    """
    return {name: _unquote(value) for name, value in _ASSIGNMENT.findall(_without_heredoc_bodies(command))}

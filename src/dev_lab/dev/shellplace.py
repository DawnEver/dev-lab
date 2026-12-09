"""WHERE A SHELL LINE'S WRITE TARGET LANDS: its variables expanded, its loop variables bound, its spelling placed.

Moved out of :mod:`dev_lab.dev.writeroots` (2026-12-04, MODULE-SIZE-ALARM) along its own seam: that module judges a
path against the machine's writable roots; :mod:`dev_lab.dev._writeroots_shell` reads the targets a line spells;
this one turns a spelled target into the path it names (or says why it cannot).
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final

__all__ = ['LOOP_ITEM', 'loop_variables', 'place', 'unheld']


#: A variable as a shell spells it in a path: ``${NAME}``, ``$env:NAME``, ``$NAME``, ``%NAME%``.
_VARIABLE: Final = re.compile(r'\$\{(\w+)\}|\$env:(\w+)|\$(\w+)|%(\w+)%', flags=re.IGNORECASE)


def place(target: str, cwd: str, base: Path, *, env: Mapping[str, str]) -> Path | None:
    """The path *target* names (relative to *cwd* as spelled, itself relative to *base*); ``None`` if unplaceable.

    Expands ``$NAME``, ``${NAME}``, ``$env:NAME``, ``%NAME%`` and ``~``; a variable this process does not hold is
    unplaceable. On Windows, Git Bash's ``/tmp`` is the OS temp dir and ``/c/...`` is ``C:/...``. The caller hands
    *env* in (ENV-IS-READ-ONCE): this module never reads the process environment itself.
    """
    folded = {key.casefold(): value for key, value in env.items()}

    def expand(text: str) -> str | None:
        names = _VARIABLE.findall(text)
        if any(''.join(one).casefold() not in folded for one in names):
            return None
        text = _VARIABLE.sub(
            lambda m: folded[''.join(m.groups(default='')).casefold()].replace('\\', '/'), text
        ).replace('\\', '/')
        if os.name == 'nt':
            if text == '/tmp' or text.startswith('/tmp/'):  # noqa: S108 -- Git Bash's spelling, translated, never used
                text = Path(tempfile.gettempdir()).as_posix() + text[4:]
            elif drive := re.match(r'^/([A-Za-z])(?:/|$)', text):
                text = f'{drive.group(1).upper()}:/{text[3:]}'
        return text

    where, spelled = expand(cwd), expand(target)
    if where is None or spelled is None:
        return None
    path = Path(spelled).expanduser()
    if os.name != 'nt' and re.match(r'^[A-Za-z]:/', spelled):
        return Path('/', spelled)  # a drive root this OS lacks: absolute, and below no root it can allow
    if path.is_absolute():
        return path
    return base / Path(where).expanduser() / path if where else base / path


#: A ``for NAME in WORDS; do`` header (bash): NAME is a loop variable, not the environment's.
_FOR: Final = re.compile(r'(?:^|[;&|\n(]\s*)for\s+([A-Za-z_]\w*)\s+in\s+([^;\n]*?)\s*[;\n]\s*do\b')
#: A word list that is ONE repo-relative listing of the checkout the line runs in: ``git ls-files`` or a
#: ``--name-only`` ``git diff``/``show``/``ls-tree``, no ``-C``/``--git-dir`` elsewhere, no pipe that could rewrite it.
_REPO_LISTING: Final = re.compile(
    r'^"?\$\(\s*git\s+(?:ls-files\b|(?:diff|show|ls-tree)\b(?=[^)]*\s--name-only\b))[^()|;&`$<>]*\)"?$'
)
#: A word list of plain literal names: no separator, no ``..``, no expansion -- each item stays in the directory the
#: target spells around it (#1760: ``for arm in 1 3; do ... > scratch/x/f-i$arm.toml``).
_PLAIN_WORDS: Final = re.compile(r'^[\w.+,=@\s-]+$')
#: What a repo-relative loop item stands for when the target is placed: a plain name below the line's cwd.
LOOP_ITEM: Final = 'loop-item'


def loop_variables(command: str) -> dict[str, bool]:
    """Each ``for`` variable *command* binds, and whether its items are resolved names below the line's cwd.

    Resolved: a repo-relative listing (#1770) or plain literal names (#1760).

    Such an item is a path git prints relative to the checkout, so a target spelled from it is placed as a plain name
    below the line's cwd; any other word list (a literal, ``find``, a pipe, ``git -C <elsewhere>``) is unresolved.
    """
    return {name: _resolved(words.strip()) for name, words in _FOR.findall(command)}


def _resolved(words: str) -> bool:
    """Whether every item of a ``for`` word list is a plain name below the line's cwd."""
    if _REPO_LISTING.match(words):
        return True
    return bool(_PLAIN_WORDS.match(words)) and all(word.strip('.') for word in words.split())


def unheld(spelled: str, command: str, env: Mapping[str, str]) -> str:
    """Why *spelled* is unplaceable: the first variable it names that *env* lacks, and whether *command* computes it."""
    held = {key.casefold() for key in env}
    names = [''.join(m.groups(default='')) for m in _VARIABLE.finditer(spelled)]
    name = next((one for one in names if one.casefold() not in held), names[0] if names else '')
    if name in loop_variables(command):
        return (
            f'${name}, a loop variable whose word list is no repo-relative listing nor plain literal names (only '
            f'`$(git ls-files ...)`, a `--name-only` `git diff`/`show`/`ls-tree` of this checkout, or words without '
            f'a separator or `..` are resolved)'
        )
    if re.search(rf'(?:^|[;&|\n]\s*){re.escape(name)}=', command):
        return f'${name}, assigned on this line from a computed value that is not resolved'
    return f'${name}, a variable neither this session nor a literal assignment on this line holds'


__provenance__ = ('original',)

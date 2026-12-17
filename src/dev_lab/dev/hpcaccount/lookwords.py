"""The argument grammar of a ``look`` read: a name, a home-relative path of names, a module name, a log pattern.

Every read's only inputs pass here (:mod:`~dev_lab.dev.hpcaccount.look`), so no shell word reaches an account.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = [
    'LISTED_NAME', 'MODULE_NAME', 'NOT_ERE', 'PATTERN_MAX', 'REPO_NAME', 'home_path', 'listed_path', 'log_pattern',
    'module_and', 'module_name',
]  # fmt: skip

#: A repo name a read may carry: a checkout name, never a path or a shell word.
REPO_NAME: Final = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
#: A module name or pattern (``ansys``, ``ansys/2024R1``, ``AEDT``): never a shell word, never ``..``.
MODULE_NAME: Final = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+/-]*')
#: A name of a path ``inventory`` lists: a :data:`REPO_NAME`, or one hidden by ONE leading dot (``.cache``).
LISTED_NAME: Final = re.compile(r'\.?[A-Za-z0-9][A-Za-z0-9._-]*')
#: The longest ``log`` pattern a read carries, in characters.
PATTERN_MAX: Final = 200
#: What Python's ``re`` takes and ``grep -E`` does not: an extension group (``(?=``, ``(?i)``), a Python-only
#: escape (``\d``, ``\A``, ``\Z``), a lazy quantifier (``*?``).
NOT_ERE: Final = re.compile(r'\(\?|\\[dDAZzpPNuUxgk0]|[*+?}]\?')


def home_path(path: str, what: str = 'path') -> str:
    """*path* when it is a home-relative path of :data:`REPO_NAME` names joined by ``/`` (never ``..``, never absolute).

    Raises:
        ValueError: anything else -- named, nothing run.

    """
    if not path or not all(REPO_NAME.fullmatch(part) and part != '..' for part in path.split('/')):
        msg = f'look: {path!r} is not a {what} of names ({REPO_NAME.pattern}, joined by /, no ..)'
        raise ValueError(msg)
    return path


def listed_path(path: str) -> str:
    """``.`` (the home ROOT) for ``''`` or ``.``; else *path* when it is home-relative :data:`LISTED_NAME` names.

    Raises:
        ValueError: anything else (``..``, absolute, a shell word) -- named, nothing run.

    """
    if path in {'', '.'}:
        return '.'
    if not all(LISTED_NAME.fullmatch(part) for part in path.split('/')):
        msg = f'look: {path!r} is not a path of names ({LISTED_NAME.pattern}, joined by /; . or nothing: the home)'
        raise ValueError(msg)
    return path


def log_pattern(pattern: str) -> str:
    """*pattern* when it is ONE line of at most :data:`PATTERN_MAX` characters that ``re`` and ``grep -E`` both take.

    Raises:
        ValueError: anything else, naming why -- judged here, before any account is reached.

    """
    why = ''
    if len(pattern) > PATTERN_MAX:
        why = f'is {len(pattern)} characters, over {PATTERN_MAX}'
    elif any(stop in pattern for stop in '\n\r\0'):
        why = 'spans lines (a newline, carriage return or NUL): grep -E reads each line as a pattern of its own'
    elif python_only := NOT_ERE.search(pattern):
        why = f'uses {python_only.group()!r}, which Python re takes and grep -E does not'
    else:
        try:
            re.compile(pattern)
        except re.error as bad:
            why = f'is not a regular expression: {bad}'
    if why:
        msg = f'look: the log pattern {pattern[:60]!r} {why} -- look ... log <one-line extended regex>'
        raise ValueError(msg)
    return pattern


def module_name(name: str, what: str) -> str:
    """*name* when it is a :data:`MODULE_NAME` without ``..``.

    Raises:
        ValueError: anything else -- named, nothing run.

    """
    if not MODULE_NAME.fullmatch(name) or '..' in name:
        msg = f'look: {name!r} is not a {what} ({MODULE_NAME.pattern}, no ..)'
        raise ValueError(msg)
    return name


def module_and(arg: str, read: str, what: str) -> tuple[str, str]:
    """*arg* split into a module name and one plain file name.

    Raises:
        ValueError: either missing or malformed -- named, nothing run.

    """
    module, _, rest = arg.partition(' ')
    if not module or not rest or not REPO_NAME.fullmatch(rest) or rest == '..':
        msg = f'look: {read} takes <module> <{what}>: a module name and a plain file name'
        raise ValueError(msg)
    return module_name(module, 'module name'), rest


__provenance__ = ('original',)

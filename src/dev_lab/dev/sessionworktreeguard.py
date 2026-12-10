"""SESSION-WORKTREE-CAP at the raw git verbs: the agent guard's judge and the post-checkout mark.

User ruling 2026-12-10 ("each session holds 10 worktrees by default; warn from 5"): the cap of
:mod:`dev_lab.dev.sessionworktrees` counted only lanes cut by :func:`dev_lab.dev.scratchtree.lane`, so a raw
``git worktree add`` escaped it, and another seat's cleanup removed a live session's trees. Two halves close that:

* ``--admit`` (the deny row :mod:`dev_lab.dev._deny_sessionworktree_row`): a ``git worktree add`` by a session
  already at its cap is refused (:func:`dev_lab.dev.sessionworktrees.refusal`), and a ``git worktree remove`` of a
  tree another LIVE session marked is refused naming its owner (:func:`dev_lab.dev.sessionworktrees.foreign`);
* ``--checkout`` (the ``session-worktree`` post-checkout row): a NEW worktree (git's previous head is the null id)
  is marked with the running session, and from the warning count on the session is told what it holds
  (:func:`dev_lab.dev.sessionworktrees.held_line`).

The session is the harness's native id (:func:`dev_lab.dev.native_session.session_of`); a subagent's shell carries
its parent session's id, so its worktrees count to the parent.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, BinaryIO, Final, cast

from lab_commons.log import emit

from dev_lab.dev import sessionworktrees
from dev_lab.dev.checkout import worktrees
from dev_lab.dev.native_session import valid

__all__ = ['judge', 'main', 'marked']

#: A shell word: a quoted string or a bare word stopping at a separator (the deny rows' own spelling).
_WORD: Final = r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s;&|()]+)"""
#: ``git [-C <dir>|-c <k=v>]... worktree add|remove <rest of the segment>``.
_VERB: Final = re.compile(
    r'\bgit(?:\.exe)?(?P<opts>(?:\s+-[Cc]\s+' + _WORD + r')*)\s+worktree\s+(?P<verb>add|remove)\b(?P<rest>[^;&|\n]*)'
)
#: ``worktree add`` options whose value is the next word.
_VALUED: Final = frozenset({'-b', '-B', '--reason'})
#: git's null object id: the previous head post-checkout gets for a worktree just added.
_NULL: Final = re.compile(r'^0+$')


def _words(text: str) -> list[str]:
    return [word.strip('"\'') for word in re.findall(_WORD, text)]


def _base(opts: str, cwd: Path) -> Path:
    """The directory git runs in: the last ``-C`` (relative to *cwd*), else *cwd*."""
    words = _words(opts)
    dirs = [words[i + 1] for i, word in enumerate(words[:-1]) if word == '-C']
    return (cwd / dirs[-1]) if dirs else cwd


def _first_path(rest: str) -> str | None:
    words = _words(rest)
    skip = False
    for word in words:
        if skip:
            skip = False
        elif word in _VALUED:
            skip = True
        elif not word.startswith('-'):
            return word
    return None


def _verdict(verb: str, base: Path, rest: str, session: str) -> str | None:
    found = worktrees(base)
    if not found:
        return None  # not a repository git can list: git itself answers
    main = found[0][0]
    if verb == 'add':
        return sessionworktrees.refusal(main, session, sessionworktrees.declared_cap())
    target = _first_path(rest)
    tree = (base / target).resolve() if target else None
    if tree is None or not tree.is_dir():
        return None
    held = sessionworktrees.foreign(tree, session)
    door = f'{sys.executable} -m dev_lab.dev.worktrees --remove <one of yours>'
    return f'refused: {tree.as_posix()} is {held}. Your own trees go by: {door}' if held else None


def judge(payload: dict[str, Any]) -> str | None:
    """The refusal for the shell call in hook *payload*: an add past the cap, a removal of a live foreign tree."""
    tool_input = payload.get('tool_input')
    command = cast('dict[str, object]', tool_input).get('command') if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    raw = str(payload.get('session_id') or '')
    session = raw if valid(raw) else sessionworktrees.me()
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    for hit in _VERB.finditer(command):
        if why := _verdict(hit['verb'], _base(hit['opts'], cwd), hit['rest'], session):
            return why
    return None


def marked(tree: Path, previous: str, session: str) -> str | None:
    """Mark a NEW worktree *tree* (*previous* the null id) for *session*; the held line once it reaches the warning."""
    if not session or not _NULL.match(previous) or sessionworktrees.owner(tree):
        return None
    found = worktrees(tree)
    if not found or found[0][0].resolve() == tree.resolve():
        return None  # the main checkout is no session's
    sessionworktrees.mark(tree, session)
    return sessionworktrees.held_line(found[0][0], session, sessionworktrees.declared_cap())


def main(argv: list[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``--admit``: judge the hook payload on stdin (exit 1, the refusal on stdout). ``--checkout OLD NEW FLAG``."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.sessionworktreeguard', description=main.__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--admit', action='store_true')
    mode.add_argument('--checkout', nargs='*', metavar='ARG', help="post-checkout: git's previous head, new head, flag")
    args = parser.parse_args(argv)
    if args.checkout is not None:
        if said := marked(Path.cwd(), (args.checkout or [''])[0], sessionworktrees.me()):
            emit(f'[session-worktree] {said}', err=True)
        return 0
    try:
        payload = json.loads((stdin or sys.stdin.buffer).read().decode('utf-8'))
    except ValueError:
        return 0
    reason = judge(cast('dict[str, Any]', payload)) if isinstance(payload, dict) else None
    if reason is None:
        return 0
    out = stdout or sys.stdout.buffer
    out.write(reason.encode('utf-8'))
    out.flush()
    return 1


# a new capability, superseding nothing
__provenance__ = ('original',)

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

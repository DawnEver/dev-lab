"""ONE-BRANCH-ONE-OWNER's identity: the native harness session, stamped as ``Lab-Session`` at commit-msg.

The identity is ``<agent>:<native id>`` (:func:`dev_lab.dev.native_session.identity_of`, user design 2026-11-29):
the harness issues it once per session and every child process inherits it -- a subagent, a fabric takeover, a
codex run. The agent never writes it: this hook stamps it from the environment, replacing any trailer already in
the message. The machine is never stamped raw: the hashed ``Forge-Host`` trailer already records it (dev-lab is public).
A commit WITHOUT a native session -- a human's shell -- is NEVER refused (user ruling 2026-10-21): it carries no
trailer and ONE-BRANCH-ONE-OWNER does not judge it. An ambiguous or invalid native identity is refused by name.
``Claude-Session:`` is plain prose; nothing reads it.

The trailer moved ONCE from the launcher's opaque ``LAB_SESSION`` to this form (FORMATS-MIGRATE-ONCE). Nothing
parses a trailer: :func:`sessions` reads values as opaque owners of an open PR's own commits, so an old value in
history stays a distinct owner and needs no reader.

A commit the FORGE makes (a relock, a machine merge) is the forge's, never a session's: it runs git under
:func:`machine_env`, so it carries no session even on a host started from inside one.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S, UnreadableRemote, forge_from_remote
from dev_lab.dev.native_session import current, harness_keys, identity_of

__all__ = [
    'CLAUDE_ENV',
    'CLAUDE_TRAILER',
    'FORGE_NAME',
    'ORIGIN_HOST',
    'TRAILER',
    'Signature',
    'forge_email',
    'holder',
    'machine_env',
    'main',
    'sessions',
    'signature',
    'signatures',
    'stamp',
    'trailers',
]

#: The commit trailer naming the session, ``<agent>:<native id>``.
TRAILER: Final = 'Lab-Session'
#: The trailer naming the (hashed) host card a commit was made on, stamped by the ``forge-host`` commit-msg hook.
ORIGIN_HOST: Final = 'Forge-Host'
#: The variable the Claude Code harness names its session in, as the ``session_...`` id of the session's page.
CLAUDE_ENV: Final = 'CLAUDE_CODE_BRIDGE_SESSION_ID'
#: The prose trailer naming that page (the commit attribution a Claude session writes by hand).
CLAUDE_TRAILER: Final = 'Claude-Session'
#: The author and committer name of every commit the forge makes.
FORGE_NAME: Final = 'Forge'

_PAGE: Final = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{7,127}$')


def forge_email(root: Path | None) -> str:
    """``forge@<host of root's origin>``: the forge signs its own commits; ``forge@invalid`` when none is readable."""
    try:
        host = forge_from_remote(root).host if root is not None else ''
    except UnreadableRemote:
        host = ''
    return f'forge@{host.partition(":")[0] or "invalid"}'


def machine_env(root: Path | None = None, *, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """*env* (default: this process's) as the FORGE: no session, and the forge's identity, never the account's.

    No session means no native harness key (:func:`harness_keys`):
    ``forge sync``'s relock commit inherited ``CLAUDE_CODE_SESSION_ID`` and so the session's task gate (#630).

    The ONE source of a forge-made commit's author and committer (user ruling 2026-10-25): on an HPC login
    node git would otherwise sign with the account's passwd GECOS name. The machine and account stay
    visible as data in the ``Forge-Host`` trailer (``<cluster>/<account>``), never as the author.
    """
    dropped = harness_keys()  # a harness session key would put the forge's commit under the session's task gate
    out = {key: value for key, value in (os.environ if env is None else env).items() if key not in dropped}
    email = forge_email(root)
    for role in ('AUTHOR', 'COMMITTER'):
        out[f'GIT_{role}_NAME'], out[f'GIT_{role}_EMAIL'] = FORGE_NAME, email
    return out


@dataclass(frozen=True)
class Signature:
    """Who wrote a commit or a comment: its ``Lab-Session`` and hashed ``Forge-Host`` (``''`` where none)."""

    session: str
    host: str = ''

    @property
    def agent(self) -> str:
        """The harness half of ``<agent>:<native id>``; ``''`` for a session id that names none."""
        agent, colon, _ = self.session.partition(':')
        return agent if colon else ''


def signature(text: str) -> Signature:
    """THE ONE READER of the session trailers in *text* (a commit message, a comment): its last of each wins."""
    found = {TRAILER: '', ORIGIN_HOST: ''}
    for line in text.splitlines():
        key, colon, value = line.strip().partition(':')
        if colon and key.strip() in found:
            found[key.strip()] = value.strip()
    return Signature(found[TRAILER], found[ORIGIN_HOST])


def signatures(root: Path, base: str, head: str) -> tuple[Signature, ...]:
    """The :func:`signature` of every commit in ``base..head``; empty when git cannot read the range."""
    keys = f'key={TRAILER},key={ORIGIN_HOST}'
    done = _door.run(
        [_GIT, '-C', str(root), 'log', f'--format=%(trailers:{keys})%x1e', f'{base}..{head}'],
        capture_output=True, text=True, encoding='utf-8', timeout=_GIT_TIMEOUT_S, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        return ()
    return tuple(signature(chunk) for chunk in done.stdout.split('') if chunk.strip())


def sessions(root: Path, base: str, head: str) -> frozenset[str]:
    """Every ``Lab-Session`` the commits in ``base..head`` carry; empty when git cannot read the range."""
    return frozenset(one.session for one in signatures(root, base, head) if one.session)


def holder(root: Path, ref: str) -> str | None:
    """THE ONE READER of who holds a branch: the ``Lab-Session`` of *ref*'s tip commit, ``None`` when it carries none.

    A task branch's owner is its tip's session and nothing else (ONE-BRANCH-ONE-OWNER, :mod:`dev_lab.dev.taskclaim`);
    a change of the trailer's shape lands here alone.
    """
    done = _door.run(
        [_GIT, '-C', str(root), 'log', '-1', f'--format=%(trailers:key={TRAILER},valueonly)', ref],
        capture_output=True, text=True, encoding='utf-8', timeout=_GIT_TIMEOUT_S, check=False,
    )  # fmt: skip
    found = str(done.stdout).split() if done.returncode == 0 else []
    return found[-1] if found else None


def trailers(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The session trailers a commit made inside a session carries, read from *env* (default: this process's).

    ``Lab-Session`` (what the commit-msg hook stamps) and ``Claude-Session`` (its page's URL); a
    malformed or absent id stamps nothing. For a commit a family door makes itself (``forge sync``), so it carries
    the session whether or not the hook is installed where it runs.
    """
    env = os.environ if env is None else env
    session = current(env)
    out = [f'{TRAILER}: {session}'] if session else []
    if _PAGE.match(page := env.get(CLAUDE_ENV, '')):
        out.append(f'{CLAUDE_TRAILER}: https://claude.ai/code/{page}')
    return tuple(out)


def stamp(message_file: str, session: str) -> None:
    """Append ``Lab-Session: <session>`` to *message_file*, replacing a trailer already there."""
    _door.run(
        [_GIT, 'interpret-trailers', '--in-place', '--if-exists', 'replace', '--trailer', f'{TRAILER}: {session}',
         message_file],
        check=True, timeout=_GIT_TIMEOUT_S,
    )  # fmt: skip


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    """The commit-msg hook: stamp the native session; a commit without one passes unstamped."""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        session = identity_of(env)
    except ValueError as refused:
        emit(f'[lab-session] REFUSED -- {refused}', err=True)
        return 1
    if not session:
        return 0
    try:
        stamp(args[-1], session)
    except (IndexError, OSError, subprocess.SubprocessError) as failed:
        emit(f'[lab-session] REFUSED -- the session could not be stamped: {failed}', err=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

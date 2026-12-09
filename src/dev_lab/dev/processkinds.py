"""PROCESS KINDS: what a live process IS, read from its command line -- a session, a hook, a forge reader, a holder.

Split out of :mod:`dev_lab.dev.liverun` (MODULE-SIZE-ALARM): liverun decides whether a process is a live run of a tree;
this module names the kinds every holder-facing message uses (``label``, ``describe``) and the forge readers a tree
gate leaves out (``FORGE_HEARER``, ``WATCH``) and the file viewers it does too (``is_viewer``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from lab_commons.census import Process

__all__ = [
    'COMMAND_WIDTH', 'FORGE_HEARER', 'WATCH', 'command', 'describe', 'is_bridge_server', 'is_session', 'is_transient',
    'is_viewer', 'is_watch', 'label',
    'session_command', 'ssh_holder_dest',
]  # fmt: skip

#: A ``forgefeed await`` (TASK-HEARS-ITS-FORGE-EVENTS): a pure forge READER a waiting session keeps armed. It
#: writes nothing in the tree and reports on no tree, so it is no run of one (v1 #1509: counted as one, it blocked
#: every sync, switch and merge of its seat while landing moved main every few minutes).
FORGE_HEARER: Final = re.compile(r'-m\s+dev_lab\.dev\.forgefeed\s+await\b')

#: A file VIEWER (``tail``, ``less``, ``more``, ``head``, ``cat``): it reads a file and executes none of the tree, so an
#: edit cannot corrupt it and it is no run (v1, 2026-12-02: an orphaned ``tail -f`` of a scratch log locked a checkout
#: against every git and venv verb for a day). It still OCCUPIES the tree: a removal waits for it.
_VIEWER: Final = re.compile(r'^(?:tail|less|more|head|cat)(?:\.exe)?$', re.IGNORECASE)


def is_viewer(one: Process) -> bool:
    """Whether *one* is a file viewer, judged by its executable's name."""
    return bool(_VIEWER.match(Path((one.executable or '').replace('\\', '/')).name))


#: A holder that is a whole agent SESSION, not a run: an ai-lab session wrapper or the Claude CLI itself.
_SESSION: Final = re.compile(r'-m\s+ai_lab\.session\b|(?:^|[\\/\s"])claude(?:\.exe)?(?:"|\s|$)')
_MODULE: Final = re.compile(r'\s-m\s+([\w.]+)')

#: A ``forge watch``: a READER of the forge, yet its interpreter holds its venv's files open, so it still locks the
#: venv. Its state lives on the forge, so stopping and re-arming it loses nothing: the refusal names both doors.
WATCH: Final = re.compile(r'-m\s+dev_lab.dev\.forge\s+watch\b')


#: An sshhold HOLDER (:mod:`dev_lab.dev._sshholder`): it carries no run signature, so ``stoprun`` refuses it; the
#: session's own ``close`` verb ends it. Group 1 is the held destination.
_SSH_HOLDER: Final = re.compile(r'-m\s+dev_lab\.dev\._sshholder\s+(\S+)')


#: A session-bridge channel server (claude-code-config): a stdio child of one Claude session, run from
#: ``<checkout>/claude_plugins/session-bridge/server.mjs``. Stopping it cuts that session off its Topic, so the door is
#: claude-code-config's own update, which moves the checkout under it (the server serves from memory) and registers the
#: runtime worktree for every next launch.
_BRIDGE_SERVER: Final = re.compile(r'[\\/]claude_plugins[\\/]session-bridge[\\/]server\.mjs\b', re.IGNORECASE)


def is_bridge_server(one: Process) -> bool:
    """Whether *one* is a session-bridge channel server."""
    return bool(_BRIDGE_SERVER.search(one.command_line or ''))


def ssh_holder_dest(one: Process) -> str | None:
    """The destination *one* holds when it is an sshhold holder, else ``None``."""
    found = _SSH_HOLDER.search(one.command_line or '')
    return found[1] if found else None


#: A hook process: a ``dev_lab`` module started by a session hook (``agent_launcher.cjs``), alive for one tool call.
_HOOK: Final = re.compile(r'agent_launcher\.js|-m\s+dev_lab\.[\w.]+\s+hook\b')


def is_transient(one: Process) -> bool:
    """Whether *one* holds an environment only in passing: an agent session or a hook it launched.

    Neither is a verdict, and neither is the refused agent's to stop -- so the door is a new environment published
    beside theirs (``dep --bootstrap ROOT``), never closing them (dev-lab #632: an upgrade never closes a session).
    """
    return is_session(one) or bool(_HOOK.search(one.command_line or ''))


def is_watch(one: Process) -> bool:
    """Whether *one* is a ``forge watch``."""
    return bool(WATCH.search(one.command_line or ''))


def is_session(one: Process) -> bool:
    """Whether *one* is an agent session: worked around by another agent, never stopped by it."""
    return session_command(one.command_line or one.executable or '')


def session_command(command: str) -> bool:
    """Whether *command* starts an agent session (an ai-lab session wrapper or the Claude CLI)."""
    return bool(_SESSION.search(command))


def label(one: Process) -> str:
    """A short name for *one*: ``a Claude session``, else the module it runs (``app``), else its program."""
    if is_session(one):
        return 'a Claude session'
    if is_watch(one):
        return 'a forge watch'
    if is_bridge_server(one):
        return 'the session-bridge server'
    words = (one.command_line or one.executable or '?').split()
    program = Path(one.executable or words[0]).stem
    module = _MODULE.search(one.command_line or '')
    return module[1] if module else program


#: How much of a holder's command line a message carries: enough to tell whose run it is, never a wall of text.
COMMAND_WIDTH: Final = 72


def command(one: Process) -> str:
    """*one*'s command line, its program shortened to its stem and cut at :data:`COMMAND_WIDTH` -- who to tell."""
    words = (one.command_line or one.executable or '?').split()
    text = ' '.join([Path(words[0].strip('"')).stem, *words[1:]]) if words else '?'
    return text if len(text) <= COMMAND_WIDTH else f'{text[: COMMAND_WIDTH - 3]}...'


def describe(runs: Iterable[Process]) -> str:
    """One line per holder: its pid and what it is -- a session or watch by kind, any other run by its command line.

    A pid alone cannot be told apart (``pid 36860 (bash)``); its truncated command line names whose run it is.
    """

    def what(one: Process) -> str:
        return label(one) if is_session(one) or is_watch(one) else command(one)

    return '\n'.join(f'  live run: pid {one.pid} ({what(one)})' for one in runs)

"""WAKING AN IDLE SESSION (D319 #3): one neutral delivery queue per session, one adapter per harness.

The queue is the session's inbox (:mod:`dev_lab.dev._forgefeed_inbox`), filled by the hearer whatever the harness.
A prompt hook only fires when a turn starts, so a session whose turn ENDED needs a surface its harness offers to
start one. Each adapter (:data:`ADAPTERS`) names that surface and the line that arms it:

* THE NEUTRAL DOOR: ``python -m dev_lab.dev.forgefeed await --session <id>`` blocks until the queue holds an event,
  prints it as a prompt and exits (:func:`await_events`; bounded by ``--timeout``, then it names its re-arm line).
  Under each changed thread it prints every comment the session has not read yet, and moves the session's read
  receipt past them (:mod:`dev_lab.dev.sessionreceipt`, read through the reader :mod:`dev_lab.dev.forgefeed` gives).
  Every harness that re-enters an idle session when a background command exits wakes on it.
* THE STREAM: ``await --follow`` (:func:`follow`) prints each event as ONE line as it lands and never exits, so a
  harness that wakes on a streamed line (a Claude Code Monitor) arms it once per session -- no re-arm loop.
* The session-start hook arms the running harness's adapter by naming its line (:func:`arm_notice`).
* THE GOAL CHECK: a Claude Code session with an unmet goal is re-invoked when a background command exits, so its
  wake is the await door running in the background. The Stop hook (:func:`stop_check`) says, once per stop, that a
  session with an active goal and no live await for its own id is deaf, naming the exact arm line; ANY live process
  running ``forgefeed await`` for that id counts (:func:`await_armed`), with or without ``--follow``, whoever
  launched it (a Monitor, PowerShell, Bash). A session without a goal is never held.

A harness surface dev-lab does not own (a channel server, a resume command) is a contract the harness config meets:
it reads the same queue through the same door, so nothing is delivered twice.
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons.log import emit
from lab_commons.quantity import parse

from dev_lab.dev import _forgefeed_inbox, native_session, proctable
from dev_lab.dev.venvpath import running_interpreter

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

__all__ = [
    'ADAPTERS',
    'DEFAULT_TIMEOUT_S',
    'RULE',
    'Adapter',
    'arm_notice',
    'await_armed',
    'await_events',
    'await_line',
    'bounded_await_line',
    'cli',
    'follow',
    'goal_active',
    'main',
    'said',
    'stop_check',
]

#: The rule the wake serves.
RULE: Final = 'TASK-HEARS-ITS-FORGE-EVENTS'
#: How long one ``await`` blocks when no ``--timeout`` is named: under a harness's background-shell bound.
DEFAULT_TIMEOUT_S: Final = 25 * 60
#: How often an ``await`` looks at the queue.
POLL_S: Final = 5.0
#: One ``--follow`` long-poll round against the host's forge reader (stage 2).
HOST_ROUND_S: Final = 240.0


#: The await door in a command line, however its launcher quoted it.
_AWAIT: Final = re.compile(r'-m\s+dev_lab\.dev\.forgefeed\s+await\b')


def await_line(session: str) -> str:
    """The neutral line that waits on *session*'s queue, through the venv's absolute interpreter the guards accept."""
    return f'{running_interpreter()} -m dev_lab.dev.forgefeed await --session {session}'


def bounded_await_line(session: str) -> str:
    """The bounded background form: an outer ``timeout`` the await's own ``--timeout`` always beats."""
    return f'timeout 30m {await_line(session)} --timeout "25 min"'


@dataclass(frozen=True)
class Adapter:
    """How one harness re-enters an idle session: the *surface* it offers, and the line that arms it."""

    surface: str

    def arm(self, session: str) -> str:
        """The line this harness runs to arm the wake for *session*."""
        return await_line(session)


#: One adapter per harness ``native_session.json`` declares.
ADAPTERS: Final[Mapping[str, Adapter]] = {
    'claude': Adapter(
        'a session with a goal is re-invoked when a background Bash (run_in_background, bounded by timeout) exits; '
        'the Stop hook names the arm line while the goal holds and no await runs'
    ),
    'codex': Adapter(
        'a background shell the thread awaits; out of a turn, `codex exec resume <thread id> "<events>"` '
        'resumes the thread with the events as its prompt'
    ),
    'agy': Adapter('a background terminal command the agent awaits; its exit returns the events to the conversation'),
}


def await_events(
    session: str,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    poll_s: float = POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[_forgefeed_inbox.Event]:
    """Block until *session*'s queue holds an event; those events, consumed; ``[]`` at *timeout_s*."""
    deadline = clock() + timeout_s
    while not (found := _forgefeed_inbox.take_events(session)):
        if clock() >= deadline:
            return []
        sleep(poll_s)
    return found


def arm_notice(env: Mapping[str, str] | None = None) -> str | None:
    """The line the session-start hook says: the running harness's surface and its arm line; ``None`` outside one."""
    session = native_session.current(env)
    if not session:
        return None
    agent, native = native_session.split(session)
    return f'{RULE}: arm the wake for this idle session ({ADAPTERS[agent].surface}): {ADAPTERS[agent].arm(native)}'


_QUEUED_GOAL = re.compile(r'\A\s*(?:<pasted_content[^>]*>\s*)?/goal(?:\s+(?P<text>\S.*))?\Z', re.DOTALL)


def _queued_goal(record: Mapping[str, object]) -> bool | None:
    """Whether a queued ``/goal`` record is met: ``False`` for a goal, ``True`` for ``/goal clear``, else ``None``.

    A ``/goal`` typed or pasted while a turn ran is queued and delivered as text, so Claude Code never runs it and
    writes no ``goal_status`` (measured v1 #705, 2026-12-07).
    """
    if record.get('type') != 'queue-operation' or record.get('operation') != 'enqueue':
        return None
    matched = _QUEUED_GOAL.match(str(record.get('content') or ''))
    if not matched:
        return None
    return (matched.group('text') or '').strip().lower() in {'', 'clear'}


def goal_active(transcript: Path) -> bool:
    """Whether *transcript*'s last goal record is unmet.

    A goal record is Claude Code's ``goal_status`` attachment or a ``/goal`` the user queued mid-turn
    (:func:`_queued_goal`); the later one rules.
    """
    met: bool | None = None
    try:
        with transcript.open(encoding='utf-8', errors='replace') as lines:
            for line in lines:
                if '"goal_status"' not in line and '/goal' not in line:
                    continue
                try:
                    record: object = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                entry = cast('dict[str, object]', record)
                if (queued := _queued_goal(entry)) is not None:
                    met = queued
                    continue
                found = entry.get('attachment')
                attachment = cast('dict[str, object]', found) if isinstance(found, dict) else {}
                if attachment.get('type') == 'goal_status':
                    met = bool(attachment.get('met'))
    except OSError:
        return False
    return met is False


def await_armed(session: str, table: Mapping[int, proctable.Proc]) -> bool:
    """Whether a live process runs the await door for *session*."""
    named = re.compile(r'--session(?:=|\s+)["\']?' + re.escape(session) + r'(?![\w-])')
    return any(_AWAIT.search(cmd) and named.search(cmd) for _ppid, cmd in table.values())


def stop_check(
    payload: Mapping[str, object], *, table: Callable[[], Mapping[int, proctable.Proc]] | None = None
) -> str | None:
    """The Stop hook's reason: an active goal with no live await for this session; ``None`` otherwise.

    A session without a goal is never held, nor one already held in this stop (``stop_hook_active``).
    """
    session = str(payload.get('session_id') or '')
    transcript = str(payload.get('transcript_path') or '')
    if payload.get('stop_hook_active') or not native_session.valid(session) or not transcript:
        return None
    if not goal_active(Path(transcript)) or await_armed(session, (table or proctable.process_table)()):
        return None
    return (
        f'{RULE}: this session has an active goal but no wake armed -- a forge event would not re-invoke it. '
        f'Arm it once as a Monitor (or any background process): {await_line(session)} --follow ; or as a bounded '
        f'background command: {bounded_await_line(session)}'
    )


def follow(
    session: str,
    *,
    poll_s: float = POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    unread: Callable[[str, str], list[str]] | None = None,
    host: Callable[[str, float], list[str] | None] | None = None,
) -> None:
    """Stream *session*'s events, each as one line the moment it lands; never returns (its caller bounds it).

    Given *host* (devlab-host stage 2, opt-in), each round long-polls the host's forge reader; a round the host does
    not serve (``None``) reads the inbox itself, today's path.
    """
    while True:
        if host is not None and (lines := host(session, HOST_ROUND_S)) is not None:
            for line in lines:
                emit(line, flush=True)
            continue
        for line in said(session, _forgefeed_inbox.take_events(session), unread):
            emit(line, flush=True)  # a pipe block-buffers: unflushed, a follower hears nothing (v1 #705)
        sleep(poll_s)


def said(
    session: str, events: Sequence[_forgefeed_inbox.Event], unread: Callable[[str, str], list[str]] | None
) -> list[str]:
    """Each event's line; under the first event on a thread, the comments *unread* says *session* has not read."""
    lines: list[str] = []
    asked: set[str] = set()
    for event in events:
        lines.append(event.line)
        if unread is not None and event.thread and event.thread not in asked:
            asked.add(event.thread)
            lines += unread(session, event.thread)
    return lines


def cli(
    args: Sequence[str],
    *,
    unread: Callable[[str, str], list[str]] | None = None,
    host: Callable[[str, float], list[str] | None] | None = None,
) -> int:
    """``await [--session <id>] [--timeout <duration> | --follow]``: the events as a prompt, or the re-arm line.

    ``--follow`` streams each event as one line and never exits (:func:`follow`).

    *unread* (session, thread key) says the thread's comments the session has not read, moving its read receipt.
    *host* (session, wait seconds) asks devlab-host's forge reader first (stage 2, opt-in; the thread comments are
    then read by the host's one reader); ``None`` from it -- no host serves the forge -- is today's path.
    """
    words = list(args)
    session = timeout = ''
    streams = '--follow' in words
    words = [word for word in words if word != '--follow']
    while words:
        flag = words.pop(0)
        if flag in {'--session', '--timeout'} and words:
            session, timeout = (words.pop(0), timeout) if flag == '--session' else (session, words.pop(0))
        else:
            emit(f'{RULE}: await takes --session <id>, --timeout <duration> and --follow, not {flag!r}', err=True)
            return 2
    if not session and (running := native_session.current()):
        session = native_session.split(running)[1]
    if not native_session.valid(session):
        emit(f'{RULE}: no session to wake; run inside a harness or pass --session <native id>', err=True)
        return 1
    if streams:
        follow(session, unread=unread, host=host)
    bound = parse('--timeout', timeout, 'duration', positive=True) if timeout else DEFAULT_TIMEOUT_S
    lines = None if host is None else host(session, bound)
    if lines is None and (found := await_events(session, timeout_s=bound)):
        lines = said(session, found, unread)
    if lines:
        emit(f"{RULE}: news on this session's task:\n" + '\n'.join(lines))
    else:
        emit(f'{RULE}: nothing in {bound:.0f} s; re-arm: {await_line(session)}')
    return 0


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """``stop``: the Stop hook -- hold a session with an active goal and no live await once, naming its arm line.

    It lives here, not in :mod:`dev_lab.dev.forgefeed`, so the inline hook path imports nothing heavy.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] != ['stop']:
        emit(f'{RULE}: sessionwake takes stop, not {args!r}', err=True)
        return 2
    try:
        found: object = json.load(stdin or sys.stdin)
    except ValueError:
        found = {}
    payload = cast('dict[str, object]', found) if isinstance(found, dict) else {}
    if reason := stop_check(payload):
        emit(json.dumps({'decision': 'block', 'reason': reason}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


# ORIGINAL: an idle session woken from its one queue, one adapter per harness (D319)
__provenance__ = ('original',)

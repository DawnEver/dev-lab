"""WAKING AN IDLE SESSION (D319 #3): one neutral delivery queue per session, one adapter per harness.

The queue is the session's inbox (:mod:`dev_lab.dev._forgefeed_inbox`), filled by the hearer whatever the harness.
A prompt hook only fires when a turn starts, so a session whose turn ENDED needs a surface its harness offers to
start one. Each adapter (:data:`ADAPTERS`) names that surface and the line that arms it:

* THE NEUTRAL DOOR: ``python -m dev_lab.dev.forgefeed await --session <id>`` blocks until the queue holds an event,
  prints it as a prompt and exits (:func:`await_events`; bounded by ``--timeout``, then it names its re-arm line).
  Every harness that re-enters an idle session when a background command exits wakes on it.
* The session-start hook arms the running harness's adapter by naming its line (:func:`arm_notice`).

A harness surface dev-lab does not own (a channel server, a resume command) is a contract the harness config meets:
it reads the same queue through the same door, so nothing is delivered twice.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit
from lab_commons.quantity import parse

from dev_lab.dev import _forgefeed_inbox, native_session

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

__all__ = ['ADAPTERS', 'DEFAULT_TIMEOUT_S', 'RULE', 'Adapter', 'arm_line', 'arm_notice', 'await_events', 'cli']

#: The rule the wake serves.
RULE: Final = 'TASK-HEARS-ITS-FORGE-EVENTS'
#: How long one ``await`` blocks when no ``--timeout`` is named: under a harness's background-shell bound.
DEFAULT_TIMEOUT_S: Final = 25 * 60
#: How often an ``await`` looks at the queue.
POLL_S: Final = 5.0


def arm_line(session: str) -> str:
    """The neutral line that waits on *session*'s queue."""
    return f'python -m dev_lab.dev.forgefeed await --session {session}'


@dataclass(frozen=True)
class Adapter:
    """How one harness re-enters an idle session: the *surface* it offers, and the line that arms it."""

    surface: str

    def arm(self, session: str) -> str:
        """The line this harness runs to arm the wake for *session*."""
        return arm_line(session)


#: One adapter per harness ``native_session.json`` declares.
ADAPTERS: Final[Mapping[str, Adapter]] = {
    'claude': Adapter(
        'a background Bash (run_in_background, bounded by timeout) re-invokes the session when it exits; '
        'a channel server may push the same queue as a <channel> message'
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
) -> list[str]:
    """Block until *session*'s queue holds an event; those events, consumed; ``[]`` at *timeout_s*."""
    deadline = clock() + timeout_s
    while not (found := _forgefeed_inbox.take_unread(session)):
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


def cli(args: Sequence[str]) -> int:
    """``await [--session <id>] [--timeout <duration>]``: the events as a prompt, or the re-arm line at the bound."""
    words = list(args)
    session = timeout = ''
    while words:
        flag = words.pop(0)
        if flag in {'--session', '--timeout'} and words:
            session, timeout = (words.pop(0), timeout) if flag == '--session' else (session, words.pop(0))
        else:
            emit(f'{RULE}: await takes --session <id> and --timeout <duration>, not {flag!r}', err=True)
            return 2
    if not session and (running := native_session.current()):
        session = native_session.split(running)[1]
    if not native_session.valid(session):
        emit(f'{RULE}: no session to wake; run inside a harness or pass --session <native id>', err=True)
        return 1
    bound = parse('--timeout', timeout, 'duration', positive=True) if timeout else DEFAULT_TIMEOUT_S
    if found := await_events(session, timeout_s=bound):
        emit(f"{RULE}: news on this session's task:\n" + '\n'.join(found))
    else:
        emit(f'{RULE}: nothing in {bound:.0f} s; re-arm: {arm_line(session)}')
    return 0

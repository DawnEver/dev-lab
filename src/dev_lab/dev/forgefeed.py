"""TASK-HEARS-ITS-FORGE-EVENTS, the machine hearer: ONE process per machine hears the forge for every task.

How a task hears the forge (docs-src/dev/forgefeed.md):

* SUBSCRIPTION IS A LABEL. An issue or PR carrying the label ``task:<slug>`` belongs to task ``<slug>``; a PR a
  session of the task opened or pushed (:mod:`dev_lab.dev.sessionprs`) belongs to it too. Nothing else subscribes.
* ONE READ PER REPOSITORY PER TICK. :func:`read_feed` asks each declared repository (the machine file's ``[repos]``)
  for its issues and PRs updated since that repository's persisted cursor
  (``/repos/<o>/<r>/issues?state=all&since=<cursor>``, the same on GitHub and Gitea; further pages only while full) --
  never a request per issue or per PR. Labels come inline, so routing costs no further read; adding a label moves the
  thread's ``updated_at`` (measured on Gitea 2026-11-18), so a labeled thread is heard on the next tick. A reply of
  304 to the stored ETag costs nothing.
* ROUTED TO THE TASK. Each changed thread goes to every task it belongs to -- a PR a session opened belongs to the
  task its branch ``pr/<slug>/<feature>`` names (:func:`dev_lab.dev.taskledger.slug_on`) -- into that task's queue
  (:func:`dev_lab.dev._forgefeed_inbox.task_pending`). Every session whose checkout works on the task (its branch,
  :func:`dev_lab.dev.taskledger.task_of`) reads the queue through its own cursor, so each hears every event once.
  The same event lands in the inbox of every SESSION that listens to it (:func:`dev_lab.dev.sessionfeed.listeners`:
  its subscribed tasks and threads, its own PRs) whatever branch its checkout is on (D319); ``subscribe`` names them.
  A thread whose newest change is a session's own comment (:func:`record_own`, called by the one comment door,
  within :data:`OWN_WINDOW_S`) is not news to THAT session; every other session listening to it hears it.
* COMMIT STATUSES ARE NOT IN ANY FEED: neither forge notifies a status change, so a session's OPEN PRs keep their
  status read (:func:`dev_lab.dev.sessionpoll.poll_session`) -- the only per-PR read left.
* THE TICK IS A SETTING: ``[forgefeed] tick`` in the machine file (:func:`tick_s`, a duration such as ``"2 min"``),
  default :data:`DEFAULT_TICK_S`; anything but a positive duration is refused by name.
* THE PRUNE DUTY RIDES ON ITS OWN INTERVAL: where the family binds ``prune`` to THIS machine (``{ host = "<name>" }``),
  every ``[forgefeed] prune_duty`` (:func:`dev_lab.dev.branchpolicy.prune_duty_s`) the hearer runs
  :func:`dev_lab.dev.branchpolicy.run_here` over its declared checkouts -- one fetch and one branch survey per repo
  per interval: close landed PRs, sweep, prune merged heads, observe the branch policy (D46).

* ONE STABLE HEARER: ``start`` and the session-start hook run it from the DECLARED dev-lab tool environment
  (``[repos] dev-lab``, :func:`dev_lab.dev.forgefeedstatus.stable_python`) on every host layout -- never the caller's
  tree, which may be an empty root or on any branch; ``status [<slug>]`` answers whether it
  runs and what the task is subscribed to (:mod:`dev_lab.dev.forgefeedstatus`).

``python -m dev_lab.dev.forgefeed`` + :data:`USAGE`; hooks always exit 0.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons.config import section
from lab_commons.liveness import creation_stamp
from lab_commons.log import emit

from dev_lab.dev import (
    _forgefeed_inbox,
    branchpolicy,
    forgewaves,
    forumthreads,
    native_session,
    sessionfeed,
    sessionprs,
    sessionreceipt,
    sessionwake,
    taskledger,
)
from dev_lab.dev.backgroundrun import detach_argv
from dev_lab.dev.forge import Forge, forge_from_remote
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgefeedstatus import (
    RULE,
    NoStableInterpreter,
    alive,
    beat_path,
    current_hearer,
    deaf,
    hearer_retired,
    lock_path,
    running,
    stable_python,
    status,
)
from dev_lab.dev.forgeissue import issue_comments
from dev_lab.dev.forgethreads import (
    Thread,
    declared_seconds,
    is_own,
    own,
    read_feed,
    read_json,
    route,
)
from dev_lab.dev.forgewatch import SESSION_EVERY_S, YIELDED, clients_at
from dev_lab.dev.sessionpoll import poll_session
from dev_lab.ops.consent.door import endpoint_send

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from dev_lab.dev.forgeissue import IssueComment
    from dev_lab.dev.forgework import Client

__all__ = [
    'DEFAULT_TICK_S',
    'FRESH_S',
    'POLL_S',
    'RULE',
    'YIELDED',
    'ensure',
    'hear_feed',
    'heard',
    'held',
    'main',
    'poll_once',
    'run',
    'running',
    'tick_s',
]

#: The tick when the machine file declares none (user ruling D81, 2026-11-19: 2 min until measured live).
DEFAULT_TICK_S: Final = 120
#: The session watch's poll period.
POLL_S: Final = SESSION_EVERY_S
#: A beat older than this is a watcher that stopped polling: two default ticks missed.
FRESH_S: Final = 2 * max(POLL_S, DEFAULT_TICK_S)
#: How long ``start`` waits for the hearer it spawned to tick before it says so.
START_WAIT_S: Final = 30.0
#: The directory, under the machine home, holding the hearer's lock, beat, cursors and task queues.
WATCHER: Final = 'forgefeed'
#: Every verb and its argument: what a call matching none of them is answered with.
USAGE: Final = (
    'usage: python -m dev_lab.dev.forgefeed run | start | status [<slug>] | session-start | inbox | task-pending <slug>'
    ' | subscribe [--session <id>] task:<slug>|<forge>#<n> ... | await [--session <id>] [--timeout <duration>]'
)


def tick_s(table: object = None) -> float:
    """The hearer's tick in seconds: the machine file's ``[forgefeed] tick`` (a duration), else :data:`DEFAULT_TICK_S`.

    Raises:
        ValueError: the declared value is not a positive duration, or is the retired ``tick_s`` (named, with its key).

    """
    return declared_seconds('forgefeed', 'tick', DEFAULT_TICK_S, table)


@contextlib.contextmanager
def held() -> Iterator[bool]:
    """Hold the machine lock for the block; ``False`` (holding nothing) while a live watcher has it."""
    lock = lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    me = {'pid': os.getpid(), 'created': creation_stamp(os.getpid()), 'python': sys.executable}
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if alive(read_json(lock)):
                yield False
                return
            lock.unlink(missing_ok=True)  # a crashed watcher's: taken over
            continue
        os.write(fd, json.dumps(me).encode())
        os.close(fd)
        try:
            yield True
        finally:
            if read_json(lock).get('pid') == me['pid']:
                lock.unlink(missing_ok=True)
        return
    yield False


def _say(thread: Thread) -> str:
    return f'{thread.key} ({thread.kind or "thread"}) changed at {thread.updated}: {thread.title}'


def _pr_tasks() -> dict[str, set[str]]:
    """PR key -> the task its branch ``pr/<slug>/<feature>`` names, for every open PR a session here pushed."""
    tasks: dict[str, set[str]] = {}
    for session in _forgefeed_inbox.sessions():
        for row in sessionprs.open_rows(session):
            if slug := taskledger.slug_on(row.branch):
                tasks.setdefault(row.key, set()).add(slug)
    return tasks


def hear_feed(clients: Callable[[Forge], Client], forges: Iterable[Forge]) -> tuple[str, ...]:
    """One read per declared repository; each changed thread to its tasks' queues and its sessions' inboxes."""
    pr_tasks, mine, subs = _pr_tasks(), own(), sessionfeed.subscribers()
    heard_repos: list[str] = []
    for forge in sorted(set(forges), key=lambda f: f.identity):
        threads = read_feed(clients(forge))
        heard_repos.append(forge.identity)
        for thread in threads:
            _deliver_thread(thread, route(thread, thread.labels, pr_tasks), subs, mine)
    return tuple(heard_repos)


def _deliver_thread(
    thread: Thread, tasks: set[str], subs: dict[str, sessionfeed.Subs], mine: dict[str, list[tuple[float, str]]]
) -> None:
    """*thread* into each of *tasks*' queues and the inbox of each session listening to it but its poster (D319)."""
    line = _say(thread)
    for slug in sorted(tasks):
        _forgefeed_inbox.keep(slug, line)
    for session in sorted(sessionfeed.listeners(thread.key, tasks, subs)):
        if not is_own(thread, mine, session):
            _forgefeed_inbox.deliver(session, line, thread=thread.key)


def _checkouts() -> list[Path]:
    """Every checkout the machine file declares under ``[repos]`` -- no list of its own."""
    return [Path(str(path)) for path in (section('repos') or {}).values()]


def _forges() -> list[Forge]:
    """The repositories to hear: the forge of each of :func:`_checkouts`."""
    forges: list[Forge] = []
    for path in _checkouts():
        with contextlib.suppress(OSError, ValueError, subprocess.CalledProcessError):
            forges.append(forge_from_remote(path))
    return forges


def poll_once(
    *, clients: Callable[[Forge], Client], forges: Callable[[], Iterable[Forge]] | None = None, now: float | None = None
) -> tuple[str, ...]:
    """ONE tick: one read per declared repository, then each session's OPEN PR statuses (no listing carries one).

    The beat records the hosts whose feed was read, the PR keys whose statuses were read, and this tick's FAULTS: each
    row the forge could not answer (row, branch, the error), also said once on stderr -- one bad row never stops the
    hearer (v1 #1 comment 62476).
    """
    started = time.time() if now is None else now
    hosts = hear_feed(clients, (forges or _forges)())
    covers: list[str] = []
    faults: list[str] = []
    for session in _forgefeed_inbox.sessions():
        polled = {row.key for row in sessionprs.open_rows(session)}
        polled |= {sessionprs.Row(row.forge, row.branch).key for row in sessionprs.pending_rows(session)}
        poll_session(
            session,
            clients=clients,
            say=lambda line, s=session: _forgefeed_inbox.deliver(s, line),
            seen=sessionprs.heard(session),
            faults=faults,
        )
        covers += [
            row.key
            for row in sessionprs.open_rows(session)
            if row.key in polled or sessionprs.Row(row.forge, row.branch).key in polled
        ]
    beat = {
        'pid': os.getpid(), 'created': creation_stamp(os.getpid()), 'at': started, 'covers': sorted(covers),
        'hosts': sorted(hosts), 'fresh_s': FRESH_S, 'faults': faults,
    }  # fmt: skip
    for fault in faults:
        emit(f'{RULE}: a row the forge cannot answer, skipped this tick -- {fault}', err=True)
    beat_path().parent.mkdir(parents=True, exist_ok=True)
    beat_path().write_text(json.dumps(beat), encoding='utf-8')
    return tuple(covers)


def heard(session: str, *, now: float | None = None) -> bool:
    """Whether a live watcher's beat is younger than :data:`FRESH_S` and covers every open PR of *session*."""
    beat = read_json(beat_path())
    clock = time.time() if now is None else now
    try:
        fresh = clock - float(beat['at']) <= FRESH_S
        covers = {str(key) for key in beat['covers']}
    except KeyError, TypeError, ValueError:
        return False
    return fresh and alive(beat) and {row.key for row in sessionprs.open_rows(session)} <= covers


def run(
    *,
    clients: Callable[[Forge], Client],
    every_s: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    yielding: Callable[[], str] = hearer_retired,
) -> int:
    """Hold the machine lock and poll until the venv is wanted (:data:`YIELDED`); 1 when another watcher runs.

    By default a tick yields when a newer environment is published beside this one, or when this interpreter is not
    the current tool environment's (:func:`~dev_lab.dev.forgefeedstatus.hearer_retired`): the cause and its door are
    said on stderr, and a retired venv never keeps the machine's hearer.
    """
    period = tick_s() if every_s is None else every_s
    duty_every = branchpolicy.prune_duty_s()
    with held() as mine:
        if not mine:
            return 1
        while not (why := yielding()):
            try:
                poll_once(clients=clients)
            except Exception as died:
                record_crash(died)
                raise
            branchpolicy.duty_once(clients=clients, now=time.time(), every_s=duty_every, checkouts=_checkouts())
            with contextlib.suppress(OSError, ValueError):  # the wave audit is news, never a reason to stop hearing
                forgewaves.refresh(endpoint_send)
            sleep(period)
        emit(why, err=True)
        return YIELDED


def crash_path() -> Path:
    """Where a hearer that died records why: what ``start`` reports instead of claiming it started."""
    return beat_path().with_name('crash.json')


def record_crash(died: BaseException) -> None:
    """Record *died* as the hearer's last exit cause (its stderr is detached, so nothing else would keep it)."""
    crash_path().parent.mkdir(parents=True, exist_ok=True)
    body = {'at': time.time(), 'error': f'{type(died).__name__}: {died}'.splitlines()[0]}
    crash_path().write_text(json.dumps(body), encoding='utf-8')


def ensure() -> bool:
    """Detach a hearer unless a CURRENT one runs -- from the declared dev-lab tool environment; whether one started.

    A hearer running stale code (:func:`~dev_lab.dev.forgefeedstatus.stale`) is this machine's own daemon from an
    older environment: it is stopped and replaced -- the designed upgrade path, never a second hearer beside it.

    Raises:
        NoStableInterpreter: no tool environment is declared or it is missing; never started from a session tree.

    """
    if current_hearer():
        return False
    tool, python = stable_python()
    detach_argv(tool, ['-m', 'dev_lab.dev.forgefeed', 'run'], python=python)
    return True


def _payload(stdin: TextIO) -> dict[str, object]:
    try:
        found: object = json.load(stdin)
    except ValueError:
        return {}
    return cast('dict[str, object]', found) if isinstance(found, dict) else {}


def _task_here(root: Path) -> str | None:
    """The slug of the task *root*'s checkout works on (its branch), else ``None``."""
    with contextlib.suppress(OSError, ValueError, LookupError):
        task = taskledger.task_of(root)
        if task is not None:
            return taskledger.slug_of(task)
    return None


def _forum_here(root: Path) -> tuple[str, ...]:
    """The forum threads *root*'s checkout declares (:mod:`dev_lab.dev.forumthreads`); a bad declaration is said."""
    try:
        return forumthreads.declared(root)
    except ValueError as refused:
        emit(f'{RULE}: the forum is unheard -- {refused}; door: fix the declaration in the repo pyproject')
    except (OSError, subprocess.CalledProcessError) as failed:
        emit(f'{RULE}: the forum is unheard -- its origin is unreadable ({failed}); door: git remote -v')
    return ()


def _session_start(stdin: TextIO) -> None:
    """The SessionStart hook: start the hearer unless one runs; then this session's self-check -- never silently deaf.

    The task the checkout's branch names and the repo's declared forum threads are subscribed first; whatever still
    leaves the session deaf -- to anything, or to the forum -- is said by name with its door
    (:func:`dev_lab.dev.forgefeedstatus.deaf`, :func:`dev_lab.dev.forumthreads.unheard`).
    """
    payload = _payload(stdin)
    try:
        ensure()
    except NoStableInterpreter as refused:
        emit(str(refused))
    except OSError as failed:
        emit(f'{RULE}: the hearer could not be started ({failed}); start it: python -m dev_lab.dev.forgefeed start')
    session = str(payload.get('session_id') or '') or _running_session()
    if not native_session.valid(session):
        return
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    if (slug := _task_here(cwd)) is not None:
        sessionfeed.subscribe(session, tasks=(slug,))
    forum = _forum_here(cwd)
    if forum:
        sessionfeed.subscribe(session, threads=forum)
    now = time.time()
    if why := deaf(session, now=now):
        said = ' | '.join(f'{cause}; door: {door}' for cause, door in why)
        emit(f'{RULE}: session {session} starts DEAF -- {said}')
    if why := forumthreads.unheard(session, forum, now=now):
        said = ' | '.join(f'{cause}; door: {door}' for cause, door in why)
        emit(f'{RULE}: session {session} is DEAF to the forum {" ".join(forum)} -- {said}')
    if notice := sessionwake.arm_notice():
        emit(notice)


def _inbox_hook(stdin: TextIO) -> None:
    """The UserPromptSubmit hook: this session's unread events, once; its branch's task is subscribed on the way."""
    payload = _payload(stdin)
    session = str(payload.get('session_id') or '')
    lines: list[str] = []
    slug = _task_here(Path(str(payload.get('cwd') or Path.cwd()))) if native_session.valid(session) else None
    if slug is not None and slug not in sessionfeed.subscriptions(session).tasks:
        lines += _forgefeed_inbox.take_task_unread(session, slug)  # heard before it subscribed
        sessionfeed.subscribe(session, tasks=(slug,))
    lines += _forgefeed_inbox.take_unread(session)
    if native_session.valid(session):
        lines += forgewaves.news(session)
    if lines := list(dict.fromkeys(lines)):
        said = f"{RULE}: news on this session's task:\n" + '\n'.join(lines)
        emit(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': said}}))


def _running_session() -> str:
    """The native id of the harness session this process runs in; ``''`` outside one or when ambiguous."""
    try:
        return native_session.session_of()
    except ValueError:
        return ''


def _reader(key: str) -> Callable[[str | None], Sequence[IssueComment]]:
    """How thread *key* (``<host>/<owner>/<repo>#<n>``) is read: its comments created at or after a time."""
    where, number = key.rsplit('#', 1)
    host, owner, repo = where.split('/', 2)
    client = clients_at(Path.cwd())(Forge(host, owner, repo))
    return lambda since: issue_comments(client, int(number), since=since)


def _unread(session: str, key: str) -> list[str]:
    """The comments on thread *key* *session* has not read, its receipt moved; a failed read is said with its cause."""
    try:
        return sessionreceipt.unread(session, key, _reader(key))
    except (ForgeCallFailed, OSError, ValueError) as failed:
        where, number = key.rsplit('#', 1)
        door = f'python -m dev_lab.dev.forge issue view {number} in a checkout of {where}'
        return [f'  (its comments were not read: {failed}; read them: {door})']


def _subscribe(args: list[str]) -> int:
    """``subscribe [--session <id>] task:<slug>|<forge>#<n> ...``: what this session hears, by name."""
    named = args[:1] == ['--session'] and len(args) > 1
    session, words = (args[1], args[2:]) if named else (_running_session(), args)
    try:
        tasks, threads = sessionfeed.parse(words)
    except ValueError as refused:
        emit(f'{RULE}: {refused}', err=True)
        return 2
    if not session or not words:
        emit(f'{RULE}: no session to subscribe; run inside a harness or pass --session <native id>', err=True)
        return 1
    held = sessionfeed.subscribe(session, tasks=tasks, threads=threads)
    emit(f'{session} hears tasks {sorted(held.tasks)} and threads {sorted(held.threads)}')
    return 0


def _first_tick(since: float) -> str | None:
    """Wait up to :data:`START_WAIT_S` for a hearer spawned at *since*: ``None`` once it ticked, else why not."""
    deadline = time.monotonic() + START_WAIT_S
    while True:
        crash = cast('dict[str, object]', read_json(crash_path()))
        at = crash.get('at')
        if isinstance(at, int | float) and at >= since:
            return f'the hearer exited in its first tick: {crash.get("error")}'
        tick = cast('dict[str, object]', read_json(beat_path())).get('at')
        if isinstance(tick, int | float) and tick >= since:
            return None
        if time.monotonic() >= deadline:
            return f'the hearer did not tick within {START_WAIT_S:.0f} s; ask: python -m dev_lab.dev.forgefeed status'
        time.sleep(0.2)


def _start() -> int:
    """``start``: the hearer from the stable interpreter, unless one runs; 1 when none runs after it.

    "started" is said only once the spawned hearer TICKED; one that exits first is reported with its cause.
    """
    since = time.time()
    try:
        if not ensure():
            emit('forgefeed: already running')
            return 0
    except NoStableInterpreter as refused:
        emit(str(refused), err=True)
        return 1
    if why := _first_tick(since):
        emit(f'{RULE}: forgefeed did not start -- {why}', err=True)
        return 1
    emit('forgefeed: started')
    return 0


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """``run`` the hearer, ``start`` it, its ``status``, the ``session-start`` / ``inbox`` hook, or a task's events."""
    args = list(sys.argv[1:] if argv is None else argv)
    match args:
        case ['run']:
            return run(clients=clients_at(Path.cwd()))
        case ['start']:
            return _start()
        case ['status'] | ['status', _]:
            root = Path.cwd()
            slug = args[1] if len(args) > 1 else _task_here(root)
            emit(
                '\n'.join(
                    status(slug, clients=clients_at(root), forges=_forges(), pending=_forgefeed_inbox.task_pending)
                )
            )
        case ['session-start', *_]:
            _session_start(stdin or sys.stdin)
        case ['inbox', *_]:
            _inbox_hook(stdin or sys.stdin)
        case ['await', *words]:
            return sessionwake.cli(words, unread=_unread)
        case ['subscribe', *words]:
            return _subscribe(words)
        case ['task-pending', slug]:
            kept = _forgefeed_inbox.task_pending(slug)
            emit('\n'.join(kept) if kept else f'task {slug}: no events kept ({_forgefeed_inbox.queue(slug)})')
        case _:
            emit(USAGE, err=True)
            return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

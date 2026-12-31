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
* A TICK IS BOUNDED BY ITS INTERVAL: the PR reads stop once one tick interval is spent, the beat is written anyway
  with the deferral as a fault, and the next tick starts at the session it did not reach (``resume`` in the beat).
  MEASURED 2026-12-04 (WS5): ~380 serial reads per tick, each waiting out a rate limit up to twice, kept one tick
  running for hours. Every read is bounded by the client's socket timeout and retry budget; the hearer's lock
  carries its watchdog (:data:`STALL_INTERVALS` intervals, :func:`dev_lab.dev.forgefeedstatus.stalled`).
* THE PRUNE DUTY RIDES ON ITS OWN INTERVAL: where the family binds ``prune`` to THIS machine (``{ host = "<name>" }``),
  every ``[forgefeed] prune_duty`` (:func:`dev_lab.dev.branchpolicy.prune_duty_s`) the hearer runs
  :func:`dev_lab.dev.branchpolicy.run_here` over its declared checkouts -- one fetch and one branch survey per repo
  per interval: close landed PRs, sweep, prune merged heads, observe the branch policy (D46).

* THE REAP RIDES ON EVERY TICK (user ruling D496): :func:`dev_lab.dev.reap.sweep` stops the machine's leaked
  processes past their bound (``reap --apply``), and each stop is said, so a leak never waits for a session event.
* THE SCRATCH CENSUS RIDES ON THE TICK (D500: hooks may be off on a workstation, the hearer is a daemon): at most
  every :data:`dev_lab.dev.scratchcensus.EVERY_S` it reports each NEW record under a declared checkout's scratch once
  to the integrator sessions (:func:`dev_lab.dev.scratchcensus.tick`), read-only.

* THE QUESTIONS AWAITING THE USER RIDE ON THE TICK (PROPOSED, #1521): :func:`dev_lab.dev.taskasks.tick` sounds an
  ``asks`` alarm (:func:`dev_lab.dev.forgealarm.sound`, the user's declared ``[alerts]`` channels) for each question
  of this machine's ledger still ``asked`` past ``[asks] alarm`` or ``presented`` past each ``[asks] stale``.

* A SEAT NAMED ON A BOARD IS WOKEN (PROPOSED): a new comment on a ``board`` issue whose line opens ``**<SEAT>:**``
  or ``**<SEAT> or <SEAT>:**`` reaches every session here whose subscribed task the ledger seats there
  (:func:`dev_lab.dev._forgefeed_hear.hear_board`), once per session; ``notify <seat> <comment-url-or-id>`` is the
  explicit door the forum seat calls to wake a named seat with one comment (:func:`_notify`).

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
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

from lab_commons.config import section
from lab_commons.home import part
from lab_commons.liveness import creation_stamp
from lab_commons.log import emit

from dev_lab.dev import (
    _forgefeed_follow,
    _forgefeed_hear,
    _forgefeed_inbox,
    _forgefeed_mail,
    _forgefeed_session,
    branchpolicy,
    forgealarm,
    forgewaves,
    forumthreads,
    native_session,
    reap,
    scratchcensus,
    sessionfeed,
    sessionprs,
    sessionwake,
    taskasks,
)
from dev_lab.dev.backgroundrun import detach_argv
from dev_lab.dev.forge import Forge, forge_from_remote
from dev_lab.dev.forgefeedstatus import (
    RULE,
    NoStableInterpreter,
    alive,
    beat_path,
    current_hearer,
    deaf,
    hearer_faults,
    hearer_retired,
    kit_fault,
    lock_path,
    running,
    stable_python,
    status,
    succeeded,
    tool_kit_lag,
)
from dev_lab.dev.forgememo import remembering
from dev_lab.dev.forgethreads import declared_seconds, read_json
from dev_lab.dev.forgewatch import SESSION_EVERY_S, YIELDED, clients_at
from dev_lab.dev.issuecomments import comment_view
from dev_lab.dev.sessionpoll import poll_session
from dev_lab.ops.consent.door import endpoint_send

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from dev_lab.dev.forgework import Client

__all__ = [
    'DEFAULT_TICK_S',
    'FRESH_S',
    'POLL_S',
    'RULE',
    'YIELDED',
    'ensure',
    'entry',
    'heard',
    'held',
    'main',
    'neutral_dir',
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
#: How long ``start`` waits for the spawned hearer to live (its lock taken, or a beat): a loaded host took 40 s.
HEARTBEAT_S: Final = 60.0
#: A hearer with no beat for this many tick intervals is STALLED: its status says so and ``start`` replaces it.
STALL_INTERVALS: Final = 10
#: The directory, under the machine home, holding the hearer's lock, beat, cursors and task queues.
WATCHER: Final = 'forgefeed'
#: Every verb and its argument: what a call matching none of them is answered with.
USAGE: Final = (
    'usage: python -m dev_lab.dev.forgefeed run | start | status [<slug>] | session-start | inbox | task-pending <slug>'
    f' | {_forgefeed_session.SUBSCRIBE_FORM} | await [--session <id>] [--timeout <duration> | --follow]'
    ' | notify <seat> <comment-url-or-id>'
)
#: A comment's URL: ``https://<host>/<owner>/<repo>/(issues|pull|pulls)/<n>#issuecomment-<id>``.
COMMENT_URL: Final = re.compile(
    r'^https?://(?P<host>[^/]+)/(?P<owner>[^/]+)/(?P<repo>[^/]+)/(?:issues|pulls?)/\d+#issuecomment-(?P<id>\d+)$'
)


def tick_s(table: object = None) -> float:
    """The hearer's tick in seconds: the machine file's ``[forgefeed] tick`` (a duration), else :data:`DEFAULT_TICK_S`.

    Raises:
        ValueError: the declared value is not a positive duration, or is the retired ``tick_s`` (named, with its key).

    """
    return declared_seconds('forgefeed', 'tick', DEFAULT_TICK_S, table)


@contextlib.contextmanager
def held(*, stall_s: float | None = None) -> Iterator[bool]:
    """Hold the machine lock for the block; ``False`` (holding nothing) while a live watcher has it.

    The lock records when it was taken and, given, the holder's watchdog *stall_s*.
    """
    lock = lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    me: dict[str, object] = {
        'pid': os.getpid(), 'created': creation_stamp(os.getpid()), 'python': sys.executable, 'at': time.time()
    }  # fmt: skip
    if stall_s is not None:
        me['stall_s'] = stall_s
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


def _rotated(sessions: list[str], resume: object) -> list[str]:
    """*sessions* starting at *resume* (the one the last tick did not reach), else as given."""
    at = sessions.index(str(resume)) if resume in sessions else 0
    return [*sessions[at:], *sessions[:at]]


def poll_once(
    *,
    clients: Callable[[Forge], Client],
    forges: Callable[[], Iterable[Forge]] | None = None,
    now: float | None = None,
    budget_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[str, ...]:
    """ONE tick: one read per declared repository, then each session's OPEN PR statuses (no listing carries one).

    The beat records the hosts whose feed was read, the PR keys whose statuses were read, and this tick's FAULTS: each
    row the forge could not answer (row, branch, the error), also said once on stderr -- one bad row never stops the
    hearer (v1 #1 comment 62476). Given *budget_s*, no PR row is read once that many seconds of *clock* are spent
    (one row at least); the session it stopped in is the beat's ``resume``, where the next tick starts.
    """
    started = time.time() if now is None else now
    deadline = None if budget_s is None else clock() + budget_s

    def spent() -> bool:
        return deadline is not None and clock() >= deadline

    faults: list[str] = []
    hosts = _forgefeed_hear.hear_feed(clients, (forges or _forges)(), faults)
    covers: list[str] = []
    sessions = _rotated(sorted(_forgefeed_inbox.sessions()), read_json(beat_path()).get('resume'))
    resume = ''
    for index, session in enumerate(sessions):
        if index and spent():
            resume = session
            break
        polled = {row.key for row in sessionprs.open_rows(session)}
        polled |= {sessionprs.Row(row.forge, row.branch).key for row in sessionprs.pending_rows(session)}
        poll_session(
            session,
            clients=clients,
            say=lambda line, s=session: _forgefeed_inbox.deliver(s, line),
            seen=sessionprs.heard(session),
            faults=faults,
            spent=spent,
        )
        covers += [
            row.key
            for row in sessionprs.open_rows(session)
            if row.key in polled or sessionprs.Row(row.forge, row.branch).key in polled
        ]
    if resume:
        faults.append(
            f'tick budget {budget_s:.0f} s spent; the sessions from {resume} on are read first by the next tick'
        )
    beat = {
        'pid': os.getpid(), 'created': creation_stamp(os.getpid()), 'at': started, 'covers': sorted(covers),
        'hosts': sorted(hosts), 'fresh_s': FRESH_S, 'faults': faults, **({'resume': resume} if resume else {}),
    }  # fmt: skip
    for fault in faults:
        emit(f'{RULE}: a row the forge cannot answer, skipped this tick -- {fault}', err=True)
    if lag := tool_kit_lag(started):
        beat['kit_lag'] = lag
        emit(f'{RULE}: the hearer kit lags -- {lag}', err=True)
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
    sweep: Callable[[], Iterable[str]] = reap.sweep,
) -> int:
    """Hold the machine lock and poll until the venv is wanted (:data:`YIELDED`); 1 when another watcher runs.

    By default a tick yields when a newer environment is published beside this one, or when this interpreter is not
    the current tool environment's (:func:`~dev_lab.dev.forgefeedstatus.hearer_retired`), or its
    kit moved: the cause and its door are
    said on stderr, and a retired venv never keeps the machine's hearer.
    """
    period = tick_s() if every_s is None else every_s
    duty_every, kit = branchpolicy.prune_duty_s(), _forgefeed_follow.Follow()
    with held(stall_s=STALL_INTERVALS * period) as mine, _forgefeed_mail.beside(clients, _forges, on=mine):
        if not mine:
            return 1
        while not (why := yielding() or kit.moved()):
            tick = remembering(clients)  # one tick, one read per path: sibling sessions share their PRs' reads
            poll_once(clients=tick, budget_s=period)
            branchpolicy.duty_once(clients=tick, now=time.time(), every_s=duty_every, checkouts=_checkouts())
            with contextlib.suppress(OSError):  # a reap the OS refuses is retried next tick, never a reason to stop
                for line in sweep():
                    emit(line, err=True)
            for news in (  # the wave audit, a scratch record, a waiting question, the hearer's own kit
                lambda: forgewaves.refresh(endpoint_send),
                lambda: scratchcensus.tick(_checkouts()),
                lambda: taskasks.tick(forgealarm.sound),
                kit.tick,
            ):
                with contextlib.suppress(OSError, ValueError):  # never a reason to stop hearing
                    news()
            sleep(period)
        emit(why, err=True)
        return YIELDED


def crash_path() -> Path:
    """Where a hearer that died records why: what ``start`` reports instead of claiming it started."""
    return beat_path().with_name('crash.json')


def stderr_path() -> Path:
    """Where a running hearer's stderr goes: it is detached, so a death's traceback is kept here for ``start``."""
    return beat_path().with_name('hearer.stderr')


def neutral_dir() -> Path:
    """Where the hearer runs: the machine state dir, else the user home -- never inside a checkout.

    A hearer whose cwd is a checkout holds it under TREE-HAS-A-LIVE-RUN for its whole life, whatever tree ``start``
    was launched from (the tool checkout ``ensure`` detached it in, or the caller's lane).
    """
    try:
        state = part('state')
        state.mkdir(parents=True, exist_ok=True)
    except OSError, ValueError:
        return Path.home()
    return state


def _run_logged() -> int:
    """``run`` with its stderr kept in :func:`stderr_path` and ANY death recorded (:func:`record_crash`).

    A cause before the loop (credentials, the machine file, the tick setting) killed the hearer with no word as
    surely as one in a tick; every one is now recorded where ``start`` and ``status`` read it.
    """
    stderr_path().parent.mkdir(parents=True, exist_ok=True)
    with stderr_path().open('w', encoding='utf-8', errors='replace') as kept:
        before, sys.stderr = sys.stderr, kept
        try:
            return run(clients=clients_at(Path.cwd()))
        except Exception as died:
            record_crash(died)
            traceback.print_exc(file=kept)
            raise
        finally:
            sys.stderr = before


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
        NoStableInterpreter: no tool environment is declared or it is missing, or it cannot import the hearer
            (:func:`~dev_lab.dev.forgefeedstatus.kit_fault`: recorded as the crash and said with its door); never
            started from a session tree.

    """
    if current_hearer():
        return False
    tool, python = stable_python()
    if fault := kit_fault(tool, python, 'dev_lab.dev.forgefeed'):
        record_crash(ImportError(fault))
        raise NoStableInterpreter(fault)
    if detach_argv(neutral_dir(), ['-m', 'dev_lab.dev.forgefeed', 'run'], python=python) is False:
        died = OSError('Windows refused the breakaway, so the hearer dies with the process that started it')
        record_crash(died)
        raise died
    return True


def _session_start(stdin: TextIO) -> None:
    """The SessionStart hook: start the hearer unless one runs; then this session's self-check -- never silently deaf.

    The task the checkout's branch names and the repo's declared forum threads are subscribed first; whatever still
    leaves the session deaf -- to anything, or to the forum -- is said by name with its door
    (:func:`dev_lab.dev.forgefeedstatus.deaf`, :func:`dev_lab.dev.forumthreads.unheard`).
    """
    payload = _forgefeed_session.hook_payload(stdin)
    try:
        ensure()
    except NoStableInterpreter as refused:
        emit(str(refused))
    except OSError as failed:
        emit(f'{RULE}: the hearer could not be started ({failed}); start it: python -m dev_lab.dev.forgefeed start')
    if lag := tool_kit_lag(time.time()):
        emit(f'{RULE}: the hearer kit lags -- {lag}')
    session = str(payload.get('session_id') or '') or _forgefeed_session.running_session()
    if not native_session.valid(session):
        return
    cwd = Path(str(payload.get('cwd') or Path.cwd()))
    if (slug := _forgefeed_session.task_here(cwd)) is not None:
        sessionfeed.subscribe(session, tasks=(slug,))
    forum = _forgefeed_session.forum_here(cwd)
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


def _first_heartbeat(since: float) -> str | None:
    """Wait :data:`HEARTBEAT_S` for a hearer spawned at *since*: ``None`` once it holds the lock alive or ticked.

    A hearer that never beats is reported with its cause: its :func:`crash_path` record, else its kept stderr, else
    the bound passed -- never "started" over a dead process.
    """
    deadline = time.monotonic() + HEARTBEAT_S
    while True:
        crash = cast('dict[str, object]', read_json(crash_path()))
        at = crash.get('at')
        if isinstance(at, int | float) and at >= since:
            return f'the hearer died at start: {crash.get("error")}'
        held = cast('dict[str, object]', read_json(lock_path()))
        if isinstance(held.get('at'), int | float) and float(cast('float', held['at'])) >= since and alive(held):
            return None
        tick = cast('dict[str, object]', read_json(beat_path())).get('at')
        if isinstance(tick, int | float) and tick >= since:
            return None
        if time.monotonic() >= deadline:
            return f'no heartbeat within {HEARTBEAT_S:.0f} s -- {_stderr_tail()}'
        time.sleep(0.1)


def _stderr_tail() -> str:
    """The last line the hearer wrote on its kept stderr, or that it wrote none."""
    with contextlib.suppress(OSError):
        lines = [line for line in stderr_path().read_text(encoding='utf-8').splitlines() if line.strip()]
        if lines:
            return f'its stderr ({stderr_path().as_posix()}) ends: {lines[-1].strip()}'
    return f'it wrote no cause ({stderr_path().as_posix()} is empty); ask: python -m dev_lab.dev.forgefeed status'


def _start() -> int:
    """``start``: the hearer from the stable interpreter, unless a serving one runs; 1 when none serves after it.

    "started" is said only at the spawned hearer's first heartbeat (:func:`_first_heartbeat`); "already running" only
    of a live hearer :func:`~dev_lab.dev.forgefeedstatus.hearer_faults` finds nothing wrong with.
    """
    since = time.time()
    try:
        if not ensure():
            if faults := hearer_faults(time.time()):
                said = ' | '.join(f'{cause}; door: {door}' for cause, door in faults)
                emit(f'{RULE}: forgefeed is not running -- {said}', err=True)
                return 1
            held = cast('dict[str, object]', read_json(lock_path()))
            python = held.get('python') or 'interpreter unrecorded'
            emit(f'forgefeed: already running (pid {held.get("pid")}, {python})')
            return 0
    except (NoStableInterpreter, OSError) as refused:
        emit(f'{RULE}: forgefeed did not start -- {refused}', err=True)
        return 1
    if why := _first_heartbeat(since):
        emit(f'{RULE}: forgefeed did not start -- {why}', err=True)
        return 1
    emit('forgefeed: started')
    return 0


def _notify_words(words: list[str]) -> int:
    """``notify <seat> <comment>`` from its words."""
    seat, comment = words
    return _notify(seat, comment)


def _notify(seat: str, comment: str) -> int:
    """``notify``: wake every session here holding *seat* with *comment* (a URL, or an id on this checkout's forge).

    1, said by name with its door, when the ledger seats no task there, the comment cannot be named or read, or no
    session on this machine holds the seat.
    """
    by_task = _forgefeed_hear.ledger_seats()
    if seat not in by_task.values():
        known = ', '.join(sorted(set(by_task.values()))) or 'none'
        emit(f'{RULE}: no open task of the ledger has seat {seat!r} (seats: {known}); door: task seat <slug> <seat>',
             err=True)  # fmt: skip
        return 1
    root = Path.cwd()
    if found := COMMENT_URL.match(comment):
        forge, ident = Forge(found['host'], found['owner'], found['repo']), int(found['id'])
    elif comment.isdigit():
        forge, ident = forge_from_remote(root), int(comment)
    else:
        emit(f'{RULE}: {comment!r} is no comment; name its URL (...#issuecomment-<id>) or its id', err=True)
        return 1
    try:
        read = comment_view(clients_at(root)(forge), ident)
    except (OSError, ValueError) as failed:
        emit(f'{RULE}: comment {ident} on {forge.identity} could not be read -- {failed}', err=True)
        return 1
    held = _forgefeed_hear.session_seats(sessionfeed.subscribers(), by_task)
    if not any(seat in mine for mine in held.values()):
        emit(f'{RULE}: no session on this machine holds seat {seat}; door: that seat subscribes its task '
             f'(python -m dev_lab.dev.forgefeed subscribe task:<slug>)', err=True)  # fmt: skip
        return 1
    woken = _forgefeed_hear.wake(f'{forge.identity}#{read.issue}', read, {seat}, held)
    emit(f'forgefeed: seat {seat} woken in {len(woken)} session(s)' + ('' if woken else ' (already delivered)'))
    return 0


#: The verbs answered from their words alone, each by its door.
_WORDED: Final[dict[str, Callable[[list[str]], int]]] = {
    'await': _forgefeed_session.await_events,
    'subscribe': _forgefeed_session.subscribe,
    'notify': _notify_words,
}


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """``run`` the hearer, ``start`` it, its ``status``, the ``session-start`` / ``inbox`` hook, or a task's events."""
    args = list(sys.argv[1:] if argv is None else argv)
    match args:
        case _ if {'-h', '--help'} & set(args):  # help on any verb is the usage, never a target (v1 #1465)
            emit(USAGE)
        case ['run']:
            return succeeded(_run_logged(), start=ensure, record=record_crash)
        case ['start']:
            return _start()
        case ['status'] | ['status', _]:
            root = Path.cwd()
            slug = args[1] if len(args) > 1 else _forgefeed_session.task_here(root)
            emit(
                '\n'.join(
                    status(slug, clients=clients_at(root), forges=_forges(), pending=_forgefeed_inbox.task_pending)
                )
            )
        case ['session-start', *_]:
            _session_start(stdin or sys.stdin)
        case ['inbox', *_]:
            _forgefeed_session.inbox_hook(stdin or sys.stdin)
        case [('await' | 'subscribe') as verb, *_] | [('notify') as verb, _, _]:
            return _WORDED[verb](args[1:])
        case ['task-pending', slug]:
            kept = _forgefeed_inbox.task_pending(slug)
            emit('\n'.join(kept) if kept else f'task {slug}: no events kept ({_forgefeed_inbox.queue(slug)})')
        case _:
            emit(USAGE, err=True)
            return 2
    return 0


def entry(argv: list[str] | None = None) -> int:
    """The process entry: ``run`` and ``start`` leave the launching tree for :func:`neutral_dir`, then :func:`main`.

    The chdir is the PROCESS's, so it lives here and never in :func:`main`, which tests call in-process.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (['run'], ['start']):
        os.chdir(neutral_dir())
    return main(args)


if __name__ == '__main__':
    raise SystemExit(entry())


# ORIGINAL: one machine hearer reads declared repos' updated issues into task inboxes (D79, D81)
__provenance__ = ('original',)

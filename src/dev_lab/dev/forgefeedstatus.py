"""IS MY TASK HEARD? The machine hearer's liveness, its stable interpreter, and a task's subscription (v1 #2).

:mod:`dev_lab.dev.forgefeed` is the hearer; this module answers about it without importing it:

* THE LOCK AND THE BEAT. The hearer holds ``lock.json`` (pid, creation stamp, interpreter, start, watchdog) and
  writes ``beat.json`` after every tick, both under :func:`~dev_lab.dev.forgethreads.feed_dir`. A recycled pid reads
  as gone (:func:`alive`).
* THE WATCHDOG. A live hearer with no beat for longer than its watchdog (the lock's ``stall_s``, measured from its
  last beat or its start) is STALLED (:func:`stalled`): ``status`` says so instead of "running", a session starts
  told, and ``start`` -- the session-start hook too -- replaces it (:func:`current_hearer`).
* A DECLARED STABLE INTERPRETER. The hearer outlives every session, so it runs from the dev-lab TOOL environment:
  the current environment of the checkout the machine file declares as ``[repos] dev-lab`` (:func:`stable_python`)
  -- never the caller's tree, whose main may be an empty root with no pyproject (D319) or on any branch, and never a
  linked worktree's, which is republished or pruned under it (v1 #2).
* THE DOOR. Whatever cannot start it names :func:`start_door`; a label write that subscribes a task while no hearer
  runs says so (:func:`unheard_notice`).
* ``forgefeed status [<slug>]`` (:func:`status`): the hearer (pid, interpreter, last tick), then EACH SESSION by
  name -- whether it hears, since when, else why not and the door (:func:`deaf`, D319) -- then the task's
  subscription -- the open issues labeled ``task:<slug>`` in each declared repository -- and its kept events. The
  session-start hook says the same :func:`deaf` reasons, so no session starts silently deaf.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import lab_commons.launch as _door
from lab_commons.config import section
from lab_commons.liveness import still_the_same_process
from lab_commons.log import emit

from dev_lab.dev import _forgefeed_inbox, sessionfeed, sessionprs
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgethreads import LABEL, feed_dir, read_json
from dev_lab.dev.forgewatch import YIELDED, env_superseded
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import current

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = [
    'KIT_RULE',
    'RULE',
    'NoStableInterpreter',
    'alive',
    'beat_path',
    'deaf',
    'foreign_env',
    'hearer_faults',
    'hearer_retired',
    'kit_fault',
    'lock_path',
    'refresh_door',
    'running',
    'stable_python',
    'stale',
    'stalled',
    'start_door',
    'status',
    'succeeded',
    'tool_kit_lag',
    'unheard_notice',
]

#: The rule the hearer serves.
RULE: Final = 'TASK-HEARS-ITS-FORGE-EVENTS'
#: The ``[repos]`` key of the checkout whose environment is the hearer's declared tool environment.
TOOL_REPO: Final = 'dev-lab'
#: How many open issues one repository lists for a subscription.
_LISTED: Final = 100
#: The watchdog of a lock that records none (a hearer started before the watchdog existed): 20 min.
STALL_DEFAULT_S: Final = 1200.0
#: The rule a machine-kit verb that cannot import serves: it says so by name, never dies silently.
KIT_RULE: Final = 'KIT-IMPORTS-OR-SAYS-SO'
#: The bound of the import probe a detached machine-kit verb is preceded by.
_PROBE_S: Final = 60


class NoStableInterpreter(LookupError):
    """No main checkout with a current environment to run the hearer from; the message names the door."""


def lock_path() -> Path:
    """The hearer's lock: who holds the machine's one hearer."""
    return feed_dir() / 'lock.json'


def beat_path() -> Path:
    """The hearer's beat: written after every tick."""
    return feed_dir() / 'beat.json'


def alive(held_by: Mapping[str, object]) -> bool:
    """Whether the process *held_by* names (pid and creation stamp) still runs; a recycled pid is gone."""
    try:
        return bool(still_the_same_process(int(str(held_by['pid'])), held_by.get('created')))
    except KeyError, TypeError, ValueError:
        return False


def running() -> bool:
    """Whether a live hearer holds the machine lock."""
    return alive(read_json(lock_path()))


def stale() -> str:
    """Why the live hearer runs OLD code: its interpreter is not the declared tool environment's current one; ``''``.

    A hearer outlives every environment update; one started before a publish keeps the code it loaded, so it hears
    nothing a newer version added (live test 2026-11-30: a hearer from an 11-27 environment ignored every session
    subscription). ``''`` when none runs or no tool environment is declared (that is :func:`deaf`'s own cause).
    """
    held = cast('dict[str, object]', read_json(lock_path()))
    if not alive(held):
        return ''
    try:
        python = stable_python()[1]
    except NoStableInterpreter:
        return ''
    running_from = str(held.get('python') or '')
    with contextlib.suppress(OSError):
        if running_from and Path(running_from).resolve() == python.resolve():
            return ''
    return (
        f'the hearer (pid {held.get("pid")}) runs stale code from {running_from or "an unrecorded interpreter"}, '
        f'not the current tool environment {python}'
    )


def hearer_retired() -> str:
    """Why THIS hearer stops now: its venv is superseded, or it is not the current tool environment's; ``''``."""
    return env_superseded() or foreign_env(sys.executable)


def succeeded(code: int, *, start: Callable[[], object], record: Callable[[BaseException], object]) -> int:
    """*code*, a hearer that yielded its environment (:data:`~dev_lab.dev.forgewatch.YIELDED`) first starting the next.

    Measured 2026-12-25: a kit follow published an environment, the hearer left the old one as designed, and the machine
    heard no mail and no forge event for 26 minutes, until a session started one by hand. A start that fails is
    recorded as the hearer's crash, which ``status`` and the next session start say.
    """
    if code == YIELDED:
        try:
            start()
        except (NoStableInterpreter, OSError) as failed:
            record(failed)
    return code


def foreign_env(python: str) -> str:
    """Why a hearer running from *python* must stop: it is not the current tool environment's interpreter; ``''``.

    MEASURED 2026-11-30 (v1 #442): a hearer launched by an older dev-lab pinned in a consumer's venv ran from that
    checkout's retired ``.venvs/<name>`` while status expected dev-lab's current env, so every session was deaf. The
    hearer asks this on every tick and exits on a cause, naming the door that starts it from the current env.
    """
    try:
        current_python = stable_python()[1]
    except NoStableInterpreter as missing:
        return str(missing)
    with contextlib.suppress(OSError):
        if Path(python).resolve() == current_python.resolve():
            return ''
    return (
        f'{RULE}: this hearer runs from {python}, not the current tool environment {current_python}; it exits so '
        f'the current one can hear. door: {current_python} -m dev_lab.dev.forgefeed start'
    )


def stalled(now: float) -> str:
    """Why the live hearer is STALLED -- no beat within its watchdog since its last beat or its start; ``''``.

    MEASURED 2026-12-04 (WS5): a hearer whose ticks ran for hours under a forge rate limit read "running" for 3.6 h
    and ``start`` answered "already running" while every session was deaf.
    """
    held = cast('dict[str, object]', read_json(lock_path()))
    if not alive(held):
        return ''
    beat = cast('dict[str, object]', read_json(beat_path()))
    stamps = [held.get('at'), beat.get('at') if beat.get('pid') == held.get('pid') else None]
    seen = [float(at) for at in stamps if isinstance(at, int | float)]
    limit = held.get('stall_s')
    limit_s = float(limit) if isinstance(limit, int | float) else STALL_DEFAULT_S
    last = max(seen, default=None)
    if last is not None and now - last <= limit_s:
        return ''
    since = f'for {now - last:.0f} s' if last is not None else 'since it started'
    return f'the hearer (pid {held.get("pid")}) is STALLED: no tick ended {since}, past its {limit_s:.0f} s watchdog'


#: How long :func:`current_hearer` waits for a hearer it stopped to be gone.
_STOP_WAIT_S: Final = 10.0


def current_hearer() -> bool:
    """Whether a CURRENT, ticking hearer runs; a :func:`stale` or :func:`stalled` one is stopped here, said once.

    The designed replacement path: the hearer is ended (bounded wait) so ``start`` takes its lock over, never a
    second hearer beside it.
    """
    if not running():
        return False
    if not (cause := stale() or stalled(time.time())):
        return True
    holder = cast('dict[str, object]', read_json(lock_path()))
    emit(f'{RULE}: {cause}; replacing it')
    _stop_hearer(int(str(holder['pid'])))
    return False


def _stop_hearer(pid: int) -> None:
    """End this machine's own stale hearer and wait (bounded) until it is gone; its lock is then taken over."""
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGTERM)  # TerminateProcess on Windows
    deadline = time.monotonic() + _STOP_WAIT_S
    while running() and time.monotonic() < deadline:
        time.sleep(0.2)


def stable_python(repos: Mapping[str, object] | None = None) -> tuple[Path, Path]:
    """``(tool checkout, interpreter)`` the hearer runs in: the CURRENT environment of ``[repos] dev-lab``.

    *repos* is the machine file's ``[repos]`` (read when ``None``). Independent of the caller's tree and its branch.

    Raises:
        NoStableInterpreter: no ``[repos] dev-lab`` is declared, or its checkout has no environment.

    """
    declared = cast('Mapping[str, object]', section('repos') or {}) if repos is None else repos
    if not declared.get(TOOL_REPO):
        msg = (
            f'{RULE}: the machine file declares no [repos] {TOOL_REPO}, so no stable tool environment holds the '
            f'hearer; declare the dev-lab checkout there, bootstrap it from inside it (cd <that checkout> && '
            '<a python with dev_lab> -m dev_lab.dev.dep --bootstrap <that checkout>), '
            'then start the hearer: <its python> -m dev_lab.dev.forgefeed start'
        )
        raise NoStableInterpreter(msg)
    tool = Path(str(declared[TOOL_REPO]))
    python = current(tool).joinpath(*VENV_LAYOUTS[os.name][1:])
    if not python.is_file():
        msg = (
            f'{RULE}: the dev-lab tool checkout {tool} ([repos] {TOOL_REPO}) has no environment ({python} is '
            f'missing), and the hearer never runs from a session tree; bootstrap it from inside it (cd {tool} && '
            f'<a python with dev_lab> -m dev_lab.dev.dep --bootstrap {tool}), '
            f'then start the hearer: {python} -m dev_lab.dev.forgefeed start'
        )
        raise NoStableInterpreter(msg)
    return tool, python


def start_door() -> str:
    """The command that starts the machine's hearer, from its declared tool interpreter."""
    try:
        python = str(stable_python()[1])
    except NoStableInterpreter:
        python = '<[repos] dev-lab python>'
    return f'{python} -m dev_lab.dev.forgefeed start'


def refresh_door(tool: Path | None = None, python: Path | None = None) -> str:
    """The commands that refresh the machine kit: fast-forward the ``[repos] dev-lab`` checkout, then sync its env."""
    if tool is None or python is None:
        try:
            tool, python = stable_python()
        except NoStableInterpreter:
            return f'declare and bootstrap [repos] {TOOL_REPO} (python -m dev_lab.dev.dep --bootstrap <that checkout>)'
    return (
        f'python -m dev_lab.dev.netverb -- git -C {tool.as_posix()} pull --ff-only, then from that checkout '
        f'{python.as_posix()} -m dev_lab.dev.dep --sync'
    )


def kit_fault(tool: Path, python: Path, module: str) -> str:
    """The named line saying *python* cannot import *module* (a stale or broken machine kit); ``''`` when it can.

    A verb started DETACHED from the kit has no stderr anyone reads: measured on a seat whose kit lagged 2241 commits,
    an old ``lab-commons`` without ``lab_commons.quantity`` killed the hearer at import with no word. The probe runs
    first, bounded, and its failure is said with the module and the door (:func:`refresh_door`). An interpreter that
    cannot even be launched is not judged here: the detach that follows reports its own OSError.
    """
    try:
        done = _door.run([str(python), '-c', f'import {module}'], capture_output=True, text=True, encoding='utf-8',
                         errors='replace', check=False, timeout=_PROBE_S)  # fmt: skip
    except OSError, subprocess.SubprocessError:
        return ''
    if done.returncode == 0:
        return ''
    said = next((line for line in reversed(str(done.stderr).splitlines()) if line.strip()), f'exit {done.returncode}')
    return (
        f'{KIT_RULE}: {module} cannot start in the machine kit {python.as_posix()} -- {said.strip()}. '
        f'Door: refresh the kit: {refresh_door(tool, python)}'
    )


def unheard_notice(labels: Iterable[str]) -> str | None:
    """The line a ``task:<slug>`` label write says while no hearer runs; ``None`` when one runs or none subscribes."""
    tasks = sorted({label for label in labels if label.startswith(LABEL) and len(label) > len(LABEL)})
    if not tasks or running():
        return None
    return (
        f'{RULE}: no hearer runs on this machine, so {", ".join(tasks)} is labeled but not heard; '
        f'start it: {start_door()}'
    )


def _hearer(now: float) -> list[str]:
    held = cast('dict[str, object]', read_json(lock_path()))
    beat: dict[str, object] = read_json(beat_path())
    tick = beat.get('at')
    faults = beat.get('faults')
    rows = [str(f) for f in cast('list[object]', faults)] if isinstance(faults, list) else []
    skipped = [f'  last tick skipped a row the forge cannot answer -- {fault}' for fault in rows]
    ago = f'last tick {now - float(tick):.0f} s ago' if isinstance(tick, int | float) else 'no tick recorded'
    if alive(held):
        python = str(held.get('python') or '(interpreter not recorded)')
        hosts = beat.get('hosts')
        heard = len(cast('list[object]', hosts)) if isinstance(hosts, list) else 0
        said = f'hearer: running, pid {held["pid"]} ({python}), {ago}, {heard} repos heard'
        if cause := stalled(now):
            return [f'hearer: STALLED, pid {held["pid"]} ({python}), {ago} -- {cause}; replace it: {start_door()}']
        if cause := stale():
            said += f' -- STALE: {cause}; restart it on the current code: {start_door()}'
        return [said, *skipped, *_lagging(now)]
    if isinstance(tick, int | float) and now - tick > STALL_DEFAULT_S:
        dead = f'hearer: DEAD -- {ago}, past the {STALL_DEFAULT_S:.0f} s watchdog; start it: {start_door()}'
        return [dead, *skipped, *_lagging(now)]
    return [f'hearer: NOT running ({ago}); start it: {start_door()}', *skipped, *_lagging(now)]


def _lagging(now: float) -> list[str]:
    return [f'hearer kit: {lag}'] if (lag := tool_kit_lag(now)) else []


def tool_kit_lag(now: float) -> str:
    """The hearer's tool checkout lagging integration past the window (:func:`dev_lab.dev.venvfollow.kit_lag`); ``''``.

    The tool checkout is dev-lab itself: its kit is editable, so the lag is its HEAD behind the last-fetched trunk.
    """
    try:
        tool = stable_python()[0]
    except NoStableInterpreter:
        return ''
    from dev_lab.dev.venvfollow import kit_lag  # noqa: PLC0415 -- the follow's import set, kept off the light start

    return kit_lag(tool, now=now, installed=()) or ''


def _subscribed(slug: str, clients: Callable[[Forge], Client], forges: Iterable[Forge]) -> list[str]:
    label, found = f'{LABEL}{slug}', 0
    lines: list[str] = []
    for forge in sorted(set(forges), key=lambda f: f.identity):
        try:
            issues = clients(forge).issue_list(state='open', limit=_LISTED, labels=[label])
        except (ForgeCallFailed, OSError, ValueError) as failed:
            lines.append(f'  {forge.identity}: unreadable ({failed})')
            continue
        found += len(issues)
        lines += [f'  {forge.identity}#{one.number} {one.title}' for one in issues]
    if not found:
        lines.append(f'  no open issue carries {label}; subscribe one: forge issue label <N> --add {label}')
    return [f'task {slug}: {found} open thread(s) labeled {label}', *lines]


def _iso(at: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(at))


def hearer_faults(now: float) -> list[tuple[str, str]]:
    """Why no CURRENT, ticking hearer serves this machine, each with its door; ``[]`` when one does."""
    found: list[tuple[str, str]] = []
    if not running():
        crash = cast('dict[str, object]', read_json(beat_path().with_name('crash.json')))
        died = f' (it died: {crash["error"]})' if crash.get('error') else ''
        found.append((f'no hearer runs on this machine{died}', f'restart it: {start_door()}'))
    elif cause := stale() or stalled(now):
        found.append((cause, f'{start_door()} (replaces it)'))
    return found


def deaf(session: str, *, now: float) -> list[tuple[str, str]]:
    """Why *session* would not hear, each with its door; ``[]`` when it hears."""
    found = hearer_faults(now)
    subs = sessionfeed.subscriptions(session)
    if not (subs.tasks or subs.threads or sessionprs.open_rows(session)):
        door = f'python -m dev_lab.dev.forgefeed subscribe --session {session} task:<slug> | <forge>/<o>/<r>#<n>'
        found.append(('subscribed to nothing and no open PR', door))
    return found


def _sessions(now: float) -> list[str]:
    lines: list[str] = []
    for session in sorted(set(sessionfeed.subscribers()) | set(_forgefeed_inbox.sessions())):
        subs, rows = sessionfeed.subscriptions(session), sessionprs.open_rows(session)
        if not subs.tasks and (subs.threads or rows):
            door = f'python -m dev_lab.dev.forgefeed subscribe --session {session} task:<slug>'
            lines.append(f'session {session}: DEAF-TO-ITS-TASK -- subscribed to no task; door: {door}')
        if why := deaf(session, now=now):
            lines.append(f'session {session}: DEAF -- ' + ' | '.join(f'{cause}; door: {door}' for cause, door in why))
            continue
        since = subs.since or min(row.at for row in rows)
        heard = [f'tasks {", ".join(sorted(subs.tasks))}'] if subs.tasks else []
        heard += [f'threads {", ".join(sorted(subs.threads))}'] if subs.threads else []
        heard += [f'{len(rows)} open PR(s)'] if rows else []
        lines.append(f'session {session}: hears since {_iso(since)} ({"; ".join(heard)})')
    return lines or ['sessions: none subscribed and none with a PR on this machine']


def status(
    slug: str | None,
    *,
    clients: Callable[[Forge], Client],
    forges: Iterable[Forge],
    pending: Callable[[str], list[str]],
    now: float | None = None,
) -> list[str]:
    """``forgefeed status [<slug>]``: the hearer's liveness, then -- given a task -- its subscription and queue."""
    clock = time.time() if now is None else now
    lines = [*_hearer(clock), *_sessions(clock)]
    if slug is None:
        return [*lines, 'task: none named and this checkout works on none; ask: forgefeed status <slug>']
    lines += _subscribed(slug, clients, forges)
    with contextlib.suppress(OSError):
        kept = pending(slug)
        lines.append(f'queue: {len(kept)} event(s) kept for {slug} (forgefeed task-pending {slug})')
    return lines


# the hearer's liveness, stable interpreter and a task's subscription (v1 #2)
__provenance__ = ('original',)

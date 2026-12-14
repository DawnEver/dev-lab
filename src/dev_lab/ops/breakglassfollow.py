"""The upgrade follow as the break-glass server sees it, and the one door that re-runs it -- both with no ssh.

2026-12-14: forge-a1's break-glass server ran a dev-lab 13 first-parent commits behind ``integrate/main`` and missed
the D220 stamping fixes; ``forge breakglass status`` said only the sha, and every read of the follow state (its
audit, its unit) needed an ssh session the user's TOTP gates. So the break-glass role -- already reachable from a
workstation through its authenticated ssh ForceCommand and HTTPS door (:mod:`dev_lab.ops.httpsdoor`), and serving
as root through its one sudoers line (:mod:`dev_lab.ops.forcecommand`) -- reports and re-runs the follow itself:

* :func:`report` (:func:`status_answer` carries it as ONE ``follow: <json>`` line, then its wall): the
  ``[ops.upgrade] follow`` ref, its tip as the follow's own cache last fetched it, how many first-parent commits the
  installed sha is behind it, the follow's last audit line (:data:`dev_lab.ops.upgradefollow.AUDIT`) and its units'
  state. It names a WALL -- cause and door -- when the host lags past :data:`GRACE` follow intervals (the interval
  read from ``[ops.upgrade] schedule``), when the last attempt toward the tip was not installed or proven, or when
  the lag cannot be read at all. A missing audit is SAID (a healthy follow that never moved writes none), never
  skipped.
* :func:`rerun` (the ``follow`` action): ``systemctl start --no-block`` of the declared follow unit and nothing
  else -- the same action as :data:`~dev_lab.ops.installunits.UPGRADE_NOW`, authorized durably by the declared
  ``follow`` (user ruling 2026-11-13). ``start`` of an active oneshot is a no-op, so it is idempotent; one start per
  :data:`RERUN_EVERY_S` (a later ask inside the window answers when the last one was started, and starts nothing).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door

from dev_lab.dev.gitenv import unlocated
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.installunits import UNIT, UPGRADE_NOW
from dev_lab.ops.request import FOLLOW_LINE, version_line
from dev_lab.ops.upgradefollow import AUDIT, LOG, PROVEN, TIMER
from dev_lab.ops.wave import Wave

__all__ = [
    'GRACE',
    'RERUN_EVERY_S',
    'SERVICE',
    'Runner',
    'interval_seconds',
    'parse',
    'report',
    'rerun',
    'run_argv',
    'status_answer',
]

#: The follow's service and timer units.
SERVICE: Final = f'{UNIT}-{TIMER}.service'
_TIMER_UNIT: Final = f'{UNIT}-{TIMER}.timer'
#: How many follow intervals a missing commit may wait before the lag is a wall: one tick to see it, one to install.
GRACE: Final = 2
#: The shortest spacing of two follow starts through :func:`rerun`.
RERUN_EVERY_S: Final = 300.0
_CACHE: Final = 'upgrade-follow/source.git'
_STAMP: Final = 'follow-rerun.json'
_GOOD: Final = frozenset({'installed', PROVEN})

#: ``argv -> (exit code, stdout)``.
type Runner = Callable[[list[str]], tuple[int, str]]


def run_argv(argv: list[str]) -> tuple[int, str]:
    """Run *argv*; its exit code and stdout."""
    try:
        done = _door.run(argv, check=False, capture_output=True, text=True, encoding='utf-8', env=unlocated())
    except OSError as missing:  # no systemctl or git here: an unreadable state, never a crashed status
        return 127, str(missing)
    return done.returncode, done.stdout


_EVERY_MINUTES: Final = re.compile(r'^\*:0?0/(\d+)$|^\*:\*/(\d+)$|^\*:0/(\d+)$')
_NAMED: Final = {'minutely': 60.0, 'hourly': 3600.0, 'daily': 86400.0, 'weekly': 604800.0}


def interval_seconds(schedule: str) -> float | None:
    """The period of the ``OnCalendar`` *schedule* (``*:0/15``, ``hourly``, ``*:05``); None when not one of those."""
    text = schedule.strip()
    if text in _NAMED:
        return _NAMED[text]
    if found := _EVERY_MINUTES.match(text):
        return 60.0 * int(next(group for group in found.groups() if group))
    if re.fullmatch(r'\*:\d{1,2}(:\d{1,2})?', text):
        return 3600.0
    return None


def _last_audit(path: Path) -> tuple[dict[str, Any] | None, str]:
    try:
        rows = path.read_text(encoding='utf-8').splitlines()
    except OSError as unread:
        return None, f'the follow audit {path} is unreadable ({type(unread).__name__}): no attempt is recorded'
    try:
        return (json.loads(rows[-1]) if rows else None), '' if rows else f'the follow audit {path} is empty'
    except ValueError as bad:
        return None, f'the follow audit {path} ends in an unreadable line ({bad})'


def _units(run: Runner) -> dict[str, str]:
    said: dict[str, str] = {}
    for unit, keys in ((SERVICE, 'ActiveState,Result,ExecMainExitTimestamp'), (_TIMER_UNIT, 'ActiveState')):
        code, out = run(['systemctl', 'show', unit, '-p', keys])
        if code != 0:
            said[unit] = f'unreadable (systemctl show exit {code})'
            continue
        said[unit] = ', '.join(line.strip() for line in out.splitlines() if line.strip()) or 'no state'
    return said


def _lag(cache: Path, branch: str, installed: str, run: Runner) -> tuple[str, int | None, float | None, str]:
    """``(tip, behind, oldest missing commit time, why unknown)`` from the follow's own fetch cache."""
    git = ['git', '-c', 'safe.directory=*', '-C', str(cache)]
    code, tip = run([*git, 'rev-parse', '--verify', '-q', f'refs/follow/{branch}'])
    if code != 0 or not tip.strip():
        return '', None, None, f'the follow cache {cache} holds no refs/follow/{branch}: the follow never fetched'
    tip = tip.strip()
    if not installed:
        return tip, None, None, 'this server records no installed dev-lab sha'
    code, out = run([*git, 'rev-list', '--first-parent', '--format=%ct', '--no-commit-header', f'{installed}..{tip}'])
    if code != 0:
        return tip, None, None, f'the installed {installed} is unknown to the follow cache (rev-list exit {code})'
    times = [int(line) for line in out.split() if line.isdigit()]
    return tip, len(times), (float(min(times)) if times else None), ''


def report(
    config: OpsConfig, installed: str, *, now: datetime | None = None, run: Runner | None = None
) -> dict[str, Any]:
    """The follow as this host sees it (the module docstring); ``wall`` is ``''`` when nothing stands in the way."""
    role = config.upgrade
    if role is None or not role.follow:
        return {
            'ref': '',
            'wall': '',
            'said': f'{config.path} declares no [ops.upgrade] follow: upgrades are consented',
        }
    at, run = now or datetime.now(UTC), run or run_argv
    tip, behind, oldest, unknown = _lag(config.home / _CACHE, role.follow, installed, run)
    last, unread = _last_audit(config.home / AUDIT)
    every = interval_seconds(role.schedule)
    found: dict[str, Any] = {'ref': role.follow, 'tip': tip, 'installed': installed, 'behind': behind,
                             'interval_s': every, 'last': last, 'audit': unread, 'units': _units(run)}  # fmt: skip
    door = f're-run the follow: `python -m dev_lab.dev.forge breakglass follow` (on the host: `{UPGRADE_NOW}`)'
    causes: list[str] = []
    if unknown:
        causes.append(f'the lag is unreadable: {unknown}')
    elif behind:
        waited = at.timestamp() - (oldest or at.timestamp())
        bound = GRACE * every if every else 0.0
        if waited > bound:
            causes.append(f'dev-lab {installed[:12]} is {behind} first-parent commit(s) behind {role.follow} '
                          f'({tip[:12]}), the oldest missing for {waited / 60:.0f} min, past {GRACE} follow '
                          f'interval(s) ({role.schedule})')  # fmt: skip
    if last and last.get('result') not in _GOOD and (behind or unknown):
        door = f'{door}; the follow refused or failed: {last.get("detail", "")} -- the full output: {LOG}'
        causes.append(f'its last attempt ({last.get("at", "?")}, to {str(last.get("to", ""))[:12] or "no tip"}) '
                      f'was {last.get("result", "?")}')  # fmt: skip
    found['wall'] = f'FOLLOW-LAG: {"; ".join(causes)}. Door: {door}' if causes else ''
    return found


def status_answer(config: OpsConfig, version: str, params: object, held: Iterable[Wave], now: float) -> str:
    """The ``status`` answer: the version line, every wave's state, the follow :func:`report` and its wall."""
    listed = [f'wave {w.id}: {w.state(now)}, {len(w.merges)} merge(s)' for w in held]
    follow = report(config, version, now=datetime.fromtimestamp(now, UTC))
    rows = [version_line(version, params), *(listed or ['no wave']), FOLLOW_LINE + json.dumps(follow, sort_keys=True)]
    return '\n'.join([*rows, *([follow['wall']] if follow['wall'] else [])])


def parse(said: str) -> dict[str, Any] | None:
    """The :func:`report` a ``status`` answer carries; None when the server predates it."""
    line = next((row for row in said.splitlines() if row.startswith(FOLLOW_LINE)), None)
    return None if line is None else json.loads(line.removeprefix(FOLLOW_LINE))


def rerun(config: OpsConfig, state: Path, *, now: float, run: Runner | None = None) -> str:
    """Start the declared follow unit at most once per :data:`RERUN_EVERY_S`; what was done (the module docstring)."""
    role = config.upgrade
    if role is None or not role.follow:
        msg = f'{config.path} declares no [ops.upgrade] follow: there is no follow to re-run (upgrades are consented)'
        raise ValueError(msg)
    run, stamp = run or run_argv, state / _STAMP
    try:
        last: Mapping[str, Any] = json.loads(stamp.read_text(encoding='utf-8'))
    except OSError, ValueError:
        last = {}
    since = now - float(last.get('at', 0.0))
    if 0 <= since < RERUN_EVERY_S:
        return (f'follow already started {since:.0f} s ago (once per {RERUN_EVERY_S:.0f} s): nothing started; '
                f'read its outcome with `python -m dev_lab.dev.forge breakglass status`')  # fmt: skip
    code, out = run(['systemctl', 'start', '--no-block', SERVICE])
    if code != 0:
        msg = f'systemctl start {SERVICE} failed (exit {code}): {out.strip()[-300:]}'
        raise ValueError(msg)
    state.mkdir(parents=True, exist_ok=True)
    stamp.write_text(json.dumps({'at': now}) + '\n', encoding='utf-8')
    return f'follow started: {SERVICE} toward {role.follow}; its outcome lands in the next status'

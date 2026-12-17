"""HOOKS ARE LIVE OR LOUD (``HOOKS-LIVE-OR-LOUD``): a session whose hooks do not run says so at its start.

Measured 2026-12-04: a session's hooks were dead -- ``disableAllHooks`` written by hand, the launcher quarantined by
antivirus -- and nobody noticed: task authority could not see the user's approval, and nothing refused the writes
the rules forbid. Files standing prove nothing; a hook RUNNING does. So each layer that can still speak, speaks:

* SessionStart (:func:`session_start`, inline) writes this session's HEARTBEAT (:func:`heartbeat`) first, then
  proves the deny engine refuses a planted :data:`CANARY` and reads the static causes (:func:`diagnose`). Its answer
  is the START BANNER -- ``[hooks] LIVE`` or ``[hooks] NOT LIVE`` naming each cause and its door -- to the user
  (``systemMessage``) and the agent (``additionalContext``).
* UserPromptSubmit (:func:`prompt`, a guard): no heartbeat means SessionStart never ran in this session. The FIRST
  prompt is blocked naming the causes, and a heartbeat is written so the next one passes: a session whose start
  cannot run is told once, never bricked. Causes named at the start stay in every prompt's context until fixed.
* A shell call's PreToolUse: the deny engine (node, no Python) finds no heartbeat and says so once -- the one hook
  that survives a quarantined launcher or a lost interpreter (``deny-commands.cjs``, ``hooksLiveNotice``).
* The launcher (``agent_launcher.cjs``), unable to start Python at SessionStart or UserPromptSubmit, answers in JSON
  the session shows rather than a stderr line nobody reads.
* NOTHING runs (``disableAllHooks``): the family section of AGENTS.md says a missing banner means dead hooks, and
  ``python -m dev_lab.dev.hookslive check`` names the cause and its door.

A MACHINE MAY DECLARE ITS HOOKS OFF (user ruling D500, 2026-12-04): its host file's ``[dev] hooks = "disabled"``
with ``[dev] hooks_ruling`` naming the ruling (PROPOSED vocabulary). That disable is REPORTED -- what is not enforced
there -- and never a failure or a block; a disable no ruling declares is a cause.

``python -m dev_lab.dev.hookslive session-start|prompt`` (hook rows; always exit 0, the answer is the JSON) and
``python -m dev_lab.dev.hookslive check [--repo PATH] [--session ID]`` (exit 1 when hooks should run but cannot).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import harness, native_session
from dev_lab.dev._hook_admit import ASSUME_WIRED
from dev_lab.dev.agent_wiring import (
    ENGINE_REL,
    LAUNCHER_REL,
    RULES_REL,
    SETTINGS_REL,
    WIRING,
    WireRefused,
    rows,
)
from dev_lab.dev.agenthooks import LIVE_RUN_ABSENT, METRICS_ROOT
from dev_lab.dev.gitdirs import checkout_of, common_dir
from dev_lab.dev.hooktransport import TRANSPORTS
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'CANARY',
    'DISABLED',
    'HEARTBEAT_DIR',
    'HOOKS_KEY',
    'RULE',
    'RULING_KEY',
    'Cause',
    'Guard',
    'State',
    'diagnose',
    'heartbeat',
    'main',
    'report',
]

RULE: Final = 'HOOKS-LIVE-OR-LOUD'
#: The directory, in the repository's COMMON git dir, holding one heartbeat per session (the engine reads it too).
HEARTBEAT_DIR: Final = 'dev-lab-hooks-live'
#: The heartbeats (and the engine's said-once marks) a repository keeps; older ones are pruned.
KEPT: Final = 64
#: The planted denial: a stash, which every family engine refuses (AGENT-GUARD, row GIT-STASH) by its pattern alone.
CANARY: Final = 'git stash'
#: The canary's bound: past it the start says the canary is unproven, never that the hooks are dead (a loaded box).
CANARY_BOUND_S: Final = 2.5
#: The host file's ``[dev]`` keys declaring a machine's hooks off, and the value that does (user ruling D500).
HOOKS_KEY: Final = 'hooks'
RULING_KEY: Final = 'hooks_ruling'
DISABLED: Final = 'disabled'
#: The harness key that turns every hook off, and where it may stand.
_DISABLE_KEY: Final = 'disableAllHooks'
_SETTINGS: Final = ('.claude/settings.json', '.claude/settings.local.json')
#: A hand disable's record (v1, 2026-12-02: the files it wrote ``disableAllHooks`` into).
_MARKERS: Final = '.claude/hooks-disabled-*.txt'
_STARTLESS: Final = 'SESSIONSTART-DID-NOT-RUN'


@dataclass(frozen=True)
class Cause:
    """One reason hooks that should run do not: its *name*, what was found (*said*), and its *door*."""

    name: str
    said: str
    door: str

    def line(self) -> str:
        """The cause as one line."""
        return f'{self.name}: {self.said} -- door: {self.door}'


@dataclass(frozen=True)
class State:
    """What a checkout's hooks are: the *causes* they do not run, the files disabling them, the markers, the ruling.

    *ruling* is the machine's declared disable (``''``: none declared).
    """

    causes: tuple[Cause, ...]
    disabled_by: tuple[Path, ...] = ()
    markers: tuple[Path, ...] = ()
    ruling: str = ''


#: The wiring reader: the causes *root*'s engine, rules and settings rows give (:func:`wiring_causes`).
type Guard = Callable[[Path], list[Cause]]


def _disables(path: Path) -> bool:
    try:
        return json.loads(path.read_text(encoding='utf-8')).get(_DISABLE_KEY) is True
    except OSError, ValueError, AttributeError:
        return False


def _install_door(root: Path) -> str:
    return f'{running_interpreter()} -m dev_lab.dev.agent_guard --install --repo {root.as_posix()}'


def _settings_rows(path: Path) -> set[tuple[str, str]] | None:
    """Every ``(event, command-or-url)`` hook row of the settings file at *path*; ``None`` when it cannot be read."""
    try:
        hooks: Any = json.loads(path.read_text(encoding='utf-8')).get('hooks') or {}
    except OSError, ValueError, AttributeError:
        return None
    found: set[tuple[str, str]] = set()
    for event, entries in cast('dict[str, Any]', hooks).items() if isinstance(hooks, dict) else ():
        for entry in cast('list[Any]', entries) if isinstance(entries, list) else ():
            inner: Any = cast('dict[str, Any]', entry).get('hooks') if isinstance(entry, dict) else None
            for hook in cast('list[Any]', inner) if isinstance(inner, list) else ():
                if isinstance(hook, dict):
                    said = cast('dict[str, Any]', hook)
                    found.add((event, str(said.get('url') or said.get('command', ''))))
    return found


def wiring_causes(root: Path) -> list[Cause]:
    """What keeps *root*'s hooks from running: an absent engine or rules, a rendered row the settings lack.

    Read from the files alone -- the agent guard's full report (staleness, provenance) imports far more than a hook
    may (HOOK-UNDER-FIVE-SECONDS), and a stale engine still RUNS: that is the guard's report, not this one's.
    """
    door = _install_door(root)
    out = [
        Cause('AGENT-GUARD-ABSENT', f'{rel} is absent, so no shell command is judged', door)
        for rel in (ENGINE_REL, RULES_REL)
        if not (root / rel).is_file()
    ]
    have = _settings_rows(root / SETTINGS_REL)
    if have is None:
        out.append(Cause('WIRING-ABSENT', f'{SETTINGS_REL} is absent or unreadable, so no hook is wired', door))
        return out
    try:
        wants = [rows(root, transport) for transport in TRANSPORTS]
    except (WireRefused, OSError, ValueError) as refused:
        return [*out, Cause('WIRING-REFUSED', f"the repo's declared hook rows are refused: {refused}", door)]
    # The checkout chose one transport (agent_guard --install --transport); it is live when either renders whole.
    gaps = [sorted({row.event for row in want if (row.event, row.url or row.command) not in have}) for want in wants]
    if missing := min(gaps, key=len):
        said = f'{SETTINGS_REL} lacks the rendered row of {", ".join(missing)}, so those hooks do not run as shipped'
        out.append(Cause('WIRING-STALE', said, door))
    return out


def diagnose(root: Path, *, dev: Mapping[str, Any], user_settings: Path | None, guard: Guard = wiring_causes) -> State:
    """The static state of *root*'s hooks on a machine whose effective ``[dev]`` is *dev*.

    *user_settings* is the user's own harness settings file (``None``: not read); *guard* reads the wiring.
    """
    files = [root / rel for rel in _SETTINGS] + ([user_settings] if user_settings else [])
    disabled_by = tuple(path for path in files if _disables(path))
    markers = tuple(sorted(root.glob(_MARKERS)))
    declared = dev.get(HOOKS_KEY) == DISABLED
    ruling = str(dev.get(RULING_KEY) or '') if declared else ''
    causes: list[Cause] = []
    if declared and not ruling:
        door = f'name the ruling in the host file: [dev] {RULING_KEY} = "<ruling id>"'
        causes.append(Cause('HOOKS-DISABLED', f'this machine declares [dev] {HOOKS_KEY} = "{DISABLED}" alone', door))
    elif disabled_by and not ruling:
        said = f'{_DISABLE_KEY} is true in {", ".join(str(path) for path in disabled_by)}'
        if markers:
            said += f' (recorded by {", ".join(marker.name for marker in markers)})'
        door = (
            f"with the user's OK, remove the {_DISABLE_KEY} key (and the marker, if any); or, if this machine's "
            f'hooks are off by a ruling, declare it in its host file: [dev] {HOOKS_KEY} = "{DISABLED}", '
            f'{RULING_KEY} = "<ruling id>"'
        )
        causes.append(Cause('HOOKS-DISABLED', said, door))
    if not (root / LAUNCHER_REL).is_file():
        door = f'git -C {root.as_posix()} restore -- {LAUNCHER_REL} (likely antivirus quarantine: ask IT to exclude it)'
        causes.append(Cause('LAUNCHER-ABSENT', f'{LAUNCHER_REL} is absent, so no Python hook can start', door))
    causes += guard(root)
    return State(tuple(causes), disabled_by, markers, ruling)


def _not_enforced() -> str:
    guards = sorted({wire.module.rsplit('.', 1)[-1] for wire in WIRING if wire.may_block})
    return f'the deny engine ({RULES_REL}) and the hook guards {", ".join(guards)}'


def report(state: State) -> str:
    """*state* as the text a session reads: the declared disable, the causes, or ``[hooks] LIVE``."""
    if state.ruling:
        where = f'host file [dev] {HOOKS_KEY} = "{DISABLED}", ruling {state.ruling}'
        records = f'; recorded by {", ".join(marker.name for marker in state.markers)}' if state.markers else ''
        said = (
            f'[hooks] DISABLED on this machine by declaration ({where}{records}); not enforced here: {_not_enforced()}'
        )
        return '\n'.join([said, *(cause.line() for cause in state.causes)])
    if state.causes:
        return '\n'.join([f'[hooks] NOT LIVE ({RULE}):', *(f'- {cause.line()}' for cause in state.causes)])
    return '[hooks] LIVE'


def heartbeat(root: Path, session: str) -> Path | None:
    """The heartbeat file of *session* in *root*'s repository; ``None`` outside a checkout or for no session id."""
    common = common_dir(root)
    if common is None or not native_session.valid(session):
        return None
    return common / HEARTBEAT_DIR / f'{session}.json'


def _read(path: Path | None) -> dict[str, Any] | None:
    """The heartbeat at *path*; ``None`` when there is none, ``{}`` when it is torn (a start that ran)."""
    if path is None:
        return None
    try:
        held: object = json.loads(path.read_text(encoding='utf-8'))
    except OSError:
        return None
    except ValueError:
        return {}
    return cast('dict[str, Any]', held) if isinstance(held, dict) else {}


def _beat(path: Path | None, event: str, causes: Sequence[Cause]) -> None:
    """Write *path*'s heartbeat, then keep the newest :data:`KEPT` entries; a failed write costs one repeat."""
    if path is None:
        return
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {'event': event, 'ts': time.time(), 'causes': [cause.line() for cause in causes]}
        path.write_text(json.dumps(record), encoding='utf-8')
        entries = sorted(path.parent.iterdir(), key=lambda entry: entry.stat().st_mtime)
        for old in entries[:-KEPT]:
            old.unlink(missing_ok=True)


def _canary(root: Path) -> str:
    """``''`` when *root*'s installed engine and rules refuse :data:`CANARY`; else why not, or ``unproven: ...``.

    The engine runs on the box's ``node`` -- the one the rendered row calls -- with the probe keys a guard suite
    sends (:func:`dev_lab.dev.agenthooks.run_engine`): no live-run census, every tree taken as wired, nothing logged.
    """
    node = shutil.which('node')
    if node is None:
        return 'no `node` on PATH, so the rendered engine row cannot run'
    payload = {'tool_name': 'Bash', 'tool_input': {'command': CANARY}, 'cwd': str(root)}
    payload |= {LIVE_RUN_ABSENT: True, ASSUME_WIRED: True, METRICS_ROOT: ''}
    try:
        done = _door.run(
            [node, str(root / ENGINE_REL), str(root / RULES_REL)], input=json.dumps(payload), capture_output=True,
            text=True, encoding='utf-8', errors='replace', check=False, timeout=CANARY_BOUND_S,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return f'unproven: the deny engine took over {CANARY_BOUND_S:g} s to judge `{CANARY}` (a loaded box)'
    except OSError as failed:
        return f'the deny engine could not run: {failed}'
    if '"permissionDecision":"deny"' in done.stdout.replace(' ', ''):
        return ''
    return f'the deny engine let the planted `{CANARY}` through (exit {done.returncode})'


def _machine_dev() -> Mapping[str, Any]:
    from dev_lab.dev.devdeclared import this_machine  # noqa: PLC0415 -- the machine file, only when diagnosing

    try:
        return this_machine()
    except Exception:  # noqa: BLE001 -- an unreadable machine declaration declares no disable
        return {}


def _user_settings() -> Path:
    config = harness.context().claude_config_dir
    return (Path(config) if config else Path.home() / '.claude') / 'settings.json'


def _diagnosed(root: Path) -> State:
    return diagnose(root, dev=_machine_dev(), user_settings=_user_settings())


def _root(payload: Mapping[str, Any]) -> Path:
    """The checkout whose settings run this hook: ``$CLAUDE_PROJECT_DIR``, else the payload's ``cwd``."""
    return Path(harness.context().project_dir or str(payload.get('cwd') or Path.cwd()))


def _said(event: str, text: str) -> dict[str, Any]:
    return {'systemMessage': text, 'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}


def session_start(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The SessionStart answer: the heartbeat written first, then the banner."""
    root, session = _root(payload), str(payload.get('session_id') or '')
    beat = heartbeat(root, session)
    _beat(beat, 'SessionStart', ())  # before anything slow: a prompt racing a slow start still finds it
    state = _diagnosed(root)
    canary = _canary(root)
    if canary and not canary.startswith('unproven'):
        missed = Cause('DENY-CANARY', canary, _install_door(root))
        state = State((*state.causes, missed), state.disabled_by, state.markers, state.ruling)
    _beat(beat, 'SessionStart', state.causes)
    text = report(state)
    if text == '[hooks] LIVE':
        proof = f'the deny canary is {canary}' if canary else f'the deny engine refused its canary `{CANARY}`'
        text = f'[hooks] LIVE -- SessionStart ran in session {session[:8]}; {proof}; the hook guards run here ({RULE})'
        if state.markers:
            text += f'; a stale hooks-disabled marker stands: {", ".join(m.name for m in state.markers)}'
    return _said('SessionStart', text)


def prompt(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The UserPromptSubmit answer: block the first prompt of a session SessionStart never reached, else say causes."""
    root, session = _root(payload), str(payload.get('session_id') or '')
    beat = heartbeat(root, session)
    held = _read(beat)
    if beat is None or (held is not None and not held.get('causes')):
        return {}  # no checkout or no session id to hold a heartbeat; or a clean one
    state = _diagnosed(root)
    _beat(beat, 'UserPromptSubmit', state.causes)
    if held is not None and not state.causes:
        return _said(
            'UserPromptSubmit', f"[hooks] LIVE now: the causes named at this session's start are fixed ({RULE})"
        )
    if held is not None or state.ruling:
        return _said('UserPromptSubmit', report(state))
    startless = Cause(
        _STARTLESS,
        f'no SessionStart heartbeat for session {session[:8]}: its start hooks (this banner, the reclaim, the '
        'notices) did not run -- the session began before this check, its SessionStart row is missing, or that '
        'hook failed',
        'start a new session (or /clear) so SessionStart runs; `claude --debug` shows a failing hook',
    )
    lines = [f'[hooks] NOT LIVE ({RULE}):', *(f'- {cause.line()}' for cause in (startless, *state.causes))]
    lines.append('This prompt is blocked ONCE so this is seen; send it again to continue.')
    return {'decision': 'block', 'reason': '\n'.join(lines)}


def _this_session() -> str:
    try:
        return native_session.session_of()
    except ValueError:
        return ''


def _check(root: Path, session: str) -> int:
    state = _diagnosed(root)
    emit(report(state))
    if state.ruling:
        return 0
    if session and not state.causes and (beat := heartbeat(root, session)) is not None and not beat.is_file():
        emit(f'- {_STARTLESS}: session {session[:8]} has no SessionStart heartbeat in {beat.parent} -- door: start '
             'a new session (or /clear); `claude --debug` shows a failing hook')  # fmt: skip
        return 1
    return 1 if state.causes else 0


def main(argv: list[str] | None = None) -> int:
    """CLI: ``session-start`` and ``prompt`` answer a hook (always exit 0); ``check`` exits 1 on a cause."""
    parser = argparse.ArgumentParser(description='Are this checkout`s agent hooks live?')
    parser.add_argument('verb', choices=('session-start', 'prompt', 'check'))
    parser.add_argument('--repo', type=Path, default=None)
    parser.add_argument('--session', default=None, help='the session to check (default: this harness session)')
    args = parser.parse_args(argv)
    if args.verb == 'check':
        root = (args.repo or checkout_of(Path.cwd()) or Path.cwd()).resolve()
        return _check(root, _this_session() if args.session is None else args.session)
    try:
        read: object = json.loads(sys.stdin.read() or '{}')
    except ValueError:
        read = {}
    payload = cast('dict[str, Any]', read) if isinstance(read, dict) else {}
    said = session_start(payload) if args.verb == 'session-start' else prompt(payload)
    if said:
        emit(json.dumps(said))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


__provenance__ = ('original',)

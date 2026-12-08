"""The hook WIRING, as data: the engine's paths and command, and the ONE table of handlers per event.

:mod:`dev_lab.dev.agent_guard` renders :func:`rows` into settings; :mod:`dev_lab.dev.hookdispatch` reads
:func:`wiring` at run time. Both read the same installed table, so a settings row never names a handler the
interpreter running it lacks.

A REPO ADDS ITS OWN HANDLERS AS DATA (:func:`declared`): ``[[tool.dev_lab.agent_hooks]]`` rows in its
``pyproject.toml``, one :class:`Wire` each (``events``, ``module``, ``args``, ``tools``, ``may_block``, ``once``,
``timeout``, ``detached``). They join the family's rows in the event's one dispatcher -- no settings row, no second
process -- so the wiring has two sources and no third: :data:`WIRING` and the repo's declaration. A declared module
must import from the repo's venv with the repo's root on the path, and a row may not repeat a family row or another
declared one (a row's :attr:`Wire.name` is its identity); either is refused by name (:class:`WireRefused`).

EVERY ROW FITS FIVE SECONDS (``HOOK-UNDER-FIVE-SECONDS``, user ruling D24): each rendered row carries
:data:`HOOK_TIMEOUT_S`, the dispatcher keeps :data:`DISPATCH_BUDGET_S` of it, and a row that can take longer is
``detached`` -- run to completion in the background (:mod:`dev_lab.dev.hookhandoff`), never cut or skipped.
"""

from __future__ import annotations

import contextlib
import importlib.util
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev._guard_repair import REPAIR_SEQUENCE, repair_check
from dev_lab.dev.family import declared_table

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

__all__ = [
    'BACKGROUND_BOUND_S',
    'CATALOG_REL',
    'DECLARED_TABLE',
    'DENY_FRONT',
    'DISPATCH_BUDGET_S',
    'DISPATCH_MODULE',
    'ENGINE_REL',
    'GATE_REL',
    'GUARD_BUDGET_S',
    'HOOK_COMMAND',
    'HOOK_TIMEOUT_S',
    'HOOK_TRANSPORT',
    'HOST_PORT',
    'HOST_START',
    'HOST_WIRE',
    'KIT_INSTALLED',
    'LAUNCHER_REL',
    'REINSTALL_COMMAND',
    'RESOLVER_REL',
    'RULES_REL',
    'SERVICE_HOST',
    'SERVICE_PORT',
    'SERVICE_START',
    'SERVICE_TOKEN_ENV',
    'SERVICE_WIRE',
    'SETTINGS_REL',
    'SHELL_TOOLS',
    'TRANSPORTS',
    'WIRING',
    'WRITE_TOOLS',
    'Row',
    'Wire',
    'WireRefused',
    'declared',
    'dispatch_command',
    'events',
    'hook_command',
    'host_url',
    'import_root',
    'rows',
    'service_url',
    'wiring',
]


#: Repo-relative locations. RELATIVE on purpose: ``.claude/settings.json`` is committed and read on
#: other boxes, so an absolute ``site-packages`` path in the hook command would be true on exactly
#: one machine. These are the spellings consumer-a already uses, so the one repo that was
#: guarded before this module existed verifies as installed rather than as a variant.
ENGINE_REL: Final = '.claude/hooks/deny-commands.cjs'
RULES_REL: Final = '.claude/hooks/deny-rules.json'
SETTINGS_REL: Final = '.claude/settings.json'

#: THE ONE DOOR a hook reaches this checkout's interpreter through: a node launcher that resolves the venv
#: per platform (and the main checkout's from a linked worktree). A hook spelling ``.venv`` inline drifts
#: from it -- a downstream repo pins that (``test_no_hook_spells_its_own_interpreter``). A repo's own launcher at
#: this path is kept: the install writes it only where none is.
LAUNCHER_REL: Final = '.claude/hooks/py.cjs'
#: The environment resolver the launcher and the engine require, installed beside each (dev-lab #641).
RESOLVER_REL: Final = '.claude/hooks/venv_resolver.cjs'
#: The native session catalog installed beside the launcher.
CATALOG_REL: Final = '.claude/hooks/native_session.json'
#: EVERY file the kit (agent_guard) installs into a consumer: their names are a KIT fact, so a consumer's layout check
#: admits them by this set rather than by its own frozen layout.toml row -- a kit rename never reds a consumer.
KIT_INSTALLED: Final = frozenset({ENGINE_REL, LAUNCHER_REL, RESOLVER_REL, CATALOG_REL})

#: The hook command line, DERIVED from the two paths above rather than spelled twice -- the lesson
#: :data:`dev_lab.dev._hook_shim.INSTALL_COMMAND` records: a restatement of a path is a place
#: for the real one to move away from. ANCHORED ON ``$CLAUDE_PROJECT_DIR`` (2026-10-20): the tool runs
#: a hook in the SESSION's cwd, and a cwd-relative engine path from a cwd holding no
#: ``.claude/hooks/`` exits 1 on MODULE_NOT_FOUND -- a NON-BLOCKING hook error, so every command ran
#: unjudged. The variable is the tool's own, so the committed line stays true on every box.
#: AND IT FAILS CLOSED (2026-10-21): a missing engine, a missing ``node`` or an engine that crashed exits
#: nonzero-but-not-2, which the tool reads as a NON-BLOCKING error -- the same fail-open by another door.
#: So the line is a POSIX wrapper: any engine exit but 0 exits 2 (blocking) naming why.
#: ONE POLICY FOR A BROKEN GUARD (dev-lab #639, #1193, #1195): no engine, no rules, a pre-rename ``.js`` engine or an
#: engine that crashed are the same broken guard -- the kit's repair invocations
#: (:func:`dev_lab.dev._guard_repair.repair_check`) pass, everything else is refused naming the repair sequence. A
#: guard that refuses its own repair has no door. A LIVE engine judges every command, repairs included.
REINSTALL_COMMAND: Final = f'node "$CLAUDE_PROJECT_DIR/{LAUNCHER_REL}" -m dev_lab.dev.agent_guard --install'

#: THE DENY FRONT, ONE DECLARED SWITCH (docs-src/dev/native-speed.md, stage 1): ``'node'`` runs the engine for every
#: shell call; ``'gate'`` runs ``devlab-gate`` (``rust/crates/dev/gate``), which answers a call no row fires on natively
#: and hands a call some row fires on to the same engine for its verdict. The engine stays the default until the gate
#: is proven on every box; flipping this and re-running ``agent_guard --install`` is the whole change -- never both
#: fronts at once, and an absent gate is the broken guard below (refused, loudly), never a silent fall back to node.
DENY_FRONT: Final = 'node'
#: Where ``dep`` places the gate binary (``.exe`` on Windows): one stable path in the checkout's environment.
GATE_REL: Final = '.venv/bin/devlab-gate'


def hook_command(front: str) -> str:
    """The PreToolUse shell row for deny front *front* (``'node'`` or ``'gate'``): any exit but 0 fails closed."""
    if front == 'gate':
        run = (
            f'g="$CLAUDE_PROJECT_DIR/{GATE_REL}"; [ -f "$g" ] || g="$g.exe"; r="$CLAUDE_PROJECT_DIR/{RULES_REL}"; '
            'i=$(cat); if [ -f "$g" ] && [ -f "$r" ]; then printf %s "$i" | "$g" pre-tool-use "$r"; x=$?; '
            '[ $x = 0 ] && exit 0; w="the gate exited $x"; else w="no gate at $g or no rules at $r"; fi; '
        )
    elif front == 'node':
        run = (
            f'e="$CLAUDE_PROJECT_DIR/{ENGINE_REL}"; r="$CLAUDE_PROJECT_DIR/{RULES_REL}"; i=$(cat); '
            'if [ -f "$e" ] && [ -f "$r" ]; then printf %s "$i" | node "$e" "$r"; x=$?; [ $x = 0 ] && exit 0; '
            'w="the engine exited $x"; else w="no engine at $e or no rules at $r"; '
            '[ -f "${e%.cjs}.js" ] && w="$w (a stale .js engine predates the .cjs rename)"; fi; '
        )
    else:
        msg = f"deny front {front!r} is neither 'node' nor 'gate' (agent_wiring.DENY_FRONT)"
        raise ValueError(msg)
    return (
        run + f'printf %s "$i" | {repair_check()} && exit 0; '
        'echo "agent-guard: $w -- refused (fail closed); repair: '
        + REPAIR_SEQUENCE.replace('"', '\\"')
        + '" >&2; exit 2'
    )


HOOK_COMMAND: Final = hook_command(DENY_FRONT)

#: THE HOOK TRANSPORT, ONE DECLARED SWITCH (PROPOSED; docs-src/dev/native-speed.md, stage 3). ``'command'`` renders
#: today's rows: a process per hook call (node for the engine, the launcher and Python for the dispatcher), which an
#: on-access scanner prices at 1-3 s a call. ``'http'`` renders every event but :data:`SELF_HEAL_EVENT` as an HTTP
#: hook to the resident per-user service (:mod:`dev_lab.dev.hookserve`), which holds the engine and the dispatcher
#: loaded and answers with the same rules and the same rows -- no process per call. The session start stays a
#: command: it starts the service (:data:`SERVICE_WIRE`), once per session. This is the COMMITTED DEFAULT; a checkout
#: chooses its own with ``agent_guard --install --transport http|command``, which rewrites the tracked settings'
#: rows for that checkout, so exactly one set of rows exists (settings.local.json never carries a hook row: the
#: tool merges both files' rows, and every hook would run twice).
#: FAIL CLOSED WHERE A GUARD STANDS: an unreachable service is a NON-BLOCKING error to the tool, so every PreToolUse
#: row carries ``onFailure: block`` (Claude Code 2.1.295+): the call is refused and the tool's error names the URL,
#: whose query names the door (:data:`SERVICE_START`). The other events fail open as their command rows do today;
#: the tool ignores ``onFailure`` on Stop and SubagentStop.
HOOK_TRANSPORT: Final[str] = 'command'
#: Every transport a checkout may choose (``agent_guard --install --transport``). ``'host'`` (PROPOSED,
#: docs-src/dev/devlab-host.md stage 1, opt-in) posts the PreToolUse shell row to ``devlab-host``
#: (:data:`HOST_PORT`), which answers a call no row fires on in-process and hands a fired one to the resident engine;
#: every other row stays the command row, and a session start starts the host (:data:`HOST_WIRE`).
TRANSPORTS: Final = ('command', 'http', 'host')
#: Loopback only. ONE DECLARED PORT: the committed settings carry the URL and the tool interpolates no variable into
#: it, so a random port could not reach the rows; a second user's service on the box is told apart by the token.
SERVICE_HOST: Final = '127.0.0.1'
SERVICE_PORT: Final = 47613
#: The per-user secret every HTTP row sends (``Authorization: Bearer``), interpolated by the tool from this variable,
#: which the install writes into the checkout's untracked ``.claude/settings.local.json`` ``env``.
SERVICE_TOKEN_ENV: Final = 'DEV_LAB_HOOK_TOKEN'  # noqa: S105 -- the variable's NAME; the secret is per user
#: The door that starts the service by hand; the session-start row runs the same verb.
SERVICE_START: Final = f'node "$CLAUDE_PROJECT_DIR/{LAUNCHER_REL}" -m dev_lab.dev.hookserve start'


#: The per-user host's own loopback port (``devlab-host``, :mod:`dev_lab.dev.devlabhost`), beside the service's.
HOST_PORT: Final = 47614
#: The door that starts the host by hand; a refused PreToolUse names it through :func:`host_url`.
HOST_START: Final = f'node "$CLAUDE_PROJECT_DIR/{LAUNCHER_REL}" -m dev_lab.dev.devlabhost start'


def host_url(event: str) -> str:
    """The URL *event*'s row posts to under the host transport; its tail reads as the door (:data:`HOST_START`)."""
    return f'http://{SERVICE_HOST}:{HOST_PORT}/hook/{event}/if-down/run/dev_lab.dev.devlabhost/start'


def service_url(event: str) -> str:
    """The URL *event*'s HTTP row posts to; its tail reads as the door, so the tool's failure line teaches it."""
    return f'http://{SERVICE_HOST}:{SERVICE_PORT}/hook/{event}/if-down/run/dev_lab.dev.hookserve/start'


#: The tools that issue a command line. A rule about a COMMAND can only be enforced where a command
#: is issued, and BOTH shell tools issue one: until 2026-10-08 the matcher named Bash alone, and every
#: denied shape ran unjudged through the PowerShell tool.
SHELL_TOOLS: Final = ('Bash', 'PowerShell')

#: The tools that write a file by path: the :mod:`dev_lab.dev.codeplace` write hook judges each one's target.
WRITE_TOOLS: Final = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')

#: THE ONE DISPATCHER (:mod:`dev_lab.dev.hookdispatch`, dev-lab #640): settings carry one row per event naming only
#: the event; the dispatcher reads :data:`WIRING` from the INSTALLED package and runs every handler in one
#: interpreter. A handler added to WIRING never reaches a machine whose venv lacks it -- the rows and the code come
#: from the same install -- and a venv predating the dispatcher itself is the launcher's named stale-venv line.
DISPATCH_MODULE: Final = 'dev_lab.dev.hookdispatch'


#: The event whose row restores a quarantined launcher from the git index before it runs.
SELF_HEAL_EVENT: Final = 'SessionStart'


def dispatch_command(event: str) -> str:
    """The settings command for *event*: the launcher, the dispatcher, the event -- nothing a release can move.

    LAUNCHER-QUARANTINED (2026-12-03): on-access antivirus deletes the tracked launcher, and node's bare
    ``Cannot find module`` named neither cause nor door. The row checks the launcher in the shell first: absent, it
    names the cause and the door and passes (exit 0); at :data:`SELF_HEAL_EVENT` it first restores the launcher
    from the git index and says so.
    """
    name = Path(LAUNCHER_REL).name
    heal = (
        f'git -C "$CLAUDE_PROJECT_DIR" restore -- {LAUNCHER_REL} 2>/dev/null && [ -f "$l" ] && '
        f'echo "[hook] restored {name} (likely antivirus quarantine)" >&2; '
        if event == SELF_HEAL_EVENT
        else ''
    )
    absent = (
        f'echo "[hook] LAUNCHER-QUARANTINED: {name} absent (likely antivirus quarantine), so {event} hooks did not '
        f'run -- door: git restore {LAUNCHER_REL}; ask IT for a Sophos exclusion" >&2; exit 0'
    )
    return (
        f'l="$CLAUDE_PROJECT_DIR/{LAUNCHER_REL}"; [ -f "$l" ] || {{ {heal}[ -f "$l" ] || {{ {absent}; }}; }}; '
        f'node "$l" -m {DISPATCH_MODULE} {event}'
    )


class WireRefused(ValueError):
    """A wire the dispatcher will not run, named with its cause and, for a repo-declared one, the table to fix."""


#: THE CEILING (user ruling D24, 2026-11-17: every hook under five seconds, strictly; a slow hook let a 30-second TOTP
#: code expire). Every row the renderer writes carries it as its ``timeout``, the engine row included. The harness
#: reads a hook it kills at the ceiling as a NON-BLOCKING error, so a guard killed here lets the call through: the
#: ceiling is a backstop, never the mechanism -- the budgets below are.
HOOK_TIMEOUT_S: Final = 5
#: The dispatcher's share of an event: every hook source on the event (user-level, plugins) shares the ceiling, so a
#: row that is not a guard starts and finishes within this many seconds of the dispatcher's start, or it is handed
#: to the background (:mod:`dev_lab.dev.hookhandoff`) to run to completion -- never cut, never skipped.
DISPATCH_BUDGET_S: Final = 1.0
#: A guard (``may_block``) cannot be handed off for its answer -- it is needed now -- so it keeps running to this
#: bound; past it the call goes through and the guard's work moves to the background. Both budgets count from the
#: dispatcher's ``main``: the launcher, the interpreter's start and the imports before it (measured 2026-11-17 up to
#: 1.4 s cold) live in the margin left under the ceiling.
GUARD_BUDGET_S: Final = 3.5
#: A background run's bound when its row names none.
BACKGROUND_BOUND_S: Final = 600


def _budget_refusal(name: str, why: str) -> WireRefused:
    return WireRefused(
        f'HOOK-UNDER-FIVE-SECONDS: {name} {why}\n'
        'make the row fast, or declare it detached = true: it then runs to completion in the background\n'
        'details: docs-src/dev/refusals.md#hook-under-five-seconds (dev-lab)'
    )


@dataclass(frozen=True, slots=True)
class Wire:
    """One handler the dispatcher runs -- ``python -m <module> <argv>``, in-process -- on each of *events*.

    ``tools``: the tools whose calls a tool event's handler sees (empty: every call). ``may_block``: only such a
    row's refusal (exit 2, ``decision: block``, ``permissionDecision: deny``) is answered; another row's is a wiring
    fault, demoted to one stderr line. ``once``: at most once per session. ``detached``: never run inline -- handed
    to the background runner, its answer deferred to the session's next context event; a guard cannot be detached.
    ``timeout`` (seconds): the row's bound; an inline row's may not pass its budget (:data:`DISPATCH_BUDGET_S`, a
    guard's :data:`GUARD_BUDGET_S`), a detached row's bounds its background run (default :data:`BACKGROUND_BOUND_S`).

    Raises:
        WireRefused: a detached guard, or an inline bound past the row's budget (``HOOK-UNDER-FIVE-SECONDS``).

    """

    events: tuple[str, ...]
    module: str
    argv: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    may_block: bool = False
    once: bool = False
    timeout: float | None = None
    detached: bool = False

    def __post_init__(self) -> None:
        """Refuse what no budget can hold."""
        if self.detached and self.may_block:
            raise _budget_refusal(self.name, 'is a guard and detached: a refusal from the background answers nothing')
        if not self.detached and self.timeout is not None and self.timeout > self.budget:
            why = f'is bounded at {self.timeout:g} s inline, past its {self.budget:g} s budget'
            raise _budget_refusal(self.name, why)

    @property
    def name(self) -> str:
        """The row as one readable id: ``<module> <argv>``."""
        return ' '.join((self.module, *self.argv))

    @property
    def budget(self) -> float:
        """Seconds after the dispatcher's start by which this row, inline, has finished or is handed off."""
        return GUARD_BUDGET_S if self.may_block else DISPATCH_BUDGET_S

    @property
    def inline_bound(self) -> float:
        """The most this row may run inline: its own bound, else its budget."""
        return self.budget if self.timeout is None else self.timeout

    @property
    def background_bound(self) -> float:
        """The most a background run of this row may take."""
        return self.timeout if self.detached and self.timeout is not None else BACKGROUND_BOUND_S


_STOPS: Final = ('Stop', 'SubagentStop')

#: The service's start at session start, under the http transport only: its OWN command row (:func:`rows`), not a
#: handler of the dispatcher, so the transport is a fact of the checkout's settings alone and never of the package.
SERVICE_WIRE: Final = f'node "$CLAUDE_PROJECT_DIR/{LAUNCHER_REL}" -m dev_lab.dev.hookserve session-start'
#: The host's start at session start, under the host transport only (its own command row, as :data:`SERVICE_WIRE`).
HOST_WIRE: Final = HOST_START

#: THE WIRING, ONE TABLE, AND EACH CHECK HAS ONE TRIGGER. Before every shell call: no handler -- a check judging a
#: command is an engine deny row, so a shell call starts one interpreter (the journal door asks Python only on a
#: match, ``_deny_journal_row``); before every write: the codeplace write hook (a report under output/, a write-prone
#: root, a consent file refused; a misplaced code file hinted) and the scratch owner claim. After every shell call,
#: succeeded or failed: the wall ledger's foreign-denial reader (WALLS-ARE-RECORDED) and the scratch owner claim of
#: an entry the command names (one claim verb, its argv saying which payload field names the entry). Each prompt:
#: the host-pressure reminder (D54) and the PR inbox -- the ONE machine forge hearer (TASK-HEARS-ITS-FORGE-EVENTS) --
#: and, INLINE, the user's task grant: a prompt that IS ``/task open|close <slug>`` or ``approve <code>`` is recorded
#: before the agent can spend it (:mod:`taskauthority`).
#: Every stop, the main session's and each subagent's: the hand-back check and the wall ledger's stop; the main
#: session's adds the stray census, the scratch census (this session's entries inline; the integrator's report of
#: the entries no live session owns detached: proving the role imports the consent client), the unfilled install
#: home, the task-branch push reminder (ONE-BRANCH-ONE-OWNER: never a block) and the shell reaper -- Stop is the
#: one event that recurs inside a session, so it is the reaper's clock, and a session's first stop sweeps what an ended
#: one left (measured 2026-11-16: 37 sweeps and both over-bound stops of the day fell in an 11-hour window with no
#: session start). Session start: the ONE reclaim, the machine-file notice (once: drift cannot change within a turn),
#: the venv follower, the forge-token notice, the classifier render, the PR watcher, the hard rules for a harness
#: that does not load them itself (inline: they must be in the first context) and the retired-rem notice
#: (REM-RETIRED: a repo's leftovers, a machine's install). One row per event is the machine's own
#: (:mod:`dev_lab.dev.machinehooks`): its checks run from the machine's dev-lab environment, not this checkout's kit.
#: HOOKS-LIVE-OR-LOUD (:mod:`dev_lab.dev.hookslive`): the session start writes its heartbeat and its banner, and the
#: prompt guard blocks once the first prompt of a session whose start never ran -- both inline guards: the banner must
#: be in the first context, and a heartbeat written later would race the prompt that reads it.
#: INLINE ONLY A GUARD OR A CHEAP READ (HOOK-UNDER-FIVE-SECONDS, D24; measured 2026-11-17: the prompt's two readers
#: imported 0.5-0.8 s, the session start's rows took 10-20 s, the shell reaper 1-3 s). Every row reaching the
#: network, git beyond one listing, a bootstrap, a process census, a render or a heavy import chain is ``detached``:
#: it runs to completion in the background and its notice reaches the session at its next context event. The
#: scratch claims stay inline: an owner recorded later can lose the race to another session's.
WIRING: Final = (
    Wire(('PreToolUse',), 'dev_lab.dev.codeplace', tools=WRITE_TOOLS, may_block=True),
    Wire(('PreToolUse',), 'dev_lab.dev.docrules', tools=WRITE_TOOLS),
    Wire(('PreToolUse',), 'dev_lab.dev.allocation', tools=WRITE_TOOLS),  # CONFIG-IS-ACCESS-TASK-IS-ALLOCATION
    Wire(('PreToolUse',), 'dev_lab.dev.scratch', ('claim', 'write'), tools=WRITE_TOOLS),
    Wire(('PostToolUse', 'PostToolUseFailure'), 'dev_lab.dev.walls', ('post-tool',), tools=SHELL_TOOLS),
    Wire(('PostToolUse', 'PostToolUseFailure'), 'dev_lab.dev.scratch', ('claim', 'shell'), tools=SHELL_TOOLS),
    Wire(('UserPromptSubmit',), 'dev_lab.dev.hookslive', ('prompt',), may_block=True),
    Wire(('UserPromptSubmit',), 'dev_lab.dev.taskauthority', ('hook',)),
    Wire(('UserPromptSubmit',), 'dev_lab.dev.hostalarm', ('hook',), detached=True),
    Wire(('UserPromptSubmit',), 'dev_lab.dev.forgefeed', ('inbox',), detached=True),
    Wire(('Stop',), 'dev_lab.dev.strays', ('hook',), may_block=True),
    Wire(_STOPS, 'dev_lab.dev.handback', may_block=True),
    Wire(('Stop',), 'dev_lab.dev.scratch', ('stop',), may_block=True),
    Wire(('Stop',), 'dev_lab.dev.scratchorphans', detached=True),
    Wire(('Stop',), 'dev_lab.dev.sessionwake', ('stop',), may_block=True),
    Wire(('Stop',), 'dev_lab.dev.taskbacklog', ('stop',), may_block=True),
    Wire(_STOPS, 'dev_lab.dev.walls', ('stop',), may_block=True),
    Wire(('Stop',), 'dev_lab.dev.shellreaper', ('--hook',), detached=True),
    Wire(('Stop',), 'dev_lab.dev.reap', ('--apply',), detached=True),  # D496: past-bound leaks stop at every stop
    Wire(('Stop',), 'dev_lab.dev.taskremind', ('stop',), detached=True),
    Wire(('Stop',), 'dev_lab.dev.machinehooks', ('Stop',), detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.hookslive', ('session-start',), may_block=True),
    Wire(('SessionStart',), 'dev_lab.dev.reap', ('--apply',), detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.reclaimrun', ('--session-start',), once=True, detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.devhost', ('session-start',), once=True, detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.venvfollow', ('--session-start',), detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.forgeauthnotice', ('--session-start',), once=True, detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.automode', ('session-start',), detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.forgefeed', ('session-start',), detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.remretired', ('session-start',), once=True, detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.taskmodules', ('session-start',), once=True, detached=True),
    Wire(('SessionStart',), 'dev_lab.dev.machinehooks', ('SessionStart',), once=True, detached=True),
)


@dataclass(frozen=True, slots=True)
class Row:
    """One rendered settings row: its event, its matcher (``None``: every call), its command and its timeout.

    An HTTP row (:data:`HOOK_TRANSPORT`) has a *url* instead of a command, and *blocks* when a failed call must refuse.
    """

    event: str
    matcher: str | None
    command: str
    timeout: int
    url: str = ''
    blocks: bool = False

    def hook(self) -> dict[str, Any]:
        """The settings ``hooks`` entry this row renders."""
        if not self.url:
            return {'type': 'command', 'command': self.command, 'timeout': self.timeout}
        return {
            'type': 'http',
            'url': self.url,
            'timeout': self.timeout,
            'headers': {'Authorization': f'Bearer ${{{SERVICE_TOKEN_ENV}}}'},
            'allowedEnvVars': [SERVICE_TOKEN_ENV],
            **({'onFailure': 'block'} if self.blocks else {}),
        }


#: The ``pyproject.toml`` table a repo declares its own handlers in: ``[[tool.dev_lab.agent_hooks]]``.
DECLARED_TABLE: Final = 'agent_hooks'
_KEYS: Final = frozenset({'events', 'module', 'args', 'tools', 'may_block', 'once', 'timeout', 'detached'})


@contextlib.contextmanager
def import_root(root: Path) -> Iterator[None]:
    """*root* first on the import path for the block: where a repo-declared module is looked up and imported."""
    entry = str(root)
    sys.path.insert(0, entry)
    try:
        yield
    finally:
        with contextlib.suppress(ValueError):
            sys.path.remove(entry)


def _strings(raw: Mapping[str, Any], key: str, where: str, *, required: bool = False) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        msg = f'{where}: {key} must be a list of non-empty strings, not {value!r}'
        raise WireRefused(msg)
    if required and not value:
        msg = f'{where}: {key} names no event, so the row would never run'
        raise WireRefused(msg)
    return tuple(value)


def _flag(raw: Mapping[str, Any], key: str, where: str) -> bool:
    value = raw.get(key, False)
    if not isinstance(value, bool):
        msg = f'{where}: {key} must be true or false, not {value!r}'
        raise WireRefused(msg)
    return value


def _wire(raw: object, where: str) -> Wire:
    if not isinstance(raw, dict):
        msg = f'{where}: a row is a table, not {raw!r}'
        raise WireRefused(msg)
    if unknown := sorted(set(raw) - _KEYS):
        msg = f'{where}: unknown key(s) {unknown}; the keys are {sorted(_KEYS)}'
        raise WireRefused(msg)
    module, timeout = raw.get('module'), raw.get('timeout')
    if not isinstance(module, str) or not module or ' ' in module:
        msg = f'{where}: module must name one importable module, not {module!r}'
        raise WireRefused(msg)
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0):
        msg = f'{where}: timeout must be a positive number of seconds, not {timeout!r}'
        raise WireRefused(msg)
    try:
        return Wire(
            _strings(raw, 'events', where, required=True),
            module,
            _strings(raw, 'args', where),
            tools=_strings(raw, 'tools', where),
            may_block=_flag(raw, 'may_block', where),
            once=_flag(raw, 'once', where),
            timeout=timeout,
            detached=_flag(raw, 'detached', where),
        )
    except WireRefused as refused:  # the rule id leads; where the row is follows it
        rule, _, rest = str(refused).partition(': ')
        msg = f'{rule}: {where}: {rest}'
        raise WireRefused(msg) from None


def _importable(module: str, root: Path) -> bool:
    with import_root(root):
        try:
            return importlib.util.find_spec(module) is not None
        except ImportError, ValueError:
            return False


def declared(root: Path) -> tuple[Wire, ...]:
    """The wires *root*'s ``pyproject.toml`` declares under ``[[tool.dev_lab.agent_hooks]]``; ``()`` when none.

    Raises:
        WireRefused: a row of the wrong shape, a module not importable from the repo's venv with *root* on the path,
            or a row whose name (module and args) repeats a family row or an earlier declared row.

    """
    manifest = root / 'pyproject.toml'
    if not manifest.is_file():
        return ()
    table = declared_table(tomllib.loads(manifest.read_text(encoding='utf-8')), DECLARED_TABLE, [])
    if not isinstance(table, list):
        msg = f'{manifest}: [tool.dev_lab.{DECLARED_TABLE}] is an array of tables: [[tool.dev_lab.{DECLARED_TABLE}]]'
        raise WireRefused(msg)
    family = {wire.name for wire in WIRING}
    out: list[Wire] = []
    for index, raw in enumerate(table, 1):
        where = f'{manifest}: [[tool.dev_lab.{DECLARED_TABLE}]] row {index}'
        wire = _wire(raw, where)
        if wire.name in family:
            msg = f'{where} ({wire.name}) duplicates a family row -- the family already wires it; delete the row'
            raise WireRefused(msg)
        if wire.name in {mine.name for mine in out}:
            msg = f'{where} ({wire.name}) is declared twice; keep one row and list every event on it'
            raise WireRefused(msg)
        if not _importable(wire.module, root):
            msg = f'{where}: {wire.module} is not importable from this venv with {root} on the path'
            raise WireRefused(msg)
        out.append(wire)
    return tuple(out)


def wiring(root: Path | None = None) -> tuple[Wire, ...]:
    """Every handler: :data:`WIRING`, then what *root* declares (:func:`declared`); the family's alone without one.

    Raises:
        WireRefused: *root*'s declaration is refused (:func:`declared`).

    """
    return WIRING if root is None else (*WIRING, *declared(root))


def events(wires: tuple[Wire, ...] = WIRING) -> tuple[str, ...]:
    """Every event *wires* serve, in first-declared order."""
    return tuple(dict.fromkeys(event for wire in wires for event in wire.events))


def _row(event: str, matcher: str | None, command: str, transport: str) -> Row:
    if transport == 'host':  # stage 1 moves the shell row only; the dispatcher rows stay commands
        if command == HOOK_COMMAND:
            return Row(event, matcher, '', HOOK_TIMEOUT_S, url=host_url(event), blocks=True)
        return Row(event, matcher, command, HOOK_TIMEOUT_S)
    if transport == 'command' or event == SELF_HEAL_EVENT:
        return Row(event, matcher, command, HOOK_TIMEOUT_S)
    if transport == 'http':
        return Row(event, matcher, '', HOOK_TIMEOUT_S, url=service_url(event), blocks=event == 'PreToolUse')
    msg = f'hook transport {transport!r} is not one of {TRANSPORTS} (agent_wiring.TRANSPORTS)'
    raise ValueError(msg)


def rows(root: Path | None = None, transport: str = HOOK_TRANSPORT) -> tuple[Row, ...]:
    """THE RENDERED ROWS, derived: the engine, then one dispatcher row per event of :func:`wiring` (*root*).

    A row's matcher is the union of its handlers' tools -- none when any handler sees every call -- and every row's
    timeout is :data:`HOOK_TIMEOUT_S`: the dispatcher keeps its own budget inside it and hands the rest off. With
    *transport* ``'http'`` every row but the session start's posts to the resident service (:data:`HOOK_TRANSPORT`);
    with ``'host'`` the shell row alone posts to the host (:func:`host_url`).

    Raises:
        WireRefused: *root*'s declaration is refused (:func:`declared`).
        ValueError: *transport* is neither ``'command'`` nor ``'http'``.

    """
    every = wiring(root)
    out = [_row('PreToolUse', '|'.join(SHELL_TOOLS), HOOK_COMMAND, transport)]
    for event in events(every):
        wires = [wire for wire in every if event in wire.events]
        tools = tuple(dict.fromkeys(tool for wire in wires for tool in wire.tools))
        matcher = None if any(not wire.tools for wire in wires) else '|'.join(tools)
        out.append(_row(event, matcher, dispatch_command(event), transport))
    if transport == 'http':
        out.append(Row(SELF_HEAL_EVENT, None, SERVICE_WIRE, HOOK_TIMEOUT_S))
    if transport == 'host':
        out.append(Row(SELF_HEAL_EVENT, None, HOST_WIRE, HOOK_TIMEOUT_S))
    return tuple(out)

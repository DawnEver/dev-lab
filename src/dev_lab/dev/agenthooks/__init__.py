"""The agent-guard ENGINE the family ships, and the way a repo reaches it without a hand-copy.

THE GAP THIS CLOSES, MEASURED 2026-09-17. :mod:`dev_lab.dev.hooks` authors the deny REGISTRY and
:mod:`dev_lab.dev.hook_adoption` renders it into the engine's own JSON -- its docstring even
carries the wiring recipe -- but the ENGINE the recipe points at lived in exactly ONE repo
(``consumer-a/.claude/hooks/deny-commands.cjs``, wired by a ``PreToolUse`` matcher in that
repo's ``.claude/settings.json``). A ``find`` over the installed ``lab_commons`` returned no ``.js``
at all. So a repo could render a perfectly correct ``deny-rules.json`` and be left with AN INERT
DECLARATION THAT READS AS A GUARD -- precisely the defect the registry exists to remove, arriving
through the registry's own recipe. An agent refused to close its ``AGENT-GUARD`` adoption row for
that reason and was right to.

WHY THE ENGINE STAYS JAVASCRIPT. It is not a language preference: the tool that runs a ``PreToolUse``
hook executes a command line and reads a JSON decision from its stdout, and the shipped engine is the
one whose behavior has been MEASURED against real evasions (see its own header). Re-implementing
"what will this shell line actually execute" in Python would be a second implementation of the one
decision this family most needs a single answer to -- the fork these modules exist to remove. So the
engine moves VERBATIM, minus a provenance stamp, and nothing about its behavior is re-decided here.

WHY A PAYLOAD SUBPACKAGE -- the shape :mod:`dev_lab.dev.githooks` already proved. A data file
inside a package directory travels in the wheel; a loose script beside ``src/`` does not. And
:data:`ENGINES` is DERIVED from the directory, so an engine that is added is shipped and one that is
deleted stops being advertised, rather than either being a list somebody maintains.

WHERE THIS DIFFERS FROM ``githooks``, AND WHY -- the one place the precedent does not fit, stated
because following it blindly would have produced a guard that is slower on EVERY tool call. A git
hook is reached by NAME through the interpreter (``python -m dev_lab.dev.githooks script bump-version``)
and never copied. A ``PreToolUse`` hook cannot take that route:

* it runs on every single Bash tool call, and an interpreter start per call to locate a file is a
  tax on the whole session rather than on a commit;
* its command line lives in ``.claude/settings.json``, which is committed in the consuming repo and
  read on other boxes -- so an absolute ``site-packages`` path there is FALSE everywhere but the box
  that wrote it.

So the engine is INSTALLED into the consuming repo and the anti-drift property is bought a different
way: the copy carries :data:`STAMP`, and :mod:`dev_lab.dev.agent_guard` compares the installed
bytes against the shipped ones -- so a drifted copy is a REPORTED finding rather than an invisible
fork, and re-installing refreshes it. A copy that is checked is not the copy this family refuses; an
unchecked one is.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev._hook_admit import ASSUME_WIRED
from dev_lab.dev.jsrun import node_path

__all__ = [
    'ENGINES',
    'ENGINE_SUFFIX',
    'LIVE_RUN_ABSENT',
    'METRICS_ROOT',
    'STAMP',
    'EngineNotReadable',
    'EngineNotShipped',
    'decide',
    'engine_path',
    'engine_source',
    'main',
    'run_engine',
]

#: Every shipped engine is JavaScript; the suffix is what :data:`ENGINES` is derived through.
ENGINE_SUFFIX: Final = '.cjs'

#: The provenance line every shipped engine carries, and the ONE string an installed copy is
#: recognized by. Its absence in an occupied slot means somebody else's engine is there -- a
#: DIFFERENT finding from "stale", because re-installing would DELETE a hand-written file rather
#: than refresh a managed one. The same distinction :mod:`dev_lab.dev.hook_install` draws from
#: pre-commit's own marker, for the same reason.
STAMP: Final = 'Engine shipped by lab-commons: dev_lab.dev.agenthooks'

#: The engine reads a payload and writes a decision; nothing here waits on a network or an editor.
_ENGINE_TIMEOUT_S: Final = 60

#: The payload key a PROBE sets to judge every ``when: 'live-run'`` row as if no run were live (:func:`run_engine`).
LIVE_RUN_ABSENT: Final = 'dev_lab_live_run_absent'

#: The payload key EVERY PROBE sets (:func:`run_engine`): the checkout its refusals are logged in, ``''`` for none.
#: The tool never sends it, so only an agent's own call is logged where it ran (:mod:`dev_lab.dev.metrics`).
METRICS_ROOT: Final = 'dev_lab_metrics_root'

_HERE: Final = Path(__file__).resolve().parent

#: The shipped engines, BY NAME, derived from the directory rather than written down.
ENGINES: Final[tuple[str, ...]] = tuple(sorted(p.stem for p in _HERE.glob(f'*{ENGINE_SUFFIX}')))


class EngineNotShipped(LookupError):
    """An engine was asked for by a name this package does not ship."""


class EngineNotReadable(OSError):
    """The engine or the rules file named for a run is not there.

    RAISED RATHER THAN FALLEN BACK FROM, and that is the whole point of naming an engine by PATH. The
    engine fails OPEN by construction, so "run something else instead" and "run nothing" both reach a
    caller as ``None`` -- an allowed command. A silent substitution of the wheel's copy for an absent
    consumer copy would therefore report the consumer's engine as agreeing with the family on every
    probe at exactly the moment the consumer has no engine at all.
    """


def engine_path(name: str = 'deny-commands') -> Path:
    """The absolute path of a shipped engine, as installed in this interpreter's ``lab_commons``.

    Raises:
        EngineNotShipped: When *name* is not in :data:`ENGINES`.

    """
    candidate = _HERE / f'{name}{ENGINE_SUFFIX}'
    if name not in ENGINES or not candidate.is_file():
        msg = f'{name!r} is not an engine this package ships; shipped: {", ".join(ENGINES) or "(none)"}'
        raise EngineNotShipped(msg)
    return candidate


def engine_source(name: str = 'deny-commands') -> str:
    """The shipped engine's text -- what an installed copy is compared AGAINST, read once here."""
    return engine_path(name).read_text(encoding='utf-8')


def run_engine(
    engine: Path,
    command: str,
    rules: Path,
    *,
    cwd: Path | None = None,
    tool: str = 'Bash',
    agent_id: str | None = None,
    hint: bool = False,
    live_run: bool = True,
    assume_wired: bool = False,
    metrics_root: Path | None = None,
    background: bool = False,
) -> str | None:
    """THE ONE RUNNER. Drive the engine AT *engine* over one Bash command; the reason, or ``None``.

    THE ENGINE IS DRIVEN, NEVER MODELED. This feeds the real hook payload on stdin exactly as the
    tool does and reads the real decision off stdout, so a test built on it is testing a file that
    will really run rather than a Python restatement of what it is believed to do. It runs on the
    LOCKED Node (:func:`dev_lab.dev.jsrun.node_path`), so any host with the dev install can judge an
    engine; whether the BOX's own ``node`` exists to run the live hook is a separate, workstation
    question (:func:`dev_lab.dev.famtests.agentguard.assert_node_is_available`).

    AN ENGINE IS NAMED BY A PATH WHENEVER THE QUESTION IS *WHOSE COPY*, and this function is why
    there is one spelling of that rather than two. Two runners existed until 2026-09-17 -- this
    module's :func:`decide`, which takes a shipped engine NAME and so always judges the wheel's copy,
    and a hand-rolled ``subprocess`` call in :mod:`dev_lab.dev.famtests.agentguard`, which takes
    a repo root and so judges the installed copy. Same package, opposite answers to *which file is
    the subject*, and a consumer measured that contradiction rather than adopting either body. The
    two copies DRIFT: measured 2026-09-17, the engines installed in three repos were stale enough to
    ALLOW the heredoc-wrapped test invocation the shipped one had refused since 2026-08-22. They
    agree today because somebody reinstalled, not because they cannot differ.

    Args:
        engine: the ``deny-commands.cjs`` to run -- a consumer's installed copy, or
            :func:`engine_path` for the one this wheel ships. Say which; never guess.
        command: the Bash command line the agent asked for.
        rules: the ``deny-rules.json`` to judge it against.
        cwd: the tool call's working directory, which the engine expands into ``{root}``.
        tool: the hook payload's ``tool_name`` -- ``Bash`` or ``PowerShell``; any other tool is not judged.
        agent_id: the payload's subagent id; ``None`` sends none, as the main session does.
        hint: ask for the HINT instead -- the ``additionalContext`` a ``severity: hint`` row hands the agent
            on a call it lets run.
        live_run: judge ``when: 'live-run'`` rows against the box's process table, as the tool does. A
            PROBE of which rule owns a shape passes ``False``: the probing suite is itself a run in the
            checkout it probes, so the state row would answer for every shape it covers (a downstream cutover,
            2026-10-25). The payload key carrying it is one the tool never sends, so no agent command can.
        assume_wired: take every tree a history-writing verb targets as hook-wired, so ``HOOKS-ARE-WIRED`` judges
            nothing. A shape PROBE passes ``True``: wiring is the probing box's state, and a hosted checkout
            declares stages it never installs (dev-lab fa9d6f2b). The payload key carrying it
            (:data:`dev_lab.dev._hook_admit.ASSUME_WIRED`) is one the tool never sends.
        background: send the call as ``run_in_background``, as the tool does for a background shell; a
            ``when: 'background'`` row binds only then.
        metrics_root: the checkout a refusal of this probe is logged in; ``None`` logs none. A probe is a
            test or a ``--check``, never an agent refused: guard suites probing a real checkout's rules
            once wrote one refusal per row per suite into its live log (P0 baseline, 2026-10-26).

    Returns:
        The ``permissionDecisionReason`` when the engine denies (with *hint*, the ``additionalContext`` it
        speaks without denying), else ``None``. The engine fails OPEN
        by construction -- unparsable input or a bad rule prints nothing -- and that shows up here
        as ``None``, which is the truthful answer: nothing was refused.

    Raises:
        EngineNotReadable: either path is not a file. See that class for why this is not a fallback.

    """
    for path in (engine, rules):
        if not path.is_file():
            msg = f'{path} is not a file, so nothing judged {command!r} -- and nothing else may judge it instead'
            raise EngineNotReadable(msg)
    payload = {
        'tool_name': tool,
        'tool_input': {'command': command, **({'run_in_background': True} if background else {})},
        'cwd': str(cwd) if cwd is not None else '',
        **({'agent_id': agent_id} if agent_id is not None else {}),
        **({} if live_run else {LIVE_RUN_ABSENT: True}),
        **({ASSUME_WIRED: True} if assume_wired else {}),
        METRICS_ROOT: str(metrics_root) if metrics_root is not None else '',
    }
    done = _door.run(
        [str(node_path()), str(engine), str(rules)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=_ENGINE_TIMEOUT_S,
    )
    if not done.stdout.strip():
        return None
    decision = json.loads(done.stdout)['hookSpecificOutput']
    if hint:
        return decision.get('additionalContext')
    return decision['permissionDecisionReason'] if decision.get('permissionDecision') == 'deny' else None


def decide(
    command: str,
    rules: Path,
    *,
    cwd: Path | None = None,
    engine: str = 'deny-commands',
    tool: str = 'Bash',
    agent_id: str | None = None,
    hint: bool = False,
    metrics_root: Path | None = None,
    background: bool = False,
) -> str | None:
    """Run THE WHEEL'S OWN copy of a shipped engine over one Bash command; the reason, or ``None``.

    THE SUBJECT IS THE WHEEL, AND THAT IS THE ONLY QUESTION THIS ANSWERS: *does the engine this
    family ships refuse this shape?* A body asking about a CHECKOUT wants :func:`run_engine` with
    that checkout's own ``.claude/hooks/deny-commands.cjs`` -- the installed copy drifts, and the
    measurement is in :func:`run_engine`. A shipped NAME is what makes a call read as a family
    question; a PATH is what makes it read as a repo question.

    Args:
        command: the Bash command line the agent asked for.
        rules: the ``deny-rules.json`` to judge it against.
        cwd: the tool call's working directory, which the engine expands into ``{root}``.
        tool: the hook payload's ``tool_name`` -- ``Bash`` or ``PowerShell``; any other tool is not judged.
        agent_id: the payload's subagent id; ``None`` sends none, as the main session does.
        hint: ask for the hint a ``severity: hint`` row speaks instead of a refusal.
        engine: which SHIPPED engine to run, by name.
        metrics_root: as :func:`run_engine`'s.
        background: as :func:`run_engine`'s.

    Returns:
        What :func:`run_engine` returns for the shipped engine of that name.

    Raises:
        EngineNotShipped: no engine of that name is in this wheel.

    """
    return run_engine(
        engine_path(engine),
        command,
        rules,
        cwd=cwd,
        tool=tool,
        agent_id=agent_id,
        hint=hint,
        metrics_root=metrics_root,
        background=background,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.agenthooks`` -- locate a shipped engine, or ASK it about a command.

    The ``--check`` arm exists so "would this be refused here?" is answerable without installing
    anything and without hand-building a hook payload: it is the same function the suite drives.
    """
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.agenthooks',
        description='Locate, or drive, the agent-guard engine shipped by lab-commons.',
    )
    parser.add_argument('engine', nargs='?', default='deny-commands', help=f'which engine ({", ".join(ENGINES)})')
    parser.add_argument('--path', action='store_true', help='print the engine path (the default action)')
    parser.add_argument('--list', action='store_true', help='print every shipped engine, one per line')
    parser.add_argument('--check', metavar='COMMAND', help='ask the engine whether it denies COMMAND')
    parser.add_argument('--rules', type=Path, help='the deny-rules.json --check judges against')
    parser.add_argument(
        '--family-rules',
        action='store_true',
        help='print the rows every family repo ships (no repo artifact needed): what an agent bridge '
        'enforces in a repo it does not trust, from this install and never from the repo (D99)',
    )
    parsed = parser.parse_args(argv)

    if parsed.family_rules:
        from dev_lab.dev.hook_adoption import HookAdoption, render  # noqa: PLC0415 -- hook_adoption sits above this leaf

        emit(render(HookAdoption(app_name='family')).rstrip('\n'))
        return 0
    if parsed.list:
        emit('\n'.join(ENGINES))
        return 0
    if parsed.check is not None:
        if parsed.rules is None:
            parser.error('--check needs --rules: the engine has no rules of its own, and that is the design')
        reason = decide(parsed.check, parsed.rules, cwd=Path.cwd(), engine=parsed.engine)
        if reason is None:
            emit('[agent-guard] ALLOWED -- no shipped rule names this command')
            return 0
        emit(f'[agent-guard] DENIED -- {reason}')
        return 1
    emit(f'{engine_path(parsed.engine)}')
    return 0

"""AGENT-GUARD-IS-LIVE: is the deny registry a repo DECLARES actually ENFORCED in that repo?

THE SAME GAP :mod:`dev_lab.dev.hook_install` closes, one layer up and measured the same week.
There, a hook table is a DECLARATION and installing its shims a separate act on a separate
machine, with nothing linking the two -- and three repos declared a full set of hooks with ZERO
hooks on disk. Here the declaration is ``.claude/hooks/deny-rules.json``, rendered from the
shared registry by :func:`dev_lab.dev.hook_adoption.render`, and the separate act is installing
an ENGINE and pointing a ``PreToolUse`` matcher at it. MEASURED 2026-09-17: the registry existed, the
recipe existed, and the engine existed in exactly ONE repo of four. A rendered ``deny-rules.json`` in
any of the other three would have been an INERT DECLARATION THAT READS AS A GUARD.

THREE PARTS, AND ALL THREE MUST BE LIVE. Any one of them missing makes the other two decorative, and
each fails in its own way, so each is reported by name rather than collapsed into one boolean:

``engine``   ``.claude/hooks/deny-commands.cjs`` -- installed from :mod:`dev_lab.dev.agenthooks`
             and recognized by its stamp, so a drifted copy is a finding rather than a fork.
``rules``    ``.claude/hooks/deny-rules.json`` -- the repo's OWN rendered declaration. This module
             never writes it: which rules a repo can honestly ship is
             :mod:`dev_lab.dev.hook_adoption`'s question, answered from that repo's remedies, and
             answering it from here would ship rules whose exits do not exist.
``wiring``   the ``PreToolUse`` Bash matcher in ``.claude/settings.json`` that runs the one over the
             other. Unwired, the other two are two files nobody reads.

INSTALLING IS AN EXPLICIT REQUEST, and the default is read-only -- the posture
:mod:`dev_lab.dev.hook_install` argues for and for the same two reasons: a silent write into a
shared checkout is a mutation another party learns about by accident, and it would also make
``unguarded`` unobservable. The install NEVER clobbers: unrelated settings keys, unrelated matchers
and unrelated hooks in the Bash matcher are preserved, and an engine file that is somebody ELSE's
(no stamp) refuses rather than being overwritten.

A TRACKED RENDER IS THE CHECKOUT'S OWN KIT'S, AND NEVER A MAIN CHECKOUT'S (toolchain O14): the install plans
every write first and :func:`dev_lab.dev.trackedrender.check_render` decides whether the tracked ones may
move; a refused install writes NOTHING.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from lab_commons.log import emit

from dev_lab.dev._agent_guard_copy import LAUNCHER_SHIPPED, copy_plan, resolvers_plan, text_bytes
from dev_lab.dev._famfiles_registry import render_table
from dev_lab.dev.agent_wiring import (
    CATALOG_REL,
    ENGINE_REL,
    HOOK_COMMAND,
    HOOK_TRANSPORT,
    LAUNCHER_REL,
    RULES_REL,
    SETTINGS_REL,
    SHELL_TOOLS,
    TRANSPORTS,
    WireRefused,
    declared,
    host_url,
    rows,
    service_url,
)
from dev_lab.dev.agenthooks import STAMP, engine_source
from dev_lab.dev.hook_adoption import repo_rules
from dev_lab.dev.hooks import DENY_RULES
from dev_lab.dev.kitretired import retire
from dev_lab.dev.launcherplan import launcher_plan
from dev_lab.dev.trackedrender import Kit, RenderRefused, check_render
from dev_lab.dev.venvpath import running_interpreter

#: Every URL a service row posts to starts here (the event and the door's query follow).
_SERVICE_BASE: Final = service_url('').split('/hook/')[0] + '/hook/'
_HOST_BASE: Final = host_url('').split('/hook/')[0] + '/hook/'

__all__ = [
    'ABSENT',
    'FOREIGN',
    'GUARDED',
    'INSTALLED',
    'NOTHING_DECLARED',
    'PART_NAMES',
    'STALE',
    'UNGUARDED',
    'GuardReport',
    'PartReport',
    'engine_beside',
    'guard_installation',
    'install_guard',
    'launcher_source',
    'report_guard',
    'transport_of',
    'wire_settings',
]

#: The verdict for ONE part. The middle two are the point: a file that is present but stale enforces
#: yesterday's registry while looking current, and a file somebody hand-wrote must not be silently
#: overwritten by an install.
INSTALLED: Final = 'installed'
ABSENT: Final = 'declared-but-absent'
STALE: Final = 'present-but-stale'
FOREIGN: Final = 'present-but-not-lab-commons'

#: The three-valued TOP answer. ``NOTHING_DECLARED`` is not a pass and not a failure -- it is the
#: absence of a question, and folding it into ``GUARDED`` would let a repo that has never adopted the
#: registry report exactly as reassuringly as one that is fully wired.
GUARDED: Final = 'guarded'
UNGUARDED: Final = 'unguarded'
NOTHING_DECLARED: Final = 'nothing-declared'


def launcher_source() -> str:
    """The shipped launcher's text."""
    return LAUNCHER_SHIPPED.read_text(encoding='utf-8')


#: The parts, in the order a reader should fix them: an engine with no rules refuses nothing, and
#: rules with no wiring are read by nobody.
PART_NAMES: Final = ('engine', 'rules', 'wiring')


def engine_beside(rules: Path) -> Path:
    """The engine that judges *rules*: its SIBLING, because :data:`ENGINE_REL` and :data:`RULES_REL` are.

    THE ONE PLACE THAT LAYOUT FACT IS SPELLED, so a body that is handed a rules file can name the
    engine which will actually read it without being handed a root as well, and without any body
    defaulting to the wheel's copy. Derived from the CALLER'S OWN argument rather than guessed: the
    family's no-default doctrine is about one repo's answer being handed silently to another, and
    "the engine beside the rules you named" is not an answer this module supplied.

    A path is returned whether or not anything is there. Whether it exists is
    :func:`dev_lab.dev.agenthooks.run_engine`'s refusal to make, in one place, rather than a
    check every caller repeats slightly differently.
    """
    return rules.parent / Path(ENGINE_REL).name


#: The matcher the guard's hook lives on -- every shell tool, and nothing else.
_MATCHER: Final = '|'.join(SHELL_TOOLS)


def _tools(entry: object) -> frozenset[str]:
    """The shell tools a ``PreToolUse`` entry's matcher names (an alternation of tool names)."""
    if not isinstance(entry, dict):
        return frozenset()
    return frozenset(str(entry.get('matcher', '')).split('|')) & frozenset(SHELL_TOOLS)


def _is_ours(hook: object) -> bool:
    return isinstance(hook, dict) and Path(ENGINE_REL).name in str(hook.get('command', ''))


@dataclass(frozen=True, slots=True)
class PartReport:
    """One part of the guard: where it should be, what is there, and what that means."""

    part: str
    status: str
    detail: str
    path: Path


@dataclass(frozen=True, slots=True)
class GuardReport:
    """Every part of one repository's agent guard, plus the three-valued top answer."""

    repo: Path
    parts: tuple[PartReport, ...]

    @property
    def by_part(self) -> dict[str, PartReport]:
        """The parts by name, so a caller asks a question instead of indexing a tuple."""
        return {part.part: part for part in self.parts}

    @property
    def verdict(self) -> str:
        """``GUARDED`` only when all three parts are live; ``NOTHING_DECLARED`` when none exist."""
        statuses = {part.part: part.status for part in self.parts}
        if all(status == ABSENT for status in statuses.values()):
            return NOTHING_DECLARED
        return GUARDED if all(status == INSTALLED for status in statuses.values()) else UNGUARDED

    @property
    def failing(self) -> tuple[PartReport, ...]:
        """The parts that are absent, stale, or somebody else's."""
        return tuple(part for part in self.parts if part.status != INSTALLED)


def _stamp_block(text: str) -> tuple[str, ...]:
    """The contiguous run of comment lines carrying :data:`STAMP`, as lines."""
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if STAMP in line:
            end = index
            while end < len(lines) and lines[end].lstrip().startswith('//'):
                end += 1
            return tuple(lines[index:end])
    return ()


def _without_stamp(text: str) -> str:
    """*text* with its provenance block removed.

    How an UNSTAMPED copy is recognized as the same engine. It is the difference between "somebody
    wrote their own engine here" and "this copy predates the shipped payload", and those two need
    different remedies.
    """
    block = _stamp_block(text)
    return ''.join(line for line in text.splitlines(keepends=True) if line not in block)


def _inspect_engine(path: Path) -> tuple[str, str]:
    if not path.exists():
        return ABSENT, 'no engine at this path -- every rendered rule in this repo refuses nothing'
    text = path.read_text(encoding='utf-8')
    shipped = engine_source()
    if text == shipped:
        return INSTALLED, f'the shipped engine, {len(text.splitlines())} lines'
    if STAMP not in text:
        if _without_stamp(text) == _without_stamp(shipped):
            return FOREIGN, 'unstamped, but identical to the shipped engine apart from its provenance block'
        return FOREIGN, 'a hook engine is here that lab-commons did not ship; installing would overwrite it'
    return STALE, 'stamped by lab-commons but its bytes differ from the shipped engine -- re-install to refresh'


def _inspect_rules(path: Path) -> tuple[str, str]:
    if not path.exists():
        return ABSENT, (
            f'no {RULES_REL}, so none of the family rule(s) refuses anything here: '
            f'{", ".join(rule.id for rule in DENY_RULES)} - render: -m dev_lab.dev.agent_guard --install (engine and '
            f'rules together) or -m dev_lab.dev.hook_adoption --repo {path.parents[2]}'
        )
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        return STALE, f'unreadable JSON ({error.msg}); the engine FAILS OPEN on it, so nothing is refused'
    if not isinstance(rows, list) or not rows:
        return STALE, 'not a non-empty JSON array; the engine ignores it, so nothing is refused'
    named = ', '.join(str(row.get('name', '?')) for row in rows if isinstance(row, dict))
    return INSTALLED, f'{len(rows)} rule(s): {named}'


def _hook_entries(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Every ``PreToolUse`` command hook on a matcher naming EVERY shell tool, as the raw dicts.

    A hook on a matcher missing one of :data:`SHELL_TOOLS` is not counted: it leaves that tool
    unjudged, so the wiring reads as stale rather than installed.
    """
    out: list[dict[str, Any]] = []
    for entry in settings.get('hooks', {}).get('PreToolUse', []) or []:
        if _tools(entry) != frozenset(SHELL_TOOLS):
            continue
        out += [hook for hook in entry.get('hooks', []) or [] if isinstance(hook, dict)]
    return out


def _no_engine_hook(settings: dict[str, Any]) -> tuple[str, str]:
    """No full-shell hook runs the engine: STALE when one runs it on a partial matcher, else ABSENT."""
    partial = [
        str(entry.get('matcher'))
        for entry in settings.get('hooks', {}).get('PreToolUse', []) or []
        if _tools(entry) and any(_is_ours(hook) for hook in entry.get('hooks', []) or [])
    ]
    if partial:
        return STALE, f'the engine runs on matcher {partial[0]!r}, which leaves a shell tool unjudged'
    return ABSENT, f'no PreToolUse {_MATCHER} hook runs {Path(ENGINE_REL).name}'


def _inspect_wiring(path: Path, repo: Path) -> tuple[str, str]:
    if not path.exists():
        return ABSENT, f'no {SETTINGS_REL} -- nothing runs the engine, whatever is installed beside it'
    try:
        settings = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        return STALE, f'unreadable JSON ({error.msg}) -- the tool reads no hooks out of it'
    match transport_of(settings):
        case 'http':
            return _inspect_served(settings, repo, service_url('PreToolUse'), 'the resident hook service')
        case 'host':
            return _inspect_served(settings, repo, host_url('PreToolUse'), 'devlab-host')
        case _:
            return _inspect_engine_row(settings, repo)


def _inspect_engine_row(settings: dict[str, Any], repo: Path) -> tuple[str, str]:
    """The command transport: the engine row runs :data:`HOOK_COMMAND` on every shell call, and no drift."""
    commands = [str(hook.get('command', '')) for hook in _hook_entries(settings)]
    ours = [command for command in commands if Path(ENGINE_REL).name in command]
    if not ours:
        return _no_engine_hook(settings)
    if HOOK_COMMAND not in ours:
        return STALE, f'runs the engine with other arguments: {ours[0]!r}, not {HOOK_COMMAND!r}'
    stale = _drift_lines(settings, repo)
    if stale:
        return STALE, '; '.join(stale) + ' -- re-install to upgrade'
    return INSTALLED, f'PreToolUse {_MATCHER}: {HOOK_COMMAND}'


def _inspect_served(settings: dict[str, Any], repo: Path, want: str, who: str) -> tuple[str, str]:
    """An HTTP transport: a fail-closed post of every shell call to *want* (*who* answers it), and no drift."""
    served = [hook for hook in _hook_entries(settings) if hook.get('url') == want]
    if not served:
        return ABSENT, f'no PreToolUse {_MATCHER} hook posts to {who} ({want})'
    if served[0].get('onFailure') != 'block':
        return STALE, f'the PreToolUse row to {who} lacks onFailure: block, so an unreachable {who} lets every call run'
    stale = _drift_lines(settings, repo)
    if stale:
        return STALE, '; '.join(stale) + ' -- re-install to upgrade'
    return INSTALLED, f'PreToolUse {_MATCHER}: {want} (fail closed)'


def guard_installation(repo: Path) -> GuardReport:
    """Answer, for *repo*, whether its agent guard is LIVE -- engine, rules and wiring, by name."""
    parts = (
        PartReport('engine', *_inspect_engine(repo / ENGINE_REL), path=repo / ENGINE_REL),
        PartReport('rules', *_inspect_rules(repo / RULES_REL), path=repo / RULES_REL),
        PartReport('wiring', *_inspect_wiring(repo / SETTINGS_REL, repo), path=repo / SETTINGS_REL),
    )
    return GuardReport(repo=repo, parts=parts)


def transport_of(settings: dict[str, Any]) -> str:
    """The transport *settings* is wired with: ``'http'``/``'host'`` by where an owned row posts, else the default.

    The checkout's tracked settings ARE the record of its choice (``--install --transport``); nothing else holds it.
    """
    urls = [str(json.loads(hook).get('url') or '') for _event, _matcher, hook in _owned(settings)]
    if any(url.startswith(_HOST_BASE) for url in urls):
        return 'host'
    return 'http' if any(urls) else HOOK_TRANSPORT


def wire_settings(settings: dict[str, Any], root: Path | None = None, transport: str | None = None) -> dict[str, Any]:
    """*settings* with the rendered rows wired and NOTHING ELSE MOVED (the whole file: dev_lab.dev.claudesettings).

    The rows are :func:`dev_lab.dev.agent_wiring.rows` of *root*: the family's and what the repo declares.

    THE RENDERER OWNS EVERY ROW THAT IS OURS -- the engine, and any launcher row running a ``dev_lab.dev`` module --
    so every such row is removed wherever it stands (a retired handler, a hand-wired copy, a partial shell matcher)
    and the rendered rows are appended, one entry each. A repo's own hooks are kept. *transport* (default: the one
    *settings* is wired with, :func:`transport_of`) picks which set of rows; never both.
    Pure over its argument: the input is not mutated.
    """
    chosen = transport_of(settings) if transport is None else transport
    out = json.loads(json.dumps(settings))  # a deep copy through the same encoder that writes it
    hooks = out.setdefault('hooks', {})
    for event in list(hooks):
        entries = [e for e in hooks[event] or [] if isinstance(e, dict)] if isinstance(hooks[event], list) else []
        for entry in entries:
            entry['hooks'] = [h for h in entry.get('hooks') or [] if not _ours(h)]
        kept = [e for e in hooks[event] or [] if not isinstance(e, dict) or e.get('hooks')]
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    for row in rows(root, chosen):
        hook = row.hook()
        entry = {'matcher': row.matcher, 'hooks': [hook]} if row.matcher else {'hooks': [hook]}
        hooks.setdefault(row.event, []).append(entry)
    return out


def _ours(hook: object) -> bool:
    """Whether *hook* is a row the renderer owns: the engine, a launched ``dev_lab.dev`` module, or a service post."""
    if not isinstance(hook, dict):
        return False
    fields = cast('dict[str, object]', hook)
    command, url = str(fields.get('command', '')), str(fields.get('url', ''))
    launched = Path(LAUNCHER_REL).name in command and '-m dev_lab.dev.' in command
    return launched or Path(ENGINE_REL).name in command or url.startswith((_SERVICE_BASE, _HOST_BASE))


def _owned(settings: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Every row of *settings* the renderer owns, as ``(event, matcher, hook)`` in file order."""
    return [
        (event, str(entry.get('matcher', '')), json.dumps(hook, sort_keys=True))
        for event, entries in (settings.get('hooks') or {}).items()
        for entry in (entries if isinstance(entries, list) else [])
        if isinstance(entry, dict)
        for hook in entry.get('hooks') or []
        if _ours(hook)
    ]


def _drifted(settings: dict[str, Any], repo: Path) -> list[str]:
    """The events whose owned rows differ from what :func:`wire_settings` renders for *settings* in *repo*."""
    have, want = Counter(_owned(settings)), Counter(_owned(wire_settings(settings, repo)))
    return sorted({event for event, _matcher, _hook in (have - want) + (want - have)})


def _drift_lines(settings: dict[str, Any], repo: Path) -> list[str]:
    """Where *settings* departs from the wiring rendered for *repo*, or why that wiring cannot be rendered."""
    try:
        drifted = _drifted(settings, repo)
    except WireRefused as refused:
        return [f'the repo-declared wiring is refused, fix its row: {refused}']
    return [f'the hook rows differ from the rendered wiring on {", ".join(drifted)}'] if drifted else []


def _planned(repo: Path, *, force: bool, transport: str | None) -> tuple[dict[Path, bytes], list[str]]:
    """Every file the install would write into *repo*, with its bytes, and the action line each one reports."""
    engine = repo / ENGINE_REL
    status, detail = _inspect_engine(engine)
    writes: dict[Path, bytes] = {}
    actions: list[str] = []
    if status == FOREIGN and not force:
        msg = f'{engine}: {detail}. Re-run with force=True if replacing it is what you mean.'
        raise FileExistsError(msg)
    if status == INSTALLED:
        actions.append(f'engine already current: {engine}')
    else:
        writes[engine] = text_bytes(engine_source())
        actions.append(f'engine {"replaced" if status != ABSENT else "installed"}: {engine}')

    launcher = repo / LAUNCHER_REL
    write, action = launcher_plan(launcher, launcher_source())
    if write is not None:
        writes[launcher] = text_bytes(write)
    actions.append(action)

    catalog = launcher.with_name(Path(CATALOG_REL).name)
    write = copy_plan(catalog, LAUNCHER_SHIPPED.with_name(catalog.name))
    if write is None:
        actions.append(f'native session catalog already present: {catalog}')
    else:
        writes[catalog] = write
        actions.append(f'native session catalog installed: {catalog}')

    resolvers, resolved = resolvers_plan({launcher.parent, engine.parent})
    writes |= resolvers
    actions += resolved

    rules = repo / RULES_REL
    if _inspect_rules(rules)[0] != INSTALLED:
        manifest = repo / 'pyproject.toml'
        adoption = render_table(manifest.read_text(encoding='utf-8') if manifest.is_file() else '').get('adoption')
        try:
            text, source = repo_rules(repo, Path(adoption) if isinstance(adoption, str) else None)
        except SystemExit as undeclared:
            actions.append(f'rules NOT rendered: {str(undeclared).splitlines()[0]}')
        else:
            writes[rules] = text_bytes(text)
            actions.append(f'rules rendered from {source}: {rules}')

    settings_path = repo / SETTINGS_REL
    before: dict[str, Any] = {}
    if settings_path.exists():
        before = json.loads(settings_path.read_text(encoding='utf-8'))
    after = wire_settings(before, repo, transport)
    if after == before:
        actions.append(f'wiring already present: {settings_path}')
    else:
        writes[settings_path] = text_bytes(json.dumps(after, indent=2) + '\n')
        actions.append(f'wiring {"updated" if before else "written"}: {settings_path}')
    return writes, actions


def install_guard(
    repo: Path, *, force: bool = False, kit: Kit | None = None, transport: str | None = None
) -> tuple[str, ...]:
    """Install the engine into *repo* and wire it, returning what was DONE, one line per action.

    The files an earlier kit layout wrote go too (:func:`dev_lab.dev.kitretired.retire`): the producer cleans its own.

    THE RULES FILE IS NOT WRITTEN HERE, and that is the design rather than an omission: which rules a
    repo can honestly ship depends on the remedies that repo offers, which only
    :mod:`dev_lab.dev.hook_adoption` can answer. Shipping a default set from here would install
    rules whose exits do not exist in the tree reading them -- the sealed-road failure the registry
    was built to prevent.

    *transport* (one of :data:`~dev_lab.dev.agent_wiring.TRANSPORTS`) is THIS checkout's choice, written into its
    tracked settings as the one set of rows; ``None`` keeps the transport those settings already carry
    (:func:`transport_of`).

    *kit* is the dev-lab rendering (default: the running one); :func:`~dev_lab.dev.trackedrender.check_render`
    decides with it whether a TRACKED file may move.

    Raises:
        FileExistsError: when an engine file is present that lab-commons did not ship. Overwriting
            somebody's hand-written hook is not an install, it is a deletion; pass *force* to mean it.
        WireRefused: the repo's ``[[tool.dev_lab.agent_hooks]]`` declaration is refused; nothing is written.
        RenderRefused: a tracked file would move in a main checkout or under a kit not the checkout's own;
            nothing is written.

    """
    declared(repo)  # a refused declaration refuses the install before any file is written
    writes, actions = _planned(repo, force=force, transport=transport)
    check_render(repo, writes, kit=kit)
    for path, data in writes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    settings_path = repo / SETTINGS_REL
    wired = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.is_file() else {}
    if transport_of(wired) in {'http', 'host'}:  # the rows post with the per-user token, read from local settings
        from dev_lab.dev.hookserve import wire_token  # noqa: PLC0415 -- the service only under its transport

        actions.append(wire_token(repo))
    return (*actions, *filter(None, [retire(repo)]))


def report_guard(argv: list[str] | None = None) -> int:
    """CLI. Exit 0 = the guard is live, 1 = it is not, 2 = this repo has not adopted it at all.

    THREE EXIT CODES BECAUSE THERE ARE THREE ANSWERS, and the refusal NAMES ITS REMEDY -- the
    unguarded report ends with the exact command that installs what is missing.
    """
    parser = argparse.ArgumentParser(description="Is this repository's agent guard actually live?")
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--install', action='store_true', help='install and wire the engine (an EXPLICIT request)')
    parser.add_argument('--force', action='store_true', help='with --install: replace an engine not shipped here')
    parser.add_argument(
        '--transport',
        choices=TRANSPORTS,
        help="with --install: this checkout's hook transport, written into its tracked settings (default: keep it)",
    )
    args = parser.parse_args(argv)
    root = args.repo.resolve()

    if args.install:
        try:
            actions = install_guard(root, force=args.force, transport=args.transport)
        except (WireRefused, RenderRefused) as refused:
            emit(f'[agent-guard] REFUSED -- {refused}')
            return 1
        for action in actions:
            emit(f'[agent-guard] {action}')

    report = guard_installation(root)
    for part in report.parts:
        emit(f'  {part.part:<8} {part.status:<28} {part.detail}')
    if report.verdict == NOTHING_DECLARED:
        emit(f'[agent-guard] NOTHING DECLARED -- no agent guard in {report.repo} at all')
        return 2
    if report.verdict == GUARDED:
        emit('[agent-guard] OK -- engine, rules and wiring are all live.')
        return 0
    emit(
        f'[agent-guard] UNGUARDED -- {len(report.failing)} of {len(report.parts)} part(s) are not the '
        f'installed guard: {", ".join(part.part for part in report.failing)}. An ABSENT or unreadable part '
        f'refuses nothing, and every agent command so far went through it; a FOREIGN one may well refuse '
        f'things, but it is enforcing a file nobody in this family can vouch for.\n'
        f'  Install with:  {running_interpreter()} -m dev_lab.dev.agent_guard --install --repo {report.repo}'
    )
    return 1


if __name__ == '__main__':
    raise SystemExit(report_guard())

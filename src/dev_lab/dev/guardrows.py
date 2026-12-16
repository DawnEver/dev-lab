"""THE GUARD'S SETTINGS ROWS: which hook rows the renderer owns, the wiring it renders, and where a file drifts.

:mod:`dev_lab.dev.agent_guard` installs and reports through these; the rows themselves come from
:func:`dev_lab.dev.agent_wiring.rows`, and the transport a checkout chose is read off its own tracked settings
(:func:`transport_of`) -- nothing else records it.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Final, cast

from dev_lab.dev.agent_wiring import ENGINE_REL, LAUNCHER_REL, WireRefused, rows
from dev_lab.dev.hooktransport import HOOK_TRANSPORT, service_url

__all__ = ['drift_lines', 'transport_of', 'wire_settings']

#: Every URL a service row posts to starts here (the event and the door's query follow).
_SERVICE_BASE: Final = service_url('').split('/hook/')[0] + '/hook/'


def transport_of(settings: dict[str, Any]) -> str:
    """The transport *settings* is wired with: ``'http'`` when an owned row posts to the service, else the default.

    The checkout's tracked settings ARE the record of its choice (``--install --transport``); nothing else holds it.
    """
    posts = any(json.loads(hook).get('url') for _event, _matcher, hook in _owned(settings))
    return 'http' if posts else HOOK_TRANSPORT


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
    return launched or Path(ENGINE_REL).name in command or url.startswith(_SERVICE_BASE)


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


def drift_lines(settings: dict[str, Any], repo: Path) -> list[str]:
    """Where *settings* departs from the wiring rendered for *repo*, or why that wiring cannot be rendered."""
    try:
        drifted = _drifted(settings, repo)
    except WireRefused as refused:
        return [f'the repo-declared wiring is refused, fix its row: {refused}']
    return [f'the hook rows differ from the rendered wiring on {", ".join(drifted)}'] if drifted else []

"""WHICH KEYS OF A HOST'S CONFIGURATION ARE THE SECURITY BOUNDARY: what :mod:`dev_lab.ops.configdoor` asks consent for.

An ALLOWLIST: a key no :data:`ROUTINE` pattern names is boundary, and so is every change of it, save one that only
takes away (:func:`narrowed`).
"""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping
from typing import Any, Final

__all__ = ['NARROWABLE', 'ROUTINE', 'boundary', 'changes', 'narrowed']

#: Dotted key patterns (fnmatch) a change may touch WITHOUT consent. Everything else is the security boundary.
ROUTINE: Final[tuple[str, ...]] = (
    'cycle.*',
    'components.disk_usage.*',
    'components.host_pressure.*',
    'components.http_health.*',
    'components.process_monitor.*',
    'components.log_scanner.*',
    'components.heartbeat.*',
    'components.progress_tracker.*',
    'ops.repos',
    'ops.*.repos',
    'ops.*.schedule',
    'ops.*.tick',
    'ops.*.memory_max',
    'ops.*.memory_high',
    'ops.breakglass.min_reason',
    'ops.breakglass.wave_ceiling',
    'ops.breakglass.max_merges_max',
    'ops.backup.keep*',
    'ops.backup.retention*',
)

#: Lists whose every entry ADMITS one thing: what the operator may run as root, and where its login may forward.
NARROWABLE: Final = frozenset({'ops.access.commands', 'ops.access.permit_open'})


def _flat(table: Mapping[str, Any], prefix: str = '') -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in table.items():
        dotted = f'{prefix}{key}'
        if isinstance(value, Mapping):
            out |= _flat(value, f'{dotted}.')
        else:
            out[dotted] = value
    return out


def changes(old: Mapping[str, Any], new: Mapping[str, Any]) -> tuple[str, ...]:
    """Every dotted key added, removed or changed between two parsed configurations, sorted."""
    before, after = _flat(old), _flat(new)
    return tuple(sorted(key for key in before.keys() | after.keys() if before.get(key, ...) != after.get(key, ...)))


def narrowed(old: Mapping[str, Any], new: Mapping[str, Any]) -> frozenset[str]:
    """The :data:`NARROWABLE` lists that only LOST entries from *old* to *new*, so they admit strictly less.

    A lost entry that DENIES (sudoers' ``!``) would admit more, and a list gone whole falls to a default this door does
    not judge: neither is a narrowing.
    """
    before, after = _flat(old), _flat(new)
    found: set[str] = set()
    for key in NARROWABLE & before.keys() & after.keys():
        held, kept = before[key], after[key]
        if not isinstance(held, list) or not isinstance(kept, list) or held == kept:
            continue
        lost = [entry for entry in held if entry not in kept]
        if lost and all(entry in held for entry in kept) and not any(str(entry).startswith('!') for entry in lost):
            found.add(key)
    return frozenset(found)


def boundary(changed: tuple[str, ...], less: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """The keys of *changed* no :data:`ROUTINE` pattern admits, less the :func:`narrowed` ones *less*."""
    return tuple(
        key for key in changed if key not in less and not any(fnmatch.fnmatchcase(key, pattern) for pattern in ROUTINE)
    )

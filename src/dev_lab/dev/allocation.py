"""CONFIG IS ACCESS, A TASK IS ALLOCATION (CONFIG-IS-ACCESS-TASK-IS-ALLOCATION, user ruling 2026-12-07).

hosts-config records only ACCESS facts: which accounts a host can reach, what software it has, whether it can build.
Which host USES which account or software for what is a task allocation, and lives in the task ledger: the task's
``TASK.md`` ``allocations: ["<host>:<what>", ...]``, written by ``task allocate`` (:data:`DOOR`).

* :func:`key_refusals` -- an allocation-shaped key or table (:data:`WORDS`) in a host or family file, one line each
  naming the rule and :data:`DOOR`; :mod:`dev_lab.dev.devschema` and :mod:`dev_lab.ops.configcheck` speak it, and
  skip these keys in their generic "not a declared key" refusal so the door is the one named;
* :func:`slug_refusals` -- a value naming an open task slug;
* :func:`reach_refusal` -- ``task allocate`` asks hosts-config whether the host reaches the account or has the
  software, and is refused naming the reach row to add;
* :func:`main` -- the ``PreToolUse`` hint on the write tools: an edit of a ``hosts/<name>.toml`` gets one line of the
  rule. A path match only: no read, no spawn.

Light by design: :mod:`devschema` is on the hook path, so everything heavier is imported where it is used.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons.log import emit

from dev_lab.dev.vendorseats import seat_rows

if TYPE_CHECKING:
    from typing import TextIO

__all__ = [
    'DOOR',
    'HINT',
    'RULE',
    'WORDS',
    'config_clone',
    'is_allocation_key',
    'is_host_file',
    'key_refusals',
    'main',
    'reach_refusal',
    'reachable',
    'slug_refusals',
]

RULE: Final = 'CONFIG-IS-ACCESS-TASK-IS-ALLOCATION'
#: The one door an allocation goes through.
DOOR: Final = 'python -m dev_lab.dev.task allocate <task> <host> <account|software>'
#: The keys that say "who uses what for what": an allocation, never an access fact. A key is allocation-shaped when
#: it IS one of these words -- a word inside a longer key is not (``in_use`` is availability, ``use_tls`` a transport;
#: measured over hosts-config 2026-12-07), and ``tasks``, the family's ledger binding, is not one.
WORDS: Final = frozenset({
    'use', 'uses', 'used', 'for', 'allocate', 'allocated', 'allocation', 'allocations', 'scenario', 'scenarios',
    'assigned', 'assignment', 'assignments', 'task',
})  # fmt: skip
_WRITING: Final = frozenset({'Write', 'Edit', 'MultiEdit', 'NotebookEdit'})
_HOST_FILE: Final = re.compile(r'(?:^|/)hosts/[^/]+\.toml$')
#: The hint line an edit of a host file gets.
HINT: Final = (
    f'[{RULE}] a hosts-config host file records only ACCESS (accounts it reaches, software it has, whether it '
    f'builds); which host USES which account or software for what is a task allocation: {DOOR}'
)


def is_allocation_key(key: str) -> bool:
    """Whether *key* is allocation-shaped: it is one of :data:`WORDS`."""
    return key.lower() in WORDS


def _refusal(dotted: str) -> str:
    return (
        f'{dotted} is an allocation, not an access fact ({RULE}): hosts-config records which accounts a host '
        f'reaches and what software it has; which host uses them for what is the task`s -- {DOOR}'
    )


def _rows(value: object) -> list[object]:
    """*value* as the rows it holds: a list's items, else itself."""
    return list(cast('list[object]', value)) if isinstance(value, list) else [value]


def _keys(table: Mapping[str, Any], prefix: str = '') -> Iterator[str]:
    for key, value in table.items():
        dotted = f'{prefix}{key}'
        if is_allocation_key(str(key)):
            yield dotted
            continue
        for row in _rows(value):
            if isinstance(row, Mapping):
                yield from _keys(cast('Mapping[str, Any]', row), f'{dotted}.')


def key_refusals(parsed: Mapping[str, Any]) -> list[str]:
    """One refusal per allocation-shaped key or table of a parsed host or family file, outermost only."""
    return [_refusal(dotted) for dotted in _keys(parsed)]


def _strings(table: Mapping[str, Any], prefix: str = '') -> Iterator[tuple[str, str]]:
    for key, value in table.items():
        dotted = f'{prefix}{key}'
        for row in _rows(value):
            if isinstance(row, Mapping):
                yield from _strings(cast('Mapping[str, Any]', row), f'{dotted}.')
            elif isinstance(row, str):
                yield dotted, row


def slug_refusals(parsed: Mapping[str, Any], open_slugs: Iterable[str]) -> list[str]:
    """One refusal per value of a parsed host or family file naming an open task slug (a whole token).

    Only a slug of two or more words is judged: a one-word slug is an ordinary word too (``integrator`` is a role a
    component's ``owner`` names; measured over hosts-config 2026-12-07).
    """
    slugs = sorted({s for s in open_slugs if '-' in s})
    found: list[str] = []
    for dotted, value in _strings(parsed):
        named = [s for s in slugs if re.search(rf'(?<![\w-]){re.escape(s)}(?![\w-])', value)]
        found += [
            f'{dotted} names the open task {slug!r}: a task in hosts-config is an allocation ({RULE}) -- {DOOR}'
            for slug in named
        ]
    return found


def config_clone() -> Path:
    """The hosts-config clone this machine's file renders from (``[devhost] source``); refused naming the door."""
    from lab_commons import config as machineconfig  # noqa: PLC0415

    tables: Mapping[str, Any] = machineconfig.machine()
    source: object = cast('Mapping[str, Any]', tables.get('devhost') or {}).get('source')
    if not source:
        msg = (
            'this machine file names no hosts-config clone ([devhost] source), so no reach can be checked: '
            'python -m dev_lab.dev.devhost render --host <machine> --from <clone> --write'
        )
        raise LookupError(msg)
    return Path(str(source))


def _read(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def _grants(family: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [g for g in family.get('hpc', {}).get('grant', []) if isinstance(g, Mapping)]


def reachable(clone: Path, host: str) -> set[str]:
    """Every account and software *host* reaches by its hosts-config file: accounts, forge logins, vendors, tables.

    An HPC account file reaches itself, its ``[capabilities]`` and its software with seats; a development machine
    reaches each ``[[hpc.grant]]`` account (``<cluster>-<user>``) whose role is in its ``[dev] hpc`` and whose cluster
    is in its ``[dev] hpc_reach``, each forge login (``<login>`` and ``<forge>/<login>``), each vendor or vendor
    sub-feature with seats (:func:`dev_lab.dev.vendorseats.seat_rows`, the rows the render writes), and each
    ``[capabilities]`` row.
    """
    from dev_lab.dev import accounthost  # noqa: PLC0415
    from dev_lab.dev.devdeclared import declared  # noqa: PLC0415

    file, family_file = clone / 'hosts' / f'{host}.toml', clone / 'family.toml'
    parsed, family = _read(file), _read(family_file)
    found = set(parsed.get('capabilities', {}))
    if accounthost.is_account(parsed):
        return found | {host} | set(seat_rows(parsed.get('dev', {}).get('vendors', {})))
    dev = declared(file, family_file)
    roles, clusters = set(dev.get('hpc', [])), set(dev.get('hpc_reach', {}))
    found |= {f'{g.get("cluster")}-{g.get("user")}' for g in _grants(family)
              if g.get('role') in roles and g.get('cluster') in clusters}  # fmt: skip
    forges = cast('Mapping[str, list[object]]', dev.get('forges') or {})
    for forge, logins in forges.items():
        found |= {str(login) for login in logins} | {f'{forge}/{login}' for login in logins}
    return found | set(seat_rows(dev.get('vendors') or {}))


def reach_refusal(clone: Path, host: str, what: str) -> str | None:
    """Why *host* cannot be allocated *what* -- hosts-config does not record the reach -- naming the row to add."""
    file = clone / 'hosts' / f'{host}.toml'
    if not file.is_file():
        return f'{host} has no hosts-config file ({file.as_posix()}): declare the host there before allocating it'
    if what in reachable(clone, host):
        return None
    rel = f'hosts/{host}.toml'
    grant = next((g for g in _grants(_read(clone / 'family.toml'))
                  if f'{g.get("cluster")}-{g.get("user")}' == what), None)  # fmt: skip
    if grant is not None:
        row = (f'{rel} [dev] hpc lists "{grant.get("role")}" and [dev.hpc_reach] {grant.get("cluster")} = "direct" '
               '(or "vpn")')  # fmt: skip
    else:
        row = f'{rel} [dev.vendors.{what}] seats = <n> (software), or [dev] forges a login (an account)'
    return (
        f'{host} does not reach {what} by hosts-config, so the allocation is refused ({RULE}): access is declared '
        f'first, by the reach row {row}'
    )


def is_host_file(file_path: str) -> bool:
    """Whether *file_path* is a hosts-config host file (``.../hosts/<name>.toml``)."""
    return bool(file_path) and _HOST_FILE.search(file_path.replace('\\', '/')) is not None


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """The ``PreToolUse`` hint on the write tools: one line of the rule before a host file is edited; never blocks."""
    del argv
    try:
        payload = json.load(stdin or sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    event = cast('dict[str, Any]', payload)
    tool_input: object = event.get('tool_input')
    if event.get('tool_name') not in _WRITING or not isinstance(tool_input, dict):
        return 0
    target = str(cast('dict[str, Any]', tool_input).get('file_path') or '')
    if is_host_file(target):
        emit(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': HINT}}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

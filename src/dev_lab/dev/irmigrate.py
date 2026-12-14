"""THE ONE MIGRATE DOOR: ``python -m dev_lab.dev.irschema migrate <path>...``.

It rewrites stored IR records at the current version, once (``FORMATS-MIGRATE-ONCE``; ``docs-src/dev/ir-schema.md``,
"Reading and migration").

The door is generic; the steps are the repo's. ``[tool.dev_lab.ir_schema] migrations`` names a module whose
``MIGRATIONS: dict[int | str, Callable[[str, dict], dict]]`` maps a compatibility EPOCH to the function turning a
value of that epoch into the next: ``"0.m"`` turns a ``0.m`` value into ``0.m+1`` (below 1.0.0 a breaking change
steps MINOR, D221), and the int ``k`` a MAJOR-``k`` value into MAJOR ``k + 1`` -- ``0`` being the 0.x series into
1.0.0 (the MAJOR opt-in), taken after every ``"0.m"`` step the module registers. The door chains the steps, rebuilds
the record through its generated class (so the migrated value is validated like any other) and writes the envelope
back at the current version.

``renumbered`` (``irschema migrate --renumbered-from X.Y.Z``, PROPOSED, D221) is the ONE-TIME re-stamp of a version
series that was renumbered (a consumer's 1.0.0 became 0.1.0): a record holding exactly that version is rewritten at
the current one with no step, its value validated through its class (FORMATS-MIGRATE-ONCE).
"""

from __future__ import annotations

import importlib
import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from pathlib import Path

    from dev_lab.dev.irmodel import IR

__all__ = ['migrate']


def _refusal(path: Path, what: str, door: str) -> str:
    return f'IR-NO-MIGRATION: {path}: {what} -- {door}'


def _chain(have: str, want: tuple[int, int, int], keys: Collection[int | str]) -> list[int | str] | None:
    """The step keys from version *have* to *want*, oldest first; ``None`` when *have* is newer."""
    (major, minor), (to_major, to_minor) = (int(part) for part in have.split('.')[:2]), want[:2]
    if (major, minor if major == 0 else 0) > (to_major, to_minor if to_major == 0 else 0):
        return None
    if major == 0 and to_major == 0:
        return [f'0.{m}' for m in range(minor, to_minor)]
    chain: list[int | str] = []
    if major == 0:  # the "0.m" steps the module registers, then the opt-in step 0 into 1.0.0
        while f'0.{minor}' in keys:
            chain.append(f'0.{minor}')
            minor += 1
    return [*chain, *range(major, to_major)]


def migrate(ir: IR, path: Path, renumbered: str = '') -> str | None:
    """Rewrite *path* at the current version; ``None`` on success, else the refusal line naming its door.

    *renumbered*: a record holding exactly that version is re-stamped at the current one with no step.
    """
    stored = json.loads(path.read_bytes())
    name, version, value = stored['record'], stored['schema_version'], stored['value']
    module, record = name.split('.')
    if module not in ir.modules or record not in ir.modules[module].records:
        return _refusal(path, f'holds {name}, which this repo does not declare', 'migrate it in the repo that owns it')
    declared = ir.declaration.migrations
    steps: dict[int | str, Callable[[str, dict[str, Any]], dict[str, Any]]] = (
        importlib.import_module(declared).MIGRATIONS if declared else {}
    )
    chain = [] if renumbered and version == renumbered else _chain(version, ir.declaration.version, steps)
    if chain is None:
        door = f'regenerate; or, for a renumbered series, re-stamp it once: --renumbered-from {version}'
        return _refusal(path, f'schema_version {version} is newer than {ir.declaration.version_text}', door)
    if chain and not declared:
        door = 'declare [tool.dev_lab.ir_schema] migrations = "<module>" holding MIGRATIONS'
        return _refusal(path, 'no migrations module is declared', door)
    for epoch in chain:
        if epoch not in steps:
            door = f'add MIGRATIONS[{epoch!r}] to {ir.declaration.migrations}'
            return _refusal(path, f'no step from epoch {epoch} to the next', door)
        value = steps[epoch](name, value)
    package = ir.declaration.package
    importlib.import_module(f'{package}._ir_{module}')  # registers its classes
    cls = importlib.import_module(f'{package}._ir_runtime').REGISTRY[name]
    cls.from_json(json.dumps(value).encode()).dump(path)
    return None

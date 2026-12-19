"""Where each declared vendor is installed on THIS machine, and what kind of install it is.

Split from :mod:`dev_lab.dev.devhost`, whose ``detect`` verb is :func:`report`: the host-file lines to paste.

Candidates come from two places, searched in order: :data:`LAYOUTS`, the install layouts the toolchain knows by
their marker file (a managed tools home, a vendor's fixed root), then the family's ``[dev.detect]`` glob patterns.
A vendor's first live layout is its home. A ``retired`` layout that is present is reported as retired and never
emits a row. Each declared vendor not found is named with the paths searched for it, so one hit never hides a miss.
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from lab_commons import home, log

from dev_lab.dev import familyrepos
from dev_lab.dev._machinefile import render_value

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ['LAYOUTS', 'MANAGED_RECORD', 'Found', 'Layout', 'detect', 'report', 'scan']

MANAGED_RECORD = 'installed.json'  # lab_commons.tools.managed.RECORD: the record a managed install writes


@dataclass(frozen=True)
class Layout:
    """A known install layout, proved by a marker file inside its root.

    ``{tools}`` in the root is the machine's managed tool root (:func:`lab_commons.home.tools`) and ``{drive}``
    the system drive; ``retired`` marks a kind the toolchain no longer accepts.
    """

    root: str
    marker: str
    kind: str
    retired: bool = False


LAYOUTS: Mapping[str, tuple[Layout, ...]] = {
    'femm': (
        Layout('{tools}/femm', MANAGED_RECORD, 'FEMM 5 (managed)'),
        Layout('{drive}/femm-qt', 'bin/femm_headless.exe', 'FEMM 5 (Qt)'),
        Layout('{drive}/femm42', 'bin/femm.exe', 'FEMM 4.2', retired=True),
    ),
}


@dataclass(frozen=True)
class Found:
    """One vendor install found on this machine."""

    vendor: str
    home: str
    kind: str
    version: str = ''
    retired: bool = False


def _matches(pattern: str) -> list[Path]:
    anchored = Path(pattern).expanduser()
    return list(Path(anchored.anchor).glob(str(anchored.relative_to(anchored.anchor))))


def _version(root: Path, marker: str) -> str:
    """The version a managed install recorded; a vendor root records none."""
    if marker != MANAGED_RECORD:
        return ''
    record: dict[str, object] = json.loads((root / marker).read_text(encoding='utf-8'))
    return str(record.get('version', ''))


def detect(patterns: Mapping[str, list[str]]) -> dict[str, str]:
    """Each vendor's install home on THIS machine: the last (newest-named) directory its patterns match."""
    found: dict[str, str] = {}
    for name, globs in patterns.items():
        hits = sorted({hit for pattern in globs for hit in _matches(pattern) if hit.is_dir()})
        if hits:
            found[name] = hits[-1].as_posix()
    return found


def _layouts(vendor: str, layouts: tuple[Layout, ...], tools: str, drive: str) -> tuple[list[Found], list[str]]:
    found: list[Found] = []
    searched: list[str] = []
    for layout in layouts:
        root = Path(layout.root.format(tools=tools, drive=drive))
        searched.append((root / layout.marker).as_posix())
        live = any(not hit.retired for hit in found)
        if (root / layout.marker).is_file() and (layout.retired or not live):
            found.append(Found(vendor, root.as_posix(), layout.kind, _version(root, layout.marker), layout.retired))
    return found, searched


def scan(
    patterns: Mapping[str, list[str]],
    *,
    layouts: Mapping[str, tuple[Layout, ...]] | None = None,
    tools: Path | None = None,
    drive: str = 'C:',
) -> tuple[list[Found], list[str]]:
    """Every install found and every path searched.

    Per vendor: its first live layout, else its newest pattern match, plus each retired layout present.
    """
    layouts = LAYOUTS if layouts is None else layouts
    tool_root = (tools or home.tools()).as_posix()
    found: list[Found] = []
    searched: list[str] = []
    for vendor in dict.fromkeys([*layouts, *patterns]):
        hits, paths = _layouts(vendor, layouts.get(vendor, ()), tool_root, drive)
        globs = patterns.get(vendor, [])
        searched += [*paths, *globs]
        if not any(not hit.retired for hit in hits) and (home_dir := detect({vendor: globs}).get(vendor)):
            hits.insert(0, Found(vendor, home_dir, 'family pattern'))
        found += hits
    return found, searched


def report(source: Path | None) -> int:
    """Print the ``[dev.vendors.<name>] home`` lines for what :func:`scan` finds; 2 with no source."""
    if source is None:
        log.emit(
            "refused: detect needs --from <the config source's checkout> (no [devhost] in the machine file): "
            'clone the config source as a family repo and set its path -- ' + familyrepos.SET_DOOR,
            err=True,
        )
        return 2
    family = tomllib.loads((source / 'family.toml').read_text(encoding='utf-8'))
    found, searched = scan(family.get('dev', {}).get('detect', {}))
    for hit in found:
        what = f'{hit.kind} {hit.version}'.strip()
        if hit.retired:
            log.emit(f'# {hit.vendor}: {what} at {hit.home} is RETIRED -- no row; install the current kind')
        else:
            log.emit(f'# {hit.vendor}: {what}\n[dev.vendors.{hit.vendor}]\nhome = {render_value(hit.home)}\n')
    if all(hit.retired for hit in found):
        log.emit('no vendor install found on this machine; searched: ' + ', '.join(searched))
        return 0
    patterns = family.get('dev', {}).get('detect', {})
    live = {hit.vendor for hit in found if not hit.retired}
    for vendor in dict.fromkeys([*LAYOUTS, *patterns]):
        if vendor not in live:
            paths = [
                *(f'{layout.root}/{layout.marker}' for layout in LAYOUTS.get(vendor, ())),
                *patterns.get(vendor, []),
            ]
            log.emit(f'# {vendor}: NOT FOUND on this machine; searched: ' + ', '.join(paths))
    return 0

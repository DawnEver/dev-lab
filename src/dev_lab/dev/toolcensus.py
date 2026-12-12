"""THE TOOL CENSUS -- what third-party tools THIS seat really has, measured, beside what its machine file declares.

``forge serve`` probes tools only on a serving host, and a workstation never ticks, so a seat had no production
entry point that measured it. ``python -m dev_lab.dev.toolcensus [--json] [--post]`` is that door:

- every tool of :data:`lab_commons.compute.toolchecks.CHECKS` is probed fresh through
  :func:`lab_commons.compute.presence.probe` (find, version, smoke, each with its evidence) -- under the machine's
  declared ``[dev.vendors.<tool>] home`` when it declares one and the check can look within a home;
- the declarations are the rendered machine file's ``[capabilities.*]`` and the host file's ``[dev.vendors.*]``
  (:func:`dev_lab.dev.devdeclared.this_machine`);
- the DIFF names what is declared but not present, what is present but not declared, and each declared seat count
  beside the evidence -- the facts a consented hosts-config change corrects.

``--post`` writes this host's card on the repo's hosts issue, one comment per host edited in place
(:func:`dev_lab.dev.forgehosts.publish`). A census card CLAIMS NOTHING: it supplies nothing, serves only parts
needing a resource and withholds every tool, and it goes stale after its first period like any card that stops
ticking -- so no scheduler reads a workstation as serving.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from lab_commons.compute.presence import Presence, probe
from lab_commons.compute.serves import NEEDS_A_RESOURCE
from lab_commons.compute.toolchecks import CHECKS, Check
from lab_commons.config import section
from lab_commons.log import emit

from dev_lab.dev.devdeclared import this_machine
from dev_lab.dev.forgeclaim import forge_now
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehosts import HostCard, publish, this_host
from dev_lab.dev.forgepulls import ListingIncomplete
from dev_lab.dev.hostsissue import HostsIssueLost
from dev_lab.dev.partrows import this_platform

__all__ = ['Census', 'Declared', 'card', 'declarations', 'main', 'measure']

#: The machine file's markers: a capability that is a role of the box, not a third-party tool.
MARKERS: Final = frozenset({'workstation'})


@dataclass(frozen=True)
class Declared:
    """One tool as this machine declares it: its seat count (``None``: no ``[capabilities]`` row) and vendor home."""

    seats: int | str | None = None
    home: str | None = None


def declarations(capabilities: Mapping[str, Any], vendors: Mapping[str, Any]) -> dict[str, Declared]:
    """``{tool: Declared}`` over every ``[capabilities.<tool>]`` (markers aside) and ``[dev.vendors.<tool>]``."""
    names = sorted((set(capabilities) - MARKERS) | set(vendors))
    out: dict[str, Declared] = {}
    for name in names:
        row: Mapping[str, Any] | None = capabilities.get(name)
        vendor: Mapping[str, Any] = vendors.get(name) or {}
        seats: int | str | None = None if row is None else row.get('seats', 1)
        home: object = vendor.get('home')
        out[name] = Declared(seats, home if isinstance(home, str) else None)
    return out


def _rooted(check: Check, home: str | None) -> Check:
    """*check*, finding where it searches, else under the declared *home* when the check can look within one."""
    if home is None or check.within is None:
        return check
    within, find = check.within, check.find
    return Check(lambda: find() or within(Path(home)), check.version, check.smoke, check.heavy, within)


def measure(checks: Mapping[str, Check], declared: Mapping[str, Declared], *, now: datetime) -> dict[str, Presence]:
    """Every checked tool probed fresh now (no cache), each with the evidence it rests on."""
    return {
        tool: probe(tool, _rooted(check, declared.get(tool, Declared()).home), None, now=now)
        for tool, check in sorted(checks.items())
    }


@dataclass(frozen=True)
class Census:
    """What this machine declares, and what the probe found."""

    declared: Mapping[str, Declared]
    found: Mapping[str, Presence]

    def declared_absent(self) -> tuple[str, ...]:
        """Declared, checked, and not present."""
        return tuple(t for t in sorted(self.declared) if t in self.found and not self.found[t].present)

    def present_undeclared(self) -> tuple[str, ...]:
        """Present, and declared nowhere on this machine."""
        return tuple(t for t, one in sorted(self.found.items()) if one.present and t not in self.declared)

    def unchecked(self) -> tuple[str, ...]:
        """Declared with no check to measure it."""
        return tuple(t for t in sorted(self.declared) if t not in self.found)

    def stale_homes(self) -> tuple[str, ...]:
        """A declared ``[dev.vendors.<tool>] home`` the probe found the tool outside of, or not at all."""
        out: list[str] = []
        for tool, one in sorted(self.declared.items()):
            found = self.found.get(tool)
            if one.home is None or found is None:
                continue
            where = found.location
            if where is None or not where.is_relative_to(Path(one.home)):
                out.append(f'{tool} home {one.home} (found: {where or "nothing"})')
        return tuple(out)

    def seats(self) -> tuple[tuple[str, str, str], ...]:
        """``(tool, declared seats, the evidence: its version or absent)`` per declared seat count."""
        rows: list[tuple[str, str, str]] = []
        for tool, one in sorted(self.declared.items()):
            if one.seats is None:
                continue
            found = self.found.get(tool)
            evidence = 'unchecked' if found is None else (found.version or 'present') if found.present else 'absent'
            rows.append((tool, str(one.seats), evidence))
        return tuple(rows)

    def json(self) -> dict[str, Any]:
        """The census as one JSON object: the probe's rows and the diff."""
        return {
            'tools': {tool: one.row() for tool, one in self.found.items()},
            'declared': {t: {'seats': d.seats, 'home': d.home} for t, d in self.declared.items()},
            'declared_absent': list(self.declared_absent()),
            'present_undeclared': list(self.present_undeclared()),
            'unchecked': list(self.unchecked()),
            'stale_homes': list(self.stale_homes()),
            'seats': [list(row) for row in self.seats()],
        }

    def text(self) -> str:
        """A table a human reads, then the diff."""
        lines = [f'{"tool":<10} {"found":<6} {"version":<14} {"declared":<16} where / why']
        for tool, one in sorted(self.found.items()):
            mine = self.declared.get(tool)
            said = '-' if mine is None else f'seats={mine.seats}' if mine.seats is not None else 'home'
            last = one.evidence[-1] if one.evidence else None
            why = str(one.location) if one.present else (f'{last.source}: {last.value}' if last else '')
            lines.append(f'{tool:<10} {"yes" if one.present else "no":<6} {one.version or "-":<14} {said:<16} {why}')
        lines += [
            '',
            f'declared but not present: {", ".join(self.declared_absent()) or "none"}',
            f'present but not declared: {", ".join(self.present_undeclared()) or "none"}',
            f'declared with no check: {", ".join(self.unchecked()) or "none"}',
            f'vendor home not where the tool is: {"; ".join(self.stale_homes()) or "none"}',
            'declared seats vs evidence: ' + ('; '.join(f'{t} {s} seats -> {e}' for t, s, e in self.seats()) or 'none'),
        ]
        return '\n'.join(lines)


def card(census: Census, *, host: str, login: str, platform: str, ticked: str) -> HostCard:
    """The census card of one host: the probe's rows and the diff, claiming nothing (the module docstring)."""
    diff = {k: v for k, v in census.json().items() if k != 'tools'}
    return HostCard(
        host=host,
        login=login,
        platform=platform,
        ticked=ticked,
        tools={tool: one.row() for tool, one in census.found.items()},
        facts={'census': diff},
        serves=NEEDS_A_RESOURCE,
        withholds=tuple(sorted(set(census.found) | set(census.declared))),
    )


def _read() -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """The ``[capabilities]`` of this machine and its host file's ``[dev.vendors]``."""
    return section('capabilities'), this_machine().get('vendors', {})


def _post(census: Census) -> str:
    """Publish *census* as this host's card on the hosts issue of the repo at the working directory."""
    try:
        client = client_for(Path.cwd())
        built = card(
            census,
            host=this_host(),
            login=client.whoami(),
            platform=this_platform(),
            ticked=forge_now(client).isoformat(),
        )
        return publish(client, built)
    except (ForgeCallFailed, ListingIncomplete, HostsIssueLost, OSError) as failed:
        return f'NOT published (run from a checkout whose origin is the forge, network via the retry door): {failed}'


def main(
    argv: Sequence[str] | None = None,
    *,
    read: Callable[[], tuple[Mapping[str, Any], Mapping[str, Any]]] = _read,
    checks: Mapping[str, Check] = CHECKS,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    post: Callable[[Census], str] = _post,
) -> int:
    """Probe every checked tool here, print the census and its diff; ``--post`` writes this host's card."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.toolcensus', description=main.__doc__)
    parser.add_argument('--json', action='store_true', help='print the census as JSON')
    parser.add_argument('--post', action='store_true', help="edit this host's card on the repo's hosts issue")
    args = parser.parse_args(argv)
    capabilities, vendors = read()
    declared = declarations(capabilities, vendors)
    census = Census(declared, measure(checks, declared, now=now()))
    emit(json.dumps(census.json(), indent=1) if args.json else census.text())
    if args.post:
        emit(f'[toolcensus] host card {post(census)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

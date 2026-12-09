"""WHICH WORKSTATION IS THE FORGE HOST: the synced registry's ``roles``, read for this machine.

ONE PLACE says which workstation is the forge host (user ruling 2026-10-22): the JMAG Job System's synced registry.
It is FOUND, never declared (user ruling 2026-12-06): :func:`located` reads ``Sync/workstation/jmag-job-system/
hosts.json`` under this user's OneDrive sync root, the root the OneDrive client exports as ``OneDriveCommercial``,
``OneDrive`` or ``OneDriveConsumer``. :mod:`dev_lab.dev.workstation` refuses to deploy without the ``forge`` role,
and :mod:`dev_lab.dev.automode` reads the same file for its fleet facts.
"""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Final

__all__ = ['FORGE_ROLE', 'LAYOUT', 'ONEDRIVE_ROOTS', 'NoRegistry', 'forge_refusal', 'located', 'this_computer']

#: Where the JMAG Job System keeps its registry inside the OneDrive sync root.
LAYOUT: Final = ('Sync', 'workstation', 'jmag-job-system', 'hosts.json')
#: The variables the OneDrive client sets to its sync root, the work account's first.
ONEDRIVE_ROOTS: Final = ('OneDriveCommercial', 'OneDrive', 'OneDriveConsumer')
#: The registry role that makes a workstation the forge host (user ruling 2026-10-22: one host alone).
FORGE_ROLE: Final = 'forge'


class NoRegistry(ValueError):
    """No workstation registry is found here, so whether this machine is the forge host is unknown."""


def located(environ: Mapping[str, str] | None = None) -> Path:
    """The synced ``hosts.json``: :data:`LAYOUT` under the first OneDrive root (:data:`ONEDRIVE_ROOTS`) holding it.

    Raises:
        NoRegistry: no OneDrive root is set, or none holds the registry -- naming every place looked and the door.

    """
    env = os.environ if environ is None else environ
    roots = [Path(env[name]) for name in ONEDRIVE_ROOTS if env.get(name)]
    for root in roots:
        if (registry := root.joinpath(*LAYOUT)).is_file():
            return registry
    where = '/'.join(LAYOUT)
    looked = ', '.join(root.joinpath(*LAYOUT).as_posix() for root in roots)
    cause = (
        f'no OneDrive root holds {where} (looked: {looked})'
        if roots
        else (f'no OneDrive sync root on this machine ({", ".join(ONEDRIVE_ROOTS)} unset)')
    )
    msg = (
        f'the JMAG Job System registry is not found: {cause}; sign this user in to OneDrive and sync the shared '
        f'Sync/workstation folder so {where} lands under its root -- the registry is found, never declared'
    )
    raise NoRegistry(msg)


def this_computer() -> str:
    """The OS name of this machine: ``COMPUTERNAME``, else the host name."""
    return os.environ.get('COMPUTERNAME') or socket.gethostname()


def forge_refusal(computer: str) -> str | None:
    """``None`` when the registry gives *computer* the ``forge`` role; else why it may not deploy.

    This machine's entry is the one whose ``computer`` (the OS name, ``COMPUTERNAME``) equals *computer*,
    case-insensitively, else the one whose ``name`` does -- ``computer`` first because it is read off the
    machine, ``name`` a label. A registry not found raises :class:`NoRegistry` (:func:`located`): a workstation
    never deploys by omission.
    """
    registry = located()
    try:
        hosts = json.loads(registry.read_text(encoding='utf-8-sig'))['hosts']
    except (OSError, ValueError, KeyError, TypeError) as bad:
        return f'registry {registry} unreadable ({bad}); not deploying until it reads'
    key = computer.casefold()
    entry = next((h for h in hosts if str(h.get('computer', '')).casefold() == key), None) or next(
        (h for h in hosts if str(h.get('name', '')).casefold() == key), None
    )
    if entry is None:
        return f'no entry for computer {computer!r} in {registry}; add one with role "{FORGE_ROLE}" to deploy'
    roles = list(entry.get('roles') or [])
    if FORGE_ROLE in roles:
        return None
    return f'{registry} roles of {entry.get("name")}: {roles}; add "{FORGE_ROLE}" to deploy'

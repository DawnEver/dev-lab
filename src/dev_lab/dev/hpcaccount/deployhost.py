"""Which node may run an account's ``deploy`` -- the host check :mod:`~dev_lab.dev.hpcaccount.deploy` runs first.

One declaration covers every login node (user 2026-12-05): an account naming no ``[deploy] host`` deploys from
whichever of its grant's login hosts (:func:`~dev_lab.dev.hpcaccount.grantslice.login_hosts`) the probe picked, its
cron included -- the home is shared, and the tick's owner stamp (:mod:`~dev_lab.dev.hpcaccount.cronowner`) keeps a
second node's line from running it twice. A host still declared (during the move) pins a serving account to it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from dev_lab.dev.hpcaccount.grantslice import login_hosts
from dev_lab.dev.hpcaccount.spec import Deployment

__all__ = ['host_refusal']


def host_refusal(spec: Deployment, path: Path, short: str, *, serves: bool, table: Mapping[str, Any] | None) -> str:
    """Why this node may not run *spec*'s deploy (``''``: it may).

    A serving account is pinned to ONE node, because cron is per node. An account that never serves installs no
    cron line, so any of its grant's login hosts -- an alias round-robining over several nodes too -- is its host.
    """
    if short == spec.host:
        return ''
    if not spec.host:
        hosts = {login.split('.', 1)[0] for login in login_hosts(path, table)}
        if short in hosts:
            return ''
        return f'this node ({short}) is not a login host of the grant {sorted(hosts)}; deploy from one of those'
    if not serves:
        hosts = login_hosts(path, table)
        if spec.host in hosts:
            return ''
        return (
            f'[deploy] host {spec.host} ({path}) is neither this node ({short}) nor a login host of the grant '
            f'{sorted(hosts)}; a {spec.role} account installs no cron, so declare --host as one of those'
        )
    return (
        f'this account serves from {spec.host} ([deploy] host in {path}); this is {short}. '
        f'cron is per node: ssh to {spec.host} and run it there.'
    )

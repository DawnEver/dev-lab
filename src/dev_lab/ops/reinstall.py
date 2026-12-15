"""THE CONSENTED REINSTALL: ``config tick`` runs each delivered ``ops.install`` ticket ONCE, and records how it went.

User ruling 2026-11-27: a workstation triggers a manual ``ops install`` of the forge host's role files without ssh.
The client (``python -m dev_lab.dev.forgehost reinstall``) grants an ``ops.install`` credential with the user's code
and delivers it to the issuer's inbox (:mod:`dev_lab.ops.consent.inbox`); this host's root ``config tick`` timer --
already rendered by ``install``, so adopting this needs no new unit -- drains the inbox AFTER its own routine config
apply (:func:`dev_lab.ops.configverbs.tick`), so the install renders the freshest applied file.

Each ticket is redeemed first (:func:`dev_lab.ops.consent.client.redeem`: verified offline, its ONE use registered in
the ledger), so a replayed or planted ticket is refused and never installs; then ``install`` runs, and the outcome
(exit, reason, time) is settled beside the ticket, where the client's ``--status`` reads it, and alerted.
A boundary change to the host's config still needs its own ``ops.config`` consent: a reinstall renders what is
applied, it never applies a parked change.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from lab_commons.log import emit

from dev_lab.ops.config import OpsConfig
from dev_lab.ops.consent.client import Register, redeem
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.inbox import folder, pending, settle
from dev_lab.ops.consentverbs import ends

__all__ = ['ACTION', 'drain', 'drain_verb']

#: The consent action of one reinstall (:mod:`dev_lab.ops.consent.actions`).
ACTION: Final = 'ops.install'

#: Raise one alert ``(title, detail)`` through the host's channels.
type Alert = Callable[[str, str], object]
#: Run ``ops install`` on the applied file; its exit code.
type Install = Callable[[], int]


def drain(
    inbox: Path, *, key: Ed25519PublicKey, register: Register, now: Callable[[], float], install: Install,
    alert: Alert,
) -> int:  # fmt: skip
    """Run every pending ticket of *inbox* once; 0 all installed or none, 2 one refused, 1 one install failed."""
    worst = 0
    for ticket in pending(inbox):
        at = datetime.fromtimestamp(now(), UTC).isoformat(timespec='seconds')
        try:
            granted = redeem(json.loads(ticket.read_text(encoding='utf-8')), action=ACTION, subject=None, key=key,
                             register=register, now=now())  # fmt: skip
        except (ConsentRefused, ValueError) as refused:
            settle(ticket, {'exit': 2, 'outcome': f'refused: {refused}', 'at': at})
            emit(f'[ops reinstall] {ticket.stem} refused: {refused}', err=True)
            alert('reinstall REFUSED', f'{ticket.stem}: {refused}')
            worst = max(worst, 2)
            continue
        emit(f'[ops reinstall] {granted.id} ({granted.subject}): ops install')
        status = install()
        outcome = 'installed' if status == 0 else f'ops install exited {status}'
        settle(ticket, {'exit': status, 'outcome': outcome, 'reason': granted.subject, 'at': at})
        alert('reinstall done' if status == 0 else 'reinstall FAILED', f'{granted.id} ({granted.subject}): {outcome}')
        worst = max(worst, 0 if status == 0 else 1)
    return worst


def drain_verb(config: OpsConfig, *, alert: Alert, install: Install) -> int:
    """Drain this host's inbox when it is the consent issuer; a host that is not holds none (0)."""
    if config.consent is None:
        return 0
    try:
        key, register = ends(config, alert=alert)
    except ConsentRefused as refused:
        emit(f'[ops reinstall] refused: {refused}', err=True)
        alert('reinstall REFUSED', str(refused))
        return 2
    return drain(folder(Path(config.consent.state)), key=key, register=register, now=time.time, install=install,
                 alert=alert)  # fmt: skip

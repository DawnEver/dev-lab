"""``ops consent serve|enroll|keygen|ready``: the consent issuer's verbs, and the readiness every verifier answers.

Split out of :mod:`dev_lab.ops.__main__` (2026-11-11, MODULE-SIZE-ALARM), as :mod:`dev_lab.ops.configverbs` was:
the issuer's rules live in :mod:`dev_lab.ops.consent`; this module builds the issuer from a host's ``[ops.consent]``
and routes the verbs. ``ready`` is asked BEFORE a code is spent (:mod:`dev_lab.dev.planrun`): whether a consented
verb on this host could verify a credential and register its use.
"""

from __future__ import annotations

import getpass
import json
import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import lab_commons.launch as _door
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from lab_commons.log import emit

from dev_lab.ops import sshca, totp
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.consent import serve
from dev_lab.ops.consent.client import Register, public_key, remote_register
from dev_lab.ops.consent.credential import ConsentRefused, public_text
from dev_lab.ops.consent.issuer import LEDGER, Issuer, keygen
from dev_lab.ops.consent.tap import TapDoor, bot_api
from dev_lab.ops.consentrole import Consent, SshCa
from dev_lab.supervise.alertlevel import CONSENT_LOCKOUT, CONSENT_LOCKOUT_SOLICITED

__all__ = ['CONSENT', 'IN_FLIGHT_S', 'LOCKED_OUT', 'VERBS', 'issuer', 'ready', 'routed', 'run', 'solicited', 'tap_door',
           'visible']  # fmt: skip

#: Every ``ops consent`` verb.
VERBS = ('serve', 'enroll', 'keygen', 'ca-keygen', 'ready')

#: Raise one alert ``(title, detail)`` through the host's channels.
type Alert = Callable[[str, str], object]
#: Route one alert ``(kind, title, detail)`` by its kind's level (:mod:`dev_lab.supervise.alertlevel`).
type Route = Callable[[str, str, str], object]

#: The title of the lockout's alert, which :func:`routed` gives its own kind.
LOCKED_OUT = 'consent LOCKED OUT'
#: The kind of every other consent alert: the daily digest.
CONSENT = 'consent'
#: How recent a grant must be for the user to be counted as at work on this issuer.
IN_FLIGHT_S = 15 * 60


def solicited(state: Path, now: float) -> bool:
    """Whether a consent grant of the user is IN FLIGHT on the issuer under *state*.

    In flight: a tap request still undecided inside its window (``<state>/tap/<nonce>.json``), or a grant the ledger
    recorded within :data:`IN_FLIGHT_S`. A lockout then is the user mistyping, not someone else guessing.
    """
    for record in sorted((state / 'tap').glob('*.json')) if (state / 'tap').is_dir() else []:
        try:
            found = json.loads(record.read_text(encoding='utf-8'))
        except OSError, ValueError:
            continue
        tap = cast('dict[str, Any]', found) if isinstance(found, dict) else {'decision': 'unreadable'}
        if tap.get('decision') is None and float(tap.get('expires', 0)) > now:
            return True
    ledger = state / LEDGER
    lines = ledger.read_text(encoding='utf-8').splitlines() if ledger.is_file() else []
    return any(
        event.get('event') == 'granted' and float(event.get('issued', 0)) >= now - IN_FLIGHT_S
        for event in map(json.loads, filter(None, lines))
    )


def routed(config: OpsConfig, route: Route) -> Alert:
    """*route* as an :data:`Alert` of this host's consent issuer: each alert given its kind.

    User ruling, toolchain ledger 2026-12-10: the lockout PAGES only when UNSOLICITED -- no grant of the user in flight
    on the issuer (:func:`solicited`) -- as ``consent-lockout``; while the user is at work it is
    ``consent-lockout-solicited``, told in the daily digest like every other consent alert.
    """

    def said(title: str, detail: str) -> object:
        kind = CONSENT
        if title == LOCKED_OUT and config.consent is not None:
            ours = solicited(Path(config.consent.state), time.time())
            kind = CONSENT_LOCKOUT_SOLICITED if ours else CONSENT_LOCKOUT
        return route(kind, title, detail)

    return said


def issuer(role: Consent, *, alert: Alert, ca: SshCa | None = None) -> Issuer:
    """The issuer *role* declares, signing ssh certificates under *ca* when declared; the lockout's start is alerted."""

    def locked(until: float) -> None:
        when = datetime.fromtimestamp(until, UTC).isoformat(timespec='seconds')
        alert(LOCKED_OUT, f'{role.lockout_after} wrong codes; every code refused until {when}')

    return Issuer(Path(role.totp), Path(role.key), Path(role.state), role.issuer, time.time,
                  role.lockout_after, role.lockout / 60, locked, role.max_grants, ca)  # fmt: skip


def tap_door(role: Consent, found: Issuer) -> TapDoor | None:
    """The Telegram tap door *role* declares over *found*, or ``None`` when it declares no ``telegram_token_file``."""
    if not role.telegram_token_file:
        return None
    return TapDoor(found, bot_api(Path(role.telegram_token_file)), role.telegram_chat, role.telegram_user,
                   role.telegram_window)  # fmt: skip


def ends(config: OpsConfig, *, alert: Alert) -> tuple[Ed25519PublicKey, Register]:
    """The verifier key and the register: the local issuer's, else the issuer's over ssh per ``[ops.consent_client]``.

    Raises:
        ConsentRefused: neither ``[ops.consent]`` nor ``[ops.consent_client]`` is declared, or no key is reachable.

    """
    if config.consent is not None:
        found = issuer(config.consent, alert=alert)
        return found.public(), found.register
    if config.consent_client is None:
        msg = (
            f'{config.path} declares neither [ops.consent] (the issuer) nor [ops.consent_client] '
            'endpoint = "<account>@<issuer host>" (with public_key, identity): no consent can be verified here'
        )
        raise ConsentRefused(msg)  # fmt: skip
    table = config.consent_client.table()
    return public_key(table), remote_register(table)


def visible(key: Path) -> None:
    """Prove the issuer's private *key* is in place by ``stat`` alone: present, a regular file, mode 600 on POSIX.

    ``consent ready`` runs unprivileged (the ops user over ssh), and the key is root 600: OPENING it can only fail
    there, so readiness never reads it -- ``stat`` needs search permission on its directory and nothing more.

    Raises:
        ConsentRefused: the key is missing, not a regular file, open to group/other, or its directory unsearchable.

    """
    try:
        found = key.stat()
    except FileNotFoundError as missing:
        msg = f'issuer key missing: {key}; `ops consent keygen` (as root) makes it'
        raise ConsentRefused(msg) from missing
    except PermissionError as hidden:
        msg = f'issuer key not visible to {getpass.getuser()}: {key}; grant search (o+x) on {key.parent}'
        raise ConsentRefused(msg) from hidden
    if not stat.S_ISREG(found.st_mode):
        msg = f'issuer key is not a regular file: {key}'
        raise ConsentRefused(msg)
    if os.name == 'posix' and found.st_mode & 0o077:
        msg = f'issuer key {key} is mode {stat.S_IMODE(found.st_mode):o}, not 600: chmod 600 it as root'
        raise ConsentRefused(msg)


def ready(config: OpsConfig, *, alert: Alert) -> int:
    """``consent ready``: 0 when a consented verb here could verify AND register; 2 names the blocker.

    At the issuer the private key is only STATTED (:func:`visible`) and the key shown is the PUBLISHED one a client
    verifies against (``[ops.consent_client] public_key``, else the machine file's or the packaged one).
    """
    try:
        if config.consent is None:
            key, _ = ends(config, alert=alert)
        else:
            visible(Path(config.consent.key))
            key = _published(config)
    except ConsentRefused as refused:
        emit(f'refused: {refused}', err=True)
        return 2
    where = 'the local issuer' if config.consent is not None else f'{config.consent_client.endpoint} over ssh'
    shown = 'no published key declared here' if key is None else f'key {public_text(key)[:12]}'
    emit(f'[ops consent] ready: {shown}, uses register at {where}')
    return 0


def _published(config: OpsConfig) -> Ed25519PublicKey | None:
    """The issuer's PUBLISHED key, or None when this host declares none.

    The issuer signs with its private key, so a host that declares no public key is still ready -- requiring it
    deadlocked the config apply that would declare it (forge-a1, 2026-11-12).
    """
    try:
        return public_key(None if config.consent_client is None else config.consent_client.table())
    except ConsentRefused:
        return None


#: How long a ``subject`` read may take on this host.
_DERIVE_S = 120.0


def _derive(config: OpsConfig, argv: Sequence[str]) -> tuple[int, str]:
    """Run this host's ``dev_lab.ops`` *argv* (a ``subject`` read, :func:`.serve.handle` admitted) as this account."""
    words = [sys.executable, '-m', 'dev_lab.ops', '--config', str(config.path), *argv]
    done = _door.run(words, capture_output=True, check=False, timeout=_DERIVE_S, stdin=subprocess.DEVNULL)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace')


def run(config: OpsConfig, verb: str, *, force: bool, alert: Alert, show: Callable[[str], None]) -> int:
    """Route one verb of :data:`VERBS`; *show* displays an enrollment's otpauth URI (as a QR or the bare URI)."""
    if verb == 'ready':
        return ready(config, alert=alert)
    role = config.consent
    if role is None:
        emit(f'[ops] {config.path} enables no [ops.consent]', err=True)
        return 2
    try:
        if verb == 'enroll':
            show(totp.uri(totp.enroll(Path(role.totp), force=force), issuer=role.issuer, account=role.account))
        elif verb == 'ca-keygen':  # the PUBLIC line goes to every host: [ops.ssh_ca] public_key (dev_lab.ops.sshca)
            if config.ssh_ca is None or not config.ssh_ca.key:
                emit(f'[ops] {config.path} declares no [ops.ssh_ca] key = "<path>" for the CA key', err=True)
                return 2
            emit(sshca.public_line(keygen(Path(config.ssh_ca.key), force=force)))
        elif verb == 'keygen':  # the PUBLIC key goes to every verifier: [consent] public_key, or the package
            emit(public_text(keygen(Path(role.key), force=force).public_key()))
        else:
            line = sys.stdin.readline()
            found = issuer(role, alert=alert, ca=config.ssh_ca)
            emit(serve.handle(found, line, derive=lambda argv: _derive(config, argv), tap=tap_door(role, found)))
    except (ConsentRefused, totp.TotpRefused) as refused:
        emit(f'refused: {refused}', err=True)
        return 2
    return 0

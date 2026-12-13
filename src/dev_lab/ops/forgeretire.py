"""``forge account retire --login L`` (PROPOSED 2026-12-12): one forge login disabled, never while a token uses it.

#1922 and the 2026-12-12 break-glass incident: an account was retired by hand while a host's token file still
authenticated as it, and the refusals that followed named nothing. Retiring now goes through this door, consented
like ``account ensure``:

    python -m dev_lab.ops --config C forge account retire --login L --subject              # the plan's subject
    sudo -n python -m dev_lab.ops --config C forge account retire --login L --credential F  # the plan step

* THE GUARD, before the credential is spent (and on the ``--subject`` read as a :data:`STANDING` line): L must be
  dropped from ``[ops.forge.accounts]`` first (the declaration is the one source of who may hold a token), L must
  exist, and ``forge accounts audit --retiring L`` (:func:`dev_lab.ops.forgeaudit.blockers`) must name no token
  file on this host -- a file still L, or one whose login could not be read, refuses it with that evidence and the
  re-place door. The audit sees THIS host's files: run ``forge accounts audit --retiring L`` on every other host
  first; the standing audit (:func:`dev_lab.ops.forgeaudit.findings`) alerts any file left on a disabled login.
* The consent action is :data:`ACTION`, single use; its subject is :meth:`RetireRequest.subject` (L's digest).
* Retiring PROHIBITS L's login on Gitea (``PATCH /admin/users/L``, ``prohibit_login``); nothing is deleted, so the
  account's history stays and ``account ensure`` of a re-declared L finds it. Audited (who, L), never a token.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from lab_commons.log import emit

from dev_lab.dev import harness
from dev_lab.dev.forge import forge_transport
from dev_lab.ops import forgeaudit
from dev_lab.ops.consent.actions import STANDING
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.forgerequests import digest
from dev_lab.ops.giteaadmin import ForgeRefused, GiteaCli, audit, local_api, run_argv

if TYPE_CHECKING:
    from dev_lab.dev.forge import Transport
    from dev_lab.ops.config import OpsConfig
    from dev_lab.ops.forgeaccounts import Redeem
    from dev_lab.ops.forgeaudit import Holding
    from dev_lab.ops.giteaadmin import Forge

__all__ = ['ACTION', 'RetireRequest', 'Retiring', 'retire', 'run', 'standing']

#: The consent action of one ``forge account retire --login L`` (:mod:`dev_lab.ops.consent.actions`).
ACTION: Final = 'ops.forge.retire'


@dataclass(frozen=True)
class RetireRequest:
    """``account retire --login L``."""

    login: str

    def subject(self) -> str:
        """The digest an ``ops.forge.retire`` credential's subject must equal."""
        return digest(ACTION, {'login': self.login})


class Retiring(Protocol):
    """What retiring needs of Gitea; :class:`~dev_lab.ops.giteaadmin.GiteaCli` on a host, a fake in tests."""

    def user_exists(self, login: str) -> bool:
        """Whether *login* is a user."""

    def api(self, method: str, path: str, *, body: Mapping[str, Any] | None = None) -> tuple[int, Any]:
        """One local API call as the site admin."""

    def close(self) -> None:
        """Release what the calls held."""


def standing(role: Forge, gitea: Retiring, login: str, found: list[Holding]) -> None:
    """Refuse retiring *login* as the forge and this host's token files (*found*) stand NOW.

    Raises:
        ForgeRefused: *login* is still declared, is absent, or a token file here is it or unread -- with evidence.

    """
    if login in role.accounts:
        msg = (f'{login} is still declared in [ops.forge.accounts] ({role.accounts[login].get("role")}): drop it '
               'through `ops config apply` first, so nothing re-makes or re-mints it')  # fmt: skip
        raise ForgeRefused(msg)
    if not gitea.user_exists(login):
        msg = f'no login {login} on this forge: nothing to retire'
        raise ForgeRefused(msg)
    if held := forgeaudit.blockers(found, login):
        named = '; '.join(one.line() for one in held)
        msg = f'retiring {login}: a token file on this host still uses it or is unread: {named}; {forgeaudit.DOOR}'
        raise ForgeRefused(msg)


def retire(
    role: Forge, gitea: Retiring, request: RetireRequest, *, found: list[Holding], redeem: Redeem,
    credential: Mapping[str, Any], by: str,
) -> str:  # fmt: skip
    """Prohibit *request*'s login once :func:`standing` passes and the credential consents; what it did.

    Raises:
        ForgeRefused: :func:`standing` refuses, or Gitea did not take the change.

    """
    standing(role, gitea, request.login, found)  # every refusal BEFORE the consent is spent
    redeem(credential, request.subject())
    status, _ = gitea.api('PATCH', f'/admin/users/{request.login}',
                          body={'login_name': request.login, 'source_id': 0, 'prohibit_login': True})  # fmt: skip
    if status != HTTPStatus.OK:
        msg = f'Gitea did not prohibit {request.login} (HTTP {status}); the consent is spent: ask a new one'
        raise ForgeRefused(msg)
    audit(role.log, by, {'action': ACTION, 'login': request.login})
    return f'retired {request.login}: its login is prohibited on this forge'


def _host_admin(role: Forge) -> GiteaCli:
    return GiteaCli(role, run=run_argv, http=local_api)


def run(
    config: OpsConfig, args: argparse.Namespace, redeem_for: Callable[[], Redeem], *,
    admin: Callable[[Forge], Retiring] = _host_admin, transport: Transport = forge_transport,
) -> int:  # fmt: skip
    """``forge account retire``: 0 retired (or its subject said), 2 refused."""
    role = config.forge
    if role is None:
        emit(f'[ops] {config.path} enables no [ops.forge]', err=True)
        return 2
    request = RetireRequest(args.login)
    if not args.subject and not args.credential:
        emit(f'refused: {ACTION} needs --credential (its subject: {request.subject()})', err=True)
        return 2
    gitea = admin(role)
    try:
        found = forgeaudit.holdings(config, transport=transport)
        if args.subject:
            try:
                standing(role, gitea, request.login, found)
            except ForgeRefused as refused:
                emit(f'{STANDING}{refused}')
            emit(request.subject())
            return 0
        granted = json.loads(Path(args.credential).read_text(encoding='utf-8'))
        by = harness.context().sudo_user or 'root'
        emit(f'[ops forge] {retire(role, gitea, request, found=found, redeem=redeem_for(), credential=granted, by=by)}')
    except (ForgeRefused, ConsentRefused, OSError) as refused:
        emit(f'refused: {refused}', err=True)
        return 2
    finally:
        gitea.close()
    return 0

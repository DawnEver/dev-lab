"""``service restart|show``: ONE DECLARED unit restarted as one consented plan step; its state and cause kept.

Gap 2026-12-11: forge-a1's Gitea stalled ~45 min and no ops verb restarted a service -- Gitea restarted only as a
side effect of an ``app.ini`` change (:func:`dev_lab.ops.giteaini.restart`), and the ops account's sudo asks a
password, so the recovery needed the user as root. So:

    python -m dev_lab.ops --config C service show --unit U                          # read-only, no root
    python -m dev_lab.ops --config C service restart --unit U --subject              # the plan's subject: U
    sudo -n python -m dev_lab.ops --config C service restart --unit U --credential F  # the plan step

* The unit must be one this host declares or owns (:func:`dev_lab.ops.servicehealth.declared_units`); another is
  refused BEFORE the credential is spent, and its ``--subject`` read says so on a :data:`STANDING` line.
* The consent action is :data:`ACTION`, single use; its subject is the unit name, so a credential for ``gitea``
  restarts nothing else.
* The output keeps the cause: ``systemctl show`` of :data:`~dev_lab.ops.servicehealth.PROPERTIES` before and after,
  and the read-only diagnosis taken before the restart (:func:`dev_lab.ops.servicehealth.diagnosis`).
* The root door is the ops account's sudoers row rendered from ``[ops.access] commands``
  (:func:`dev_lab.ops.access.files`): ``<python> -m dev_lab.ops --config <C> service restart --unit <U>
  --credential *``, one row per unit, applied through ``config apply`` like every other.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from lab_commons.log import emit

from dev_lab.ops import servicehealth
from dev_lab.ops.config import OpsConfig
from dev_lab.ops.consent.actions import STANDING
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.forgeaccounts import Redeem

__all__ = ['ACTION', 'RestartRefused', 'add_parser', 'restart', 'subject', 'verb']

#: The consent action of one ``service restart --unit U``; subject = U (:mod:`dev_lab.ops.consent.actions`).
ACTION: Final = 'ops.service.restart'


class RestartRefused(ValueError):
    """The unit is not one this host declares: nothing is spent, nothing restarted."""


def _undeclared(config: OpsConfig, unit: str) -> str:
    units = servicehealth.declared_units(config)
    if unit in units:
        return ''
    return (f'{unit} is not a unit this host declares (declared: {", ".join(units) or "none"}); declare it in '
            f'{config.path} ([ops.gitea] service, or a role install renders) through config apply')  # fmt: skip


def subject(config: OpsConfig, unit: str) -> str:
    """The :data:`ACTION` subject: *unit*, after a :data:`STANDING` line when the host would refuse it."""
    refused = _undeclared(config, unit)
    return f'{STANDING}{refused}\n{unit}' if refused else unit


def restart(
    config: OpsConfig,
    unit: str,
    *,
    redeem: Redeem,
    credential: Mapping[str, Any],
    run: servicehealth.Runner = servicehealth.run,
    read: servicehealth.Reader = servicehealth.read_text,
    fetch: servicehealth.Fetcher = servicehealth.fetch_latency,
) -> tuple[int, list[str]]:
    """Restart *unit* under one consent (see the module docstring); the exit code and the lines that keep the cause.

    Raises:
        RestartRefused: *unit* is not declared (nothing spent).
        ConsentRefused: the credential does not consent to *unit* (nothing restarted).

    """
    if refused := _undeclared(config, unit):
        raise RestartRefused(refused)
    redeem(credential, unit)
    lines = [f'before: {servicehealth.shown(servicehealth.state(unit, run))}']
    lines += servicehealth.diagnosis(config, unit, runner=run, reader=read, fetch=fetch)
    code, said = run(['systemctl', 'restart', unit])
    if code != 0:
        lines.append(f'systemctl restart {unit} exited {code}: {said.strip()}')
    lines.append(f'after: {servicehealth.shown(servicehealth.state(unit, run))}')
    return (0 if code == 0 else 1), lines


def add_parser(add: Callable[..., argparse.ArgumentParser]) -> None:
    """``service show|restart --unit U [--credential F | --subject]``, through *add* (the verbs' ``add_parser``)."""
    service = add('service', help='read or restart (one consent) a unit this host declares')
    service.add_argument('action', choices=('show', 'restart'))
    service.add_argument('--unit', required=True, help='the unit: one this host declares (service show lists them)')
    service.add_argument('--credential', default='', help=f'restart: an {ACTION} consent credential file')
    service.add_argument('--subject', action='store_true', help='restart: print the consent subject only')


def verb(config: OpsConfig, args: argparse.Namespace, redeemer: Callable[[], Redeem]) -> int:
    """Route ``service``; *redeemer* builds the redeem of :data:`ACTION` only when a credential is spent."""
    tag = f'[ops service {args.action}]'
    if args.action == 'show':
        units = servicehealth.declared_units(config)
        lines = [f'declared: {", ".join(units) or "none"}']
        lines += servicehealth.diagnosis(config, args.unit, runner=servicehealth.run, reader=servicehealth.read_text,
                                         fetch=servicehealth.fetch_latency)  # fmt: skip
        emit('\n'.join(f'{tag} {line}' for line in lines))
        return 0
    if args.subject:
        emit(subject(config, args.unit))
        return 0
    if not args.credential:
        emit(f'{tag} refused: restart needs --credential (or --subject)', err=True)
        return 2
    try:
        granted = json.loads(Path(args.credential).read_text(encoding='utf-8'))
        code, lines = restart(config, args.unit, redeem=redeemer(), credential=granted)
    except (RestartRefused, ConsentRefused, OSError, ValueError) as refused:
        emit(f'{tag} refused: {refused}', err=True)
        return 2
    emit('\n'.join(f'{tag} {line}' for line in lines), err=code != 0)
    return code

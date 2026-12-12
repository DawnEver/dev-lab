"""``forge accounts audit [--retiring LOGIN]``: which login each declared role's token file on this host is (#1922).

A bot account was retired without anyone checking which account each host's token files authenticate as, so a
service kept presenting a token of the retired login. This reads every ``[ops.<role>.tokens]`` file of every role
in :data:`~dev_lab.ops.forgewho.ROLES` enabled on this host and asks the forge which login it is
(:func:`~dev_lab.ops.forgewho.token_login`): one line per file, ``<host> <role> <file>: login <L>``, never a token.
With ``--retiring L`` it is the guard run before L is disabled or removed: it refuses (exit 2) naming host, file and
role of every file still authenticating as L, and of every file whose login it could not read -- an unread file
cannot be shown not to use L. Read-only, so no consent.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import TYPE_CHECKING

from lab_commons.log import emit

from dev_lab.dev.forge import forge_transport
from dev_lab.ops.forgewho import ROLES, WhoRefused, placement_of, token_login

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from dev_lab.dev.forge import Transport
    from dev_lab.ops.config import OpsConfig

__all__ = ['Holding', 'add_arguments', 'blockers', 'holdings', 'run']


@dataclass(frozen=True)
class Holding:
    """One role's token file for one forge on this host and the login it is (``''`` with *error* when unread)."""

    role: str
    host: str
    path: str
    login: str
    error: str = ''

    def line(self) -> str:
        """What the audit says of this file."""
        said = f'login {self.login}' if not self.error else f'unread ({self.error})'
        return f'{self.host} {self.role} {self.path}: {said}'


def holdings(config: OpsConfig, *, transport: Transport = forge_transport) -> list[Holding]:
    """Every enabled role's token file on this host, each with the login it authenticates as."""
    found: list[Holding] = []
    for role in ROLES:
        placement = placement_of(config, role)
        tokens: Mapping[str, str] = placement.tokens if placement else {}
        for host, path in sorted(tokens.items()):
            try:
                found.append(Holding(role, host, path, token_login(host, path, role=role, transport=transport)))
            except (WhoRefused, OSError) as refused:
                found.append(Holding(role, host, path, '', str(refused)))
    return found


def blockers(found: list[Holding], login: str) -> list[Holding]:
    """The files that forbid retiring *login*: those that are it, and those whose login is unknown."""
    return [one for one in found if one.login == login or one.error]


def add_arguments(audit: argparse.ArgumentParser) -> None:
    """``forge accounts audit [--retiring LOGIN]`` (PROPOSED) on its ``accounts`` parser."""
    audit.add_argument('action', choices=('audit',))
    audit.add_argument('--retiring', default='', metavar='LOGIN', help='refuse while any token file still is LOGIN')


def run(config: OpsConfig, args: argparse.Namespace, *, transport: Transport = forge_transport) -> int:
    """The audit; 0 listed (and LOGIN unused), 2 when a token file still uses the login being retired."""
    found = holdings(config, transport=transport)
    for one in found:
        emit(one.line())
    if not found:
        emit(f'{config.path} places no role token file on this host')
    if args.retiring and (held := blockers(found, args.retiring)):
        emit(f'refused: retiring {args.retiring}: on host {socket.gethostname()} still used by', err=True)
        for one in held:
            emit(f'  {one.line()}', err=True)
        emit('  door: re-place each with a token of its live login (forge token mint --into-role ROLE --rotate), '
             'then audit again', err=True)  # fmt: skip
        return 2
    return 0

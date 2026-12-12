"""``forge accounts audit [--retiring LOGIN]``: which login each declared role's token file on this host is (#1922).

A bot account was retired without anyone checking which account each host's token files authenticate as, so a
service kept presenting a token of the retired login. This reads every token file of every role in
:data:`~dev_lab.ops.forgewho.FILE_ROLES` enabled on this host -- ``[ops.<role>.tokens]``, ``[ops.config] token_file``
(the file that broke three hosts) and the ``[ops.promote] credentials`` store -- asking the forge which login a bare
token is (:func:`~dev_lab.ops.forgewho.token_login`) and reading a store line's login: one line per file (a store:
per line), ``<host> <role> <file>: login <L>``, never a token. With ``--retiring L`` it is the guard run before L is
disabled or removed: it refuses (exit 2) naming host, file and
role of every file still authenticating as L, and of every file whose login it could not read -- an unread file
cannot be shown not to use L. Read-only, so no consent.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import TYPE_CHECKING

from lab_commons.log import emit

from dev_lab.dev.forge import forge_transport
from dev_lab.ops.forgeplace import store_logins
from dev_lab.ops.forgewho import TokenFile, WhoRefused, token_files, token_login

if TYPE_CHECKING:
    import argparse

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


def _logins(one: TokenFile, transport: Transport) -> list[Holding]:
    """What *one* file authenticates as: a bare token asked of its forge, a store line read for its login.

    Raises:
        WhoRefused: the forge refused the token.
        OSError: the file cannot be read.

    """
    if one.form == 'store':
        return [Holding(one.role, host, one.path, login) for host, login in store_logins(one.path)]
    return [Holding(one.role, one.host, one.path, token_login(one.host, one.path, role=one.role, transport=transport))]


def holdings(config: OpsConfig, *, transport: Transport = forge_transport) -> list[Holding]:
    """Every enabled role's token file on this host, each with the login it authenticates as."""
    found: list[Holding] = []
    for one in token_files(config):
        try:
            found.extend(_logins(one, transport))
        except (WhoRefused, OSError) as refused:
            found.append(Holding(one.role, one.host, one.path, '', str(refused)))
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

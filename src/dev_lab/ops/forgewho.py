"""``forge token whoami --role R [--forge HOST]``: which Gitea login a configured token file authenticates as.

A role's token per forge is a root-600 file named in its ``tokens`` table (``[ops.breakglass.tokens]``,
``[ops.probe.tokens]``, ``[ops.judge.tokens]``); nothing records whose token it is, so the login's access cannot be
declared under ``[ops.forge.accounts]``. Run as root through the fixed ``forge *`` sudo line, this reads the file,
asks Gitea ``GET /api/v1/user`` for the login, and ``GET /api/v1/repos/{owner}/{repo}`` for each of the role's repos
on that forge: ``readable`` or ``not readable (<status>)``. Read-only, so no consent. The token is presented to Gitea
and never said: the answer names the login and a sha256 prefix of the token at most.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.config import section
from lab_commons.log import emit

from dev_lab.dev.familymanifest import FAMILY_TABLE
from dev_lab.dev.forge import forge_of_url, forge_transport
from dev_lab.ops.config import Breakglass
from dev_lab.ops.served import family_remotes

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from dev_lab.dev.forge import Transport
    from dev_lab.ops.config import OpsConfig
    from dev_lab.ops.giteaadmin import Forge as GiteaForge
    from dev_lab.ops.judgerole import Judge
    from dev_lab.ops.proberole import Probe

__all__ = [
    'FILE_ROLES',
    'ROLES',
    'Identity',
    'TokenFile',
    'WhoRefused',
    'declared_logins',
    'identity',
    'placement_of',
    'role_file',
    'run',
    'token_files',
    'whoami',
]

#: The ops roles whose config table holds ``repos`` and a ``tokens`` file per forge host.
ROLES: Final = ('breakglass', 'probe', 'judge')
#: Every role whose token file this host holds: :data:`ROLES`, ``[ops.config] token_file`` (a bare token) and
#: ``[ops.promote] credentials`` (a git credential store, one ``https://<login>:<token>@<host>`` line per forge).
FILE_ROLES: Final = (*ROLES, 'config', 'promote')


@dataclass(frozen=True)
class TokenFile:
    """One role's token file on this host: its forge *host* ('' for a store, one per line), *path* and *form*."""

    role: str
    host: str
    path: str
    form: str


class WhoRefused(RuntimeError):
    """The role or forge is not configured, or Gitea refused the token: what was refused, never the value."""


def _get(host: str, path: str, token: str, transport: Transport) -> tuple[int, object]:
    """One authenticated GET on *host*; its status and parsed body (``None`` when it does not parse)."""
    connection = transport(host, 30.0)
    try:
        connection.request('GET', path, headers={'Authorization': f'token {token}', 'Accept': 'application/json'})
        answer = connection.getresponse()
        status, raw = answer.status, answer.read()
    finally:
        connection.close()
    try:
        return status, json.loads(raw or b'null')
    except ValueError:
        return status, None


@dataclass(frozen=True)
class Identity:
    """Who a token is on its forge: its *login* and whether the account is *disabled*, or why it was *refused*."""

    login: str = ''
    disabled: bool = False
    refused: str = ''


def identity(host: str, token: str, *, transport: Transport = forge_transport) -> Identity:
    """Gitea's answer to ``GET /api/v1/user`` for *token* on *host*; the token is presented, never said.

    A disabled account is one Gitea reports ``active: false`` or ``prohibit_login: true``; a token Gitea refuses
    (a deleted or prohibited account, a revoked token) is ``refused`` with the status.

    Raises:
        OSError: *host* could not be reached.

    """
    status, body = _get(host, '/api/v1/user', token, transport)
    if status != HTTPStatus.OK or not isinstance(body, dict):
        return Identity(refused=f'{host} answered GET /api/v1/user with {status}')
    disabled = body.get('active') is False or body.get('prohibit_login') is True
    return Identity(str(body.get('login', '')), disabled=disabled)


def declared_logins(forge: GiteaForge | None, role: str) -> tuple[str, ...] | None:
    """The logins ``[ops.forge.accounts]`` declares that a *role* token file may be; ``None`` when undeclared here.

    A ``breakglass`` file must be a login declared with role ``breakglass``; every other file a declared login.
    ``None`` on a host that carries no ``[ops.forge]``: the declaration is the forge host's, so nothing compares.
    """
    if forge is None:
        return None
    rows = forge.accounts.items()
    return tuple(sorted(login for login, row in rows if role != 'breakglass' or row.get('role') == 'breakglass'))


def _host(tokens: Mapping[str, str], forge: str | None, role: str) -> str:
    """*forge* when *role* holds a token for it, else the one host it holds; refused otherwise."""
    if forge is None and len(tokens) == 1:
        return next(iter(tokens))
    if forge is not None and forge in tokens:
        return forge
    msg = f'[ops.{role}.tokens] holds {sorted(tokens) or "no forge"}; name one with --forge'
    raise WhoRefused(msg)


def _login(host: str, path: str, token: str, role: str, transport: Transport) -> str:
    """The login Gitea on *host* says *token* (read from *path*) is.

    Raises:
        WhoRefused: Gitea refused ``/user``.

    """
    found = identity(host, token, transport=transport)
    if found.refused:
        msg = f'{host} refused the {role} token in {path}: {found.refused}'
        raise WhoRefused(msg)
    return found.login


def whoami(
    tokens: Mapping[str, str], repos: tuple[str, ...], *, role: str, forge: str | None = None,
    transport: Transport = forge_transport,
) -> list[str]:  # fmt: skip
    """The login *role*'s token on *forge* authenticates as, then each of its repos there: readable or not.

    Raises:
        WhoRefused: no token for that forge, or Gitea refused ``/user``.
        OSError: the token file cannot be read.

    """
    host = _host(tokens, forge, role)
    token = Path(tokens[host]).read_text(encoding='utf-8').strip()
    login = _login(host, tokens[host], token, role, transport)
    digest = hashlib.sha256(token.encode('utf-8')).hexdigest()[:8]
    lines = [f'{host}: {role} token (sha256 {digest}) is login {login}']
    for url in repos:
        place = forge_of_url(url)
        if place.host != host:
            continue
        seen, _ = _get(host, f'/api/v1/repos/{place.owner}/{place.repo}', token, transport)
        said = 'readable' if seen == HTTPStatus.OK else f'not readable ({seen})'
        lines.append(f'  {place.owner}/{place.repo}: {said}')
    return lines


def placement_of(config: OpsConfig, role: str) -> Breakglass | Probe | Judge | None:
    """The config table of *role* (one of :data:`ROLES`)."""
    return {'breakglass': config.breakglass, 'probe': config.probe, 'judge': config.judge}[role]


def token_files(config: OpsConfig) -> list[TokenFile]:
    """Every token file of every enabled role in :data:`FILE_ROLES` on this host."""
    found: list[TokenFile] = []
    for role in ROLES:
        placement = placement_of(config, role)
        tokens: Mapping[str, str] = placement.tokens if placement else {}
        found.extend(TokenFile(role, host, path, 'token') for host, path in sorted(tokens.items()))
    if config.config_source is not None:
        source = config.config_source
        found.append(TokenFile('config', forge_of_url(source.source).host, source.token_file, 'token'))
    if config.promote is not None:
        found.append(TokenFile('promote', '', config.promote.credentials, 'store'))
    return found


def role_file(config: OpsConfig, role: str, forge: str | None) -> str:
    """The token file *role* (one of :data:`FILE_ROLES`) holds for *forge* (its one forge when ``None``).

    Raises:
        WhoRefused: the role is not enabled, or holds no file for that forge.

    """
    if role in {'config', 'promote'}:
        held = [one.path for one in token_files(config) if one.role == role]
        if not held:
            msg = f'{config.path} enables no [ops.{role}]'
            raise WhoRefused(msg)
        return held[0]
    placement = placement_of(config, role)
    if placement is None:
        msg = f'{config.path} enables no [ops.{role}]'
        raise WhoRefused(msg)
    return placement.tokens[_host(placement.tokens, forge, role)]


def _repos(placement: Breakglass | Probe | Judge) -> tuple[str, ...]:
    """The role's repos: break-glass's derive from the family layer's ``[family_repos]`` (user ruling 2026-12-06)."""
    if isinstance(placement, Breakglass):
        return family_remotes(section(FAMILY_TABLE), retired=True)
    return placement.repos


def run(config: OpsConfig, args: argparse.Namespace) -> int:
    """``forge token whoami``: 0 with the login said, 2 when not configured or refused."""
    placement = placement_of(config, args.role)
    if placement is None:
        emit(f'refused: {config.path} enables no [ops.{args.role}]', err=True)
        return 2
    try:
        for line in whoami(placement.tokens, _repos(placement), role=args.role, forge=args.forge):
            emit(line)
    except (WhoRefused, OSError) as refused:
        emit(f'refused: {refused}', err=True)
        return 2
    return 0

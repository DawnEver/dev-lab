"""Every retired ``[ops]`` shape, REFUSED by name with its migration (FORMATS-MIGRATE-ONCE, no-backward-compatibility).

:func:`dev_lab.ops.config.load` hands the raw ``[ops]`` table to :func:`refuse` before it builds the typed config, so
the live door and the config-source CI (:mod:`dev_lab.ops.configcheck`, ``structure_only``) refuse the same shapes.
A host's file is migrated ONCE, in its reviewed source, and lands through ``config apply``; nothing upgrades it on
read. A key of a role table outside :data:`RETIRED` is the role's own "unknown keys" refusal.

The verbs that REPLACE the live file or the code reading it (:data:`PAST_RETIRED`: ``config apply``, ``upgrade`` and
the ``consent`` verbs their credentials need) load the LIVE file past its retired keys (:func:`pending`): each is
reported "pending config apply" and dropped, so a retirement never locks a host out of the one door that lands it.
Every other verb and every candidate still refuse (:func:`refuse`), the refusal naming ``config apply`` as the door.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final, cast

from dev_lab.dev._forgebackends import GITHUB, backend_for
from dev_lab.dev.forge import forge_of_url

__all__ = ['PAST_RETIRED', 'RETIRED', 'Retired', 'live_retired', 'pending', 'refuse']


@dataclass(frozen=True)
class Retired:
    """One retired key ``[ops.<table>] <key>``: what retired it and where its fact lives now (``migrate``)."""

    table: str
    key: str
    migrate: str


#: Every retired key, each refused with its migration.
RETIRED: Final = (
    Retired('upgrade', 'overrides', 'delete it: the family revisions come from the dev-lab lock'),
    Retired('breakglass', 'totp', 'move it to [ops.consent] totp (#311: the consent issuer holds the TOTP seed)'),
    Retired('breakglass', 'wave_hours', "delete it: a wave's window is its breakglass.wave credential's param "
                                        '(#311); the ceiling is [ops.breakglass] wave_ceiling'),
    Retired('breakglass', 'max_merges', "delete it: a wave's merge cap is its breakglass.wave credential's param "
                                        '(#311); the ceiling is [ops.breakglass] max_merges_max'),
    Retired('breakglass', 'lockout_after', 'move it to [ops.consent] lockout_after (#311: the issuer locks codes out)'),
    Retired('breakglass', 'lockout_minutes', 'move it to [ops.consent] lockout = "<n> min" (#311)'),
    Retired('breakglass', 'repos', 'delete [ops.breakglass] repos: the set derives from [family_repos] '
                                   '(user ruling 2026-12-06)'),
    Retired('forge', 'read_only', 'declare each login as [ops.forge.accounts.<login>] role = "read", '
                                  'repos = ["<owner>/<name>", ...] (#402)'),
)  # fmt: skip

#: ``(verb, action)``: the verb forms that load the LIVE file past its retired keys -- the door that replaces it, the
#: issuer verbs that verify and redeem its credential, and ``upgrade`` (every form: ``--sha --credential``, the
#: timer's ``--follow``, the ``--subject`` the issuer reads), so a host reaches a fixed release and self-heals.
PAST_RETIRED: Final = frozenset({('config', 'apply'), ('consent', 'ready'), ('consent', 'serve'), ('upgrade', None)})

#: The door every refusal names: the reviewed source migrates, ``config apply`` lands it.
_DOOR: Final = 'fix the reviewed source; the live file lands it through `config apply`, which loads past retired keys'

#: The roles that act on GitHub as an App since #403, never with a standing token.
_APP_ROLES: Final = ('breakglass', 'judge')


def _on_github(host: str) -> bool:
    return backend_for(forge_of_url(f'https://{host}/o/r.git')) is GITHUB


def _github_tokens(ops: Mapping[str, Any]) -> Iterator[str]:
    for role in _APP_ROLES:
        table = ops.get(role)
        tokens = table.get('tokens') if isinstance(table, Mapping) else None
        for host in sorted(tokens) if isinstance(tokens, Mapping) else ():
            if _on_github(host):
                yield (
                    f'[ops.{role}.tokens] {host} is retired (#403: a standing GitHub token): declare '
                    f'[ops.{role}.apps] "{host}" = {{app_id = <id>, key_file = "<path>"}} and delete the token'
                )


def _found(ops: Mapping[str, Any]) -> Iterator[str]:
    for row in RETIRED:
        table = ops.get(row.table)
        if isinstance(table, Mapping) and row.key in table:
            yield f'[ops.{row.table}] {row.key} is retired: {row.migrate}'
    yield from _github_tokens(ops)


def refuse(ops: dict[str, Any]) -> dict[str, Any]:
    """Raise :class:`ValueError` naming EVERY retired shape *ops* holds, each with its migration; else return *ops*."""
    if found := list(_found(ops)):
        msg = f'{"; ".join(found)} ({_DOOR})'
        raise ValueError(msg)
    return ops


def pending(ops: dict[str, Any], warn: Callable[[str], object]) -> dict[str, Any]:
    """*ops* without its retired shapes, each *warn*-ed "pending config apply" (the live file, :data:`PAST_RETIRED`).

    A retired key drops from its table; a retired GitHub token drops its host from the role's ``tokens``.
    """
    for said in _found(ops):
        warn(f'[ops] warning: {said} (pending config apply)')
    kept: dict[str, Any] = {}
    for name, value in ops.items():
        if not isinstance(value, Mapping):
            kept[name] = value
            continue
        table: dict[str, Any] = {key: cell for key, cell in cast('Mapping[str, Any]', value).items()
                                 if not any(row.table == name and row.key == key for row in RETIRED)}  # fmt: skip
        tokens: Any = table.get('tokens')
        if name in _APP_ROLES and isinstance(tokens, Mapping):
            held = cast('Mapping[str, Any]', tokens)
            table['tokens'] = {host: token for host, token in held.items() if not _on_github(host)}
        kept[name] = table
    return kept


def live_retired(args: argparse.Namespace, warn: Callable[[str], object]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """How *args*' verb loads the LIVE file's retired shapes: :func:`pending` for :data:`PAST_RETIRED`, else refused."""
    if (args.verb, args.action) in PAST_RETIRED:
        return lambda ops: pending(ops, warn)
    return refuse

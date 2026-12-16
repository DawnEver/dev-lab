"""An HPC ACCOUNT's host file -- the third host kind of the config source, beside a server and a development machine.

USER RULING 2026-11-15: every HPC account has its own layer, one way: FAMILY -> ACCOUNT -> LOCAL. The family file
declares the cluster (``[hpc.clusters.<name>]``) and the account's grant (``[[hpc.grant]]`` user, cluster, slurm
account, role) once; ``hosts/<cluster>-<user>.toml`` declares only what is true of that account alone:

- ``[deploy]`` -- where and what it deploys (:mod:`dev_lab.dev.hpcaccount.spec`), WITHOUT ``role``: the role is the
  grant's, and the render derives it (:func:`derived`);
- ``[schedule]`` (its tick), ``[hpc.paging]`` (its pages), ``[capabilities.*]`` (what it runs, markers only),
  ``[dev.vendors.<v>]`` (its software seats, D249: as a development host declares them, rendered as
  ``[capabilities.<v>] seats`` by :func:`dev_lab.dev.vendorseats.seat_rows`; a ``[capabilities.<v>] seats`` is refused
  with no compatibility path), ``[priority]`` (whose jobs it serves first). An HPC account is GENERAL (user ruling
  2026-12-06): a verification account holds the same programs and seats as a research one; what D510 forbids -- a
  vendor program run INSIDE a forge test run on a verification account -- is refused by the serve
  (:func:`dev_lab.dev.forgeservedeclared.in_house`), not here.

The file's NAME names its grant: an account file whose ``<cluster>-<user>`` is no family grant is refused, and so is
a key the family file already holds. :func:`dev_lab.ops.configcheck.check_host` calls :func:`check`;
:func:`dev_lab.dev.devhost.render` layers :func:`derived` over the file.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Final, cast

from dev_lab.dev.allocation import is_allocation_key
from dev_lab.dev.devschema import app_tables
from dev_lab.dev.hpcaccount.grantslice import granted_root
from dev_lab.dev.hpcaccount.spec import parse, scheduled
from dev_lab.dev.testcost import BUDGET_TABLE, budget_defects
from dev_lab.dev.vendorseats import capability_seat_refusals

__all__ = ['TABLES', 'TABLES_DOOR', 'check', 'derived', 'grant_of', 'is_account', 'is_dev_machine', 'resolved_repos']

#: What an account file may declare; an empty table is open (its own module checks its keys).
TABLES: Final[Mapping[str, Any]] = {
    'deploy': {},
    'schedule': {},
    'env': {},
    'capabilities': {},
    'dev': {'vendors': {}},  # its software seats (D249), the one [dev] table an account declares
    'priority': {},
    'storage': {'reach': {}},  # which storage remotes this account reaches (lab_commons.storage)
    'hpc': {'paging': {}},
    'writeroots': {},  # the account's writable-root allowlist (dev_lab.dev.writeroots, ruling R8)
    'test_budget': {},  # the account's test budget (dev_lab.dev.testcost.budget_defects checks its keys)
    'serve': {'requests': {}},  # a verification seat's request bound (dev_lab.dev.forgeseatrequest), PROPOSED
    'requests': {},  # whose requests the account runs off the trunks (dev_lab.dev.forgerequesthost.request_authors)
}
#: Where an account table is opened: the door an undeclared one's refusal names.
TABLES_DOOR: Final = 'dev_lab.dev.accounthost.TABLES'
#: ``[deploy]`` keys the family grant owns: stated in an account file they would be a second copy.
_DERIVED: Final = ('role', 'slurm_account', 'partitions')
#: A ``[deploy] repos`` row key -> the ``[family_repos]`` row key it is completed from (:func:`resolved_repos`).
_FAMILY_ROW: Final = {'url': 'remote', 'ref': 'branch'}


def is_account(host: Mapping[str, Any]) -> bool:
    """Whether a parsed host file is an HPC account's: it deploys (``[deploy]``) and is neither server nor machine.

    Its one ``[dev]`` table is ``vendors`` (D249); a ``[dev]`` holding anything else is a development machine's.
    """
    dev: object = host.get('dev', {})
    own = set(cast('Mapping[str, Any]', dev)) if isinstance(dev, Mapping) else {''}
    return 'deploy' in host and 'ops' not in host and own <= {'vendors'}


def is_dev_machine(host: Mapping[str, Any]) -> bool:
    """Whether a parsed host file is a development machine's: it declares ``[dev]`` and is no account's."""
    return 'dev' in host and not is_account(host)


def grant_of(name: str, family: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The family grant the account file *name* (``<cluster>-<user>``) is; ``None`` when no grant is."""
    for grant in family.get('hpc', {}).get('grant', []):
        if name == f'{grant.get("cluster", "")}-{grant.get("user", "")}':
            return grant
    return None


def derived(name: str, family: Mapping[str, Any]) -> dict[str, Any]:
    """What the render adds to account *name* from its family grant; ``{}`` for no grant.

    ``[deploy] role`` and ``[hpc] reach``: an account reaches its own grant, so the roles it may use are its own
    role -- without it ``lab_commons.hpc`` refuses every grant on the account (HPC-ACCESS-BY-ROLE).
    """
    grant = grant_of(name, family)
    if not grant or not grant.get('role'):
        return {}
    return {'deploy': {'role': grant['role']}, 'hpc': {'reach': [grant['role']]}}


def _family_rows(family: Mapping[str, Any]) -> Mapping[str, Mapping[str, Any]]:
    """The family's ``[family_repos]`` rows by name; anything malformed holds none."""
    rows: object = family.get('family_repos', {})
    return cast('Mapping[str, Mapping[str, Any]]', rows) if isinstance(rows, Mapping) else {}


def _repo_rows(deploy: Mapping[str, Any]) -> list[object]:
    """*deploy*'s ``repos`` rows as declared; anything not a list holds none."""
    rows: object = deploy.get('repos', ())
    return list(cast('list[object]', rows)) if isinstance(rows, list) else []


def resolved_repos(deploy: Mapping[str, Any], family: Mapping[str, Any]) -> list[Any]:
    """*deploy*'s ``repos`` rows, each naming a ``[family_repos]`` row completed by it.

    ``url`` is the family row's remote and ``ref`` its branch, unless the row states its own (an account following
    another ref keeps it); the row keeps its own order. The family declares each repo once (hosts-config #44): an
    account row names it, and every reader of a deploy (the render, the fleet's layer read, configcheck) sees it whole.
    """
    rows, resolved = _family_rows(family), list[Any]()
    for item in _repo_rows(deploy):
        if not isinstance(item, Mapping):
            resolved.append(item)
            continue
        row = cast('Mapping[str, Any]', item)
        source = rows.get(str(row.get('name')), {})
        filled = {key: source[of] for key, of in _FAMILY_ROW.items() if of in source}
        resolved.append({'name': row.get('name'), **filled, **row})
    return resolved


def _restated_repos(deploy: Mapping[str, Any], family: Mapping[str, Any]) -> Iterator[str]:
    """Each ``[deploy] repos`` key equal to its ``[family_repos]`` row's, and each key the family cannot complete."""
    rows = _family_rows(family)
    for item in _repo_rows(deploy):
        if not isinstance(item, Mapping):
            continue
        row = cast('Mapping[str, Any]', item)
        name = str(row.get('name'))
        source = rows.get(name, {})
        for key, of in _FAMILY_ROW.items():
            if key in row and source.get(of) == row[key]:
                yield (f'deploy.repos {name} {key} restates [family_repos] {name} {of}: drop it, the family row is '
                       'the source')  # fmt: skip
            elif key not in row and of not in source:
                yield (f'deploy.repos {name} states no {key} and no [family_repos] row names {name}: declare the repo '
                       f'in family.toml [family_repos], or state its {key} on the row')  # fmt: skip


def _leaves(table: Mapping[str, Any], prefix: str = '') -> Iterator[str]:
    for key, value in table.items():
        if isinstance(value, Mapping):
            yield from _leaves(value, f'{prefix}{key}.')
        else:
            yield f'{prefix}{key}'


def _undeclared(table: Mapping[str, Any], schema: Mapping[str, Any], prefix: str = '') -> Iterator[str]:
    """Each undeclared dotted key of *table*, with the keys its level declares and where one is opened."""
    for key, value in table.items():
        if is_allocation_key(key):  # allocation.key_refusals names its door
            continue
        if key not in schema:
            level = f'[{prefix[:-1]}] declares' if prefix else 'an account file declares'
            tables = ', '.join(sorted(schema))
            yield f'{prefix}{key} is not an account table -- {level} {tables}; open one in {TABLES_DOOR}'
        elif schema[key] and isinstance(value, Mapping):
            yield from _undeclared(value, schema[key], f'{prefix}{key}.')


def check(path: Path, host: Mapping[str, Any], family: Mapping[str, Any]) -> list[str]:
    """Defects of the account file at *path* (parsed: *host*) against the *family* file."""
    name = path.stem
    found: list[str] = []
    grant = grant_of(name, family)
    if grant is None:
        found.append(f'{name} names no family grant: an account file is hosts/<cluster>-<user>.toml of a [[hpc.grant]]')
    elif 'schedule' in host and not scheduled(grant.get('role', '')):
        found.append(
            f'[schedule] on a {grant.get("role") or "role-less"} account: the tick period exists only for a serving '
            '(verification) account -- delete the table (SCHEDULER-ONLY-FOR-SERVING)'
        )
    found += [f"deploy.{key} is the family grant's; the render derives it" for key in _DERIVED if key in host['deploy']]
    found += list(_restated_repos(host['deploy'], family))
    found += [
        f'{key} restates the family file; it lives there once'
        for key in sorted(set(_leaves(host)) & set(_leaves(family)))
    ]
    opened = {**TABLES, **{app: {} for app in app_tables(family)}}
    found += list(_undeclared(host, opened))
    found += budget_defects(host.get(BUDGET_TABLE, {}))
    found += capability_seat_refusals(host)
    whole = {**host, 'deploy': {**host['deploy'], 'repos': resolved_repos(host['deploy'], family)}}
    try:  # an unstated root is the grant's cluster root (dev-lab #878): the family declaration is the source
        parse(whole if 'repos' in host['deploy'] else host, path, root=granted_root(family.get('hpc'), name))
    except ValueError as bad:
        found.append(str(bad))
    except KeyError:
        pass  # a row the family cannot complete: _restated_repos named it above
    return found

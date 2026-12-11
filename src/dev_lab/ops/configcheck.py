"""Check a config-source repository OFF its hosts: the CI of the repository ``[ops.config] source`` names.

Seven checks, each generic (the repository's own facts arrive as the files it holds):

- a HOST file is a server's (``[ops]``), a development machine's (``[dev]``, :mod:`dev_lab.dev.devhost`,
  checked with the family file: a restated family key is refused; the machine tables it renders are open, but
  ``[ssh]`` is checked against :data:`~dev_lab.dev.devschema.SSH` and ``[test_budget]`` by
  :func:`~dev_lab.dev.testcost.budget_defects`) or an HPC account's (``[deploy]``, neither of
  the others: :mod:`dev_lab.dev.accounthost`, checked with the family file that holds its grant); a
  server's file loads by structure
  (:func:`dev_lab.ops.config.load` with ``structure_only``): the shape the live door will load, without the host's
  environment or secret files, which exist only on the host; and it holds no key the schema
  does not declare -- ``[ops]`` as the loader declares it, every other table as the supervisor's
  :data:`~dev_lab.supervise.config.DEFAULTS` does (a table whose default is empty, ``components``, is open); and
  a host that is no HPC account carries no ``[serve]`` (:func:`dev_lab.dev.rolecheck.host_refusals`);
- the FAMILY file shares no machine-local table (:data:`LOCAL_ONLY`) and no secret VALUE -- a secret is named by
  path (``*_file``, ``*_path``), never held; a refusal names the key, never repeats the value;
- the family's ROLES BINDING holds against the host files (:func:`check_roles`): every role bound to a host names a
  host file carrying the role's ``[ops.<duty>]`` (:func:`dev_lab.dev.roles.host_refusals`), and every repo a judge's
  ``[ops.judge] repos``, a relocker's ``[ops.relock] repos`` or a promoter's ``[ops] repos`` lists is bound to THAT
  host for that role -- the host's list and the binding are one fact, the binding its source;
- no development machine's host file declares a route (ssh jump, host key, endpoint) to another one
  (:func:`check_routes`, MACHINES-MEET-ONLY-THROUGH-THE-FORGE): they meet only through the forge;
- a forge's ``write`` account covers every ``[ops.forge] repos`` entry or withholds it BY NAME (:func:`write_gaps`):
  agents push, open PRs and read the CI that gates them through it, and a repo it does not hold may refuse it
  that CI's logs;
- a fact is declared once, a restatement refused (hosts-config #44): a host file naming its class's family profile
  (``profile = "<name>"``, :mod:`dev_lab.dev.devprofile`) restates none of its leaves and is judged merged over it;
  an account's ``[deploy] repos`` row naming a ``[family_repos]`` row takes its url and ref from it
  (:func:`dev_lab.dev.accounthost.resolved_repos`), and a forge login's ``repos`` equal to the forge's set less
  its ``withheld`` is refused at load (:class:`dev_lab.ops.giteaadmin.Forge`);
- a GitHub repo is tested by GitHub Actions alone (:mod:`dev_lab.dev.githubtests`, GITHUB-TESTS-ON-ACTIONS): a
  ``tests`` binding off ``"ci"`` for one, or an account's ``[deploy] repos`` row that would serve one, is refused;
- CONFIG-IS-ACCESS-TASK-IS-ALLOCATION (:mod:`dev_lab.dev.allocation`): a host or family file holds no
  allocation-shaped key (``use``, ``for``, ``allocation``, ``scenario``, ``assigned``, ``task`` ...) and no value
  naming an open task (``--tasks``, default the machine's ledger); each refusal names ``task allocate``;
- FAMILY-KEY-DECLARED (:mod:`dev_lab.dev.famtests.familykeys`, the reverse side): the family file keeps every key
  the locked lab-commons reads with no fallback (:func:`lab_commons.storage.required_family_keys`), so retiring
  one is refused until lab-commons no longer requires it (:func:`required_key_defects`);
- a change NEEDS CONSENT when it touches a boundary key (:func:`dev_lab.ops.configdoor.boundary`): merging it
  grants nothing, applying it still needs the user's ``ops.config`` consent, so the PR is labeled :data:`LABEL`.

Merging such a repository is not the security gate; ``config apply`` is.
"""

from __future__ import annotations

import argparse
import re
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast
from urllib.parse import urlsplit

from lab_commons import storage
from lab_commons.box.machine import seat_count
from lab_commons.log import emit

from dev_lab.dev import (
    accounthost,
    allocation,
    devprofile,
    devschema,
    devservers,
    githubtests,
    gpuneeds,
    oraclegc,
    rolecheck,
    roles,
    testcost,
    writeallow,
)
from dev_lab.dev.machineroutes import route_defects
from dev_lab.ops import clientkeys
from dev_lab.ops import config as opsconfig
from dev_lab.ops.configdoor import boundary, changes
from dev_lab.supervise.config import DEFAULTS

__all__ = [
    'FAMILY_ONLY',
    'LABEL',
    'LOCAL_ONLY',
    'check_family',
    'check_host',
    'check_roles',
    'check_routes',
    'check_slugs',
    'main',
    'needs_consent',
    'open_tasks',
    'required_key_defects',
    'vendor_seat_defects',
    'write_gaps',
]

#: Tables a machine holds for itself; the family layer never carries them.
LOCAL_ONLY: Final = ('repos', 'writeroots', 'sync')
#: Where a development machine's host file has a new machine table opened: the door its refusal names.
_OPENS: Final = 'dev_lab.dev.devschema.MACHINE_TABLES'
#: Where a server host file's tables and their keys are declared.
_DEFAULTS: Final = 'dev_lab.supervise.config.DEFAULTS'
#: Tables only the family layer holds: one fact for every machine, refused in a host file.
FAMILY_ONLY: Final = {
    'oraclegc': 'the GC root set is the same on every machine',
}
#: The label a PR gets when its change needs consent at apply time.
LABEL: Final = 'needs-consent'

_SECRET_NAME = re.compile(r'(?:token|secret|password|passwd|api_?key|private_?key)$', re.IGNORECASE)
_PATH_NAME = re.compile(r'_(?:file|path|dir)$')
_SECRET_SHAPE = re.compile(
    r'^(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|xox[abpr]-[\w-]{10,}|[0-9a-f]{40})$'
)


def _undeclared(table: Mapping[str, Any], schema: Mapping[str, Any], prefix: str = '') -> Iterator[str]:
    """The dotted keys of *table* that *schema* does not declare; an empty schema table is open.

    An allocation-shaped key is :func:`dev_lab.dev.allocation.key_refusals`'s, which names its door.
    """
    for key, value in table.items():
        if allocation.is_allocation_key(key):
            continue
        if key not in schema:
            yield f'{prefix}{key}'
        elif schema[key] and isinstance(schema[key], Mapping) and isinstance(value, Mapping):
            yield from _undeclared(value, schema[key], f'{prefix}{key}.')


def vendor_seat_defects(dev: object, where: str = '[dev]') -> list[str]:
    """Defects of every ``[dev.vendors.<name>] seats`` under *dev*: a positive int or "unlimited", by ``seat_count``.

    Judged here and not in :mod:`dev_lab.dev.devschema`, which the hook path imports and the box may not ride on.
    ``seats = 0`` is a ruled "none here" (ruling 2026-11-12): it renders no capability row; the tool stays withheld.
    """
    vendors: Any = cast('dict[str, Any]', dev).get('vendors') if isinstance(dev, dict) else None
    rows = cast('dict[str, Any]', vendors) if isinstance(vendors, dict) else {}
    found: list[str] = []
    for name, vendor in rows.items():
        seats: Any = cast('dict[str, Any]', vendor).get('seats', 0) if isinstance(vendor, dict) else 0
        if seats != 0:
            try:
                seat_count(name, seats)
            except ValueError as bad:
                found.append(f'{where}.vendors.{name}.seats: {bad}')
    return found


def check_host(path: Path, family: Path | None = None) -> list[str]:
    """Defects of a host file as the live door would load it, judged by structure alone, plus undeclared keys."""
    try:
        parsed = tomllib.loads(path.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError as bad:
        return [f'{path.name}: {bad}']
    shared = tomllib.loads(family.read_text(encoding='utf-8')) if family is not None else {}
    if refused := devprofile.profile_defects(parsed, shared):  # one fact, one place: judged before the merge
        return [f'{path.name}: {line}' for line in refused]
    parsed = devprofile.with_profile(parsed, shared)  # what the render reads: the profile under the host file
    table = parsed.get('writeroots', {})
    allow = [f'{path.name}: {line}' for line in writeallow.allow_defects(table.get('allow', []))] if table else []
    if 'dev' not in parsed:  # a dev host's are devschema.check's
        allow += [f'{path.name}: {line}' for line in allocation.key_refusals(parsed)]
    if accounthost.is_account(parsed):
        found = allow + [f'{path.name}: {line}' for line in accounthost.check(path, parsed, shared)]
        return found + [f'{path.name}: {line}' for line in githubtests.account_refusals(path.stem, parsed, shared)]
    found = allow + rolecheck.host_refusals(path.name, parsed)
    found += [f'{path.name}: [{name}] is a family fact ({why}); it lives in family.toml'
              for name, why in FAMILY_ONLY.items() if name in parsed]  # fmt: skip
    if clientkeys.TABLE in parsed.get('ops', {}):
        found.append(f'{path.name}: [ops.{clientkeys.TABLE}] is derived by config fetch ([ops.config] clients); '
                     f'declare a machine key as [dev] {clientkeys.DEV_KEY} in its own host file')  # fmt: skip
    if 'dev' in parsed:
        found += [f'{path.name}: {line}' for line in devschema.check(parsed, shared)]
        found += [f'{path.name}: {line}' for line in vendor_seat_defects(parsed['dev'])]
        found += [f'{path.name}: {line}' for line in gpuneeds.declared_defects(parsed.get('capabilities', {}))]
        found += [f'{path.name}: {line}' for line in testcost.budget_defects(parsed.get(testcost.BUDGET_TABLE, {}))]
        if 'ssh' in parsed:
            found += [f'{path.name}: {line}' for line in devschema.ssh_defects(parsed['ssh'])]
    if 'ops' in parsed or 'dev' not in parsed:
        try:
            opsconfig.load(path, environ={}, as_root=False, structure_only=True)
        except (ValueError, TypeError, KeyError) as bad:
            return [*found, f'{path.name}: {bad}']
        found += [f'{path.name}: {line}' for line in _forge_repos(parsed.get('ops', {}), shared)]
        found += [f'{path.name}: {line}' for line in write_gaps(parsed.get('ops', {}).get('forge', {}))]
    schema = {
        **DEFAULTS,
        'ops': {},
        'dev': {},
        'writeroots': {},  # every host's writable-root allowlist (WRITES-STAY-IN-THE-TREE, ruling R8)
        **({key: {} for key in devschema.MACHINE_TABLES} if 'dev' in parsed else {}),
        **({'ssh': {}} if 'dev' in parsed else {}),
        **({app: {} for app in devschema.app_tables(shared)} if 'dev' in parsed else {}),
    }
    return found + [
        f'{path.name}: {line}'
        for line in _taught(
            _undeclared({k: v for k, v in parsed.items() if k not in FAMILY_ONLY}, schema), schema, dev='dev' in parsed
        )
    ]


def _taught(keys: Iterator[str], schema: Mapping[str, Any], *, dev: bool) -> Iterator[str]:
    """Each undeclared *keys* refusal, naming what its level declares and where a new one is opened."""
    for key in keys:
        head, _, _ = key.rpartition('.')
        level: Mapping[str, Any] = schema
        for part in head.split('.') if head else ():
            level = level[part]
        tables = ', '.join(sorted(level))
        if head:
            yield f'{key} is not a declared key -- [{head}] declares {tables} ({_DEFAULTS})'
        elif dev:
            yield f'{key} is not a declared key -- a host file declares {tables}; open a machine table in {_OPENS}'
        else:
            yield f'{key} is not a declared key -- a server host file declares {tables} ({_DEFAULTS})'


def _forge_repos(ops: Mapping[str, Any], family: Mapping[str, Any]) -> list[str]:
    """``[ops.forge] repos`` against the family: exactly the ``[family_repos]`` rows on this host's forge sites.

    The family names every repository once; the forge's set is that list read on the forge's own sites
    (``[ops.caddy] sites``), so a repo added to the family and missed here (or kept here after it left) is named.
    """
    declared = ops.get('forge', {}).get('repos')
    sites = set(ops.get('caddy', {}).get('sites', ()))
    rows = family.get('family_repos')
    if declared is None or not sites or not isinstance(rows, Mapping):
        return []
    on_forge = set()
    for row in rows.values():
        url = urlsplit(str(row.get('remote', '')) if isinstance(row, Mapping) else '')
        if url.hostname in sites:
            on_forge.add(url.path.strip('/').removesuffix('.git'))
    missing, extra = sorted(on_forge - set(declared)), sorted(set(declared) - on_forge)
    found = [f'[ops.forge] repos is missing {missing}: [family_repos] lists them on {sorted(sites)}'] if missing else []
    if extra:
        found.append(f'[ops.forge] repos has extra {extra}: no [family_repos] row on {sorted(sites)}')
    return found


def write_gaps(forge: Mapping[str, Any]) -> list[str]:
    """Each ``write`` account of ``[ops.forge]`` that omits a forge repo without withholding it by name.

    A write account is one agents work through: it pushes, opens PRs and reads the CI that gates them on every
    forge repo, and only a repo it holds as a collaborator gives it the Actions unit (a team-only reach may not).
    So its ``repos`` (absent: the forge's set) must cover ``[ops.forge] repos``, except the repos its ``withheld``
    names -- the explicit exclusion. A withheld repo the account holds, or one the forge lacks, is refused too.
    """
    shared, found = _names(forge.get('repos')), list[str]()
    accounts: Mapping[str, Any] = forge.get('accounts') or {}
    for login, row in accounts.items():
        if not isinstance(row, Mapping) or cast('Mapping[str, Any]', row).get('role') != 'write':
            continue
        declared = cast('Mapping[str, Any]', row)
        withheld = _names(declared.get('withheld'))
        held = set(_names(declared['repos'])) if 'repos' in declared else set(shared) - set(withheld)
        where = f'[ops.forge.accounts.{login}]'
        if stray := sorted(set(withheld) - set(shared)):
            found.append(f'{where} withheld names {stray}, no [ops.forge] repos entry')
        if granted := sorted(set(withheld) & held):
            found.append(f'{where} withheld names {granted}, which its repos grant: drop one')
        if missing := [repo for repo in shared if repo not in held and repo not in withheld]:
            whole = held | set(missing) == set(shared)
            add = 'drop its repos line (it then holds the whole set)' if whole else f'add {missing} to its repos'
            named = ', '.join(f'"{repo}"' for repo in missing)
            found.append(f'{where} repos omits {missing}: a write account works on, and reads the CI of, every '
                         f'[ops.forge] repo -- {add}, or exclude by name: withheld = [{named}]')  # fmt: skip
    return found


def _names(value: object) -> list[str]:
    """A TOML list of repo names as strings; anything else holds none."""
    return [str(item) for item in cast('list[object]', value)] if isinstance(value, list) else []


def _leaves(table: Mapping[str, Any], prefix: str = '') -> Iterator[tuple[str, Any]]:
    for key, value in table.items():
        dotted = f'{prefix}{key}'
        if isinstance(value, Mapping):
            yield from _leaves(value, f'{dotted}.')
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping):
                    yield from _leaves(item, f'{dotted}.')
                else:
                    yield dotted, item
        else:
            yield dotted, value


def check_family(path: Path) -> list[str]:
    """Defects of a family file: a machine-local table, or a secret value where a path belongs."""
    try:
        parsed = tomllib.loads(path.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError as bad:
        return [f'{path.name}: not TOML: {bad}']
    found = [f'{path.name}: {line}' for line in devschema.check_family(parsed)]
    found += [f'{path.name}: {line}' for line in devprofile.family_profile_defects(parsed)]
    dev = parsed.get('dev', {})
    seats = vendor_seat_defects(dev) + vendor_seat_defects(dev.get('default'), '[dev].default')
    found += [f'{path.name}: {line}' for line in seats]
    found += [f'{path.name}: {line}' for line in githubtests.family_refusals(parsed)]
    servers = parsed.get('dev', {}).get(devservers.KEY)
    if servers is not None and not devservers.defects(servers):  # a malformed one is devschema's line above
        try:
            devservers.rows(path.parent, servers)
        except ValueError as unrendered:
            found.append(f'{path.name}: {unrendered}')
    found += [
        f'{path.name}: [{name}] is machine-local; it lives in each machine file'
        for name in LOCAL_ONLY
        if name in parsed
    ]
    try:
        oraclegc.family_patterns(parsed.get('oraclegc', {}))
    except oraclegc.PatternRefused as bad:
        found.append(f'{path.name}: {bad}')
    remotes = parsed.get('storage', {}).get('remotes', {})
    for name, remote in remotes.items():  # a remote's own secret_keys is the one source of which keys are secret
        found += [
            f'{path.name}: storage.remotes.{name}.{key} holds a secret value; name a file holding it (`*_file`)'
            for key in remote.get('secret_keys', ())
            if remote.get(key)
        ]
    judged = {key: item for key, item in parsed.items() if key not in LOCAL_ONLY}
    if remotes:
        judged['storage'] = {key: item for key, item in parsed['storage'].items() if key != 'remotes'}
    for dotted, value in _leaves(judged):
        if not isinstance(value, str) or not value:
            continue
        leaf = dotted.rsplit('.', 1)[-1]
        named = _SECRET_NAME.search(leaf) is not None and _PATH_NAME.search(leaf) is None
        if named or _SECRET_SHAPE.match(value):
            found.append(f'{path.name}: {dotted} holds a secret value; name a file holding it (`*_file`)')
    return found


def required_key_defects(path: Path) -> list[str]:
    """Each required key the family file at *path* lacks (FAMILY-KEY-DECLARED, the retiring side)."""
    try:
        parsed = tomllib.loads(path.read_text(encoding='utf-8'))
    except tomllib.TOMLDecodeError:
        return []  # check_family names the file as not TOML
    return [
        f'{path.name}: {key} is required by the locked lab-commons (lab_commons.storage.FAMILY_KEYS): keep it '
        'declared until a lab-commons change that no longer reads it has landed (FAMILY-KEY-DECLARED)'
        for key in storage.undeclared_family_keys(parsed)
    ]


def _listed(name: str, card: Mapping[str, Any]) -> Iterator[tuple[str, str, str]]:
    """Each (role, url, where) host card *name* lists a repo for: its judge's and relocker's repos, its promoter's."""
    ops = card.get('ops', {})
    for role, duty in roles.DUTIES.items():
        if duty not in ops:
            continue
        own = role != roles.PROMOTE  # the promoter alone serves [ops] repos; every other duty lists its own
        listed = ops[duty].get('repos', ()) if own else ops.get('repos', ())
        where = f'[ops.{duty}] repos' if own else '[ops] repos'
        yield from ((role, url, f'{name}: {where}') for url in listed)


def check_roles(family: Path, hosts: Sequence[Path]) -> list[str]:
    """Where the family's roles binding and the *hosts*' files disagree; a host is named by its file's stem."""
    layer = tomllib.loads(family.read_text(encoding='utf-8'))
    cards = {path.stem: tomllib.loads(path.read_text(encoding='utf-8')) for path in hosts}
    found = [f'{family.name}: {line}' for line in roles.host_refusals(layer, cards)]
    for name, card in cards.items():
        for role, url, where in _listed(name, card):
            try:
                bound = roles.roles_of_url(url, layer=layer).of(role)
            except roles.Unbound as unbound:
                found.append(f'{where} lists {url}, but {unbound}')
                continue
            if bound != roles.Executor(roles.HOST, host=name):
                found.append(
                    f'{where} lists {url}, whose {role} the family binds to {bound}: the binding is the source'
                )
    return found


def check_routes(hosts: Sequence[Path]) -> list[str]:
    """Every route one development machine's host file declares to another (:mod:`dev_lab.dev.machineroutes`)."""
    cards = {}
    for path in hosts:
        try:
            cards[path.stem] = tomllib.loads(path.read_text(encoding='utf-8'))
        except tomllib.TOMLDecodeError:
            continue  # check_host names it
    return route_defects(cards)


def open_tasks(tasks: Path | None = None) -> list[str]:
    """The open task slugs of the ledger *tasks* (default: this machine's); ``[]`` where no ledger resolves."""
    from dev_lab.dev import taskmodules  # noqa: PLC0415 -- the ledger, only when the CLI runs
    from dev_lab.dev.taskledger import ledger  # noqa: PLC0415

    try:
        return taskmodules.open_slugs(tasks or ledger())
    except LookupError, OSError:
        return []


def check_slugs(files: Sequence[Path], slugs: Sequence[str]) -> list[str]:
    """Every value of *files* naming an open task of *slugs* (CONFIG-IS-ACCESS-TASK-IS-ALLOCATION)."""
    found: list[str] = []
    for path in files:
        try:
            parsed = tomllib.loads(path.read_text(encoding='utf-8'))
        except tomllib.TOMLDecodeError:
            continue  # its own check names the parse error
        found += [f'{path.name}: {line}' for line in allocation.slug_refusals(parsed, slugs)]
    return found


def needs_consent(old: str, new: str) -> tuple[str, ...]:
    """The boundary keys a change from *old* to *new* touches (empty: it applies on the operator's word)."""
    return boundary(changes(tomllib.loads(old) if old else {}, tomllib.loads(new)))


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.ops.configcheck [--family F] [--against DIR] HOST...``; exit 1 on any defect."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.ops.configcheck', description=__doc__.split('\n')[0])
    parser.add_argument('hosts', nargs='*', type=Path, help='host files, checked by structure')
    parser.add_argument('--family', type=Path, default=None, help='the family file')
    parser.add_argument('--against', type=Path, default=None, help="a directory holding the base's host files")
    parser.add_argument('--tasks', type=Path, default=None, help='the task ledger (default: this machine`s)')
    args = parser.parse_args(argv)
    defects = [line for host in args.hosts for line in check_host(host, args.family)]
    defects += check_slugs([*args.hosts, *([args.family] if args.family else [])], open_tasks(args.tasks))
    defects += check_routes(args.hosts)
    if args.family is not None:
        defects += check_family(args.family) + check_roles(args.family, args.hosts)
        defects += required_key_defects(args.family)
    for line in defects:
        emit(f'refused: {line}', err=True)
    if args.against is not None:
        for host in args.hosts:
            base = args.against / host.name
            old = base.read_text(encoding='utf-8') if base.is_file() else ''
            if guarded := needs_consent(old, host.read_text(encoding='utf-8')):
                emit(f'{LABEL}: {host.name}: {list(guarded)}')
    return 1 if defects else 0


if __name__ == '__main__':
    raise SystemExit(main())

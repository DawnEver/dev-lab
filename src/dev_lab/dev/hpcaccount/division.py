"""THE HPC DIVISION: which account plays which role, and what each role does -- data, on the workstation.

User rulings 2026-11-09. The division may change, so it has ONE SOURCE: the WORKSTATION machine file's ``[hpc]``
table, which ``deploy-fleet`` reads and passes to each account's deploy::

    [[hpc.grant]]
    user = "<account>"
    role = "<role>"                      # the account's own [deploy] role must equal it

    [hpc.roles.<role>]                   # optional: with no [hpc.roles], DEFAULT_ROLES ships two
    serves = false                       # runs the forge serve cron
    read_only = true                     # a stored forge credential with push/admin is REFUSED (else reported)
    reader = "<forge login>"             # optional: the read-only login that credential must be
    config_reader = "<forge login>"      # optional: the login that reads the config source, in its own file

A declared ``[hpc.roles]`` REPLACES the defaults whole (never merged), so the file names every role it uses. The
reader is per role, so one shared read-only login is the same value on each role, and a role may still differ.

lab-commons' :func:`lab_commons.hpc.grants.load_grants` carries each grant's ``role`` and the ``roles`` table
uninterpreted, and keeps only the grants this machine REACHES (HPC-ACCESS-BY-ROLE); :func:`division_of` reads the
division off what it loaded, and :func:`reached_machine` is every verb's one load, refusing an unreached account by
the rule's own message.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from lab_commons import config
from lab_commons.hpc.grants import AccessRefused, Grant, Machine, load_grants

from dev_lab.dev import devprofile, hoststrength
from dev_lab.dev.devschema import hpc_reach

__all__ = [
    'DEFAULT_ROLES',
    'ROLE_DOORS',
    'ROLE_KEYS',
    'Division',
    'account_role',
    'division_of',
    'granted',
    'reached_machine',
    'reaching_hosts',
]

#: The role table when the workstation declares none: verification serves and is reported; research is refused
#: a writer.
DEFAULT_ROLES: Final[Mapping[str, Mapping[str, Any]]] = {
    'verification': {'serves': True, 'read_only': False},
    'research': {'serves': False, 'read_only': True},
}
#: The two doors of an HPC-ACCESS-BY-ROLE refusal: a session role granted for the task, or the machine's declaration.
ROLE_DOORS: Final = (
    'Doors: (1) the session role -- run as an integrator session from a pr/<task>/* worktree of the task holding the '
    'grant ([hpc] session_reach lets that role add the account), `python -m dev_lab.dev.hpcaccount.session status` '
    "shows it; (2) the machine's declaration -- its role in hosts-config [dev] hpc"
)
#: The keys one ``[hpc.roles.<name>]`` may carry.
ROLE_KEYS: Final = frozenset({'serves', 'read_only', 'reader', 'config_reader'})


@dataclass(frozen=True)
class Division:
    """Each account's declared role and the role table."""

    grant_roles: Mapping[str, str]
    roles: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: DEFAULT_ROLES)

    def role_of(self, user: str) -> str:
        """*user*'s role as its grant declares it; ``''`` when undeclared."""
        return self.grant_roles.get(user, '')

    def config_reader(self, user: str) -> str:
        """The login *user*'s role reads the config source as (``config_reader``, else ``reader``); ``''`` if none."""
        table = self.roles.get(self.role_of(user), {})
        return str(table.get('config_reader') or table.get('reader') or '')

    def named_reader(self, user: str) -> str:
        """*user*'s ``config_reader`` when only a url naming it reaches it, else ``''``.

        That is a ``config_reader`` other than the login the store's unnamed request is for (the role's
        ``reader``; on a writer account, the writer): its line lives in its own file, never the shared store
        (:data:`dev_lab.dev.credstore.READER_STORE`).
        """
        table = self.roles.get(self.role_of(user), {})
        named = str(table.get('config_reader') or '')
        return named if named != str(table.get('reader') or '') else ''

    def refusal(self, user: str) -> str | None:
        """Why *user*'s declared role is not in the table; ``None`` when it is, or none is declared."""
        role = self.role_of(user)
        if role and role not in self.roles:
            return f'{user}: role {role!r} is not in [hpc.roles] {sorted(self.roles)}'
        return None


def _roles(raw: Mapping[str, Mapping[str, Any]] | None) -> Mapping[str, Mapping[str, Any]]:
    if raw is None:
        return DEFAULT_ROLES
    for name, table in raw.items():
        if unknown := set(table) - ROLE_KEYS:
            msg = f'[hpc.roles.{name}] has unknown keys {sorted(unknown)}; known: {sorted(ROLE_KEYS)}'
            raise ValueError(msg)
    return {name: dict(table) for name, table in raw.items()}


def account_role(role: str, fleet_role: str, passed: Mapping[str, Any] | None) -> Mapping[str, Any] | str:
    """What an account of *role* does, as its deploy decides it; else why the deploy refuses.

    *fleet_role* and *passed* are what ``deploy-fleet`` passed from the workstation (``''``/``None``: a hand-run
    deploy). The workstation is the source: a *role* differing from *fleet_role* is refused naming both, and a
    role with nothing passed must be one of :data:`DEFAULT_ROLES`.
    """
    if fleet_role and role != fleet_role:
        return (
            f"this account's [deploy] role is {role!r}; the workstation's [[hpc.grant]] declares {fleet_role!r}. "
            f'The workstation is the source: set [deploy] role = "{fleet_role}" here'
        )
    if passed is not None:
        return passed
    if role not in DEFAULT_ROLES:
        return f'role {role!r} is not a shipped default {sorted(DEFAULT_ROLES)}: deploy it through deploy-fleet'
    return DEFAULT_ROLES[role]


def division_of(machine: Machine) -> Division:
    """The division of the grants *machine* reaches, and its ``[hpc.roles]`` table (the defaults when undeclared)."""
    return Division(
        grant_roles={grant.user: grant.role for grant in machine.grants},
        roles=_roles(dict(machine.roles) if machine.roles else None),
    )


def reached_machine(accounts: Sequence[str] = ()) -> Machine:
    """The machine's reached grants, each of *accounts* checked among them.

    Raises:
        lab_commons.hpc.grants.AccessRefused: an account another role reaches, a machine reaching none, or an
            unmanaged machine (naming its enrollment door).
        LookupError: an account no grant declares.
        ValueError: the ``[hpc]`` declaration is refused.

    """
    if why := devprofile.refusal(config.machine(), 'an HPC action'):
        raise AccessRefused(why)
    machine = load_grants()
    for user in accounts:
        granted(machine, user)
    if why := session_reach_refusal(machine, config.section('hpc'), accounts, own=config.section('devhost')):
        raise AccessRefused(why)
    return machine


def granted(machine: Machine, user: str) -> Grant:
    """*user*'s grant on *machine*; an unreached one is refused naming where the role was looked for and both doors.

    Raises:
        lab_commons.hpc.grants.AccessRefused: *user*'s role is one this machine and session do not reach.
        LookupError: no grant declares *user*.

    """
    try:
        return machine.grant(user)
    except AccessRefused as refused:
        from dev_lab.dev.hpcaccount.session import looked_for  # noqa: PLC0415 -- the consent stack only on refusal

        # Name which identity the session role was looked for as, whether a parent passed its checkout, and the doors.
        role = next((g.role for g in machine.refused if g.user == user), '')
        why = f'{refused} -- {looked_for()}. {ROLE_DOORS}. {reaching_hosts(role)}'
        raise AccessRefused(why) from refused


def reaching_hosts(role: str) -> str:
    """Which machines' hosts-config files declare ``[dev] hpc`` reach to *role*: where a look at its account runs.

    Measured 2026-12-12: ``look --account`` refused an account whose role this machine does not reach and named no
    machine that does, so the session could not tell where to run it.
    """
    clone = hoststrength.hosts_clone()
    if clone is None or not (clone / 'hosts').is_dir():
        return f'Which machines reach role {role!r} is unread: this machine file names no hosts-config clone'
    found = []
    for path in sorted((clone / 'hosts').glob('*.toml')):
        try:
            dev = tomllib.loads(path.read_text(encoding='utf-8')).get('dev', {})
        except OSError, tomllib.TOMLDecodeError:
            continue
        if role in hpc_reach(dev):
            found.append(path.stem)
    if not found:
        return f'No machine in {clone / "hosts"} declares [dev] hpc reach to role {role!r}'
    return f'Machines declaring [dev] hpc reach to role {role!r} (run the read there): {", ".join(found)}'


def session_reach_refusal(
    machine: Machine, hpc: Mapping[str, Any], accounts: Sequence[str] = (), own: Mapping[str, Any] | None = None
) -> str | None:
    """Why a session role (the integrator's) may not use its accounts here: their cluster's reach is undeclared.

    A session role carries a session to accounts its machine does not reach by itself, so the machine must declare
    how its network reaches their cluster (``[dev] hpc_reach``, rendered as ``[hpc.cluster_reach]``; user ruling
    2026-11-27) -- refused by name before any ssh, never discovered as a timeout. *hpc* is the machine file's ``[hpc]``;
    *own* its ``[devhost]`` table: when the config source it names already declares the reach, the machine file is a
    stale render and the door is the render, not a declaration (2026-12-08).
    """
    from lab_commons.hpc.reach import TABLE  # noqa: PLC0415 -- every kit import must not need it before the floor rises

    own_roles = set(hpc.get('reach', ()))
    used = [g for g in machine.grants if g.role not in own_roles and (not accounts or g.user in accounts)]
    missing = sorted({g.cluster_name for g in used} - set(hpc.get(TABLE, {})))
    if not missing:
        return None
    from dev_lab.dev import devhost  # noqa: PLC0415 -- the render stack only on refusal

    head = f'a session role reaches accounts on {missing} and this machine file declares no reach for '
    head += 'it' if len(missing) == 1 else 'them'
    if door := devhost.stale_reach_door(own or {}, missing):
        return f'{head}, but its config source does: the machine file is a stale render -- re-render it: {door}'
    where = f'hosts/{own["host"]}.toml' if own and own.get('host') else "this machine's host file"
    return (
        f'{head}: declare [dev] hpc_reach = {{ {missing[0]} = "direct" | "vpn" }} in '
        f'{where} of the config source and re-render the machine file'
    )

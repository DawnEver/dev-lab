"""FORGE-PROTECTION-DECLARED: what the forge enforces on the integration branch and the trunk, rendered from config.

Parity gap 3 (2026-11-04): GitHub's integration branch required one context and the trunk three, neither enforced on
administrators, no approval, no ruleset -- any admin token pushed past every gate -- and Gitea's rules were clicked by
hand. Nothing said what either forge SHOULD hold, so nothing could notice it did not.

ONE SOURCE PER FACT. Nothing here restates a fact another declaration owns:

* the BRANCHES are ``[tool.dev_lab.integrator]``'s ``integration`` and ``trunk`` (:mod:`dev_lab.dev.lanepolicy`);
* the REQUIRED CONTEXTS are derived from the rendered workflows (:mod:`dev_lab.dev.ciworkflows`,
  :func:`required_contexts`): a forge whose workflows post the merge decision requires
  :data:`~dev_lab.dev.forgecontexts.MERGE_READY_CONTEXT` on integration; a forge whose serve host merges requires
  NO context there, save the checks a repo declares as its merge gate (``[tool.dev_lab.integrator] merge_checks``)
  (user ruling 2026-11-12, RED-INTEGRATION-MERGES: integration may be red, so a required part would
  let the forge refuse a red-on-record merge the serve host decided). The trunk requires the
  base part's rows the promotion event runs (``tests/base`` and, where workflows fan
  parts out per OS, ``tests/base@<os>``) -- the floor every promotion stands on -- and NO other part: a part a
  declared resource derives (``tests/windows``) exists only where the repo has such tests, so no rule can require
  it; whether it gates a MERGE is merge-ready's decision (``merge_systems``, user ruling 2026-11-27,
  :func:`dev_lab.dev.forgemergewaits.gates`), which the integration branch requires;
* NO APPROVAL AND NO JUDGE CHECK is ever required: the judge's verdict is ADVISORY on every forge
  (:data:`~dev_lab.dev._forgebackends.ADVISORY`, user ruling 2026-11-11), so ``approvals`` above 0 is refused;
* what THIS table declares, once, is the rest -- per forge host, the ONE bypass identity (break-glass) and the
  identities that may push the trunk (promote)::

    [tool.dev_lab.protection]
    [tool.dev_lab.protection.forges."github.com"]
    breakglass = ["app:<id>", "role:admin"]        # GitHub: a list of role:<admin|maintain|write>|app:<id>|team:<id>
    [tool.dev_lab.protection.forges."gitea.example"]
    breakglass = "breakglass-bot"                  # Gitea: a login
    promote = ["promote-bot"]                      # Gitea: who may push the trunk (its fast-forward)

``python -m dev_lab.dev.forge protect plan|check|apply`` renders the declaration onto the repository's forge
(:mod:`dev_lab.dev._protect_github`, :mod:`dev_lab.dev._protect_gitea`): ``plan`` prints every difference, ``check``
exits 1 on any, ``apply`` writes them and re-reads -- an administrator's verb, never CI's: the job token cannot and
must not change the rules that judge it. ``plan`` and ``check`` need no admin: a fact the credential cannot read is
said unanswered (a difference, never "as declared"). On a self-hosted Gitea no workstation credential applies at
all: the forge host does, behind one consent (``python -m dev_lab.ops ... forge protect``,
:mod:`dev_lab.ops.forgeprotection`).
"""

from __future__ import annotations

import argparse
import dataclasses
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from lab_commons import config as machineconfig
from lab_commons.hpc.needsets import BASE
from lab_commons.log import emit

from dev_lab.dev import _protect_gitea, _protect_github, taskhead
from dev_lab.dev._forgebackends import GITHUB, backend_for
from dev_lab.dev._protect_steps import Step
from dev_lab.dev.branchset import branchset_from
from dev_lab.dev.ciworkflows import placed
from dev_lab.dev.ciworkflowshape import WORKFLOW_DIRS
from dev_lab.dev.family import declared_table
from dev_lab.dev.familymanifest import FAMILY_TABLE
from dev_lab.dev.forge import Forge, forge_of_url
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, MERGE_READY_CONTEXT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgereview_declared import review_from
from dev_lab.dev.forgework import Client
from dev_lab.dev.jobparts import rows
from dev_lab.dev.lanepolicy import policy_from
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.reviewgate import manifest_at
from dev_lab.dev.roles import retired_keys, roles_of

__all__ = [
    'INTEGRATION',
    'TRUNK',
    'Api',
    'Declaration',
    'Identities',
    'Member',
    'Step',
    'Target',
    'apply',
    'declaration_from',
    'family',
    'main',
    'plan',
    'render',
    'required_contexts',
    'targets',
]

_TABLE: Final = 'protection'

#: The two branch roles a repository declares (``[tool.dev_lab.integrator]``).
INTEGRATION: Final = 'integration'
TRUNK: Final = 'trunk'

#: The job every GitHub ``ci.yml`` fans the parts out under: its name starts with the part's context.
_PART_JOB: Final = f'{CONTEXT_PREFIX}${{{{ matrix.part }}}}'

#: The event a promotion's parts run under: not a pull request, so every OS row.
_PROMOTION_EVENT: Final = 'push'


@dataclass(frozen=True)
class Member:
    """One family repo's rendered protection, or why it could not render (*refused*; then *forge* is ``None``)."""

    name: str
    remote: str
    forge: Forge | None
    targets: tuple[Target, ...]
    refused: str = ''


class Api(Protocol):
    """The forge calls the protection door makes: :class:`~dev_lab.dev.forgework.Client` is one."""

    @property
    def repo(self) -> str:
        """The repository's API collection path."""
        ...

    def call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> object:
        """One REST call; an error status raises :class:`~dev_lab.dev.forgefailure.ForgeCallFailed`."""
        ...


@dataclass(frozen=True)
class Identities:
    """One forge's identities: its bypass actors (break-glass; Gitea names ONE login) and who pushes the trunk."""

    breakglass: tuple[str, ...]
    promote: tuple[str, ...] = ()


@dataclass(frozen=True)
class Declaration:
    """``[tool.dev_lab.protection]``: the approvals count and, per forge host, its :class:`Identities`."""

    approvals: int
    forges: Mapping[str, Identities]


@dataclass(frozen=True)
class Target:
    """One branch's rule, backend-neutral: every field derived (module docstring) or declared once."""

    role: str
    branch: str
    contexts: tuple[str, ...]
    bypass: tuple[str, ...]
    pushers: tuple[str, ...] = ()
    approvals: int = 0
    approver: str = ''
    judge_app: int = 0  # the GitHub App whose JUDGE_CHECK this branch requires from it alone; 0: none

    @property
    def via_pull_request(self) -> bool:
        """Whether the branch moves only by a merged pull request: the integration branch (the trunk fast-forwards)."""
        return self.role == INTEGRATION


def declaration_from(text: str, origin: str) -> Declaration:
    """The table *text* declares; refused naming *origin* when absent, unknown-keyed or approving with no judge."""
    # FIRST, so a retired key is refused with its migration and never as an "unknown key" naming no door
    if retired := retired_keys(text, origin):  # a repo declares no placement (dev_lab.dev.roles, the registry)
        raise ValueError('; '.join(retired))
    table = declared_table(tomllib.loads(text), _TABLE, None)
    if not isinstance(table, dict) or not table.get('forges'):
        msg = f'[tool.dev_lab.{_TABLE}] in {origin} declares no forges: whose identity bypasses is undecided'
        raise ValueError(msg)
    if unknown := sorted(set(table) - {'approvals', 'forges'}):
        msg = f'[tool.dev_lab.{_TABLE}] in {origin} has unknown key(s) {unknown}; the keys are approvals, forges'
        raise ValueError(msg)
    forges = {}
    for host, entry in table['forges'].items():
        if unknown := sorted(set(entry) - {field.name for field in dataclasses.fields(Identities)}):
            msg = f'[tool.dev_lab.{_TABLE}.forges."{host}"] in {origin} has unknown key(s) {unknown}'
            raise ValueError(msg)
        if not entry.get('breakglass'):
            msg = f'[tool.dev_lab.{_TABLE}.forges."{host}"] in {origin} names no breakglass: the bypass is undecided'
            raise ValueError(msg)
        named = entry['breakglass']
        bypass = (str(named),) if isinstance(named, str) else tuple(str(one) for one in named)
        forges[host] = Identities(bypass, tuple(entry.get('promote', ())))
    approvals = int(table.get('approvals', 0))
    if approvals > 0:  # only a judge approves, and its verdict is ADVISORY on every forge (user ruling 2026-11-11)
        msg = (
            f'[tool.dev_lab.{_TABLE}] in {origin}: approvals = {approvals} -- only the judge posts an approving '
            f'review, and the judge is advisory: no merge waits on it (user ruling 2026-11-11)'
        )
        raise ValueError(msg)
    if approvals < 0:
        msg = f'[tool.dev_lab.{_TABLE}] in {origin}: approvals = {approvals} is below zero'
        raise ValueError(msg)
    return Declaration(approvals, forges)


def required_contexts(
    text: str, origin: str, forge: Forge, *, layer: Mapping[str, Any] | None = None
) -> dict[str, tuple[str, ...]]:
    """Each role's required status contexts on *forge*, derived from the workflows *text* renders for it.

    The workflows render under the roles the family *layer* (default: this machine's) binds for the repo.
    """
    kind = backend_for(forge).name
    roles = roles_of(forge, layer=layer)
    directory = WORKFLOW_DIRS[kind]
    flows = [flow for where, flow in placed(text, origin, kind, roles).values() if where == directory]
    jobs = [job for flow in flows for job in flow.get('jobs', {}).values()]
    steps = {step.get('name') for job in jobs for step in job.get('steps', ())}
    integration = (MERGE_READY_CONTEXT,) if MERGE_READY_CONTEXT in steps else ()
    integration += policy_from(text, origin).merge_checks  # the repo's declared merge checks (2026-11-12)
    if any(str(job.get('name', '')).startswith(_PART_JOB) for job in jobs):  # a shard's adds ` shard <i>/<N>`
        trunk = tuple(sorted(f'{CONTEXT_PREFIX}{row["part"]}' for row in rows(BASE, _PROMOTION_EVENT, {})))
    else:
        trunk = (f'{CONTEXT_PREFIX}{BASE}',)
    return {INTEGRATION: integration, TRUNK: trunk}


def targets(text: str, origin: str, forge: Forge, *, layer: Mapping[str, Any] | None = None) -> tuple[Target, ...]:
    """The integration branch's and the trunk's :class:`Target` on *forge*, from pyproject *text* alone.

    The required contexts render under the roles the family *layer* binds (:func:`required_contexts`; default: this
    machine's) -- an ops host hands in the family file its own config places.

    A ONE-BRANCH repo (``trunk`` IS ``integration``) takes every change by a merged pull request, so its one branch
    holds the integration rule alone: a trunk rule on the same branch would forbid the very merge it takes.
    """
    policy = policy_from(text, origin)
    declared = declaration_from(text, origin)
    ours = declared.forges.get(forge.host)
    if ours is None:
        msg = f'[tool.dev_lab.{_TABLE}.forges] in {origin} names no "{forge.host}": its bypass identity is undecided'
        raise ValueError(msg)
    contexts = required_contexts(text, origin, forge, layer=layer)
    review = review_from(text, origin)
    approver = review.judge_login if declared.approvals else ''
    integration = Target(INTEGRATION, policy.integration, contexts[INTEGRATION], ours.breakglass, (),
                         declared.approvals, approver)  # fmt: skip
    if policy.trunk == policy.integration:
        return (integration,)
    return (integration, Target(TRUNK, policy.trunk, contexts[TRUNK], ours.breakglass, ours.promote))


def creation_heads(text: str, origin: str) -> tuple[str, ...]:
    """The heads (names and globs) a receive-side catch-all rule would let *text*'s repo create or update.

    Empty for a repo declaring ``pr_heads = "any"`` (any head stays creatable). Otherwise -- the family default
    (D103), declared or not --
    :func:`dev_lab.dev.taskhead.admitted_heads` -- the SAME list pre-push P6 (:mod:`dev_lab.dev.sessionbranch`)
    judges -- so a forge rule rendered from it (GitHub: a ruleset restricting creation and update on ``~ALL`` excluding
    these; Gitea: a ``*`` protection rule beside per-head rules) never disagrees with the local hook. PROPOSED (D218):
    rendered only, not yet planned or applied by :func:`plan`/:func:`apply`.
    """
    policy = policy_from(text, origin)
    if policy.pr_heads != 'integration':
        return ()
    machine = {RELOCK_BRANCH, *(row.branch for row in policy.derived)}
    return taskhead.admitted_heads(branchset_from(text, origin).declared, machine)


def plan(api: Api, forge: Forge, wanted: Sequence[Target]) -> list[Step]:
    """Every :class:`Step` that would make *forge* hold *wanted*; empty when it already does."""
    backend = _protect_github if backend_for(forge) is GITHUB else _protect_gitea
    return backend.plan(api, wanted)


def apply(api: Api, forge: Forge, wanted: Sequence[Target]) -> list[Step]:
    """Write every step of :func:`plan`, then plan again: what the forge still lacks (empty when it took them all)."""
    for step in plan(api, forge, wanted):
        step.write()
    return plan(api, forge, wanted)


#: How GitHub words a required check bound to an App it cannot bind: the App is not installed on the repository.
_UNKNOWN_APP: Final = 'invalid integration ids'


def refusal(failed: ForgeCallFailed, wanted: Sequence[Target]) -> list[str]:
    """The lines a refused write is reported with: the forge's status and errors, and for an App it cannot bind, which.

    ``str(failed)`` carries the status and the forge's own message and errors (never a header or credential);
    an ``Invalid integration ids`` answer adds the App ids the declaration requires a check from and the remedy.
    """
    lines = [f'[protect] {failed}']
    apps = sorted({target.judge_app for target in wanted if target.judge_app})
    if _UNKNOWN_APP in str(failed).lower():
        lines.append(
            f'[protect] the declaration requires a check from GitHub App id(s) {apps} (judge_app) that the forge '
            'cannot bind -- most likely that App is not installed on this repository: install it, then apply again'
        )
    return lines


def render(steps: Sequence[Step]) -> list[str]:
    """The lines a reader acts on: each subject, then its differences."""
    return [line for step in steps for line in (step.subject, *(f'    {said}' for said in step.lines))]


def family(rows: Mapping[str, Mapping[str, Any]], declaration: Callable[[str, str], str]) -> list[Member]:
    """Every family repo's protection, from ITS OWN declaration at its integration branch (the one source).

    *rows* is the family's ``[family_repos]`` (``name = {remote, branch}``, the config source's family layer);
    *declaration* reads ``pyproject.toml`` of a remote at a branch. A repo whose declaration cannot render is a
    :class:`Member` carrying its refusal, never dropped: the family is applied whole or said where it is not.
    """
    found = []
    for name, row in sorted(rows.items()):
        remote, branch = str(row.get('remote', '')), str(row.get('branch', ''))
        origin = f'{name}@{branch}:pyproject.toml'
        try:
            forge = forge_of_url(remote)
            found.append(Member(name, remote, forge, targets(declaration(remote, branch), origin, forge)))
        except (ValueError, ForgeCallFailed) as refused:
            found.append(Member(name, remote, None, (), str(refused)))
    return found


def _one(verb: str, client: Client, wanted: Sequence[Target]) -> int:
    """Plan, check or apply *wanted* on *client*'s repository; the exit code, every line emitted."""
    try:
        steps = apply(client, client.forge, wanted) if verb == 'apply' else plan(client, client.forge, wanted)
    except ForgeCallFailed as failed:
        for line in refusal(failed, wanted):
            emit(line, err=True)
        return 1
    except PermissionError as refused:  # a read credential's plan: the forge host writes (_protect_gitea)
        emit(f'[protect] {client.forge.identity}: {refused}', err=True)
        return 2
    emit(f'[protect] {client.forge.identity}: ' + (f'{len(steps)} difference(s)' if steps else 'as declared'))
    for line in render(steps):
        emit(f'  {line}')
    return 1 if steps and verb != 'plan' else 0


def _family_main(verb: str, root: Path) -> int:
    # the FAMILY LAYER's table (the file the machine file's [family] names), never the raw machine file: that one
    # only points at the layer, so reading it found no repo on a machine whose file agrees with its render
    rows = machineconfig.section(FAMILY_TABLE)
    if not rows:
        emit(
            f'[protect] the family layer declares no [{FAMILY_TABLE}] ({machineconfig.config_path()} [family] names '
            'its file): render the machine file (python -m dev_lab.dev.devhost render), or declare the repos in '
            'the family file through a pull request to the config source',
            err=True,
        )
        return 2

    def declared(remote: str, branch: str) -> str:
        return manifest_at(client_for(root, url=remote), branch)

    worst = 0
    for member in family(rows, declared):
        if member.refused:
            emit(f'[protect] {member.name}: {member.refused}', err=True)
            worst = max(worst, 2)
            continue
        worst = max(worst, _one(verb, client_for(root, url=member.remote), member.targets))
    return worst


def main(argv: Sequence[str] | None = None) -> int:
    """``plan`` prints the differences; ``check`` exits 1 on any; ``apply`` writes them (an administrator's verb).

    ``--family``: every repo of the family's ``[family_repos]``, each from its own declaration at its integration
    branch -- one command for the whole family on every forge this credential administers.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forge protect', description=main.__doc__)
    parser.add_argument('verb', choices=('plan', 'check', 'apply'))
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='the checkout whose declaration is rendered')
    parser.add_argument('--url', default='', help="another forge's copy of the repository (default: origin)")
    parser.add_argument('--family', action='store_true', help='every [family_repos] repo, each its own declaration')
    args = parser.parse_args(argv)
    if args.family:
        return _family_main(args.verb, args.root)
    manifest = args.root / 'pyproject.toml'
    text = manifest.read_text(encoding='utf-8') if manifest.is_file() else ''
    client = client_for(args.root, url=args.url)
    try:
        wanted = targets(text, str(manifest), client.forge)
    except ValueError as refused:
        emit(f'[protect] {refused}', err=True)
        return 2
    return _one(args.verb, client, wanted)


# branch protection declared, planned and applied on both forges, new here
__provenance__ = ('original',)

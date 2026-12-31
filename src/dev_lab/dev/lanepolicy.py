"""The names a repo declares for its branches, in ``[tool.dev_lab.integrator]`` -- names only, never a rule.

EVERY repo declares the table and names its ``integration`` branch there -- the one source of the name
(user ruling 2026-10-29, ONE flow on every forge). An absent manifest, an absent table and a table naming no
branch are each refused by name, never defaulted.

A LEAF: the integrator's queue, push admission, the forge tick and the record attacher all read the
same declaration, and none of them may import another just to learn a branch name. Which origin
branches are CHILDREN is not a name but a rule, and it is the schedule's one rule
(``[tool.lab_commons.schedule] classes_by_ref``, :meth:`lab_commons.compute.model.Schedule.class_of`).
"""

from __future__ import annotations

import dataclasses
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from lab_commons.compute.probe import OS_NAMES
from lab_commons.hpc.declared import pyproject_at
from lab_commons.hpc.retired import RETIRED

from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.family import declared_table
from dev_lab.dev.familymanifest import manifest_text

__all__ = [
    'FAMILY_INTEGRATION',
    'FAMILY_MERGE_SYSTEMS',
    'KIT_OLDER_DOOR',
    'PR_HEADS',
    'UNDECLARED_INTEGRATION',
    'Derived',
    'IntegrationNotDeclared',
    'KitOlderThanDeclaration',
    'Policy',
    'declares_no_test_roots',
    'load_policy',
    'policy_at',
    'policy_from',
    'unreadable_door',
]

_TABLE: Final = 'integrator'
_REMOTES: Final = 'refs/remotes/'

#: The door when the installed ``dev_lab`` is older than a manifest declaration (unknown key).
KIT_OLDER_DOOR: Final = (
    'Door: bring the kit of this checkout to its lock, python -m dev_lab.dev.venvfollow --root <checkout>; or '
    "push from the branch's own worktree"
)

#: The door of an unreadable declaration on origin's integration branch: no seat's push changes it.
_ON_ORIGIN: Final = (
    'that declaration is fixed on origin by a PR the integrator lands, never by this push: send the integrator this '
    'refusal (`python -m dev_lab.dev.mail send <integrator seat> --body-file -`)'
)

#: The family's integration branch name: what a repo declaring no ``integration`` is told to declare, and the one
#: PR base a checkout without the table is still judged against (:mod:`dev_lab.dev.forgemergeready`).
FAMILY_INTEGRATION: Final = 'integrate/main'

#: The values of ``pr_heads``: ``integration`` (the family default, D103: one PR per task) or ``any`` (the opt-out
#: a repo declares).
PR_HEADS: Final[tuple[str, ...]] = ('any', 'integration')

#: The hosted OSes whose parts gate a merge beside ``base`` (``tests/windows``, ``tests/base@windows``), when a repo
#: declares no ``merge_systems`` (user ruling 2026-11-27, dev-lab #1045): Windows is a merge condition, macOS is
#: tested later (:func:`dev_lab.dev.forgemergewaits.gates`).
FAMILY_MERGE_SYSTEMS: Final[tuple[str, ...]] = ('windows',)

#: The note a decision carries when it was judged against :data:`FAMILY_INTEGRATION` for want of a declaration.
UNDECLARED_INTEGRATION: Final = f'no [tool.dev_lab.{_TABLE}]: judged into {FAMILY_INTEGRATION}'


class IntegrationNotDeclared(ValueError):
    """The manifest names no ``integration`` branch; the message names the declaration that is the exit."""


class KitOlderThanDeclaration(ValueError):
    """The table carries a key this INSTALLED dev_lab does not know: the venv is older than the declaration.

    Not a malformed declaration -- most often a newer one (as :class:`dev_lab.dev.branchset.KitOlderThanCheckout`
    for the branch set): the remedy is to rebuild the venv, unless the key is misspelled.
    """


@dataclass(frozen=True)
class Derived:
    """A DERIVED machine branch: its producer regenerates its WHOLE content (decision D23, 2026-11-17).

    Deleting one loses nothing (:func:`dev_lab.dev.deletejudge.judge`). Declared with the producer that regenerates
    it, never inferred from a name: ``derived = [{ branch = "pr/relock", producer =
    "dev_lab.dev.relock" }]``.
    """

    branch: str
    producer: str


#: The one shape of a ``derived`` row, said in its refusal.
_DERIVED_ROW: Final = '{ branch = "<branch>", producer = "<the module that regenerates its whole content>" }'


@dataclass(frozen=True)
class Policy:
    """What a consumer declares in ``[tool.dev_lab.integrator]``: names only, never a rule."""

    #: The coordination branch: only the integrator merges into it, and every PR targets it.
    integration: str
    #: The stable branch: moved ONLY by fast-forward to an integration commit whose parts are full PASS.
    trunk: str = 'main'
    #: The test trees :mod:`dev_lab.dev.mergeaudit` reads when a merge is committed.
    test_roots: tuple[str, ...] = ('tests',)
    #: INTEGRATION-IS-MERGES-ONLY holds for every first-parent commit of the integration branch after this sha
    #: (:mod:`dev_lab.dev.sessionbranch`), or after the first first-parent commit declaring it when
    #: ``'declaration'``; a push that CREATES the branch is refused while it is ``''``.
    merges_only_since: str = ''
    #: How many commits behind ``origin/<integration>`` a branch may sit: ``forge serve`` raises an
    #: ``integration`` alarm for a child branch past it; no local push reads it (:mod:`dev_lab.dev.forgeintegration`).
    behind_max: int = 20
    #: How many commits ``origin/<integration>`` may stand ahead of ``origin/<trunk>`` before ``forge serve`` raises
    #: the ``integration`` alarm ``trunk behind`` (:mod:`dev_lab.dev.trunkbehind`, PROPOSED); it refuses nothing.
    trunk_behind_max: int = 50
    #: How old integration's oldest commit the trunk lacks may grow before that alarm (a duration).
    trunk_behind_age: str = '48 h'
    #: INTEGRATION-TAKES-ONLY-FORGE-MERGES from this sha on: the forge merges a PR into the integration branch
    #: server-side once it is green (:mod:`dev_lab.dev.forgemerge`), and a client push adding any commit to
    #: it is refused (:mod:`dev_lab.dev.sessionbranch`). ``''``: the integrator merges and pushes.
    pr_merges_since: str = ''
    #: The forge checks the merge decision waits on IN PLACE of the statuses a serve host posts (the test parts,
    #: ``tests/security``, the head gates): each a status context that must stand ``success`` at the PR head
    #: (:func:`dev_lab.dev.forgemergewaits.checks_wait`), and required on the integration branch
    #: (:func:`dev_lab.dev.forgeprotect.required_contexts`). For a repo no serve host serves -- a config-only repo
    #: whose Actions workflow is its check (user ruling 2026-11-12). ``()``: the serve-posted statuses gate.
    merge_checks: tuple[str, ...] = ()
    #: The hosted OSes whose parts gate a merge beside ``base``: each one's OS part (``tests/windows``) and base row
    #: (``tests/base@windows``) must stand PASS as ``tests/base`` must; any other OS's are tested later, never waited
    #: on. ``[]`` gates on ``base`` alone. Each is an OS name (``linux``, ``macos``, ``windows``). An OS the repo lists
    #: in ``[tool.dev_lab.parts] optional_needs`` is a local need and never one of them (:func:`_gating_systems`).
    merge_systems: tuple[str, ...] = FAMILY_MERGE_SYSTEMS
    #: A head committed more recently than this duration is not AUTO-SYNCED (:mod:`dev_lab.dev.forgeautosync`,
    #: on wherever ``pr_merges_since`` is declared): a live author is not raced.
    auto_sync_quiet: str = '10 min'
    #: FORGE NOTICES (:mod:`dev_lab.dev.forgenotice`): a notice whose head saw no new push this long after it
    #: opened goes to the integrator.
    notice_escalate: str = '2 h'
    #: A PR head whose parts are still unsettled this long after its commit is a ``stall`` notice.
    notice_stall: str = '6 h'
    #: The DERIVED machine branches (:class:`Derived`): each regenerated whole by its producer, so LOSSLESS-DELETE
    #: deletes it whatever it carries. ``()``: every branch is judged by its content.
    derived: tuple[Derived, ...] = ()
    #: Which heads ``forge pr create`` / ``pr ready`` accept and origin holds (:mod:`dev_lab.dev.prheads`, P6 of
    #: :mod:`dev_lab.dev.sessionbranch`): ``"integration"``, the FAMILY DEFAULT (user ruling D103), only
    #: ``pr/<task>/integration`` of an open task, one PR per task, feature work merged into it -- ``derived``
    #: branches and ``pr/relock`` excepted; ``"any"``, which a repo must declare, any branch.
    pr_heads: str = 'integration'


def load_policy(root: Path) -> Policy:
    """*root*'s working-tree ``[tool.dev_lab.integrator]``, a data repo's from its family row; neither is refused."""
    return policy_from(*manifest_text(root))


def declares_no_test_roots(root: Path) -> bool:
    """Whether *root* declares ``test_roots = []``: a repo with no Python test tree (its tests are another command's).

    Reads that one key without judging the rest of the table, so a checkout whose policy is incomplete still
    answers; an absent key is the default roots, never "none".
    """
    manifest = root / 'pyproject.toml'
    text = manifest.read_text(encoding='utf-8') if manifest.is_file() else ''
    return declared_table(tomllib.loads(text), _TABLE, {}).get('test_roots') == []


def policy_at(root: Path, rev: str) -> Policy:
    """The ``[tool.dev_lab.integrator]`` commit or tree *rev* of *root* carries -- never the working tree's."""
    return policy_from(pyproject_at(root, rev), f'{rev}:pyproject.toml')


def policy_from(text: str, origin: str) -> Policy:
    """The policy *text* declares, defaults for what it omits; a retired or unknown key is refused naming *origin*.

    ``integration`` is never defaulted: an absent table, or one naming no branch, is refused naming *origin*.
    """
    try:
        declared = declared_table(tomllib.loads(text), _TABLE, {})
    except tomllib.TOMLDecodeError as exc:
        msg = f'{origin} does not parse as TOML: {exc}'
        raise ValueError(msg) from exc
    spelled = {key: f'{_TABLE}.{key}' if f'{_TABLE}.{key}' in RETIRED else key for key in declared}
    if retired := [f'{key} is retired: {RETIRED[name]}' for key, name in spelled.items() if name in RETIRED]:
        msg = f'[tool.dev_lab.{_TABLE}] in {origin}: ' + '; '.join(retired)
        raise ValueError(msg)
    known = {field.name for field in dataclasses.fields(Policy)}
    unknown = sorted(set(declared) - known)
    if unknown:
        msg = (
            f'your kit is older than this declaration, or a key is misspelled: [tool.dev_lab.{_TABLE}] in {origin} '
            f'has key(s) {unknown} this installed dev_lab does not know; the keys are {sorted(known)}.\n'
            f'{KIT_OLDER_DOOR}'
        )
        raise KitOlderThanDeclaration(msg)
    if not declared.get('integration'):
        # The exit leads: a forge status description is cut at its limit, and the origin path is the longest part.
        msg = (
            f'names no integration branch: declare [tool.dev_lab.{_TABLE}] integration = "{FAMILY_INTEGRATION}" '
            f'in {origin} (docs-src/dev/onboarding.md)'
        )
        raise IntegrationNotDeclared(msg)
    declared = declared | {
        key: tuple(declared[key]) for key in ('test_roots', 'merge_checks', 'merge_systems') if key in declared
    }
    if unknown_os := sorted(set(declared.get('merge_systems', ())) - set(OS_NAMES.values())):
        msg = (
            f'[tool.dev_lab.{_TABLE}] merge_systems in {origin} names {unknown_os}, which no hosted runner is; '
            f'the OS names are {sorted(OS_NAMES.values())}'
        )
        raise ValueError(msg)
    declared = declared | {'merge_systems': _gating_systems(text, declared.get('merge_systems'), origin)}
    if declared.get('pr_heads', Policy.pr_heads) not in PR_HEADS:
        msg = f'[tool.dev_lab.{_TABLE}] pr_heads in {origin} is {declared["pr_heads"]!r}; the values are {PR_HEADS}'
        raise ValueError(msg)
    if 'derived' in declared:
        declared = declared | {'derived': _derived(declared['derived'], origin)}
    return Policy(**declared)


def _gating_systems(text: str, declared: tuple[str, ...] | None, origin: str) -> tuple[str, ...]:
    """The OSes a merge waits for: *declared*, or the family's less every OS the repo calls an optional need.

    A marker in ``optional_needs`` is never a merge condition (user ruling integrator D269, 2026-12-31): the repo says
    it once, so a ``merge_systems`` naming the same OS contradicts it and is refused.
    """
    optional = declared_table(tomllib.loads(text), 'parts', {}).get('optional_needs', [])
    if declared is None:
        return tuple(one for one in FAMILY_MERGE_SYSTEMS if one not in optional)
    if both := sorted(set(declared) & set(optional)):
        msg = (
            f'[tool.dev_lab.{_TABLE}] merge_systems in {origin} names {both}, which [tool.dev_lab.parts] '
            f'optional_needs calls a local need, never a merge condition: remove it from one of the two'
        )
        raise ValueError(msg)
    return declared


def _derived(rows: object, origin: str) -> tuple[Derived, ...]:
    """The declared ``derived`` rows; a row naming no branch or no producer, or any other key, is refused."""
    found: list[Derived] = []
    listed: list[object] = cast('list[object]', rows) if isinstance(rows, list) else [rows]
    for row in listed:
        fields: dict[str, object] = cast('dict[str, object]', row) if isinstance(row, dict) else {}
        named = [fields.get(key) for key in ('branch', 'producer')]
        if set(fields) != {'branch', 'producer'} or not all(isinstance(one, str) and one.strip() for one in named):
            msg = (
                f'[tool.dev_lab.{_TABLE}] derived in {origin}: {row!r} must name its branch AND the producer that '
                f'regenerates it, each row {_DERIVED_ROW}'
            )
            raise ValueError(msg)
        branch, producer = (str(one).strip() for one in named)
        found.append(Derived(branch, producer))
    return tuple(found)


def unreadable_door(exc: Exception, *, at: str, label: str = '', table: str = _TABLE) -> str:
    """The ``Door: ...`` line for an unreadable ``[tool.dev_lab.<table>]`` refusal; ``''`` when *exc* already has one.

    The door follows the cause: an exception that already names its own door (a real :class:`KitOlderThanDeclaration`
    or :class:`~dev_lab.dev.branchset.KitOlderThanCheckout`) adds no second ``Door:`` line; a bare
    :class:`KitOlderThanDeclaration` gets :data:`KIT_OLDER_DOOR`; a git or OS read failure names refreshing *at*; a
    missing, retired or malformed declaration names fixing ``[tool.dev_lab.<table>]`` (or contacting the integrator
    when *at* is a remote ref).
    """
    if names_its_door(str(exc)):
        return ''
    if isinstance(exc, KitOlderThanDeclaration):
        return KIT_OLDER_DOOR
    where = label or at
    manifest = where if where.endswith('pyproject.toml') else f'{where}:pyproject.toml'
    if isinstance(exc, subprocess.CalledProcessError | OSError) or isinstance(
        exc.__cause__, subprocess.CalledProcessError | OSError
    ):
        return (
            f'Door: refresh {at} (`python -m dev_lab.dev.netverb -- git fetch origin`) '
            f'or check {manifest}, then push again'
        )
    if at.startswith(_REMOTES):
        return f'Door: {_ON_ORIGIN}'
    return f'Door: fix [tool.dev_lab.{table}] in {manifest}, then push again'

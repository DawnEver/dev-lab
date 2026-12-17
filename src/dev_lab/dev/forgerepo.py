"""``forge repo bootstrap --at <sha>`` (PROPOSED): the ONE door that gives an EMPTY family repo its first branches.

A repo created on the forge holds no branch, so its first trunk and integration push meets walls that cannot pass
before a branch exists: NO-MERGE-BASE (nothing to measure a range from), PUBLISH-IS-THE-LOCAL-REF (the two branches
are cut from one commit) and the pushgate (no part can stand PASS on a sha the forge has never seen). This door is
the recorded, once-only exit:

1. origin holds NO ref (refused otherwise, naming the normal doors; refused for good once the marker exists);
2. ``<sha>`` is in this checkout's history and its pyproject declares ``[tool.dev_lab.integrator]`` ``trunk`` and
   ``integration``;
3. ONE push creates ``refs/heads/<trunk>``, ``refs/heads/<integration>`` and the marker :data:`MARKER` at ``<sha>``
   -- the marker in the push IS its intent; the pre-push runner admits that push only through :func:`admit_push`,
   which re-checks every condition on git's own ref lines and origin's answer;
4. the bootstrap is recorded (a ``bypass`` metric under :data:`RULE_ID`) and printed.

ONCE ONLY: the marker tag lives on origin, the shared medium, so a second run -- even after the branches were
deleted -- is refused by :func:`admitted` and by the verb. The refusals on an empty origin name this door
(:func:`door_line`).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.hpc.declared import pyproject_at
from lab_commons.log import emit

from dev_lab.dev import metrics, netverb
from dev_lab.dev.githooks._gitread import parse_push_lines

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.githooks._gitread import PushLine

__all__ = ['DOOR', 'MARKER', 'RULE_ID', 'admit_push', 'admitted', 'declared_pair', 'door_line', 'main', 'refusal']

RULE_ID: Final = 'EMPTY-REPO-BOOTSTRAP'
#: The tag the bootstrap leaves on origin: its presence says the door has been used, so it never opens twice.
MARKER: Final = 'refs/tags/dev-lab/bootstrap'
DOOR: Final = 'python -m dev_lab.dev.forge repo bootstrap --at <declaring sha>'
#: The doors once origin holds a branch: the normal flow, never this one.
NORMAL: Final = (
    'push a lane or pr/<task>/integration as itself and land it by PR; the trunk moves only by `integrate promote`'
)

_GIT: Final = shutil.which('git') or 'git'
_ZERO: Final = '0' * 40
_TIMEOUT_S: Final = 120
#: A ``git ls-remote`` row: the sha and the ref.
_ROW: Final = 2


def door_line(*, created: bool) -> str:
    """The bootstrap door said under a refusal of a push that CREATES a branch; ``''`` for any other push."""
    if not created:
        return ''
    return f'    Door (origin holds no branch yet, {RULE_ID}): {DOOR}'


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    argv = [_GIT, '-C', str(root), *args]
    return _door.run(argv, capture_output=True, text=True, encoding='utf-8', check=False, timeout=_TIMEOUT_S)


def declared_pair(root: Path, sha: str) -> tuple[str, str] | None:
    """``(trunk, integration)`` that *sha*'s pyproject declares EXPLICITLY in ``[tool.dev_lab.integrator]``."""
    try:
        table = tomllib.loads(pyproject_at(root, sha)).get('tool', {}).get('dev_lab', {}).get('integrator', {})
    except OSError, ValueError, subprocess.CalledProcessError:
        return None
    trunk, integration = table.get('trunk'), table.get('integration')
    if isinstance(trunk, str) and isinstance(integration, str) and trunk and integration and trunk != integration:
        return trunk, integration
    return None


def remote_refs(root: Path, remote: str) -> list[str] | None:
    """Every ref *remote* holds (``git ls-remote``), or ``None`` when it cannot be read."""
    done = _git(root, 'ls-remote', remote)
    return _refs(done.stdout) if done.returncode == 0 else None


def _refs(listing: str) -> list[str]:
    """The ref names of ``git ls-remote`` output; any other line (a warning) is not one."""
    rows = (line.split() for line in listing.splitlines())
    return [row[1] for row in rows if len(row) == _ROW and len(row[0]) == len(_ZERO)]


def refusal(root: Path, sha: str, refs: Sequence[str] | None) -> str | None:
    """Why the door stays shut for *sha* on a remote holding *refs*, or ``None`` when it opens."""
    if refs is None:
        return (
            f'{RULE_ID}: origin could not be read, so its emptiness is unproven -- retry once `git ls-remote` answers'
        )
    if MARKER in refs:
        return f'{RULE_ID}: origin already carries {MARKER}; the bootstrap runs once only -- {NORMAL}'
    if refs:
        return f'{RULE_ID}: origin is not empty ({len(refs)} ref(s), e.g. {refs[0]}) -- {NORMAL}'
    if _git(root, 'merge-base', '--is-ancestor', sha, 'HEAD').returncode != 0:
        return f"{RULE_ID}: {sha[:12]} is not in this checkout's history -- name the commit declaring the integrator"
    if declared_pair(root, sha) is None:
        return (
            f'{RULE_ID}: {sha[:12]}:pyproject.toml declares no [tool.dev_lab.integrator] trunk and integration -- '
            'name the commit that declares both'
        )
    return None


def admitted(
    root: Path,
    push: Sequence[PushLine],
    remote: str,
    read: Callable[[Path, str], list[str] | None] = remote_refs,
) -> str | None:
    """The admission line for the bootstrap push *push* to *remote*, or ``None`` when it is not one.

    It is one exactly when every line CREATES its ref at one sha, the refs are that sha's declared trunk,
    integration and :data:`MARKER` -- all three -- and :func:`refusal` finds the door open.
    """
    sha = push[0].local_sha if push else ''
    pair = declared_pair(root, sha) if sha else None
    if pair is None:
        return None
    wanted = {f'refs/heads/{pair[0]}', f'refs/heads/{pair[1]}', MARKER}
    lines_ok = all(line.local_sha == sha and line.remote_sha == _ZERO for line in push)
    if not lines_ok or {line.remote_ref for line in push} != wanted or len(push) != len(wanted):
        return None
    if refusal(root, sha, read(root, remote)) is not None:
        return None
    return f'[githooks] pre-push: {RULE_ID} -- the bootstrap push of {pair[0]} and {pair[1]} at {sha[:12]} admitted'


def admit_push(root: Path, git_args: Sequence[str], stdin: str) -> bool:
    """The pre-push runner's first question: is git's *stdin* the bootstrap push (:func:`admitted`)? Said and logged.

    It is the one push no row judges: every row's refusal on an empty origin names this door.
    """
    push = parse_push_lines(stdin)
    said = admitted(root, push, git_args[1] if len(git_args) > 1 else 'origin')
    if said:
        emit(said)
        metrics.record(metrics.PUSH, root=root, repo=metrics.repo_of(root), vcs_ref_head_revision=push[0].local_sha)
    return bool(said)


def bootstrap(root: Path, at: str, remote: str = 'origin') -> int:
    """The verb: check, push once, record, print; ``0`` done, ``1`` refused."""
    resolved = _git(root, 'rev-parse', '--verify', '-q', f'{at}^{{commit}}').stdout.strip()
    if not resolved:
        emit(f'{RULE_ID}: {at!r} names no commit in {root.as_posix()}', err=True)
        return 1
    listed = netverb.run_network_verb([_GIT, 'ls-remote', remote], cwd=root, timeout=_TIMEOUT_S)
    refs = _refs(listed.attempts[-1].output) if listed.ok else None
    if why := refusal(root, resolved, refs):
        emit(why, err=True)
        return 1
    trunk, integration = declared_pair(root, resolved) or ('', '')
    specs = [f'{resolved}:refs/heads/{trunk}', f'{resolved}:refs/heads/{integration}', f'{resolved}:{MARKER}']
    pushed = netverb.run_network_verb([_GIT, 'push', remote, *specs], cwd=root, timeout=_TIMEOUT_S)
    if not pushed.ok:
        emit(f'{RULE_ID}: the bootstrap push failed -- {pushed.remedy}', err=True)
        return 1
    repo = metrics.repo_of(root)
    metrics.record(
        metrics.BYPASS, root=root, repo=repo, rule=RULE_ID, reason='bootstrap', vcs_ref_head_revision=resolved
    )
    emit(
        f'{RULE_ID}: {remote} bootstrapped at {resolved[:12]} -- created {trunk}, {integration} and {MARKER}; '
        f'the door is now shut. Next: git fetch {remote}, then {NORMAL}'
    )
    return 0


def main(argv: Sequence[str]) -> int:
    """``forge repo bootstrap --at <sha> [--remote origin]``."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.forge repo', description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    boot = verbs.add_parser('bootstrap', help='create the trunk and integration of an EMPTY origin, once')
    boot.add_argument('--at', required=True, help='the commit whose pyproject declares [tool.dev_lab.integrator]')
    boot.add_argument('--remote', default='origin')
    args = parser.parse_args(list(argv))
    root = Path(_git(Path.cwd(), 'rev-parse', '--show-toplevel').stdout.strip() or Path.cwd())
    return bootstrap(root, args.at, args.remote)


__provenance__ = ('original',)

"""DEPLOY-FROM-INTEGRATION: ``deploy-fleet`` ships what origin's integration holds, never a stale local checkout.

THE INCIDENT (2026-12-01). ``deploy-fleet`` renders every remote line from the code of the checkout it runs in, so a
workstation checkout behind ``origin/<integration>`` deployed the fixes it lacked as if they were landed: two failed
redeploys before the checkout was pulled. A venv stamped at other lock inputs ships code its own environment cannot
run either.

So before any account is reached :func:`kit_behind` fetches ``origin/<integration>`` and refuses the run when the
checkout's HEAD lacks that tip or its venv is stale against its lock (:func:`dev_lab.dev.venvfollow.stale`), naming
both doors: pull and sync, or ``--at-integration``, which :func:`at_integration` serves by deploying from a
temporary detached worktree of ``origin/<integration>``, bootstrapped by ``dep``, removed when the run ends.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import lab_commons.launch as _door
from lab_commons.config import section
from lab_commons.hpc.grants import AccessRefused
from lab_commons.log import emit

from dev_lab.dev import venvfollow
from dev_lab.dev.checkout import git_out
from dev_lab.dev.checkoutfollow import integration
from dev_lab.dev.diskusage import remove_tree
from dev_lab.dev.familyroot import family_root
from dev_lab.dev.harness import child_env
from dev_lab.dev.hpcaccount import session as hpcsession
from dev_lab.dev.hpcaccount.division import reached_machine
from dev_lab.dev.hpcaccount.spec import KIT
from dev_lab.dev.hpcaccount.transport import DEPLOY_S
from dev_lab.dev.prcurrent import fetch_ref
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.worktreeplace import home

__all__ = [
    'AT_INTEGRATION',
    'PINNED',
    'RULE',
    'at_integration',
    'deploy_gate',
    'kit_behind',
    'kit_checkout',
    'role_refusal',
    'say',
]

RULE = 'DEPLOY-FROM-INTEGRATION'
AT_INTEGRATION = '--at-integration'
#: The inner run's flag carrying the sha :func:`at_integration` cut its worktree at.
PINNED = '--pinned'
Fetch = Callable[[Path, str], str | None]
Integration = Callable[[Path], str | None]


def say(line: str) -> None:
    """One deploy-fleet line, flushed at once: a run killed mid-way (a caller's ``timeout``) keeps every line said.

    2026-12-04: a deploy run into a log file block-buffered its stdout; killed at its caller's 45 min ``timeout``, its
    log ended at the bootstrap although four accounts had deployed.
    """
    emit(line, flush=True)


def _is_kit(path: Path) -> bool:
    manifest = path / 'pyproject.toml'
    if not manifest.is_file():
        return False
    return tomllib.loads(manifest.read_text(encoding='utf-8')).get('project', {}).get('name') == KIT


def kit_checkout(
    *, here: Path | None = None, repos: Mapping[str, Any] | None = None, family: Path | None = None
) -> tuple[Path, bool] | str:
    """The KIT's checkout (dev-lab) and whether this code runs from it; else why none is found.

    Never the consumer repo whose venv merely installs dev_lab: measured 2026-12-03, ``deploy-fleet
    --at-integration`` run from a consumer checkout took its ``uv.lock`` as the kit's, bootstrapped a worktree of
    the CONSUMER (building its native wheel on a box that refused it), left both Ada hosts at the old kit. The running
    source tree when it is the kit's (*here*: this file), else the machine file's ``[repos] dev-lab`` (*repos*),
    else ``<family root>/dev-lab`` (*family*: the family root, default the cwd checkout's family root).
    """
    here = (here or Path(__file__)).resolve()
    running = next((up for up in here.parents if (up / 'uv.lock').is_file() and _is_kit(up)), None)
    if running is not None:
        return running, True
    repos = section('repos') if repos is None else repos
    named = Path(str(repos[KIT])).expanduser() if KIT in repos else (family or family_root(Path.cwd())) / KIT
    if _is_kit(named):
        return named, False
    return (
        f'{RULE}: this deploy-fleet runs dev_lab installed in {sys.prefix}, and no checkout of {KIT} is at {named}: '
        f'set [repos] {KIT} = "<path>" in the machine file, or run deploy-fleet from the {KIT} checkout'
    )


def kit_behind(
    root: Path,
    *,
    fetch: Fetch = fetch_ref,
    stale: Callable[[Path], str | None] = venvfollow.stale,
    integration_of: Integration = integration,
    pinned: str = '',
) -> str:
    """Why *root* cannot be the deploy's source (behind ``origin/<integration>``, a stale venv); ``''`` when it can.

    *pinned*: the integration sha :func:`at_integration` resolved ONCE and cut *root* at -- judged against it, never
    a fresh read of origin (measured 2026-12-03: integration moved during the worktree's env build and the re-read
    refused the deploy it had just prepared).
    """
    if (name := integration_of(root)) is None:
        return f'{RULE}: {root} declares no integration branch, so the deploy cannot be judged current'
    if not pinned and (why := fetch(root, name)) is not None:
        return f'{RULE}: origin/{name} could not be fetched, so {root} cannot be judged current: {why}'
    tip = pinned or _sha(root, f'refs/remotes/origin/{name}')
    head = (git_out(root, 'rev-parse', 'HEAD') or '').strip()
    gaps: list[str] = []
    if not tip or not head or git_out(root, 'merge-base', '--is-ancestor', tip, head) is None:
        gaps.append(f'its HEAD {head[:12] or "?"} lacks origin/{name} {tip[:12] or "?"}')
    if stale(root) is not None:
        gaps.append('its venv is stale against its lock')
    if not gaps:
        return ''
    return (
        f'{RULE}: {root} would deploy what it holds, and {"; ".join(gaps)}. Pull and sync it, then rerun:\n'
        f'git -C {root} pull --ff-only && {sys.executable} -m dev_lab.dev.dep --root {root} --sync\n'
        f'or deploy origin/{name} itself: rerun with {AT_INTEGRATION}'
    )


def deploy_gate(args: argparse.Namespace) -> int | None:
    """The deploy runs the KIT's current code (this module): its exit when it must not go on, else ``None``.

    ``--at-integration`` deploys from a worktree of the kit (dev-lab), never the consumer whose venv installs it,
    cut at ONE resolved sha the inner run is judged against (``--pinned``). A refusal names every account it stops.
    """
    who = ', '.join(args.account) or 'every account'
    found = kit_checkout()
    if isinstance(found, str):
        say(f'deploy-fleet: refused, {who} not deployed -- {found}')
        return 2
    kit, running = found
    if args.at_integration:
        rest = [*(f'--account={a}' for a in args.account), *(['--dry-run'] if args.dry_run else [])]
        return at_integration(kit, rest, say=say, ref=args.ref, refusal=lambda: role_refusal(args.account))
    why = kit_behind(kit, pinned=args.pinned) if running else (
        f'{RULE}: this runs dev_lab installed in {sys.prefix}, not the kit checkout {kit}, so what it '
        f'would deploy cannot be judged current: rerun with {AT_INTEGRATION}, or from {kit}'
    )  # fmt: skip
    if why:
        say(f'deploy-fleet: refused, {who} not deployed -- {why}')
        return 2
    return None


def _sha(root: Path, ref: str) -> str:
    return (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}') or '').strip()


def _pin(root: Path, name: str, ref: str, fetch: Fetch) -> str:
    """The ONE sha to deploy: origin/*name*'s tip, or *ref* when integration holds it; else why not (``RULE: ...``)."""
    if (why := fetch(root, name)) is not None:
        return f'{RULE}: origin/{name} could not be fetched: {why}'
    tip = _sha(root, f'refs/remotes/origin/{name}')
    pin = _sha(root, ref) if ref else tip
    if not pin or git_out(root, 'merge-base', '--is-ancestor', pin, tip) is None:
        return (
            f'{RULE}: --ref {ref} is not a commit on origin/{name} {tip[:12]}: name a sha integration holds, or drop '
            '--ref to deploy its tip'
        )
    return pin


def role_refusal(accounts: Sequence[str], *, reach: Callable[[Sequence[str]], object] | None = None) -> str | None:
    """Why the deploy of *accounts* is refused before any worktree: one needs the integrator role this run lacks.

    *reach* (default :func:`~dev_lab.dev.hpcaccount.division.reached_machine`) is every verb's one load, so only a
    selected account outside this machine's own reach -- a verification account on a research host -- needs the
    role: a research-only deploy proceeds without it. Any other refusal is left to the inner run to name.
    """
    try:
        (reach or reached_machine)(accounts)
    except AccessRefused as refused:
        return (
            f'deploy-fleet: refused before the worktree -- {refused}. Door: python -m dev_lab.dev.hpcaccount.session '
            'status; ask the user to approve `python -m dev_lab.dev.task request roles <task> integrator` (or to '
            'grant `python -m dev_lab.dev.hpcaccount.session request` to this session), then rerun from a checkout on '
            'that task'
        )
    except LookupError, ValueError, PermissionError:
        return None
    return None


def at_integration(
    root: Path,
    argv: Sequence[str],
    *,
    say: Callable[[str], None],
    fetch: Fetch = fetch_ref,
    run: Callable[..., Any] = _door.run,
    integration_of: Integration = integration,
    ref: str = '',
    refusal: Callable[[], str | None] = lambda: None,
) -> int:
    """Deploy ``origin/<integration>`` from a temporary worktree: bootstrap it, run ``deploy-fleet *argv*``, remove.

    The sha is resolved ONCE (origin's tip, or *ref* when it is already on integration), the worktree is cut at it and
    the inner run is judged against it (``--pinned``), so integration moving during the build refuses nothing.

    *refusal* refuses HERE, before the slow worktree and bootstrap (:func:`role_refusal` from the CLI), and the child
    -- in a detached worktree naming no task -- is
    passed this run's proving checkout (:data:`~dev_lab.dev.hpcaccount.session.CHECKOUT_ENV`), from which it verifies
    the same task grant itself.
    """
    name = integration_of(root)
    why = refusal() or ('' if name else f'deploy-fleet: refused -- {RULE}: {root} declares no integration branch')
    if why or not name:
        say(why)
        return 2
    checkout = str(hpcsession.proving_checkout()[0])
    say(f'[deploy] fetch -- origin/{name} into {root} (bounded by the network retry) ...')
    pin = _pin(root, name, ref, fetch)
    if pin.startswith(RULE):
        say(f'deploy-fleet: refused -- {pin}')
        return 2
    common = (git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir') or '').strip()
    main = Path(common).parent if common else root
    tree = home(main) / f'deploy-at-integration-{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}'
    git = ['git', '-C', str(main)]
    say(f'[deploy] worktree -- adding {tree} at {pin[:12]} ...')
    if run([*git, 'worktree', 'add', '--detach', str(tree), pin], check=False).returncode:
        say(f'deploy-fleet: refused -- {RULE}: could not add a worktree of origin/{name} {pin[:12]} at {tree}')
        return 2
    say(f'deploy-fleet: deploying origin/{name} {pin} from {tree}')
    try:
        bootstrap = [sys.executable, '-m', 'dev_lab.dev.dep', '--bootstrap', str(tree)]
        say(f'deploy-fleet: bootstrapping the worktree -- {" ".join(bootstrap)}')
        if rc := run(bootstrap, check=False).returncode:
            say(f'deploy-fleet: FAILED at bootstrap -- {RULE}: the worktree of origin/{name} at {tree} did not '
                f'bootstrap (exit {rc}; its lines above name the step). Door: remove that cause, then rerun with '
                f'{AT_INTEGRATION}')  # fmt: skip
            return 2
        python = tree.joinpath(*VENV_LAYOUTS[os.name])
        if rc := run([str(python), '-c', 'import dev_lab.dev.hpcaccount'], cwd=tree, check=False).returncode:
            say(f'deploy-fleet: FAILED at bootstrap -- {RULE}: the bootstrap of {tree} exited 0 but {python} cannot '
                f'import dev_lab.dev.hpcaccount (exit {rc}), so nothing is deployed from it. Door: '
                f'{" ".join(bootstrap)} to read why, then rerun with {AT_INTEGRATION}')  # fmt: skip
            return 2
        # -u: the inner run's lines reach the log as said, so a run killed mid-way still shows how far it got.
        inner = [str(python), '-u', '-m', 'dev_lab.dev.hpcaccount', 'deploy-fleet', *argv, PINNED, pin]
        say(
            f'deploy-fleet: bootstrapped; starting the deploy -- it waits up to {DEPLOY_S / 60:.0f} min for the '
            "remotes after a live serve tick ends: a caller's timeout shorter than that cuts it mid-deploy"
        )
        # The child runs in a detached worktree naming no task: it proves the role by THIS run's checkout.
        env = child_env({hpcsession.CHECKOUT_ENV: checkout})
        rc = run(inner, cwd=tree, check=False, env=env).returncode
        if rc:
            say(f'deploy-fleet: FAILED -- the deploy of origin/{name} from {tree} exited {rc}; each account says why')
        else:
            say('deploy-fleet: the deploy exited 0')
        return rc
    finally:
        _remove(git, tree, say=say, run=run)


def _remove(git: list[str], tree: Path, *, say: Callable[[str], None], run: Callable[..., Any]) -> None:
    r"""Remove the temporary *tree* past MAX_PATH; a tree left behind is reported by name.

    G-DEPLOY-TMP-LONGPATH: on Windows ``git worktree remove`` failed with 'Filename too long' on the tree's deep
    ``.venv`` and left it. Git runs with ``core.longpaths``; what it leaves is removed through the ``\\?\`` path
    (:func:`~dev_lab.dev.diskusage.remove_tree`) and its registration pruned.
    """
    if not run([*git, '-c', 'core.longpaths=true', 'worktree', 'remove', '--force', str(tree)], check=False).returncode:
        return
    try:
        remove_tree(tree)
    except OSError as why:
        say(f'deploy-fleet: {why}')
    run([*git, 'worktree', 'prune'], check=False)
    if tree.exists():
        say(f'deploy-fleet: LEFTOVER -- the temporary worktree {tree} could not be removed; delete it, then '
            f'git -C {git[2]} worktree prune')  # fmt: skip

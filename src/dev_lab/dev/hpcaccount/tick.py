"""ONE CRON TICK of the served repos on a cluster account: ``python -m dev_lab.dev.hpcaccount tick <repo>...``.

THE HOST REFRESHES AND SERVES (incident 2026-10-13): a repo served from its OWN venv cannot update
itself when the kit in that venv is too old to run -- the code that would update it is the code that
fails. So the cron line runs THIS, from the host's dev-lab checkout
(:func:`dev_lab.dev.hpcaccount.spec.tick_command`), and then THE HOST KIT's ``forge serve`` in the repo's
checkout (:func:`~dev_lab.dev.hpcaccount.spec.host_serve_argv`); the repo's venv only runs its producers.

THE TICK NEVER BUILDS (ONE-LOGIN-POLLER, user ruling 2026-11-27): a login node runs one poller per account, and
its tick does only git fetch, the forge, claims, Slurm's ``sbatch``/``squeue``/``sacct``/``scancel`` and reading
what jobs wrote. So it fetches and checks out each repo (:func:`dev_lab.dev.hpcaccount.steps.update`), reads the
key of its environment (:func:`~dev_lab.dev.hpcaccount.steps.env_key`, its committed lock among the inputs) and
serves it only when the live environment is stamped with that key (:func:`dev_lab.dev.hpcaccount.prep.prepared`).
A key that moved asks the PREP JOB for it (:func:`dev_lab.dev.hpcaccount.prep.submit`: the venv install, the
native build, the ``needs`` probes and uv's pin all run there) and releases the repo unserved this tick, naming
the key and what the job door said.

ONLY A VERIFICATION ACCOUNT SERVES (user ruling 2026-11-06): a tick on an account whose ``[deploy] role`` is not
``"verification"`` -- a research account a stale cron line survived on -- refreshes, then refuses to serve, exit 2
naming the role; its own ``hpcaccount deploy`` removes the line (:func:`dev_lab.dev.hpcaccount.spec.ticked`). The
one exception is a research account's ON-DEMAND pass, ``tick <repo> --request <PR n>`` (user ruling D124(1)): the
session holding the allocation starts it (``forge request --run``), and it claims only that request.
"""

from __future__ import annotations

import getpass
import shlex
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Final

from lab_commons.config import config_path
from lab_commons.hpc.declared import REFUSALS
from lab_commons.log import emit

from dev_lab.dev import nativelock
from dev_lab.dev.forgealarm import Alarm, sound
from dev_lab.dev.forgeclaim import this_machine, this_seat
from dev_lab.dev.forgefleet import serve_off
from dev_lab.dev.forgehosts import card_host, mark_held
from dev_lab.dev.forgeoutbox import unprompted_client
from dev_lab.dev.hpcaccount import prep, tickload, tickquota
from dev_lab.dev.hpcaccount.checks import ALWAYS, PINNED_RUST, broken_toolchain, follow_uv, runs, said, tool_plan
from dev_lab.dev.hpcaccount.grantslice import RERENDER
from dev_lab.dev.hpcaccount.spec import (
    KIT,
    RESEARCH,
    VERIFICATION,
    Deployment,
    Repo,
    checkout_of,
    host_serve_argv,
    load,
    served,
    serves_here,
    uv_placement,
)
from dev_lab.dev.hpcaccount.steps import Step, Tools, build, declared, env_key, prune_uv, sharing_cache, update
from dev_lab.dev.hpcaccount.tickwall import WALL, Wall, within
from dev_lab.dev.lockcheck import TOOLCHAIN
from dev_lab.dev.roles import Unbound
from dev_lab.dev.tickholder import Holder

__all__ = ['account', 'announce_held', 'prep_build', 'prep_retry', 'refresh_kit', 'skipped', 'tick']


def _mark_card(checkout: Path, host: str, held: dict[str, Any]) -> str:
    """Republish *host*'s card on *checkout*'s forge carrying *held* (:func:`dev_lab.dev.forgehosts.mark_held`)."""
    return mark_held(unprompted_client(checkout), host, held)


def account() -> str:
    """The cluster account this tick runs as."""
    return getpass.getuser()


def _refresh(step: Step, spec: Deployment, home: Path, repo: Repo, submit: prep.Submit) -> str:
    """Fetch and check out *repo*'s ref, then serve only an environment built for its inputs; else why not.

    Nothing is built here (ONE-LOGIN-POLLER): an environment whose key moved is asked of the prep job.
    """
    if rc := update(step, spec, home, repo):
        return f'its checkout update exited {rc}'
    checkout = checkout_of(spec, repo)
    try:
        builds = declared(checkout)
        if not builds.install:
            return 'it declares no [tool.lab_commons.hpc] install'
        key = env_key(step, spec, repo, builds)
    except REFUSALS as why:
        return str(why)
    if prep.prepared(checkout, key):
        return ''
    if unlocked := nativelock.refusal(checkout):  # refused before any sbatch: the job would resolve crates fresh
        return unlocked
    said = submit(
        checkout, key, python=spec.python, root=spec.root, script=prep.job_script(spec, repo), kit=prep.kit_of(spec)
    )
    return f'its environment is not yet built for key {key[:12]} -- a Slurm prep job builds it, never the tick: {said}'


_runs = runs
_said = said

#: The tools a broken rust toolchain stops: their probe's message names it (:func:`~.checks.broken_toolchain`).
_RUST: Final = ('cargo', 'rustc')


class _Heal:
    """ONE reinstall of a rust toolchain rustup reports broken, in the checkout (its pin applies); then refused by name.

    Measured 2026-12-06: an install a full quota cut short left ``missing manifest in toolchain 'stable-...'``, and
    every env build failed in maturin's ``cargo metadata`` until the toolchain was reinstalled. The reinstall runs at
    most once per job whatever reported it (a probe, the pinned install, the build); a toolchain still broken after
    it is the quota's to answer, so the refusal names that door and the retry.
    """

    def __init__(self, step: Step, here: str, name: str) -> None:
        self.step, self.here, self.name, self.done = step, here, name, ''

    def __call__(self, text: str) -> bool:
        """Whether *text* reports a broken toolchain and it was reinstalled now; a second report raises the refusal."""
        if not (tc := broken_toolchain(text)):
            return False
        if self.done:
            raise _StillBroken(self.refusal(tc, text))
        self.done = tc
        emit(f'[prep-build] {self.name}: broken rust toolchain {tc} (an interrupted install); reinstalling it once')
        quoted = shlex.quote(tc)
        reinstall = f'rustup toolchain uninstall {quoted} && rustup toolchain install {quoted} --profile minimal'
        self.step.change(f'reinstall the rust toolchain {tc}', [*self.step.tools.sh, f'{self.here} && {reinstall}'])
        return True

    def found(self, tool: str) -> bool:
        """Whether *tool* runs in the checkout; a rust tool whose probe names a broken toolchain heals, re-probed."""
        sh = self.step.tools.sh
        if _runs(sh, self.here, tool):
            return True
        if tool not in _RUST or not self(_said(sh, self.here, tool)):
            return False
        if _runs(sh, self.here, tool):
            return True
        self(_said(sh, self.here, tool))  # still broken: refused by name
        return False

    def again(self, rc: int, what: str, rerun: Callable[[], int]) -> int:
        """*rc* of a step; a failure naming a broken toolchain heals it and runs *what* once more (refused if still)."""
        if not rc or not self(self.step.output):
            return rc
        emit(f'[prep-build] {self.name}: {what} once more after the toolchain reinstall')
        if rc := rerun():
            self(self.step.output)  # still broken: refused by name
        return rc

    def refusal(self, tc: str, text: str) -> str:
        first = next((line.strip() for line in text.splitlines() if tc in line), tc)
        user = account()
        return (
            f'the rust toolchain {tc} is still broken after one reinstall ({first}) -- an install cut '
            f'short by a full quota leaves it so: read the quota with `python -m dev_lab.dev.hpcaccount retention '
            f'--account {user} --census`, free space, then `{prep.RETRY.format(account=user, repo=self.name)}`'
        )


class _StillBroken(Exception):
    """A rust toolchain still broken after its one reinstall; the message is the refusal with its door."""


def prep_build(name: str, *, home: Path, config: Path | None = None, tools: Tools | None = None) -> int:
    """The prep job's body, ON A COMPUTE NODE: uv to its pin, *name*'s tools, its environment, the uv cache pruned.

    The tools are ``uv``, ``rclone`` and the repo's ``needs``, each probed by its ``--version`` IN THE CHECKOUT on the
    node (so its ``rust-toolchain.toml`` applies) and one that does not run installed through its one installer
    (:func:`~dev_lab.dev.hpcaccount.checks.tool_plan`), else refused by name. A ``cargo`` need of a checkout pinning
    its toolchain gets that toolchain (``rustup toolchain install`` reads the pin). A toolchain rustup reports broken
    -- by a rust probe, the pinned install or the build -- is reinstalled once (:class:`_Heal`) and the step taken
    again. Every tool is probed again after the installs; then :func:`~dev_lab.dev.hpcaccount.steps.build`, the needs
    stamped as proven (:func:`~dev_lab.dev.hpcaccount.prep.stamp_tools`, what admits a part needing them) and the
    account's ONE uv cache pruned. 0 built (or already current); 2 refused, the reason printed -- the job's log is
    what the tick's next submit names.
    """
    path = config or config_path()
    try:
        spec = load(path)
    except ValueError as refused:
        emit(f'[prep-build] refused: {refused}', err=True)
        return 2
    repo = next((one for one in spec.repos if one.name == name), None) if spec else None
    if spec is None or repo is None:
        emit(f'[prep-build] refused: {name} is not a repo of [deploy] in {path}', err=True)
        return 2
    step = Step(tools or Tools(), dry=False)
    if lagging := follow_uv():
        emit(f'[prep-build] {lagging}', err=True)
    checkout = checkout_of(spec, repo)
    here = f'cd {shlex.quote(str(checkout))}'  # a pinned toolchain applies in its checkout
    heal = _Heal(step, here, name)
    try:
        needs = declared(checkout).needs
        installs, uninstallable = tool_plan(needs, found=heal.found)
        cache = {
            'UV_CACHE_DIR': str(uv_placement(spec).cache)
        }  # `uv tool install`: the ONE cache, not the user default
        for tool, script in installs:
            step.change(f'install {tool}: {script}', [*step.tools.sh, sharing_cache(script)], env=cache)
        if 'cargo' in needs and (checkout / TOOLCHAIN).is_file():
            pin = [*step.tools.sh, f'{here} && {PINNED_RUST}']
            pinned = partial(step.change, f'install the toolchain {TOOLCHAIN} pins', pin)
            heal.again(pinned(), 'installing the pinned toolchain', pinned)
        if lacking := [tool for tool in dict.fromkeys([*ALWAYS, *needs]) if not _runs(step.tools.sh, here, tool)]:
            none = f' ({", ".join(uninstallable)} has no installer)' if uninstallable else ''
            emit(
                f'[prep-build] {name}: this node lacks {", ".join(lacking)}{none} -- ask for it on the compute nodes, '
                'or link it into ~/.local/bin; the next tick asks again',
                err=True,
            )
            return 2
        nativelock.refuse(checkout)
        rebuild = partial(build, step, spec, home, repo)
        rc = heal.again(rebuild(), 'building', rebuild)
    except (*REFUSALS, nativelock.UnlockedNative, _StillBroken) as why:
        emit(f'[prep-build] {name} refused: {why}', err=True)
        return 2
    if rc:
        return rc
    prep.stamp_tools(checkout, needs)
    return prune_uv(step, spec)


def _declared(name: str, path: Path) -> tuple[Deployment, Repo] | str:
    """The deployment *path* declares and its repo *name*; else why this tick has none -- named, never a traceback."""
    try:
        spec = load(path)
    except ValueError as refused:
        return str(refused)
    repo = next((one for one in spec.repos if one.name == name), None) if spec else None
    if spec is None or repo is None:
        return f'{name} is not a served repo of [deploy] in {path}'
    return spec, repo


def prep_retry(
    name: str,
    *,
    config: Path | None = None,
    tools: Tools | None = None,
    submit: prep.Submit = prep.submit,
    say: Callable[[str], None] = emit,
) -> int:
    """ON the account (``prep-retry-here``): ask *name*'s prep job again over a failure, for its current key.

    Nothing is built here (ONE-LOGIN-POLLER); an environment already current is said and nothing submitted.
    2 refused, else 0.
    """
    found = _declared(name, config or config_path())
    if isinstance(found, str):
        say(f'prep-retry: refused -- {found}')
        return 2
    spec, repo = found
    checkout = checkout_of(spec, repo)
    try:
        key = env_key(Step(tools or Tools(), dry=False), spec, repo, declared(checkout))
    except REFUSALS as why:
        say(f'prep-retry: {name}: refused -- {why}')
        return 2
    if prep.prepared(checkout, key):
        say(f'prep-retry: {name}: its environment is current (key {key[:12]}); nothing submitted')
        return 0
    script = prep.job_script(spec, repo)
    said = submit(checkout, key, python=spec.python, root=spec.root, script=script, kit=prep.kit_of(spec), retry=True)
    say(f'prep-retry: {name}: key {key[:12]}: {said}')
    return 2 if said == prep.ABSENT or said.startswith(prep.NO_ROUTE) else 0


def _ours(spec: Deployment, repo: Repo) -> bool | str:
    """Whether this account serves *repo*; else why the family's binding cannot be read."""
    try:
        return serves_here(spec, repo)
    except Unbound as undeclared:
        return str(undeclared)
    except ValueError as refused:  # the layered reader's own refusal (lab_commons.config.section)
        return f'{refused} -- {RERENDER}'


def skipped(
    names: list[str], *, home: Path, config: Path | None = None, slow: Callable[..., str] = tickload.slow
) -> str:
    """Why this whole tick of *names* is skipped because the cluster is slow (:mod:`.tickload`); ``''`` runs it.

    The lines are the account's ``[schedule]``; a declaration that cannot be read decides nothing here -- each
    repo's own tick names it.
    """
    found = _declared(names[0], config or config_path()) if names else ''
    if isinstance(found, str):
        return ''
    spec, _repo = found
    if why := slow(home, Path(spec.root), spec.slow):
        emit(f'[tick] skipped, nothing refreshed or served this tick: {why} (tickload; the next tick reads again)')
    return why


def refresh_kit(
    names: list[str],
    *,
    home: Path,
    config: Path | None = None,
    tools: Tools | None = None,
    submit: prep.Submit = prep.submit,
) -> int:
    """Refresh the KIT checkout at its declared ref when the tick of *names* does not already name it; 2 when not.

    D213 (option A): an account's tick ALWAYS refreshes the dev-lab kit, whatever forge hosts dev-lab and whether
    or not it is served here -- for refresh only, never to serve it. It is the same refresh a ticked repo gets
    (:func:`_refresh`: the checkout moved, an environment whose key moved asked of the prep job), under the tick's
    one lock, so the kit keeps one writer. A failure is named in the tick log with its UTC time (the log carries no
    other clock; ``look ... kit`` reads the last such line) and never stops serving the others; ``forge serve`` names
    the kit drift it leaves on the next status (:mod:`dev_lab.dev.forgeserveunread`).
    """
    if KIT in names:
        return 0  # its own tick refreshes it
    found = _declared(KIT, config or config_path())
    step = Step(tools or Tools(), dry=False)
    if why := found if isinstance(found, str) else _refresh(step, found[0], home, found[1], submit):
        emit(f'[tick] kit {KIT} not refreshed this tick at {datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}: {why}', err=True)
    return 2 if why else 0


def tick(
    name: str,
    *,
    home: Path,
    config: Path | None = None,
    tools: Tools | None = None,
    run: Callable[..., Any] = within,
    alarm: Callable[[Alarm], object] = sound,
    submit: prep.Submit = prep.submit,
    wall: Wall | None = None,
    request: int = 0,
    mark: Callable[[Path, str, dict[str, Any]], str] = _mark_card,
) -> int:
    """One cron tick of served repo *name*: THE HOST refreshes, then serves it with its own kit.

    Runs from the host's dev-lab checkout, never the repo's venv (incident 2026-10-13: a repo venv
    whose old ``forge serve`` exited 2 every tick could never run the code that would update it). *name*
    follows its declared ref and is served only from an environment built for its inputs (its committed lock among
    them); one whose inputs moved is asked of the prep job (*submit*, :func:`dev_lab.dev.hpcaccount.prep.submit`)
    and RELEASED this tick with its reason, exit 2, as is a repo that cannot be refreshed. A repo whose checkout
    declares no ``hpc`` producer is refreshed and not served.

    With a *wall* (:mod:`dev_lab.dev.hpcaccount.tickwall`) each phase is named in the tick's holder record and the
    serve runs within what is left of it; a wall spent before *name*'s serve (by a refresh, or another repo's serve)
    serves nothing this tick and publishes on *name*'s host card what the wall went to (*mark*,
    :meth:`~dev_lab.dev.hpcaccount.tickwall.Wall.unserved`); the next tick serves it first (:func:`~.tickwall.order`).

    BEFORE THE REFRESH the account's quota is judged (:mod:`~dev_lab.dev.hpcaccount.tickquota`): ``storage`` alarm at
    ``[retention] pressure``, and the account's own ``retention --cluster --apply`` at ``refuse``.

    THE SHARED KIT HAS ONE WRITER: only the kit's own refresh moves the host checkout, and the account's one tick
    holds the one lock (ONE-LOGIN-POLLER); every other repo's refresh reads it. Measured 2026-10-19 (Ada): every
    repo's tick also updated it, each under only its own repo's flock, and concurrent ticks collided on
    ``.git/index.lock``. Serving is the host kit's ``forge serve`` in the repo's
    checkout (:func:`~dev_lab.dev.hpcaccount.spec.host_serve_argv`), never the repo venv's.
    """
    found = _declared(name, config or config_path())
    if isinstance(found, str):
        emit(f'[tick] refused: {found}', err=True)
        return 2
    spec, repo = found
    step = Step(tools or Tools(), dry=False)
    checkout = checkout_of(spec, repo)
    tickquota.guard(step, root=spec.root, checkout=checkout, home=home, repo=repo.url, who=account(), alarm=alarm)
    if wall is not None:
        wall.phase(f'refreshing {name}')
    if why := _refresh(step, spec, home, repo, submit):
        emit(f'[tick] {name} released, not served this tick: {why}', err=True)
        return 2
    on_demand = bool(request) and spec.role == RESEARCH  # D124(1): one pass of one pinned request, no cron
    if spec.role != VERIFICATION and not on_demand:
        role = spec.role or 'undeclared'
        emit(f'[tick] {name} refused to serve: [deploy] role is {role}; only a {VERIFICATION} account serves', err=True)
        return 2
    ours = True if on_demand else _ours(spec, repo)
    if isinstance(ours, str):
        emit(f'[tick] {name} released, not served this tick: {ours}', err=True)
        return 2
    if not on_demand:
        here = served(spec)
        serve_off({one.name: one.name in here for one in spec.repos}, account(), alarm=alarm, repo=repo.url)
    if not ours:
        return 0  # checked out and fresh; its producer is not the HPC, so this account never serves its queue
    unserved = partial(announce_held, name, config=config, mark=mark)
    return _serve(name, checkout, run, wall, unserved, only=request if on_demand else 0)


def _serve(
    name: str,
    checkout: Path,
    run: Callable[..., Any],
    wall: Wall | None,
    unserved: Callable[[Holder], str],
    *,
    only: int = 0,
) -> int:
    """The host kit's ``forge serve`` in *checkout*, within what is left of *wall*; when it is spent, *unserved*."""
    if wall is not None:
        if not wall.left():
            emit(wall.ended('ended at its wall'), err=True)
            if (skipped := wall.unserved()) is not None:
                emit(unserved(skipped), err=True)
            return WALL
        wall.serving(name)
    argv = host_serve_argv() + (['--only-request', str(only)] if only else [])
    return run(argv, cwd=checkout, check=False, wall=wall).returncode


def announce_held(
    name: str,
    holder: Holder,
    *,
    config: Path | None = None,
    mark: Callable[[Path, str, dict[str, Any]], str] = _mark_card,
) -> str:
    """Publish on *name*'s host card that its tick is held by *holder*; what happened, as one line.

    The card's ``ticked`` stays the holder's last, so ``forge queue`` reads ``tick held <age> in <phase>`` where it
    guessed STALE (measured 2026-11-23). A forge that cannot be reached is said, never fatal: the cron log has the line.
    """
    found = _declared(name, config or config_path())
    if isinstance(found, str):
        return f'[tick] {name}: the held card was not published: {found}'
    spec, repo = found
    held = {'pid': holder.pid, 'since': holder.since, 'phase': holder.phase}
    try:
        done = mark(checkout_of(spec, repo), card_host(this_machine(), this_seat()), held)
    except (OSError, RuntimeError, ValueError) as failed:  # ForgeCallFailed and NoCredential among them
        return f'[tick] {name}: the held card was not published: {failed}'
    return f'[tick] {name}: host card marked held ({done})'

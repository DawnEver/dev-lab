"""The deployment's changing steps: run-or-print, and the checkout and venv each served repo needs.

Every changing action goes through :class:`Step`, which under ``--dry-run`` only prints it.
"""

from __future__ import annotations

import shlex
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.hpc.builds import Builds, cargo_target, key_of, read_builds
from lab_commons.hpc.shell import UV_CACHE_LOCK_FD
from lab_commons.log import emit

from dev_lab.dev import boxmigrate, nativelock, venvcurrent, venvpointer
from dev_lab.dev._dep_aftersync import generate_ir
from dev_lab.dev.harness import child_env
from dev_lab.dev.hpcaccount import selfclean
from dev_lab.dev.hpcaccount.checkout import clone, converge, read_only
from dev_lab.dev.hpcaccount.checks import LOGIN_MARK, login_files, login_line
from dev_lab.dev.hpcaccount.cronline import crontab_refusal, deployed, merge_crontab
from dev_lab.dev.hpcaccount.spec import Deployment, Repo, checkout_of, uv_placement

__all__ = [
    'STAMP',
    'Step',
    'Tools',
    'build',
    'crontab',
    'declared',
    'env_key',
    'login',
    'prune_uv',
    'sharing_cache',
    'uncrontab',
    'update',
]

#: The stamp in a live environment naming the key it was built for (:func:`env_key`): written last, by the build.
STAMP: Final = '.lab-deploy-env'


@dataclass(frozen=True)
class Tools:
    """The argv prefix of every program the deploy runs; a test swaps in fakes."""

    git: tuple[str, ...] = ('git',)
    crontab: tuple[str, ...] = ('crontab',)
    uv: tuple[str, ...] = ('uv',)
    sh: tuple[str, ...] = ('bash', '-lc')
    id: tuple[str, ...] = ('id',)
    sacctmgr: tuple[str, ...] = ('sacctmgr',)
    rclone: tuple[str, ...] = ('rclone',)


class Step:
    """Runs or, under ``--dry-run``, only prints each changing action; read-only calls always run."""

    def __init__(self, tools: Tools, *, dry: bool, path: str = '') -> None:
        """Run through *tools*; *dry* prints each changing action instead; *path*, when set, is every change's PATH."""
        self.tools, self.dry, self.path = tools, dry, path
        self.output = ''  # the last change's stdout and stderr: what a failed step reads to clean after itself

    def read(self, argv: Sequence[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        """Run a READ-ONLY *argv*, also under ``--dry-run``."""
        return _door.run(argv, input=stdin, capture_output=True, text=True, encoding='utf-8', check=False)

    def change(
        self,
        what: str,
        argv: Sequence[str],
        *,
        stdin: str | None = None,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> int:
        """Run a CHANGING *argv* and print its tail; under ``--dry-run`` print *what* only."""
        if self.dry:
            emit(f'  [dry-run] {what}')
            return 0
        emit(f'  {what}')
        done = _door.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
            cwd=cwd,
            env=child_env({'PATH': self.path} if self.path else {}, env or {}),
        )
        self.output = done.stdout + done.stderr
        for line in self.output.strip().splitlines()[-20:]:
            emit(f'    | {line}')
        return done.returncode


def sharing_cache(script: str) -> str:
    """*script* run holding the account's ONE uv cache lock (``$UV_CACHE_DIR.lock``) SHARED, as every run's build does.

    The lock is :mod:`lab_commons.hpc.shell`'s (:data:`~lab_commons.hpc.shell.UV_CACHE_LOCK_FD`): builds share it,
    a prune takes it exclusive or skips (:func:`prune_uv`). Measured 2026-12-01 (20:15-20:30Z, ``deploy-fleet``):
    the deploy's prep jobs installed and pruned the cache no run's build could see, beside in-flight env builds.
    """
    fd = UV_CACHE_LOCK_FD
    return f'exec {fd}> "$UV_CACHE_DIR.lock"; flock -s {fd}\n{script}'


def _key(step: Step, checkout: Path, paths: Sequence[str], *recipe: str) -> str:
    oids = {}
    for path in paths:
        done = step.read([*step.tools.git, '-C', str(checkout), 'rev-parse', '--verify', '-q', f'HEAD:{path}'])
        oids[path] = done.stdout.strip() if done.returncode == 0 else 'absent'
    return key_of(oids, *recipe)


def declared(checkout: Path) -> Builds:
    """The ``[tool.lab_commons.hpc]`` declaration in *checkout*; empty when it has none."""
    pyproject = checkout / 'pyproject.toml'
    return read_builds(pyproject.read_text(encoding='utf-8')) if pyproject.is_file() else Builds()


def env_key(step: Step, spec: Deployment, repo: Repo, builds: Builds | None = None) -> str:
    """The key of *repo*'s environment: its dependency inputs' blobs (its lock among them), its install, python, needs.

    The one definition the deploy's build stamps and the tick's readiness reads (:func:`dev_lab.dev.hpcaccount.prep.
    prepared`), so both agree on what "current" means. *builds* is the checkout's declaration when already read.
    """
    checkout = checkout_of(spec, repo)
    builds = declared(checkout) if builds is None else builds
    inputs = builds.dependency_inputs or ('pyproject.toml', 'uv.lock')
    return _key(step, checkout, inputs, builds.install, spec.python, *builds.needs)


def _stamped(path: Path, key: str) -> bool:
    return path.is_file() and path.read_text(encoding='utf-8') == key


def build(step: Step, spec: Deployment, _home: Path, repo: Repo) -> int:
    """Build *repo*'s ``.venv`` and native build, each skipped while its input key is unchanged.

    The venv is exactly what the repo's committed lock pins (PIN + FRESHNESS, user ruling 2026-10-17): nothing is
    installed over it, so the lab-commons a repo's producers import is the one its commit was tested with.

    A changed key BUILDS BESIDE (:func:`dev_lab.dev.venvcurrent.fresh`) and is published only after the install
    succeeded: a tick running from the live environment never sees it rewritten under it, and a failed build is
    abandoned with the live one untouched. The passed-over environment is left for ``venvprune``.
    """
    checkout = checkout_of(spec, repo)
    if step.dry:
        step.change(f'{repo.name}: build .venv with its [tool.lab_commons.hpc] install (e.g. uv sync --extra dev)', [])
        step.change(f'{repo.name}: its native build, when declared, into {checkout / ".lab-native"}', [])
        step.change(f'{repo.name}: box ledger migration, when its lab-commons provides the verb', [])
        step.change(f'{repo.name}: its declared IR generated (irschema generate), when it declares one', [])
        return 0
    builds = declared(checkout)
    if not builds.install:
        emit(f'  {repo.name} declares no [tool.lab_commons.hpc] install; refused', err=True)
        return 2
    env = {
        'UV_PYTHON': spec.python,
        'UV_PYTHON_PREFERENCE': 'only-managed',
        'UV_CACHE_DIR': str(uv_placement(spec).cache),
        'UV_LINK_MODE': uv_placement(spec).link,
        **nativelock.LOCKED_ENV,  # maturin through uv runs cargo --locked: crates as the committed lock pins
    }
    key = env_key(step, spec, repo, builds)
    live = venvpointer.current(checkout)  # the one rule (dev-lab #641): the env a launch there takes
    env['UV_PROJECT_ENVIRONMENT'] = str(live)
    if _stamped(live / STAMP, key):
        emit(f'  {repo.name}: {live.name} current (key {key[:12]})')
    else:
        beside = _beside(step, repo.name, checkout, builds.install, env)
        if isinstance(beside, int):
            return beside
        beside.mkdir(parents=True, exist_ok=True)
        (beside / STAMP).write_text(key, encoding='utf-8')
        try:
            emit(f'  {repo.name}: {venvcurrent.publish(checkout, beside)}')
            for line in venvcurrent.reclaim(checkout):  # superseded envs go at the switch; a held one is kept
                emit(f'  {repo.name}: {line}')
        except venvcurrent.PublishRefused as refused:
            emit(f'  {repo.name}: REFUSED: {refused}')
            return 1
    # LEDGER-MIGRATES-ON-INSTALL: every deploy, idempotent, so a venv stamped before the verb existed migrates too
    python = str(venvpointer.current(checkout) / 'bin' / 'python')
    if rc := boxmigrate.migrate(python) or generate_ir(checkout, python, run=_door.run):  # git-ignored: a fresh clone
        return rc
    return _native(step, spec.root, checkout, builds, {**env, 'ENV_KEY': key}) if builds.native_build else 0


def _beside(step: Step, name: str, checkout: Path, install: str, env: dict[str, str]) -> Path | int:
    """Build a fresh env beside the live one; a failure removes its own output (:mod:`.selfclean`), its rc returned.

    A failure on the uv git cache removes the damaged checkout of the failing commit and builds once more.
    """
    cache = Path(env['UV_CACHE_DIR'])
    for attempt in range(2):
        beside = venvcurrent.fresh(checkout)
        env['UV_PROJECT_ENVIRONMENT'] = str(beside)
        if not (
            rc := step.change(f'{name}: {install}', [*step.tools.sh, sharing_cache(install)], cwd=checkout, env=env)
        ):
            return beside
        venvcurrent.abandon(beside)
        for path in selfclean.uv_temporaries(cache):
            emit(f'  {name}: removed the failed build -- its uv temporary {path}')
        damaged = selfclean.damaged_git(cache, step.output) if attempt == 0 else []
        for path in damaged:
            emit(f'  {name}: removed the damaged uv git checkout {path}; building once more')
        if not damaged:
            return rc
    return rc


def prune_uv(step: Step, spec: Deployment) -> int:
    """``uv cache prune`` of the account's ONE cache after the venvs: what no env links any more goes now.

    Only under the cache lock held EXCLUSIVE without waiting (:func:`sharing_cache`): while any build -- a run's
    env, another deploy's -- holds it shared, the prune is skipped, never racing that build's extraction.
    """
    cache, fd = uv_placement(spec).cache, UV_CACHE_LOCK_FD
    prune = shlex.join([*step.tools.uv, 'cache', 'prune', '--cache-dir', str(cache)])
    script = (
        f'exec {fd}> "$UV_CACHE_DIR.lock"; flock -xn {fd} || '
        f'{{ echo "a build holds $UV_CACHE_DIR.lock: not pruned, retention prunes later"; exit 0; }}; {prune}'
    )
    step.change(f'uv cache prune --cache-dir {cache}', [*step.tools.sh, script], env={'UV_CACHE_DIR': str(cache)})
    return 0  # a prune that failed frees nothing; retention prunes again


def _native(step: Step, root: str, checkout: Path, builds: Builds, env: dict[str, str]) -> int:
    """The repo's native build into ``<checkout>/.lab-native``, in its native key's own cargo target."""
    key = _key(step, checkout, builds.native_inputs, builds.native_build, env['UV_PYTHON'], env.pop('ENV_KEY'))
    out = checkout / '.lab-native'
    stamp = out / '.lab-deploy-native'
    if _stamped(stamp, key):
        emit(f'  {checkout.name}: native build current (key {key[:12]})')
        return 0
    native = f'mkdir -p "$CARGO_TARGET_DIR" && exec 8> "$CARGO_TARGET_DIR.lock" && flock 8 && {builds.native_build}'
    script = sharing_cache(native)
    env |= {'LAB_CI_NATIVE': str(out), 'CARGO_TARGET_DIR': str(Path(root) / cargo_target(key))}
    if rc := step.change(
        f'{checkout.name}: native {builds.native_build}', [*step.tools.sh, script], cwd=checkout, env=env
    ):
        return rc
    out.mkdir(parents=True, exist_ok=True)
    stamp.write_text(key, encoding='utf-8')
    return 0


def update(step: Step, spec: Deployment, home: Path, repo: Repo) -> int:
    """Clone *repo*, or converge its checkout on the declared ref; then its submodules at their pinned commits.

    An existing checkout is made the ref whatever an interrupted deploy left (:func:`.checkout.converge`); what it
    held of its own is reported and dropped. Either way it is left read-only (:func:`.checkout.read_only`). A path
    dependency into a submodule cannot resolve in a checkout without its submodules.
    """
    checkout, git = checkout_of(spec, repo), step.tools.git
    rc = converge(step, checkout, repo) if (checkout / '.git').exists() else clone(step, checkout, repo)
    rc = rc or read_only(step, home, checkout)
    if rc or not (checkout / '.gitmodules').is_file():
        return rc
    return step.change(
        f'{repo.name}: git submodule update --init --recursive',
        [*git, '-C', str(checkout), 'submodule', 'update', '-q', '--init', '--recursive'],
    )


def crontab(step: Step, lines: Sequence[str]) -> int:
    """Replace this tool's marked crontab lines with *lines*, every other line kept; each line dropped is printed.

    Refused, nothing written, when the crontab it would write holds more than the one poller (ONE-LOGIN-POLLER,
    :func:`~dev_lab.dev.hpcaccount.cronline.crontab_refusal`): *lines* of more than one, or an unmarked family
    line kept.
    """
    listed = step.read([*step.tools.crontab, '-l'])
    current = listed.stdout if listed.returncode == 0 else ''
    if listed.returncode and 'no crontab' not in listed.stderr:
        emit(f'  crontab -l exited {listed.returncode}: {listed.stderr.strip()}', err=True)
        return 2
    wanted = merge_crontab(current, lines)
    if lines and (why := crontab_refusal(wanted)):
        emit(f'  crontab refused, nothing written: {why}', err=True)
        return 2
    if wanted == current:
        emit(f'  crontab: the {len(lines)} marked line(s) are already in place')
        return 0
    for line in current.splitlines():
        if deployed(line) and line not in lines:
            emit(f'  crontab: remove {line}')
    return step.change(
        f'crontab: write {len(lines)} marked line(s), every other line kept', [*step.tools.crontab, '-'], stdin=wanted
    )


#: The ruling a non-serving account's deploy names when it removes or refuses a scheduled line.
RESEARCH_NO_CRON: Final = 'research hosts carry no scheduled task (user rulings 2026-12-02, 2026-12-05)'


def uncrontab(step: Step, role: str) -> int:
    """A non-serving account has NO cron (:data:`RESEARCH_NO_CRON`): no line written, a marked one removed.

    A line this tool did not write is the account owner's: it is reported by the ruling, never deleted.

    Only a crontab that READS and holds a line a deploy wrote is rewritten: a cluster that forbids crontab (Cirrus,
    measured 2026-11-20) can hold no line, so its refusal is said and the deploy goes on.
    """
    emit(f'[cron] none on a {role} account ({RESEARCH_NO_CRON}): any marked line a former role left is removed')
    listed = step.read([*step.tools.crontab, '-l'])
    if listed.returncode:
        emit(f'  crontab -l exited {listed.returncode} ({listed.stderr.strip()}): no line can be there, none removed')
        return 0
    lines = [line.strip() for line in listed.stdout.splitlines()]
    scheduled = [line for line in lines if line and line[0] != '#' and '=' not in line.split()[0]]  # no NAME=value
    for line in scheduled:
        if not deployed(line):
            emit(f'  crontab: a scheduled line this tool did not write, against the ruling -- remove it: {line}')
    if not any(deployed(line) for line in scheduled):
        emit('  crontab: no marked line')
        return 0
    return crontab(step, [])


def login(step: Step, home: Path, root: str) -> int:
    """The ONE marked :func:`login_line` in each of :func:`login_files`, each file backed up first.

    A marked line that differs (an older line, another root) is replaced in place, never kept beside the new one.
    """
    emit("[login] the login shell's PATH names the tick's user installs and LAB_ROOT the declared root")
    line = login_line(home, root)
    for path in login_files(home):
        text = path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''
        marked = [one for one in text.splitlines() if LOGIN_MARK in one]
        if marked == [line]:
            emit(f'  {path}: current')
            continue
        file, backup = shlex.quote(str(path)), shlex.quote(f'{path}.lab-deploy.bak')
        keep = f'[ ! -e {file} ] || [ -e {backup} ] || cp -p {file} {backup}'
        drop = f'{{ [ ! -e {file} ] || sed -i {shlex.quote(f"/{LOGIN_MARK}/d")} {file}; }}'
        script = f'{{ {keep}; }} && {drop} && echo {shlex.quote(line)} >> {file}'
        if rc := step.change(f'{path}: back up, then append {line}', [*step.tools.sh, script]):
            return rc
    return 0

"""The kit's first install and its move to a declared ref, each a waited-for Slurm job (ONE-LOGIN-POLLER).

Split from :mod:`dev_lab.dev.hpcaccount.fleet` (MODULE-SIZE-ALARM): the shell lines that build or re-sync an account's
kit venv, never on the login node.
"""

from __future__ import annotations

import shlex
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from dev_lab.dev.hpcaccount.spec import KIT, TICK_LOCK, paths_of_root, tick_wait, uv_cache
from dev_lab.dev.pythontoolchain import SYNC_FLAGS
from dev_lab.dev.venvpointer import shell_interpreter

if TYPE_CHECKING:
    from lab_commons.hpc.grants import Grant

    from dev_lab.dev.hpcaccount.fleet import Target

__all__ = ['UV_INSTALLER', 'first_install', 'in_job', 'move_kit', 'uv_cache_of']


#: The official uv installer (user approval 2026-11-16: an HPC account may install uv into ``~/.local/bin``).
UV_INSTALLER: Final = 'https://astral.sh/uv/install.sh'


def first_install(grant: Grant, target: Target) -> str:
    """The shell line that gives *target* a kit venv when it has none, else does nothing.

    A key-only account has no door for a first install (raw ssh is refused), and every later step runs the kit's
    venv python. So, only when that interpreter is missing: uv into ``~/.local/bin`` unless one is on PATH, each
    declared repo cloned at its ref where its checkout is absent, then ``uv sync --frozen`` in the kit (a ``.venv``
    link to an environment without its interpreter dropped first, so the sync builds a whole ``.venv`` rather than
    through the stale link -- ezztz 2026-12-01) -- uv's install and the sync in ONE Slurm job,
    waited for (:func:`in_job`), never on the login node (ONE-LOGIN-POLLER).
    """
    root = PurePosixPath(paths_of_root(target.root).root) / 'repos'
    kit = root / KIT
    clones = [  # the kit alone: a forge-hosted product repo needs a reader credential the deploy places later
        f'{{ [ -d {root / name}/.git ] || git clone -q --branch {shlex.quote(ref)} {shlex.quote(url)} {root / name}; }}'
        for name, url, ref in target.repos
        if name == KIT
    ]
    synced = ' && '.join([
        f'export PATH="$HOME/.local/bin:$PATH" UV_CACHE_DIR={uv_cache_of(target)}',
        f'{{ command -v uv >/dev/null || curl -LsSf {UV_INSTALLER} | env UV_NO_MODIFY_PATH=1 sh; }}',
        f'cd {kit}',
        '{ [ ! -L .venv ] || rm -f .venv; }',
        f'uv sync --frozen {SYNC_FLAGS}',
    ])  # fmt: skip
    steps = [
        f'echo "[first-install] {grant.user}: no kit venv in {kit}"',
        'export GIT_TERMINAL_PROMPT=0', f'mkdir -p {root}', *clones, in_job(grant, target, 'first-install', synced),
    ]  # fmt: skip
    body = ' && '.join([*grant.setup, *steps])
    return f'{{ [ -x {shell_interpreter(str(kit))} ] || ( {body} ); }}'


def uv_cache_of(target: Target) -> str:
    """The account's ONE uv cache (:func:`dev_lab.dev.hpcaccount.spec.uv_cache`), quoted for a POSIX shell."""
    return shlex.quote(PurePosixPath(uv_cache(target.root).as_posix()).as_posix())


def in_job(grant: Grant, target: Target, name: str, script: str) -> str:
    """The shell line running *script* as ONE Slurm job of *grant*, waited for: the login node builds nothing.

    ONE-LOGIN-POLLER (user ruling 2026-11-27): every venv install and sync runs in a Slurm job (compute nodes reach
    HTTPS, so downloads too). ``sbatch --wait`` returns the job's exit code; its log is
    ``<root>/serve/<name>-<jobid>.log``.
    """
    serve = PurePosixPath(paths_of_root(target.root).root) / 'serve'
    flags = ['--wait', '--quiet', f'--job-name=lab-{name}', f'--output={serve}/{name}-%j.log']
    flags += [f'--account={grant.slurm_account}'] if grant.slurm_account else []
    flags += [f'--partition={grant.partitions[0]}'] if grant.partitions else []
    submit = ' '.join(shlex.quote(flag) for flag in flags)
    return f'mkdir -p {shlex.quote(str(serve))} && sbatch {submit} --wrap {shlex.quote(script)}'


def move_kit(grant: Grant, target: Target, kit: PurePosixPath, ref: str) -> str:
    """The kit fast-forwarded to its LAYER-declared *ref* and its own venv re-synced, under the cron tick's lock.

    The lock is waited for up to the declared tick wall plus its margin
    (:func:`~dev_lab.dev.hpcaccount.spec.tick_wait`), the wait announced by one line naming the live tick.

    Never through the kit's tick: that reads the account's machine file, which is the stale thing this deploy is
    about to render over (2026-11-20: a retired key crashed it before it refreshed; an old root sent it to another
    checkout). The lock is the cron tick's, so the kit keeps one writer; the sync runs in a Slurm job (:func:`in_job`)
    on the family interpreter (``SYNC_FLAGS``): a venv on another minor is rebuilt by uv, never kept (ezxmw9's 3.13
    venv under 3.14 code, 2026-11-27).
    """
    remote = f'refs/remotes/origin/{ref}'
    python = shell_interpreter('.')
    sync = f'UV_PROJECT_ENVIRONMENT="${{py%/bin/python}}" uv sync --frozen {SYNC_FLAGS}'  # another minor: rebuilt
    body = ' && '.join([
        f'git fetch -q origin {shlex.quote(f"+refs/heads/{ref}:{remote}")}',
        f'git checkout -q -B {shlex.quote(ref)} {shlex.quote(remote)}',
        in_job(grant, target, 'kit-sync', f'cd {kit} && py={python} && {sync}'),
    ])  # fmt: skip
    serve = kit.parent.parent / 'serve'  # <root>/repos/dev-lab -> <root>/serve: the cron tick's own lock
    lock = serve / TICK_LOCK  # the account's one tick lock (ONE-LOGIN-POLLER)
    wait = tick_wait(target.tick_wall)  # a live tick holds the lock up to its wall, then ends itself
    minutes = wait // 60
    held = (
        f'[deploy-fleet] kit NOT moved -- {lock} held past {minutes} min by a live tick; '
        'the deploy below fails as BEHIND'
    )
    failed = f'[deploy-fleet] kit NOT moved -- its move to {ref} under {lock} exited $m (fetch, checkout or kit-sync)'
    who = r's/.*"pid": *\([0-9]*\).*"since": *"\([^"]*\)".*/pid \1, since \2/p'  # the holder record's JSON
    waiting = (
        f'flock -n {lock} true || {{ who=$(sed -n {shlex.quote(who)} {lock}.holder 2>/dev/null); '
        f'echo "[deploy-fleet] waiting for the live tick (${{who:-no holder record}}) to end, up to {minutes} min"; }}'
    )
    return (
        f'( export PATH="$HOME/.local/bin:$PATH" GIT_TERMINAL_PROMPT=0; mkdir -p {serve}; cd {kit} && '
        f'{{ {waiting}; flock -E 75 -w {wait} {lock} bash -c {shlex.quote(body)}; m=$?; '
        f'if [ $m = 75 ]; then echo {shlex.quote(held)}; elif [ $m != 0 ]; then echo "{failed}"; fi; exit $m; }} )'
    )

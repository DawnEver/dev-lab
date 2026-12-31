"""The kit's first install and its move to a declared ref, each a polled Slurm job (ONE-LOGIN-POLLER).

Split from :mod:`dev_lab.dev.hpcaccount.fleet` (MODULE-SIZE-ALARM): the shell lines that build or re-sync an account's
kit venv, never on the login node, and the deploy's own guard (:func:`reaped`): it dies with its ssh session and
first reaps an earlier deploy's orphans.

Measured 2026-12-06 on two accounts: the kit sync's ``sbatch --wait`` sat PENDING (Resources) with no line said, and
each killed local deploy left its remote shell alive -- three stacked per host, each in ``flock -w 2700`` on the tick
lock behind the one before, so every retry queued behind its own orphans.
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

__all__ = [
    'DEPLOY_ID',
    'KIT_JOBS',
    'KIT_LOCK_S',
    'KIT_POLL_S',
    'KIT_QUEUE_S',
    'UV_INSTALLER',
    'first_install',
    'in_job',
    'move_kit',
    'pretend_var',
    'pretend_versions',
    'reaped',
    'uv_cache_of',
    'uv_in_job',
]


#: The official uv installer (user approval 2026-11-16: an HPC account may install uv into ``~/.local/bin``).
UV_INSTALLER: Final = 'https://astral.sh/uv/install.sh'

#: How often a polled kit job says its Slurm state, and how long it may sit PENDING before it is cancelled, said.
KIT_POLL_S: Final = 30
KIT_QUEUE_S: Final = 20 * 60
#: How long the kit's move waits for a live tick's lock before it gives up, said: shorter than the tick's wall plus
#: margin (45 min), since a deploy that waits that long reads as hung; the overrun names the holder and the doors.
KIT_LOCK_S: Final = 10 * 60
#: The Slurm job names of the deploy's kit jobs: an earlier deploy's PENDING one is cancelled by :func:`reaped`.
KIT_JOBS: Final = ('first-install', 'kit-sync')
#: The environment marker every process of one remote deploy carries: ``<epoch>.<pid>`` of its start.
DEPLOY_ID: Final = 'LAB_DEPLOY_ID'
#: The version tags hatch-vcs reads (dev-lab's ``[tool.hatch.version.raw-options]``): ``v<digits>...`` only.
#: What marks a build's first error line in a kit job's log (uv's U+00D7, ``error:``, an exception).
FIRST_ERROR: Final = f'({chr(0xD7)}|error:|Error|Failed|FAILED|Traceback)'
VERSION_TAGS: Final = 'v[0-9]*'


def pretend_var(name: str) -> str:
    """The env var setuptools-scm (under hatch-vcs) takes as *name*'s version instead of running git."""
    return 'SETUPTOOLS_SCM_PRETEND_VERSION_FOR_' + ''.join(c if c.isalnum() else '_' for c in name.upper())


def pretend_versions(repos: PurePosixPath, kit: str, names: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    """The login-node shell line exporting each kit-built repo's version, and the env names it sets.

    Measured 2026-12-07 (ezztz, kit-sync-8671550): hatch-vcs ran ``git describe`` on the COMPUTE node while GPFS
    restarted; it timed out and hatchling crashed with a ``TimeoutExpired`` TypeError hiding the cause. So the
    version is resolved where the deploy runs, from the checked-out commit being built, by hatch-vcs's own scheme
    (guess-next-dev, node-and-date; a clean checkout): tag ``vX.Y.Z`` at HEAD -> ``X.Y.Z``; N commits past it ->
    ``X.Y.(Z+1).devN+g<sha>``; no version tag -> ``0.1.devN+g<sha>`` (N = commits). It is passed as
    :func:`pretend_var`, so the job never runs git to build the kit. A repo is covered when it is *kit* or a ``file:``
    path source of the kit's ``uv.lock`` (``"../<name>"``) whose checkout exists under *repos*.
    """
    lines: list[str] = []
    env: list[str] = []
    for name in dict.fromkeys((kit, *names)):
        var, repo = pretend_var(name), repos / name
        scheme = (
            f'd=$(git -C {repo} describe --tags --long --match {shlex.quote(VERSION_TAGS)} HEAD 2>/dev/null); '
            'if [ -n "$d" ]; then t=${d%-*-g*}; r=${d#"$t"-}; n=${r%%-*}; g=${r#*-}; t=${t#v}; '
            'if [ "$n" = 0 ]; then v=$t; else z=${t##*.}; case $z in ""|*[!0-9]*) '
            f'echo "[deploy] cannot bump version tag v$t of {name} by the hatch-vcs scheme; tag it vX.Y.Z" >&2; '
            'exit 1;; esac; '
            'case $t in *.*) v=${t%.*}.$((z+1));; *) v=$((z+1));; esac; v=$v.dev$n+$g; fi; '
            f'else v=0.1.dev$(git -C {repo} rev-list --count HEAD)+g$(git -C {repo} rev-parse --short HEAD); fi; '
            f'export {var}=$v'
        )
        if name == kit:
            lines.append(scheme)
        else:
            used = f'grep -q {shlex.quote(f'"../{name}"')} {repos / kit}/uv.lock 2>/dev/null && [ -d {repo}/.git ]'
            lines.append(f'if {used}; then {scheme}; fi')
        env.append(var)
    return '; '.join(lines), tuple(env)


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
    pretend, env = pretend_versions(root, KIT, tuple(name for name, _url, _ref in target.repos))
    synced = ' && '.join([
        f'export PATH="$HOME/.local/bin:$PATH" UV_CACHE_DIR={uv_cache_of(target)}',
        uv_in_job(target),
        f'cd {kit}',
        '{ [ ! -L .venv ] || rm -f .venv; }',
        f'uv sync --frozen {SYNC_FLAGS}',
    ])  # fmt: skip
    steps = [
        f'echo "[first-install] {grant.user}: no kit venv in {kit}"',
        'export GIT_TERMINAL_PROMPT=0', f'mkdir -p {root}', *clones,
        f'{{ {pretend}; }}', in_job(grant, target, 'first-install', synced, env=env),
    ]  # fmt: skip
    body = ' && '.join([*grant.setup, *steps])
    return f'{{ [ -x {shell_interpreter(str(kit))} ] || ( {body} ); }}'


def uv_in_job(target: Target) -> str:
    """The job's own line that finds uv, or keeps it and its interpreters under the account's root.

    A compute node may not see the home uv lies in (Cirrus, 2026-12-31: ``uv: command not found``), and an interpreter
    uv put there is as invisible to the job as uv is. So where no uv answers, both live in the root every node sees.
    """
    root = PurePosixPath(paths_of_root(target.root).root)
    return (
        f'{{ command -v uv >/dev/null || {{ export PATH="{root}/bin:$PATH" UV_PYTHON_INSTALL_DIR="{root}/cache/python";'
        f' [ -x "{root}/bin/uv" ] || curl -LsSf {UV_INSTALLER} |'
        f' env UV_UNMANAGED_INSTALL="{root}/bin" sh; }}; }}'  # no receipt: it is written into the home
    )


def uv_cache_of(target: Target) -> str:
    """The account's ONE uv cache (:func:`dev_lab.dev.hpcaccount.spec.uv_cache`), quoted for a POSIX shell."""
    return shlex.quote(PurePosixPath(uv_cache(target.root).as_posix()).as_posix())


def cpu_partitions(grant: Grant) -> tuple[str, ...]:
    """*grant*'s partitions a CPU job may start on: those under its first partition's qos, in declared order.

    The choice :func:`lab_commons.hpc.plan.make_plan` makes (one qos, its partitions joined into one comma list);
    a GPU partition reached under its own qos (Ada's ``ampereq`` under ``free``) stays out. Slurm starts the job on
    the first listed partition that can run it (2026-12-06: shortq drained, defq idle, prep PENDING for hours).
    """
    if not grant.partitions:
        return ()
    qos = [grant.qos.get(name) or grant.account_qos for name in grant.partitions]
    return tuple(name for name, one in zip(grant.partitions, qos, strict=True) if one == qos[0])


def in_job(
    grant: Grant,
    target: Target,
    name: str,
    script: str,
    *,
    env: tuple[str, ...] = (),
    queue_s: int = KIT_QUEUE_S,
    every_s: int = KIT_POLL_S,
) -> str:
    """The shell line running *script* as ONE Slurm job of *grant*, polled: the login node builds nothing.

    ONE-LOGIN-POLLER (user ruling 2026-11-27): every venv install and sync runs in a Slurm job (compute nodes reach
    HTTPS, so downloads too; a sync on another minor rebuilds the venv). The job is submitted, then its state said
    every *every_s* (``[deploy] <user>: queued in Slurm: job <id> <state> (<reason>)``); one still PENDING after
    *queue_s* is cancelled and the line exits 76 naming the doors -- never an unbounded ``sbatch --wait``. Killed
    while its job is PENDING, it cancels the job, which would otherwise run later outside the tick lock. Its exit is
    0 when Slurm records COMPLETED; its log is ``<root>/serve/<name>-<jobid>.log``, and a failed job's line also
    says the log's first error line, so the cause reaches the deploy output. Each name in *env* is passed into the
    job from the submitting shell (``--export=ALL,<name>``), whatever the account's ``SBATCH_EXPORT``. The qos the
    cluster declares for that partition is named: Cirrus rejects a job that names none (2026-12-31).
    """
    serve = PurePosixPath(paths_of_root(target.root).root) / 'serve'
    flags = ['--parsable', f'--job-name=lab-{name}', f'--output={serve}/{name}-%j.log']
    flags += [f'--export={",".join(("ALL", *env))}'] if env else []
    flags += [f'--account={grant.slurm_account}'] if grant.slurm_account else []
    partitions = ','.join(cpu_partitions(grant))
    flags += [f'--partition={partitions}'] if partitions else []
    qos = grant.qos.get(grant.partitions[0], '') if grant.partitions else ''
    flags += [f'--qos={qos}'] if qos else []
    move = f' -- or move it now: scontrol update job=$id partition={partitions}' if partitions else ''
    submit = ' '.join(shlex.quote(flag) for flag in flags)
    who = f'[deploy] {grant.user}:'
    log = f'{serve}/{name}-$id.log'
    gave_up = (
        f'{who} gave up -- Slurm job $id ({name}) still PENDING ($reason) after {queue_s // 60} min, so it was '
        'cancelled (scancel $id); retry later, or declare a partition that runs now first in the [[hpc.grant]] '
        f'partitions{move}'
    )
    cancel = 'squeue -h -j "$id" -t PD -o %i 2>/dev/null | grep -q . && scancel "$id"; exit 143'
    poll = ' '.join([
        f'id=$(sbatch {submit} --wrap {shlex.quote(script)}) || exit $?; id=${{id%%;*}};',
        f'trap {shlex.quote(cancel)} HUP INT TERM;',
        f'echo "{who} submitted {name} as Slurm job $id"; t=0;',
        'while :; do s=$(squeue -h -j "$id" -o "%T|%r" 2>/dev/null);',
        'if [ -z "$s" ]; then st=$(sacct -n -X -P -j "$id" -o State 2>/dev/null | head -n1);',
        f'case "$st" in COMPLETED) exit 0;; "") ;; *) echo "{who} Slurm job $id ({name}) ended $st; its log {log}";',
        f"e=$(grep -m1 -E '{FIRST_ERROR}' {log} 2>/dev/null);",
        f'[ -n "$e" ] && echo "{who} first error in {log}: $e";',
        'exit 1;; esac;',
        'else state=${s%%|*}; reason=${s#*|};',
        f'if [ "$state" = PENDING ]; then echo "{who} queued in Slurm: job $id $state ($reason){move}";',
        f'else echo "{who} running in Slurm: job $id $state"; fi;',
        f'if [ "$state" = PENDING ] && [ $t -ge {queue_s} ]; then scancel "$id"; echo "{gave_up}"; exit 76; fi; fi;',
        f'sleep {every_s}; t=$((t+{every_s})); done',
    ])  # fmt: skip
    return f'mkdir -p {shlex.quote(str(serve))} && ( {poll} )'


def reaped(grant: Grant, *, proc: str = '/proc', session: str = '') -> str:
    """The shell line that marks this deploy, reaps an earlier deploy's orphans, and ties this one to its session.

    Every process of the deploy inherits :data:`DEPLOY_ID` (``<epoch>.<pid>``). First, each process of this account
    under *proc* carrying an OLDER id is killed, said with its pid and command, and each of the account's PENDING kit
    jobs (:data:`KIT_JOBS`) is cancelled, said -- a RUNNING one is left to finish (killing a sync mid-way breaks the
    venv). Then a watchdog ends this deploy's process group (``kill 0``) once its ssh session's process -- the login
    shell's parent, or *session* when given -- is gone, so a killed local deploy leaves nothing behind. The watchdog
    is armed only when this shell LEADS its process group (sshd starts the login shell as a session leader): a shell
    inside someone else's group -- a test runner's -- would signal that whole group, so it is never armed there
    (measured 2026-12-10: the Linux CI pytest run died with SIGTERM, exit 241, from this ``kill 0``). Nor when that
    process cannot be asked at the start: in a HELD session it is root's sshd, whose refusal read as gone, and the
    watchdog ended the very session the deploy ran in, the user's code with it (Cirrus, 2026-12-31).
    """
    who = f'[deploy] {grant.user}:'
    me = f'${DEPLOY_ID}'
    names = ','.join(f'lab-{name}' for name in KIT_JOBS)
    kill = (
        f'for e in {proc}/[0-9]*/environ; do [ -O "$e" ] || continue; p=${{e%/environ}}; p=${{p##*/}};'
        f' id=$(tr "\\0" "\\n" < "$e" 2>/dev/null | sed -n "s/^{DEPLOY_ID}=//p");'
        f' [ -n "$id" ] && [ "$id" != "{me}" ] && [ "${{id%%.*}}" -le "${{{DEPLOY_ID}%%.*}}" ] || continue;'
        f' echo "{who} reaped pid $p ($(ps -o args= -p "$p" 2>/dev/null | cut -c1-120)) of an earlier deploy $id";'
        ' kill "$p" 2>/dev/null; done'
    )
    cancel = (
        f'for j in $(squeue -h -u "$(id -un)" -t PD -n {names} -o %i 2>/dev/null); do'
        f' echo "{who} cancelled pending kit job $j of an earlier deploy"; scancel "$j"; done'
    )
    watched = shlex.quote(session) if session else '$(ps -o ppid= -p $PPID 2>/dev/null | tr -d " ")'
    watch = (
        'g=$(ps -o pgid= -p $$ 2>/dev/null | tr -d " "); [ "$g" = "$$" ] &&'
        f' w={watched}; [ -n "$w" ] && [ "$w" != 1 ] && kill -0 "$w" 2>/dev/null &&'
        ' ( while kill -0 "$w" 2>/dev/null; do sleep 5; done; kill -TERM 0 ) >/dev/null 2>&1 &'
    )
    return f'export {DEPLOY_ID}="$(date +%s).$$"; {{ {kill}; }}; {{ {cancel}; }}; {{ {watch} }}; true'


def move_kit(grant: Grant, target: Target, kit: PurePosixPath, ref: str, *, lock_s: int = KIT_LOCK_S) -> str:
    """The kit fast-forwarded to its LAYER-declared *ref* and its own venv re-synced, under the cron tick's lock.

    The lock is waited for up to *lock_s* (:data:`KIT_LOCK_S`, never past the tick wall plus its margin,
    :func:`~dev_lab.dev.hpcaccount.spec.tick_wait`), the wait announced by one line naming the holder's pid, command
    and start; an overrun names the same holder and the doors.

    Never through the kit's tick: that reads the account's machine file, which is the stale thing this deploy is
    about to render over (2026-11-20: a retired key crashed it before it refreshed; an old root sent it to another
    checkout). The lock is the cron tick's, so the kit keeps one writer; the sync runs in a Slurm job (:func:`in_job`)
    on the family interpreter (``SYNC_FLAGS``): a venv on another minor is rebuilt by uv, never kept (ezxmw9's 3.13
    venv under 3.14 code, 2026-11-27).
    """
    remote = f'refs/remotes/origin/{ref}'
    python = shell_interpreter('.')
    pretend, env = pretend_versions(kit.parent, KIT, tuple(name for name, _url, _ref in target.repos))
    sync = f'UV_PROJECT_ENVIRONMENT="${{py%/bin/python}}" uv sync --frozen {SYNC_FLAGS}'  # another minor: rebuilt
    body = ' && '.join([
        f'git fetch -q origin {shlex.quote(f"+refs/heads/{ref}:{remote}")}',
        f'git checkout -q -B {shlex.quote(ref)} {shlex.quote(remote)}',
        f'{{ {pretend}; }}',
        in_job(grant, target, 'kit-sync', f'{uv_in_job(target)} && cd {kit} && py={python} && {sync}', env=env),
    ])  # fmt: skip
    serve = kit.parent.parent / 'serve'  # <root>/repos/dev-lab -> <root>/serve: the cron tick's own lock
    lock = serve / TICK_LOCK  # the account's one tick lock (ONE-LOGIN-POLLER)
    wait = min(lock_s, tick_wait(target.tick_wall))  # never past the tick's own wall plus margin
    minutes = wait // 60
    who = r's/.*"pid": *\([0-9]*\).*"since": *"\([^"]*\)".*/\1 \2/p'  # the holder record's JSON: pid since
    holder = (
        f'h=$(sed -n {shlex.quote(who)} {lock}.holder 2>/dev/null); hp=${{h%% *}}; hs=${{h#* }}; '
        'hc=$(ps -o args= -p "${hp:-0}" 2>/dev/null | cut -c1-120)'
    )
    held = (
        f'[deploy] {grant.user}: kit NOT moved -- {TICK_LOCK} held past {minutes} min by pid $hp ($hc) since $hs; '
        'the deploy below fails as BEHIND -- retry once that tick ends (it ends itself at its wall), '
        'or stop it with hpcaccount tick-stop'
    )
    failed = f'[deploy-fleet] kit NOT moved -- its move to {ref} under {lock} exited $m (fetch, checkout or kit-sync)'
    waiting = (
        f'flock -n {lock} true || echo "[deploy] {grant.user}: waiting for {TICK_LOCK} held by pid '
        f'${{hp:-unknown}} (${{hc:-no live process}}) since ${{hs:-unknown}}, up to {minutes} min"'
    )
    return (
        f'( export PATH="$HOME/.local/bin:$PATH" GIT_TERMINAL_PROMPT=0; mkdir -p {serve}; cd {kit} && '
        f'{{ {holder}; {waiting}; flock -E 75 -w {wait} {lock} bash -c {shlex.quote(body)}; m=$?; '
        f'if [ $m = 75 ]; then {holder}; echo "{held}"; elif [ $m != 0 ]; then echo "{failed}"; fi; exit $m; }} )'
    )

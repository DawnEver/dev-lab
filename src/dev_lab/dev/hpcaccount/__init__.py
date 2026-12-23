"""A CLUSTER ACCOUNT AS A ``forge serve`` HOST: ``python -m dev_lab.dev.hpcaccount deploy|tick|allocate``.

The three ``lab_commons.hpc`` verbs that launched the forge, moved here with it (dev-lab cut-over,
2026-10-22) so lab-commons never reaches the dev system:

* ``deploy [--dry-run|--remove]`` (:mod:`~dev_lab.dev.hpcaccount.deploy`) makes this account's login host a
  ``forge serve`` host in one run; its data is :mod:`~dev_lab.dev.hpcaccount.spec`, its account checks
  :mod:`~dev_lab.dev.hpcaccount.account` and :mod:`~dev_lab.dev.hpcaccount.checks`, its steps
  :mod:`~dev_lab.dev.hpcaccount.steps`, its host check :mod:`~dev_lab.dev.hpcaccount.deployhost`, its declaration
  :mod:`~dev_lab.dev.hpcaccount.declaration`, its FEMM 5 build where ``[capabilities.femm]`` is declared
  :mod:`~dev_lab.dev.hpcaccount.femm`.
* ``tick <repo>... [--lock <path> --wall-minutes <m>]`` (:mod:`~dev_lab.dev.hpcaccount.tick`) is the account's one
  cron tick: the host refreshes each repo, then the kit's ``forge serve`` runs in the repo's checkout -- under the
  lock and within the wall the cron line names (:mod:`~dev_lab.dev.hpcaccount.tickwall`), the repos LEAST RECENTLY
  SERVED FIRST, and a repo the spent wall skips is published on its host card naming what the wall went to. It never
  builds: a repo whose environment is not current is asked of a Slurm prep job. A machine file the running kit
  refuses is first rendered again from its config source, else alarmed (:mod:`~dev_lab.dev.hpcaccount.tickrender`).
* ``prep-build <repo>`` (:func:`~dev_lab.dev.hpcaccount.tick.prep_build`) is that prep job's body, run ON A
  COMPUTE NODE: uv to its pin, the repo's ``needs`` probed, its environment built and published.
* ``femm-build`` (:func:`~dev_lab.dev.hpcaccount.deploy.femm_in_job`) is the FEMM 5 build job's body, run ON A
  COMPUTE NODE where the deploy found ``[capabilities.femm]`` declared and not installed.
* ``allocate [--until <iso>] [name=cpus/mem_gb ...] [--borrow <direction>] [--assign|--unassign <acct>=<task>] |
  --show | --clear`` (:mod:`~dev_lab.dev.hpcaccount.allocate`) writes, prints or deletes the ONE allocation record on
  the forge
  (:mod:`lab_commons.hpc.allocation`); the forge's own submits read it (:mod:`dev_lab.dev.forgeslurm`).

* ``deploy-fleet [--account <user>]... [--dry-run] [--at-integration]`` (:mod:`~dev_lab.dev.hpcaccount.fleet`) starts,
  over the transport, every declared account's own ``deploy``, one log per account; a checkout behind
  ``origin/<integration>`` or with a stale venv is refused, ``--at-integration`` deploys that tip instead
  (:mod:`~dev_lab.dev.hpcaccount.fleetcurrent`).
* ``drift-fleet (--cluster <name> | --account <user>)...`` (:mod:`~dev_lab.dev.hpcaccount.accountset`) runs, on each
  selected account, its own read-only ``drift`` (:mod:`~dev_lab.dev.hpcaccount.drift`): what the account holds that
  its config source cannot render. Neither filter given is refused. Nothing on an account is backed up: the config
  source is the truth, an account its render (user ruling 2026-11-16).
* ``ci-pause-fleet`` / ``ci-resume-fleet`` (same filters; :mod:`~dev_lab.dev.hpcaccount.cipause`) stop and restart
  the forge CI cron of the selected VERIFICATION accounts around maintenance: a pause refuses while the account
  drifts, then removes only the marked lines; never a Slurm job. While CI-PAUSED, ``deploy`` and ``deploy-fleet``
  refuse the account (:mod:`~dev_lab.dev.hpcaccount.cimark`).
* ``forget --repo <url> --row <key> (--account <user>... | --fleet) [--dry-run]``
  (:mod:`~dev_lab.dev.hpcaccount.forget`) runs lab-commons' ``learned forget`` of one row on each account.
* ``retention (--account <user>... | --fleet) [--apply]`` (:mod:`~dev_lab.dev.hpcaccount.storage`) prints each
  account's quota (files and blocks), whether its serve ticks, and its OWN in-flight-aware retention report (a dry
  run, or the deletion with ``--apply``).
* ``credential <user@host> --login <forge login> [--url <repo url>]`` < token
  (:mod:`~dev_lab.dev.hpcaccount.credential`) places one minted forge token in the account's ``~/.git-credentials``
  (a role's named ``config_reader``: in its own ``~/.git-credentials.reader``) and confirms the forge answers as
  that login.
* ``look --account <user> {processes|ticks|log [<pattern>]|kit|crontab|failed|job <id|name>|stuck <path>|inventory
  [<path>]}``
  (:mod:`~dev_lab.dev.hpcaccount.look`) is a READ-ONLY look at one account through its rate-limited key ssh: a closed
  set of reads, no free-form command; ``inventory`` judges every git checkout under a path pushed or NOT PUSHED
  (:mod:`~dev_lab.dev.hpcaccount.inventory`). Its reads are built by :mod:`~.lookwords` (the argument grammar),
  :mod:`~.lookmodule` (the Lmod and license reads), :mod:`~.lookcheckout` (the compute-node checkout),
  :mod:`~.lookslurm` (job, runs and preps) and :mod:`~.looktick` (the tick log and the kit).
* ``archive-clean --account <user> <path> [--regenerable '<why>'] [--apply]`` (:mod:`~dev_lab.dev.hpcaccount.archive`)
  deletes ``~/<path>`` through ``lab_commons.hpc clean`` only once every file under it is named by a declared lock
  (published through ``baselines put --lock``) or declared regenerable; else refused, naming the unpublished files.
* ``salvage --account <user> <path> [--into <repo> --reason <why> --apply]`` (:mod:`~dev_lab.dev.hpcaccount.salvage`)
  brings every checkout's own git work under ``~/<path>`` home before the account is cleaned -- the commits on no
  remote, and the tracked diff with the untracked files as one commit -- through the Runner's stdout, writing nothing
  on the account, as ``salvage/<yyyymmdd>-<name>`` branches of the local repo its origin's repository name matches;
  the caller pushes them through ``netverb``, and the invoking checkout's dated ``salvage`` output keeps a JSON
  record only; the branch names and the git writes are :mod:`~dev_lab.dev.hpcaccount.salvagerepo`'s.
* ``reclaim-foreign --account <user> <home-relative path> [--apply]`` (:mod:`~dev_lab.dev.hpcaccount.reclaim`)
  removes the entries OTHER declared fleet accounts own under one account's home: grants each owner traverse,
  has each owner delete its own, removes the rest, revokes and re-reads every grant; without ``--apply`` the plan.
* ``storage-check --account <user> <remote>`` (:mod:`~dev_lab.dev.hpcaccount.storagecheck`) runs ``storage check``
  in the account's kit: a placed secret re-proved with no secret and no consent code.
* ``tick-status --account <user>`` / ``tick-stop --account <user> [--repo R]``
  (:mod:`~dev_lab.dev.hpcaccount.tickstop`) read every tick lock's holder, and stop a tick older than its wall --
  verified a tick of that repo, this user's, before it is signaled; a younger one is refused by name.
* ``prep-retry --account <user> <repo>`` (:mod:`~dev_lab.dev.hpcaccount.prepretry`) resubmits, once, the repo's
  failed environment prep job for its current key, through the account's own kit -- the door a ``job <id> failed``
  line names. A failure under an older kit needs none: the tick resubmits it itself.
* Every remote step above goes through ONE transport, :mod:`~dev_lab.dev.hpcaccount.transport`: the dest's held
  session (:mod:`dev_lab.dev.sshhold`) when one is live, else key-only ssh; a second-factor host with none is refused
  naming ``python -m dev_lab.dev.sshhold open <dest> --hours H``.

WHICH ACCOUNTS A SESSION MAY TOUCH (HPC-ACCESS-BY-ROLE, user correction 2026-11-12): every verb loads through
:func:`~dev_lab.dev.hpcaccount.division.reached_machine` -- the grants this machine's ``[hpc] reach`` holds, plus the
verification accounts when THIS SESSION holds the integrator role (:mod:`~dev_lab.dev.hpcaccount.session`, a consent
credential); any other account is refused by name.

EVERY ACCOUNT DECLARES ITS ROLE (user ruling 2026-11-06), ``[deploy] role`` in its own machine file
(:mod:`~dev_lab.dev.hpcaccount.spec`): only a ``verification`` account (a Forge Verification account) runs the serve
cron; a ``research`` account is deployed for research and never carries one. Undeclared, ``deploy`` refuses.
The workstation is the source of the division (user rulings 2026-11-09): each ``[[hpc.grant]]`` ``role`` and what
a role does, ``[hpc.roles]`` (:mod:`~dev_lab.dev.hpcaccount.division`), which ``deploy-fleet`` passes on.

Everything else about the cluster -- plan, submit, run, gather, clean -- stays ``python -m lab_commons.hpc``.
"""

from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import time
from pathlib import Path

from lab_commons.hpc.cluster import Unreachable
from lab_commons.hpc.retired import refusal as retired_refusal
from lab_commons.log import emit

from dev_lab.dev.sshholdwire import HoldRefused

__all__ = ['main']

_USAGE = (
    'usage: python -m dev_lab.dev.hpcaccount '
    '{deploy [...] | deploy-fleet [...] | drift[-fleet] [...] | ci-pause[-fleet] [...] | '
    'ci-resume[-fleet] [...] | forget [...] | retention [...] | credential [...] | keys [...] | look [...] | '
    'archive-clean [...] | salvage [...] | '
    'reclaim-foreign [...] | storage-check [...] | '
    'tick-status [...] | tick-stop [...] | prep-retry [...] | pass [...] | '
    'tick <repo>... [--lock <path> --wall-minutes <m>] | prep-build <repo> | femm-build | allocate [...]}'
)


def main(argv: list[str] | None = None) -> int:
    """Dispatch one verb (``tick`` needs a repo); a retired verb is refused naming its door, else the verbs."""
    from dev_lab.dev.hpcaccount import (  # noqa: PLC0415 -- the package imports no verb
        accountset,
        allocate,
        archive,
        cipause,
        credential,
        deploy,
        drift,
        fleet,
        forget,
        keys,
        look,
        prepretry,
        reclaim,
        salvage,
        seatpass,
        storage,
        storagecheck,
        tickstop,
    )

    argv = sys.argv[1:] if argv is None else argv
    verb, rest = (argv[0], argv[1:]) if argv else ('', [])
    verbs = {
        'ci-pause': cipause.main_pause,
        'ci-resume': cipause.main_resume,
        'ci-pause-fleet': lambda rest: accountset.main_fleet(
            rest, verb='ci-pause', ci_only=True, flags=('--dry-run', '--discard-drift')
        ),
        'ci-resume-fleet': lambda rest: accountset.main_fleet(
            rest, verb='ci-resume', ci_only=True, flags=('--dry-run',), sourced=False
        ),
        'drift': drift.main,
        'drift-fleet': lambda rest: accountset.main_fleet(rest, verb='drift', flags=('--dry-run', '--discard-drift')),
        'credential': credential.main,
        'keys': keys.main,
        'look': look.main,
        'archive-clean': archive.main,
        'salvage': salvage.main,
        'reclaim-foreign': reclaim.main,
        'tick-status': tickstop.main_status,
        'tick-stop': tickstop.main_stop,
        'tick-stop-here': tickstop.main_here,
        'prep-retry': prepretry.main,
        'prep-retry-here': prepretry.main_here,
        'deploy': deploy.main,
        'deploy-fleet': fleet.main,
        'forget': forget.main,
        'retention': storage.main,
        'storage-check': storagecheck.main,
        'allocate': allocate.allocate,
        'pass': seatpass.main,
    }
    if verb in verbs:
        try:
            return verbs[verb](rest)
        except (Unreachable, HoldRefused, subprocess.TimeoutExpired, OSError) as failed:
            emit(f'{verb}: {_account_of(rest)}: refused -- {_transport_door(failed)}', err=True)
            return 2
    if verb == 'tick' and rest:
        return _tick(rest)
    if verb == 'prep-build' and len(rest) == 1:
        from dev_lab.dev.hpcaccount.tick import prep_build  # noqa: PLC0415 -- the package imports no verb

        return prep_build(rest[0], home=Path.home())
    if verb == 'femm-build' and not rest:
        return deploy.femm_in_job(Path.home())
    emit(retired_refusal('dev_lab.dev.hpcaccount', verb) or _USAGE, err=True)
    return 2


def _account_of(rest: list[str]) -> str:
    """The ``--account`` a verb was given, else ``-`` (a verb naming no single account)."""
    for i, arg in enumerate(rest):
        if arg == '--account' and i + 1 < len(rest):
            return rest[i + 1]
        if arg.startswith('--account='):
            return arg.partition('=')[2]
    return '-'


def _transport_door(failed: BaseException) -> str:
    """One line: why the cluster could not be reached, and the door out (a hold refusal already names its own)."""
    if isinstance(failed, HoldRefused):
        return str(failed)
    if isinstance(failed, subprocess.TimeoutExpired):
        why = f'the login host did not answer within {failed.timeout:.0f} s'
        return f'{why}; retry later, or raise --timeout where the verb has it'
    if isinstance(failed, Unreachable):
        return f'{failed}; retry later -- every declared login host of the account was tried'
    return f'{type(failed).__name__}: {failed}; check that ssh runs on this machine and the path it names exists'


def _tick(argv: list[str]) -> int:
    """``tick <repo>... [--lock <path> --wall-minutes <m>]``: unlocked and unbounded without ``--lock``."""
    from dev_lab.dev import tickholder  # noqa: PLC0415 -- the package imports no verb
    from dev_lab.dev.hpcaccount import tick, tickrender, tickwall  # noqa: PLC0415 -- the package imports no verb
    from dev_lab.dev.hpcaccount.spec import DEFAULT_TICK_WALL  # noqa: PLC0415 -- the tick verb's default

    parser = argparse.ArgumentParser(prog='dev_lab.dev.hpcaccount tick')
    parser.add_argument('repos', nargs='+')
    parser.add_argument('--lock', type=Path, help="this tick's lock; its holder record is written beside it")
    parser.add_argument('--wall-minutes', type=int, default=DEFAULT_TICK_WALL // 60)
    parser.add_argument('--request', type=int, default=0, help='a research account: one pass claiming request N only')
    args = parser.parse_args(argv)

    def body(wall: tickwall.Wall | None) -> int:
        if not tickrender.readable(home=Path.home(), who=tick.account()):
            return 2  # alarmed: no repo's tick could read it either
        if tick.skipped(args.repos, home=Path.home()):
            return 0  # the reason is in the tick log; the cluster is slow, so this tick adds no load
        if wall is not None:
            wall.phase('refreshing the kit')
        kit = tick.refresh_kit(args.repos, home=Path.home())  # D213: every tick refreshes the kit, served or not
        repos = tickwall.order(args.repos, wall)  # least recently served first: no repo starves behind another
        return max(kit, *(tick.tick(name, home=Path.home(), wall=wall, request=args.request) for name in repos))

    if args.lock is None:
        return body(None)
    from dev_lab.dev.hpcaccount import cronowner  # noqa: PLC0415 -- the package imports no verb

    node = socket.gethostname().split('.', 1)[0]
    stale = 3 * args.wall_minutes * 60.0  # the owner ticks at least once a wall; three silent walls: it died
    if why := cronowner.claim(cronowner.stamp_of(args.lock), node, now=time.time(), stale_after=stale):
        emit(f'tick refused: {why}', err=True)
        return 2

    def held(holder: tickholder.Holder) -> None:
        for name in args.repos:
            emit(tick.announce_held(name, holder), err=True)

    return tickwall.locked(args.lock, ' '.join(args.repos), args.wall_minutes * 60.0, body, on_held=held)

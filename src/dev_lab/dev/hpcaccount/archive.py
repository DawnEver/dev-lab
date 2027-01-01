"""``python -m dev_lab.dev.hpcaccount archive-clean --account <user> <path> [--regenerable '<why>'] [--apply]``.

User ruling 2026-11-25: an account is cleaned completely, and its RESULTS OF RECORD are kept BEFORE the local copy
is deleted. User ruling 2026-12-03 (option \u7532): Oracle holds lock-named objects only (D332: case vendor references,
non-regenerable raw inputs, raw vendor results behind references), so a result of record is kept by publishing it
through ``baselines put --lock`` -- the whole-directory upload is retired.

``archive-clean`` deletes ``~/<path>`` only through the clean door (:mod:`lab_commons.hpc.clean`: confined to its
parent, refused while a running job works under it, verified gone) and only after the account half
(:mod:`~dev_lab.dev.hpcaccount.archivestream`, streamed to the account and run there) has proved the release:
every regular file under the path hashes to a sha256 a declared lock of the family's checkouts names
(:func:`locked_sha256s`), or the caller declared the rest regenerable with ``--regenerable '<why>'``, recorded in
the clean's log line. Anything else refuses, naming the unpublished files and both doors. Without ``--apply`` the
clean door's own dry run.

Everything runs pinned to the account's declared login host, through the grant's own runner; a verification account
needs this session's integrator role, as every verb. Exit 2 when refused.
"""

from __future__ import annotations

import argparse
import functools
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from lab_commons.home import repos
from lab_commons.hpc import clean as _clean
from lab_commons.hpc.cluster import Runner
from lab_commons.hpc.grants import Grant
from lab_commons.log import emit

from dev_lab.dev.baselinelocks import declared_locks
from dev_lab.dev.baselines import read_lock
from dev_lab.dev.hpcaccount import archivestream
from dev_lab.dev.hpcaccount.division import reached_machine
from dev_lab.dev.hpcaccount.fleet import Target, declared_target, in_checkout
from dev_lab.dev.hpcaccount.lookwords import home_path
from dev_lab.dev.hpcaccount.storage import Pin, on_host
from dev_lab.dev.hpcaccount.transport import grant_runner

__all__ = ['STREAM_SOURCE', 'TIMEOUT', 'Refused', 'archive_clean', 'locked_sha256s', 'main']

#: Seconds the account half may run: hashing a directory of hundreds of GB takes a while.
TIMEOUT: Final = 4 * 3600.0
#: The account half, streamed whole (as :data:`dev_lab.dev.hpcaccount.sweepsource.SWEEP_SOURCE`).
STREAM_SOURCE: Final = Path(archivestream.__file__).read_text(encoding='utf-8')


class Refused(Exception):
    """Nothing was deleted; the message names why and the door."""


def locked_sha256s(checkouts: Mapping[str, Path] | None = None) -> set[str]:
    """Every sha256 a declared lock of the family's checkouts (``[repos]``) names; an absent checkout holds none."""
    found: set[str] = set()
    for root in (repos() if checkouts is None else checkouts).values():
        if not root.is_dir():
            continue
        for pattern in declared_locks(root):
            for lock in root.glob(pattern):
                found.update(row.sha256 for row in read_lock(lock))
    return found


def _target(grant: Grant, connect: Callable[[Grant], Runner]) -> Target:
    target = declared_target(grant, connect(grant))
    if isinstance(target, str):
        raise Refused(target)
    return target


def _stream(run: Runner, target: Target, spec: dict[str, Any], say: Callable[[str], None]) -> dict[str, Any]:
    """Run the account half with *spec*; its lines said, its verdict returned."""
    lines = run(in_checkout(target, ['-', json.dumps(spec)]), STREAM_SOURCE).rstrip().splitlines()
    verdict = lines.pop() if lines and lines[-1].startswith(archivestream.VERDICT) else ''
    for line in lines:
        say(line)
    if not verdict:
        msg = 'the account half printed no verdict line: nothing it did is proved'
        raise Refused(msg)
    return json.loads(verdict.removeprefix(archivestream.VERDICT))


def archive_clean(
    user: str, path: str, *, apply: bool, regenerable: str = '', timeout: float = _clean.TIMEOUT_S,
    connect: Callable[[Grant], Runner] = grant_runner, pin: Pin = on_host, clean: Callable[..., int] = _clean.main,
    locked: Callable[[], set[str] | list[str]] = locked_sha256s, say: Callable[[str], None] = emit,
) -> int:  # fmt: skip
    """Delete ``~/<path>`` through the clean door once its release is proved; a dry run unless *apply*."""
    try:
        home_path(path)
        machine = reached_machine([user])
        grant = next(g for g in machine.grants if g.user == user)
        target = _target(grant, connect)
        run = pin(grant, target.host)
        spec = {'path': path, 'locked': sorted(locked()), 'regenerable': regenerable}
        verdict = _stream(run, target, spec, say)
    except (Refused, ValueError, PermissionError, LookupError, RuntimeError, OSError) as refused:
        say(f'archive-clean: {user}: refused -- {refused}')
        return 2
    if verdict.get('verdict') != 'released':
        say(f'archive-clean: {user}: refused, nothing deleted -- {verdict.get("why")}')
        return 2
    kept = f'{verdict.get("published", 0)} file(s) named by a declared lock'
    count = verdict.get('regenerable')
    rest = f'; {count} file(s) declared regenerable -- {regenerable}' if count else ''
    say(f'archive-clean: {user}: {path}: {kept}{rest}')
    host = target.host
    argv = ['--root', verdict['parent'], '--grant', user, '--timeout', f'{timeout:g}', verdict['name']]
    return clean([*argv, *([] if apply else ['--dry-run'])], machine=machine, reach=lambda g, _t: pin(g, host))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.hpcaccount archive-clean', description=__doc__.splitlines()[0])
    parser.add_argument('--account', required=True, help='one account of the fleet')
    parser.add_argument('path', help='a home-relative path of names on the account')
    parser.add_argument('--regenerable', default='', metavar='WHY',
                        help='the files no declared lock names are regenerable, for this reason (logged)')  # fmt: skip
    parser.add_argument('--apply', action='store_true', help='do it; default: the clean door dry run')
    parser.add_argument('--timeout', type=float, default=TIMEOUT, help=f'seconds per remote command ({TIMEOUT:g})')
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse ``archive-clean`` and run it."""
    args = _parser().parse_args(list(argv or ()))
    connect = functools.partial(grant_runner, timeout=args.timeout)
    pin = functools.partial(on_host, timeout=args.timeout)
    return archive_clean(args.account, args.path, apply=args.apply, regenerable=args.regenerable,
                         timeout=args.timeout, connect=connect, pin=pin)  # fmt: skip

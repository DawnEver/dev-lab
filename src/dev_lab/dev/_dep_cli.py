"""The ``dep`` door's argv surface: what it accepts and what it refuses to name.

Split from :mod:`dev_lab.dev.dep` so the door keeps the mutation and this keeps the spelling.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def parser(description: str) -> argparse.ArgumentParser:
    """The door's argv: one target, its extras and overlays."""
    parser = argparse.ArgumentParser(description=description)
    targets = parser.add_mutually_exclusive_group()
    targets.add_argument('--bootstrap', type=Path)
    targets.add_argument('--root', type=Path)
    targets.add_argument('--lock-upgrade', nargs='?', const=Path(), type=Path, metavar='ROOT')
    parser.add_argument('--sync', action='store_true')
    parser.add_argument('--lock-only', action='store_true', help='relock without syncing an environment')
    parser.add_argument('--extra', action='append')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--upgrade-package', action='append', default=[])
    parser.add_argument(
        '--pin', action='append', default=[], metavar='NAME=REV', help='relock holding NAME at REV (PROPOSED)'
    )
    parser.add_argument(
        '--no-native',
        action='store_true',
        help='install the lock without building declared natives (a hook kit needs none; verify still does)',
    )
    parser.add_argument('--local', action='append', default=[], metavar='NAME', help='overlay this sibling for one run')
    return parser


def argv_error(args: argparse.Namespace, *, locking: bool) -> str:
    """Why *args* name no change this door makes, else ``''``."""
    if args.lock_only and (not locking or args.sync or args.extra or args.local):
        return '--lock-only requires --lock-upgrade and does not install extras, overlays, or sync an environment'
    if args.pin and (not locking or any(not name or not rev for name, _, rev in (p.partition('=') for p in args.pin))):
        return '--pin NAME=REV relocks: --lock-upgrade [ROOT] --pin NAME=REV (REV: a version, or a git commit)'
    if args.upgrade_package and not locking:
        # A sync installs the committed lock and never moves it (user ruling 2026-11-27): ONE path moves a package.
        return 'a sync installs the committed lock; move a package with --lock-upgrade [ROOT] --upgrade-package NAME'
    if args.no_native and locking:
        return '--no-native installs the lock with --bootstrap PATH or --sync; a relock builds nothing'
    if args.bootstrap is None and not locking and not args.sync:
        return 'use --bootstrap PATH, --sync, or --lock-upgrade [ROOT] [--upgrade-package NAME]'
    return ''

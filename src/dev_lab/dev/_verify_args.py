"""The argv of ``python -m dev_lab.dev.verify``: its flags and their help, split from the command by concept."""

from __future__ import annotations

import argparse

from dev_lab.dev.lockwait import lock_wait_arg
from dev_lab.dev.verifybox import MEASURE_WAIT_S, WAIT_S

__all__ = ['verify_parser']


def verify_parser() -> argparse.ArgumentParser:
    """The verify parser; the exit codes it states are the producer contract (:mod:`dev_lab.dev.producer`)."""
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.verify',
        description='Run ruff check, ruff format --check, typos and pytest, and print a citable verdict.',
        epilog='Exit codes: 0 pass, 1 fail (failures named), 2 refused argv, 3 inconclusive (the run cannot say).',
    )
    parser.add_argument(
        '--lock-wait',
        type=lock_wait_arg,
        default=None,
        metavar='DURATION',
        help=(
            f'ceiling on the wait for this box, a duration such as "30 s" (default {MEASURE_WAIT_S:.0f} s for a '
            f'selection, {WAIT_S:.0f} s for the producer); "0 s" checks once and refuses'
        ),
    )
    parser.add_argument('--part', default='', help='produce this part (tests/<part>): exactly its need-set')
    parser.add_argument(
        '--changed',
        nargs='?',
        const='',
        default=None,
        metavar='RANGE',
        help='select only the tests a change reaches (dev_lab.dev.changeselect): the working tree, or a git RANGE',
    )
    parser.add_argument(
        '--serial', action='store_true', help='run with no workers (-n 0): a lost worker cannot hide which test hung'
    )
    parser.add_argument(
        '--price',
        action='store_true',
        help='price every test: serial, no per-test timeout (--timeout=0) and every duration (--durations=0)',
    )
    parser.add_argument('--rerun', action='store_true', help='run even when the run cache already judged this key')
    parser.add_argument(
        '--post', action='store_true', help='run afresh and post the verdict as evidence/verify on HEAD (D320)'
    )
    parser.add_argument('pytest_args', nargs='*', help='extra arguments forwarded to pytest, after a bare --')
    return parser

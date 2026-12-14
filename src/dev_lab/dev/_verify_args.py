"""``python -m dev_lab.dev.verify``'s command line: its parser, the retired words it refuses, the mode arguments.

Split out of :mod:`dev_lab.dev.verify` (2026-12-14, MODULE-SIZE-ALARM) along its own seam: that module runs and
posts the verdict; this one says what its argv means.
"""

from __future__ import annotations

import argparse

from lab_commons.hpc.retired import refusal

from dev_lab.dev import nativescope
from dev_lab.dev.lockwait import lock_wait_arg
from dev_lab.dev.verifybox import MEASURE_WAIT_S, WAIT_S, serial_width

__all__ = ['mode_args', 'parser', 'retired']


def parser() -> argparse.ArgumentParser:
    """The verify argv parser."""
    built = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.verify',
        description='Run ruff check, ruff format --check, typos and pytest, and print a citable verdict.',
        epilog='Exit codes: 0 pass, 1 fail (failures named), 2 refused argv, 3 inconclusive (the run cannot say), '
        '6 refused by the box (nothing will run; the last line names the door).',
    )
    built.add_argument(
        '--lock-wait',
        type=lock_wait_arg,
        default=None,
        metavar='DURATION',
        help=(
            f'ceiling on the wait for this box, a duration such as "30 s" (default {MEASURE_WAIT_S:.0f} s for a '
            f'selection, {WAIT_S:.0f} s for the producer); "0 s" checks once and refuses'
        ),
    )
    built.add_argument('--part', default='', help='produce this part (tests/<part>): exactly its need-set')
    built.add_argument(
        '--changed',
        nargs='?',
        const='',
        default=None,
        metavar='RANGE',
        help='select only the tests a change reaches (dev_lab.dev.changeselect): the working tree, or a git RANGE',
    )
    built.add_argument(
        '--serial', action='store_true', help='run with no workers (-n 0): a lost worker cannot hide which test hung'
    )
    built.add_argument(
        '--price',
        action='store_true',
        help='price every test: serial, no per-test timeout (--timeout=0) and every duration (--durations=0)',
    )
    built.add_argument('--only', action='store_true', help='run only what is named: add no test judging the change')
    built.add_argument('--rerun', action='store_true', help='run even when the run cache already judged this key')
    built.add_argument(  # PROPOSED: the author's evidence/verify on the commit a clean run measured (D320)
        '--post', action='store_true', help='run afresh and post evidence/verify on HEAD (EVIDENCE-AT-HEAD)'
    )
    built.add_argument(nativescope.NATIVE_FREE, action='store_true', help='only the tests no pending native reaches')
    built.add_argument('pytest_args', nargs='*', help='extra arguments forwarded to pytest, after a bare --')
    return built


def mode_args(parsed: argparse.Namespace) -> tuple[str, ...]:
    """The pytest arguments ``--serial`` / ``--price`` stand for, appended last so they win.

    PRICING IS ALWAYS SERIAL: a duration measured while siblings compete for the box is a fact about the box,
    not the test; and any finite ceiling censors the very duration being priced.
    """
    price = ('--timeout=0', '--durations=0') if parsed.price else ()
    return (*price, *(serial_width() if parsed.serial or parsed.price else ()))


def retired(argv: list[str]) -> str | None:
    """The refusal of the first retired word in *argv* (:mod:`lab_commons.hpc.retired`), else ``None``."""
    return next(filter(None, (refusal('verify', word) for word in argv)), None)

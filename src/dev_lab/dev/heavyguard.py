"""NO-LOCAL-HEAVY, the agent's half: a command launching a repo's DECLARED heavy entry is refused on a workstation.

User ruling 2026-11-26: a repo's core optimization programs never run on a workstation -- one froze the whole box and
the user had to kill it. They run on the forge, an HPC executor or a declared compute host -- and, by D249, a STRONG
workstation, whose render declares ``[capabilities.heavy_compute]`` from its class
(:func:`dev_lab.dev.hostclass.runs_heavy_resources`); a light one stays refused. The RUNTIME refusal is
the entry's own (:func:`lab_commons.box.heavy.require`, called first in its ``main``); this row names the door
before the command is ever started, and a heavy test is never run where the capability is absent
(:func:`mark_heavy_tests`, the family pytest plugin).

THE ENTRIES ARE THE REPO'S DATA, never this kit's. A repo declares them in its ``pyproject.toml``::

    [tool.dev_lab.heavy]
    modules = ["pkg.campaign_driver"]           # python -m <module>
    scripts = ["examples/run_search.py", "examples/benchmarks/"]  # python <script>; a trailing / is every one under it
    bins = ["optimizer"]                         # cargo run --bin <bin>, or the built target/<profile>/<bin>

:func:`heavy_rules` renders them into ONE row of the repo's ``deny-rules.json`` (its adoption module's
``LOCAL_RULES``); a pytest selection of the heavy need marker (:data:`lab_commons.box.heavy.CAPABILITY`) is part of
every such row. The pattern is a PREFILTER: the host is judged by ``asks`` (:func:`main` ``--admit``), so the same row
admits the command on a compute host, and the user's approval words on the line
(:data:`lab_commons.hostenv.HEAVY_APPROVED_ENV`) admit it for that run. A refusal reads the host's CLASS
(:mod:`dev_lab.dev.hostclass`, D247): on a light host it names the strong hosts the work moves to.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Final, cast

from lab_commons.box.heavy import CAPABILITY, DOOR, RULE, refusal
from lab_commons.hostenv import HEAVY_APPROVED_ENV

from dev_lab.dev.disclosure import details_for
from dev_lab.dev.hooks import DenyRule
from dev_lab.dev.venvpath import venv_interpreter

if TYPE_CHECKING:
    import pytest

__all__ = ['KEYS', 'TABLE', 'Heavy', 'declared', 'heavy_rules', 'main', 'mark_heavy_tests', 'pattern']

#: Where a repo declares its heavy entries.
TABLE: Final = '[tool.dev_lab.heavy]'
#: Every key the table declares, each a list of strings.
KEYS: Final = ('modules', 'scripts', 'bins')

#: Leading environment assignments, quoted values included.
_ENVS: Final = r"""(?:[A-Za-z_]\w*=(?:"[^"]*"|'[^']*'|\S*)\s+)*"""
#: An interpreter, optionally through ``uv run`` and its options, then the interpreter's own options.
_PYTHON: Final = (
    r'(?:uv\s+run\s+(?:--?[\w-]+(?:[\s=](?!python)[^\s-]\S*)?\s+)*)?'
    r'\S*python[\w.]*(?:\.exe)?\s+(?:-\S+\s+)*'
)
#: BOXED-CARGO's door (:mod:`dev_lab.dev.cargobox`) wrapping the cargo line: the box bounds a build, not where a heavy
#: run may start, so ``cargobox -- cargo run --bin <heavy>`` is the same launch (#1351: the door bypassed this row).
_CARGOBOX: Final = rf'(?:{_PYTHON}-m\s+dev_lab\.dev\.cargobox\s+(?:--\s+)?)?'
_END: Final = r'(?=$|[\s;&|)])'
_APPROVED: Final = re.compile(rf'\b{HEAVY_APPROVED_ENV}=(?:"[^"\s][^"]*"|\'[^\'\s][^\']*\'|[^\s"\']+)')


@dataclass(frozen=True)
class Heavy:
    """A repo's declared heavy entries."""

    modules: tuple[str, ...] = ()
    scripts: tuple[str, ...] = ()
    bins: tuple[str, ...] = ()


def declared(manifest: Mapping[str, object]) -> Heavy | None:
    """The :data:`TABLE` of a parsed ``pyproject.toml``, or ``None`` when the repo declares none.

    Raises:
        ValueError: an unknown key, or a value that is not a list of non-empty strings -- each named.

    """
    table = _table(_table(manifest.get('tool')).get('dev_lab')).get('heavy')
    declared_table = _table(table)
    if table is None:
        return None
    if not isinstance(table, Mapping):
        msg = f'{TABLE} must be a table of {", ".join(KEYS)}'
        raise TypeError(msg)
    bad = [f'unknown key {key!r} (keys: {", ".join(KEYS)})' for key in declared_table if key not in KEYS]
    good = {key: _strings(declared_table.get(key, [])) for key in KEYS}
    bad += [f'{key} must be a list of non-empty strings' for key, value in good.items() if value is None]
    if bad:
        msg = f'{TABLE}: {"; ".join(bad)}'
        raise ValueError(msg)
    return Heavy(*(good[key] or () for key in KEYS))


def _table(value: object) -> Mapping[str, object]:
    """*value* as a parsed TOML table (string keys); anything that is not a table reads as an empty one."""
    return cast('Mapping[str, object]', value) if isinstance(value, Mapping) else {}


def _strings(value: object) -> tuple[str, ...] | None:
    """*value* as a tuple of non-empty strings, or ``None`` when it is not a list of only those."""
    if not isinstance(value, list):
        return None
    items = cast('list[object]', value)
    strings = tuple(v for v in items if isinstance(v, str) and v)
    return strings if len(strings) == len(items) else None


def _script(script: str) -> str:
    """A declared script as a path pattern, either separator; a trailing ``/`` declares every script under it."""
    spelled = re.escape(script.rstrip('/')).replace('/', r'[\\/]')
    return rf'{spelled}[\\/]\S+\.py' if script.endswith('/') else spelled


def pattern(heavy: Heavy) -> str:
    """The prefilter: each declared entry's launch shape, and a pytest or verify selection of the heavy marker."""
    forms = [rf'{_PYTHON}-m\s+{re.escape(module)}(?:\.__main__)?{_END}' for module in heavy.modules]
    forms += [rf'{_PYTHON}(?:\S*[\\/])?{_script(script)}{_END}' for script in heavy.scripts]
    forms += [rf'{_CARGOBOX}cargo\s+run\b[^\n;&|]*\s--bin[\s=]+{re.escape(b)}{_END}' for b in heavy.bins]
    forms += [rf'\S*target[\\/](?:release|debug)[\\/]{re.escape(b)}(?:\.exe)?{_END}' for b in heavy.bins]
    marker = rf'["\']?{CAPABILITY}["\']?{_END}'
    forms += [
        rf'(?:{_PYTHON}-m\s+)?pytest\b[^\n;&|]*\s-m\s+{marker}',
        rf'{_PYTHON}-m\s+dev_lab\.dev\.verify\b[^\n;&|]*\s--part\s+(?:\S*\+)?{CAPABILITY}(?:\+\S*)?{_END}',
    ]
    return _ENVS + '(?:' + '|'.join(forms) + ')'


def _examples(heavy: Heavy) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The commands the row refuses and permits, derived from the declaration: the row's own controls."""
    python = venv_interpreter(os_name='nt')
    refuses = [f'{python} -m {m} run set.toml' for m in heavy.modules]
    refuses += [f'{python} {s}{"bench.py" if s.endswith("/") else ""} --flag' for s in heavy.scripts]
    refuses += [
        f'{box}cargo run --release --bin {b}'
        for b in heavy.bins
        for box in ('', f'{python} -m dev_lab.dev.cargobox -- ')
    ]
    refuses += [f'{python} -m pytest -m {CAPABILITY} tests', f'{python} -m dev_lab.dev.verify --part {CAPABILITY}']
    permits = [f'{python} -m {m}_helpers' for m in heavy.modules]
    permits += [f'git add {s}' for s in heavy.scripts]
    permits += [f'cargo build --bin {b}' for b in heavy.bins]
    permits += ['cargo test -p core --lib', f'{python} -m pytest -m "not {CAPABILITY}" tests']
    return tuple(refuses), tuple(permits)


def heavy_rules(root: Path) -> tuple[DenyRule, ...]:
    """The NO-LOCAL-HEAVY row of the repo at *root*, or none when its ``pyproject.toml`` declares no :data:`TABLE`."""
    manifest = root / 'pyproject.toml'
    heavy = declared(tomllib.loads(manifest.read_text(encoding='utf-8'))) if manifest.is_file() else None
    if heavy is None:
        return ()
    refuses, permits = _examples(heavy)
    return (
        DenyRule(
            id=RULE,
            pattern=pattern(heavy),
            matches='command',
            asks='dev_lab.dev.heavyguard',
            hazard='a heavy compute entry saturates every core and the memory of the box it starts on; on a '
            'workstation one froze the whole system (user ruling 2026-11-26).',
            remedy=DOOR.replace('`python -m', '`{python} -m'),  # the engine names the interpreter
            refuses=refuses,
            permits=permits,
        ),
    )


def _admit_refusal(payload: Mapping[str, object]) -> str | None:
    """The refusal for a hook *payload* whose command the row's prefilter matched; ``None`` admits it.

    The host's two lines (:func:`lab_commons.box.heavy.refusal`) and the row's ``details:`` pointer: a refusal's shape.
    """
    tool_input = payload.get('tool_input')
    command = str(_table(tool_input).get('command', ''))
    if not command or _APPROVED.search(command):
        return None
    why = refusal(command.strip().splitlines()[0])
    return None if why is None else f'{why}\n{_class_line()}{details_for(RULE)}'


def _class_line() -> str:
    """The host's class line: on a light host the strong hosts heavy work moves to (:mod:`dev_lab.dev.hostclass`)."""
    from dev_lab.dev import hostclass  # noqa: PLC0415 -- the hosts-config read, only on a refusal

    try:
        light = hostclass.light_here()
    except ValueError as bad:  # a refused promotion names its own door
        return f'{bad}\n'
    strong = ', '.join(hostclass.strong_hosts()) or '(none declared)'
    return f'{light.splitlines()[0]} Strong hosts: {strong}.\n' if light else ''


def mark_heavy_tests(items: Sequence[pytest.Item], *, why: str | None) -> int:
    """Turn every collected test carrying the heavy marker into a never-run xfail naming *why*; how many it marked.

    *why* is :func:`lab_commons.box.heavy.refusal` for this host, read once by the caller; ``None`` (a host that may
    run heavy compute) marks nothing. ``run=False``: the body never starts, so no heavy work is begun to be failed.
    """
    if why is None:
        return 0
    import pytest  # noqa: PLC0415 -- the guard's --admit path never loads pytest

    heavy = [item for item in items if item.get_closest_marker(CAPABILITY) is not None]
    for item in heavy:
        item.add_marker(pytest.mark.xfail(run=False, reason=why, strict=False))
    return len(heavy)


def main(argv: Sequence[str] | None = None, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    """``--admit``: judge a shell hook payload on stdin; a refusal exits 1 with its reason on stdout."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.heavyguard', description=main.__doc__)
    parser.add_argument('--admit', action='store_true', required=True)
    parser.parse_args(argv)
    try:
        payload = json.loads((stdin or sys.stdin.buffer).read().decode('utf-8'))
        reason = _admit_refusal(_table(payload))
    except ValueError, OSError, RuntimeError:
        return 0
    if reason is None:
        return 0
    out = stdout or sys.stdout.buffer
    out.write(reason.encode('utf-8') + b'\n')
    out.flush()
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

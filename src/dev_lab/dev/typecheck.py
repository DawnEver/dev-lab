"""TYPES-RATCHET: pyright over a repo's ``[tool.pyright]``, its error counts per owner a ratchet that never rises.

User ruling (consumer v1 ledger D107): type checking is a family mechanism. The family base is the
``[tool.pyright]`` section dev-lab owns (:data:`dev_lab.dev._famconfig_pyproject_rows.PYRIGHT`: ``src`` strict,
``tests`` basic); ``verify`` runs this module as a lint step (:data:`dev_lab.dev.verifysteps.LINT_STEPS`).

THE RATCHET is ``[tool.dev_lab.typecheck.errors]`` in the repo's ``pyproject.toml``, one record PER PLATFORM
(user ruling, dev-lab D137): ``linux = { <owner> = <count> }``, ``windows = {...}``, ``darwin = {...}`` -- pyright
resolves ``sys.platform`` branches and platform stubs, so one tree counts differently on each, and a platform is
judged only against its own record (``--pythonplatform`` is passed, so any host measures any of them). A judgment
with no ``--platform`` -- verify's lint step -- judges ALL THREE, so a regression only darwin or windows resolves is
red on the PR's linux ``tests/base``, not first on the nightly run (user ruling 2026-12-15): as many at once as the
host's memory holds (:func:`platform_workers`), and ONCE per part -- a sharded part's shard 1 alone. An
owner is the child package of the repo's package a file lies in (``src/<package>/<owner>/...``, the OWNER-DAG
owners), a module directly in the package counting as the package's own name, and any other file its top
directory (``tests``, ``scripts``). A count ABOVE the record is refused as a regression, and so is an owner
measured and unrecorded. A count AT or BELOW it passes, the slack printed as information: the record is
INTEGRATION'S fact, never a pull request's, so no pull request edits it -- every PR that removed a type error once
had to rewrite the one shared record line, and any two such PRs conflicted on it. The record is lowered in one
place, on integration after a landing, by the integrator running ``--write`` (integration takes only forge merges,
so that is the integrator's own small PR, and no automatic integration writer runs pyright).

A repo with no ``[tool.pyright]`` is not judged and says so: whether it must adopt the base is
``famtests.configrender.assert_every_section_is_owned``'s (a pending section is named there).

Astral's ``ty`` is a documented future option (docs-src/dev/refusals.md#types-ratchet), not adopted: one checker
judges.

Exit codes follow :func:`dev_lab.dev.reports.read_lint`: ``0`` clean, ``1`` refused (printed), ``2`` pyright did
not run. ``--write`` is integration's door: it records the platform's measured counts (an owner's first count, or
a lower one, an owner measured at zero dropping out); it refuses to raise a recorded count, so the record only
falls. A platform with no record is refused; its first record is written once with ``--record-platform``, which
refuses a platform already recorded.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import subprocess
import sys
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import IO, TYPE_CHECKING, Final, cast

import lab_commons.launch as _door
import tomlkit
from lab_commons.log import emit
from lab_commons.proc import system_memory

from dev_lab.dev import harness
from dev_lab.dev._ownerdag_tree import python_tree
from dev_lab.dev.family import declared_table
from dev_lab.dev.heavybox import GB, reserve_mem_gb

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_lab.dev._ownerdag_tree import PythonTree

__all__ = [
    'CLEAN',
    'ERRORED',
    'FOUND',
    'INSTALL_DOOR',
    'RULE_ID',
    'PyrightCrashedError',
    'check',
    'command',
    'counts',
    'crash_diagnosis',
    'main',
    'owner',
    'platform_key',
    'problems',
    'slack',
]

RULE_ID: Final = 'TYPES-RATCHET'
CLEAN: Final = 0
FOUND: Final = 1
ERRORED: Final = 2

#: What a missing checker is fixed by: pyright ships in the ``dev-lab[test]`` kit.
INSTALL_DOOR: Final = 'python -m dev_lab.dev.dep --sync (pyright ships in the dev-lab[test] extra)'
_DOOR: Final = 'fix the type errors; a count may never be raised by hand'
#: What a count below its record says: information, never a refusal (no pull request edits the record).
_SLACK: Final = 'integration lowers it at landing (`python -m dev_lab.dev.typecheck --write` there)'
_RECORD_DOOR: Final = 'record it once with `python -m dev_lab.dev.typecheck --record-platform{flag}`'
#: ``sys.platform`` -> the record's key and pyright's ``--pythonplatform`` value.
_PLATFORMS: Final = {'linux': ('linux', 'Linux'), 'win32': ('windows', 'Windows'), 'darwin': ('darwin', 'Darwin')}
_KEYS: Final = dict(_PLATFORMS.values())
_DETAILS: Final = 'details: docs-src/dev/refusals.md#types-ratchet (dev-lab)'


def command() -> tuple[str, ...] | None:
    """``python -m pyright`` of THIS interpreter, so the checker is the locked one.

    Run as a module, never as its console shim: an overlay environment (``dev_lab.dev.venvshare``) lays no shims.
    """
    return (sys.executable, '-m', 'pyright') if importlib.util.find_spec('pyright') is not None else None


def platform_key(system: str = sys.platform) -> str:
    """The record key of a ``sys.platform`` value: ``linux``, ``windows`` or ``darwin``."""
    if system not in _PLATFORMS:
        msg = f'{system!r} has no types record: pyright measures {sorted(_KEYS)}'
        raise ValueError(msg)
    return _PLATFORMS[system][0]


def owner(tree: PythonTree | None, rel: str) -> str:
    """The owner a repo-relative POSIX path counts against (see the module docstring)."""
    parts = PurePosixPath(rel).parts
    if tree is not None:
        base = PurePosixPath(tree.directory).parts
        if parts[: len(base)] == base and len(parts) > len(base):
            return parts[len(base)] if len(parts) > len(base) + 1 else tree.package
    return parts[0]


def counts(report: Mapping[str, object], root: Path, tree: PythonTree | None) -> dict[str, int]:
    """Error counts per owner from pyright's ``--outputjson`` *report* (warnings and information do not count)."""
    found: Counter[str] = Counter()
    diagnostics = report.get('generalDiagnostics', [])
    for item in diagnostics if isinstance(diagnostics, list) else []:
        if isinstance(item, dict) and item.get('severity') == 'error':
            path = Path(str(item.get('file', '')))
            rel = path.resolve().relative_to(root.resolve()).as_posix() if path.is_absolute() else path.as_posix()
            found[owner(tree, rel)] += 1
    return dict(sorted(found.items()))


def problems(measured: Mapping[str, int], recorded: Mapping[str, int]) -> list[str]:
    """Every refusal of *measured* against *recorded*: a count above its record, an owner the record lacks."""
    out: list[str] = []
    for name in sorted(set(measured) | set(recorded)):
        now, floor = measured.get(name, 0), recorded.get(name)
        if floor is None:
            out.append(f"{name}: {now} type error(s), and the platform's types record has no {name}")
        elif now > floor:
            out.append(f'{name}: {now} type error(s), above its recorded {floor} -- a regression of {now - floor}')
    return out


def slack(measured: Mapping[str, int], recorded: Mapping[str, int]) -> list[str]:
    """Every owner measured below its record, by how much: information that integration lowers it, never a refusal."""
    return [
        f'{name}: {floor - measured.get(name, 0)} below its recorded {floor}'
        for name, floor in sorted(recorded.items())
        if measured.get(name, 0) < floor
    ]


def _shape_door(errors: object, key: str) -> str:
    """The door out of a malformed record: a flat ``owner -> count`` table nests under the platform measuring it."""
    table = cast('dict[str, object]', errors) if isinstance(errors, dict) else {}
    if table and all(isinstance(count, int) for count in table.values()):
        body = ', '.join(f'{owner} = {count}' for owner, count in table.items())
        return f'nest it under the platform it was measured on: {key} = {{ {body} }}'
    return f'delete the table, then {_RECORD_DOOR.format(flag=f" --platform {key}")}'


def _recorded(root: Path, key: str) -> tuple[bool, dict[str, dict[str, int]]]:
    """Whether *root* adopts the base (a ``[tool.pyright]`` table), and its recorded counts per platform."""
    path = root / 'pyproject.toml'
    data = tomllib.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    errors = declared_table(data, 'typecheck', {}).get('errors', {})
    shaped = isinstance(errors, dict) and all(
        key in _KEYS and isinstance(record, dict) and all(isinstance(v, int) and v >= 0 for v in record.values())
        for key, record in errors.items()
    )
    if not shaped:
        msg = (
            f'[tool.dev_lab.typecheck.errors] must map platform -> {{ owner -> count >= 0 }} '
            f'(platforms {sorted(_KEYS)}), not {errors!r} -- {_shape_door(cast("object", errors), key)}\n{_DETAILS}'
        )
        raise ValueError(msg)
    records = {str(k): {str(o): int(c) for o, c in r.items()} for k, r in errors.items()}
    return 'pyright' in data.get('tool', {}), records


#: A crashed pyright's words -> the cause named and its door, first match wins (EVERY-WALL-TEACHES).
_CRASH_CAUSES: Final = (
    (('modulenotfounderror', 'importerror', 'no module named'), 'an import', INSTALL_DOOR),
    (
        ('config', 'pyproject', 'could not be parsed'),
        'its configuration',
        'fix [tool.pyright] in pyproject.toml (`python -m pyright` in the checkout shows the error)',
    ),
    (
        ('node', 'npm', 'nodeenv'),
        'its Node.js runtime',
        INSTALL_DOOR + '; pyright downloads Node on first run, so a box without network needs Node on PATH',
    ),
)
#: How many of a crashed pyright's lines are shown; the rest is in the checker's own run.
_CRASH_LINES: Final = 8
#: One pyright run's bound. MEASURED (dev-lab CI, pyright 1.1.414, ~4300 errors): one platform ~4 min on a 3-core
#: 7 GB macOS runner, three concurrent ~3 min on a 16 GB one -- so 1200 s is a 5x margin over one run.
BOUND_S: Final = 1200
#: Memory one concurrent pyright run is given (MEASURED: three on 7 GB each passed 1200 s; three on 16 GB ~3 min).
_MEMORY_PER_RUN: Final = 4 * 1024**3


class PyrightCrashedError(RuntimeError):
    """Pyright exited 2+ (a crash, a config or runtime error) rather than reporting counts; carries its diagnosis."""


def crash_diagnosis(returncode: int, stderr: str, stdout: str) -> str:
    """Pyright's own first error lines, the cause named from them and its door. Pure over its arguments."""
    said = [line for line in (stderr.splitlines() + stdout.splitlines()) if line.strip()][:_CRASH_LINES]
    lowered = '\n'.join(said).lower()
    cause, remedy = 'an unclassified crash', f'run `python -m pyright` in the checkout and read its error; {_DETAILS}'
    for words, named, door in _CRASH_CAUSES:
        if any(word in lowered for word in words):
            cause, remedy = named, door
            break
    shown = ''.join(f'  | {line}\n' for line in said) or '  | (pyright printed nothing)\n'
    return (
        f'{RULE_ID}: pyright exited {returncode}, a crash of the checker rather than a count; cause: {cause}\n'
        f'{shown}Door: {remedy}\n'
    )


def _measure(root: Path, pyright: tuple[str, ...], key: str) -> dict[str, object]:
    argv = [*pyright, '--outputjson', '--pythonplatform', _KEYS[key], '--pythonpath', sys.executable]
    try:
        done = _door.run(
            argv,
            cwd=root,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
            timeout=BOUND_S,
        )
    except subprocess.TimeoutExpired:
        msg = (
            f'{RULE_ID}: pyright did not finish within {BOUND_S} s for {key} (one run takes ~4 min): the host stalled\n'
            f'Door: rerun `python -m dev_lab.dev.typecheck --platform {key}` alone; still stalled, report the host; '
            f'{_DETAILS}\n'
        )
        raise PyrightCrashedError(msg) from None
    if done.returncode >= ERRORED:
        raise PyrightCrashedError(crash_diagnosis(done.returncode, done.stderr or '', done.stdout or ''))
    report = json.loads(done.stdout)
    if not isinstance(report, dict):
        raise TypeError(done.stdout[:200])
    return report


def _write(root: Path, key: str, measured: Mapping[str, int]) -> None:
    path = root / 'pyproject.toml'
    document = tomlkit.parse(path.read_text(encoding='utf-8'))
    tool = document.setdefault('tool', tomlkit.table(is_super_table=True))
    lab = tool.setdefault('dev_lab', tomlkit.table(is_super_table=True))
    table = lab.setdefault('typecheck', tomlkit.table(is_super_table=True))
    errors = table.setdefault('errors', tomlkit.table())
    inline = tomlkit.inline_table()
    inline.update({name: count for name, count in measured.items() if count})
    errors[key] = inline
    path.write_text(tomlkit.dumps(document), encoding='utf-8', newline='')


def _measured(root: Path, handle: IO[str], key: str) -> tuple[dict[str, int], dict[str, dict[str, int]]] | int:
    """``(measured, records)``, or the exit code when there is nothing to judge (not adopted, or not run)."""
    try:
        adopted, recorded = _recorded(root, key)
    except (OSError, ValueError) as exc:
        handle.write(f'{RULE_ID}: {exc}\n')
        return ERRORED
    if not adopted:
        handle.write(f'{RULE_ID}: {root.name} declares no [tool.pyright], so its types are not judged\n')
        return CLEAN
    pyright = command()
    if pyright is None:
        handle.write(f'pyright is not installed in {sys.prefix}: {INSTALL_DOOR}\n')
        return ERRORED
    try:
        report = _measure(root, pyright, key)
    except PyrightCrashedError as exc:
        handle.write(str(exc))
        return ERRORED
    except (ValueError, TypeError) as exc:
        handle.write(f'{RULE_ID}: pyright gave no JSON report ({exc})\n')
        return ERRORED
    return counts(report, root, python_tree(root)), recorded


def check(
    root: Path,
    *,
    handle: IO[str],
    platform: str | None = None,
    write: bool = False,
    record_platform: bool = False,
) -> int:
    """Run pyright over *root* for *platform* (the running one by default) and judge it against that platform's record.

    ``CLEAN``, ``FOUND`` or ``ERRORED``. *write* lowers the platform's record; *record_platform* writes its first.
    """
    key = platform or platform_key()
    reading = _measured(root, handle, key)
    if isinstance(reading, int):
        return reading
    measured, records = reading
    flag = '' if platform is None or platform == platform_key() else f' --platform {key}'
    if record_platform:
        if key in records:
            handle.write(
                f'{RULE_ID}: --record-platform writes a first record, and {key} already records {records[key]}\n'
            )
            return FOUND
        _write(root, key, measured)
        handle.write(f'types ratchet recorded for {key} ({RULE_ID} holds): {measured}\n')
        return CLEAN
    if key not in records:
        handle.write(
            f'{RULE_ID}: [tool.dev_lab.typecheck.errors] has no {key} record ({sum(measured.values())} type error(s) '
            f'measured) -- {_RECORD_DOOR.format(flag=flag)}\n{_DETAILS}\n'
        )
        return FOUND
    recorded = records[key]
    if write:
        risen = [f'{n}: {c} > {recorded[n]}' for n, c in measured.items() if n in recorded and c > recorded[n]]
        if not risen:
            _write(root, key, measured)
        handle.write(
            f'{RULE_ID}: --write never raises a recorded count: {", ".join(risen)}\n'
            if risen
            else f'types ratchet recorded for {key} ({RULE_ID} holds): {measured}\n'
        )
        return FOUND if risen else CLEAN
    found = problems(measured, recorded)
    lines = [f'{RULE_ID}: {len(found)} {key} refusal(s)', *found, f'door: {_DOOR}', _DETAILS] if found else []
    # A pass is not spelled `<RULE>: ...`, the shape of a refusal: the wall recorder would log it as a doorless wall.
    below = slack(measured, recorded)
    held = (
        f'types ratchet holds ({RULE_ID}): {sum(measured.values())} {key} type error(s), no owner above its record'
        + (f'; {", ".join(below)} -- {_SLACK}' if below else '')
    )
    handle.write('\n'.join(lines or [held]))
    handle.write('\n')
    return FOUND if found else CLEAN


def _check_every_platform(root: Path, *, handle: IO[str]) -> int:
    """Judge *root* against EVERY platform's record from this one host: the worst of the three verdicts.

    A pull request's run measures its own runner's platform alone, so a regression only another platform sees went
    red first on the nightly full run (dev-lab: darwin 987 -> 992 across PRs whose runs were all green). So the
    verify lint step judges all three on every run (user ruling 2026-12-15), and ``tests/base`` -- a merge condition
    -- is red on the PR. The three pyright runs are concurrent subprocesses; each platform's verdict is printed
    whole, in a fixed order, a verdict the platforms share (not adopted) once.
    """

    def judged(key: str) -> tuple[int, str]:
        out = io.StringIO()
        return check(root, handle=out, platform=key), out.getvalue()

    with ThreadPoolExecutor(max_workers=platform_workers(_free_memory())) as pool:
        verdicts = list(pool.map(judged, sorted(_KEYS)))
    for text in dict.fromkeys(text for _, text in verdicts):
        handle.write(text)
    return max(code for code, _ in verdicts)


def _free_memory() -> int | None:
    """What this host has free now past the margin its box keeps, in bytes; ``None`` when it cannot be read."""
    memory = system_memory()
    return None if memory is None else max(0, memory.available_bytes - int(reserve_mem_gb() * GB))


def platform_workers(memory: int | None) -> int:
    """How many platforms' pyright runs fit in the free *memory* at once, 1..3 (unknown: 1).

    MEASURED 2026-12-25: decided by the host's total, three runs of 3.4 GB each left 0.6 GB on a 32 GB box in use, and
    every session on it crawled.
    """
    return 1 if memory is None else max(1, min(len(_KEYS), memory // _MEMORY_PER_RUN))


def _judging_shard() -> str:
    """``''`` when this run judges every platform; else the line naming the shard that does (ONCE PER PART).

    The judgment is a fact about the tree, so a sharded part (:func:`dev_lab.dev.harness.shard`, ``"<i>/<N>"``)
    runs it on shard 1 alone -- each of N shards repeating it cost N times the runner time and timed out N times.
    """
    index, _, count = harness.shard().partition('/')
    if not index.isdigit() or int(index) == 1:
        return ''
    return f'types ratchet: judged once per part, by shard 1/{count} (this is shard {index}/{count})'


def main(argv: list[str] | None = None) -> int:
    """Judge the tree at the working directory on every platform (one with ``--platform``); ``--write`` records."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.typecheck', description=__doc__.splitlines()[0])
    parser.add_argument(
        '--platform',
        choices=sorted(_KEYS),
        help='one platform (default: judge all three; --write records the running one)',
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        '--write',
        action='store_true',
        help="lower the platform's record in pyproject.toml (integration's door, at landing)",
    )
    mode.add_argument('--record-platform', action='store_true', help="write a platform's FIRST record")
    parsed = parser.parse_args(argv)
    if parsed.platform is None and not (parsed.write or parsed.record_platform):
        if judge := _judging_shard():
            emit(judge)
            return CLEAN
        return _check_every_platform(Path.cwd(), handle=sys.stdout)
    return check(
        Path.cwd(),
        handle=sys.stdout,
        platform=parsed.platform,
        write=parsed.write,
        record_platform=parsed.record_platform,
    )


if __name__ == '__main__':
    raise SystemExit(main())

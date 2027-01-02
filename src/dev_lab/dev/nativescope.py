"""NATIVE SCOPE -- a TARGETED measure whose tests never import a stale native is not judging that binary.

:func:`dev_lab.dev.buildidentity.refusal` stops ``verify`` while an installed native was built from other inputs
than the tree's. A targeted run of pure-Python tests (a consumer, 2026-12-02) loads no native, so the refusal's
reason -- "a run here would judge a binary of other inputs" -- does not hold, and its door (a full native rebuild)
is work the box is told not to run. :func:`refusal` admits such a run, with one line saying why, when every selected
test file's static import closure (:meth:`dev_lab.dev.footprint.Footprints.imports`: its conftest chain and the
transitive closure of its in-repo imports) names no import name of a stale native. A refusal names each module
importing the native and where (module level, or inside which function). It FAILS CLOSED: an untargeted run, a
selected path that is not a ``.py`` file or a directory of test files, or a module that can import by a computed
name (``import_module``, a subprocess) keeps the refusal. A READ BY PATH does not: it widens the carry footprint
(``[tool.dev_lab.carry.reads]``), but reading a file loads no extension, so it is no door here.

``verify --native-free`` (PROPOSED, a seat's wall 2026-12-11: after a crate move every verify was refused until a
native rebuild that itself waited on a frozen grant) is the declared door meanwhile: :func:`native_free` narrows the
selection -- the whole suite when none is named -- to the tests whose closure reaches no stale or pending native, each
other one ``--ignore``-d by name; those stay refused. Every refusal here names it (:data:`DOOR`), except the one
it led to: a selection it left nothing of says which import reaches the native (:data:`NONE_FREE`), or the way on was
the command just refused (2027-01-02, two seats, one guard each).
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import buildidentity, nativelane
from dev_lab.dev.footprint import Footprints
from dev_lab.dev.selection import is_targeted, selected_paths

if TYPE_CHECKING:
    from collections.abc import Iterable
    from importlib import metadata

__all__ = ['DOOR', 'NATIVE_FREE', 'NONE_FREE', 'gate', 'import_names', 'native_free', 'refusal']

#: The verify flag running only the tests no stale or pending native reaches (PROPOSED).
NATIVE_FREE: Final = '--native-free'

#: The door every native refusal names for the tests that do not need the native.
DOOR: Final = (
    f'Meanwhile: python -m dev_lab.dev.verify {NATIVE_FREE} [-- <paths>] runs only the selected tests (the whole '
    'suite when none is named) whose imports reach no stale or pending native; the native-needing ones stay refused.'
)

#: Said instead of :data:`DOOR` when :data:`NATIVE_FREE` left no selected test.
NONE_FREE: Final = (
    f'{NATIVE_FREE} leaves none of the selected tests: each one reaches the native, as named above. Door: cut that '
    'import (one inside a fixture counts only for the tests that request it), or read the test from the forge part '
    'of the pushed head.'
)


def import_names(dist: metadata.Distribution) -> frozenset[str]:
    """Every top-level name *dist* may be imported by -- WIDE, since a missed name would admit a stale binary."""
    names = {(dist.metadata['Name'] or '').replace('-', '_').replace('.', '_')}
    names |= set((dist.read_text('top_level.txt') or '').split())
    for file in dist.files or ():
        parts = PurePosixPath(str(file)).parts
        if parts and parts[0] != '..' and not parts[0].endswith(('.dist-info', '.egg-info')):
            names.add(parts[0].split('.')[0] if len(parts) == 1 else parts[0])
    return frozenset(name for name in names if name)


def _tests(footprints: Footprints, root: Path, arguments: tuple[str, ...]) -> list[str] | None:
    """The test files *arguments* select, repo-relative; ``None`` when one selection cannot be read."""
    tests: list[str] = []
    collected = footprints.tests()
    for path in selected_paths(arguments):
        rel = (root / path).resolve().relative_to(root.resolve()).as_posix()
        if (root / path).is_dir():
            tests += [test for test in collected if rel in {'.', ''} or test.startswith(f'{rel}/')]
        elif rel.endswith('.py'):
            tests.append(rel)
        else:
            return None
    return tests or None


def _ignored(arguments: tuple[str, ...]) -> frozenset[str]:
    """The paths *arguments* ``--ignore`` (``--ignore=P`` or ``--ignore P``), POSIX."""
    glued = [arg.removeprefix('--ignore=') for arg in arguments if arg.startswith('--ignore=')]
    spaced = [arguments[i + 1] for i, arg in enumerate(arguments[:-1]) if arg == '--ignore']
    return frozenset(Path(path).as_posix() for path in (*glued, *spaced))


def _native_names(
    root: Path, dists: list[metadata.Distribution] | None, prefix: Path | None
) -> tuple[str | None, frozenset[str]]:
    """``(refusal, import names)`` of the stale -- else the pending or opted-out -- natives; ``(None, ...)``: none."""
    names = frozenset(name for dist, _line in buildidentity.stale(dists) for name in import_names(dist))
    if (why := buildidentity.refusal(dists)) is None:
        env = Path(sys.prefix) if prefix is None else prefix
        names = frozenset(name.replace('-', '_') for name in nativelane.missing(root, env))
        why = nativelane.refusal(root, env) if names else None
    return why, names


def _reaching(footprints: Footprints, tests: Iterable[str], names: frozenset[str]) -> dict[str, list[str]]:
    """Each of *tests* whose import closure reaches one of *names*, or can import dynamically: why, by module."""
    details: dict[str, list[str]] = {}
    for test in dict.fromkeys(tests):
        reach = footprints.imports(test)
        said = details.setdefault(test, [])
        sites = [f'{module} imports {name} {where}' for module, name, where in reach.sites if name in names]
        if sites:
            reached = sorted({name for _module, name, _where in reach.sites if name in names})
            said.append(f'{test} reaches native import(s): {", ".join(reached)} ({"; ".join(sites)}).')
        for module, mechanism in reach.dynamic:
            said.append(
                f'{test}: {module} can import dynamically ({mechanism}), so no native import can be ruled out. '
                f'Door: import by a literal name in {module}, or measure it where the native is built.'
            )
    return {test: said for test, said in details.items() if said}


def native_free(
    root: Path,
    arguments: tuple[str, ...],
    *,
    distributions: Iterable[metadata.Distribution] | None = None,
    prefix: Path | None = None,
) -> tuple[str, ...]:
    """*arguments* narrowed to the tests no stale or pending native reaches: each other one ``--ignore``-d.

    An untargeted run selects every collected test's top directory first. Nothing stale or pending ignores nothing.
    """
    _why, names = _native_names(root, None if distributions is None else list(distributions), prefix)
    footprints = Footprints.working(root)
    tops = sorted({test.split('/')[0] for test in footprints.tests()})
    selected = arguments if is_targeted(root, arguments) else (*tops, *arguments)
    tests = _tests(footprints, root, selected) or []
    return (*selected, *(f'--ignore={test}' for test in _reaching(footprints, tests, names) if names))


def refusal(
    root: Path,
    arguments: tuple[str, ...],
    *,
    targeted: bool,
    distributions: Iterable[metadata.Distribution] | None = None,
    prefix: Path | None = None,
) -> tuple[str | None, str | None]:
    """``(refusal, note)``: the stale- or missing-native refusal, or ``None`` with the line saying why a run runs.

    A native *root* declares and the environment at *prefix* (this interpreter's) lacks -- a Python-first env whose
    native build is pending, or a source-only lane (:mod:`dev_lab.dev.nativelane`) -- is judged like a stale one.
    A test the arguments ``--ignore`` (:func:`native_free`) is not judged.
    """
    why, names = _native_names(root, None if distributions is None else list(distributions), prefix)
    if why is None or not targeted:
        return why, None
    try:
        footprints = Footprints.working(root)
        tests = _tests(footprints, root, arguments)
    except OSError, ValueError:
        return why, None
    left = [test for test in tests or () if test not in _ignored(arguments)]
    details = [detail for said in _reaching(footprints, left or tests or (), names).values() for detail in said]
    if details or not left:
        closing = [NONE_FREE] if details and not left else []
        return '\n'.join([why, *(f'Native scope: {detail}' for detail in details), *closing]), None
    shown = ', '.join(sorted(names))
    return (
        None,
        f'verify: the installed native build is stale or pending, but the targeted tests do not import {shown}: run',
    )


def gate(root: Path, arguments: tuple[str, ...], *, targeted: bool) -> str | None:
    """:func:`refusal` as verify asks it: the refusal, or ``None`` -- a let-through's one-line note said here."""
    why, note = refusal(root, arguments, targeted=targeted)
    if note:
        emit(note)
    return why and (why if why.endswith(NONE_FREE) else f'{why}\n{DOOR}')

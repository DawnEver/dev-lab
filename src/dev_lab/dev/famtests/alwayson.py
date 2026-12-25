"""The family rows NO repo can drop: a pytest plugin that installing dev-lab switches on.

THE ONE EXCEPTION TO THIS PACKAGE'S SHAPE, and it is a user ruling (2026-11-07), not a convenience:
SCRIPT-MATCHES-LANGUAGE is enforced in every family repo from ONE place, with no per-repo copy and
no opt-out. Every other body in :mod:`dev_lab.dev.famtests` is parametrized by a consumer file that
names its repo's facts; this rule has none left to name -- the corpus is the repo's tracked files,
the exemptions are :data:`dev_lab.dev.translations.EXEMPT_PREFIXES`, and the languages, roots and declared set are
DATA in
the repo's own manifest (``[tool.dev_lab.translations]``, :func:`dev_lab.dev.translations.declared_translations`; the
set added for D26, 2026-11-17, when memory and tasks lost their exemption) -- so a consumer file could only be a
copy, or a place to forget it.

HOW IT REACHES A REPO. dev-lab registers :mod:`dev_lab.pytest_family` under pytest's ``pytest11``
entry point, so any pytest session in an environment where dev-lab is installed loads it, and that
shim calls :func:`append_rows` at collection. When the session's rootdir
is a git toplevel it appends one item per row in :func:`rows`; a session rooted anywhere else (a
pytester tree, an unpacked sdist) has no tracked corpus and gets none. :data:`dev_lab.dev.rules.ALWAYS_ON`
is the registry's half: an adoption may neither list these rules nor declare them absent.

A DECLARED CHECKOUT ALSO GETS THE TREE CHECKS (:mod:`dev_lab.dev.famtests.treechecks`, user ruling D42,
2026-11-17): the famtests bodies whose every argument the checkout answers, each where its population exists.

ONE STREAMED SCAN FINDS THE CANDIDATES (:func:`dev_lab.dev.rules.tracked_texts`): not ``git grep -P``,
which a git built without PCRE (the HPC verification hosts) refuses, so the row never ran there. The
coordinator ruling of 2026-11-07 stands on cost: a pure-ASCII file is dropped by a C-speed byte test before
any decode, so only non-ASCII text meets the character class its language forbids
(:func:`dev_lab.dev.translations.forbidden_ranges`: CJK in English source, any other script in a translation); binaries
and :data:`dev_lab.dev.translations.EXEMPT_PREFIXES` are skipped. The orphan check runs on the tracked names, and only
hit files are re-read to name line and column. The floor: ``git ls-files`` lists at least one file.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
from lab_commons.hpc.pytest_item import IDS_ENV
from lab_commons.hpc.testcells import TestCell
from lab_commons.launch import run
from lab_commons.outcomes import Cell, Reason, Status

from dev_lab.dev import (
    corechange,
    deptable,
    envreads,
    frozen,
    nativefirst,
    nativewheels,
    ownerdag,
    passthrough,
    remretired,
)
from dev_lab.dev import translations as lang
from dev_lab.dev.family import declared_table, is_member
from dev_lab.dev.famtests import hiddenintake, modulealarm, treechecks
from dev_lab.dev.rules import ALWAYS_ON, tracked_files, tracked_texts

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = [
    'append_rows',
    'assert_required_collected',
    'candidates',
    'check_scripts',
    'required_ids',
    'resource_nodes',
    'rows',
    'run_checks',
]

_GIT_TIMEOUT_S: Final = 60
_GIT: Final = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return run([_GIT, *args], cwd=root, capture_output=True, check=False, timeout=_GIT_TIMEOUT_S)


def candidates(root: Path, translations: lang.Translations, corpus: frozenset[str]) -> tuple[str, ...]:
    """Tracked, text, non-exempt files under *root* holding a character their language forbids, sorted.

    Raises when git fails. English source is searched for CJK, a translation beside its source for every
    script but its own (:func:`dev_lab.dev.translations.forbidden_ranges`).
    """
    judged = partial(_not_exempt, lang.EXEMPT_PREFIXES)
    return tuple(
        name
        for name, text in tracked_texts(root, judged, ascii_too=False)
        if lang.find_cjk(text, lang.forbidden_ranges(lang.file_language(name, corpus, translations)))
    )


def _not_exempt(prefixes: tuple[str, ...], name: str) -> bool:
    return not lang.exempted(name, prefixes)


def _declared(root: Path) -> tuple[lang.Translations, tuple[str, ...]]:
    try:
        return lang.declared_translations(root)
    except lang.UnknownLanguage as exc:
        raise AssertionError(str(exc)) from exc


def check_scripts(root: Path) -> None:
    """Raise unless every tracked, non-exempt file under *root* keeps to its language and no translation is orphaned."""
    tracked = tracked_files(root)  # raises rather than answering empty
    translations, declared = _declared(root)
    corpus = frozenset(tracked)
    problems = list(lang.orphaned_translations(tracked, translations))
    if not tracked:
        problems.append('git ls-files listed no file, so a clean result would mean nothing')
    hits = candidates(root, translations, corpus)
    scan = lang.scan_files([root / name for name in hits], root=root, translations=translations, corpus=corpus)
    problems.extend(lang.ratchet(scan.occurrences, declared))
    if problems:
        raise AssertionError('\n  '.join(('SCRIPT-MATCHES-LANGUAGE:', *problems)))


#: Rule ID -> the check this plugin runs for it over the repo root.
_LAYOUT_RULE: Final = 'MODULE-SIZE-ALARM'
_CHECKS: Final[dict[str, Callable[[Path], None]]] = {
    'SCRIPT-MATCHES-LANGUAGE': check_scripts,
    remretired.RULE_ID: remretired.check,
    hiddenintake.RULE_ID: hiddenintake.check,
    _LAYOUT_RULE: modulealarm.check,
}


def rows() -> dict[str, Callable[[Path], None]]:
    """Rule ID -> check, for every ``always_on`` registry row (:data:`dev_lab.dev.rules.ALWAYS_ON`).

    Which rules are always on is the registry's data; this module owns only the checks. A row with no
    check here raises KeyError rather than being skipped.
    """
    return {rule: _CHECKS[rule] for rule in sorted(ALWAYS_ON)}


def _declared_checkout(root: Path) -> bool:
    """A family CHECKOUT: a manifest declaring membership AND a ``.git`` at the root.

    A declared tree with no ``.git`` (a test's temp project, an unpacked sdist) has no tracked corpus and is
    not judged; a declared checkout whose ``.git`` exists but cannot be read is refused loudly.
    """
    return is_member(root) and (root / '.git').exists()


def _declares_layout(root: Path) -> bool:
    """Opt-in: a ``[tool.dev_lab.layout]`` table, or a manifest too broken to say, enables the layout check."""
    try:
        data = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError:
        return False
    except ValueError:
        return True
    return declared_table(data, 'layout') is not None


def _builds_native(root: Path) -> bool:
    """A manifest whose build backend builds a native extension (:func:`dev_lab.dev.nativewheels.builds_native`)."""
    try:
        return nativewheels.builds_native((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError, ValueError:
        return False


def _applicable(root: Path, *, corpus: bool = True) -> dict[str, Callable[[Path], None]]:
    """Every check *root* opts into; ``corpus=False`` omits the tree checks, whose population is read from git."""
    checks = rows()
    if _declared_checkout(root):
        if _declares_layout(root):
            checks[_LAYOUT_RULE] = _CHECKS[_LAYOUT_RULE]
        if frozen.declared(root):
            checks[frozen.RULE_ID] = frozen.check
        if corechange.declared(root):
            checks[corechange.RULE_ID] = corechange.check
        if nativefirst.declared(root):
            checks[nativefirst.RULE_ID] = nativefirst.check
        if deptable.declared(root):
            checks[ownerdag.RULE_ID] = ownerdag.check
            checks[passthrough.RULE_ID] = passthrough.check
        if envreads.applies(root):  # family policy 2026-11-25: every checkout holding source, no opt-out
            checks[envreads.RULE_ID] = envreads.check
        if _builds_native(root):  # user-approved 2026-12-06 (D17/D19/D36): a native repo declares its wheels
            checks[nativewheels.RULE_ID] = nativewheels.check
        if corpus:
            checks.update(treechecks.applicable(root))
    return checks


def _identity(rule: str) -> str:
    return f'::family::{rule}'


def _catalog_ids(root: Path) -> tuple[str, ...]:
    return tuple(_identity(rule) for rule in _applicable(root)) if _declared_checkout(root) else ()


def required_ids(root: Path) -> tuple[str, ...]:
    """Exact required identities after fresh family Git-root proof; no claim for other inputs."""
    if not _declared_checkout(root):
        return ()
    if _toplevel(root) != root.resolve():
        refused = _git_refusal('the declared family root is not the readable git toplevel')
        raise refused
    return _catalog_ids(root)


def assert_required_collected(root: Path, ids: Sequence[str]) -> None:
    """Reject a family collection whose plugin did not actually supply every required item."""
    if missing := set(required_ids(root)) - set(ids):
        message = (
            f'required family checks missing from collection: {sorted(missing)}; '
            'enable the installed dev_lab_family pytest plugin (remove plugin-disable flags or '
            'PYTEST_DISABLE_PLUGIN_AUTOLOAD), then recollect before producing a complete part'
        )
        raise ValueError(message)


def resource_nodes(root: Path, ids: Sequence[str]) -> list[str]:
    """Identity projection, not qualification; collectors must separately prove their complete manifest."""
    required = set(_catalog_ids(root))
    return [node for node in ids if node not in required]


def run_checks(root: Path) -> dict[str, TestCell]:
    """Execute the same checks for non-pytest family producers, retaining their individual evidence."""
    if not _declared_checkout(root):
        return {}
    cells = {}
    for rule, check in _applicable(root).items():
        try:
            check(root)
        except (AssertionError, OSError, ValueError, RuntimeError) as exc:
            cells[_identity(rule)] = TestCell(Cell(Status.REJECTED, reason=Reason('assertion', str(exc))))
        else:
            cells[_identity(rule)] = TestCell(Cell(Status.OK))
    return cells


class FamilyItem(pytest.Item):
    """One always-on row, run against the session's repo root."""

    def __init__(self, *, name: str, parent: pytest.Session, check: Callable[[Path], None], root: Path) -> None:
        super().__init__(name=name, parent=parent, nodeid='::' + name)
        self._check = check
        self._root = root

    def runtest(self) -> None:
        self._check(self._root)

    def reportinfo(self) -> tuple[Path, None, str]:
        return self._root, None, f'family row {self.name}'


def _git_refusal(reason: str) -> ValueError:
    return ValueError(
        f'git identity of the declared family checkout cannot be established: {reason}; '
        'repair git checkout/access, then recollect before producing complete qualification'
    )


def _toplevel(root: Path) -> Path | None:
    try:
        out = _git(root, 'rev-parse', '--show-toplevel')
    except (OSError, subprocess.TimeoutExpired) as exc:
        if _declared_checkout(root):
            refused = _git_refusal(f'{type(exc).__name__}: {exc}')
            raise refused from exc
        return None
    if out.returncode != 0:
        if _declared_checkout(root):
            refused = _git_refusal(f'exit {out.returncode}: {out.stderr.decode("utf-8", "replace").strip()}')
            raise refused
        return None
    try:
        text = out.stdout.decode('utf-8').strip()
        top = Path(text).resolve() if text else None
    except (UnicodeError, OSError, ValueError) as exc:
        if _declared_checkout(root):
            refused = _git_refusal(str(exc))
            raise refused from exc
        return None
    if top is None and _declared_checkout(root):
        refused = _git_refusal('git returned an empty toplevel')
        raise refused
    return top


def _unreadable_root(_root: Path, *, reason: str) -> None:
    raise ValueError(reason)


def _asked() -> frozenset[str] | None:
    """The ids a cluster item was handed (:data:`~lab_commons.hpc.pytest_item.IDS_ENV`); ``None``: a whole session."""
    listed = os.environ.get(IDS_ENV)
    return frozenset(json.loads(Path(listed).read_text(encoding='utf-8'))) if listed else None


def append_rows(session: pytest.Session, config: pytest.Config, items: list[pytest.Item]) -> None:
    """Append one item per row when the session is rooted at a git toplevel.

    Called at collection by :mod:`dev_lab.pytest_family`, the ``pytest11`` entry point.
    A declared family with unreadable Git retains failed runtime items, never an empty guard set: each
    git-free opt-in fails naming the refusal, and the tree checks -- whose applicability is itself a git
    read -- are not consulted, so the broken git never escapes collection as an INTERNALERROR.

    A CLUSTER ITEM RUNS THE ROWS IT WAS HANDED, and no other. One run is a hundred items, and each ran every row over
    the whole tree after its own tests: 7,813 s of 19,788 s, for answers the fold drops, an id nobody asked for. A
    retry of one short test, planned at a minute, then never ended (measured 2026-12-25: 839 ids lost to it).
    """
    asked = _asked()
    if asked is not None and not any(node.startswith(_identity('')) for node in asked):
        return
    root = Path(config.rootpath).resolve()
    if _declared_checkout(root):
        try:
            required_ids(root)
        except ValueError as exc:
            checks = dict.fromkeys(_applicable(root, corpus=False), partial(_unreadable_root, reason=str(exc)))
        else:
            checks = _applicable(root)
    else:
        if _toplevel(root) != root:
            return
        checks = _applicable(root)
    items.extend(
        FamilyItem.from_parent(session, name=_identity(rule).removeprefix('::'), check=check, root=root)
        for rule, check in checks.items()
        if asked is None or _identity(rule) in asked
    )

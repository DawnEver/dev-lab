"""THE EXTRAS A LANE NEEDS ARE DERIVED, NEVER HAND-LISTED (user ruling, v1 #13 65208).

A worktree's environment installs only the extras its work exercises. The work is the lane's TOUCHED TESTS
(:func:`lane_tests`): every test the lane's change reaches against the integration branch -- the files changed
since their merge base, uncommitted and untracked included, read through the one reach relation
(:mod:`dev_lab.dev.changeselect`, :mod:`dev_lab.dev.footprint`), so a test of a touched owner module is in scope
by its imports. Their declared needs (:func:`extras_of_tests`) -- ``@needs("extra:X")`` and each resource marker
``[tool.dev_lab.dep] needs`` maps to an extra (D43) -- are the extras the sync installs. A lane touching no learn
test resolves no ``learn``; a test the derivation missed still fails by name with its ``--with`` door
(:func:`dev_lab.dev.needs.judge`). A task's declared needs only ADD (:func:`dev_lab.dev.depneeds.requested`).
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path
from typing import Final, cast

import lab_commons.launch as _door

from dev_lab.dev.changeselect import changed_paths, select
from dev_lab.dev.checkoutfollow import integration
from dev_lab.dev.footprint import Footprints

__all__ = ['derived', 'extras_of_tests', 'lane_tests']

_NEEDS_CALL: Final = re.compile(r'\bneeds\(([^)]*)\)')
_QUOTED: Final = re.compile(r'[\'"]([^\'"]+)[\'"]')
_MARK: Final = re.compile(r'\bmark\.([A-Za-z_]\w*)')


def _declared(root: Path) -> tuple[frozenset[str], dict[str, str]]:
    """*root*'s optional extras and its ``[tool.dev_lab.dep] needs`` (need -> extra)."""
    path = root / 'pyproject.toml'
    manifest = tomllib.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    project = cast('dict[str, object]', manifest.get('project') or {})
    optional = project.get('optional-dependencies')
    extras = (
        frozenset(str(n) for n in cast('dict[str, object]', optional)) if isinstance(optional, dict) else frozenset()
    )
    dep = cast('dict[str, object]', cast('dict[str, object]', manifest.get('tool') or {}).get('dev_lab') or {})
    needs = cast('dict[str, object]', dep.get('dep') or {}).get('needs')
    mapped = {str(k): str(v) for k, v in cast('dict[str, object]', needs).items()} if isinstance(needs, dict) else {}
    return extras, mapped


def extras_of_tests(root: Path, tests: tuple[str, ...]) -> tuple[str, ...]:
    """The extras the test files *tests* (repo-relative) declare they need, sorted."""
    extras, mapped = _declared(root)
    found: set[str] = set()
    for test in tests:
        path = root / test
        text = path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''
        for call in _NEEDS_CALL.findall(text):
            found |= {name.split(':', 1)[1] for name in _QUOTED.findall(call) if name.startswith('extra:')}
        found |= {mapped[mark] for mark in _MARK.findall(text) if mark in mapped}
    return tuple(sorted(found & extras))


def _git(root: Path, *args: str) -> str | None:
    done = _door.run(['git', '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def lane_tests(root: Path, base: str) -> tuple[str, ...]:
    """The test files *root*'s change since its merge base with *base* reaches (uncommitted and untracked too)."""
    fork = _git(root, 'merge-base', 'HEAD', base)
    if fork is None:
        return ()
    changed = sorted({*changed_paths(root, fork), *changed_paths(root, '')})
    return select(Footprints.working(root), changed) if changed else ()


def derived(root: Path) -> tuple[str, ...]:
    """The extras *root*'s lane needs: those its touched tests declare; none when no integration branch is known."""
    try:
        branch = integration(root)
    except subprocess.SubprocessError:  # a checkout with no fetched origin declares no integration to diff against
        return ()
    return extras_of_tests(root, lane_tests(root, f'origin/{branch}')) if branch else ()

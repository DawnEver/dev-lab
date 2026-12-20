"""WHAT BREAK-GLASS STILL MEETS (user rulings D172, D174): a security finding, and a dependency file's receipt.

D172 ("break glass may optionally go past everything, only security issues block", user, translated): a
break-glass wave waives every landing gate but a security finding (:func:`dev_lab.dev.forgelanding.landing_walls`,
the judge's :data:`~dev_lab.dev.judgefindings.JUDGE_SECURITY`).
D174 ("B") keeps ONE more: the frozen-file receipt of a DEPENDENCY-BEARING file (:data:`DEPENDENCY_FILES`) -- what
the family installs and locks is the user's to consent to even in an emergency. Every other frozen file (the layout,
schema rows, the verb table, ...) is waived with the rest.

The frozen receipts act at promotion (user ruling D82), so this is asked there: ``integrate promote <sha>
--breakglass`` finds the dependency-bearing files the span CHANGES by their paths (:func:`dependency_paths`, never by
reading problem text -- first review of #2116), and when one changed while the span's frozen receipts do not all
stand (:func:`dev_lab.dev._frozen_forum.unreceipted`), it refuses naming those paths. Failing closed: an
unreceipted problem anywhere in a span that changes a dependency file holds it.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ['DEPENDENCY_FILES', 'dependency_paths']

#: The dependency-bearing files (D174): what declares, resolves or locks the packages a repo installs.
DEPENDENCY_FILES: Final = frozenset({'dependencies.toml', 'pyproject.toml', 'uv.lock', 'Cargo.toml', 'Cargo.lock'})


def dependency_paths(changed: Iterable[str]) -> list[str]:
    """The *changed* repo paths (any directory) whose file is dependency-bearing: what break-glass still meets."""
    return sorted(path for path in changed if PurePosixPath(path).name in DEPENDENCY_FILES)


# ORIGINAL: D172/D174, what a break-glass wave still meets
__provenance__ = ('original',)

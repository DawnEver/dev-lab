"""WHAT BREAK-GLASS STILL MEETS (user rulings D172, D174): a security finding, and a dependency file's receipt.

D172 ("break glass may optionally go past everything, only security issues block", user, translated): a
break-glass wave waives every landing gate but a security finding (:func:`dev_lab.dev.forgelanding.landing_walls`,
the judge's :data:`~dev_lab.dev.judgefindings.JUDGE_SECURITY`).
D174 ("B") keeps ONE more: the frozen-file receipt of a DEPENDENCY-BEARING file (:data:`DEPENDENCY_FILES`) -- what
the family installs and locks is the user's to consent to even in an emergency. Every other frozen file (the layout,
schema rows, the verb table, ...) is waived with the rest.

The frozen receipts act at promotion (user ruling D82), so this is asked there: ``integrate promote <sha>
--breakglass`` keeps, of :func:`dev_lab.dev._frozen_forum.unreceipted`'s problems over the span, those naming a
dependency-bearing file (:func:`dependency_problems`), and refuses on any.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ['DEPENDENCY_FILES', 'dependency_problems']

#: The dependency-bearing files (D174): what declares, resolves or locks the packages a repo installs.
DEPENDENCY_FILES: Final = frozenset({'dependencies.toml', 'pyproject.toml', 'uv.lock', 'Cargo.toml', 'Cargo.lock'})

_NAMED: Final = re.compile(
    r'(?:^|[\s/`\'"(\[])(' + '|'.join(re.escape(one) for one in sorted(DEPENDENCY_FILES)) + r')(?=$|[\s`\'":,)\]])'
)


def dependency_problems(problems: Iterable[str]) -> list[str]:
    """The frozen-receipt *problems* naming a dependency-bearing file (any directory): what break-glass still meets."""
    return [one for one in problems if _NAMED.search(one)]


# ORIGINAL: D172/D174, what a break-glass wave still meets
__provenance__ = ('original',)

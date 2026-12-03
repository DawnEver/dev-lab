"""INJECTED-TEXT-IS-PROGRESSIVE: what the family injects into an agent is short and points at the rest.

The BUDGETS are declared data, one row per injected surface, and this module is their one source. A
budget is the rendered text's TOTAL LINES and MAX CHARACTERS PER LINE (user ruling 2026-10-22: the
goal is to stop the per-turn injected text exploding). A surface may declare more than
:data:`DEFAULT_BUDGET` when its content needs it, but only WITH A REASON in the declaration, so the
budget is never a reason to delete needed content and never a silent waiver.
A refusal is three lines -- what was refused and why, the door, a ``details:`` pointer -- and the
history behind it lives in ``docs-src/dev/refusals.md``, one hop away. Reasoning:
``docs-src/dev/refusals.md#the-shape-of-a-refusal``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    'BUDGETS',
    'DEFAULT_BUDGET',
    'DETAILS_PREFIX',
    'REFUSALS_DOC',
    'REFUSALS_REPO',
    'ROW_SURFACES',
    'Budget',
    'InjectedTextOverBudget',
    'anchors',
    'details_for',
    'pointer',
    'problems',
    'unreasoned_relaxations',
    'unresolved_pointers',
]


@dataclass(frozen=True, slots=True)
class Budget:
    """The most an injected text may carry: total lines, characters per line, a required pointer, and why."""

    max_lines: int
    max_line_chars: int
    needs_details: bool = False
    reason: str = ''


#: What any injected surface may carry without saying why.
DEFAULT_BUDGET: Final = Budget(max_lines=3, max_line_chars=320)

#: One row per injected surface, measured on the text as it is injected. ``refusal`` is a deny reason
#: as rendered; ``cross-repo-refusal`` adds the engine's header line; the ``rule-``/``deny-`` rows are
#: the row fields every turn or every refusal carries. A row-field budget above its longest row is
#: slack and is lowered in the edit that freed it.
BUDGETS: Final[dict[str, Budget]] = {
    'refusal': Budget(
        max_lines=4,
        max_line_chars=320,
        needs_details=True,
        reason="a bypassable row adds one line naming the user's TOTP bypass door (user ruling 2026-12-03)",
    ),
    'cross-repo-refusal': Budget(
        max_lines=5,
        max_line_chars=320,
        reason='the engine adds one header line naming the targeted repo; a bypassable row its TOTP bypass door',
    ),
    'rule-statement': Budget(
        max_lines=1,
        max_line_chars=717,
        reason='a statement is the whole universal rule, cited by ID everywhere else; cutting it loses the rule',
    ),
    'deny-hazard': Budget(max_lines=1, max_line_chars=132),
    'deny-remedy': Budget(
        max_lines=1,
        max_line_chars=285,
        reason='a refusal names, per need, the exact unified door command with its flags (user ruling 2026-11-10); '
        'MAIN-ONLY-DOOR measured 285 (2026-11-27); RECURSIVE-DELETE names five doors and never-a-worktree/ask-the-user '
        'in 269, venvprune and the egg-info permission in its doc -- cut below that, a door loses its flag',
    ),
}

#: The row field each row surface measures.
ROW_SURFACES: Final[dict[str, str]] = {
    'statement': 'rule-statement',
    'hazard': 'deny-hazard',
    'remedy': 'deny-remedy',
}

#: The page that holds every universal refusal's full text, relative to the root of :data:`REFUSALS_REPO`.
REFUSALS_DOC: Final = 'docs-src/dev/refusals.md'
#: The repo whose checkout holds :data:`REFUSALS_DOC` -- this one (lab-commons deleted its copy on 2026-10-23).
REFUSALS_REPO: Final = 'dev-lab'
DETAILS_PREFIX: Final = 'details: '
_POINTER: Final = re.compile(
    rf'^details: (?P<path>[\w./-]+\.md)#(?P<anchor>[a-z0-9-]+)(?: \({re.escape(REFUSALS_REPO)}\))?$'
)


class InjectedTextOverBudget(AssertionError):
    """An injected text is longer than its declared budget, or its details pointer is missing."""


def details_for(rule_id: str) -> str:
    """The ``details:`` line for a universal deny row: its section in :data:`REFUSALS_DOC`."""
    return f'{DETAILS_PREFIX}{REFUSALS_DOC}#{rule_id.lower()} ({REFUSALS_REPO})'


def pointer(text: str) -> tuple[str, str] | None:
    """The ``(path, anchor)`` the last line of *text* points at, or ``None`` when it points nowhere."""
    found = _POINTER.match(text.rstrip('\n').rsplit('\n', 1)[-1])
    return (found['path'], found['anchor']) if found else None


def problems(text: str, surface: str) -> list[str]:
    """Every way *text* breaks the budget declared for *surface*; empty when it fits."""
    budget = BUDGETS[surface]
    lines = text.rstrip('\n').split('\n')
    found: list[str] = []
    if len(lines) > budget.max_lines:
        found.append(f'{len(lines)} lines > {budget.max_lines}')
    found.extend(
        f'line {n} is {len(line)} chars > {budget.max_line_chars}'
        for n, line in enumerate(lines, 1)
        if len(line) > budget.max_line_chars
    )
    if budget.needs_details and pointer(text) is None:
        found.append(f'no closing "{DETAILS_PREFIX}<page>.md#<anchor>" line')
    return found


def unreasoned_relaxations(budgets: dict[str, Budget]) -> list[str]:
    """The surfaces of *budgets* above :data:`DEFAULT_BUDGET` on either limit with no stated reason."""
    return sorted(
        surface
        for surface, budget in budgets.items()
        if not budget.reason.strip()
        and (budget.max_lines > DEFAULT_BUDGET.max_lines or budget.max_line_chars > DEFAULT_BUDGET.max_line_chars)
    )


def anchors(markdown: str) -> set[str]:
    """The heading anchors of *markdown*, slugged as the docs site and the forge both slug them."""
    slugs: set[str] = set()
    for line in markdown.splitlines():
        heading = re.match(r'^#{1,6}\s+(.*?)\s*$', line)
        if heading:
            slug = re.sub(r'[^\w\- ]', '', heading[1].lower()).replace(' ', '-')
            slugs.add(slug)
    return slugs


def _resolves(target: tuple[str, str] | None, root: Path) -> bool:
    """Whether *target*'s page is a file under *root* holding its anchor."""
    if target is None:
        return False
    page = root / target[0]
    return page.is_file() and target[1] in anchors(page.read_text(encoding='utf-8'))


def unresolved_pointers(texts: dict[str, str], root: Path) -> list[str]:
    """The keys of *texts* whose ``details:`` pointer names no file or no anchor under *root*."""
    bad: list[str] = []
    for key, text in texts.items():
        if not _resolves(pointer(text), root):
            bad.append(key)
    return bad

"""RETIRED-NAMES-REGISTERED (D625), as the bodies every consumer runs over its own tree and its own registry.

A consumer names its facts -- the files it scans (``src`` and ``data`` at least) and the exemptions, which are
only its registry and the registry's tests -- and calls::

    from dev_lab.dev import retired
    from dev_lab.dev.famtests.retirednames import assert_no_retired_spelling, assert_rows_sound

    REGISTRY = retired.load(ROOT)

    def test_no_retired_spelling_in_the_tree() -> None:
        assert_no_retired_spelling(REGISTRY, files, exempt=(ROOT / 'retired.toml', Path(__file__)))

    @pytest.mark.parametrize('row', REGISTRY.rows, ids=lambda row: f'{row.kind}:{row.spelled}')
    def test_every_row_is_sound(row) -> None:
        assert_rows_sound(row, corpus_text)

A spelling is matched as a word: a retired ``old`` is not found inside a longer successor ``older``.
"""

from __future__ import annotations

import re
from functools import cache
from typing import TYPE_CHECKING

from dev_lab.dev.retired import row_defects

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from dev_lab.dev.retired import Registry, Row

__all__ = ['RetiredSpelling', 'assert_no_retired_spelling', 'assert_rows_sound', 'hits', 'pattern']


class RetiredSpelling(AssertionError):
    """A retired spelling in the live tree, or a registry row that breaks the schema."""


@cache
def pattern(spelling: str) -> re.Pattern[str]:
    """The retired word, not a longer word it begins, in any case."""
    return re.compile(rf'(?<![\w-]){re.escape(spelling)}(?![a-z])', re.IGNORECASE)


def hits(registry: Registry, text: str) -> list[Row]:
    """Every row whose spelled form *text* says."""
    return [row for row in registry.rows if pattern(row.spelled).search(text)]


def assert_no_retired_spelling(registry: Registry, files: Iterable[Path], *, exempt: Iterable[Path]) -> None:
    """Raise :class:`RetiredSpelling` naming every file of *files* (outside *exempt*) that says a retired name."""
    skip = {path.resolve() for path in exempt}
    found = sorted(
        f'{path}: {row.refusal}'
        for path in files
        if path.resolve() not in skip
        for row in hits(registry, path.read_text(encoding='utf-8', errors='replace'))
    )
    if found:
        raise RetiredSpelling('retired spellings in the live tree (say the successor):\n' + '\n'.join(found))


def assert_rows_sound(row: Row, live_text: str) -> None:
    """Raise :class:`RetiredSpelling` when *row* breaks the schema or its renamed successor is said nowhere live."""
    defects = row_defects(row)
    if row.cls == 'renamed' and row.new and not pattern(row.new).search(live_text):
        defects.append(f'its successor {row.new!r} is said nowhere in the live tree')
    if defects:
        msg = f'{row.origin} {row.kind} {row.spelled!r}: {"; ".join(defects)}'
        raise RetiredSpelling(msg)


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)

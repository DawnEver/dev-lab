"""The family mechanism docs: every row has a page, every page has a row, and the pointer is generated.

DECLARATION-LIES and FLOOR-ON-EVERY-SCAN, over a table of contents. A pointer table that a consuming
repo hand-copies is the fork this migration removed, so the table is GENERATED from the rows -- and a
generated table is only as honest as the rows, which is what the two-sided check below is for.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev.devdocs import (
    CANONICAL_TREE,
    INDEX,
    PAGES,
    Page,
    docs_dir,
    missing_pages,
    pinned_base,
    pointer_table,
    render,
    slugs,
)

ROOT = Path(__file__).resolve().parents[1]

#: The floor: a table of contents with one row proves nothing about a migration. MEASURED 2026-09-16,
#: the day the pages landed: 12 rows. Set below it, because a floor refuses an UNREAD registry rather
#: than pinning a count that reds on every page added.
PAGE_FLOOR = 8


def test_the_registry_is_not_vacuous() -> None:
    """A scan over an empty table is green for the wrong reason."""
    assert len(PAGES) >= PAGE_FLOOR, f'{len(PAGES)} family pages, below the {PAGE_FLOOR} floor'
    assert len(set(slugs())) == len(PAGES), 'a slug is declared twice'


def test_every_row_has_a_page_and_every_page_has_a_row() -> None:
    """THE CHECK, both sides. A row naming nothing, or a page nobody points at, reds here."""
    assert docs_dir(ROOT).is_dir(), f'{CANONICAL_TREE} does not exist in this checkout'
    problems = missing_pages(ROOT)
    assert problems == (), 'the family docs registry and its tree disagree:\n  ' + '\n  '.join(problems)


def test_a_planted_tree_reds_on_both_sides(tmp_path: Path) -> None:
    """THE PLANTED CONTROL, through the REAL function, on each side separately."""
    tree = docs_dir(tmp_path)
    tree.mkdir(parents=True)
    for slug in slugs():
        (tree / f'{slug}.md').write_text('- a page\n', encoding='utf-8')
    assert missing_pages(tmp_path) == ()

    (tree / f'{slugs()[0]}.md').unlink()
    (tree / 'an-undeclared-page.md').write_text('- a page\n', encoding='utf-8')
    problems = missing_pages(tmp_path)
    assert any(slugs()[0] in p and 'no file' in p for p in problems), problems
    assert any('an-undeclared-page' in p and 'no row' in p for p in problems), problems


def test_an_index_page_is_not_mistaken_for_a_missing_row(tmp_path: Path) -> None:
    """The directory's own index is navigation, not a mechanism page, and must not red the scan."""
    tree = docs_dir(tmp_path)
    tree.mkdir(parents=True)
    for slug in slugs():
        (tree / f'{slug}.md').write_text('- a page\n', encoding='utf-8')
    (tree / 'index.md').write_text('- navigation\n', encoding='utf-8')
    assert missing_pages(tmp_path) == ()


def test_the_pointer_table_is_generated_from_the_rows() -> None:
    """The consumer side is rendered, never hand-copied -- and the base is the caller's alone."""
    table = pointer_table('../../lab-commons/docs-src/dev')
    assert table.splitlines()[:2] == ['| page | what it covers |', '|---|---|']
    assert len(table.splitlines()) == len(PAGES) + 2
    for page in PAGES:
        assert f'[{page.title}](../../lab-commons/docs-src/dev/{page.slug}.md)' in table
    assert pointer_table('https://example.invalid/dev/', (Page('s', 'T', 'what'),)).endswith(
        '| [T](https://example.invalid/dev/s.md) | what |'
    )


def test_a_relock_renders_the_table_at_the_pinned_commit_and_nothing_else(tmp_path: Path) -> None:
    """2026-12-25: two repos' tables held an old commit, and every link carried the lock's ``?branch=``."""
    sha = 'c' * 40
    lock = (
        f'[[package]]\nname = "dev-lab"\nsource = {{ git = "https://github.com/o/dev-lab.git?branch=a%2Fb#{sha}" }}\n'
    )
    (tmp_path / 'uv.lock').write_text(lock, encoding='utf-8')
    assert pinned_base(lock) == f'https://github.com/o/dev-lab/blob/{sha}/{CANONICAL_TREE}'
    index = tmp_path / INDEX
    assert render(tmp_path).endswith('holds no pointer table')
    index.parent.mkdir(parents=True)
    index.write_text(
        '# Mine\n\n| page | what it covers |\n|---|---|\n| [Old](x) | y |\n\nafter | a | bar\n', encoding='utf-8'
    )
    assert render(tmp_path).endswith('rendered')
    assert index.read_text(encoding='utf-8') == f'# Mine\n\n{pointer_table(pinned_base(lock))}\n\nafter | a | bar\n'
    assert render(tmp_path).endswith('current')


def test_the_repo_that_holds_the_pages_renders_its_own_table_from_its_own_lock(tmp_path: Path) -> None:
    """2026-12-25 to 30: its lock pins no commit of itself, and 114 relocks in a row failed on that."""
    lock = '[[package]]\nname = "dev-lab"\nsource = { editable = "." }\n'
    assert pinned_base(lock) == '.'
    index = tmp_path / INDEX
    index.parent.mkdir(parents=True)
    (tmp_path / 'uv.lock').write_text(lock, encoding='utf-8')
    index.write_text(f'# Dev\n\n{pointer_table(".")}\n', encoding='utf-8')
    assert render(tmp_path).endswith('current')
    with pytest.raises(ValueError, match='pins no git commit'):
        pinned_base('[[package]]\nname = "dev-lab"\nsource = { registry = "https://example.invalid" }\n')

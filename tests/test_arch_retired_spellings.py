"""RETIRED-NAMES-REGISTERED (D625): dev-lab's tree says no retired name, and every registry row is sound.

THE REGISTRY IS ``src/dev_lab/dev/retired.toml`` (the family base; reader :mod:`dev_lab.dev.retired`), and it and
its tests are the only places a retired spelling may appear. Dated memory (``.claude/memory/``) is history, never
rewritten, so it is outside the scan; source, tests, the developer docs and the always-loaded rules are in it,
because a retired spelling survives longest in PROSE.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Final

import pytest
from _arch_corpus import assert_floor, docs_pages, module_names, rules_pages, source_modules, suite_modules

from dev_lab.dev import branchprune, pushwatch, retired, sessionprs
from dev_lab.dev.famtests.retirednames import RetiredSpelling, assert_no_retired_spelling, assert_rows_sound

PROSE_FLOOR: Final = 100
REGISTRY: Final = retired.family()
_BASE: Final = Path(retired.__file__).with_name(retired.BASE_FILE)
#: The registry and its tests -- its own, and each boundary's test proving that boundary refuses a retired spelling
#: with the registry's message: the only declared exemptions.
_REFUSAL_TESTS: Final = (
    'test_dev_retired.py',
    'test_dev_deptable.py',
    'test_dev_devhost.py',
    'test_dev_forge_retired_table.py',
    'test_dev_host_identity.py',
    'test_dev_rustdeps.py',
    'test_dev_workstation.py',
    'test_famtests_reviewcommand.py',
    'test_hpc_retired.py',
)
EXEMPT: Final = (_BASE, Path(__file__), *(Path(__file__).with_name(name) for name in _REFUSAL_TESTS))


def _corpus() -> tuple[Path, ...]:
    return (*source_modules(), *suite_modules(), *docs_pages(), *rules_pages())


@pytest.fixture(scope='module')
def live_text() -> str:
    skip = {path.resolve() for path in EXEMPT}
    return '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in _corpus() if p.resolve() not in skip)


def test_no_live_file_spells_a_retired_name() -> None:
    corpus = _corpus()
    assert_floor(len(corpus), PROSE_FLOOR, 'retired-spelling')
    assert_no_retired_spelling(REGISTRY, corpus, exempt=EXEMPT)


def test_a_planted_retired_spelling_is_refused_and_an_exempt_one_passes(tmp_path: Path) -> None:
    """PLANTED CONTROL: the real guard convicts a file saying a registry row's spelling; exempting it clears it."""
    row = REGISTRY.rows[0]
    planted = tmp_path / 'planted.py'
    planted.write_text(f'# still says {row.spelled} here\n', encoding='utf-8')
    with pytest.raises(RetiredSpelling, match=re.escape(str(planted))):
        assert_no_retired_spelling(REGISTRY, (planted,), exempt=())
    assert_no_retired_spelling(REGISTRY, (planted,), exempt=(planted,))


@pytest.mark.parametrize('row', REGISTRY.rows, ids=lambda row: f'{row.kind}:{row.scope}:{row.old}')
def test_every_row_is_classified_and_its_successor_lives(row: retired.Row, live_text: str) -> None:
    """One table-driven test over every row and kind: classified, ruled when it drops, successor said live."""
    assert_rows_sound(row, live_text)


def test_every_kind_is_represented() -> None:
    assert {row.kind for row in REGISTRY.rows} >= {'field', 'verb', 'option', 'public-name'}


def test_the_retired_push_entry_points_are_absent() -> None:
    """dev-lab #640 unwired them; deleted, no shim. PLANTED CONTROL: the live neighbors of each stay."""
    assert importlib.util.find_spec('dev_lab.dev.pushstop') is None
    assert importlib.util.find_spec('dev_lab.dev.pushwatch') is not None
    assert 'said_after' not in module_names(sessionprs)
    assert 'record_pushed' in module_names(sessionprs)
    assert {'arm_line', 'record_deadline', 'pushed_by', 'pushed_at'}.isdisjoint(module_names(pushwatch))
    assert 'post_push' not in module_names(branchprune)
    with pytest.raises(SystemExit) as refused:
        branchprune.main(['post-push'])
    assert refused.value.code == 2, 'argparse refuses the retired verb by name'

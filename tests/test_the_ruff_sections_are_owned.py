r"""THE RUFF SECTION BASE IS DRIVEN OVER THE LIVE TREES, and until this module it was driven over nothing.

WHAT WAS WRONG, MEASURED 2026-09-18. `dev_lab.dev.famconfig` published `RUFF_SECTIONS`,
`section_base` and `section_problems` with 21 green tests, and every one of them drove a PLANTED
file. Scanning ``tests/`` and ``src/`` for those three names returned the module that defines them
and the kit's re-export -- nothing else. So the base could not have refused anything in any of the
four repos it is a claim about, and this family's own rule says what that is: "a ratchet has two
sides -- a capability that disappears, or a waiver nothing uses, is as wrong as its opposite".

WHAT THIS MODULE IS AND IS NOT. It is the CONSUMER of that base: the declarations live in
`_famconfig_section_delta.py` as data, and every arm below reads a real ``pyproject.toml`` or
``ruff.toml`` off disk through the kit's own `inspect_section`. It re-implements nothing -- a second
reader that agreed with the first by construction would be the vacuous green this package refuses
everywhere else.

WHY IT IS A SEPARATE MODULE FROM `test_the_config_census_is_measured.py`, which measures the same
four files. The census asks WHAT IS TRUE of the family today and records numbers; this asks whether
each repo's table is what the live base and that repo's DECLARATION produce, and its remedy is an
edit to a declaration rather than a re-measurement. The two answer different questions about one
artifact, which is the same reason the Makefile contract and the pre-commit rendering are two files.

HERMETIC: IT JUDGES ONLY THE TREE IT RUNS IN (2026-12-09). Reading the sibling checkouts made a
consumer's own edit (consumer-a's ``ruff.toml`` dropping ``cache-dir``) red THIS repo's suite, where
no edit can fix it; each consumer's file is judged by the same kit reader in that consumer's suite.
The declarations for all four repos are still judged here, on the declaration alone. The ``ruff.toml``
spelling -- the file where the tables lose the ``tool.ruff`` prefix and the root table IS the file --
is driven by a planted ``ruff.toml`` carrying this tree's own tables, through the same resolver.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import pytest
from _config_census import reachable_repos
from _config_census_rows import REPO_PATHS, REPOS
from _famconfig_section_delta import RUFF_LINT, SECTION_DELTAS

from dev_lab.dev._famconfig_ruff_rows import RUFF_SELECT, RUFF_SELECT_FLOOR
from dev_lab.dev.famconfig import (
    OWNED,
    RUFF_SECTIONS,
    SECTION_KEY_FLOOR,
    ForkedSectionDelta,
    SectionDelta,
    inspect_section,
    locate_section,
    ruff_config_path,
    section_base,
    section_problems,
)

#: The SET key the floors below are stated over, spelled once. It is a NAME rather than a literal at
#: every use site because ruff's own `S608` reads the word inside an f-string as SQL, and a
#: suppression for a message about a linter's selector list is noise that a constant removes outright.
SELECT: Final = 'select'

#: The one repo this suite runs in, and so the one whose files it judges (the others judge their own).
OWN: Final = 'lab-commons'

#: Every owned table, in the spelling a reader writes it in. Read off the live registry rather than
#: restated, so a row added there arrives here and cannot be judged by a list that stayed behind.
ARTIFACTS = tuple(sorted(RUFF_SECTIONS))

#: The scan's floor, stated as the PRODUCT rather than as an integer: a run that lost a repo and a
#: run that lost a table are different failures, and a bare count cannot tell them apart.
CELL_FLOOR = len(REPOS) * len(ARTIFACTS)

#: The one selector the DROP controls bend. It is a whole group every repo takes and no repo waives,
#: so removing it is a real capability loss rather than a code that was already dead.
BENT_SELECTOR = 'FURB'

#: The code the ADD control plants. It is in the family select, in NO repo's ignore list, and is
#: therefore a waiver that would really be new -- planting one a repo already waives would make the
#: control green against a file nothing changed in.
PLANTED_WAIVER = 'PLR0911'


def kit_tables(root: Path) -> dict[str, dict[str, object]]:
    """The kit's LIVE ruff tables, read through the same resolver the property arm uses.

    Read rather than fixtured, so a control cannot go on asserting against a config this repo stopped
    having. The controls below bend THIS, which is why the unedited round trip has to be OWNED first.
    """
    document = tomllib.loads(ruff_config_path(root).read_text(encoding='utf-8'))
    found = {artifact: locate_section(document, base) or {} for artifact, base in RUFF_SECTIONS.items()}
    return {
        artifact: {key: table[key] for key in RUFF_SECTIONS[artifact].owned_keys if key in table}
        for artifact, table in found.items()
    }


def plant(path: Path, tables: Mapping[str, Mapping[str, object]]) -> Path:
    """*tables* written out as a ``pyproject.toml`` at *path*, owned keys only.

    IT EMITS RATHER THAN EDITS BYTES, and that is deliberate after the first cut of these controls
    did the opposite. Surgery on the live file's text is a control that depends on how somebody
    wrapped a selector list -- the kit packs ten codes per line with a trailing comment, so a
    line-shaped replacement silently matched nothing and the "bent" file was the clean one. An
    emitter cannot fail that way, and the floor each control asserts first -- the UNEDITED emission
    is OWNED -- is what proves the emission is faithful for every key the base owns.

    TABLES GO OUT PARENT FIRST, which is the second thing that bit: sorting the artifact SPELLINGS
    puts ``[tool.ruff.lint]`` before ``[tool.ruff]`` (a dot sorts under a bracket), and TOML refuses a
    parent re-opened after its child. The order is taken from the base's dotted path length, so it is
    a property of the table rather than of how a reader writes its name.
    """
    ordered = sorted(tables, key=lambda artifact: (len(RUFF_SECTIONS[artifact].table), artifact))
    lines: list[str] = []
    for artifact in ordered:
        lines.append(artifact)
        lines += [f'{key} = {json.dumps(value)}' for key, value in sorted(tables[artifact].items())]
        lines.append('')
    path.write_text('\n'.join(lines), encoding='utf-8')
    return path


# --------------------------------------------------------------- the declarations, before any file


def test_every_repo_and_table_has_a_declaration_and_none_invents_one() -> None:
    """COMPLETENESS, BOTH SIDES. A missing delta leaves a table unjudged; an extra one names nothing."""
    expected = {f'{repo}::{artifact}' for repo in REPOS for artifact in ARTIFACTS}
    live = {f'{repo}::{artifact}' for repo, table in SECTION_DELTAS.items() for artifact in table}
    assert len(expected) == CELL_FLOOR, f'{len(expected)} cells against {len(REPOS)} repos x {len(ARTIFACTS)} tables'
    assert live == expected, (
        f'undeclared: {sorted(expected - live)}; invented: {sorted(live - expected)}. A table with no '
        f'declaration is not judged, and a declaration for a table the base does not own judges nothing.'
    )


def test_no_declared_delta_is_a_fork_of_the_base_it_declares_against() -> None:
    """Driven on the DECLARATION alone, so a malformed delta is a different answer from a diverged file.

    `section_problems` binds the base's key floor itself, so an empty base cannot make this pass.
    """
    for repo, table in sorted(SECTION_DELTAS.items()):
        for artifact, delta in sorted(table.items()):
            base = section_base(artifact)
            assert len(base.owned_keys) >= SECTION_KEY_FLOOR, f'{artifact} owns no key; every arm below just went thin'
            assert delta.repo == repo, f'{repo}::{artifact} declares itself as {delta.repo!r}'
            assert section_problems(base, delta) == (), section_problems(base, delta)


def test_every_ceiling_is_its_measurement_and_no_delta_carries_headroom() -> None:
    """THE RATCHET'S OTHER SIDE. Headroom nobody chose is how a waiver list stops being a delta."""
    measured = {'lab-commons': 0, 'consumer-b': 53, 'consumer-c': 52, 'consumer-a': 56}
    for repo, table in sorted(SECTION_DELTAS.items()):
        for artifact, delta in sorted(table.items()):
            added = sum(len(entries) for entries in delta.added.values())
            assert added == delta.ceiling, (
                f'{repo}::{artifact} adds {added} entries against a ceiling of {delta.ceiling}. The '
                f'ceiling was set AT the measurement, so an entry added here raises it in the same '
                f'edit and says what it is for, and an entry removed lowers it.'
            )
        assert table[RUFF_LINT].ceiling == measured[repo], (
            f"{repo}'s ignore delta was measured at {measured[repo]} on 2026-09-18 and now declares "
            f'{table[RUFF_LINT].ceiling} -- re-measure against the live config before moving the number'
        )


# ------------------------------------------------------------------------------ the live measurement


def _own_root() -> Path:
    root = reachable_repos(REPO_PATHS).get(OWN)
    assert root is not None, 'the reader could not find the tree it is running in'
    return root


def test_this_tree_owns_every_table_the_base_declares() -> None:
    """THE PROPERTY. This tree's real file, through the kit's own reader, against the live base and delta."""
    config = ruff_config_path(_own_root())
    verdicts: dict[str, str] = {}
    for artifact in ARTIFACTS:
        report = inspect_section(config, section_base(artifact), SECTION_DELTAS[OWN][artifact])
        verdicts[artifact] = report.status
        assert report.ok, f'{OWN}::{artifact} in {config.name} is {report.status}: {report.detail} {report.offending}'
    assert len(verdicts) == len(ARTIFACTS), f'{len(verdicts)} of {len(ARTIFACTS)} tables judged'
    assert set(verdicts.values()) == {OWNED}, sorted(verdicts.items())


def test_the_two_config_spellings_are_both_exercised(tmp_path: Path) -> None:
    """THE `prefix` RULE'S FLOOR: this tree's ``pyproject.toml`` and a planted ``ruff.toml``, one base.

    The planted file holds this tree's own tables with the ``tool.ruff`` prefix dropped, so the
    dedicated-file branch of `locate_section` reads real values and must still find every table OWNED.
    """
    root = _own_root()
    assert ruff_config_path(root).name == 'pyproject.toml'
    tables = kit_tables(root)
    lines: list[str] = []
    for artifact in sorted(tables, key=lambda name: (len(RUFF_SECTIONS[name].table), name)):
        if rest := RUFF_SECTIONS[artifact].table[2:]:
            lines.append(f'[{".".join(rest)}]')
        lines += [f'{key} = {json.dumps(value)}' for key, value in sorted(tables[artifact].items())]
        lines.append('')
    (tmp_path / 'ruff.toml').write_text('\n'.join(lines), encoding='utf-8')
    config = ruff_config_path(tmp_path)
    assert config.name == 'ruff.toml'
    for artifact in ARTIFACTS:
        report = inspect_section(config, section_base(artifact), SECTION_DELTAS[OWN][artifact])
        assert report.ok, f'{artifact} in a planted ruff.toml: {report.status} {report.offending}'


def test_this_tree_selects_the_family_set() -> None:
    """The base's biggest SET key, re-derived rather than trusted, with a floor under the reading."""
    reached = {OWN: _own_root()}
    base = section_base(RUFF_LINT)
    assert len(base.sets[SELECT]) >= RUFF_SELECT_FLOOR, (
        f'the base holds {len(base.sets[SELECT])} selectors, below the {RUFF_SELECT_FLOOR} floor -- '
        f'a comparison over a near-empty selector set agrees with everything it reads'
    )
    per_repo = {}
    for repo, root in sorted(reached.items()):
        document = tomllib.loads(ruff_config_path(root).read_text(encoding='utf-8'))
        table = document.get('lint') or document.get('tool', {}).get('ruff', {}).get('lint', {})
        per_repo[repo] = set(table[SELECT])
    assert per_repo, 'no ruff config was read at all'
    assert set.union(*per_repo.values()) == set(RUFF_SELECT), sorted(set.union(*per_repo.values()))


# ----------------------------------------------------------------------------- the planted controls


def test_an_added_ignore_entry_reds_and_the_refusal_names_the_code(tmp_path: Path) -> None:
    """PLANTED CONTROL, the move this base exists to catch, through the REAL reader.

    A repo quietly widening its waiver list is the one direction `REQUIRED` mode could never see, so
    the unedited copy must be OWNED first -- a guard green on a constant would pass this either way.
    """
    root = _own_root()
    delta = SECTION_DELTAS['lab-commons'][RUFF_LINT]
    base = section_base(RUFF_LINT)
    tables = kit_tables(root)
    assert PLANTED_WAIVER not in tables[RUFF_LINT]['ignore'], f'the kit already waives {PLANTED_WAIVER}'

    assert inspect_section(plant(tmp_path / 'pyproject.toml', tables), base, delta).ok, (
        'the unedited emission is already not OWNED; this control would red on its own fixture'
    )

    tables[RUFF_LINT]['ignore'] = [*tables[RUFF_LINT]['ignore'], PLANTED_WAIVER]
    report = inspect_section(plant(tmp_path / 'pyproject.toml', tables), base, delta)
    assert not report.ok, 'a waiver nobody declared was accepted -- the base is asserting presence again'
    assert any(PLANTED_WAIVER in line for line in report.offending), report.offending
    assert any('undeclared local waiver' in line for line in report.offending), report.offending


def test_a_dropped_selector_reds_and_the_refusal_names_it(tmp_path: Path) -> None:
    """PLANTED CONTROL, the other direction: the base leaving through the file instead of the table."""
    root = _own_root()
    delta = SECTION_DELTAS['lab-commons'][RUFF_LINT]
    base = section_base(RUFF_LINT)
    tables = kit_tables(root)
    assert BENT_SELECTOR in tables[RUFF_LINT][SELECT], 'this control bends nothing: the kit does not select it'

    tables[RUFF_LINT][SELECT] = [code for code in tables[RUFF_LINT][SELECT] if code != BENT_SELECTOR]
    report = inspect_section(plant(tmp_path / 'pyproject.toml', tables), base, delta)
    assert not report.ok, f'{BENT_SELECTOR} left the config and nothing noticed'
    assert any(BENT_SELECTOR in line and 'does not have it' in line for line in report.offending), report.offending


def test_the_same_drop_with_a_declared_reason_is_owned(tmp_path: Path) -> None:
    """PLANTED CONTROL, THE RATCHET'S OTHER SIDE: a declared loss is OWNED, and it still costs a reason.

    Without this arm the two above would be satisfied by a base that refuses every change, which is a
    ratchet with one side. The file here is byte-identical to the one that just red; only the
    DECLARATION moved, which is the whole claim the mechanism makes.
    """
    root = _own_root()
    base = section_base(RUFF_LINT)
    tables = kit_tables(root)
    tables[RUFF_LINT][SELECT] = [code for code in tables[RUFF_LINT][SELECT] if code != BENT_SELECTOR]
    planted = plant(tmp_path / 'pyproject.toml', tables)

    owned = SectionDelta(
        repo='lab-commons',
        added={},
        dropped={(SELECT, BENT_SELECTOR): 'PLANTED: this repo declares the group gone, with a reason'},
        ceiling=0,
    )
    assert inspect_section(planted, base, owned).ok, inspect_section(planted, base, owned).offending

    silent = SectionDelta(repo='lab-commons', added={}, dropped={(SELECT, BENT_SELECTOR): '   '}, ceiling=0)
    with pytest.raises(ForkedSectionDelta, match='reason'):
        inspect_section(planted, base, silent)

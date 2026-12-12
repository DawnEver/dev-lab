"""The IR version class (docs-src/dev/ir-schema.md, "Versioning"), and the released schema it is judged against."""

from __future__ import annotations

import shutil
from pathlib import Path

import _ir_fixture_repo
import lab_commons.launch as _door
import pytest

from dev_lab.dev.ircheck import load
from dev_lab.dev.irmodel import IR
from dev_lab.dev.irversion import (
    Level,
    at_revision,
    bump_refusal,
    classify,
    declared_level,
    range_refusal,
    released,
    revision_refusal,
    version_refusal,
)

SPARE = '[quantity.spare]\nunit = "m"\ndimension = "0 1 0 0 0 0 0"\n'
SPARE_CONSTANT = '[constant.spare]\nvalue = 1.5\nunit = "m"\ncitation = "c"\nreason = "r"\n'
GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> None:
    _door.run([GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8', timeout=60)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = _ir_fixture_repo.build(tmp_path / 'repo')
    _git(root, 'init', '-q')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'base')
    return root


def _edit(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text(encoding='utf-8')
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding='utf-8')


def _bump(root: Path, version: str) -> None:
    _edit(root, 'pyproject.toml', 'version = "1.0.0"', f'version = "{version}"')


def _change(root: Path) -> tuple[Level, frozenset[str], str | None]:
    old, new = at_revision(root, 'HEAD'), load(root)
    change = classify(old, new)
    return change.level, change.records, bump_refusal(old, new)


def test_an_untouched_ir_is_no_change(repo: Path) -> None:
    assert _change(repo) == (Level.NONE, frozenset(), None)


def test_a_doc_edit_is_a_patch_and_needs_a_patch_bump(repo: Path) -> None:
    _edit(repo, 'ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "One widget, as made."')
    level, _, refused = _change(repo)
    assert level == Level.PATCH
    assert refused is not None
    assert refused.startswith('IR-VERSION-NOT-BUMPED')
    assert ' -- ' in refused
    _bump(repo, '1.0.1')
    assert _change(repo)[2] is None


def test_an_optional_field_is_minor_and_reaches_every_container(repo: Path) -> None:
    _edit(
        repo,
        'ir/widgets.toml',
        '[record.Widget.field.finish]',
        '[record.Widget.field.note]\ntype = "str"\noptional = true\n[record.Widget.field.finish]',
    )
    level, records, _ = _change(repo)
    assert level == Level.MINOR
    assert records == {'widgets.Widget', 'samples.Sample', 'samples.Batch'}
    _bump(repo, '1.0.1')
    assert 'the change is MINOR' in _change(repo)[2]
    _edit(repo, 'pyproject.toml', 'version = "1.0.1"', 'version = "1.1.0"')
    assert _change(repo)[2] is None


@pytest.mark.parametrize(
    ('relative', 'old', 'new'),
    [
        ('ir/samples.toml', '[record.Sample.field.label]\ntype = "str"\n', ''),
        ('ir/samples.toml', 'shape = ["n", 3]', 'shape = ["n", 2]'),
        ('ir/widgets.toml', 'quantity = "mass"', 'quantity = "length"'),
        (
            'ir/widgets.toml',
            'type = "float"\nquantity = "temperature"\noptional = true',
            'type = "float"\nquantity = "temperature"',
        ),
        ('ir/widgets.toml', '"painted", ', ''),
        ('ir/quantities.toml', '[port_domain.electrical]', SPARE + '[port_domain.electrical]'),
        ('ir/quantities.toml', 'value = "4e-7 * pi"', 'value = 1.25663706212e-6'),
        ('ir/quantities.toml', 'unit = "J/K"', 'unit = "J/kg"'),
        ('ir/quantities.toml', '[constant.turns_ratio]\nvalue = 2\n', '[constant.turns_ratio]\nvalue = 3\n'),
        ('ir/quantities.toml', '[constant.mu0]', SPARE_CONSTANT + '[constant.mu0]'),
    ],
    ids=[
        'field-removed',
        'shape-changed',
        'quantity-changed',
        'optional-made-required',
        'enum-value-removed',
        'quantity-added',
        'constant-value-changed',
        'constant-unit-changed',
        'constant-int-value-changed',
        'constant-added',
    ],
)
def test_each_change_gets_its_class(repo: Path, relative: str, old: str, new: str) -> None:
    _edit(repo, relative, old, new)
    level, _, refused = _change(repo)
    assert level == (Level.MINOR if 'spare' in new else Level.MAJOR)
    _bump(repo, '1.1.0')
    assert (_change(repo)[2] is None) == (level == Level.MINOR)
    _edit(repo, 'pyproject.toml', 'version = "1.1.0"', 'version = "2.0.0"')
    assert _change(repo)[2] is None
    assert refused is not None


def test_a_constant_citation_edit_is_a_patch(repo: Path) -> None:
    _edit(repo, 'ir/quantities.toml', 'Table 1"', 'Table 1, row 4"')
    assert _change(repo)[0] == Level.PATCH


def test_a_new_enum_value_is_minor_and_touches_its_users(repo: Path) -> None:
    _edit(repo, 'ir/widgets.toml', '"anodized"]', '"anodized", "polished"]')
    level, records, _ = _change(repo)
    assert level == Level.MINOR
    assert 'widgets.Widget' in records


def test_a_version_that_goes_backwards_is_refused(repo: Path) -> None:
    _edit(repo, 'ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "x"')
    _bump(repo, '0.9.0')
    assert 'a decrease' in _change(repo)[2]


def test_declared_level_reads_the_highest_moved_part() -> None:
    assert declared_level((1, 2, 3), (1, 2, 3)) == Level.NONE
    assert declared_level((1, 2, 3), (1, 2, 4)) == Level.PATCH
    assert declared_level((1, 2, 3), (1, 3, 0)) == Level.MINOR
    assert declared_level((1, 2, 3), (2, 0, 0)) == Level.MAJOR
    assert declared_level((1, 2, 3), (1, 2, 2)) is None


# The baseline is the released schema: merge-base(HEAD, origin/<integration>), never only HEAD.
_INTEGRATOR = '\n[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
_ORIGIN = 'refs/remotes/origin/integrate/main'


def _commit(root: Path, message: str) -> str:
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', message)
    return _rev(root)


@pytest.fixture
def released_repo(repo: Path) -> Path:
    """*repo* declaring its integration branch, with ``origin/integrate/main`` at that commit (the released schema)."""
    (repo / 'pyproject.toml').write_text((repo / 'pyproject.toml').read_text(encoding='utf-8') + _INTEGRATOR, 'utf-8')
    _git(repo, 'update-ref', _ORIGIN, _commit(repo, 'declare integration'))
    return repo


def _doc_edit(root: Path) -> None:
    _edit(root, 'ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "One widget, as made."')


def test_a_schema_change_committed_without_a_bump_is_refused_against_the_merge_base(released_repo: Path) -> None:
    _doc_edit(released_repo)
    head = _commit(released_repo, 'schema change, no generate')
    refused = version_refusal(released_repo, _loaded(released_repo))
    assert refused is not None
    assert refused.startswith('IR-VERSION-NOT-BUMPED')
    assert 'the change is PATCH' in refused
    assert 'bump [tool.dev_lab.ir_schema] version to at least the next PATCH' in refused
    pushed = range_refusal(released_repo, _ORIGIN, head)
    assert pushed is not None
    assert 'IR-VERSION-NOT-BUMPED' in pushed


def test_a_bump_committed_in_another_commit_of_the_branch_covers_the_change(released_repo: Path) -> None:
    _doc_edit(released_repo)
    _commit(released_repo, 'schema change')
    _bump(released_repo, '1.0.1')
    head = _commit(released_repo, 'the bump')
    assert version_refusal(released_repo, _loaded(released_repo)) is None
    assert range_refusal(released_repo, _ORIGIN, head) is None


def test_no_schema_change_since_the_merge_base_passes(released_repo: Path) -> None:
    (released_repo / 'notes.txt').write_text('unrelated\n', encoding='utf-8')
    head = _commit(released_repo, 'unrelated')
    assert released(released_repo)[1] is None
    assert version_refusal(released_repo, _loaded(released_repo)) is None
    assert range_refusal(released_repo, _ORIGIN, head) is None


def test_with_no_origin_ref_the_baseline_falls_back_to_head_and_says_so(
    released_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Same fallback as the frozen judgment (``_frozen_since.change_base``); the push and promote see origin."""
    _doc_edit(released_repo)
    _commit(released_repo, 'schema change')
    _git(released_repo, 'update-ref', '-d', _ORIGIN)
    baseline, notice = released(released_repo)
    assert baseline == 'HEAD'
    assert notice is not None
    assert 'judged against HEAD only' in notice
    assert 'Door:' in notice
    assert version_refusal(released_repo, _loaded(released_repo)) is None
    assert 'NOTICE' in capsys.readouterr().err


def test_revision_refusal_judges_one_commit_against_another(released_repo: Path) -> None:
    base = _rev(released_repo)
    _doc_edit(released_repo)
    head = _commit(released_repo, 'schema change')
    assert revision_refusal(released_repo, base, head) is not None
    assert revision_refusal(released_repo, head, head) is None


def _rev(root: Path) -> str:
    done = _door.run(
        [GIT, '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True, timeout=60
    )
    return done.stdout.strip()


def _loaded(root: Path) -> IR:
    ir = load(root)
    assert ir is not None
    return ir

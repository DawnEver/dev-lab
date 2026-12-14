"""The IR change class (docs-src/dev/ir-schema.md, "Versioning"), computed against a git revision (D220)."""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import _ir_fixture_repo
import lab_commons.launch as _door
import pytest

from dev_lab.dev.ircheck import load
from dev_lab.dev.irversion import Level, at_revision, change_since, classify, judged_base, main, pushed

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


def _change(root: Path) -> tuple[Level, frozenset[str]]:
    new = load(root)
    assert new is not None
    change = classify(at_revision(root, 'HEAD'), new)
    return change.level, change.records


def test_an_untouched_ir_is_no_change(repo: Path) -> None:
    assert _change(repo) == (Level.NONE, frozenset())


def test_a_doc_edit_is_a_patch(repo: Path) -> None:
    _edit(repo, 'ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "One widget, as made."')
    assert _change(repo)[0] == Level.PATCH


def test_an_optional_field_is_minor_and_reaches_every_container(repo: Path) -> None:
    _edit(
        repo,
        'ir/widgets.toml',
        '[record.Widget.field.finish]',
        '[record.Widget.field.note]\ntype = "str"\noptional = true\n[record.Widget.field.finish]',
    )
    level, records = _change(repo)
    assert level == Level.MINOR
    assert records == {'widgets.Widget', 'samples.Sample', 'samples.Batch'}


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
    assert _change(repo)[0] == (Level.MINOR if 'spare' in new else Level.MAJOR)


def test_a_constant_citation_edit_is_a_patch(repo: Path) -> None:
    _edit(repo, 'ir/quantities.toml', 'Table 1"', 'Table 1, row 4"')
    assert _change(repo)[0] == Level.PATCH


def test_a_new_enum_value_is_minor_and_touches_its_users(repo: Path) -> None:
    _edit(repo, 'ir/widgets.toml', '"anodized"]', '"anodized", "polished"]')
    level, records = _change(repo)
    assert level == Level.MINOR
    assert 'widgets.Widget' in records


def _commit(root: Path, message: str) -> str:
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', message)
    done = _door.run([GIT, '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True, encoding='utf-8')
    return done.stdout.strip()


@pytest.fixture
def lane(repo: Path) -> Path:
    """*repo* with its base commit on ``integrate/main`` (declared) and a lane checked out from it."""
    _edit(
        repo,
        'pyproject.toml',
        '[tool.dev_lab.ir_schema]',
        '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n\n[tool.dev_lab.ir_schema]',
    )
    _commit(repo, 'declare integration')
    _git(repo, 'branch', 'integrate/main')
    _git(repo, 'checkout', '-q', '-b', 'pr/t/integration')
    return repo


def test_the_branch_is_classed_against_its_merge_base_not_the_last_commit(lane: Path) -> None:
    """Committed before regenerating, HEAD equals the tree: the class still reads the branch since its base."""
    _edit(lane, 'ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "One widget, as made."')
    _commit(lane, 'widget doc')
    new = load(lane)
    assert new is not None
    assert classify(at_revision(lane, 'HEAD'), new).level == Level.NONE  # the HEAD diff is blind to it
    assert judged_base(lane) == ('integrate/main', '')
    got = change_since(lane, 'integrate/main', 'HEAD')
    assert not isinstance(got, str)
    assert got[1].level == Level.PATCH


def test_the_pre_push_row_reports_the_class_and_never_refuses(
    lane: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``ir-change-class`` (D220): the class is printed, the push is never refused, nothing asks for a version edit."""
    _edit(lane, 'ir/widgets.toml', '"anodized"]', '"anodized", "polished"]')
    sha = _commit(lane, 'polished')
    line = f'refs/heads/pr/t/integration {sha} refs/heads/pr/t/integration {"0" * 40}\n'
    found = pushed(lane, line, 'integrate/main')
    assert len(found) == 1
    assert 'class MINOR' in found[0]
    assert 'version =' not in found[0]
    assert pushed(lane, f'refs/heads/x {"0" * 40} refs/heads/x {sha}\n', 'integrate/main') == []
    monkeypatch.chdir(lane)
    monkeypatch.setattr('sys.stdin', io.StringIO(line))
    assert main([]) == 0
    assert 'class MINOR' in capsys.readouterr().err


def test_an_undeclared_integration_branch_is_judged_against_head_by_name(repo: Path) -> None:
    rev, why = judged_base(repo)
    assert rev == 'HEAD'
    assert 'integration' in why
    assert 'HEAD' in why

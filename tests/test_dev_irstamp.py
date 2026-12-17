"""THE IR VERSION STAMP (D220, D221): derived at landing, stepped by class, serialized by landing order, replayed."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import _ir_fixture_repo
import lab_commons.launch as _door
import pytest

from dev_lab.dev import stampedland
from dev_lab.dev._ir_errors import IRSchemaError
from dev_lab.dev.irlandingwall import HAND_EDITED, hand_edit_walls
from dev_lab.dev.irmodel import parse
from dev_lab.dev.irstamp import (
    MAJOR_TRAILER,
    SETTLE_REFUSED,
    SETTLES_TRAILER,
    UNSTAMPED,
    MajorUndeclared,
    Stamp,
    catch_up,
    declared_major,
    next_version,
    replay,
    stamp,
)
from dev_lab.dev.irversion import Level, at_revision

if TYPE_CHECKING:
    from dev_lab.dev.forgework import PullRequest

GIT = shutil.which('git') or 'git'
BRANCH = 'integrate/main'
PATCH = ('ir/widgets.toml', 'doc = "One manufactured widget."', 'doc = "One widget, as made."')
MINOR = ('ir/widgets.toml', '"anodized"]', '"anodized", "polished"]')
SPARE = '[quantity.spare]\nunit = "m"\ndimension = "0 1 0 0 0 0 0"\n'
OTHER_MINOR = ('ir/quantities.toml', '[port_domain.electrical]', SPARE + '[port_domain.electrical]')
NOTE = ('ir/notes.txt', '', 'not a schema file')
MAJOR = ('ir/samples.toml', '[record.Sample.field.label]\ntype = "str"\n', '')


def _git(root: Path, *args: str) -> str:
    done = _door.run([GIT, '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True,
                     capture_output=True, text=True, encoding='utf-8', timeout=60)  # fmt: skip
    return done.stdout.strip()


def _edit(root: Path, change: tuple[str, str, str]) -> None:
    relative, old, new = change
    path = root / relative
    text = path.read_text(encoding='utf-8') if path.is_file() else ''
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')


def _commit(root: Path, message: str) -> str:
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '-m', message)
    return _git(root, 'rev-parse', 'HEAD')


def _repo(tmp_path: Path, version: str = '1.0.0') -> tuple[Path, str]:
    root = _ir_fixture_repo.build(tmp_path / 'repo')
    (root / 'ir' / 'VERSION').write_text(f'{version}\n', encoding='utf-8', newline='\n')
    _git(root, 'init', '-q', '-b', BRANCH)
    return root, _commit(root, 'base')


def _version(found: Stamp | None) -> str:
    assert found is not None
    return found.version


def _changed(root: Path, base: str, *changes: tuple[str, str, str], message: str = 'change') -> str:
    _git(root, 'checkout', '-q', '-B', f'pr/{abs(hash(message))}', base)
    for change in changes:
        _edit(root, change)
    return _commit(root, message)


@pytest.mark.parametrize(
    ('version', 'level', 'major', 'want'),
    [
        ((0, 1, 0), Level.NONE, False, (0, 1, 0)),
        ((0, 1, 0), Level.PATCH, False, (0, 1, 1)),
        ((0, 1, 0), Level.MINOR, False, (0, 1, 1)),
        ((0, 1, 3), Level.MAJOR, False, (0, 2, 0)),
        ((0, 4, 2), Level.PATCH, True, (1, 0, 0)),
        ((1, 2, 3), Level.PATCH, False, (1, 2, 4)),
        ((1, 2, 3), Level.MINOR, False, (1, 3, 0)),
        ((1, 2, 3), Level.MINOR, True, (2, 0, 0)),
    ],
)
def test_the_step_follows_the_0x_rule_and_semver_above_it(
    version: tuple[int, int, int], level: Level, want: tuple[int, int, int], *, major: bool
) -> None:
    """D221: below 1.0.0 a break steps MINOR and anything else PATCH; a MAJOR step is the opt-in's alone."""
    assert next_version(version, level, major=major) == want


@pytest.mark.parametrize(
    ('change', 'want'),
    [(None, None), (PATCH, ('0.1.1', Level.PATCH)), (MINOR, ('0.1.1', Level.MINOR)), (MAJOR, ('0.2.0', Level.MAJOR))],
    ids=['none', 'patch', 'minor', 'major-class'],
)
def test_stamp_derives_the_version_from_the_class_below_1_0_0(
    tmp_path: Path, change: tuple[str, str, str] | None, want: tuple[str, Level] | None
) -> None:
    root, base = _repo(tmp_path, '0.1.0')
    head = _changed(root, base, change) if change else _changed(root, base, NOTE)
    found = stamp(root, base, head)
    assert (None if found is None else (found.version, found.level)) == want
    if found is not None and want is not None:
        assert found.path == 'ir/VERSION'
        assert found.trailer == f'IR-Schema-Version: {want[0]} ({want[1].name})'


def test_from_1_0_0_semver_holds_and_a_major_class_change_needs_its_opt_in(tmp_path: Path) -> None:
    root, base = _repo(tmp_path)
    assert _version(stamp(root, base, _changed(root, base, PATCH, message='p'))) == '1.0.1'
    assert _version(stamp(root, base, _changed(root, base, MINOR, message='m'))) == '1.1.0'
    breaking = _changed(root, base, MAJOR, message='M')
    with pytest.raises(MajorUndeclared, match=f'IR-SCHEMA-MAJOR-UNDECLARED.*{MAJOR_TRAILER}: <reason>'):
        stamp(root, base, breaking)
    assert _version(stamp(root, base, breaking, major='label retired')) == '2.0.0'


def test_the_major_opt_in_is_a_commit_trailer_that_enters_1_0_0(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, '0.7.3')
    head = _changed(root, base, PATCH, message=f'settle the schema\n\n{MAJOR_TRAILER}: the shape is settled')
    reason = declared_major(root, base, head)
    assert reason == 'the shape is settled'
    found = stamp(root, base, head, major=reason)
    assert found is not None
    assert (found.version, found.level) == ('1.0.0', Level.MAJOR)
    assert declared_major(root, base, _changed(root, base, PATCH, message='plain')) == ''


def test_the_declaration_reads_the_version_file_and_refuses_it_missing_by_name(tmp_path: Path) -> None:
    root, _ = _repo(tmp_path, '0.3.1')
    ir = parse(root)
    assert ir is not None
    assert (ir.declaration.version, ir.declaration.version_file) == ((0, 3, 1), 'ir/VERSION')
    (root / 'ir' / 'VERSION').unlink()
    with pytest.raises(IRSchemaError, match='IR-VERSION-FILE-MISSING: ir/VERSION') as missing:
        parse(root)
    assert 'only a landing stamps it' in str(missing.value)
    (root / 'ir' / 'VERSION').write_text('one point oh', encoding='utf-8')
    with pytest.raises(IRSchemaError, match='IR-VERSION-FILE-MISSING'):
        parse(root)
    _edit(root, ('pyproject.toml', 'version_file = "ir/VERSION"\n', ''))
    with pytest.raises(IRSchemaError, match='IR-NO-VERSION-FILE') as undeclared:
        parse(root)
    assert 'declare `version_file' in str(undeclared.value)


def test_a_revision_from_before_the_version_file_is_no_stamp_base(tmp_path: Path) -> None:
    root, _ = _repo(tmp_path)
    _edit(root, ('pyproject.toml', 'version_file = "ir/VERSION"\n', 'version = "1.0.0"\n'))
    old = _commit(root, 'a pre-D220 declaration')
    assert at_revision(root, old) is None
    assert stamp(root, old, _changed(root, old, MINOR)) is None


def _origin(tmp_path: Path, root: Path, *branches: str) -> Path:
    origin = tmp_path / 'origin.git'
    _door.run([GIT, 'init', '-q', '--bare', str(origin)], check=True, capture_output=True, timeout=60)
    _git(root, 'remote', 'add', 'origin', str(origin))
    for branch in branches:
        _git(root, 'push', '-q', 'origin', branch)
    return origin


def _clone(tmp_path: Path, origin: Path, name: str, *refs: str) -> Path:
    where = tmp_path / name
    _door.run([GIT, 'init', '-q', '--bare', str(where)], check=True, capture_output=True, timeout=60)
    _git(where, 'remote', 'add', 'origin', str(origin))
    for ref in refs:
        _git(where, 'fetch', '-q', 'origin', f'+refs/heads/{ref}:refs/heads/{ref}')
    return where


def test_racing_landings_serialize_and_the_loser_recomputes_from_the_new_tip(tmp_path: Path) -> None:
    """Two MINOR landings from one base: 1.1.0 then 1.2.0 in landing order; the stale stamp is never carried."""
    root, base = _repo(tmp_path)
    first = _changed(root, base, MINOR, message='first')
    _git(root, 'branch', '-f', 'pr/a', first)
    second = _changed(root, base, OTHER_MINOR, message='second')
    _git(root, 'branch', '-f', 'pr/b', second)
    origin = _origin(tmp_path, root, BRANCH, 'pr/a', 'pr/b')
    env = stampedland.git_env('')
    builds: list[str] = []

    def race(built: stampedland.Landed) -> bool:
        builds.append(built.stamp.version if built.stamp else '')
        if len(builds) == 1:  # the other door lands first, between this build and its push
            other = _clone(tmp_path, origin, 'other', 'pr/a')
            assert stampedland.land(other, env, BRANCH, first, 'Merge pr/a') is not None
        return True

    loser = _clone(tmp_path, origin, 'loser', 'pr/b')
    landed = stampedland.land(loser, env, BRANCH, second, 'Merge pr/b', due=race)
    assert builds == ['1.1.0', '1.2.0']
    assert landed is not None
    assert landed.stamp is not None
    assert landed.stamp.version == '1.2.0'
    tip = _git(origin, 'rev-parse', BRANCH)
    assert tip == landed.commit
    assert _git(origin, 'show', f'{tip}:ir/VERSION') == '1.2.0'
    assert _git(origin, 'show', f'{tip}^1:ir/VERSION') == '1.1.0'
    assert 'IR-Schema-Version: 1.2.0 (MINOR)' in _git(origin, 'log', '-1', '--format=%B', tip)
    _git(root, 'fetch', '-q', 'origin')
    assert replay(root, base, f'origin/{BRANCH}') == []


def test_a_landing_with_nothing_due_pushes_nothing_when_the_door_asks_only_for_stamps(tmp_path: Path) -> None:
    root, base = _repo(tmp_path)
    head = _changed(root, base, NOTE, message='docs elsewhere')
    _git(root, 'branch', '-f', 'pr/n', head)
    origin = _origin(tmp_path, root, BRANCH, 'pr/n')
    where = _clone(tmp_path, origin, 'land', 'pr/n')
    due = stampedland.land(where, stampedland.git_env(''), BRANCH, head, 'm', due=lambda b: b.stamp is not None)
    assert due is None
    assert _git(origin, 'rev-parse', BRANCH) == base


def test_promote_replay_refuses_an_unstamped_landing_naming_it_and_its_door(tmp_path: Path) -> None:
    root, base = _repo(tmp_path)
    _git(root, 'checkout', '-q', BRANCH)
    _edit(root, MINOR)
    bad = _commit(root, 'an IR change past every stamping door')
    (refused,) = replay(root, base, BRANCH)
    assert refused.startswith(f'{UNSTAMPED}: {bad[:12]} (an IR change past every stamping door)')
    assert 'ir/VERSION = 1.0.0, the stamp from' in refused
    assert 'is 1.1.0' in refused
    assert '--breakglass' in refused


def _unstamped_landing(tmp_path: Path) -> tuple[Path, str, str]:
    root, base = _repo(tmp_path, '0.1.0')
    _git(root, 'checkout', '-q', BRANCH)
    _edit(root, MINOR)
    return root, base, _commit(root, 'an additive IR change landed by an old break-glass')


def _catch_up(root: Path, version: str, settles: str) -> str:
    (root / 'ir' / 'VERSION').write_text(f'{version}\n', encoding='utf-8', newline='\n')
    return _commit(
        root, f'fix: stamp the IR version\n\nIR-Schema-Version: {version} (MINOR)\n{SETTLES_TRAILER}: {settles}'
    )


def test_a_catch_up_writing_the_due_version_settles_the_unstamped_landing(tmp_path: Path) -> None:
    root, base, bad = _unstamped_landing(tmp_path)
    due, trailers = catch_up(root, bad[:12])
    assert (due.version, due.level) == ('0.1.1', Level.MINOR)
    assert trailers == f'IR-Schema-Version: 0.1.1 (MINOR)\n{SETTLES_TRAILER}: {bad}'
    _catch_up(root, due.version, bad)
    assert replay(root, base, BRANCH) == []


def test_a_catch_up_with_the_wrong_version_is_refused_by_name(tmp_path: Path) -> None:
    root, base, bad = _unstamped_landing(tmp_path)
    wrong = _catch_up(root, '0.2.0', bad)
    refusals = replay(root, base, BRANCH)
    assert any(line.startswith(f'{UNSTAMPED}: {bad[:12]}') for line in refusals)
    (refused,) = (line for line in refusals if line.startswith(SETTLE_REFUSED))
    assert refused.startswith(f'{SETTLE_REFUSED}: {wrong[:12]} declares {SETTLES_TRAILER}: {bad}')
    assert 'ir/VERSION = 0.2.0' in refused
    assert 'due exactly 0.1.1' in refused
    assert 'irschema settle' in refused


def test_an_unstamped_landing_with_no_catch_up_names_the_settle_door(tmp_path: Path) -> None:
    root, base, bad = _unstamped_landing(tmp_path)
    (refused,) = replay(root, base, BRANCH)
    assert refused.startswith(f'{UNSTAMPED}: {bad[:12]}')
    assert f'python -m dev_lab.dev.irschema settle {bad[:12]}' in refused


def test_a_catch_up_naming_a_stamped_landing_is_refused(tmp_path: Path) -> None:
    root, base = _repo(tmp_path, '0.1.0')
    _git(root, 'checkout', '-q', BRANCH)
    _edit(root, MINOR)
    (root / 'ir' / 'VERSION').write_text('0.1.1\n', encoding='utf-8', newline='\n')
    good = _commit(root, 'stamped\n\nIR-Schema-Version: 0.1.1 (MINOR)')
    wrong = _catch_up(root, '0.1.2', good)
    (refused,) = replay(root, base, BRANCH)
    assert refused.startswith(f'{SETTLE_REFUSED}: {wrong[:12]}')
    assert 'nothing to settle' in refused
    with pytest.raises(ValueError, match=SETTLE_REFUSED):
        catch_up(root, good)


def test_a_head_declaring_a_catch_up_is_no_hand_edit(tmp_path: Path) -> None:
    root, _, bad = _unstamped_landing(tmp_path)
    _origin(tmp_path, root, BRANCH)
    _git(root, 'fetch', '-q', 'origin')
    _git(root, 'checkout', '-q', '-B', 'pr/settle', bad)
    head = _catch_up(root, '0.1.1', bad)
    assert hand_edit_walls(root, _pull(BRANCH, head)) == []


def _pull(base: str, head: str) -> PullRequest:
    return cast('PullRequest', SimpleNamespace(number=7, base=base, head_sha=head))


def test_a_head_that_edits_the_version_file_meets_the_hand_edit_wall(tmp_path: Path) -> None:
    root, base = _repo(tmp_path)
    clean = _changed(root, base, MINOR, message='clean')
    edited = _changed(root, base, MINOR, ('ir/VERSION', '1.0.0', '1.1.0'), message='hand')
    _origin(tmp_path, root, BRANCH)
    _git(root, 'fetch', '-q', 'origin')
    assert hand_edit_walls(root, _pull(BRANCH, clean)) == []
    (wall,) = hand_edit_walls(root, _pull(BRANCH, edited))
    assert wall.rule == HAND_EDITED == 'IR-VERSION-HAND-EDITED'
    assert 'edits ir/VERSION, which only a landing writes' in wall.cause
    assert f'git checkout {base[:12]} -- ir/VERSION' in wall.door
    assert 'IR-Schema-Major: <reason>' in wall.door


def test_the_migration_that_introduces_the_version_file_is_no_hand_edit(tmp_path: Path) -> None:
    root, _ = _repo(tmp_path)
    _edit(root, ('pyproject.toml', 'version_file = "ir/VERSION"\n', 'version = "1.0.0"\n'))
    (root / 'ir' / 'VERSION').unlink()
    old = _commit(root, 'pre-D220')
    _origin(tmp_path, root, BRANCH)
    _git(root, 'fetch', '-q', 'origin')
    _changed(root, old, ('pyproject.toml', 'version = "1.0.0"\n', 'version_file = "ir/VERSION"\n'), message='m')
    (root / 'ir' / 'VERSION').write_text('0.1.0\n', encoding='utf-8')
    migration = _commit(root, 'VERSION = 0.1.0')
    assert hand_edit_walls(root, _pull(BRANCH, migration)) == []

"""``dev_lab.dev.scratch``: SCRATCH-IS-NEVER-COMMITTED on planted trees and real git checkouts."""

from __future__ import annotations

import io
import json
import os
import time

import pytest
from lab_commons import launch

from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.codeplace import PlacementNotDeclared, declared_placement
from dev_lab.dev.scratch import (
    SCRATCH_README,
    ScratchCommitted,
    assert_scratch_never_committed,
    discard_scratch,
    main,
    overdue_scratch,
    pending_scratch,
    scratch_reminder,
    staged_scratch,
)
from dev_lab.dev.strays import stray_refusal

_DAY = 86400.0


def _plant(root, rel: str, *, age_days: float = 0.0) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('x\n', encoding='utf-8')
    stamp = time.time() - age_days * _DAY
    os.utime(path, (stamp, stamp))


def _declare(root, body: str) -> None:
    (root / '.git').mkdir(exist_ok=True)
    (root / 'layout.toml').write_text(body, encoding='utf-8')


def _repo(root) -> None:
    launch.run(['git', 'init', '-q', str(root)], check=True)
    (root / 'layout.toml').write_text('', encoding='utf-8')
    launch.run(['git', '-C', str(root), 'add', 'layout.toml'], check=True)


def test_only_a_file_older_than_the_limit_is_overdue(tmp_path) -> None:
    _plant(tmp_path, 'scratch/fresh.py', age_days=0.5)
    _plant(tmp_path, 'scratch/sub/old.py', age_days=4.0)
    scratch = tmp_path / 'scratch'
    assert overdue_scratch(scratch, root=tmp_path, max_age_days=3.0) == ['scratch/sub/old.py']
    assert [p for p, _ in pending_scratch(scratch, root=tmp_path)] == ['scratch/sub/old.py', 'scratch/fresh.py']
    assert pending_scratch(tmp_path / 'absent', root=tmp_path) == []


def test_the_readme_anchor_is_never_pending_and_the_rest_is_oldest_first(tmp_path) -> None:
    _plant(tmp_path, f'scratch/{SCRATCH_README}', age_days=30.0)
    _plant(tmp_path, 'scratch/fresh.py', age_days=0.5)
    _plant(tmp_path, 'scratch/sub/old.py', age_days=4.0)
    assert [p for p, _ in pending_scratch(tmp_path / 'scratch', root=tmp_path)] == [
        'scratch/sub/old.py',
        'scratch/fresh.py',
    ]


def test_a_repo_declares_its_scratch_and_its_age_and_both_have_the_family_default(tmp_path) -> None:
    _declare(tmp_path, '')
    assert (declared_placement(tmp_path).scratch, declared_placement(tmp_path).max_age) == ('scratch/', 3 * 86400.0)
    _declare(tmp_path, "scratch = 'tmp/one-offs'\nmax_age = '36 h'\n")
    placement = declared_placement(tmp_path)
    assert (placement.scratch, placement.max_age) == ('tmp/one-offs/', 1.5 * 86400)
    assert placement.stray_roots[0] == 'tmp/one-offs/'


@pytest.mark.parametrize(
    'body',
    [
        "scratch = ['scratch']\n",
        "max_age = 'three'\n",
        "max_age = '0 d'\n",
        'max_age = 3\n',
        'max_age_days = 3.0\n',
    ],
)
def test_a_malformed_scratch_declaration_is_REFUSED(tmp_path, body) -> None:
    _declare(tmp_path, body)
    with pytest.raises(PlacementNotDeclared):
        declared_placement(tmp_path)


def test_staged_paths_under_scratch_are_refused_except_its_readme() -> None:
    staged = ('src/x.py', 'scratch/README.md', 'scratch/probe.py', 'scratch/sub/run.ps1', 'scratchpad/x.py')
    assert staged_scratch(staged, scratch='scratch/') == ['scratch/probe.py', 'scratch/sub/run.ps1']


def test_the_pre_commit_row_refuses_a_staged_one_off_naming_both_exits(tmp_path, monkeypatch, capsys) -> None:
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(['check', 'scratch/README.md', 'src/x.py']) == 0
    assert main(['check', 'scratch/probe.py']) == 1
    out = capsys.readouterr().out
    assert out.startswith('SCRATCH-IS-NEVER-COMMITTED: scratch/probe.py')
    assert 'src/' in out
    assert 'discard' in out
    assert names_its_door(out), 'B39: the door stands on a line of its own, so the wall records remedy_present'


def _commit_all(root) -> None:
    launch.run(['git', '-C', str(root), 'add', '-A'], check=True)
    launch.run(
        ['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x', '--no-verify'],
        check=True,
    )


def test_the_forge_body_holds_tracked_scratch_to_exactly_its_readme(tmp_path) -> None:
    _repo(tmp_path)
    with pytest.raises(ScratchCommitted, match=r'README.md'):
        assert_scratch_never_committed(tmp_path)  # the anchor is missing: an empty scratch is no green
    _plant(tmp_path, f'scratch/{SCRATCH_README}')
    _commit_all(tmp_path)
    assert_scratch_never_committed(tmp_path)
    _plant(tmp_path, 'scratch/probe.py')  # the planted control: one committed one-off
    _commit_all(tmp_path)
    with pytest.raises(ScratchCommitted, match=r'scratch/probe.py') as caught:
        assert_scratch_never_committed(tmp_path)
    assert names_its_door(str(caught.value)), 'B39: the forge body names its door on a line of its own'


def test_an_untracked_scratch_file_is_visible_to_git_and_no_stray(tmp_path) -> None:
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/probe.py')
    status = launch.run(
        ['git', '-C', str(tmp_path), 'status', '--porcelain', '-uall'], capture_output=True, text=True, encoding='utf-8'
    )
    assert '?? scratch/probe.py' in status.stdout
    assert stray_refusal(tmp_path) is None


def test_the_reminder_names_each_overdue_file_and_both_exits_and_is_silent_otherwise(tmp_path, capsys) -> None:
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/fresh.py', age_days=0.5)
    assert scratch_reminder(tmp_path) is None
    payload = json.dumps({'hook_event_name': 'SessionStart', 'cwd': str(tmp_path)})
    assert main(['remind'], stdin=io.StringIO(payload)) == 0
    assert capsys.readouterr().out == ''
    _plant(tmp_path, 'scratch/old.py', age_days=4.0)
    assert main(['remind'], stdin=io.StringIO(payload)) == 0
    out = capsys.readouterr().out
    assert 'scratch/old.py' in out
    assert 'fresh.py' not in out
    assert 'src/' in out
    assert 'discard' in out


def test_list_names_entries_oldest_first_and_discard_deletes_only_scratch_one_offs(
    tmp_path, monkeypatch, capsys
) -> None:
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    _plant(tmp_path, f'scratch/{SCRATCH_README}', age_days=9.0)
    _plant(tmp_path, 'scratch/a.py', age_days=1.0)
    _plant(tmp_path, 'scratch/b.py', age_days=5.0)
    _plant(tmp_path, 'src/keep.py')
    assert main(['list']) == 0
    rows = capsys.readouterr().out.splitlines()
    assert [row.split()[-1] for row in rows] == ['scratch/b.py', 'scratch/a.py']
    with pytest.raises(ValueError, match=r'src/keep.py'):
        discard_scratch('src/keep.py', 'run-output', root=tmp_path)
    with pytest.raises(ValueError, match='README'):
        discard_scratch(f'scratch/{SCRATCH_README}', 'run-output', root=tmp_path)
    assert main(['discard', 'scratch/b.py', str(tmp_path / 'scratch' / 'a.py')]) == 2, 'one entry per discard'
    assert main(['discard', 'scratch/b.py', '--as', 'promoted']) == 0
    assert main(['discard', str(tmp_path / 'scratch' / 'a.py'), '--as', 'promoted']) == 0
    assert not (tmp_path / 'scratch/a.py').exists()
    assert not (tmp_path / 'scratch/b.py').exists()
    assert (tmp_path / 'src/keep.py').exists()
    assert main(['discard', 'src/keep.py', '--as', 'run-output']) == 2
    assert (tmp_path / 'src/keep.py').exists()


def test_discard_takes_a_bare_entry_name_and_its_refusal_names_the_accepted_forms(tmp_path, monkeypatch) -> None:
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    _plant(tmp_path, 'scratch/a.py', age_days=1.0)
    _plant(tmp_path, 'scratch/probe/run.log', age_days=1.0)
    old = (tmp_path / 'scratch/probe/run.log').stat().st_mtime
    os.utime(tmp_path / 'scratch/probe', (old, old))  # quiet, so no live session holds it
    assert main(['discard', 'a.py', '--as', 'promoted']) == 0
    assert main(['discard', 'probe', '--as', 'promoted']) == 0
    assert not (tmp_path / 'scratch/a.py').exists()
    assert not (tmp_path / 'scratch/probe').exists()
    with pytest.raises(ValueError, match=r'name the entry bare, as scratch/<entry>, or by its absolute path'):
        discard_scratch('gone.py', 'run-output', root=tmp_path)


def test_a_checkout_with_no_layout_uses_the_family_scratch(tmp_path, monkeypatch, capsys) -> None:
    """2026-11-26 (v1 #1): with no layout.toml every verb refused; the family default ``scratch/`` serves it."""
    launch.run(['git', 'init', '-q', str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    _plant(tmp_path, 'scratch/probe.py', age_days=1.0)
    assert main(['list']) == 0
    assert capsys.readouterr().out.split()[-1] == 'scratch/probe.py'
    assert main(['discard', 'scratch/probe.py', '--as', 'promoted']) == 0
    assert not (tmp_path / 'scratch/probe.py').exists()
    assert main(['bogus']) == 2


def test_a_malformed_layout_still_refuses_a_verb_naming_the_file(tmp_path, monkeypatch, capsys) -> None:
    """PLANTED CONTROL: the default covers an ABSENT layout only; a broken one is still refused by name."""
    _declare(tmp_path, 'scratch = 3\n')
    monkeypatch.chdir(tmp_path)
    assert main(['list']) == 2
    assert 'layout.toml' in capsys.readouterr().out


def _unanchored(root) -> None:
    (root / 'layout.toml').write_text('scratch_anchor = false\n', encoding='utf-8')


def test_an_unanchored_scratch_passes_only_when_nothing_under_it_is_tracked(tmp_path) -> None:
    _repo(tmp_path)
    _unanchored(tmp_path)
    assert_scratch_never_committed(tmp_path)  # (a) declared false and empty: green


def test_an_unanchored_scratch_REFUSES_a_tracked_readme_naming_the_declaration(tmp_path) -> None:
    _repo(tmp_path)
    _unanchored(tmp_path)
    _plant(tmp_path, f'scratch/{SCRATCH_README}')
    _commit_all(tmp_path)
    with pytest.raises(ScratchCommitted, match=r'(?s)scratch/README.md.*scratch_anchor = false'):
        assert_scratch_never_committed(tmp_path)  # (b)


def test_an_unanchored_scratch_REFUSES_a_tracked_one_off(tmp_path) -> None:
    _repo(tmp_path)
    _unanchored(tmp_path)
    _plant(tmp_path, 'scratch/probe.py')
    _commit_all(tmp_path)
    with pytest.raises(ScratchCommitted, match=r'scratch/probe.py'):
        assert_scratch_never_committed(tmp_path)  # (c)


def test_the_default_anchor_keeps_the_readme_and_refuses_its_absence_naming_the_declaration(tmp_path) -> None:
    _repo(tmp_path)
    assert declared_placement(tmp_path).scratch_anchor is True
    with pytest.raises(ScratchCommitted, match=r'scratch_anchor = false'):
        assert_scratch_never_committed(tmp_path)  # (e) the door: declare it unanchored, or commit the README
    _plant(tmp_path, f'scratch/{SCRATCH_README}')
    _commit_all(tmp_path)
    assert_scratch_never_committed(tmp_path)  # (d)


@pytest.mark.parametrize('value', ["'false'", '0', '[]'])
def test_a_non_bool_scratch_anchor_is_REFUSED_by_name(tmp_path, value) -> None:
    _declare(tmp_path, f'scratch_anchor = {value}\n')
    with pytest.raises(PlacementNotDeclared, match=r'scratch_anchor'):
        declared_placement(tmp_path)


def test_an_unanchored_scratch_refuses_a_staged_readme_too() -> None:
    staged = ('scratch/README.md', 'scratch/probe.py')
    assert staged_scratch(staged, scratch='scratch/', anchor=False) == ['scratch/README.md', 'scratch/probe.py']


def test_the_retired_max_age_days_is_refused_with_its_new_line(tmp_path) -> None:
    """FORMATS-MIGRATE-ONCE (user ruling 2026-11-25): ``max_age_days`` is never read; its refusal is its line."""
    _declare(tmp_path, 'max_age_days = 3.0\n')
    with pytest.raises(PlacementNotDeclared, match=r'max_age_days = 3.0 is retired.*write max_age = "3 d"'):
        declared_placement(tmp_path)


def test_each_discard_refusal_names_its_own_cause_and_door(tmp_path, monkeypatch) -> None:
    """2026-12-06 (#1660): absent, outside scratch, its README and a nested directory shared ONE generic line."""
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    _plant(tmp_path, f'scratch/{SCRATCH_README}')
    _plant(tmp_path, 'scratch/forum/deep/x.py')
    _plant(tmp_path, 'src/keep.py')
    with pytest.raises(ValueError, match=r'absent -- resolved to .*gone\.py \(relative to the checkout root') as absent:
        discard_scratch('scratch/gone.py', 'run-output', root=tmp_path)
    assert 'scratch list' in str(absent.value)
    with pytest.raises(ValueError, match=r'src/keep.py: outside scratch -- .*anything else goes through git'):
        discard_scratch('src/keep.py', 'run-output', root=tmp_path)
    with pytest.raises(ValueError, match='anchors the directory and is never discarded'):
        discard_scratch(f'scratch/{SCRATCH_README}', 'run-output', root=tmp_path)
    with pytest.raises(ValueError, match=r'below the top-level entry forum .*discard forum --as <reason>'):
        discard_scratch('scratch/forum/deep', 'run-output', root=tmp_path)
    with pytest.raises(ValueError, match=r'absent -- resolved to .*abs\.py; name the entry') as absolute:
        discard_scratch(str(tmp_path / 'scratch' / 'abs.py'), 'run-output', root=tmp_path)
    assert 'relative to the checkout root' not in str(absolute.value), 'PLANTED CONTROL: an absolute path met no root'
    assert (tmp_path / 'scratch/forum/deep/x.py').exists()
    assert (tmp_path / 'src/keep.py').exists()

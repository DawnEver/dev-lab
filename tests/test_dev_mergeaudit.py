"""A MERGE MAY NOT LOSE OR REWRITE A TEST IN SILENCE -- the three-way audit at test granularity.

The tests ARE the feature inventory, so a merge regresses a feature in exactly one way no gate can
see: the resolution deletes or rewrites the test that would have caught it. The audit computes, per
test, what a clean three-way merge would hold, and every test where the merge holds something else
must be NAMED in the merge commit with a one-line reason.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from dev_lab.dev import mergeaudit
from dev_lab.dev.mergeaudit import ALTERED, CONFLICTED, LOST, Deviation

_GIT = shutil.which('git') or 'git'

#: Every repo names its integration branch, so the fixture's root commit declares it.
DECLARED = "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n"

A = 'def test_a():\n    assert 1 == 1\n'
A2 = 'def test_a():\n    assert 1 == 2\n'
A3 = 'def test_a():\n    assert 1 == 3\n'
B = 'def test_b():\n    assert True\n'


def _fp(*sources: str) -> dict[str, str]:
    return mergeaudit.read_tests({f'tests/test_{i}.py': s.encode() for i, s in enumerate(sources)})


def _classify(base: str, ours: str, theirs: str, merged: str) -> set[Deviation]:
    trees = [_fp(*(s for s in (src,) if s)) for src in (base, ours, theirs, merged)]
    return set(mergeaudit.classify(*trees))


def test_a_clean_merge_has_no_deviation() -> None:
    assert _classify(A, A2, A, A2) == set()
    assert _classify(A, A, A2, A2) == set()
    assert _classify(A, A2, A2, A2) == set()
    assert _classify('', A, '', A) == set()


def test_a_test_one_side_added_and_the_merge_dropped_is_lost() -> None:
    assert _classify('', '', A, '') == {Deviation(LOST, 'test_a')}


def test_a_test_one_side_changed_and_the_merge_reverted_is_altered() -> None:
    assert _classify(A, A, A2, A) == {Deviation(ALTERED, 'test_a')}


def test_a_deletion_by_one_side_is_that_sides_decision_not_a_deviation() -> None:
    assert _classify(A, '', A, '') == set()
    assert _classify(A, '', A, A) == {Deviation(ALTERED, 'test_a')}


def test_both_sides_changing_one_test_differently_is_conflicted_whatever_the_merge_holds() -> None:
    assert _classify(A, A2, A3, A2) == {Deviation(CONFLICTED, 'test_a')}
    assert _classify(A, A2, '', '') == {Deviation(CONFLICTED, 'test_a')}


def test_a_test_moved_to_another_file_keeps_its_identity() -> None:
    base = {'tests/test_old.py': A.encode()}
    moved = {'tests/test_new.py': A.encode()}
    trees = [mergeaudit.read_tests(t) for t in (base, moved, base, moved)]
    assert mergeaudit.classify(*trees) == ()


def test_a_docstring_or_comment_is_prose_not_specification() -> None:
    documented = 'def test_a():\n    """Why."""\n    # note\n    assert 1 == 1\n'
    assert _fp(A) == _fp(documented)


def test_a_duplicated_name_is_keyed_by_its_path() -> None:
    tree = mergeaudit.read_tests({'tests/x/test_m.py': A.encode(), 'tests/y/test_m.py': A2.encode()})
    assert set(tree) == {'tests/x/test_m.py::test_a', 'tests/y/test_m.py::test_a'}


def test_a_method_on_a_test_class_is_a_test() -> None:
    tree = mergeaudit.read_tests({'tests/test_c.py': b'class TestC:\n    def test_m(self):\n        assert 1\n'})
    assert set(tree) == {'TestC::test_m'}


def test_an_unparsable_file_refuses_rather_than_reading_as_empty() -> None:
    with pytest.raises(mergeaudit.MergeAuditError, match=r'tests/test_bad[.]py'):
        mergeaudit.read_tests({'tests/test_bad.py': b'def test_a(:\n'})


def test_the_ledger_must_name_every_deviation_and_nothing_else() -> None:
    found = (Deviation(LOST, 'test_a'), Deviation(ALTERED, 'test_b'))
    message = 'merge: x\n\nMerge-Audit: LOST test_a -- moved into test_c\nMerge-Audit: ALTERED test_b -- newer pin\n'
    assert mergeaudit.unnamed(found, message) == ()
    assert mergeaudit.unnamed(found, 'merge: x\n\nMerge-Audit: LOST test_a -- moved\n') == (
        'ALTERED test_b: not named -- add `Merge-Audit: ALTERED test_b -- <reason>`',
    )


def test_a_ledger_line_without_a_reason_or_naming_no_deviation_is_refused() -> None:
    found = (Deviation(LOST, 'test_a'),)
    assert mergeaudit.unnamed(found, 'Merge-Audit: LOST test_a\n') == (
        'LOST test_a: not named -- add `Merge-Audit: LOST test_a -- <reason>`',
    )
    assert mergeaudit.unnamed((), 'Merge-Audit: LOST test_z -- gone\n') == (
        'LOST test_z: named, but the merge holds no such deviation -- delete the line',
    )


def _git(root: Path, *args: str) -> str:
    done = subprocess.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=True)
    return done.stdout.strip()


def _commit(root: Path, files: dict[str, str | None], message: str) -> None:
    for name, text in files.items():
        path = root / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '-m', message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'config', 'user.email', 't@t')
    _git(tmp_path, 'config', 'user.name', 't')
    _commit(tmp_path, {'tests/test_a.py': A, 'src/m.py': 'X = 1\n', 'pyproject.toml': DECLARED}, 'base')
    return tmp_path


def test_the_planted_control_a_lane_test_the_merge_dropped_is_caught_end_to_end(repo: Path) -> None:
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'src/m.py': 'X = 2\n'}, 'main moves on')
    _git(repo, 'merge', '-q', '--no-commit', 'lane')
    (repo / 'tests/test_b.py').unlink()
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-q', '-m', 'merge lane')
    head = _git(repo, 'rev-parse', 'HEAD')
    assert mergeaudit.audit(repo, head, roots=('tests',)) == (Deviation(LOST, 'test_b'),)


def test_a_clean_merge_audits_clean_end_to_end(repo: Path) -> None:
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'tests/test_a.py': A2}, 'main edits a')
    _git(repo, 'merge', '-q', '-m', 'merge lane', 'lane')
    head = _git(repo, 'rev-parse', 'HEAD')
    assert mergeaudit.audit(repo, head, roots=('tests',)) == ()


def test_an_empty_test_tree_refuses_rather_than_auditing_clean(repo: Path) -> None:
    head = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'src/m.py': 'X = 3\n'}, 'lane')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'src/n.py': 'Y = 1\n'}, 'main')
    _git(repo, 'merge', '-q', '-m', 'merge', 'lane')
    head = _git(repo, 'rev-parse', 'HEAD')
    with pytest.raises(mergeaudit.MergeAuditError, match='no test'):
        mergeaudit.audit(repo, head, roots=('nothing_here',))


def test_a_repo_that_declares_no_test_roots_has_nothing_to_audit(tmp_path: Path) -> None:
    """``test_roots = []`` is a DECLARATION (a config-only repo gated by its declared checks), not a broken scan.

    PLANTED: the same merge audited under a declared root that holds nothing still refuses (the test above).
    """
    repo = tmp_path
    _git(repo, 'init', '-q', '-b', 'main')
    _git(repo, 'config', 'user.email', 't@t')
    _git(repo, 'config', 'user.name', 't')
    _commit(repo, {'hosts/a.toml': 'x = 1\n', 'pyproject.toml': '[project]\nname = "c"\n'}, 'base')
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'src/m.py': 'X = 3\n'}, 'lane')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'src/n.py': 'Y = 1\n'}, 'main')
    _git(repo, 'merge', '-q', '-m', 'merge', 'lane')
    head = _git(repo, 'rev-parse', 'HEAD')
    assert mergeaudit.audit(repo, head, roots=()) == ()


def _pending_merge_dropping_b(repo: Path) -> None:
    """A merge in progress whose resolution deleted the lane's test -- the planted LOST."""
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'src/m.py': 'X = 2\n'}, 'main moves on')
    _git(repo, 'merge', '-q', '--no-commit', 'lane')
    (repo / 'tests/test_b.py').unlink()
    _git(repo, 'add', '-A')


def test_the_commit_msg_check_refuses_the_merge_being_committed_with_the_list_and_the_remedy(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _pending_merge_dropping_b(repo)
    monkeypatch.chdir(repo)
    message = repo / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 1
    err = capsys.readouterr().err
    assert 'LOST test_b' in err
    assert f'{mergeaudit.TRAILER}: LOST test_b -- <reason>' in err
    message.write_text(f'merge lane\n\n{mergeaudit.TRAILER}: LOST test_b -- moved upstream\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 0


def test_the_commit_msg_check_passes_a_plain_commit_without_reading_any_test(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(repo)
    monkeypatch.setattr(mergeaudit, '_audit', lambda *_a, **_k: pytest.fail('a non-merge commit was audited'))
    message = repo / 'MSG'
    message.write_text('feat: x\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 0


def test_git_runs_the_check_at_commit_time_and_refuses_an_unnamed_loss(repo: Path) -> None:
    """END TO END through git's own commit-msg hook: the merge commit is never created."""
    hook = repo / '.git' / 'hooks' / 'commit-msg'
    python = Path(sys.executable).as_posix()
    hook.write_text(f'#!/bin/sh\nexec "{python}" -m dev_lab.dev.mergeaudit "$1"\n', encoding='utf-8')
    hook.chmod(0o755)
    _pending_merge_dropping_b(repo)
    before = _git(repo, 'rev-parse', 'HEAD')
    refused = subprocess.run(
        [_GIT, '-C', str(repo), 'commit', '-q', '-m', 'merge lane'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    assert refused.returncode != 0
    assert 'LOST test_b' in refused.stderr
    assert _git(repo, 'rev-parse', 'HEAD') == before
    _git(repo, 'commit', '-q', '-m', f'merge lane\n\n{mergeaudit.TRAILER}: LOST test_b -- folded into test_a')
    assert _git(repo, 'rev-parse', 'HEAD') != before


def test_git_merge_itself_runs_the_check_on_a_clean_merge(repo: Path) -> None:
    """`git merge` that needs no resolution runs commit-msg too, and a clean merge needs no line."""
    hook = repo / '.git' / 'hooks' / 'commit-msg'
    python = Path(sys.executable).as_posix()
    seen = repo / '.git' / 'hook-ran'
    hook.write_text(
        f'#!/bin/sh\necho ran > "{seen.as_posix()}"\nexec "{python}" -m dev_lab.dev.mergeaudit "$1"\n',
        encoding='utf-8',
    )
    hook.chmod(0o755)
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'src/m.py': 'X = 2\n'}, 'main moves on')
    _git(repo, 'merge', '-q', '--no-ff', '-m', 'merge lane', 'lane')
    assert seen.is_file()
    assert _git(repo, 'log', '-1', '--format=%s') == 'merge lane'


def test_the_check_reads_its_declaration_from_the_tree_being_committed_never_the_working_tree(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-merge reads no declaration; a merge reads the INDEX tree's -- an unstaged retired key changes nothing.

    PLANTED CONTROL: the same retired key STAGED into the merge refuses, naming it.
    """
    monkeypatch.chdir(repo)
    message = repo / 'MSG'
    message.write_text('feat: x\n', encoding='utf-8')
    (repo / 'pyproject.toml').write_text('not [toml\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 0, 'a plain commit read the working-tree manifest'
    _git(repo, 'checkout', '--', 'pyproject.toml')
    _pending_merge_dropping_b(repo)
    message.write_text(f'merge lane\n\n{mergeaudit.TRAILER}: LOST test_b -- moved upstream\n', encoding='utf-8')
    (repo / 'pyproject.toml').write_text(DECLARED + 'host = "G"\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 0, 'the unstaged working-tree manifest was read'
    _git(repo, 'add', 'pyproject.toml')
    assert mergeaudit.main([str(message)]) == 1


def _criss_cross(repo: Path) -> None:
    """``main`` and ``lane`` each merge the other's tip once, then both move on: two merge bases."""
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'src/m.py': 'X = 2\n'}, 'main moves on')
    main_tip, lane_tip = _git(repo, 'rev-parse', 'main'), _git(repo, 'rev-parse', 'lane')
    _git(repo, 'merge', '-q', '-m', 'lane into main', lane_tip)
    _git(repo, 'checkout', '-q', 'lane')
    _git(repo, 'merge', '-q', '-m', 'main into lane', main_tip)
    _commit(repo, {'src/n.py': 'Y = 1\n'}, 'lane moves on')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'tests/test_c.py': 'def test_c():\n    assert 2\n'}, 'main adds c')
    assert len(_git(repo, 'merge-base', '--all', 'main', 'lane').split()) == 2


def test_a_criss_cross_merge_is_audited_and_an_unnamed_lost_test_is_still_refused(repo: Path) -> None:
    _criss_cross(repo)
    parents = [_git(repo, 'rev-parse', 'main'), _git(repo, 'rev-parse', 'lane')]
    _git(repo, 'merge', '-q', '--no-commit', 'lane')
    (repo / 'tests/test_b.py').unlink()
    _git(repo, 'add', '-A')
    tree = _git(repo, 'write-tree')
    assert mergeaudit.judge(repo, parents, tree, 'merge', roots=('tests',)) == (
        'LOST test_b: not named -- add `Merge-Audit: LOST test_b -- <reason>`',
    )
    named = 'merge\n\nMerge-Audit: LOST test_b -- retired on purpose'
    assert mergeaudit.judge(repo, parents, tree, named, roots=('tests',)) == ()


def test_a_clean_criss_cross_merge_audits_clean(repo: Path) -> None:
    _criss_cross(repo)
    _git(repo, 'merge', '-q', '-m', 'lane into main again', 'lane')
    assert mergeaudit.audit(repo, _git(repo, 'rev-parse', 'HEAD'), roots=('tests',)) == ()


def test_bases_that_disagree_on_a_test_leave_it_no_base_so_only_equal_parents_expect_a_body() -> None:
    assert mergeaudit.common_base([_fp(A), _fp(A)]) == _fp(A)
    base = mergeaudit.common_base([_fp(A), _fp(A2)])
    assert mergeaudit.classify(base, _fp(A), _fp(A), _fp(A)) == ()
    assert mergeaudit.classify(base, _fp(A), _fp(A3), _fp(A)) == (Deviation(CONFLICTED, 'test_a'),)
    assert mergeaudit.classify(base, _fp(A), _fp(A), _fp()) == (Deviation(LOST, 'test_a'),)


@pytest.mark.parametrize(
    ('trailer', 'code'),
    [('Break-Glass: forge down, auto-merge broken\n', 0), ('Break-Glass:\n', 1), ('Break-Glass:   \n', 1), ('', 0)],
)
def test_the_commit_msg_check_accepts_a_break_glass_reason_and_refuses_an_empty_one(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], trailer: str, code: int
) -> None:
    """Break-glass at commit-msg: a reason is accepted, an empty one refused (PLANTED: no trailer at all)."""
    monkeypatch.chdir(repo)
    message = repo / 'MSG'
    message.write_text(f'fix: x\n\n{trailer}', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == code
    assert ('Break-Glass' in capsys.readouterr().err) == bool(code)


def _blobless_clone(origin: Path, into: Path) -> Path:
    _git(origin, 'config', 'uploadpack.allowFilter', 'true')
    _git(origin, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
    subprocess.run([_GIT, 'clone', '-q', '--no-checkout', '--filter=blob:none', origin.as_uri(), str(into)], check=True)
    return into


def test_a_blobless_clone_fetches_the_audited_blobs_before_reading_them(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every blob the audit reads is in the clone before ``cat-file --batch`` reads it.

    merge.yml's checkout is blobless, and ``cat-file --batch`` over missing blobs fetches them one round trip each
    (a consumer repo's merge.yml audit timed out at 120 s, 2026-11-03).
    """
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'tests/test_a.py': A2}, 'main edits a')
    _git(repo, 'merge', '-q', '-m', 'merge lane', 'lane')
    head = _git(repo, 'rev-parse', 'HEAD')
    clone = _blobless_clone(repo, tmp_path_factory.mktemp('blobless') / 'clone')
    run = mergeaudit._door.run
    absent: list[str] = []

    def guarded(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:  # noqa: ANN401 -- subprocess keywords, passed through
        if argv[3:5] == ['cat-file', '--batch']:
            check = subprocess.run(
                [_GIT, '-C', str(clone), 'cat-file', '--batch-check'],
                input=kwargs['input'], capture_output=True, check=True, env={**os.environ, 'GIT_NO_LAZY_FETCH': '1'},
            )  # fmt: skip
            absent.extend(line for line in check.stdout.decode().splitlines() if line.endswith('missing'))
        return run(argv, **kwargs)

    monkeypatch.setattr(mergeaudit._door, 'run', guarded)
    assert mergeaudit.audit(clone, head, roots=('tests',)) == ()
    assert absent == []


def _merged_lane(repo: Path) -> str:
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'tests/test_a.py': A2}, 'main edits a')
    _git(repo, 'merge', '-q', '-m', 'merge lane', 'lane')
    return _git(repo, 'rev-parse', 'HEAD')


def test_a_fetch_that_fails_is_the_audits_refusal_not_a_crash(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A blobless clone whose origin is gone: the audit's callers catch MergeAuditError only."""
    head = _merged_lane(repo)
    clone = _blobless_clone(repo, tmp_path_factory.mktemp('gone') / 'clone')
    _git(clone, 'remote', 'set-url', 'origin', (tmp_path_factory.mktemp('nowhere') / 'none.git').as_uri())
    with pytest.raises(mergeaudit.MergeAuditError, match='fetch'):
        mergeaudit.audit(clone, head, roots=('tests',))


def test_a_hand_resolved_merge_in_a_blobless_clone_fetches_only_what_is_missing(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The resolution's blob exists only locally: a forge refuses a want it does not hold, so it is never asked.

    ``tests/test_b.py`` changes on main alone, so the merge never reads its base blob: that one is missing.
    """
    _commit(repo, {'tests/test_b.py': B}, 'base adds b')
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_a.py': A3}, 'lane edits a')
    _git(repo, 'checkout', '-q', 'main')
    _commit(
        repo, {'tests/test_a.py': A2, 'tests/test_b.py': B + '\n\ndef test_c():\n    assert 2\n'}, 'main edits a, b'
    )
    clone = _blobless_clone(repo, tmp_path_factory.mktemp('resolve') / 'clone')
    _git(clone, 'config', 'user.email', 't@t')
    _git(clone, 'config', 'user.name', 't')
    _git(clone, 'checkout', '-q', 'main')
    subprocess.run([_GIT, '-C', str(clone), 'merge', '-q', 'origin/lane'], capture_output=True, check=False)
    (clone / 'tests/test_a.py').write_text('def test_a():\n    assert 1 == 4\n', encoding='utf-8')
    _git(clone, 'add', 'tests/test_a.py')
    local = _git(clone, 'rev-parse', ':tests/test_a.py')
    run = mergeaudit._door.run
    wanted: list[str] = []

    def spy(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:  # noqa: ANN401 -- subprocess keywords, passed through
        if 'fetch' in argv:
            wanted.extend(argv)
        return run(argv, **kwargs)

    monkeypatch.setattr(mergeaudit._door, 'run', spy)
    problems = mergeaudit.pending(clone, 'merge lane\n')
    assert wanted, "the parents' blobs are missing, so some are fetched"
    assert local not in wanted
    assert problems
    assert all('test_a' in line for line in problems)


def test_the_audit_reads_each_distinct_blob_once_with_a_timeout_scaled_to_their_count(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four trees share most test blobs: one ``cat-file --batch`` reads the distinct ones, its budget their count."""
    _git(repo, 'checkout', '-q', '-b', 'lane')
    _commit(repo, {'tests/test_b.py': B}, 'lane adds b')
    _git(repo, 'checkout', '-q', 'main')
    _commit(repo, {'src/m.py': 'X = 2\n'}, 'main moves on')
    _git(repo, 'merge', '-q', '-m', 'merge lane', 'lane')
    head = _git(repo, 'rev-parse', 'HEAD')
    batches, real = [], mergeaudit._door.run

    def spy(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:  # noqa: ANN401 -- subprocess keywords, passed through
        if 'cat-file' in argv:
            batches.append((kwargs['input'].decode().split(), kwargs['timeout']))
        return real(argv, **kwargs)

    monkeypatch.setattr(mergeaudit._door, 'run', spy)
    assert mergeaudit.audit(repo, head, roots=('tests',)) == ()
    [(asked, timeout)] = batches
    assert sorted(asked) == sorted({*asked}), 'a blob shared by several trees is read once'
    assert len(asked) == 2, 'test_a and test_b, whatever four trees hold them'
    assert timeout == mergeaudit.batch_timeout(2) < mergeaudit.batch_timeout(100_000)


def test_a_git_that_times_out_is_the_audits_refusal_naming_its_limit(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(argv: list[str], **kwargs: Any) -> None:  # noqa: ANN401 -- subprocess keywords, passed through
        raise subprocess.TimeoutExpired(argv, kwargs['timeout'])

    monkeypatch.setattr(mergeaudit._door, 'run', slow)
    with pytest.raises(mergeaudit.MergeAuditError, match=r'git cat-file --batch timed out after \d+ s'):
        mergeaudit._git(repo, 'cat-file', '--batch', data=b'', timeout=7)


def test_the_refusal_ends_with_ready_to_paste_trailers_that_pass_once_reasoned(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _pending_merge_dropping_b(repo)
    monkeypatch.chdir(repo)
    message = repo / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 1
    _, marker, block = capsys.readouterr().err.partition(mergeaudit.PASTE_HEADER)
    assert marker
    pasted = block.strip().splitlines()
    assert pasted == [f'{mergeaudit.TRAILER}: LOST test_b -- <reason>']
    filled = [line.replace('<reason>', 'moved upstream') for line in pasted]
    message.write_text('merge lane\n\n' + '\n'.join(filled) + '\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 0


def _failing_batch(monkeypatch: pytest.MonkeyPatch, failures: int) -> list[int]:
    """Make the first *failures* ``cat-file --batch`` calls fail as git would; the calls are counted."""
    calls, real = [], mergeaudit._door.run

    def flaky(argv: list[str], **kwargs: Any) -> Any:  # noqa: ANN401 -- subprocess keywords, passed through
        if 'cat-file' in argv and '--batch' in argv:
            calls.append(1)
            if len(calls) <= failures:
                return subprocess.CompletedProcess(argv, 128, b'', b'fatal: planted batch failure')
        return real(argv, **kwargs)

    monkeypatch.setattr(mergeaudit._door, 'run', flaky)
    return calls


def test_a_batch_read_that_fails_once_is_retried(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _pending_merge_dropping_b(repo)
    monkeypatch.chdir(repo)
    calls = _failing_batch(monkeypatch, 1)
    message = repo / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 1
    assert len(calls) == 2
    assert 'LOST test_b' in capsys.readouterr().err, 'the retry judged the merge'


def test_a_batch_read_that_fails_twice_names_the_audit_as_the_cause_and_the_door(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _pending_merge_dropping_b(repo)
    monkeypatch.chdir(repo)
    calls = _failing_batch(monkeypatch, 2)
    message = repo / 'MSG'
    message.write_text('merge lane\n', encoding='utf-8')
    assert mergeaudit.main([str(message)]) == 1
    err = capsys.readouterr().err
    assert len(calls) == 2
    assert 'the audit could not read' in err, err
    assert 'planted batch failure' in err, err
    assert 'Door: rerun the commit' in err, err
    assert 'lost or rewrote tests' not in err, 'its own failure is never blamed on the merge'

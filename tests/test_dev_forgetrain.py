"""THE TRAIN: ``forge train build`` composes one branch from N member PRs on origin's integration branch.

Driven over REAL git repositories (a bare origin and a clone, :mod:`_branch_repos`); the worktree maker, the freeze
receipt check and the D327 gate's runner are the injected seams, so no venv is built and no test suite is run.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git

from dev_lab.dev._forgetrain_model import Train, TrainRefused, train_show, train_tree
from dev_lab.dev.forgetrain import main, train_build
from dev_lab.dev.mergeresolution import judge

_FREEZE = "[tool.dev_lab.freeze]\nrepo = 'demo'\n"
_TRAIN = "[tool.dev_lab.train]\nrecords = 'schema/records.toml'\nfrozen_tests = ['tests/runtime']\n"
_OID = 'a' * 40


def _make(root: Path, name: str, branch: str, base: str) -> str:
    tree = train_tree(root, name.removeprefix('train-'))
    run_git(root, 'worktree', 'add', '-q', '-b', branch, str(tree), base)
    run_git(tree, 'config', 'user.name', 't')
    run_git(tree, 'config', 'user.email', 't@t')
    return f'made     {tree}'


def _no_receipt_check(_tree: Path) -> None:
    """The freeze is judged by :func:`dev_lab.dev.frozen.check`; these tests plant no consent receipt."""


def _ran_none(_command: Sequence[str], _cwd: Path) -> int:
    return 0


def _build(
    work: Path,
    members: list[tuple[int, str]],
    *,
    resolutions: Mapping[str, str] | None = None,
    frozen_batch: bool = False,
    check: Callable[[Path], None] = _no_receipt_check,
    run: Callable[[Sequence[str], Path], int] = _ran_none,
) -> Train:
    return train_build(
        work,
        't1',
        members,
        task='demo',
        resolutions=resolutions or {},
        frozen_batch=frozen_batch,
        run=run,
        make=_make,
        check=check,
    )


def _declare(work: Path, text: str, files: dict[str, str]) -> None:
    """Commit *text* appended to pyproject plus *files* on origin's integration (and main)."""
    run_git(work, 'checkout', '-q', '-B', 'seed', 'origin/integrate/main')
    pyproject = work / 'pyproject.toml'
    pyproject.write_text(pyproject.read_text(encoding='utf-8') + text, encoding='utf-8')
    for name, body in files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(body, encoding='utf-8')
    run_git(work, 'add', '-A')
    run_git(work, 'commit', '-q', '--no-verify', '-m', 'declare')
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:integrate/main', 'HEAD:main')
    run_git(work, 'fetch', '-q', 'origin')


def test_members_merge_no_ff_and_are_read_back_from_their_subjects(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    one = advance(work, 'pr/demo/a', 'a.txt', 'a\n')
    two = advance(work, 'pr/demo/b', 'b.txt', 'b\n')
    _build(work, [(41, 'pr/demo/a'), (45, 'pr/demo/b')])
    train = train_show(work, 't1')
    assert [(m.number, m.branch, m.head) for m in train.members] == [(41, 'pr/demo/a', one), (45, 'pr/demo/b', two)]
    assert train.branch == 'pr/demo/train-t1'
    assert train.integration == 'integrate/main', 'the integration is the declared one'
    assert sorted(train.touched) == ['a.txt', 'b.txt']
    again = train_build(work, 't1', [(41, 'pr/demo/a')], task='demo', resolutions={}, make=_make)
    assert len(again.members) == 2, 'a member already in the train is skipped on a re-run'


def test_undeclared_conflict_refused_with_grounds(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    advance(work, 'pr/demo/a', 'mesh.toml', 'a\n')
    advance(work, 'pr/demo/b', 'mesh.toml', 'b\n')
    with pytest.raises(TrainRefused) as refused:
        _build(work, [(441, 'pr/demo/a'), (445, 'pr/demo/b')])
    said = str(refused.value)
    assert '#445 conflicts in mesh.toml with no declared resolution' in said
    assert 'Door: --resolve mesh.toml=<class>:<why>' in said
    assert 'newer-structure' in said, 'the refusal names the classes (GROUNDS)'
    tree = train_tree(work, 't1')
    with pytest.raises(subprocess.CalledProcessError):
        git_out(tree, 'rev-parse', '--verify', '--quiet', 'MERGE_HEAD')


def test_resolution_written_in_mergeresolution_grammar(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    advance(work, 'pr/demo/a', 'mesh.toml', 'a\n')
    advance(work, 'pr/demo/b', 'mesh.toml', 'b\n')
    resolutions = {'mesh.toml': 'mesh.toml: both-needed -- both sides carry live rows'}
    members = [(441, 'pr/demo/a'), (445, 'pr/demo/b')]
    with pytest.raises(TrainRefused, match='#445 stopped for its declared resolutions'):
        _build(work, members, resolutions=resolutions)
    tree = train_tree(work, 't1')
    (tree / 'mesh.toml').write_text('a\nb\n', encoding='utf-8')
    run_git(tree, 'add', 'mesh.toml')
    _build(work, members, resolutions=resolutions)
    message = git_out(tree, 'log', '-1', '--format=%B')
    assert 'mesh.toml: both-needed -- both sides carry live rows' in message
    assert judge(tree, git_out(tree, 'log', '-1', '--format=%P').split(), message) == ()
    assert train_show(work, 't1').members[1].resolved == ('mesh.toml: both-needed -- both sides carry live rows',)


def test_guard_reads_freeze_toml_not_a_list(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    planted = 'planted/new_key.toml'  # in no literal anywhere: only freeze.toml names it
    freeze = f'[frozen]\n"freeze.toml" = "self"\n"{planted}" = "{_OID}"\n'
    _declare(work, _FREEZE, {'freeze.toml': freeze, planted: 'x\n'})
    advance(work, 'pr/demo/a', planted, 'changed\n')
    with pytest.raises(TrainRefused) as refused:
        _build(work, [(441, 'pr/demo/a')])
    assert f'{planted} frozen in freeze.toml' in str(refused.value)
    assert 'Door: build a frozen batch with --frozen' in str(refused.value)


def test_freeze_change_needs_the_receipt(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    _declare(work, _FREEZE, {'freeze.toml': '[frozen]\n"freeze.toml" = "self"\n'})
    advance(work, 'pr/demo/a', 'freeze.toml', '[frozen]\n"freeze.toml" = "self"\n# drafted\n')

    def refuse(_tree: Path) -> None:
        msg = 'USER-FROZEN-FILES: no receipt'
        raise AssertionError(msg)

    with pytest.raises(TrainRefused, match='USER-FROZEN-FILES: no receipt'):
        _build(work, [(441, 'pr/demo/a')], check=refuse)


def _frozen_repo(tmp_path: Path, records: str) -> Path:
    _, work = clone_pair(tmp_path)
    freeze = f'[frozen]\n"freeze.toml" = "self"\n"schema/solve_result.toml" = "{_OID}"\n'
    files = {
        'freeze.toml': freeze,
        'schema/solve_result.toml': 'v1\n',
        'schema/records.toml': records,
        'rust/Cargo.toml': '[workspace]\nmembers = []\n',
    }
    _declare(work, _FREEZE + _TRAIN, files)
    advance(work, 'pr/demo/a', 'schema/solve_result.toml', 'v2\n')
    return work


def test_record_without_producer_declaration_refused(tmp_path: Path) -> None:
    work = _frozen_repo(tmp_path, '[record.mesh]\nproducers = ["tests/mesh"]\n')
    with pytest.raises(TrainRefused) as refused:
        _build(work, [(441, 'pr/demo/a')], frozen_batch=True)
    said = str(refused.value)
    assert 'schema/solve_result changed and declares no producers (D327)' in said
    assert 'Door: add [record.solve_result] producers' in said


def test_frozen_batch_without_workspace_cargo_refused(tmp_path: Path) -> None:
    records = '[record.solve_result]\nproducers = ["tests/p"]\nconsumers = ["tests/c"]\n'
    work = _frozen_repo(tmp_path, records)
    ran: list[tuple[list[str], Path]] = []
    cargo_fails = [True]

    def run(command: Sequence[str], cwd: Path) -> int:
        ran.append((list(command), cwd))
        return 1 if cargo_fails[0] and 'cargo' in Path(command[0]).name else 0

    with pytest.raises(TrainRefused, match=r'test --workspace` failed .* \(D327\)'):
        _build(work, [(441, 'pr/demo/a')], frozen_batch=True, run=run)
    assert ran[0][1] == train_tree(work, 't1') / 'rust', 'the workspace cargo runs where its manifest is'
    ran.clear()
    cargo_fails[0] = False
    _build(work, [(441, 'pr/demo/a')], frozen_batch=True, run=run)
    verify = ran[-1][0]
    assert verify[-4:] == ['--', 'tests/c', 'tests/p', 'tests/runtime'], 'producers, consumers and declared tests run'


def test_cli_refuses_naming_the_door(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, work = clone_pair(tmp_path)
    assert main(['show', 'absent'], cwd=work) == 2
    assert 'Door: python -m dev_lab.dev.forge train build absent' in capsys.readouterr().err
    assert main(['build', 't1', '--task', 'demo', '--pr', '7=pr/demo/x', '--resolve', 'f=bogus:y'], cwd=work) == 2
    assert 'with a class of' in capsys.readouterr().err

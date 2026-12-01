"""``forge train land``: publish a built train, merge its PR into the DECLARED integration, close and prune at landing.

The train is built over REAL git repositories; the forge doors (:class:`~dev_lab.dev.integrate.LandDoors`) are
fakes whose ``merge`` lands by a plain push to the bare origin, so the landing check reads real refs.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git

from dev_lab.dev.forgetrain import LandDoors, land, main, reclaim_local, train_body
from dev_lab.dev.trainbuild import Train, TrainRefused, train_build, train_show, train_tree
from dev_lab.dev.venvcurrent import link_env
from dev_lab.dev.venvpointer import POINTER


def _make(root: Path, name: str, branch: str, base: str) -> str:
    tree = train_tree(root, name.removeprefix('train-'))
    run_git(root, 'worktree', 'add', '-q', '-b', branch, str(tree), base)
    return f'made     {tree}'


def _built(tmp_path: Path) -> Path:
    _, work = clone_pair(tmp_path)
    advance(work, 'pr/demo/a', 'a.txt', 'a\n')
    advance(work, 'pr/demo/b', 'b.txt', 'b\n')
    train_build(work, 't1', [(41, 'pr/demo/a'), (45, 'pr/demo/b')], task='demo', resolutions={}, make=_make)
    return work


class _Forge:
    """Records each door call; ``merge`` pushes the train head onto origin's integration when *lands*."""

    def __init__(self, work: Path, *, lands: bool = True, refuse_delete: Sequence[str] = ()) -> None:
        self.work, self.lands, self.refuse_delete = work, lands, set(refuse_delete)
        self.calls: list[tuple[str, object]] = []
        self.said: list[str] = []
        self.opened: list[tuple[str, str, str, str]] = []

    def doors(self, *, prune_merged: bool = True) -> LandDoors:
        tree = train_tree(self.work, 't1')

        def push(at: Path, branch: str) -> str:
            run_git(at, 'push', '-q', '--no-verify', 'origin', f'HEAD:refs/heads/{branch}')
            self.calls.append(('push', branch))
            return ''

        def open_pr(head: str, base: str, title: str, body: str) -> int:
            self.calls.append(('open', head))
            self.opened.append((head, base, title, body))
            return 99

        def merge(number: int, reason: str) -> str:
            self.calls.append(('merge', (number, reason)))
            if self.lands:
                run_git(tree, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/integrate/main')
            return 'merged' if self.lands else 'pending: checks'

        def close(numbers: Sequence[int], via: int) -> int:
            self.calls.append(('close', (*numbers, via)))
            return 0

        def reclaim(train: Train, head: str) -> int:
            self.calls.append(('reclaim', (train.name, head)))
            return 0

        def delete(branches: Sequence[str]) -> int:
            self.calls.append(('delete', tuple(branches)))
            for branch in self.refuse_delete & set(branches):
                self.said.append(f'{branch}: refused -- 1 commit held nowhere else')
            return 1 if self.refuse_delete & set(branches) else 0

        return LandDoors(
            push=push,
            pull_of=lambda _branch: None,
            open_pr=open_pr,
            merge=merge,
            fetch=lambda at: run_git(at, 'fetch', '-q', 'origin'),
            close_landed=close,
            delete=delete,
            prune_merged=prune_merged,
            reclaim=reclaim,
        )

    def named(self, verb: str) -> list[object]:
        return [args for name, args in self.calls if name == verb]


def test_land_deletes_member_branches_after_close(tmp_path: Path) -> None:
    work = _built(tmp_path)
    forge = _Forge(work)
    expected = train_body(train_show(work, 't1'))
    assert land(work, 't1', forge.doors(), say=forge.said.append) == 0
    head, base, title, body = forge.opened[0]
    assert (head, base) == ('pr/demo/train-t1', 'integrate/main'), 'the PR targets the declared integration'
    assert '#41' in title
    assert '#45' in title
    assert body == expected
    assert [name for name, _ in forge.calls] == ['push', 'open', 'merge', 'close', 'delete', 'reclaim']
    assert forge.named('close') == [(41, 45, 99)], 'each member closes "landed via #99", the train PR'
    assert forge.named('delete') == [('pr/demo/a', 'pr/demo/b', 'pr/demo/train-t1')]
    assert git_out(work, 'rev-parse', 'origin/integrate/main') == git_out(train_tree(work, 't1'), 'rev-parse', 'HEAD')


def test_land_leaves_branch_with_unlanded_commits_named(tmp_path: Path) -> None:
    work = _built(tmp_path)
    forge = _Forge(work, refuse_delete=['pr/demo/b'])
    assert land(work, 't1', forge.doors(), say=forge.said.append) == 1
    assert 'pr/demo/b: refused -- 1 commit held nowhere else' in forge.said


def test_land_waits_while_the_pr_is_not_merged(tmp_path: Path) -> None:
    work = _built(tmp_path)
    forge = _Forge(work, lands=False)
    assert land(work, 't1', forge.doors(), say=forge.said.append) == 3
    assert not forge.named('close'), 'nothing is closed or deleted before the train is on integration'
    assert any('nothing closed; re-run' in line for line in forge.said)


def test_land_keeps_branches_where_prune_merged_is_not_declared(tmp_path: Path) -> None:
    work = _built(tmp_path)
    forge = _Forge(work)
    assert land(work, 't1', forge.doors(prune_merged=False), say=forge.said.append) == 0
    assert not forge.named('delete')
    assert any('prune_merged = true (D324)' in line for line in forge.said)
    assert forge.named('reclaim'), 'the local tree is reclaimed even where origin branches are kept'


def test_land_refuses_an_unbuilt_train_naming_the_build(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    tree = str(train_tree(work, 't1'))
    run_git(work, 'worktree', 'add', '-q', '-b', 'pr/demo/train-t1', tree, 'origin/integrate/main')
    with pytest.raises(TrainRefused, match=re.escape('Door: python -m dev_lab.dev.forge train build t1')):
        land(work, 't1', _Forge(work).doors())


def test_breakglass_needs_its_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    work = _built(tmp_path)
    assert main(['land', 't1', '--breakglass'], cwd=work, doors=_Forge(work).doors()) == 2
    assert '--breakglass and --reason' in capsys.readouterr().err
    forge = _Forge(work)
    assert main(['land', 't1', '--breakglass', '--reason', 'outage'], cwd=work, doors=forge.doors()) == 0
    assert forge.named('merge') == [(99, 'outage')]


def test_reclaim_local_removes_the_landed_tree_and_its_branch(tmp_path: Path) -> None:
    """The worktrees door takes the landed train's tree; its local branch goes pinned at the landed head."""
    work = _built(tmp_path)
    train = train_show(work, 't1')
    head = git_out(train.tree, 'rev-parse', 'HEAD')
    said: list[str] = []
    assert reclaim_local(work, train, head, say=said.append) == 0, said
    assert not train.tree.exists()
    assert not git_out(work, 'branch', '--list', train.branch), said


def test_reclaim_local_keeps_a_branch_that_moved(tmp_path: Path) -> None:
    work = _built(tmp_path)
    train = train_show(work, 't1')
    said: list[str] = []
    assert reclaim_local(work, train, git_out(work, 'rev-parse', 'origin/main'), say=said.append) == 1
    assert git_out(work, 'branch', '--list', train.branch), 'a branch not at the landed head is never deleted'
    assert any('no longer points at the landed head' in line for line in said), said


def test_reclaim_local_unlinks_a_reused_venv_and_never_touches_the_donor(tmp_path: Path) -> None:
    work = _built(tmp_path)
    train = train_show(work, 't1')
    env = tmp_path / 'donor-env'
    (env / 'kept.txt').parent.mkdir()
    (env / 'kept.txt').write_text('donor\n', encoding='utf-8')
    link_env(train.tree / POINTER, env)
    said: list[str] = []
    assert reclaim_local(work, train, git_out(train.tree, 'rev-parse', 'HEAD'), say=said.append) == 0, said
    assert not train.tree.exists()
    assert (env / 'kept.txt').read_text(encoding='utf-8') == 'donor\n', 'the donor environment is untouched'


def test_an_empty_train_pr_number_is_refused_and_closes_nothing(tmp_path: Path) -> None:
    """v1 #1 66050: the train parsed an EMPTY PR number and closed its members before the merge ran."""
    work = _built(tmp_path)
    forge = _Forge(work)
    doors = forge.doors()
    planted = LandDoors(**{**doors.__dict__, 'open_pr': lambda *_a: None})  # type: ignore[arg-type]
    with pytest.raises(TrainRefused, match='named no train PR number'):
        land(work, 't1', planted, say=forge.said.append)
    assert not forge.named('merge')
    assert not forge.named('close')


def test_a_failed_landing_closes_no_member(tmp_path: Path) -> None:
    work = _built(tmp_path)
    forge = _Forge(work, lands=False)
    assert land(work, 't1', forge.doors(), say=forge.said.append) == 3
    assert forge.named('merge'), 'the landing was asked'
    assert not forge.named('close'), 'no member closes unless its head is an ancestor of origin integration'
    assert not forge.named('delete')

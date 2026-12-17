"""FOLDS-CLEANED-AT-LANDING: a landing task PR closes and deletes what it folds, in the same landing.

User ruling 2026-12-06. Real git (a bare ``origin``, a clone, the real fetch and leased ``push --delete``) and the
stateful fake forge. PLANTED CONTROLS beside the folds that go: a named PR whose content is not on integration, a
rescue branch of the task, and a refused PR of another task nobody names all stay.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev._branch_sweep import fold_list
from dev_lab.dev.branchdelete import landed, push_delete
from dev_lab.dev.deletejudge import judge
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.landingfolds import EVENT, clean_after_landing
from dev_lab.dev.lanepolicy import load_policy

_MANIFEST = """[project]
name = "planted"
version = "0"

[tool.dev_lab.branchset]
trunk = "main"
ephemeral = ["pr/*"]

[tool.dev_lab.integrator]
integration = "integrate/main"
"""


def _on_origin(work: Path, branch: str) -> bool:
    return bool(git_out(work, 'ls-remote', '--heads', 'origin', branch))


def _land(work: Path, *branches: str) -> str:
    """Merge *branches* into origin's integration (one merge commit each); the new integration tip."""
    run_git(work, 'checkout', '-q', '-B', 'tmp-land', 'origin/integrate/main')
    for branch in branches:
        run_git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'merge', '-q', '--no-ff', '--no-verify',
                '-m', f'land {branch}', f'origin/{branch}')  # fmt: skip
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/integrate/main')
    run_git(work, 'fetch', '-q', 'origin')
    run_git(work, 'checkout', '-q', '--detach', 'origin/main')
    return git_out(work, 'rev-parse', 'origin/integrate/main')


def _clean(
    work: Path, forge: StateForge, number: int, landed_as: str, *, push: Callable[[Path, str, str], str] = push_delete
) -> tuple[str, list[str]]:
    said: list[str] = []
    line = clean_after_landing(
        work, forge, number, policy=load_policy(work), landed_as=landed_as,
        ephemeral=lambda name: name.startswith('pr/'), session='s', say=said.append, fetch=fetch_origin,
        push=push,
    )  # fmt: skip
    return line, said


def _world(tmp_path: Path) -> tuple[Path, StateForge, dict[str, int], str]:
    _, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    forge = StateForge()
    shas = {
        'pr/t/part': advance(work, 'pr/t/part', 'part.txt', 'p\n'),
        'pr/o/named': advance(work, 'pr/o/named', 'named.txt', 'n\n'),
        'pr/o/unlanded': advance(work, 'pr/o/unlanded', 'away.txt', 'a\n'),
        'pr/z/refused': advance(work, 'pr/z/refused', 'z.txt', 'z\n'),
        'pr/t/rescue-x': advance(work, 'pr/t/rescue-x', 'r.txt', 'r\n'),
    }
    numbers = {head: forge.add_pull(head, 'integrate/main', sha=sha) for head, sha in shas.items()}
    for head in ('pr/o/named', 'pr/z/refused'):
        forge.pulls[numbers[head]] |= {'state': 'closed', 'merged': False}
    run_git(work, 'checkout', '-q', '-B', 'tmp-task', 'origin/integrate/main')
    for head in ('pr/t/part', 'pr/o/named', 'pr/z/refused', 'pr/t/rescue-x'):
        run_git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'merge', '-q', '--no-verify', '-m', head,
                f'origin/{head}')  # fmt: skip
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/pr/t/integration')
    run_git(work, 'fetch', '-q', 'origin')
    task_sha = git_out(work, 'rev-parse', 'origin/pr/t/integration')
    body = f'the task\n\nFolds: #{numbers["pr/o/named"]}, #{numbers["pr/o/unlanded"]}\n'
    task = forge.add_pull('pr/t/integration', 'integrate/main', sha=task_sha, body=body)
    landed_as = _land(work, 'pr/t/integration')
    forge.pulls[task] |= {'state': 'closed', 'merged': True, 'merge_commit_sha': landed_as}
    return work, forge, numbers | {'task': task}, landed_as


def test_a_landing_closes_and_deletes_every_fold_on_integration_and_nothing_else(tmp_path: Path) -> None:
    work, forge, numbers, landed_as = _world(tmp_path)
    line, said = _clean(work, forge, numbers['task'], landed_as)
    assert forge.pulls[numbers['pr/t/part']]['state'] == 'closed', said
    [closing] = [c['body'] for c in forge.comments[numbers['pr/t/part']]]
    assert f'folded into #{numbers["task"]} (landed as {landed_as[:12]})' in closing
    for gone in ('pr/t/part', 'pr/o/named'):
        assert not _on_origin(work, gone), (gone, said)
    assert _on_origin(work, 'pr/t/integration'), 'the task head outlives its landing (D103/D558)'
    assert _on_origin(work, 'pr/o/unlanded'), 'PLANTED CONTROL: named, but its content is not on integration'
    assert forge.pulls[numbers['pr/o/unlanded']]['state'] == 'open'
    assert _on_origin(work, 'pr/t/rescue-x'), 'PLANTED CONTROL: a rescue branch (D533) is never cleaned away'
    assert _on_origin(work, 'pr/z/refused'), 'PLANTED CONTROL: a refusal nobody folds stays'
    report = '\n'.join(c['body'] for c in forge.comments[numbers['task']])
    assert 'pr/o/unlanded: named but not folded' in report, report
    assert 'Door:' in report, report
    [record] = [json.loads(one) for one in said if EVENT in one]
    assert sorted(record['deleted']) == ['pr/o/named', 'pr/t/part']
    assert 'not cleaned' in line, line


def test_a_cleanup_that_fails_is_said_on_the_pr_and_never_raises(tmp_path: Path) -> None:
    work, forge, numbers, landed_as = _world(tmp_path)
    line, _ = _clean(work, forge, numbers['task'], landed_as, push=lambda _r, _b, _s: 'the forge refused the delete')
    assert _on_origin(work, 'pr/t/part'), 'nothing deleted'
    report = '\n'.join(c['body'] for c in forge.comments[numbers['task']])
    assert 'the delete failed: the forge refused the delete' in report, report

    def broken(_root: Path) -> None:
        unreachable = 'origin unreachable'
        raise OSError(unreachable)

    said: list[str] = []
    line = clean_after_landing(
        work, forge, numbers['task'], policy=load_policy(work), landed_as=landed_as, ephemeral=lambda _n: True,
        session='s', say=said.append, fetch=broken,
    )  # fmt: skip
    assert line.startswith('folds NOT cleaned -- OSError: origin unreachable'), line
    assert 'merge stands' in line, line


def test_the_fold_list_is_read_from_folds_lines_only() -> None:
    assert fold_list('x #9\nFolds: #12, #34\nfolds #5\nunfolds #6') == {12, 34, 5}
    assert fold_list('') == frozenset()


def test_a_branch_a_merged_re_land_supersedes_is_pruned_without_the_users_words(tmp_path: Path) -> None:
    """D217 (a): a MERGED PR body's ``Supersedes: <branch>`` line lands the branch; the record names ``#N``.

    PLANTED CONTROL: a branch only an UNMERGED PR's body says it supersedes stays.
    """
    work, forge, numbers, landed_as = _world(tmp_path)
    advance(work, 'pr/o/old', 'old.txt', 'the first try\n')
    advance(work, 'pr/o/kept', 'kept.txt', 'not re-landed\n')
    forge.add_pull('pr/o/again', 'integrate/main', body='Supersedes: pr/o/kept\n')
    forge.pulls[numbers['task']]['body'] += 'Supersedes: pr/o/old\nSupersedes: pr/o/kept-not-a-branch\n'
    _, said = _clean(work, forge, numbers['task'], landed_as)
    assert not _on_origin(work, 'pr/o/old'), said
    [record] = [json.loads(one) for one in said if '"pr/o/old"' in one and 'container' in one]
    assert record['container'] == f'superseded by #{numbers["task"]}', record
    assert _on_origin(work, 'pr/o/kept'), 'PLANTED CONTROL: no MERGED PR supersedes it'


def test_a_branch_whose_every_patch_is_on_the_trunk_is_landed(tmp_path: Path) -> None:
    """D217 (b): every own commit patch-equivalent on the trunk (``git cherry`` all ``-``) is landed, said so.

    The re-land cherry-picked the commit and integration later moved the same file on, so neither ancestry nor
    content holds it. PLANTED CONTROL: a branch with one patch the trunk lacks stays refused.
    """
    _, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    picked = advance(work, 'pr/o/picked', 'pick.txt', 'one\n')
    advance(work, 'pr/o/partial', 'pick.txt', 'one\n', 'its own pick')  # else, in 1 s, the very commit picked
    advance(work, 'pr/o/partial', 'extra.txt', 'only here\n')
    advance(work, 'integrate/main', 'other.txt', 'the trunk moved first\n')  # else the pick may be the same commit
    run_git(work, 'checkout', '-q', '-B', 'tmp-reland', 'origin/integrate/main')
    run_git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'cherry-pick', picked)
    (work / 'pick.txt').write_text('one\ntwo\n', encoding='utf-8')
    run_git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-am', 'moved on')
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/integrate/main')
    run_git(work, 'fetch', '-q', 'origin')
    policy = load_policy(work)
    found = landed(work, policy, 'refs/remotes/origin/pr/o/picked')
    assert not found.refused, found
    assert found.container == 'every patch already on the trunk (integrate/main)', found
    tip = git_out(work, 'rev-parse', 'origin/pr/o/picked')
    assert judge(work, policy, 'pr/o/picked', tip, open_heads={}).container.startswith('every patch'), 'the door too'
    kept = landed(work, policy, 'refs/remotes/origin/pr/o/partial')
    assert kept.refused, 'PLANTED CONTROL: one patch the trunk lacks keeps it for the user words'

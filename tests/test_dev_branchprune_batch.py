"""BATCHED LOSSLESS DELETE: ``branchprune delete --all-landed`` -- one ls-remote, local ancestry, chunked atomic pushes.

Measured 2026-12-08 (v1): ``branchprune delete`` one branch at a time took ~3 min a branch (16 of 307 in 50 min) and
7 failed their lease, read from stale tracking refs. Real git (a bare ``origin``, a clone); the evidence is what
``origin`` holds afterwards. PLANTED CONTROLS: an unlanded branch, a declared one and an open PR's head survive.
"""

from __future__ import annotations

from pathlib import Path

from _branch_repos import advance, clone_pair, commit
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev.branchdelete import delete_landed, ls_remote_heads
from dev_lab.dev.netverb import Report, run_network_verb

_MANIFEST = """[project]
name = "planted"
version = "0"

[tool.dev_lab.branchset]
trunk = "main"
sessions = ["session/keep"]

[tool.dev_lab.integrator]
integration = "integrate/main"
"""


def _heads(bare: Path) -> set[str]:
    out = git_out(bare, 'for-each-ref', '--format=%(refname:short)', 'refs/heads/')
    return set(out.split())


def _repo(tmp_path: Path) -> tuple[Path, Path, str]:
    bare, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    for name in ('pr/a/one', 'pr/a/two', 'pr/a/three', 'session/keep', 'pr/a/open'):
        run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/{name}')
    advance(work, 'pr/a/unlanded', 'u.txt', 'u\n')
    return bare, work, tip


def test_every_landed_branch_goes_in_chunked_atomic_pushes_from_one_ls_remote(tmp_path: Path) -> None:
    bare, work, _ = _repo(tmp_path)
    other = tmp_path / 'other'
    run_git(tmp_path, 'clone', '-q', str(bare), str(other))
    run_git(other, 'checkout', '-q', '-B', 'x', 'origin/integrate/main')
    unseen = commit(other, 'late.txt', 'late\n')
    run_git(other, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/integrate/main', 'HEAD:refs/heads/pr/a/late')
    forge = StateForge()
    forge.add_pull('pr/a/open', 'integrate/main')
    pushes: list[list[str]] = []

    def network(argv: list[str], *, cwd: Path, timeout: float) -> Report:
        if 'push' in argv:
            pushes.append(list(argv))
        return run_network_verb(argv, cwd=cwd, timeout=timeout)

    said: list[str] = []
    code = delete_landed(work, client=forge, session='s', say=said.append, chunk=2, network=network)
    assert code == 0, said
    assert not {'pr/a/one', 'pr/a/two', 'pr/a/three'} & _heads(bare), said
    assert 'pr/a/late' not in _heads(bare), f'{unseen[:10]}: a tip the tracking refs never saw is fetched, then goes'
    assert {'pr/a/unlanded', 'session/keep', 'pr/a/open', 'main', 'integrate/main'} <= _heads(bare), said
    assert len(pushes) == 2, f'four landed branches in chunks of two: two atomic pushes, {pushes}'
    assert all('--atomic' in one for one in pushes), pushes
    assert sum(line.startswith('deleted  origin') for line in said) == 4, said


def test_a_failed_lease_is_named_with_its_cause_and_the_rest_of_its_chunk_still_goes(tmp_path: Path) -> None:
    bare, work, _ = _repo(tmp_path)
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'origin/main:refs/heads/pr/a/moved')
    real = ls_remote_heads(work)

    def lying(root: Path) -> dict[str, str]:
        del root
        return real | {'pr/a/moved': real['integrate/main']}  # the remote moved since this answer

    said: list[str] = []
    code = delete_landed(work, client=StateForge(), session='s', say=said.append, remote_heads=lying)
    assert code == 1, said
    assert 'pr/a/moved' in _heads(bare), 'a lease that failed deletes nothing'
    assert not {'pr/a/one', 'pr/a/two', 'pr/a/three'} & _heads(bare), 'the rest of its atomic chunk is retried'
    failed = [line for line in said if line.startswith('FAILED   origin  pr/a/moved')]
    assert failed, said
    assert 'stale info' in failed[0] or 'lease' in failed[0], failed
    assert any('branchprune delete pr/a/moved' in line for line in said), 'the door retries just the failed ones'

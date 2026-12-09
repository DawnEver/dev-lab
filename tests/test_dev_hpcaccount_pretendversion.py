"""A kit build never runs git on the compute node: its version is resolved where the deploy runs, by hatch-vcs's scheme.

Measured 2026-12-07 (ezztz, kit-sync-8671550): hatch-vcs's ``git describe`` timed out on a compute node while GPFS
restarted, and hatchling's ``TimeoutExpired`` TypeError hid the cause. The line runs here in bash on real git repos.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest
from lab_commons.hpc.grants import Grant

from dev_lab.dev.hpcaccount._fleet_kit import move_kit, pretend_var, pretend_versions
from dev_lab.dev.hpcaccount.fleet import Target


def _tool(name: str) -> str:
    found = shutil.which(name)
    assert found, f'{name} runs the deploy line on the account'
    return found


def _bash() -> str:
    return _tool('bash')


def _git(repo: Path, *argv: str) -> str:
    env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@t'}  # fmt: skip
    return subprocess.run([_tool('git'), '-C', str(repo), *argv], capture_output=True, text=True,
                          encoding='utf-8', check=True, env=env).stdout.strip()  # fmt: skip


def _repo(repos: Path, name: str, commits: int) -> Path:
    repo = repos / name
    repo.mkdir(parents=True)
    _git(repo, 'init', '-q')
    for i in range(commits):
        _git(repo, 'commit', '-q', '--allow-empty', '-m', f'c{i}')
    return repo


def _versions(repos: Path, names: tuple[str, ...] = ()) -> dict[str, str]:
    line, env = pretend_versions(PurePosixPath(repos.as_posix()), 'dev-lab', names)
    said = ' '.join(f'"{name}=${name}"' for name in env)
    done = subprocess.run([_bash(), '-c', f'{line}; printf "%s\\n" {said}'], capture_output=True, text=True,
                          encoding='utf-8', check=False)  # fmt: skip
    assert done.returncode == 0, done.stderr
    return dict(pair.split('=', 1) for pair in done.stdout.split() if pair.split('=', 1)[1])


def test_the_pretend_var_is_the_one_setuptools_scm_reads_for_a_dist() -> None:
    assert pretend_var('dev-lab') == 'SETUPTOOLS_SCM_PRETEND_VERSION_FOR_DEV_LAB'
    assert pretend_var('lab-commons') == 'SETUPTOOLS_SCM_PRETEND_VERSION_FOR_LAB_COMMONS'


def test_an_untagged_commit_is_versioned_as_hatch_vcs_would(tmp_path: Path) -> None:
    """No ``v*`` tag (a ``vendor-*`` tag is not a version): ``0.1.dev<commits>+g<short sha>``."""
    repo = _repo(tmp_path, 'dev-lab', 3)
    _git(repo, 'tag', 'vendor-x-1')
    short = _git(repo, 'rev-parse', '--short', 'HEAD')
    assert _versions(tmp_path) == {pretend_var('dev-lab'): f'0.1.dev3+g{short}'}


@pytest.mark.parametrize(('tag', 'past', 'version'), [('v1.2.3', 0, '1.2.3'), ('v1.2.3', 2, '1.2.4.dev2'),
                                                     ('v7', 1, '8.dev1')])  # fmt: skip
def test_a_tagged_line_is_versioned_by_guess_next_dev(tmp_path: Path, tag: str, past: int, version: str) -> None:
    repo = _repo(tmp_path, 'dev-lab', 1)
    _git(repo, 'tag', tag)
    for i in range(past):
        _git(repo, 'commit', '-q', '--allow-empty', '-m', f'p{i}')
    short = _git(repo, 'rev-parse', '--short', 'HEAD')
    expected = version if past == 0 else f'{version}+g{short}'
    assert _versions(tmp_path)[pretend_var('dev-lab')] == expected


def test_a_family_repo_is_pretended_only_when_the_kit_builds_it_from_a_path(tmp_path: Path) -> None:
    """lab-commons is a ``../lab-commons`` path source of the kit's lock: covered; an unrelated checkout is not."""
    kit = _repo(tmp_path, 'dev-lab', 1)
    _repo(tmp_path, 'lab-commons', 2)
    _repo(tmp_path, 'other', 1)
    (kit / 'uv.lock').write_text('source = { editable = "../lab-commons" }\n', encoding='utf-8')
    got = _versions(tmp_path, ('lab-commons', 'other'))
    assert got[pretend_var('lab-commons')].startswith('0.1.dev2+g')
    assert pretend_var('other') not in got


def test_the_kit_sync_job_is_handed_the_version_and_never_resolves_it_itself() -> None:
    grant = Grant(user='alice', hosts=('login02.example',), slurm_account='acct', cluster_name='c1')
    target = Target('h', '/r', repos=(('dev-lab', 'u', 'main'), ('lab-commons', 'u2', 'main')))
    line = move_kit(grant, target, PurePosixPath('/r/repos/dev-lab'), 'main')
    want = f'--export=ALL,{pretend_var("dev-lab")},{pretend_var("lab-commons")}'
    assert want in line
    assert line.index('describe') < line.index('sbatch'), 'resolved on the login node, before submission'

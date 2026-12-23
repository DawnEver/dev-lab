"""HOOKS-ARE-WIRED over planted repositories: a missing shim is reported, an install makes it live.

Planted controls: a declared stage with no shim must report ABSENT and UNPROTECTED (and name the
remedy); an older shim of ours is STALE and replaced; somebody else's file is FOREIGN and refused.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from _sh_native import native
from _venv_fake import linked_env

from dev_lab.dev import _git_config, hook_install, venvpointer
from dev_lab.dev._hook_shim import INSTALL_COMMAND, SHIM_MARKER, shim
from dev_lab.dev.famtests.hookinstall import (
    assert_declared_hooks_are_installed,
    assert_hooks_dir_is_the_one_git_consults,
    assert_stages_are_declared,
)
from dev_lab.dev.hook_install import (
    ABSENT,
    FOREIGN,
    INSTALLED,
    PROTECTED,
    RETIRED_HOOKS_DIR,
    STALE,
    UNPROTECTED,
    HookInstallError,
    hook_installation,
    hooks_dir,
    install,
    report_installation,
)
from dev_lab.dev.venvpath import CANDIDATE_RELATIVE_PATHS
from dev_lab.dev.venvpointer import shell_function

_GIT = shutil.which('git') or 'git'
_LAYER = '[[tool.dev_lab.hooks.pre-push]]\nid = "admission"\nrun = ["python", "-m", "x"]\nalways_run = true\n'


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    subprocess.run([_GIT, 'init', '-q', str(root)], check=True, capture_output=True)
    (root / 'pyproject.toml').write_text(_LAYER, encoding='utf-8')
    return root


def test_a_missing_shim_is_reported_absent_and_the_checkout_unprotected(repo: Path, capsys) -> None:
    """PLANTED CONTROL: nothing installed -- every declared stage must name itself absent."""
    report = hook_installation(repo)
    assert {stage.stage for stage in report.stages} == {
        'pre-commit',
        'commit-msg',
        'post-commit',
        'pre-push',
        'post-merge',
        'post-checkout',
    }
    assert {stage.status for stage in report.stages} == {ABSENT}
    assert report.verdict == UNPROTECTED
    assert report_installation(['--repo', str(repo)]) == 1
    assert INSTALL_COMMAND in capsys.readouterr().out
    with pytest.raises(AssertionError, match='not live'):
        assert_declared_hooks_are_installed(root=repo)


def test_the_hooks_directory_is_the_one_git_names_and_a_missing_one_reds(repo: Path) -> None:
    """Green once installed; PLANTED CONTROL: a hooksPath naming no directory reds by name."""
    install(repo)
    assert_hooks_dir_is_the_one_git_consults(root=repo)
    subprocess.run([_GIT, '-C', str(repo), 'config', 'core.hooksPath', 'nowhere'], check=True, capture_output=True)
    with pytest.raises(AssertionError, match='not a directory'):
        assert_hooks_dir_is_the_one_git_consults(root=repo)


def test_install_writes_one_shim_per_declared_stage_and_is_idempotent(repo: Path) -> None:
    assert install(repo).verdict == PROTECTED
    directory = hooks_dir(repo)
    assert (directory / 'pre-push').read_text(encoding='utf-8') == shim('pre-push')
    assert install(repo).verdict == PROTECTED
    assert report_installation(['--repo', str(repo)]) == 0
    assert_declared_hooks_are_installed(root=repo)


def test_a_shim_runs_the_stage_through_the_checkout_venv() -> None:
    text = shim('pre-push')
    assert text.startswith('#!/bin/sh\n')
    assert SHIM_MARKER in text
    assert '"$(_current_env "$top")/Scripts/python.exe"' in text
    assert '"$(_current_env "$main")/bin/python"' in text
    assert shell_function() in text, 'the one resolver, rendered from venv_resolver.cjs'
    assert '-m dev_lab.dev.githooks run pre-push "$@"' in text


def test_a_shim_probes_the_invoking_interpreter_before_the_recorded_one() -> None:
    """v1 #2376: the tool spawning git hands its interpreter down as LAB_PYTHON; the shim tries it first."""
    assert '"$(_current_env "$main")/bin/python" "${LAB_PYTHON:-}" "$fallback"' in shim('pre-push')


def test_an_older_shim_of_ours_is_stale_and_replaced(repo: Path) -> None:
    directory = hooks_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'pre-commit').write_text(f'#!/bin/sh\n{SHIM_MARKER}\nold\n', encoding='utf-8')
    by_stage = {stage.stage: stage.status for stage in hook_installation(repo).stages}
    assert by_stage['pre-commit'] == STALE
    assert install(repo).verdict == PROTECTED
    assert {stage.status for stage in hook_installation(repo).stages} == {INSTALLED}


def test_a_stale_shim_of_ours_is_live_for_the_property_and_still_reported_to_a_person(repo: Path, capsys) -> None:
    """A PR that changes the shim template met a host whose shims came from ITS serving checkout (2026-10-22, #273).

    A stale shim of ours still runs the stages, so the installed-hooks PROPERTY holds -- else a PR changing
    the shim could pass on no host. ``hook_install`` (no ``--install``) still names it stale for a person.
    PLANTED CONTROL: a FOREIGN file in a slot still fails the property.
    """
    install(repo)
    stale = hooks_dir(repo) / 'pre-commit'
    stale.write_text(f'#!/bin/sh\n{SHIM_MARKER}\nold\n', encoding='utf-8')
    assert_declared_hooks_are_installed(root=repo)
    assert report_installation(['--repo', str(repo)]) == 1
    assert STALE in capsys.readouterr().out
    stale.write_text('#!/bin/sh\necho mine\n', encoding='utf-8')
    with pytest.raises(AssertionError, match=FOREIGN):
        assert_declared_hooks_are_installed(root=repo)


#: The predecessor kit's shim, as lab-commons wrote it.
_LAB_COMMONS_SHIM = (
    '#!/bin/sh\n# lab_commons.dev.githooks shim\nexec python -m lab_commons.dev.githooks run pre-commit\n'
)
#: The pre-commit framework's hook, with the interpreter it hard-codes (the shape found in consumers, 2026-11-07).
_PRE_COMMIT_FRAMEWORK = (
    '#!/usr/bin/env bash\n# File generated by pre-commit: https://pre-commit.com\n# ID: 138fd403\n'
    "INSTALL_PYTHON='C:\\Users\\<user>\\old\\.venv\\Scripts\\python.exe'\n"
    'ARGS=(hook-impl --hook-type=pre-commit)\n'
)


@pytest.mark.parametrize('old', [_LAB_COMMONS_SHIM, _PRE_COMMIT_FRAMEWORK], ids=['lab-commons', 'pre-commit'])
def test_a_known_legacy_shim_is_retired_as_a_record_and_replaced(repo: Path, old: str) -> None:
    """A KNOWN legacy installer's shim is moved aside, never refused. PLANTED CONTROL: the foreign-hook test below."""
    directory = hooks_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'pre-commit').write_text(old, encoding='utf-8')
    assert {s.stage: s.status for s in hook_installation(repo).stages}['pre-commit'] == STALE
    assert install(repo).verdict == PROTECTED
    assert {stage.status for stage in hook_installation(repo).stages} == {INSTALLED}
    assert (repo / '.git' / RETIRED_HOOKS_DIR / 'pre-commit').read_text(encoding='utf-8') == old


def test_legacy_debris_in_the_hooks_dir_is_retired_with_the_install(repo: Path) -> None:
    """``legacy-pre-commit/``, ``*.pre-commit-framework.bak`` and a legacy shim in an UNDECLARED slot go too."""
    directory = hooks_dir(repo)
    (directory / 'legacy-pre-commit').mkdir(parents=True)
    (directory / 'legacy-pre-commit' / 'pre-commit').write_text(_PRE_COMMIT_FRAMEWORK, encoding='utf-8')
    (directory / 'pre-push.pre-commit-framework.bak').write_text(_PRE_COMMIT_FRAMEWORK, encoding='utf-8')
    (directory / 'pre-merge-commit').write_text(_PRE_COMMIT_FRAMEWORK, encoding='utf-8')
    (directory / 'pre-rebase.sample').write_text('#!/bin/sh\n', encoding='utf-8')
    (directory / 'post-rewrite').write_text('#!/bin/sh\necho mine\n', encoding='utf-8')
    assert install(repo).verdict == PROTECTED
    left = {path.name for path in directory.iterdir()}
    assert {'pre-rebase.sample', 'post-rewrite'} <= left, 'git`s samples and a foreign undeclared hook stay'
    retired = sorted(path.name for path in (repo / '.git' / RETIRED_HOOKS_DIR).iterdir())
    assert retired == ['legacy-pre-commit', 'pre-merge-commit', 'pre-push.pre-commit-framework.bak']
    assert not left & set(retired)


def test_somebody_elses_hook_is_refused_and_left_alone(repo: Path) -> None:
    directory = hooks_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    mine = '#!/bin/sh\necho mine\n'
    (directory / 'commit-msg').write_text(mine, encoding='utf-8')
    assert {s.stage: s.status for s in hook_installation(repo).stages}['commit-msg'] == FOREIGN
    with pytest.raises(HookInstallError, match='did not write'):
        install(repo)
    assert (directory / 'commit-msg').read_text(encoding='utf-8') == mine
    assert not (directory / 'pre-commit').exists(), 'a refused install writes nothing'


def test_the_stage_pin_reds_in_both_directions(repo: Path) -> None:
    assert_stages_are_declared(
        root=repo,
        declared_stages=frozenset(
            {'pre-commit', 'commit-msg', 'post-commit', 'pre-push', 'post-merge', 'post-checkout'}
        ),
    )
    with pytest.raises(AssertionError, match='Added and not pinned'):
        assert_stages_are_declared(root=repo, declared_stages=frozenset({'pre-commit', 'commit-msg'}))


def _git_out(repo: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(repo), *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


def test_a_linked_worktree_installs_into_its_own_git_dir(repo: Path, tmp_path: Path) -> None:
    subprocess.run([_GIT, '-C', str(repo), 'add', '-A'], check=True, capture_output=True)
    subprocess.run(
        [_GIT, '-C', str(repo), '-c', 'user.email=t@e', '-c', 'user.name=t', 'commit', '-qm', 'i', '--no-verify'],
        check=True,
        capture_output=True,
    )
    lane = tmp_path / 'lane'
    subprocess.run([_GIT, '-C', str(repo), 'worktree', 'add', '-q', str(lane)], check=True, capture_output=True)
    done = install(lane)
    assert done.verdict == PROTECTED
    own = Path(_git_out(lane, 'rev-parse', '--absolute-git-dir')) / 'hooks'
    assert done.hooks_dir.resolve() == own.resolve()
    assert _git_out(lane, 'config', '--worktree', 'core.hooksPath') == own.as_posix()
    # the hooks live outside the tree: the install writes nothing into it (project files are famfiles')
    assert sorted(path.name for path in lane.iterdir()) == ['.git', 'pyproject.toml']
    shared = subprocess.run(
        [_GIT, '-C', str(repo), 'config', '--local', 'core.hooksPath'], check=False, capture_output=True
    )
    assert shared.returncode == 1  # the shared config is untouched
    assert hook_install.hook_installation(repo).verdict == UNPROTECTED  # so is the main checkout
    assert install(lane).hooks_dir == done.hooks_dir


def _config(repo: Path, key: str) -> str:
    done = subprocess.run(
        [_GIT, '-C', str(repo), 'config', '--get', key], capture_output=True, text=True, encoding='utf-8', check=False
    )
    return done.stdout.strip()


def test_install_stops_git_tracking_another_branch_and_pushes_each_under_its_own_name(repo: Path) -> None:
    """A lane cut from a remote branch tracks NOTHING, and its first bare push sets its OWN upstream.

    PLANTED CONTROL: before the install git's defaults are in force (nothing set).
    """
    assert {key: _config(repo, key) for key in hook_install.BRANCH_DEFAULTS} == dict.fromkeys(
        hook_install.BRANCH_DEFAULTS, ''
    )
    install(repo)
    assert {key: _config(repo, key) for key in hook_install.BRANCH_DEFAULTS} == hook_install.BRANCH_DEFAULTS
    assert hook_install.BRANCH_DEFAULTS == {
        'branch.autoSetupMerge': 'false',
        'push.default': 'current',
        'push.autoSetupRemote': 'true',
    }


def _commit(repo: Path) -> subprocess.CompletedProcess[str]:
    (repo / 'a.txt').write_text('a\n', encoding='utf-8')
    subprocess.run([_GIT, '-C', str(repo), 'add', 'a.txt'], check=True, capture_output=True)
    return subprocess.run(
        [_GIT, '-C', str(repo), '-c', 'user.email=t@e', '-c', 'user.name=t', 'commit', '-qm', 'feat: a'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
    )


def _install_with(repo: Path, fallback: str) -> None:
    install(repo)
    directory = hooks_dir(repo)
    for stage in ('pre-commit', 'commit-msg', 'pre-push'):
        (directory / stage).write_text(shim(stage, fallback), encoding='utf-8', newline='\n')


_REPO_ROW = '[[tool.dev_lab.hooks.commit-msg]]\nid = "repo-only"\nrun = ["python", "-m", "no_such_repo_module"]\n'


def test_a_venv_less_commit_is_refused_naming_the_bootstrap_door(repo: Path) -> None:
    """dev-lab #639: under the recorded interpreter every row was skipped -- a commit no hook judged. Now refused."""
    (repo / 'pyproject.toml').write_text(_REPO_ROW, encoding='utf-8')
    _install_with(repo, sys.executable)
    done = _commit(repo)
    assert done.returncode != 0, done.stderr
    assert 'dev_lab.dev.dep --bootstrap' in done.stderr
    assert 'no_such_repo_module' not in done.stderr
    assert 'repo-only run only there' in done.stderr


def test_a_venv_less_commit_of_kit_rows_alone_is_judged_on_the_recorded_interpreter(repo: Path) -> None:
    """Measured 2026-12-01: a worktree with no venv of its own could not commit while the box refused its build.

    The base rows judge git and text with the kit alone (``kit_only``), so the recorded interpreter runs them and
    the commit is made. PLANTED CONTROL: ``test_a_venv_less_commit_is_refused_naming_the_bootstrap_door`` -- the
    same commit with a row of the repo's own environment is refused, naming that row.
    """
    _install_with(repo, sys.executable)
    done = _commit(repo)
    assert done.returncode == 0, done.stderr
    assert 'refused' not in done.stderr


def test_a_half_built_venv_is_passed_over_and_the_commit_refused_naming_the_door(repo: Path) -> None:
    """A venv whose interpreter cannot import dev_lab is passed over; the refusal names the door AND the real error.

    #825: the probe's own line is printed inside the refusal, never replaced by a guess; the half-built venv is never
    exec'd into a bare crash, so the error appears once, in the refusal line.
    """
    (repo / 'pyproject.toml').write_text(_REPO_ROW, encoding='utf-8')
    venv = repo / '.venv' / 'bin'
    venv.mkdir(parents=True)
    fake = venv / 'python'
    fake.write_text('#!/bin/sh\necho "No module named dev_lab" >&2\nexit 1\n', encoding='utf-8', newline='\n')
    fake.chmod(0o755)
    _install_with(repo, sys.executable)
    done = _commit(repo)
    assert done.returncode != 0
    assert 'dev_lab.dev.dep --bootstrap' in done.stderr
    refusal = next(line for line in done.stderr.splitlines() if 'refused' in line)
    assert 'No module named dev_lab' in refusal
    assert done.stderr.count('No module named') == 1


def test_no_interpreter_anywhere_refuses_the_commit_in_one_line(repo: Path, tmp_path: Path) -> None:
    _install_with(repo, (tmp_path / 'gone' / 'python').as_posix())
    done = _commit(repo)
    assert done.returncode != 0
    lines = [line for line in done.stderr.splitlines() if '[githooks]' in line]
    assert len(lines) == 1  # pre-commit refuses; commit-msg never runs
    assert 'no interpreter that imports dev_lab; refused' in lines[0]


def test_a_checkout_venv_still_runs_the_hooks_and_its_refusal_blocks(repo: Path) -> None:
    """PLANTED CONTROL: the checkout's own venv wins over the fallback, and a failing hook still refuses."""
    venv = repo / '.venv' / 'bin'
    venv.mkdir(parents=True)
    fake = venv / 'python'
    fake.write_text(
        '#!/bin/sh\n[ "$1" = -c ] && exit 0\necho venv-ran >&2\nexit 1\n', encoding='utf-8', newline='\n'
    )  # the import probe passes
    fake.chmod(0o755)
    _install_with(repo, sys.executable)
    done = _commit(repo)
    assert done.returncode != 0
    assert 'venv-ran' in done.stderr


def _fallback(stage_shim: str) -> str:
    """What the shim's ``fallback`` line evaluates to in a POSIX sh."""
    line = next(line for line in stage_shim.splitlines() if line.startswith('fallback='))
    sh = shutil.which('sh')
    assert sh, 'the shim runs in a POSIX sh: every host the kit serves has one'
    done = subprocess.run(
        [sh, '-c', f'{shell_function()}\n{line}\nprintf %s "$fallback"'],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=60,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return done.stdout


def _native(answer: str) -> Path:
    """A shell path in this platform's spelling, resolved (git bash on Windows prints ``/c/...``)."""
    return Path(native(answer, shutil.which('sh') or 'sh')).resolve()


def test_a_recorded_checkout_interpreter_follows_that_checkouts_current_environment(tmp_path: Path) -> None:
    """A fallback recorded from an older ``.venvs/<id>`` (or ``.venv`` itself) re-resolves at every run."""
    root = tmp_path / 'main'
    tail = CANDIDATE_RELATIVE_PATHS[0][1:]
    (root / venvpointer.HOME / 'old').mkdir(parents=True)
    current = linked_env(root, 'x')
    recorded = root.joinpath(venvpointer.HOME, 'old', *tail).as_posix()
    assert _native(_fallback(shim('pre-commit', recorded))) == current.joinpath(*tail).resolve()
    link = root / venvpointer.POINTER
    link.unlink() if link.is_symlink() else link.rmdir()
    unset = _fallback(shim('pre-commit', recorded))
    assert unset.endswith('/.venv/' + '/'.join(tail)), 'PLANTED CONTROL: no .venv: the miss names it'
    elsewhere = (tmp_path / 'python-install' / 'python').as_posix()
    assert _fallback(shim('pre-commit', elsewhere)) == elsewhere, 'not a checkout env: recorded verbatim'


def test_a_shim_recording_another_interpreter_is_still_installed(repo: Path) -> None:
    _install_with(repo, '/elsewhere/python')
    assert {stage.status for stage in hook_installation(repo).stages} == {INSTALLED}


def test_a_retire_that_fails_leaves_the_new_shim_written_beside_the_slot(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new shim is whole on disk BEFORE the predecessor moves: a crash between the two strands no hook."""
    directory = hooks_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    old = _LAB_COMMONS_SHIM
    (directory / 'pre-commit').write_text(old, encoding='utf-8')

    def crash(_repo: Path, _path: Path) -> None:
        msg = 'disk full'
        raise OSError(msg)

    monkeypatch.setattr(hook_install, '_retire', crash)
    with pytest.raises(OSError, match='disk full'):
        install(repo)
    assert (directory / 'pre-commit').read_text(encoding='utf-8') == old, 'the old hook still guards the slot'
    assert (directory / 'pre-commit.new').is_file(), 'the new shim was written first'


#: The shims are POSIX sh; every runner (Linux, Git for Windows) carries one, so its absence is a red, not a skip.
_SH = shutil.which('sh')


def _run_shim_without_interpreter(
    repo: Path, tmp_path: Path, stage: str = 'pre-commit'
) -> subprocess.CompletedProcess[str]:
    assert _SH is not None, 'no sh on PATH: the hook shims cannot run on this box'
    script = tmp_path / stage
    script.write_text(shim(stage, (tmp_path / 'gone' / 'python').as_posix()), encoding='utf-8', newline='\n')
    return subprocess.run(
        [_SH, str(script)], cwd=repo, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False
    )


def _git_dir(repo: Path) -> Path:
    return (repo / _git_out(repo, 'rev-parse', '--git-dir')).resolve()


def test_a_merge_commit_without_any_interpreter_is_refused_and_names_the_remedy(repo: Path, tmp_path: Path) -> None:
    """A merge message cannot be amended later, so a hookless merge is refused (user ruling 2026-11-10)."""
    (_git_dir(repo) / 'MERGE_HEAD').write_text('0' * 40 + '\n', encoding='utf-8')
    done = _run_shim_without_interpreter(repo, tmp_path)
    assert done.returncode == 1
    assert 'dev_lab.dev.dep --bootstrap' in done.stderr
    assert 'dev_lab.dev.hook_install --install' in done.stderr


def test_a_plain_commit_without_any_interpreter_is_refused_and_names_the_remedy(repo: Path, tmp_path: Path) -> None:
    """A commit no hook judged is never made silently: refused, naming the bootstrap and install doors."""
    done = _run_shim_without_interpreter(repo, tmp_path)
    assert done.returncode == 1
    assert 'hooks skipped' not in done.stderr
    assert 'dev_lab.dev.dep --bootstrap' in done.stderr
    assert 'dev_lab.dev.hook_install --install' in done.stderr


def test_a_checkout_without_any_interpreter_is_told_the_bootstrap_door_and_not_refused(
    repo: Path, tmp_path: Path
) -> None:
    """An advisory stage refuses nothing (the checkout is done), so it exits 0 -- and names the venv's door.

    2026-11-13: a new worktree said "hooks skipped" and agents improvised a PYTHONPATH.
    """
    done = _run_shim_without_interpreter(repo, tmp_path, 'post-checkout')
    assert done.returncode == 0
    assert 'refused' not in done.stderr
    assert 'dev_lab.dev.dep --bootstrap' in done.stderr
    assert 'dev_lab.dev.hook_install --install' in done.stderr


def test_a_worktree_without_a_venv_runs_its_hooks_on_the_main_checkouts_interpreter(repo: Path, tmp_path: Path) -> None:
    """PLANTED CONTROL for the refusal above: the main checkout's venv is found before anything is refused."""
    subprocess.run([_GIT, '-C', str(repo), 'add', '-A'], check=True, capture_output=True)
    subprocess.run([_GIT, '-C', str(repo), '-c', 'user.email=a@example.com', '-c', 'user.name=a', 'commit', '-qm', 'b'],
                   check=True, capture_output=True)  # fmt: skip
    tree = tmp_path / 'tree'
    subprocess.run(
        [_GIT, '-C', str(repo), 'worktree', 'add', '-q', '--detach', str(tree)], check=True, capture_output=True
    )
    fake = repo.joinpath(*CANDIDATE_RELATIVE_PATHS[-1])
    fake.parent.mkdir(parents=True)
    fake.write_text('#!/bin/sh\necho "main interpreter: $*" >&2\n', encoding='utf-8', newline='\n')
    fake.chmod(0o755)
    done = _run_shim_without_interpreter(tree, tmp_path)
    assert done.returncode == 0, done.stderr
    assert 'main interpreter: -m dev_lab.dev.githooks run pre-commit' in done.stderr


def test_a_shim_without_the_main_checkout_probe_is_stale_and_replaced(repo: Path) -> None:
    current = shim('pre-commit')
    old = '\n'.join(line for line in current.splitlines() if '$main' not in line) + '\n'
    assert old != current
    directory = hooks_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'pre-commit').write_text(old, encoding='utf-8')
    assert {s.stage: s.status for s in hook_installation(repo).stages}['pre-commit'] == STALE
    install(repo)
    assert {s.status for s in hook_installation(repo).stages} == {INSTALLED}


def test_rewire_reinstalls_a_retired_shim_unprompted_and_then_costs_nothing(repo: Path) -> None:
    """HOOKS-FOLLOW-THE-KIT: a predecessor shim never reaches the current table, so the follow replaces it."""
    directory = hooks_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'post-merge').write_text(
        '#!/bin/sh\n# lab_commons.dev.githooks shim\nexec python -m lab_commons.dev.githooks run post-merge\n',
        encoding='utf-8',
    )
    assert 'reinstalled' in hook_install.rewire(repo)
    assert hook_installation(repo).verdict == PROTECTED
    assert hook_install.rewire(repo) == '', 'PLANTED CONTROL: live shims are left alone and reported as nothing'


def test_rewire_never_overwrites_a_foreign_hook_and_never_raises(repo: Path) -> None:
    directory = hooks_dir(repo)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'pre-push').write_text('#!/bin/sh\necho mine\n', encoding='utf-8')
    said = hook_install.rewire(repo)
    assert 'not reinstalled' in said
    assert (directory / 'pre-push').read_text(encoding='utf-8') == '#!/bin/sh\necho mine\n'


def test_a_hooks_path_into_the_work_tree_is_refused_naming_the_unset(repo: Path) -> None:
    # A retired `core.hooksPath = .githooks` (a repo's pre-family hooks) would land every shim in the work
    # tree as untracked files; the install refuses and names the remedy rather than writing there.
    subprocess.run([_GIT, '-C', str(repo), 'config', 'core.hooksPath', '.githooks'], check=True, capture_output=True)
    with pytest.raises(HookInstallError, match=r'config --unset core\.hooksPath'):
        install(repo)
    assert not (repo / '.githooks').exists(), 'a refused install writes nothing'


def _lane(repo: Path, tmp_path: Path) -> Path:
    subprocess.run([_GIT, '-C', str(repo), 'add', '-A'], check=True, capture_output=True)
    subprocess.run(
        [_GIT, '-C', str(repo), '-c', 'user.email=t@e', '-c', 'user.name=t', 'commit', '-qm', 'i', '--no-verify'],
        check=True,
        capture_output=True,
    )
    lane = tmp_path / 'lane'
    subprocess.run([_GIT, '-C', str(repo), 'worktree', 'add', '-q', str(lane)], check=True, capture_output=True)
    return lane


def test_a_held_config_lock_names_the_lock_file_and_its_door(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-14: a concurrent writer held .git/config.lock; `git config` exited 255 and the install said nothing."""
    lane = _lane(repo, tmp_path)
    lock = repo / '.git' / 'config.lock'
    lock.write_text('', encoding='utf-8')
    monkeypatch.setattr(_git_config, '_sleep', lambda _s: None)
    with pytest.raises(_git_config.ConfigWriteError, match=r'config\.lock') as caught:
        install(lane)
    assert 'could not lock config file' in str(caught.value)
    assert INSTALL_COMMAND in str(caught.value)


def test_a_config_lock_released_during_the_wait_installs(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = _lane(repo, tmp_path)
    lock = repo / '.git' / 'config.lock'
    lock.write_text('', encoding='utf-8')
    monkeypatch.setattr(_git_config, '_sleep', lambda _s: lock.unlink(missing_ok=True))
    assert install(lane).verdict == PROTECTED


def test_an_already_scoped_worktree_writes_no_config(repo: Path, tmp_path: Path) -> None:
    lane = _lane(repo, tmp_path)
    install(lane)
    (repo / '.git' / 'config.lock').write_text('', encoding='utf-8')
    assert install(lane).verdict == PROTECTED


@pytest.mark.parametrize('hangs', ['config', 'rev-parse'])
def test_a_git_that_does_not_answer_is_a_named_wall_not_a_traceback(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], hangs: str
) -> None:
    """Live 2026-11-30: a `git config --worktree core.hooksPath` timed out and `--install` died in a traceback.

    A config call (:mod:`dev_lab.dev._git_config`) or a read of the install's own (``rev-parse``) stops answering:
    either ends the install as NOT INSTALLED with the cause and the door, exit 1, never an escaping
    ``TimeoutExpired``.
    """
    real = _git_config._door.run

    def stuck(argv: list[str], **kwargs: object) -> object:
        if hangs in argv:
            raise subprocess.TimeoutExpired(argv, 60)
        return cast('Any', real)(argv, **kwargs)  # the real run, untouched

    monkeypatch.setattr(_git_config._door, 'run', stuck)
    capsys.readouterr()
    assert hook_install.report_installation(['--repo', str(repo), '--install']) == 1
    said = capsys.readouterr().out
    assert 'NOT INSTALLED' in said
    assert 'did not answer within' in said, 'the cause: git, not the install, stopped answering'
    assert INSTALL_COMMAND in said, 'the door'

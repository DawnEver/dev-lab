"""KIT-BEHIND-INTEGRATION (D134): a hook kit pinned by a lane cut from an old integration head is refused.

Planted: a repository whose ``origin/integrate/main`` (a remote-tracking ref, no network) pins dev-lab at a newer
commit than the lane's own lock -- the kit the lane installed matches its own lock, so ENV-BEHIND-LOCK is silent.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev.githooks import kitlag
from dev_lab.dev.lockpins import Installed

_GIT = shutil.which('git') or 'git'
OLD, NEW, LANE = 'a' * 40, 'b' * 40, 'c' * 40


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout


def _lock(commit: str) -> str:
    return (
        'version = 1\n\n[[package]]\nname = "dev-lab"\nversion = "1.0"\n'
        f'source = {{ git = "https://example.invalid/dev-lab?branch=integrate%2Fmain#{commit}" }}\n'
    )


def _commit(root: Path, commit: str, message: str) -> None:
    (root / 'uv.lock').write_text(_lock(commit), encoding='utf-8')
    _git(root, 'add', 'uv.lock')
    _git(root, 'commit', '-q', '-m', message)


@pytest.fixture
def lane(tmp_path: Path) -> Path:
    """A lane cut when integration pinned OLD; ``origin/integrate/main`` has since moved to NEW."""
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q', '-b', 'integrate/main')
    for key, value in (('user.email', 't@example.invalid'), ('user.name', 't'), ('core.autocrlf', 'false')):
        _git(root, 'config', key, value)
    (root / 'pyproject.toml').write_text('[tool.dev_lab.integrator]\nintegration = "integrate/main"\n', 'utf-8')
    _git(root, 'add', 'pyproject.toml')
    _commit(root, OLD, 'cut')
    _git(root, 'checkout', '-q', '-b', 'pr/t/lane')
    _git(root, 'checkout', '-q', 'integrate/main')
    _commit(root, NEW, 'relock')
    _git(root, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    _git(root, 'checkout', '-q', 'pr/t/lane')
    return root


def _kit(commit: str) -> tuple[Installed, ...]:
    return (Installed('dev-lab', commit),)


def test_a_kit_the_lane_pinned_before_integration_moved_is_refused_naming_both_commits_and_the_doors(
    lane: Path,
) -> None:
    said = kitlag.kit_behind_integration('pre-push', lane, installed=_kit(OLD))
    assert said is not None
    assert OLD[:12] in said
    assert NEW[:12] in said
    merge, take, bootstrap, retry = (
        said.index(door)
        for door in ('merge origin/integrate/main', 'checkout origin/integrate/main -- uv.lock', '--bootstrap', 'retry')
    )
    assert merge < take < bootstrap < retry
    assert 'DOWNSTREAM-SYNCS-INTEGRATION' in said


def test_a_kit_at_the_integration_pin_passes(lane: Path) -> None:
    assert kitlag.kit_behind_integration('pre-push', lane, installed=_kit(NEW)) is None


def test_a_lane_that_relocked_its_kit_itself_is_not_judged_behind(lane: Path) -> None:
    _commit(lane, LANE, 'lane relock')
    assert kitlag.kit_behind_integration('pre-push', lane, installed=_kit(LANE)) is None


def test_an_editable_kit_carries_no_git_commit_and_is_exempt(lane: Path) -> None:
    assert kitlag.kit_behind_integration('pre-push', lane, installed=()) is None


def test_an_absent_integration_ref_is_skipped_quietly(lane: Path) -> None:
    _git(lane, 'update-ref', '-d', 'refs/remotes/origin/integrate/main')
    assert kitlag.kit_behind_integration('pre-push', lane, installed=_kit(OLD)) is None


@pytest.mark.parametrize('stage', ['pre-commit', 'commit-msg'])
def test_a_commit_is_never_refused_so_the_merge_and_the_work_in_progress_can_land(lane: Path, stage: str) -> None:
    """c164662: refusing pre-commit/commit-msg refused both doors -- the WIP commit and the merge commit itself."""
    assert kitlag.kit_behind_integration(stage, lane, installed=_kit(OLD)) is None


def test_a_dirty_lane_is_told_to_commit_the_named_paths_first(lane: Path) -> None:
    (lane / 'uv.lock').write_text('edited\n', encoding='utf-8')
    (lane / 'new.txt').write_text('x\n', encoding='utf-8')
    said = kitlag.kit_behind_integration('pre-push', lane, installed=_kit(OLD))
    assert said is not None
    commit, merge = said.index('(0) commit'), said.index('(1) merge')
    assert commit < merge
    assert 'uv.lock' in said
    assert 'new.txt' in said
    assert 'stash' not in said


def test_taking_integrations_lock_into_a_dirty_lane_clears_the_wall(lane: Path) -> None:
    """Door (2) without a merge: the lane's own old lock re-synced kept the wall; integration's lock clears it."""
    (lane / 'work.txt').write_text('in progress\n', encoding='utf-8')
    said = kitlag.kit_behind_integration('pre-push', lane, installed=_kit(OLD)) or ''
    assert 'checkout origin/integrate/main -- uv.lock' in said
    assert f'{Path(sys.executable).as_posix()} -m dev_lab.dev.dep --bootstrap {lane.as_posix()}' in said
    _git(lane, 'checkout', 'origin/integrate/main', '--', 'uv.lock')
    _git(lane, 'commit', '-q', '-m', 'take integration lock')
    synced = kitlag.KIT, kitlag.lockpins.pinned_git((lane / 'uv.lock').read_text(encoding='utf-8'))[kitlag.KIT]
    assert kitlag.kit_behind_integration('pre-push', lane, installed=(Installed(*synced),)) is None


# ---- ENV-BEHIND-LOCK at the hook: the lane's own lock moved past its kit (v1 D82 follow-up) --------------------------


@pytest.mark.parametrize('stage', sorted(kitlag.JUDGED_LOCK))
def test_a_kit_an_earlier_lane_lock_pinned_is_refused_by_name_with_the_bootstrap_door(lane: Path, stage: str) -> None:
    _commit(lane, LANE, 'lane relock')
    said = kitlag.kit_behind_lock(stage, lane, installed=_kit(OLD))
    assert said is not None
    assert f"the hook kit {OLD[:12]} is older than this lane's lock {LANE[:12]}" in said
    door = said.split('Door: ', 1)[1]
    python = Path(sys.executable).as_posix()  # the lane's own venv runs its hook: the door names it absolutely
    assert door.startswith(f'{python} -m dev_lab.dev.dep --bootstrap {lane.as_posix()} --no-native')  # no native


def test_a_kit_at_the_lanes_own_pin_passes(lane: Path) -> None:
    assert kitlag.kit_behind_lock('pre-commit', lane, installed=_kit(OLD)) is None


def test_a_kit_no_revision_of_the_lock_pinned_is_not_judged_older(lane: Path) -> None:
    assert kitlag.kit_behind_lock('pre-commit', lane, installed=_kit(NEW)) is None  # NEW is integration's, not here


def test_an_editable_kit_or_an_unjudged_stage_passes_the_lock_wall(lane: Path) -> None:
    _commit(lane, LANE, 'lane relock')
    assert kitlag.kit_behind_lock('pre-commit', lane, installed=()) is None
    assert kitlag.kit_behind_lock('post-checkout', lane, installed=_kit(OLD)) is None

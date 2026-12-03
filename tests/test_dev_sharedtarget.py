"""One cargo target per repository: every tree's cargo env points at it, and the Stop census sizes it and warns."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from dev_lab.dev import heavybox, sessionlanes
from dev_lab.dev.famtests.visibility import plant_checkout

_GIT = shutil.which('git') or 'git'


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    work = plant_checkout(tmp_path, trunk='main').work
    lane = work / '.claude' / 'worktrees' / 'lane'
    subprocess.run([_GIT, 'worktree', 'add', '-q', '-b', 'lane', str(lane)], cwd=work, check=True, timeout=60)
    return work, lane


def test_every_tree_of_a_repository_builds_into_one_shared_target(tmp_path: Path) -> None:
    main, lane = _repo(tmp_path)
    shared = heavybox.cargo_env(lane)['CARGO_TARGET_DIR']
    assert Path(shared) == Path(heavybox.cargo_env(main)['CARGO_TARGET_DIR'])
    assert not Path(shared).resolve().is_relative_to(lane.resolve()), 'never inside a tree its removal would take'
    other = tmp_path / 'elsewhere'
    other.mkdir()
    assert heavybox.cargo_env(other) == {}, 'CONTROL: outside git nothing is set'


def test_the_census_counts_trees_and_warns_over_its_bound(tmp_path: Path) -> None:
    main, lane = _repo(tmp_path)
    target = heavybox.shared_target(main)
    assert target is not None
    target.mkdir()
    quiet = sessionlanes.census(lane, size=lambda _p: (2 * 10**9, True))
    assert len(quiet) == 1
    assert '1 worktree(s)' in quiet[0]
    assert '2.0 GB' in quiet[0]
    loud = sessionlanes.census(lane, size=lambda _p: (2 * 10**9, True), tree_warn=0, target_warn_gb=1.0)
    assert loud[1].startswith('WARN: 1 trees > 0; 2.0 GB > 1 GB')
    assert 'worktrees --root' in loud[1]
    assert '--prune' in loud[1]


def test_the_size_walk_counts_bytes(tmp_path: Path) -> None:
    (tmp_path / 'a' / 'b').mkdir(parents=True)
    (tmp_path / 'a' / 'b' / 'f').write_bytes(b'12345')
    assert sessionlanes.tree_bytes(tmp_path) == (5, True)

"""A missing part names its producer's door: forge Actions' ci.yml for a ci-bound repo, else a serve host's claim."""

from __future__ import annotations

from pathlib import Path

from _branch_repos import advance, clone_pair

from dev_lab.dev.partdoor import door
from dev_lab.dev.platformparts import standing


def test_a_ci_bound_base_part_names_the_ci_dispatch_and_a_serve_bound_one_the_claim(tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    sha = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    assert 'run ci.yml on its branch' in door(repo, sha, 'ci')('base')
    assert f'request full --sha {sha}' in door(repo, sha, 'ci')('base')
    assert 'forge serve` host' in door(repo, sha, 'hpc')('base')
    assert 'forge serve` host' in door(repo, sha, 'ci')('jmag')  # not a ci part: still a serve host's


def test_standing_says_the_given_door_for_a_missing_required_part() -> None:
    found = standing((), head='a' * 40, required=frozenset({'base'}), door=lambda name: f'DOOR<{name}>')
    assert any('missing the required base part' in one and one.endswith('DOOR<base>') for one in found.problems)

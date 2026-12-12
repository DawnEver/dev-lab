"""B59: a no-venv refusal whose bootstrap the disk floor would refuse names the floor's door and the sibling door.

PLANTED CONTROL: with the floor holding, the refusal names the bootstrap alone.
"""

from __future__ import annotations

from pathlib import Path

from dev_lab.dev.githooks import novenv

ROOT = Path('/work/lane')
DOOR = 'py -m dev_lab.dev.dep --bootstrap /work/lane'
LOW = (
    'the volume of /work has 1.000 GiB free -- The largest regenerable holders ON THAT VOLUME: lane/output/cache/cargo'
)


def test_a_bootstrap_the_floor_refuses_names_the_floor_door_and_a_sibling_worktree() -> None:
    said = novenv.refusal('pre-commit', ROOT, ['task-bound'], DOOR, floor=lambda _root: LOW)
    assert 'has no venv of its own that imports dev_lab' in said
    assert DOOR in said
    assert f'that bootstrap is itself refused by the disk floor: {LOW}' in said
    assert 'free space on that volume' in said
    assert 'commit from a sibling worktree on the same base that has a venv' in said


def test_planted_control_a_holding_floor_names_the_bootstrap_alone() -> None:
    said = novenv.refusal('pre-commit', ROOT, ['task-bound'], DOOR, probe='ImportError: x', floor=lambda _root: None)
    assert 'cannot import dev_lab (ImportError: x)' in said
    assert DOOR in said
    assert 'disk floor' not in said

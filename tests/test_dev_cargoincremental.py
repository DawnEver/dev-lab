"""B60 part 2: after a cargo build each crate keeps its newest incremental generations alone, a declared bound.

PLANTED CONTROLS: the newest generations survive, another crate's are counted apart, and ``incremental_keep = 0``
removes nothing.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from dev_lab.dev import cargoincremental


def _generations(target: Path, crate: str, count: int, *, profile: str = 'debug') -> list[Path]:
    """*count* ``<crate>-<hash>`` generations under *target*, oldest first (mtimes one minute apart)."""
    made = []
    for at in range(count):
        one = target / profile / 'incremental' / f'{crate}-{at:013x}'
        (one / 's-session').mkdir(parents=True)
        (one / 's-session' / 'dep-graph.bin').write_bytes(b'x')
        os.utime(one, (1_000_000 + 60 * at, 1_000_000 + 60 * at))
        made.append(one)
    return made


def _repo(tmp_path: Path, declared: str = '') -> Path:
    root = tmp_path / 'lane'
    (root / 'rust' / '.cargo').mkdir(parents=True)
    (root / 'rust' / '.cargo' / 'config.toml').write_text('[build]\ntarget-dir = "../output/cache/cargo"\n')
    (root / 'pyproject.toml').write_text(declared, encoding='utf-8')
    return root


def test_each_crate_keeps_its_newest_generations_in_the_configured_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv('CARGO_TARGET_DIR', raising=False)
    root = _repo(tmp_path)
    target = root / 'output' / 'cache' / 'cargo'
    core = _generations(target, 'core_crate', 4)
    other = _generations(target, 'mesh', 2, profile='release')
    assert cargoincremental.targets(root) == [target.resolve()]
    said = cargoincremental.bound(root)
    assert said is not None
    assert 'removed 2 generation(s) past the newest 2 per crate' in said
    assert [one.exists() for one in core] == [False, False, True, True]
    assert all(one.exists() for one in other), 'PLANTED CONTROL: a crate within its bound keeps everything'
    assert cargoincremental.bound(root) is None, 'a second pass finds nothing past the bound'


def test_the_bound_is_declared_and_zero_turns_it_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('CARGO_TARGET_DIR', raising=False)
    root = _repo(tmp_path, '[tool.dev_lab.cargo]\nincremental_keep = 0\n')
    made = _generations(root / 'output' / 'cache' / 'cargo', 'core_crate', 4)
    assert cargoincremental.keep(root) == 0
    assert cargoincremental.bound(root) is None
    assert all(one.exists() for one in made)
    (root / 'pyproject.toml').write_text('[tool.dev_lab.cargo]\nincremental_keep = 3\n', encoding='utf-8')
    cargoincremental.bound(root)
    assert [one.exists() for one in made] == [False, True, True, True]


def test_a_malformed_bound_is_refused_naming_the_key(tmp_path: Path) -> None:
    root = _repo(tmp_path, '[tool.dev_lab.cargo]\nincremental_keep = "two"\n')
    with pytest.raises(ValueError, match=r'\[tool.dev_lab.cargo\] incremental_keep must be a whole number'):
        cargoincremental.keep(root)

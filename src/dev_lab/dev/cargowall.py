"""THE CARGO PART'S COLD PRICE: what a cargo item asks on the cluster before anything about it was learned (B93).

The cluster plan prices an item by what it learned of its id, else by the ``Cost`` prior (60 s), times its one
safety factor (:mod:`lab_commons.hpc.plan`). On 2026-12-19 every cargo item on both verification accounts was cut
by Slurm at 1-3 min: a new native key (the numerics-lab pin bump) made each a cold build of the whole workspace,
priced at the warm learning or the prior, and a kill raised the floor only by the time it ran. A repo cannot
declare the floor itself -- ``[tool.lab_commons.hpc] priced`` admits only test files and node ids -- so the part
hands its plan the cold walls and memory (:func:`cold_priced`), and a larger learned value still wins
(``Measured.floored``). An item id holds no ``::``: it is its own file key, an overhead the estimate adds.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Final

from dev_lab.dev import cargostep

if TYPE_CHECKING:
    from pathlib import Path

    from lab_commons.hpc.builds import Builds

__all__ = ['COLD_MEM_GB', 'COLD_WALL_S', 'cold_priced']

#: Each command's wall on a COLD target, raw seconds with no margin (the plan applies its one safety, user ruling
#: 2026-10-31). ``test`` on Ada, 1 CPU, 2026-12-22: 4465 s to its first failing binary, where it then stopped; the whole
#: suite is not measured yet, so it is given 4 h. One crate's tests (``cargostep.CRATE_TEST``) build at most what
#: ``clippy`` checks and then run, not measured yet either: 2 h. A larger learned wall replaces any of them.
COLD_WALL_S: Final = {
    'fmt': 120.0, 'clippy': 3600.0, 'doc': 2400.0, 'test': 14400.0, cargostep.CRATE_TEST: 7200.0,
}  # fmt: skip

#: The memory of each command that compiles on a COLD target, raw GB with no margin, read like the walls. One crate's
#: tests at one job took 3 to 4 GB in a single rustc (a large dependency, a generated crate; 2026-12-26). Without a
#: row an item asks the ``Cost`` prior: that day seven of a repo's crates were killed at 1 and 2 GB in rustc, and each
#: read "could not compile". The commands without a row have learned their own, or compile nothing.
COLD_MEM_GB: Final = {cargostep.CRATE_TEST: 4.0}


def _cold(command: str) -> dict[str, float]:
    """*command*'s cold price: its wall, and its memory where :data:`COLD_MEM_GB` states one."""
    memory = COLD_MEM_GB.get(command)
    return {'wall_s': COLD_WALL_S[command]} | ({} if memory is None else {'mem_gb': memory})


def cold_priced(part: str, builds: Builds, root: Path, sha: str) -> Builds:
    """*builds* with *sha*'s cargo items at their cold wall and memory when *part* is the cargo part; else as is."""
    if part != cargostep.PART:
        return builds
    cold = {item['node']: _cold(item['command']) for item in cargostep.items(root, sha)}
    return replace(builds, priced_floors={**cold, **builds.priced_floors})


__provenance__ = ('original',)

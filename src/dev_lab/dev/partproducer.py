"""WHAT PRODUCES A PART off a cluster: the cargo part its own ``verify --part cargo``, every other the declared door.

A repo declares ONE producer for its pytest parts (:func:`dev_lab.dev.platformparts.producer_argv`); it selects
need-sets, and the cargo part (:data:`dev_lab.dev.cargostep.PART`, T8) is none of them, so handed that door it
collected nothing and was released inconclusive in a requeue loop (a consumer's Gitea forge, live 2026-11-28). A
box seat (:func:`work_producer`, the claim pass of :mod:`dev_lab.dev.forgetake`) and an Actions job
(:func:`dev_lab.dev.jobparts.produce`) both read the producer here; a cluster seat submits the part's array items
instead (:func:`dev_lab.dev.platformparts.cluster_part`).
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Final

from dev_lab.dev.cargostep import PART as CARGO_PART
from dev_lab.dev.platformparts import cluster_part, producer_argv

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgeclaim import Work

__all__ = ['CARGO_PRODUCER', 'part_producer', 'work_producer']

#: What follows a tree's interpreter to produce the cargo part off a cluster (:func:`dev_lab.dev.cargostep.produce`).
CARGO_PRODUCER: Final = ('-m', 'dev_lab.dev.verify', '--part', CARGO_PART)


def part_producer(root: Path, part: str, *, sha: str) -> list[str]:
    """The argv producing *part* at commit *sha* off a cluster: :data:`CARGO_PRODUCER` for cargo, else the declared."""
    return list(CARGO_PRODUCER) if part == CARGO_PART else producer_argv(root, part, sha=sha)


def work_producer(root: Path, work: Work, *, hpc: bool) -> Work:
    """*work* carrying what produces its part: a cluster part on a cluster seat, else the part's producer argv."""
    if hpc:
        return dataclasses.replace(work, cluster=cluster_part(root, work.sha))
    return dataclasses.replace(work, argv=tuple(part_producer(root, work.platform, sha=work.sha)))


# ORIGINAL: split out of forgetake (the module band) when the cargo part got its own producer.
__provenance__ = ('original',)

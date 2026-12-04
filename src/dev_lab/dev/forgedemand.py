"""THE ONE READER OF SHARED DEMAND (D4, 2026-10-16): the forge's run records, folded into the learned cache.

Every finished run -- a box verify, a forge producer, a Slurm array -- attaches its record to the forge
(:mod:`dev_lab.dev.forgerecords`), and each record carries per-file peaks and per-test durations. So
the forge already holds every host's measurements; a machine-local table written only by that machine's
own runs is a second source that disagrees with the first. :func:`refresh` reads the attached records this
machine has not folded yet, newest last, into :mod:`lab_commons.compute.learned`, which is from then on
a CACHE of the forge: every host prices a selection from the same numbers.

A forge that cannot be read -- unreachable, or a listing too long to read whole (``ListingIncomplete``) --
is not a refusal: the cache stands as last folded, one stderr line names the cause, and the caller is told
how many records were folded (0). A local measure never depends on reading a listing to completion.
At most *limit* new records are read per call, newest first, so a host that was
away a month pays a bounded download and catches up over its next calls.

:func:`part_demand` is what a cluster part CLAIMS of its account: one light task, never above the heavy bar.
"""

from __future__ import annotations

import gzip
import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.compute import learned
from lab_commons.compute.measured import HEAVY_SHARE
from lab_commons.compute.model import Demand
from lab_commons.hpc.builds import Builds, builds_at
from lab_commons.hpc.layout import RootUndeclared, local_root
from lab_commons.hpc.prep import INSTALLED
from lab_commons.log import emit

from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeoutbox import unprompted_client
from dev_lab.dev.forgepulls import ListingIncomplete
from dev_lab.dev.forgerecords import listing
from dev_lab.dev.platformparts import origin_url

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['LIMIT', 'account_envs', 'env_standing', 'part_demand', 'refresh', 'refresh_checkout', 'seat_builds']

#: The most records one call downloads.
LIMIT: Final = 20


def refresh(repo: str, client: Client | None, *, limit: int = LIMIT) -> int:
    """Fold *repo*'s attached run records not folded yet into its learned cache; how many were folded.

    *client* ``None`` (no forge credential, no forge) folds nothing. A record that cannot be read is
    skipped and not remembered, so the next call retries it.
    """
    if client is None:
        return 0
    try:
        attached = listing(client)
    except (ListingIncomplete, ForgeCallFailed, OSError) as error:  # optional to a measure: degrade, say why
        emit(f'forgedemand: learned demand not refreshed (cache stands as last folded): {error}', err=True)
        return 0
    known = learned.folded(repo)
    fresh = sorted((a for a in attached if a.name not in known), key=lambda a: a.id)[-limit:]
    count = 0
    for attachment in fresh:
        try:
            record = json.loads(gzip.decompress(client.download(attachment.url)).decode('utf-8'))
        except ForgeCallFailed, OSError, ValueError:
            continue
        learned.learn_record(repo, attachment.name, record)
        count += 1
    return count


def refresh_checkout(root: Path, *, limit: int = LIMIT) -> int:
    """:func:`refresh` for the checkout at *root*: its origin URL and its unprompted forge client."""
    try:
        repo, client = origin_url(root), unprompted_client(root)
    except OSError:  # no origin, an unreadable remote or no credential: no forge, never a crashed run
        return 0
    return refresh(repo, client, limit=limit)


def seat_builds(root: Path, sha: str) -> Builds:
    """The builds a cluster seat runs *sha* with -- the ONE call its submit and its file demand both key from."""
    return builds_at(root, sha, python='')


def account_envs() -> Path | None:
    """``<root>/envs`` of the account this runs on; ``None`` off an account (no ``LAB_ROOT``): nothing stands."""
    try:
        return Path(local_root().root) / 'envs'
    except RootUndeclared:
        return None


def seat_env_key(root: Path, sha: str) -> str:
    """*sha*'s env key on a seat; ``''`` when the commit declares no build or git cannot read it (nothing stands)."""
    try:
        return seat_builds(root, sha).env_key
    except ValueError, OSError, subprocess.CalledProcessError:
        return ''


def env_standing(envs: Path, key: str) -> bool:
    """Whether the env of *key* stands built and stamped under the account's *envs* (``<root>/envs``).

    Every run of one key shares that env (:func:`lab_commons.hpc.shell.build_script`), so a part whose env stands
    asks only its own tree's files (v1 #1 61252). An unstamped env is a build in progress or a failed one: missing.
    """
    return bool(key) and (envs / key / INSTALLED).is_file()


def part_demand(repo_url: str, *, ceiling_gb: float | None) -> learned.ClusterAsk:
    """``needs -> Demand`` a cluster part claims: ``cluster_demand``, its ``mem_gb`` held to the heavy bar.

    The bar is ``HEAVY_SHARE`` of *ceiling_gb* (``None``: no ceiling, nothing held).

    THE DERIVATION: the claim is ONE TASK's ask, so an account that cannot hold one task never claims the part. A
    file whose task asks above ``HEAVY_SHARE x ceiling`` is HEAVY by definition (``Measured.heavy``) and is packed
    alone at its own floor, so no light task asks above that bar -- it is the most one light task can need. A
    ``slurm|`` row priced above it carries a heavy file the run's plan had not named yet (dev-lab #586: a 209.6 GB
    file learned mid-run asked 314.4 GB, held to the 309.8 GB ceiling, so only an idle account admitted it).
    """
    asked = learned.cluster_demand(repo_url, ceiling_gb=ceiling_gb)
    if ceiling_gb is None:
        return asked
    bar = HEAVY_SHARE * ceiling_gb

    def ask(needs: frozenset[str], /, *, env_ready: bool = False) -> Demand:
        demand = asked(needs, env_ready=env_ready)
        return Demand({**demand, 'mem_gb': min(demand['mem_gb'], bar)})

    return ask


# ORIGINAL: shared demand derived from the forge's run records; no consumer read them (D4).
__provenance__ = ('original',)

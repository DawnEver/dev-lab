"""ONE LOCAL PART, PRODUCED INLINE: run the claimed argv, stream it, hold its claim, release what it left.

Extracted from :mod:`dev_lab.dev.forgeserve` (its module docstring states the contract): the output
streams prefixed ``[platform@sha8]`` (:func:`~dev_lab.dev.platformparts.run_tag`);
the loop wakes every *beat_s* (the host's tick period) and calls
*beat* with the time produced so far -- serve publishes its host card there, so a host busy for hours
still ticks and ``forge queue``'s STALE keeps meaning down; the claim is renewed on the FORGE's clock
every *renew_s* (counted in wakes) while the producer lives. A BOX RUN UNDER TEST IS NOT SUPERSEDED (user
ruling 2026-10-13; a coalesced ref's CLUSTER run is, 2026-10-21, :mod:`dev_lab.dev.forgerun`): a ref
that moved on never stops it -- newer pushes queue behind it and are tested at the next tip -- and when
the tip is reach-equivalent (:mod:`dev_lab.dev.forgecarry`) its part is also posted on that tip,
naming the sha it was judged at; a claim it left ``pending`` is released as ``error`` with the reason the
box's record names, else its exit code's
(:func:`~dev_lab.dev.producer.box_release_reason`) -- or ``stopped`` when :mod:`dev_lab.dev.stoprun`
stopped it on purpose.

THE PRODUCER RUNS IN THE BOX (:func:`~dev_lab.dev._forgeproduce_box.boxed`, :func:`lab_commons.box.command`): admitted
on this machine's box ledger at exactly the demand the tick admitted it at
(:func:`lab_commons.compute.learned.box_demand`), and killed by the box past that memory or its wall (a part's
:data:`~lab_commons.compute.learned.BOX_WALL_S`, a request's declared ``wall_h``). A box with no
room releases the claim retryable; a kill is released naming it -- both read from the box's record
beside the run's tree, never from the exit code, which is the producer's own. A REQUEST (context
``request/<producer>``) is the same job on the same path; its producer knows nothing of the forge, so its result
is SETTLED here from the exit code, the verdict naming its record (:func:`dev_lab.dev.forgerequesthost.verdict`).

THE PART IS JUDGED AT THE CLAIMED SHA, in a tree this producer owns (:mod:`dev_lab.dev.shatree`):
the declared argv (read at the sha) runs with that tree's own interpreter, cwd = the tree, and the tree
is removed once the run ended -- after its record and the streamed output are kept in the serving
checkout's ``parts/<sha>/`` (:func:`~dev_lab.dev.shatree.close_tree`). The serving checkout's HEAD
decides nothing. A tree that cannot be built spawns nothing, and the claim is released naming the step
that refused.

WHAT THE RUN MEASURED IS LEARNED (:mod:`lab_commons.compute.learned`). The producer's process tree is
sampled at every wake for its resident memory and its cpu-seconds (:class:`lab_commons.proccpu.TreeCpu`:
user + system over every process of the tree, a child that exited keeping what it was last seen using);
a run that ended on its own (not stopped) records its peak, wall and MEASURED cpu-seconds
under ``(its producer, its need-set)`` -- ``local`` for a part, a request's declared name -- the box half
of the one demand table a Slurm run also writes. THE BOX'S RECORD IS THE MEASUREMENT when it has one
(:func:`_measured`): its peak is the enforcer's own metric, the one the limit is held to, and a run killed
for memory before serve's first wake is measured by nothing else. A memory kill records the DECLARED limit
it died at as a floor that grows (:func:`~lab_commons.compute.learned.record_run`), so the next claim is
larger -- a kill that learned nothing was re-claimed at the same figure and killed again, every tick.

A PRODUCER RUNS BELOW NORMAL OS PRIORITY (:func:`below_normal`, user ruling 2026-10-13): an interactive
run admitted beside it on the box ledger keeps the scheduler's favor.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import math
import re
import subprocess
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from lab_commons.box import GB, Capacity, ProcessEnd, Refused, not_admitted, read_ended, release
from lab_commons.box import Claim as BoxClaim
from lab_commons.compute.learned import Run
from lab_commons.hpc.records import cells_of, read_record
from lab_commons.proccpu import TreeCpu

from dev_lab.dev import forgerecords, forgerequest, nativeprebuilt, producer
from dev_lab.dev._forgeproduce_box import box_claim, boxed, learn_box_run, tree_gb
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgecarry import SETTLED, carry_target
from dev_lab.dev.forgeclaim import Claim, Work, forge_now, publish
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeintent import Intent, forget, journal
from dev_lab.dev.forgerequesthost import result, verdict
from dev_lab.dev.forgestatus import CommitStatus, status_history, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.harness import child_env
from dev_lab.dev.platformparts import PartRefusal, part_of, parts_of, run_tag
from dev_lab.dev.producer import RETRYABLE, Owner, ProducerExit, box_release_reason, owned, producing, release_reason
from dev_lab.dev.producerpriority import below_normal
from dev_lab.dev.servelock import was_stopped
from dev_lab.dev.shatree import TreeFailed, close_tree, open_tree, record_files, record_manifest

__all__ = ['Produced', 'produce']


@dataclass(frozen=True)
class Produced:
    """One claimed local part and what producing it did."""

    ref: str
    sha: str
    platform: str
    argv: tuple[str, ...]
    returncode: int
    stopped: bool = False  # by :mod:`dev_lab.dev.stoprun`, on purpose
    outage: bool = False  # the producer DECLARED its infrastructure unreachable (:func:`producer.unreachable`)


def _pump(stream: Iterable[str], tag: str, say: Callable[[str], None], heard: list[str]) -> None:
    for line in stream:
        heard.append(line)
        say(f'{tag} {line.rstrip()}')


def produce(
    root: Path,
    item: Work,
    *,
    client: Callable[[Path], Client],
    spawn: Callable[..., Any],
    clock: Callable[[], datetime],
    say: Callable[[str], None],
    lease: timedelta,
    renew_s: float,
    fetch: Callable[[Path], None] = fetch_origin,
    beat_s: float | None = None,
    beat: Callable[[timedelta], object] = lambda _elapsed: None,
    sample: Callable[[int], float | None] = tree_gb,
    learn: Callable[..., object] = learn_box_run,
    meter: Callable[[int], Callable[[], float | None]] = lambda pid: TreeCpu(pid).sample,
    capacity: Callable[[], Capacity] | None = None,
    after: Callable[[Path, Work, int], object] | None = None,
) -> Produced:
    """Run one local part's argv in its tree at the sha, streaming it and holding its claim; release what it left.

    The tree is built first and removed last (:mod:`dev_lab.dev.shatree`); the argv runs in the box
    (:func:`~dev_lab.dev._forgeproduce_box.boxed`, sized against *capacity*, default this box's). At each heartbeat the
    ref is renewed; a ref that moved on never stops the producer -- *fetch* reads the tip once, at the end, to carry to.
    *after* sees the tree with the part's exit before it goes; the default publishes its native wheels after a
    ``tests/rust`` PASS at the integration tip (:func:`dev_lab.dev.nativeprebuilt.after_pass`).
    """
    if after is None:
        after = functools.partial(_publish_natives, client=lambda: client(root))
    with _released(item):  # the box claim the tick took: dropped however this ends (no-op once its run adopted it)
        journal(root, _intent(item))  # intent before action: a restarted host re-attaches (forgeintent)
        try:
            tree = open_tree(root, item.sha, item.context)
        except TreeFailed as failed:  # a box with no room yet is no verdict: released RETRYABLE, claimed next tick
            waits = not_admitted(str(failed))
            why = f'{RETRYABLE} -- the box did not admit its tree yet' if waits else 'released: no tree'
            owner = Owner.SCHEDULING if waits else Owner.ENVIRONMENT
            _post(client(root), item, 'error', owned(owner, f'{why} at {item.sha[:12]} -- {failed}'), say)
            say(f'{run_tag(item.platform, item.sha)} {close_tree(root, item.sha, item.context)}')
            forget(root, item.sha, item.context)
            code = ProducerExit.UNREACHABLE if waits else ProducerExit.INCONCLUSIVE
            return Produced(item.ref, item.sha, item.platform, item.argv, code, outage=waits)
        heard: list[str] = []  # the run's log, kept beside its record in the serving checkout by close_tree
        try:
            argv = (str(tree.python), *item.argv)
            record = tree.path.with_name(f'{tree.path.name}.outcome.json')  # beside the run's tree, read and removed
            size = (capacity or Capacity.read)()
            held = boxed(item, argv, size, record, root=root)
            declared = box_claim(item, size, root=root)['mem_gb']
            produced = _run(root, item, (argv, held), (tree.path, record), client=client, spawn=spawn, clock=clock,
                            say=say, lease=lease, renew_s=renew_s, fetch=fetch, heard=heard, declared_gb=declared,
                            beat_s=renew_s if beat_s is None else beat_s, beat=beat, sample=sample, learn=learn,
                            meter=meter)  # fmt: skip
            after(tree.path, item, produced.returncode)  # the clean tree at the sha, before it is removed
        finally:
            say(f'{run_tag(item.platform, item.sha)} {close_tree(root, item.sha, item.context, log="".join(heard))}')
        forget(root, item.sha, item.context)  # released: only a run that never got here is re-attached
        return produced


def _publish_natives(tree: Path, item: Work, returncode: int, *, client: Callable[[], Client]) -> None:
    nativeprebuilt.after_pass(
        tree, context=item.context, ref=item.ref, returncode=returncode,
        names=lambda: [one.name for one in forgerecords.listing(client())],
        attach=lambda path: forgerecords.attach(client(), path, root=tree),
    )  # fmt: skip


def _intent(item: Work, pid: int = 0) -> Intent:
    holder = item.holder.description() if item.holder is not None else ''
    return Intent(item.ref, item.sha, item.platform, item.context, holder, pid)


def _run(
    root: Path,
    item: Work,
    argvs: tuple[tuple[str, ...], list[str]],
    where: tuple[Path, Path],
    *,
    client: Callable[[Path], Client],
    spawn: Callable[..., Any],
    clock: Callable[[], datetime],
    say: Callable[[str], None],
    lease: timedelta,
    renew_s: float,
    fetch: Callable[[Path], None],
    heard: list[str],
    declared_gb: float,
    beat_s: float,
    beat: Callable[[timedelta], object],
    sample: Callable[[int], float | None],
    learn: Callable[..., object],
    meter: Callable[[int], Callable[[], float | None]],
) -> Produced:
    argv, held = argvs  # what the part runs, and that argv run through the box
    tree, record = where  # the run's tree, and where the box records how it ended
    context = item.context
    say(f'{run_tag(item.platform, item.sha)} start in {tree.name}: {" ".join(argv)}')
    proc = below_normal(
        spawn,
        held,
        cwd=tree,
        env=child_env(
            producing(context, item.sha), producer.outage_env(record)
        ),  # an outage is DECLARED, never an exit
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding='utf-8',
        errors='replace',
    )
    journal(root, _intent(item, proc.pid or 0))  # the pid a restarted host re-attaches to
    pump = threading.Thread(target=_pump, args=(proc.stdout, run_tag(item.platform, item.sha), say, heard), daemon=True)
    pump.start()
    started = clock()
    wake_s = min(renew_s, beat_s)
    renew_every = max(1, math.ceil(renew_s / wake_s - 1e-9))  # wakes per renewal
    wakes = 0
    usage = _Usage(meter(proc.pid) if proc.pid is not None else lambda: None)
    while True:
        try:
            returncode = proc.wait(timeout=wake_s)
            break
        except subprocess.TimeoutExpired:
            usage.wake(sample(proc.pid) if proc.pid is not None else None)
            wakes += 1
            beat(clock() - started)
            if wakes % renew_every == 0 and item.holder is not None:  # an unheld item has no heartbeat
                _renew(client(root), item, item.holder, lease, say)
    pump.join(timeout=5)
    say(f'{run_tag(item.platform, item.sha)} exit={returncode}')
    stopped = proc.pid is not None and was_stopped(proc.pid)  # by stoprun, on purpose
    ended = read_ended(record)
    record.unlink(missing_ok=True)
    said = producer.declared_outage(record)
    boxed_out = box_release_reason(ended)  # the box's decision, from its record: never from the exit code
    measured = _measured(ended, usage, declared_gb, max(1.0, (clock() - started).total_seconds()))
    if measured is not None and not stopped:
        how = ended.reason if isinstance(ended, ProcessEnd) else ('exit' if returncode >= 0 else 'signal')
        learn(root, item, measured, ended=how)
    posts = [status for status in status_history(client(root), item.sha) if status.context == context]
    if context.startswith(forgerequest.CONTEXT_PREFIX) and posts and posts[-1].state == 'pending':
        _settle(
            client(root),
            item,
            (returncode, boxed_out, said),
            (record_manifest(root, item.sha, item.context), record_files(root, item.sha, item.context)),
            say,
        )  # a request: its producer posts nothing
    elif posts and posts[-1].state == 'pending':
        made = record_files(root, item.sha, item.context)
        released = release_reason(returncode, outage=said, detail=_named(returncode, made))
        reason = owned(Owner.SCHEDULING, 'stopped') if stopped else boxed_out or released
        _post(client(root), item, 'error', reason, say)
    elif posts and posts[-1].state in SETTLED:
        fetch(root)
        _carry(root, client(root), item, posts[-1], say)
    return Produced(item.ref, item.sha, item.platform, argv, returncode, stopped=stopped, outage=said is not None)


def _measured(ended: ProcessEnd | object, usage: _Usage, declared_gb: float, wall_s: float) -> Run | None:
    """What one box run measured: the box's record when it measured anything, else serve's samples, else ``None``.

    The record's peak is the enforcer's (the metric the limit holds); a memory kill died AT *declared_gb*, so
    that is its floor whatever peak the record reads. Serve's samples are resident memory read between wakes:
    the fallback for a run the box left no measurement of.
    """
    if isinstance(ended, ProcessEnd) and (ended.peak_mem_bytes > 0 or ended.reason == 'memory'):
        peak = ended.peak_mem_bytes / GB
        floor = max(peak, declared_gb) if ended.reason == 'memory' else peak
        return Run(floor, max(ended.cpu_s, usage.cpu_s), max(1.0, ended.wall_s, wall_s))
    if usage.peak is not None and usage.cpu_s > 0 and not isinstance(ended, Refused):
        return Run(usage.peak, usage.cpu_s, wall_s)
    return None  # nothing measured, or a refusal: the samples were the box CLI waiting, never the part


class _Usage:
    """What one producer's tree has used: its peak GB and MEASURED cpu-seconds."""

    def __init__(self, cpu: Callable[[], float | None]) -> None:
        self._cpu = cpu
        self.peak: float | None = None
        self.cpu_s = 0.0

    def wake(self, gb: float | None) -> None:
        """Read the tree once: keep its peak and cpu-seconds."""
        self.peak = self.peak if gb is None else max(self.peak or 0.0, gb)
        self.cpu_s = max(self.cpu_s, self._cpu() or 0.0)


def _renew(client: Client, item: Work, held: Claim, lease: timedelta, say: Callable[[str], None]) -> None:
    """The heartbeat: the same claim *held*, until the FORGE's time plus the lease."""
    try:
        renewed = dataclasses.replace(held, until=forge_now(client) + lease)
    except (ForgeCallFailed, OSError) as failed:
        say(f'{run_tag(item.platform, item.sha)} could not read the forge clock to renew: {failed}')
        return
    _post(client, item, 'pending', renewed.description(), say)


def _carry(root: Path, client: Client, item: Work, verdict: CommitStatus, say: Callable[[str], None]) -> None:
    """Post *verdict* -- the part judged at the item's sha -- also on the ref's tip when it is reach-equivalent."""
    target = carry_target(root, client, ref=item.ref, sha=item.sha, platform=item.platform)
    part = parts_of([verdict])[0].get(item.platform)
    if not target or part is None:
        return
    carried = dataclasses.replace(part, carried=item.sha[:12])
    try:
        status_post(client, target, context=verdict.context, state=verdict.state, description=carried.description(),
                    target_url=verdict.url)  # fmt: skip
    except ForgeCallFailed as failed:
        say(f'{run_tag(item.platform, item.sha)} could not carry to {target[:12]}: {failed}')
    else:
        tag = run_tag(item.platform, item.sha)
        say(f'{tag} carried {verdict.state} to {target[:12]}: no test footprint reaches the diff')


#: A run record's name (:func:`lab_commons.hpc.records.record_name`): its cells say why a run settled nothing.
_RUN_RECORD: Final = re.compile(r'run-[0-9a-f]{40}-.+\.json\.gz')


def _named(returncode: int, made: tuple[Path, ...]) -> str:
    """The detail saying WHY an inconclusive run is no part: the cause its record states, or that it wrote none.

    W1.4: "inconclusive (exit 3) -- no part" left an author with nothing to act on. Live 2026-12-17: a tree that
    DECLARED a record directory read as one that wrote a record, and one that wrote a record released the bare
    reason though the record held the cause. *made* is :func:`~dev_lab.dev.shatree.record_files`'s; a request's
    own files (no run record) add nothing, its verdict naming where they are kept. The status cuts the detail to
    fit (:func:`~dev_lab.dev.producer.owned`), so the cause leads.
    """
    if returncode != ProducerExit.INCONCLUSIVE:
        return ''
    if not made:
        return '; the run wrote no record, so nothing about its tree was judged'
    runs = [one for one in made if _RUN_RECORD.fullmatch(one.name)]
    if not runs:
        return ''
    try:
        return f': {_cause(read_record(runs[-1]))}'
    except (OSError, ValueError, KeyError) as unread:
        return f'; its record {runs[-1].name} could not be read ({unread})'


def _cause(record: Mapping[str, Any]) -> str:
    """Why *record* is no part (:func:`~dev_lab.dev.platformparts.part_of`), the first unanswered test's why first."""
    try:
        part_of(record)
    except PartRefusal as refused:
        covered = cells_of(dict(record))
        unanswered = sorted(node for node, one in covered.items() if one.met is None)
        if not unanswered:
            return str(refused)
        first = covered[unanswered[0]]
        said = first.why or first.word()
        return f'{len(unanswered)} of {len(covered)} test(s) gave no answer -- {said} ({unanswered[0]})'
    return 'its record reads a settled part; why it exited 3 is in its kept output'


def _settle(
    client: Client,
    item: Work,
    ended: tuple[int, str | None, Owner | None],
    kept: tuple[tuple[str, tuple[tuple[str, str], ...]], tuple[Path, ...]],
    say: Callable[[str], None],
) -> None:
    """A request's result -- the box's release when it ended the run, else the exit code's -- posted on its context.

    The verdict overwrites the request's own ``request/<producer>`` status (D525), naming where its record
    (:func:`~dev_lab.dev.shatree.record_manifest`, *kept* with the files it sums) is kept.
    """
    returncode, boxed_out, said = ended
    record, made = kept
    host = (item.holder.machine or item.holder.login) if item.holder else '-'
    named = _named(returncode, made)
    state, description = ('error', boxed_out) if boxed_out else result(returncode, host, outage=said, detail=named)
    _post(client, item, state, verdict(description, host=host, record=record), say)


def _post(client: Client, item: Work, state: str, description: str, say: Callable[[str], None]) -> None:
    """Post a heartbeat, or a RESULT through :func:`~dev_lab.dev.forgeclaim.publish` while the item's claim holds."""
    try:
        if state == 'pending' or item.holder is None:
            status_post(client, item.sha, context=item.context, state=state, description=description)
        elif not publish(client, item, item.holder, state=state, description=description):  # a result: once, held
            state = f'withdrew its {state}'
    except ForgeCallFailed as failed:  # a missed heartbeat is not a dead producer; say so and keep going
        say(f'{run_tag(item.platform, item.sha)} could not post {state}: {failed}')
    else:
        say(f'{run_tag(item.platform, item.sha)} {state}: {description}')


@contextlib.contextmanager
def _released(item: Work) -> Iterator[None]:
    """Release the box claim the tick took for *item* when the body ends: a no-op once its run adopted and left it."""
    try:
        yield
    finally:
        if item.box:
            release(BoxClaim(item.box, 0.0))


__provenance__ = ('original',)

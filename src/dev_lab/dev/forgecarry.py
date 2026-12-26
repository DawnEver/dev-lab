"""REACH-CARRY -- an outcome judged at A stands at a descendant B when no path changed from A to B can reach it.

THE WASTE THIS CLOSES, measured 2026-10-13 on a consumer: a full linux suite takes hours in 30-69 Slurm
shards, and every new ``integrate/main`` push superseded the run, so no commit got one verdict in a day.
Superseding is right for a test the new tip COULD change, and pure waste for every other one.

THE RULE IS DERIVED PER TEST FILE, not declared per repo. Each test file has a FOOTPRINT
(:mod:`dev_lab.dev.footprint`): its conftest chain, its transitive in-repo imports, the env, declared
reads -- EVERYTHING when it reads the repo by a path it cannot prove. An outcome of test file F at A is
CARRIED to B (:func:`carried`) when B descends from A and no path in ``git diff --no-renames A B`` lies in
F's footprint at A -- a rename counts both its sides. A changed ``uv.lock`` is first resolved to the
imports it reaches (:func:`~dev_lab.dev.lockreach.resolve_lock`, user ruling D48-2, 2026-11-01: a relock
moving only the dev-lab pin had re-run a consumer's whole suite, ``ran=5471``, per push). The version line a
landing stamps is no change (:func:`~dev_lab.dev._ir_version_file.without_stamp`). Any doubt (no
ancestry, an unreadable declaration) carries nothing: the carry is an optimization, refusing it only
costs the run it would have saved.

APPLIED AT TWO GRAINS, both from that one rule:

* PER OUTCOME, on a cluster run (:func:`carry_from`): B's run takes every outcome its nearest ancestor runs
  hold -- a finished record, the folded rounds of a superseded one, and the streams its last round left --
  that :func:`carried` keeps, and only runs the rest (:func:`lab_commons.hpc.run.submit_run`). The record
  names each carried outcome's origin sha, and the part counts them apart from ``ran``.
* PER PART (:func:`equivalent`): EVERY test file at A carries and no test file is added -- then the part
  a producer judged at A (a box run always finishes, :mod:`dev_lab.dev.forgeproduce`; a cluster run
  finishes unless its ref is coalesced, :mod:`dev_lab.dev.forgerun`) is ALSO posted on the tip
  (:func:`carry_target`), naming A (:class:`dev_lab.dev.platformparts.Part`).

A tip whose part is already settled (``success``/``failure``) is never overwritten: a real verdict on B
outranks one carried to it.

THE SAME RULE SELECTS A PR HEAD'S RUN (:func:`reached_tests`, user ruling 2026-11-07: one PR's tests within an
hour). A head of any ref but the integration branch runs at INCREMENTAL scope: only the test files whose footprint
meets ``git diff <merge-base> <head>`` -- the merge-base with the integration branch, so what integration did
since the PR branched is never the PR's to run. Every other file stands on the integration tip's verdict, and the
full suite runs on the integration tip (:func:`dev_lab.dev.forgeschedule.scope_of`).

DOCS-ONLY-CARRIES (user ruling 2026-10-21) is the PER PART grain read from the HEAD's side (:func:`docs_only`):
memory is written after the code commit, so a docs-only head is the ordinary case and costs no run. A head
:func:`equivalent` to the nearest tested or running head of its first-parent history is never claimed -- the
claim pass posts the settled verdict on it (:mod:`dev_lab.dev.forgetake`), or it waits while that run
finishes, which is then never superseded for it (:mod:`dev_lab.dev.forgerun`) and carries on landing
(:func:`publish`). The PR review reads the same rule (:mod:`dev_lab.dev.forgereview`).

A DATA-ONLY head that is NOT equivalent -- its diff holds no Python, no :data:`~dev_lab.dev.footprint.ALWAYS`
path and no ``everywhere`` glob, but a test reads the tree by path (``reads = ["*"]``) -- also WAITS while its
source runs, then runs itself carrying every outcome its diff cannot reach (:func:`carry_from`). Measured
2026-10-22: downstream docs(memory) heads ran their full suite BESIDE their running parent, so nothing could
carry (``carried 0`` of 55k cells); 427 of 5124 test files reach a memory path there by a declared whole-tree read.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

import lab_commons.launch as _door
from lab_commons.compute.durable import durable_text

from dev_lab.dev import _ir_version_file, footprint, lockreach
from dev_lab.dev.fetchedrefs import tip_of
from dev_lab.dev.footprint import ALWAYS, LOCK, Footprints, declared, test_files
from dev_lab.dev.forgeclaim import CLAIMED, Claim, assess
from dev_lab.dev.forgecoalesce import WAITING_BEHIND, earlier_tips
from dev_lab.dev.forgestatus import CARRIED_FROM, DOCS_ONLY, CommitStatus, status_history, status_post
from dev_lab.dev.gitdirs import common_dir
from dev_lab.dev.lockreach import resolve_lock
from dev_lab.dev.platformparts import part_context, parts_of, post

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = [
    'NEAREST',
    'RUNNING',
    'SETTLED',
    'STANDING_WINDOW',
    'DocsOnly',
    'carried',
    'carry_from',
    'carry_target',
    'changed_paths',
    'contained',
    'data_only',
    'docs_only',
    'env_carries',
    'equivalent',
    'nearest',
    'part_standing',
    'publish',
    'reached_tests',
    'read_by',
    'read_by_each',
]

#: The git executable every read here runs.
_GIT: Final = shutil.which('git') or 'git'

#: The states that are a part's verdict; ``pending`` is a claim and ``error`` a release.
SETTLED: Final = frozenset({'success', 'failure'})

#: How many earlier tips :func:`docs_only` hands its *prefetch* at once: a small pool, never the whole history.
STANDING_WINDOW: Final = 4
#: How many ancestor runs B looks back at, nearest first -- each costs one footprint parse.
NEAREST: Final = 3

_GIT_TIMEOUT_S: Final = 60
#: One read of a repository's whole history (:func:`read_by_each`).
_HISTORY_TIMEOUT_S: Final = 600
_TRACKING: Final = 'refs/remotes/origin/'


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run(
        [_GIT, '-C', str(root), *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=_GIT_TIMEOUT_S,
        check=False,
    )


def contained(root: Path, sha: str, tip: str) -> bool:
    """Whether *tip* already contains commit *sha* (``merge-base --is-ancestor``); any doubt is no."""
    return _git(root, 'merge-base', '--is-ancestor', sha, tip).returncode == 0


def changed_paths(root: Path, a: str, b: str) -> tuple[str, ...] | None:
    """Every path ``git diff --no-renames`` names from *a* to *b*, sorted; ``None`` unless *b* descends from *a*."""
    if _git(root, 'merge-base', '--is-ancestor', a, b).returncode != 0:
        return None
    done = _git(root, 'diff', '--no-renames', '--name-only', a, b)
    if done.returncode != 0:
        return None
    return tuple(sorted(line for line in done.stdout.splitlines() if line))


def _blob(root: Path, sha: str, path: str) -> str:
    """The text of *path* at *sha*; an ``OSError`` when git holds none."""
    done = _git(root, 'show', f'{sha}:{path}')
    if done.returncode != 0:
        msg = f'{path} is not in {sha}'
        raise FileNotFoundError(msg)
    return done.stdout


def _judged(root: Path, a: str, b: str) -> tuple[tuple[str, ...], Footprints] | None:
    """The diff from *a* to *b* and *a*'s footprints; ``None`` on any doubt (module docstring)."""
    changed = changed_paths(root, a, b)
    if changed is None:
        return None
    changed = _ir_version_file.without_stamp(changed, partial(_blob, root, a), partial(_blob, root, b))
    try:
        return resolve_lock(root, a, b, changed), Footprints.at(root, a)
    except ValueError, subprocess.SubprocessError:
        return None


def carried(root: Path, a: str, b: str, nodes: Iterable[str]) -> frozenset[str]:
    """The node ids of *nodes* whose outcome at *a* stands at its descendant *b* (module docstring)."""
    judged = _judged(root, a, b)
    if judged is None:
        return frozenset()
    changed, prints = judged
    nodes = tuple(nodes)
    files: dict[str, bool] = {}
    for node in nodes:
        test = node.split('::', 1)[0]
        if test not in files:
            files[test] = '::' in node and not prints.reaches(test, changed)
    return frozenset(node for node in nodes if files[node.split('::', 1)[0]])


def reached_tests(root: Path, integration: str, head: str) -> frozenset[str] | None:
    """The test files at *head* its diff from the *integration* branch's merge-base reaches (module docstring).

    ``None`` on any doubt -- no tracking ref for *integration*, no merge-base, an unreadable declaration -- which
    runs the full suite: the selection is an optimization, refusing it only costs the run it would have saved.
    """
    found = _git(root, 'merge-base', f'{_TRACKING}{integration}', head)
    base = found.stdout.strip() if found.returncode == 0 else ''
    changed = changed_paths(root, base, head) if base else None
    if changed is None:
        return None
    try:
        changed, prints = resolve_lock(root, base, head, changed), Footprints.at(root, head)
    except ValueError, subprocess.SubprocessError:
        return None
    return frozenset(test for test in prints.tests() if prints.reaches(test, changed))


def equivalent(root: Path, a: str, b: str) -> bool:
    """Whether EVERY test file at *a* carries to its descendant *b* and *b* adds no test file (module docstring).

    Two full object ids name immutable trees, so their answer is held: for the process, and in the repository's git
    dir (``dev-lab/equivalent.json``) keyed by the judging code's own bytes, for the next process -- ``forge queue``
    asks it of every waiting head, and each answer parses the footprints (41 s of a v1 read, 2026-12-08). A doubt
    (git could not read the pair) is answered ``False`` and never held.
    """
    key = (str(root), a, b)
    if key in _EQUIVALENT:
        return _EQUIVALENT[key]
    immutable = bool(_FULL_SHA.fullmatch(a) and _FULL_SHA.fullmatch(b))  # a ref moves: never held
    kept = _kept(root) if immutable else None
    pair = f'{a} {b}'
    if kept is not None and isinstance(kept.get(pair), bool):
        _EQUIVALENT[key] = kept[pair]
        return kept[pair]
    answer = _equivalent(root, a, b)
    if answer is None:
        return False
    if immutable:
        _EQUIVALENT[key] = answer
        if kept is not None:
            kept[pair] = answer
            _keep(root, kept)
    return answer


def _equivalent(root: Path, a: str, b: str) -> bool | None:
    judged = _judged(root, a, b)
    if judged is None:
        return None
    changed, prints = judged
    tests = prints.tests()
    if not tests or test_files(prints.pyproject, sorted(set(changed) - prints.tracked)):
        return False
    return not any(prints.reaches(test, changed) for test in tests)


def _kept_path(root: Path) -> Path | None:
    shared = common_dir(root)
    return None if shared is None else shared / 'dev-lab' / 'equivalent.json'


def _kept(root: Path) -> dict[str, bool] | None:
    """The answers kept for *root* by THIS judging code; ``None`` outside a checkout (nothing is kept)."""
    path = _kept_path(root)
    if path is None:
        return None
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except OSError, ValueError:
        return {}
    if not isinstance(saved, dict):
        return {}
    kept = cast('dict[str, object]', saved)
    answers = kept.get('answers')
    if kept.get('code') != _CODE or not isinstance(answers, dict):
        return {}
    return {str(pair): told for pair, told in cast('dict[object, object]', answers).items() if isinstance(told, bool)}


def _keep(root: Path, answers: dict[str, bool]) -> None:
    path = _kept_path(root)
    if path is None:
        return
    while len(answers) > KEPT_PAIRS:
        answers.pop(next(iter(answers)))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        durable_text(path, json.dumps({'code': _CODE, 'answers': answers}))
    except OSError:
        return  # a cache that cannot be written only costs the next process the judgment


def _code() -> str:
    """The judging code's identity: the bytes of every module the answer is computed by."""
    digest = hashlib.sha256()
    for module in (_ir_version_file, footprint, lockreach):
        digest.update(Path(module.__file__ or '').read_bytes())
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()


_EQUIVALENT: dict[tuple[str, str, str], bool] = {}
_FULL_SHA: Final = re.compile(r'[0-9a-f]{40}')
#: How many (a, b) answers the git dir keeps, oldest dropped first.
KEPT_PAIRS: Final = 4096
_CODE: str = _code()


def env_carries(root: Path, a: str, b: str, *, env_a: str, env_b: str) -> bool:
    """Whether an outcome judged in env *env_a* at *a* may be offered to *b*'s run in env *env_b*.

    The same env always. Another env only when ``a..b`` moves the committed lock and :func:`resolve_lock` resolved
    that move to the imports it reaches: the lock IS the env (PIN, :mod:`dev_lab.dev.lockcheck`), so the env moved
    by exactly those distributions, and :func:`carried` then keeps only the outcomes no reached import can change.
    Without this a relock -- whose whole point is a new env -- carried nothing on a cluster (user ruling
    2026-11-05: a relock PR runs only the tests its move reaches). An env that moved WITHOUT a lock move (a new
    interpreter on the account) still carries nothing; one landing TOGETHER with a lock move is not told apart, since
    :func:`lab_commons.hpc.run.submit_run` hands the carry the env key alone, not the manifest it hashes.
    """
    if env_a == env_b:
        return True
    changed = changed_paths(root, a, b)
    if changed is None or LOCK not in changed:
        return False
    try:
        return LOCK not in resolve_lock(root, a, b, changed)
    except ValueError, subprocess.SubprocessError:
        return False


def nearest(root: Path, b: str, shas: Iterable[str]) -> list[str]:
    """The :data:`NEAREST` of *shas* that are proper ancestors of *b*, nearest (fewest commits back) first."""
    return _nearest_each(root, [b], shas).get(b, [])


def read_by(root: Path, b: str, shas: Iterable[str]) -> list[str]:
    """The runs among *shas* that *b*'s run reads: its own earlier run first, then its :func:`nearest`.

    THE ONE SELECTION -- the cluster carry reads exactly these (:meth:`dev_lab.dev.forgeslurm.SlurmCluster.carry`)
    and storage retention keeps exactly these (:func:`dev_lab.dev.retention.carry_sources`).
    """
    return read_by_each(root, [b], shas)[b]


def read_by_each(root: Path, tips: Iterable[str], shas: Iterable[str]) -> dict[str, list[str]]:
    """:func:`read_by` of every one of *tips*, from ONE history read whatever the number of runs and tips.

    Ada 2026-12-04: one ``merge-base --is-ancestor`` per (run, tip) -- 578 recorded runs times every origin tip --
    held the quota guard's retention pass, and with it every tick, at its 40 min wall for a day.
    """
    shas, tips = set(shas), list(dict.fromkeys(tips))
    near = _nearest_each(root, tips, shas)
    return {tip: [*([tip] if tip in shas else []), *near.get(tip, [])] for tip in tips}


def _nearest_each(root: Path, tips: Sequence[str], shas: Iterable[str]) -> dict[str, list[str]]:
    """:func:`nearest` per tip: ``sha..tip`` of an ancestor *sha* is ``|ancestors(tip)| - |ancestors(sha)|``.

    One ``rev-list --parents`` of every tip gives the graph; a tip git cannot read (any doubt) reads no run.
    """
    shas = set(shas)
    if not tips or not shas:
        return {}
    parents = _history(root, tips)
    if parents is None:  # one unreadable tip fails the whole read: read each alone
        return {} if len(tips) == 1 else {k: v for one in tips for k, v in _nearest_each(root, [one], shas).items()}
    sizes: dict[str, int] = {}
    out: dict[str, list[str]] = {}
    for tip in (one for one in tips if one in parents):
        below = _ancestors(parents, tip)
        distance: dict[str, int] = {}
        for sha in (shas & below) - {tip}:
            if sha not in sizes:
                sizes[sha] = len(_ancestors(parents, sha))
            distance[sha] = len(below) - sizes[sha]
        out[tip] = sorted(distance, key=lambda sha: (distance[sha], sha))[:NEAREST]
    return out


def _history(root: Path, tips: Sequence[str]) -> dict[str, list[str]] | None:
    """``{commit: parents}`` of everything *tips* reach, one ``rev-list``; ``None`` when git cannot read one."""
    done: subprocess.CompletedProcess[str] = _door.run(
        [_GIT, '-C', str(root), 'rev-list', '--parents', '--stdin'], input=''.join(f'{tip}\n' for tip in tips),
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=_HISTORY_TIMEOUT_S, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        return None
    return {line.split()[0]: line.split()[1:] for line in done.stdout.splitlines() if line.strip()}


def _ancestors(parents: Mapping[str, Sequence[str]], start: str) -> set[str]:
    """*start* and every commit it reaches through *parents*."""
    seen, todo = {start}, [start]
    while todo:
        for parent in parents.get(todo.pop(), ()):
            if parent not in seen:
                seen.add(parent)
                todo.append(parent)
    return seen


def carry_from(
    root: Path, b: str, runs: Mapping[str, Mapping[str, tuple[dict[str, Any], str]]]
) -> dict[str, tuple[dict[str, Any], str, str]]:
    """``{node: (cell, origin sha, run sha)}`` *b* takes from *runs* -- ``{run sha: {node: (cell, origin)}}``.

    *runs* hold DECIDED plain test cells only (:func:`lab_commons.hpc.records.held_cells`): an id never
    reported or handed to another part is no answer and is never offered.

    An earlier run of *b* ITSELF -- one released retryable (an outage, a box with no room) and claimed again --
    gives every outcome it holds first: nothing changed, so each stands. Then only the :func:`nearest` runs are
    read, and an id takes the nearest run's outcome that :func:`carried` keeps. *origin* is the sha the outcome
    was RUN at (an outcome carried again keeps its first origin);
    *run sha* is the run it was read from.
    """
    taken = {node: (told[0], told[1], b) for node, told in runs.get(b, {}).items()}
    for sha in nearest(root, b, runs):
        held = {node: told for node, told in runs[sha].items() if node not in taken}
        for node in carried(root, sha, b, held):
            taken[node] = (held[node][0], held[node][1], sha)
    return taken


def carry_target(root: Path, client: Client, *, ref: str, sha: str, platform: str) -> str:
    """*ref*'s origin tip when *sha*'s *platform* part should also be posted there; else ``''``.

    The tip must have moved past *sha*, be :func:`equivalent` to it, and hold no settled part of its own.
    """
    tip = tip_of(root, ref)
    if not tip or tip == sha or not equivalent(root, sha, tip):
        return ''
    context = part_context(platform)
    posts = [status for status in status_history(client, tip) if status.context == context]
    return '' if posts and posts[-1].state in SETTLED else tip


def publish(root: Path, record: Path, *, client: Client, ref: str, sha: str, platform: str, base: str = '') -> str:
    """Post *record* as *sha*'s part (:func:`~dev_lab.dev.platformparts.post`); also onto an equivalent tip.

    *base* names the PASS an incremental integration run extends (:mod:`dev_lab.dev.increment`).
    """
    based = {'base': base} if base else {}
    lines = post(root, record, **based)
    if target := carry_target(root, client, ref=ref, sha=sha, platform=platform):
        lines += '\n' + post(root, record, onto=target, **based)
    return lines


#: A head's part waits on this standing of its nearest tested ancestor: a run in flight (:func:`docs_only`).
RUNNING: Final = 'running'


@dataclass(frozen=True)
class DocsOnly:
    """DOCS-ONLY-CARRIES: a head that runs nothing -- its part is *source*'s, settled as *verdict* or still running."""

    source: str
    verdict: CommitStatus | None = None
    carries: bool = True  # False: a data-only head waits, then runs carrying what its diff cannot reach

    @property
    def hold(self) -> str:
        """Why the head is never claimed: carried from a settled source, else waiting behind its running one."""
        if self.verdict is not None:
            return f'{CARRIED_FROM} {self.source[:12]}: {DOCS_ONLY}'
        if not self.carries:
            return f'{WAITING_BEHIND} {self.source[:12]} (data-only: its run carries what this diff cannot reach)'
        return f'{WAITING_BEHIND} {self.source[:12]} ({DOCS_ONLY}: its result carries here)'

    def description(self, platform: str) -> str:
        """The verdict's description re-posted on the head, naming the sha it was FIRST judged at."""
        if self.verdict is None:
            msg = f'{self.source[:12]} has no verdict yet'
            raise ValueError(msg)
        part = parts_of([self.verdict])[0].get(platform)
        if part is None:
            return f'{self.verdict.description} {CARRIED_FROM} {self.source[:12]}: {DOCS_ONLY}'
        return dataclasses.replace(part, carried=part.carried or self.source[:12]).description()

    def post(self, client: Client, head: str, platform: str) -> CommitStatus:
        """Post the carried verdict on *head*: the same state and record link, no claim, no run."""
        description = self.description(platform)  # refuses a source with no verdict yet
        verdict = self.verdict or CommitStatus('', '', '', '')
        return status_post(client, head, context=verdict.context, state=verdict.state, description=description,
                           target_url=verdict.url)  # fmt: skip


def docs_only(
    root: Path,
    b: str,
    standing: Callable[[str], CommitStatus | str],
    *,
    data_waits: bool = True,
    prefetch: Callable[[Sequence[str]], None] = lambda _shas: None,
) -> DocsOnly | None:
    """DOCS-ONLY-CARRIES: what *b* takes instead of a run, ``None`` when *b* runs itself.

    *standing* says where a sha's job stands: its settled verdict, :data:`RUNNING`, or ``''`` (never tested).
    *b*'s first-parent history is read newest first to the nearest sha that is tested or running; *b* takes
    it when :func:`equivalent` -- no collected test's footprint reaches the diff, the same rule every carry
    uses -- else *b* runs, except that a :func:`data_only` diff from a RUNNING source waits for it (module
    docstring) -- a test part's rule only: a review (*data_waits* off) carries nothing per outcome.
    An untested head in between is read through: when it touched code, the diff from the tested
    head holds that code, and *b* runs.

    *prefetch* is handed the next :data:`STANDING_WINDOW` earlier tips before *standing* asks of them, so a reader
    reads their statuses concurrently and stops at the window holding the first tested one -- one by one, they cost
    a consumer's queue read 15.6 s (2026-12-03).
    """
    tips = earlier_tips(root, b)
    for at, sha in enumerate(tips):
        if at % STANDING_WINDOW == 0:
            prefetch(tips[at : at + STANDING_WINDOW])
        stood = standing(sha)
        if stood:
            if equivalent(root, sha, b):
                return DocsOnly(sha, stood if isinstance(stood, CommitStatus) else None)
            waits = data_waits and stood == RUNNING and data_only(root, sha, b)
            return DocsOnly(sha, None, carries=False) if waits else None
    return None


def data_only(root: Path, a: str, b: str) -> bool:
    """Whether ``a..b`` changes no Python file, no ``ALWAYS`` path and no declared ``everywhere`` glob."""
    changed = changed_paths(root, a, b)
    shown = _git(root, 'show', f'{b}:pyproject.toml')
    try:
        everywhere, _ = declared(shown.stdout if shown.returncode == 0 else '')
    except ValueError:
        return False
    return bool(changed) and not any(
        path.endswith('.py') or path in ALWAYS or path == LOCK or any(fnmatchcase(path, glob) for glob in everywhere)
        for path in changed or ()
    )


def part_standing(
    history: Callable[[str], Sequence[CommitStatus]], context: str, now: datetime
) -> Callable[[str], CommitStatus | str]:
    """The :func:`docs_only` *standing* of a part in *context*: its settled post, a live claim, else nothing."""
    nobody = Claim('', '', now)

    def stood(sha: str) -> CommitStatus | str:
        posts = [status for status in history(sha) if status.context == context]
        if posts and posts[-1].state in SETTLED:
            return posts[-1]
        return RUNNING if assess(posts, context, me=nobody, now=now)[0] == CLAIMED else ''

    return stood


__provenance__ = ('original',)

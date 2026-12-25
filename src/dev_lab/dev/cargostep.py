"""THE CARGO PART -- ``cargo fmt``, ``clippy`` (the family's denied lints), ``doc -D warnings`` and ``cargo test``.

Run natively beside pytest. Clippy runs at exactly the family's lint rows
(:func:`dev_lab.dev._famconfig_cargo_rows.clippy_flags`): what they deny fails the step, a named set of pedantic
lints among them, and the rest of ``pedantic`` warns (machine-application-cli D46), never failing it.

User ruling 2026-11-24 (T8). A repo's Rust suite runs one step per workspace and :data:`COMMANDS` entry, each with
its own :class:`~dev_lab.dev.reports.StepReport` and so its own result in the verdict: a red names
``cargo <command> <manifest>``. Formatting and lint drift are reds of their own (dev-lab#1033: an unformatted
writer landed on integration and two later merges each re-formatted it), and the part is produced by a hosted
Actions job (:func:`dev_lab.dev.jobparts.rows`), so merge-ready waits on it as on ``tests/base``.
ON GITEA THE CLUSTER PRODUCES IT (user ruling 2026-11-27, architecture v2 (a)). No Actions job derives the part
there, so the candidate source does (:func:`dev_lab.dev.forgeschedule.candidates`, :func:`workspaces_at`): a Gitea
commit tracking a workspace needs ``tests/cargo``. Its cluster producer is an ITEM KIND of the lab-commons array --
:data:`ITEM_ENTRY` run once per item :data:`ITEMS_ENTRY` lists in the prep job (``RunSpec.entry`` and
``RunSpec.items``, :func:`dev_lab.dev.forgeslurm.entry_of`): exit 0 is a pass, any other exit a reject, a raise
(no cargo on the node) an environment error. A box seat and an Actions job run ``verify --part cargo``
(:func:`produce`), whatever door the repo declares for its pytest parts
(:func:`dev_lab.dev.partproducer.part_producer`): that door selects need-sets, collects nothing for this part,
and was released inconclusive in a loop (live 2026-11-28).
A pytest test that shells out to cargo hides the Rust suite inside one Python node id, prices a cargo build as
one test, and is retired.

WHICH workspaces is derived, never declared: every tracked ``Cargo.toml`` holding a ``[workspace]`` table, else
a root ``Cargo.toml`` package (:func:`workspaces`). A crate that is a member of a workspace, or a planted crate a
test builds on purpose, is not a workspace and runs no step. No cargo on the host truncates the step by name, so
the run is INCONCLUSIVE rather than a silent green.

A TARGETED SELECTION MEASURES ITS CRATES (v1 migration wall, 2026-11-29): ``verify -- <a .rs file or crate dir>``
runs ``cargo test`` on each owning crate (:func:`crate_paths`, :func:`crate_step`), so a developer or reviewer of a
Rust change gets a verdict without the producer-only full part. ``--part cargo`` stays the producer's: it POSTS
``tests/cargo`` for HEAD, a full-suite record a developer box may not mint
(:func:`~dev_lab.dev.producer.full_suite_refusal`).
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path, PurePosixPath
from typing import IO, TYPE_CHECKING, Any, Final

import lab_commons.launch as _door
from lab_commons.hpc.builds import FULL, INCREMENTAL
from lab_commons.hpc.records import write_record
from lab_commons.hpc.testcells import upgraded
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import buildidentity, cargoshared, heavybox
from dev_lab.dev._cargo_failures import JSON, Tap, item_result, spawn_captured, step_report
from dev_lab.dev._cargo_failures import cells as ran_cells
from dev_lab.dev._famconfig_cargo_rows import clippy_flags
from dev_lab.dev.harness import child_env
from dev_lab.dev.platformparts import origin_url, part_context, record_directory
from dev_lab.dev.producer import Owner, ProducerExit, full_suite_refusal, unreachable
from dev_lab.dev.reports import StepReport
from dev_lab.dev.trialmerge import present

if TYPE_CHECKING:
    from lab_commons.hpc.testcells import TestCell

__all__ = [
    'BANNER',
    'COMMANDS',
    'CRATE_TEST',
    'ITEMS_ENTRY',
    'ITEM_ENTRY',
    'PART',
    'argv',
    'crate_paths',
    'crate_step',
    'handed',
    'items',
    'node',
    'prefetch',
    'produce',
    'run_item',
    'step',
    'tracked_workspaces',
    'workspaces',
    'workspaces_at',
]

BANNER: Final = '--- cargo test ---\n'
#: The forge part the Rust suite posts as, ``tests/cargo``: its own result, never inside a pytest part.
PART: Final = 'cargo'
#: Each workspace's commands, cheapest first: formatting, lints (the denied rows), rustdoc (``-D warnings``), tests.
COMMANDS: Final = ('fmt', 'clippy', 'doc', 'test')
#: An item's command that tests ONE crate of a workspace (:func:`items`); recorded as that crate's ``cargo test``.
CRATE_TEST: Final = 'crate-test'
#: The lab-commons array entry (``module:function``) that runs one :func:`items` entry on a compute node.
ITEM_ENTRY: Final = 'dev_lab.dev.cargostep:run_item'
#: The lab-commons prep entry (``module:function``, ``items(tree, sha)``) listing :data:`PART`'s array items.
ITEMS_ENTRY: Final = 'dev_lab.dev.cargostep:items'
#: One git read's bound, seconds: a stalled object store is named, never waited out.
_GIT_TIMEOUT_S: Final = 60.0
#: Words in a ``cat-file --batch`` header that a body follows: ``<oid> blob <size>``.
_BLOB_HEADER: Final = 3
#: A manifest line opening a workspace table (``[workspace]``, ``[workspace.dependencies]``): ``git grep -E``.
_WORKSPACE_HEADER: Final = r'^[[:space:]]*\[workspace[].]'
#: ``git grep`` exits 1 when nothing matched -- an answer, not a failure.
_NO_MATCH: Final = 1
_HELD: dict[tuple[str, str], tuple[str, ...]] = {}  # (root, sha) -> its workspaces, per process (prefetch)


def node(manifest: str, command: str) -> str:
    """The cell id one workspace's *command* run is recorded under."""
    return f'cargo {command} {manifest}'


def handed(root: Path, tracked: Iterable[str]) -> dict[str, str]:
    """Every workspace's cell ids -> :data:`PART`: what a pytest part HANDS, so the forge discovers ``tests/cargo``."""
    return dict.fromkeys((node(one, command) for one in workspaces(root, tracked) for command in COMMANDS), PART)


def tracked_workspaces(root: Path) -> tuple[str, ...]:
    """The :func:`workspaces` of *root*'s tracked files; none when *root* is no git checkout."""
    git = shutil.which('git') or 'git'
    listed = _door.run([git, '-C', str(root), 'ls-files', '-z'], capture_output=True, text=True, encoding='utf-8')
    if listed.returncode:
        return ()
    return workspaces(root, [one for one in listed.stdout.split('\0') if one])


def workspaces_at(root: Path, sha: str, *, timeout_s: float = _GIT_TIMEOUT_S) -> tuple[str, ...]:
    """The :func:`workspaces` commit *sha* of *root* tracks, read from git alone; none when *sha* is unreadable.

    TWO git processes whatever the manifest count -- the tree listing, then every manifest in one ``cat-file
    --batch`` -- each bounded by *timeout_s*: a ``git show`` per manifest per candidate spent most of ``forge
    queue``'s 900 s deadline on a 16-crate consumer (a consumer, 2026-12-03).
    """
    if (str(root), sha) in _HELD:
        return _HELD[str(root), sha]
    git = shutil.which('git') or 'git'
    listed = _door.run([git, '-C', str(root), 'ls-tree', '-r', '-z', sha], capture_output=True, text=True,
                       encoding='utf-8', input='', timeout=timeout_s, check=False)  # fmt: skip
    if listed.returncode:
        return ()
    blobs: dict[str, str] = {}
    for entry in filter(None, listed.stdout.split('\0')):
        meta, _, path = entry.partition('\t')
        if PurePosixPath(path).name == 'Cargo.toml' and meta.split()[1:2] == ['blob']:
            blobs[path] = meta.split()[2]
    texts = _blobs(git, root, list(blobs.values()), timeout_s)
    found = [one for one, oid in blobs.items() if 'workspace' in _table(texts.get(oid))]
    if not found and 'Cargo.toml' in blobs:
        found.append('Cargo.toml')
    return tuple(sorted(found))


def prefetch(root: Path, shas: Iterable[str], *, timeout_s: float = _GIT_TIMEOUT_S) -> None:
    """Hold :func:`workspaces_at` for every one of *shas* from FOUR git processes, whatever their count.

    One ``cat-file --batch-check`` keeps the shas this store holds (one it lacks has none), one ``git grep`` over
    every sha's manifests names those with a ``[workspace`` header, one ``cat-file --batch``
    confirms each parses as a workspace, and one ``--batch-check`` finds the root package manifest of the shas
    with none. ``forge queue`` asked two git processes of every served sha (a consumer, 2026-12-03). When git cannot
    answer, nothing is held and each sha is read alone when asked.
    """
    asked = [sha for sha in dict.fromkeys(shas) if sha and (str(root), sha) not in _HELD]
    if not asked:
        return
    git = shutil.which('git') or 'git'
    try:
        held = present(root, asked, timeout_s=timeout_s)  # one sha git lacks would fail the whole grep
        _HELD.update({(str(root), sha): () for sha in asked if sha not in held})
        asked = [sha for sha in asked if sha in held]
        if not asked:
            return
        grep = _door.run([git, '-C', str(root), 'grep', '-l', '-E', _WORKSPACE_HEADER, *asked, '--', '*Cargo.toml'],
                         capture_output=True, text=True, encoding='utf-8', errors='replace', input='',
                         timeout=timeout_s, check=False)  # fmt: skip
        if grep.returncode not in {0, _NO_MATCH}:
            return
        named = [line for line in grep.stdout.splitlines() if PurePosixPath(line).name == 'Cargo.toml']
        texts = _blobs(git, root, named, timeout_s)
        found: dict[str, list[str]] = {sha: [] for sha in asked}
        for name in named:
            sha, _, path = name.partition(':')
            if sha in found and 'workspace' in _table(texts.get(name)):
                found[sha].append(path)
        bare = [sha for sha in asked if not found[sha]]
        rooted = _blobs(git, root, [f'{sha}:Cargo.toml' for sha in bare], timeout_s, check=True)
    except subprocess.TimeoutExpired:
        return
    for sha in asked:
        workspaces = found[sha] or (['Cargo.toml'] if f'{sha}:Cargo.toml' in rooted else [])
        _HELD[str(root), sha] = tuple(sorted(workspaces))


def _blobs(git: str, root: Path, names: list[str], timeout_s: float, *, check: bool = False) -> dict[str, str]:
    """Every blob *names* (an id or ``<sha>:<path>``) names, by that name, in ONE ``git cat-file --batch``.

    One git cannot read is absent. *check* asks only whether each is a blob (``--batch-check``): its text is ``''``.
    """
    if not names:
        return {}
    done = _door.run([git, '-C', str(root), 'cat-file', '--batch-check' if check else '--batch'],
                     input=''.join(f'{name}\n' for name in names).encode(), capture_output=True, timeout=timeout_s,
                     check=False)  # fmt: skip
    out: bytes = done.stdout
    at, texts = 0, dict[str, str]()
    for name in names:  # one answer per name asked, in order
        end = out.find(b'\n', at)
        if end < 0:
            break
        header, at = out[at:end].decode().split(), end + 1
        if len(header) == _BLOB_HEADER and header[1] == 'blob':  # '<name> missing' has no body
            size = 0 if check else int(header[2])
            texts[name] = out[at : at + size].decode('utf-8', errors='replace')
            at += 0 if check else size + 1
    return texts


def _table(text: str | None) -> dict[str, object]:
    try:
        return tomllib.loads(text or '')
    except tomllib.TOMLDecodeError:
        return {}


def workspaces(root: Path, tracked: Iterable[str]) -> tuple[str, ...]:
    """The tracked manifests under *root* declaring a ``[workspace]``; else a root package manifest; else none."""
    manifests = sorted(path for path in tracked if PurePosixPath(path).name == 'Cargo.toml')
    found: list[str] = []
    for manifest in manifests:
        try:
            table = tomllib.loads((root / manifest).read_text(encoding='utf-8'))
        except OSError, tomllib.TOMLDecodeError:
            continue
        if 'workspace' in table:
            found.append(manifest)
    if not found and 'Cargo.toml' in manifests:
        found.append('Cargo.toml')
    return tuple(found)


def argv(cargo: str, manifest: str, command: str) -> list[str]:
    """The cargo argv of one :data:`COMMANDS` entry -- or ``check``, ``forge land``'s compile gate -- for *manifest*.

    A judged command names EVERY failure: cargo stops at the first failing test binary or crate otherwise, and a head
    with new failures behind that point read equal to its base (measured 2026-12-22 on the first full cluster run).
    """
    tail = {
        'check': ['--workspace', '--all-targets', '--locked'],
        'fmt': ['--all', '--', '--check'],
        'clippy': ['--workspace', '--all-targets', '--locked', '--keep-going', JSON, '--', *clippy_flags()],
        # rustdoc's own flags as a --config, so the deny rides the argv on every host, not an env to forget.
        'doc': ['--workspace', '--no-deps', '--locked', '--keep-going', JSON,
                '--config', 'build.rustdocflags=["-D", "warnings"]'],
        'test': ['--workspace', '--locked', '--no-fail-fast'],
    }[command]  # fmt: skip
    return [cargo, command, '--manifest-path', manifest, *tail]


def _owning_crate(root: Path, arg: str) -> str | None:
    """The package manifest (posix, *root*-relative) of the crate *arg* -- a ``.rs`` file or a crate dir -- lies in."""
    start = root / arg
    if not (start.is_dir() or (start.is_file() and start.suffix == '.rs')):
        return None
    top = root.resolve()
    here = (start if start.is_dir() else start.parent).resolve()
    while here == top or top in here.parents:
        manifest = here / 'Cargo.toml'
        if manifest.is_file() and 'package' in _table(manifest.read_text(encoding='utf-8')):
            return manifest.relative_to(top).as_posix()
        if here == top:
            return None
        here = here.parent
    return None


def crate_paths(root: Path, arguments: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``(other arguments, owning crate manifests)``: a ``.rs`` file or crate dir selects its crate's ``cargo test``."""
    owned = {arg: crate for arg in arguments if not arg.startswith('-') and (crate := _owning_crate(root, arg))}
    return tuple(arg for arg in arguments if arg not in owned), tuple(sorted(set(owned.values())))


def crate_step(
    root: Path,
    manifest: str,
    *,
    handle: IO[str],
    tee: Callable[..., int] | None,
    cargo: str | None = shutil.which('cargo'),
) -> StepReport:
    """``cargo test`` of the one crate *manifest* names (its workspace's lockfile), red by name on a non-zero exit."""
    name = node(manifest, 'test')
    handle.write(BANNER)
    if cargo is None or tee is None:
        why = f'{name}: no cargo on this host -- install the toolchain rust-toolchain.toml pins (rustup), then re-run'
        return StepReport(name=name, truncated=(why,))
    return _boxed_tee(root, name, _crate_argv(cargo, manifest), 'test', handle=handle, tee=tee)


def _crate_argv(cargo: str, manifest: str) -> list[str]:
    """``cargo test`` of the one crate *manifest* names; :func:`argv`'s ``test`` runs its whole workspace."""
    return [cargo, 'test', '--manifest-path', manifest, '--locked', '--no-fail-fast']


def items(root: Path, sha: str, collect: str = '') -> list[dict[str, str]]:
    """The array items of *sha*'s cargo part: each workspace's ``fmt``, ``clippy`` and ``doc``, then a test per crate.

    A CRATE'S TESTS ARE AN ITEM OF THEIR OWN. An item is ended past twice its wall and then runs again from its start:
    one ``cargo test`` of a whole workspace was ended at four hours on each of its three rounds, on two commits, and no
    Rust test of the trunk had an outcome (measured 2026-12-25). A crate has its own wall, node and answer.
    Each names its cell id as ``node`` -- the key ``lab_commons.hpc`` reads a collected entry item by.
    Their crates are unpacked here, once, before any task starts (:mod:`dev_lab.dev.cargoshared`). The cargo part
    collects nothing, so *collect* (the entry runner's third argument) is unused.
    """
    del collect
    cargoshared.unpack(root, found := workspaces_at(root, sha))
    listed: list[dict[str, str]] = []
    for one in found:
        whole = COMMANDS if not (crates := cargoshared.tested_crates(root, one)) else COMMANDS[:-1]
        listed += [{'manifest': one, 'command': command, 'node': node(one, command)} for command in whole]
        listed += [{'manifest': crate, 'command': CRATE_TEST, 'node': node(crate, 'test')} for crate in crates]
    return listed


def run_item(item: dict[str, str]) -> dict[str, Any]:
    """:data:`ITEM_ENTRY`: run one :func:`items` entry in the task's tree (its cwd); ``{'exit': 0, 'node': id}``.

    A red RETURNS its exit and the reason naming each failing test (:func:`~dev_lab.dev._cargo_failures.item_result`),
    so the item is REJECTED (a decided red) and its record names the test; no cargo on the node raises, an ERROR
    naming the toolchain.
    """
    manifest, command, cargo = item['manifest'], item['command'], cargoshared.cargo_here()
    line = _crate_argv(cargo, manifest) if command == CRATE_TEST else argv(cargo, manifest, command)
    code, output = spawn_captured(line, cwd=Path.cwd())
    return item_result(item['node'], 'test' if command == CRATE_TEST else command, code, output)


def step(
    root: Path,
    manifest: str,
    command: str,
    *,
    handle: IO[str],
    tee: Callable[..., int] | None,
    cargo: str | None = shutil.which('cargo'),
) -> StepReport:
    """Run *command* on *manifest*'s workspace, teed into *handle*; its own report, red by name on a non-zero exit."""
    name = node(manifest, command)
    handle.write(BANNER)
    if cargo is None or tee is None:
        why = f'{name}: no cargo on this host -- install the toolchain rust-toolchain.toml pins (rustup), then re-run'
        return StepReport(name=name, truncated=(why,))
    return _boxed_tee(root, name, argv(cargo, manifest, command), command, handle=handle, tee=tee)


def _origin(root: Path) -> str:
    """*root*'s origin, the key its cargo steps are learned under; ``''`` (nothing learned) when it has none."""
    try:
        return origin_url(root)
    except OSError, ValueError:
        return ''


def _boxed_tee(
    root: Path, name: str, child: list[str], label: str, *, handle: IO[str], tee: Callable[..., int]
) -> StepReport:
    """THE one way a verify cargo step runs: *child* through the Box (:func:`heavybox.boxed`), teed into *handle*.

    v1 #1 (2026-12-01): the targeted crate step teed ``cargo test`` straight to the host and escaped the Box
    (``tests/test_arch_every_cargo_step_is_boxed.py``). It claims the measured price of its crate
    (:func:`heavybox.cargo_cost`) and teaches the box what it ran at; a Box refusal truncates the step by name.
    A run the box killed AT ITS MEMORY CLAIM re-runs ONCE at the claim the kill taught (v1 #734: the kill left the
    verdict inconclusive); a second kill is a need past the learned price, cut naming what holds memory.
    """
    repo, crate = _origin(root), child[child.index('--manifest-path') + 1]
    source = buildidentity.identity((root / crate).parent)

    code, cut = 0, ()
    for retry in (False, True):  # a run killed AT its memory claim re-runs once at the claim the kill taught
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
            cost = heavybox.cargo_cost(repo=repo, crate=crate, source=source)
            outcome = Path(scratch) / 'outcome.json'
            run, record = heavybox.boxed(
                child, label, root=root, queue_s=heavybox.MEASURE_WAIT_S, outcome=outcome, cost=cost
            )
            tap = Tap(handle)
            code, cut = tee(run, cwd=root, handle=tap), ()
            if record is None:
                break
            heavybox.learn_cargo(repo, record, crate, source)
            cut = heavybox.refused(record)
            killed = heavybox.memory_killed(record)  # read while the record exists: the scratch dir goes at exit
        if retry or not repo or not killed:
            break
        handle.write(f'{name}: killed at its {cost["mem_gb"]:g} GB claim; retrying once at the learned higher claim\n')
    if cut:
        return StepReport(name=name, truncated=tuple(f'{name}: {why}' for why in cut))
    return step_report(name, label, code, tap.text)


def produce(root: Path, *, run: Callable[[list[str]], tuple[int, str]] | None = None, cargo: str | None = None) -> int:
    """``verify --part cargo``: run every workspace and post ``tests/cargo`` at HEAD; the producer contract's exit.

    One cell per workspace and command (:func:`node`), passed or failed only on a completed Cargo exit; *run*
    answers ``(exit code, output)`` and a red ``cargo test`` adds a cell per failing test it names
    (:func:`dev_lab.dev._cargo_failures.cells`).
    A Box interruption leaves a diagnostic record and releases the part without a full verdict. A repo with no workspace
    has no cargo part (USAGE); no cargo on the host is UNREACHABLE -- it says nothing about the code. Outside the
    producer ``forge serve`` spawned for the part it is refused, as verify's full suite is.
    """
    if (refused := full_suite_refusal('verify', child_env(), part_context(PART))) is not None:
        emit(refused, err=True)
        return ProducerExit.USAGE
    found = tracked_workspaces(root)
    if not found:
        emit(f'verify: refused -- part {PART}: this checkout holds no cargo workspace', err=True)
        return ProducerExit.USAGE
    git = shutil.which('git') or 'git'
    cargo = cargo or shutil.which('cargo')
    if cargo is None:
        return unreachable('no cargo on this host -- install the toolchain rust-toolchain.toml pins', Owner.ENVIRONMENT)

    launch, toolchain = run or partial(spawn_captured, cwd=root), cargo

    def boxed(manifest: str, command: str) -> tuple[str, int, str, str]:
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
            spelled, record = heavybox.boxed(
                argv(toolchain, manifest, command), command, root=root, queue_s=heavybox.WAIT_S,
                outcome=Path(scratch) / 'outcome.json',
            )  # fmt: skip
            code, output = launch(spelled)
            return command, code, output, '; '.join(heavybox.refused(record))

    codes = {node(one, command): boxed(one, command) for one in found for command in COMMANDS}
    return _conclude_production(root, git, codes)


def _conclude_production(root: Path, git: str, codes: dict[str, tuple[str, int, str, str]]) -> int:
    """Keep Box interruptions out of the full verdict, while retaining every outcome locally."""
    from dev_lab.dev.localpart import local_record, post_local  # noqa: PLC0415 -- localpart imports this module

    cuts = [f'{name}: {cut}' for name, (*_, cut) in codes.items() if cut]
    head = _door.run(
        [git, '-C', str(root), 'rev-parse', 'HEAD'], capture_output=True, text=True, encoding='utf-8', check=True
    ).stdout.strip()
    cells: dict[str, TestCell] = {}
    for name, (command, code, output, cut) in codes.items():
        lost = upgraded('lost', cut) if cut else None
        cells.update({name: lost} if lost is not None else ran_cells(name, command, code, output))
    record = local_record(
        root,
        sha=head,
        part=PART,
        scope=INCREMENTAL if cuts else FULL,
        req='cargo',
        cells=cells,
        owned=dict.fromkeys(cells, PART),
    )
    directory = record_directory(root, head)
    if cuts:
        for cut in cuts:
            emit(f'verify: {cut}', err=True)
        diagnostic = write_record(record, directory)
        emit(f'verify: incomplete cargo part recorded at {diagnostic}; no full verdict posted', err=True)
        oversized = [cut for cut in cuts if heavybox.never_fits(cut)]  # waiting never admits it: the environment's
        if oversized:
            return unreachable(oversized[0], Owner.ENVIRONMENT)
        return unreachable(cuts[0], Owner.SCHEDULING)
    emit(post_local(root, record, directory))
    return ProducerExit.FAIL if any(code for _, code, *_ in codes.values()) else ProducerExit.PASS

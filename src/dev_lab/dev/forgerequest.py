"""A REQUEST IS A JOB ON THE PART PATH -- compute a person or agent asks for, run by a ``forge serve`` host.

Design: one admission for the distributed compute system, migration step 7 (2026-10-13). A test part and a
request are the SAME noun, a :class:`~lab_commons.compute.model.Job` ``(repo, sha, producer, needs)``: they
differ only in who created it (a push, or a person or agent) and in their status context. A part's is
``tests/<part>``; a request's is ``request/<producer>`` (:func:`request_context`). Both are ranked,
ADMITTED by the one admission (:func:`lab_commons.compute.admission.admit`: its need-set present, its size
free), claimed, leased, renewed and released by the one path (:mod:`dev_lab.dev.forgetake`,
:mod:`dev_lab.dev.forgeproduce`).

A REQUEST IS ONE COMMIT STATUS ON A SERVED HEAD (user ruling D525): ``pending`` in context ``request/<producer>``
on the commit it runs at, its description the ASKER LINE (:func:`request_line`, read back by :func:`parse_line`)::

    asked by alice; paths tests/test_a.py,tests/test_b.py; until 2026-12-05T10:00:00+00:00

ONE record per (head, producer), updated in place: asking again overwrites it, a claim and then the verdict post in
the same context. A line longer than the forge stores continues (:func:`dev_lab.dev.forgestatus.status_post`). The
repo is the status's, the requester the login the forge recorded posting it (``asked by`` is only said). The line
NEVER carries a command: the producer is a
NAME the repository declares at that sha, ONCE, beside its tests' producer, so a request cannot run
anything its repository did not commit (an undeclared name is refused, never run)::

    [tool.dev_lab.requests.femm_goldens]
    argv = ["-m", "solver", "golden", "regenerate", "--reference", "femm"]   # after the tree's python
    needs = ["femm", "windows"]   # its NEED-SET: resource names, an OS among them, like a part's
    cpu = 2                       # its SIZE: what the box admits it at until a run of it is measured
    mem = "6 GiB"                 # (learned per producer NAME); an unsized row is refused, never the whole host
    wall = "48 h"                 # past it the box kills the run: a long solve declares its own

THE ONE PRODUCER THAT TAKES ARGUMENTS IS THE REPOSITORY'S OWN TEST PRODUCER (D5, ruling 2026-10-17), named
:data:`TESTS`: a box that cannot admit a selection offers it to a host that can. Its body adds
``paths = ["tests/test_a.py", ...]`` and NOTHING else: each must be a test file (``.py``) that exists at the
sha under the repository's declared test roots (``[tool.pytest.ini_options] testpaths``) -- no glob, no
option, nothing argv-looking -- and it runs as the declared ``[tool.lab_commons.tests] produce`` door over
exactly those files, sized as a selection (:func:`dev_lab.dev.verifybox.selection_mem_gb`), and PLACED by the
resource markers its files carry
(:func:`~dev_lab.dev.forgerequestpaths.placement`, user ruling 2026-10-21): on Linux for anything Linux can
run, on Windows only for a selection holding a ``jmag`` test; any other resource is refused by name. Every
other rule above (trusted sha and author, lock, reachability) applies unchanged. The one other
built-in is :data:`UNIT`: one compute unit, its bundle and size carried in ``paths``
(:func:`dev_lab.dev.forgeunit.unit_request`).

THE CASE PRODUCER RUNS THE REPOSITORY'S OWN PRODUCTION ENTRY OVER ONE CASE (PROPOSED, consumer system-level D9:
"a dev-lab case-run producer runs a native case on a research seat (forge request case --seat ezzls2)"). Its
name is :data:`CASE`; its command is the repository's, declared as an ordinary row whose ``argv`` ends where the
case id goes, plus the optional ``outputs`` it writes (packed beside the record as artifacts, readable with
``forge records``)::

    [tool.dev_lab.requests.case]   # PROPOSED (D9)
    argv = ["-c", "import sys; from solver.cli import main; sys.exit(main())", "case", "run"]
    needs = ["linux"]
    cpu = 4
    mem = "16 GiB"
    wall = "2 h"
    outputs = ["output/logs/**/*.jsonl", "output/store/**"]

``forge request case --case <id> [--select <a,b>]`` carries ``paths = [<id>, <a>, <b>]`` (:func:`case_paths`;
the selection's commas become path separators, so the line says it losslessly) and runs ``argv + [<id>]`` with
``--select a,b`` appended when a selection is given. The id and each selection word are refused unless plain words
(:data:`_CASE_ID`, :data:`_CASE_WORD`): nothing argv-looking, no ``..``. It is the one DECLARED producer that takes
``paths``.

WHO RUNS A REQUEST: a host off the cluster runs any request it admits. A CLUSTER SEAT runs only :data:`TESTS`
over a linux need-set, and only when the family's roles binding (``[roles.<forge>] tests = { hpc, role }``,
:func:`dev_lab.dev.roles.performs_on`, D73) names the seat's grant role as the repo's ``tests`` executor; every
other producer, and every request on a seat the binding does not name, waits there as ``no host on a cluster seat
runs a request`` (:meth:`dev_lab.dev.forgetake.ClaimPass._not_here`). Trust and reachability apply unchanged.

A request rides the head it was asked at: the ref IS that head. When the PR head moves on, serve carries each
request still waiting (or failed) onto the new head (:func:`dev_lab.dev.forgerequestreap.carry_requests`). Its
producer knows nothing of the forge, so serve SETTLES it from the exit code (:mod:`dev_lab.dev.forgerequesthost`):
0 posts ``success``, 1 posts ``failure``, every other code is released as a part's would be
(:func:`dev_lab.dev.producer.release_reason`); the verdict names the host and where the record is kept there.

A DEADLINE (``until <ISO 8601>`` in the line) bounds how long a request may wait to be claimed: past it, an
unclaimed request is refused on its own context as ``no room`` -- an answer, never a wait (``forge try``,
:mod:`dev_lab.dev.forgetry`; the reap, :mod:`dev_lab.dev.forgerequestreap`).
"""

from __future__ import annotations

import dataclasses
import re
import tomllib
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, cast

from lab_commons.box import GB, Capacity
from lab_commons.box.machine import RESOURCE_NAME
from lab_commons.compute.model import Resources
from lab_commons.hpc.declared import OutdatedKit, kit_tables, pyproject_at
from lab_commons.hpc.needsets import part_name, read_vocabulary
from lab_commons.quantity import QuantityRefused, Renamed, parse, refuse_renamed

from dev_lab.dev import roles
from dev_lab.dev._forgesource import (
    LOCK_FILE,
    git_sources,
    unreachable_source,
    unreproducible,
    unserved,
)
from dev_lab.dev.family import declared_in, declared_table
from dev_lab.dev.forge import UnreadableRemote
from dev_lab.dev.forgerequestpaths import (
    NOT_A_PATH,
    blobs,
    crate_manifests,
    path_refusal,
    placement,
    prefetch,
    test_roots,
)
from dev_lab.dev.platformparts import origin_url
from dev_lab.dev.roles import local_need_refusal, optional_needs_at, optional_needs_from
from dev_lab.dev.treedirt import status_paths
from dev_lab.dev.venvpath import running_interpreter
from dev_lab.dev.verifybox import SELECTION_WALL_S, selection_files, selection_mem_gb, selection_width, wall_of

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__all__ = [
    'CASE',
    'CONTEXT_PREFIX',
    'LOCK_FILE',
    'SEAT_LABEL',
    'TASK_LABEL',
    'TESTS',
    'UNIT',
    'Asked',
    'Declared',
    'UndeclaredRequest',
    'case_of',
    'case_paths',
    'ci_tests_door',
    'context_producer',
    'declared_request',
    'git_sources',
    'offer_line',
    'parse_line',
    'prefetch_requests',
    'request_context',
    'request_line',
    'unreachable_source',
    'unreproducible',
    'unserved',
]

#: The status context prefix of a request job; a part's is ``tests/``.
CONTEXT_PREFIX: Final = 'request/'

_SHA: Final = re.compile(r'^[0-9a-f]{40}$')
#: The label a request pinned to a research seat's account carries on its job (``seat`` in its line).
SEAT_LABEL: Final = 'seat:'
#: The label a pinned request's task rides on its job (``task`` in its line).
TASK_LABEL: Final = 'task:'
#: The asker line's head and its field separator (:func:`request_line`).
_ASKED_BY: Final = 'asked by '
_FIELDS: Final = '; '
#: What separates a keyed request context's producer from its key (:func:`request_context`).
_KEYED: Final = ':'
#: What a path in the line may not hold: the line's own separators.
_NOT_IN_LINE: Final = frozenset(',;')

#: The reserved producer name of the repository's own test producer over named test files (D5).
TESTS: Final = 'tests'
#: The producer that runs ONE compute unit a box offered because it could not run it (:mod:`dev_lab.dev.forgeunit`).
UNIT: Final = 'unit'
#: The producer running the repository's declared case entry over one case and its selection (PROPOSED, D9).
CASE: Final = 'case'
#: A case id: slash-separated plain words, never argv-looking (no leading ``-``) and no ``.``/``..`` component.
_CASE_ID: Final = re.compile(r'^(?![-.])[A-Za-z0-9_.+-]+(?:/(?![-.])[A-Za-z0-9_.+-]+)*$')
#: One word of a case selection (its commas split it into words).
_CASE_WORD: Final = re.compile(r'^(?!-)[A-Za-z0-9_.+=:/-]+$')


class UndeclaredRequest(ValueError):
    """A request names a producer its sha does not declare (or declares malformed); the message names the key."""


#: Unit-suffixed keys retired by the 2026-11-25 ruling (a value carries its unit), refused with their new line.
_UNIT_RENAMED: Final = {'mem_gb': Renamed('mem', 'GiB'), 'wall_h': Renamed('wall', 'h')}


@dataclass(frozen=True)
class Declared:
    """One declared request producer, as its sha declares it."""

    name: str
    argv: tuple[str, ...]
    needs: frozenset[str]
    cpu: float
    mem: float  # bytes
    wall: float  # seconds
    outputs: tuple[str, ...] = ()  # globs packed beside the record as artifacts (a case request's, D9)

    @property
    def part(self) -> str:
        """Its need-set spelled as a part is (``femm+windows``): how the queue names it."""
        return part_name(self.needs)


def request_context(producer: str, key: str = '') -> str:
    """``request/<producer>`` -- the one status context a request, its claim and its verdict use on a head (D525).

    A producer whose every ask is its own job (:data:`UNIT`: one compute unit each) names it by *key*:
    ``request/<producer>:<key>``. A producer name never holds ``:`` (a resource name), so :func:`context_producer`
    reads it back.
    """
    return f'{CONTEXT_PREFIX}{producer}{_KEYED}{key}' if key else f'{CONTEXT_PREFIX}{producer}'


def context_producer(context: str) -> str:
    """The producer a request context names (its *key* dropped, :func:`request_context`)."""
    return context.removeprefix(CONTEXT_PREFIX).partition(_KEYED)[0]


@dataclass(frozen=True)
class Asked:
    """What an asker line says: who asked, the paths, the deadline, a research seat pin with its task, a host pin."""

    asker: str
    paths: tuple[str, ...] = ()
    deadline: datetime | None = None
    seat: str = ''
    task: str = ''
    host: str = ''

    @property
    def labels(self) -> tuple[str, ...]:
        """The labels a pinned request rides on: its seat and its task (``forge request --seat``)."""
        seat = (f'{SEAT_LABEL}{self.seat}',) if self.seat else ()
        return seat + ((f'{TASK_LABEL}{self.task}',) if self.task else ())


def request_line(
    asker: str,
    paths: Sequence[str] = (),
    *,
    deadline: datetime | None = None,
    seat: str = '',
    task: str = '',
    host: str = '',
) -> str:
    """The asker line a request status carries: ``asked by <user>; paths a,b; until <iso>; seat <s>; task <t>``.

    Each field but the asker is absent when empty; ``host <card>`` pins it to one host card, vouched by the forge
    login that posted it (:func:`dev_lab.dev.forgeorigin.vouched`). A path holding ``,`` or ``;`` cannot be said in
    it, nor a seat, task or host holding a space or ``;``: refused.
    """
    if bad := [one for one in (seat, task, host) if set(one) & {' ', ';'}]:
        msg = f'a request seat, task or host may not hold a space or ";": {bad}'
        raise ValueError(msg)
    if bad := [path for path in paths if _NOT_IN_LINE & set(path) or not path]:
        msg = f'a request path may not be empty nor hold "," or ";": {bad}'
        raise ValueError(msg)
    fields = [f'{_ASKED_BY}{asker or "-"}']
    fields += [f'paths {",".join(paths)}'] if paths else []
    fields += [f'until {deadline.isoformat(timespec="seconds")}'] if deadline is not None else []
    fields += [f'seat {seat}'] if seat else []
    fields += [f'task {task}'] if task else []
    fields += [f'host {host}'] if host else []
    return _FIELDS.join(fields)


def parse_line(text: str) -> Asked | None:
    """The :class:`Asked` an asker line states; ``None`` for any other description (a claim, a verdict)."""
    if not text.startswith(_ASKED_BY):
        return None
    head, *rest = text.split(_FIELDS)
    found: dict[str, str] = {}
    for field in rest:
        key, _, value = field.partition(' ')
        if key not in {'paths', 'until', 'seat', 'task', 'host'} or not value or key in found:
            return None
        found[key] = value
    asker = head.removeprefix(_ASKED_BY)
    deadline = None
    if 'until' in found:
        try:
            deadline = datetime.fromisoformat(found['until'])
        except ValueError:
            return None
        if deadline.tzinfo is None:
            return None
    paths = tuple(found['paths'].split(',')) if 'paths' in found else ()
    seat, task, host = (found.get(key, '') for key in ('seat', 'task', 'host'))
    return Asked('' if asker == '-' else asker, paths, deadline, seat, task, host)


def is_full_sha(value: str) -> bool:
    """Whether *value* is a complete commit SHA accepted by a request host."""
    return _SHA.fullmatch(value.lower()) is not None


#: The declaration a sha's test producer is read from, in the same ``git cat-file --batch`` as its selection.
_PYPROJECT: Final = 'pyproject.toml'


def _selection(paths: Sequence[str]) -> list[str]:
    """What a test request at a sha reads: its declaration, each named file, and the manifests owning a Rust one.

    The manifests are :func:`~dev_lab.dev.forgerequestpaths.crate_manifests`.
    """
    named = [path for path in paths if not NOT_A_PATH & set(path)]
    owners = dict.fromkeys(m for path in named for m in crate_manifests(path) if m not in named)
    return [_PYPROJECT, *named, *owners]


def prefetch_requests(root: Path, requests: Sequence[tuple[str, str, Sequence[str]]]) -> None:
    """Read every test request's declaration and selection, of all (*sha*, *producer*, *paths*), in ONE git child.

    ``forge queue`` declared each request issue with its own ``git cat-file --batch``: 59 of a read's 218 git
    children (measured on a consumer repository 2026-11-18). :func:`declared_request` then finds each answer held.
    """
    prefetch(root, [(sha, _selection(paths)) for sha, producer, paths in requests if producer == TESTS and paths])


def _tests_request(
    root: Path, sha: str, paths: Sequence[str], capacity: Callable[[], Capacity] = Capacity.read
) -> Declared:
    """The repository's test producer over *paths*, each validated at *sha* (D5)."""
    if not paths:
        msg = f'producer {TESTS!r} runs named test files: the body names `paths = ["tests/test_x.py", ...]`'
        raise UndeclaredRequest(msg)
    asked = _selection(paths)
    selected = asked[1:]  # the named files and any owning manifests
    read = blobs(root, sha, asked)  # ONE git child for the declaration and the selection
    try:
        text = read.get(_PYPROJECT, b'').decode('utf-8')
        produce = kit_tables(text).get('tests', {}).get('produce')
    except OutdatedKit:  # the READER is older than the sha: this host's defect, never the commit's
        raise
    except (ValueError, OSError) as why:  # unreadable, or a retired table at a sha older than its move
        msg = f'pyproject.toml unreadable at {sha[:12]}: {why}'
        raise UndeclaredRequest(msg) from why
    roots = test_roots(text)
    if not isinstance(produce, list) or '--part' not in produce or not roots:
        msg = f'{sha[:12]} declares no [tool.lab_commons.tests] produce door with --part, or no pytest testpaths'
        raise UndeclaredRequest(msg)
    files = {path: read[path] for path in selected if path in read}
    if refused := [why for path in paths if (why := path_refusal(path, roots, files, sha))]:
        msg = f'producer {TESTS!r} refused: ' + '; '.join(refused)
        raise UndeclaredRequest(msg)
    door = [str(one) for one in produce[: produce.index('--part')]]
    try:
        repo = origin_url(root)
    except OSError:  # no origin: no learned peaks, so the per-task floor prices it
        repo = ''
    try:
        resources = read_vocabulary(text).resources
    except ValueError as why:
        msg = f'[tool.lab_commons.tests] resources refused at {sha[:12]}: {why}'
        raise UndeclaredRequest(msg) from why
    try:
        needs = placement(files, sha, resources)
        optional = optional_needs_from(text)
    except ValueError as why:
        raise UndeclaredRequest(str(why)) from why
    _refuse_local_needs(TESTS, sha, needs, optional)
    size = capacity()
    room = Resources(cpu=size.cpu, mem_gb=size.mem_bytes / GB)
    workers = selection_width(room, files=len(paths), per_gb=selection_mem_gb(repo, paths, 1))
    mem_gb = selection_mem_gb(repo, paths, workers)
    try:
        wall_s = wall_of(declared_table(tomllib.loads(text), 'verify', {}), f'pyproject.toml at {sha[:12]}')
    except ValueError as why:
        raise UndeclaredRequest(str(why)) from why
    return Declared(TESTS, (*door, '--', *paths), needs, float(workers), mem_gb * GB, float(wall_s))


def _unit_request(
    _root: Path, _sha: str, paths: Sequence[str], _capacity: Callable[[], Capacity] = Capacity.read
) -> Declared:
    from dev_lab.dev.forgeunit import unit_request  # noqa: PLC0415 -- forgeunit publishes through this module

    return unit_request(paths)


def case_paths(case: str, selection: str = '') -> tuple[str, ...]:
    """The request ``paths`` of a :data:`CASE` request: the case id, then each word of *selection*."""
    return (case, *selection.split(',')) if selection else (case,)


def case_of(paths: Sequence[str]) -> tuple[str, str]:
    """The case id and selection a :data:`CASE` request's *paths* say (:func:`case_paths` read back)."""
    return (paths[0], ','.join(paths[1:])) if paths else ('', '')


def _case_request(
    root: Path, sha: str, paths: Sequence[str], _capacity: Callable[[], Capacity] = Capacity.read
) -> Declared:
    """The repository's declared case entry over the case and selection *paths* say (module docstring, D9)."""
    if not paths:
        msg = f'producer {CASE!r} names one case: forge request case --sha <sha> --case <repo case id> [--select <s>]'
        raise UndeclaredRequest(msg)
    case, selection = case_of(paths)
    if not _CASE_ID.match(case) or '/../' in f'/{case}/':
        msg = f'producer {CASE!r}: case id {case!r} must be slash-separated plain words (no leading "-", no "..")'
        raise UndeclaredRequest(msg)
    if bad := [word for word in paths[1:] if not _CASE_WORD.match(word)]:
        msg = f'producer {CASE!r}: selection {selection!r} must be comma-separated plain words; refused {bad}'
        raise UndeclaredRequest(msg)
    row = _row(root, sha, CASE)
    tail = (case, '--select', selection) if selection else (case,)
    return dataclasses.replace(row, argv=(*row.argv, *tail))


#: The producers that take ``paths``: the built-ins every repository has, and the declared case entry (D9).
_BUILT_IN: Final = {TESTS: _tests_request, UNIT: _unit_request, CASE: _case_request}


def declared_request(
    root: Path, sha: str, name: str, paths: Sequence[str] = (), *, capacity: Callable[[], Capacity] = Capacity.read
) -> Declared:
    """The producer *name* as commit *sha* declares it under ``[tool.dev_lab.requests.<name>]``.

    :data:`TESTS` is the repository's test producer over *paths* (validated; the module docstring).
    *capacity* reads this box's size (a reader asking many requests passes one that reads it once).

    Raises:
        UndeclaredRequest: absent, malformed, or the sha unreadable; the message names the key. Also a
            need-set holding an ``optional_needs`` resource: a local need the forge never runs (2026-12-04).
        OutdatedKit: the sha declares a table this kit does not know.

    """
    found = _declared(root, sha, name, paths, capacity)
    if sha and name != TESTS:  # selected tests already read and checked their batched manifest
        _refuse_local_needs(name, sha, found.needs, optional_needs_at(root, sha))
    return found


def _refuse_local_needs(name: str, sha: str, needs: frozenset[str], optional: frozenset[str]) -> None:
    if local := local_need_refusal(needs, optional):
        msg = f'producer {name!r} at {sha[:12]} {local}'
        raise UndeclaredRequest(msg)


def _declared(root: Path, sha: str, name: str, paths: Sequence[str], capacity: Callable[[], Capacity]) -> Declared:
    """The producer *name* as *sha* declares it, before the local-need refusal of :func:`declared_request`."""
    if sha and name in _BUILT_IN:
        return _BUILT_IN[name](root, sha, paths, capacity)
    if paths:
        msg = f'only producers {TESTS!r}, {UNIT!r} and {CASE!r} take paths; {name!r} runs exactly what its row declares'
        raise UndeclaredRequest(msg)
    return _row(root, sha, name)


def _row(root: Path, sha: str, name: str) -> Declared:
    """The ``[tool.dev_lab.requests.<name>]`` row as *sha* declares it."""
    table = f'[tool.dev_lab.requests.{name}]'
    if not name or not sha:
        msg = f'a request body names `producer = "<declared name>"` and `sha = "<40-hex>"`; got {name!r} at {sha!r}'
        raise UndeclaredRequest(msg)
    try:
        text = str(pyproject_at(root, sha))
        row = declared_in(text, 'requests').get(name)
    except OutdatedKit:  # the READER is older than the sha: this host's defect, never the commit's
        raise
    except (ValueError, OSError) as why:  # an unknown sha, an unreadable or retired declaration
        msg = f'{table} unreadable at {sha[:12]}: {why}'
        raise UndeclaredRequest(msg) from why
    if not isinstance(row, dict):
        msg = (
            f'{sha[:12]} declares no {table}: a request runs only a producer its repository commits; '
            f'door: commit the row to pyproject.toml, then ask at that commit:\n{_row_shape(table, text, sha)}'
        )
        raise UndeclaredRequest(msg)
    argv, needs = row.get('argv'), row.get('needs', [])
    if not isinstance(argv, list) or not argv or not all(isinstance(one, str) and one for one in argv):
        msg = f'{table} argv must be a non-empty array of strings (what follows the tree python)'
        raise UndeclaredRequest(msg)
    if not isinstance(needs, list) or not all(isinstance(one, str) and RESOURCE_NAME.match(one) for one in needs):
        msg = f'{table} needs must be an array of resource names'
        raise UndeclaredRequest(msg)
    outputs = _globs(cast('dict[str, object]', row).get('outputs', []), table)
    mem, wall = _size(row, table, sha)
    return Declared(name, tuple(argv), frozenset(needs), float(row['cpu']), mem, wall, outputs)


def _globs(value: object, table: str) -> tuple[str, ...]:
    """The row's ``outputs``: an array of non-empty globs (what the run writes, packed beside its record)."""
    given = cast('list[object]', value) if isinstance(value, list) else None
    if given is None or not all(isinstance(one, str) and one for one in given):
        msg = f'{table} outputs must be an array of globs (what the run writes, packed beside its record)'
        raise UndeclaredRequest(msg)
    return tuple(str(one) for one in given)


def _row_shape(table: str, text: str, sha: str) -> str:
    """The row a producer declares (module docstring), its ``wall`` the repository's own verify wall."""
    try:
        wall_s = wall_of(declared_table(tomllib.loads(text), 'verify', {}), f'pyproject.toml at {sha[:12]}')
    except ValueError:  # an unreadable verify table: the default wall still shows the shape
        wall_s = SELECTION_WALL_S
    wall = f'{wall_s // 3600} h' if wall_s % 3600 == 0 else f'{wall_s} s'
    return (
        f'    {table}\n'
        '    argv = ["-m", "<module>", "<arg>", ...]   # after the tree python\n'
        '    needs = ["<os>", ...]                     # its need-set: resource names, an OS among them\n'
        '    cpu = 1                                   # its size until a run of it is measured\n'
        '    mem = "2 GiB"\n'
        f'    wall = "{wall}"'
    )


def _size(row: dict[str, Any], table: str, sha: str) -> tuple[float, float]:
    """The row's ``mem`` (bytes) and ``wall`` (seconds), its ``cpu`` checked; unsized or unit-suffixed is refused."""
    try:
        refuse_renamed(f'{table} at {sha[:12]}:', row, _UNIT_RENAMED)
    except QuantityRefused as retired:
        raise UndeclaredRequest(str(retired)) from retired
    unsized = [key for key in ('cpu', 'mem', 'wall') if key not in row]
    if unsized or not _positive(row['cpu']):
        msg = f'{table} is unsized: declare {" and ".join(unsized or ["cpu"])} positive (never the whole host)'
        raise UndeclaredRequest(msg)
    try:
        return (
            parse(f'{table} mem', row['mem'], 'size', positive=True),
            parse(f'{table} wall', row['wall'], 'duration', positive=True),
        )
    except QuantityRefused as unsized_by:
        msg = f'{table} is unsized: {unsized_by} (never the whole host)'
        raise UndeclaredRequest(msg) from unsized_by


def _positive(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


#: The one door to a verdict where the forge's CI performs the ``tests`` role (user ruling 2026-12-05).
CI_TESTS_DOOR: Final = "push; the CI produces the verdict (this repo's tests role is CI: no host request runs it)"


def ci_tests_door(root: Path) -> str:
    """:data:`CI_TESTS_DOOR` when the forge's CI performs *root*'s ``tests`` role, else ``''``.

    A repo whose CI is GitHub (or Gitea) Actions is verified by its Actions, never by a host request (user ruling
    2026-12-05). An unbound role is no CI binding: the offer stands and the request names the binding gap itself.
    """
    try:
        kind = roles.roles_at(root).kind(roles.TESTS)
    except roles.Unbound, UnreadableRemote:
        return ''
    return CI_TESTS_DOOR if kind == roles.CI else ''


def offer_line(root: Path, head: str, arguments: tuple[str, ...]) -> str:
    """The OFFER of this selection to a host that can admit it (D5), or why it cannot be offered.

    Only committed test files at a pushed sha can run elsewhere: a dirty tree is this box's alone.
    """
    if door := ci_tests_door(root):
        return f'Or {door}.'
    files = selection_files(root, arguments)
    if not files or status_paths(root):
        return 'It cannot be offered elsewhere: commit and push the files it selects first.'
    return (
        'Or offer it to a host that admits it: '
        f'{running_interpreter()} -m dev_lab.dev.forge request {TESTS} --sha {head} --paths {" ".join(files)}'
    )


__provenance__ = ('original',)

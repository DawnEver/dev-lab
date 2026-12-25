"""A PART SPLIT ACROSS RUNNERS (D179, user ruling 2026-12-10): N shard jobs, ONE ``tests/<row>`` -- their union.

pytest-xdist splits a run across one runner's workers; a slow OS's legs (:func:`dev_lab.dev.ostiers.shard_counts`)
split across RUNNERS too. A sharded row's matrix entries carry ``shard = "<i>/<N>"`` (:mod:`dev_lab.dev.jobparts`);
each job produces the part as any job does, with :data:`~dev_lab.dev.jobparts.SHARD_VAR` in its producer's
environment, and verify then:

* COLLECTS the part's whole population and runs only its SLICE (:func:`assigned`): the population's test FILES,
  sorted, dealt round-robin -- deterministic on every runner of one tree, a file never split (its fixtures stay
  together; a file-less session row, which every session runs, is dealt to none), and disjoint slices whose union
  is the population;
* POSTS NOTHING: a slice is no part. It writes a run record carrying :data:`SHARD_KEY` -- its index and count, the
  population's digest and size, and the ids it was assigned -- into
  :data:`~dev_lab.dev.jobparts.RECORDS_VAR`, which the job keeps as an artifact.

``python -m dev_lab.dev.partshards gather <sha> --matrix <json> --records <dir>`` (the ``absent-parts`` job, before
anything is posted absent) composes each sharded row (:func:`compose_shards`) and posts the ONE part. THE UNION IS
THE PART: a shard missing, one of another population, environment or tree, or one whose cells did not cover every id
it was assigned is INCONCLUSIVE (:func:`dev_lab.dev.shards.compose`, A MISSING PIECE IS NEVER A PASS), posted
``error`` naming why; a red shard makes the part FAIL; every shard green is a ``full``-scope PASS of the whole part.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.compute.durable import durable_text
from lab_commons.hpc.records import read_record, write_record
from lab_commons.hpc.shell import FULL, INCREMENTAL
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.harness import actions_run
from dev_lab.dev.jobparts import pytest_collector, reads_settled
from dev_lab.dev.localpart import local_record, owners
from dev_lab.dev.ostiers import RECORDS_VAR, SHARD_VAR
from dev_lab.dev.platformparts import PartRefusal, part_context, part_of, post, record_directory
from dev_lab.dev.producer import Owner, owned
from dev_lab.dev.shards import Composed, compose, partition
from dev_lab.dev.test_outcomes import outcomes_dir, read_cells
from dev_lab.dev.verdictenv import POLICY_CHARS

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = [
    'SHARD_KEY',
    'Shard',
    'Sharded',
    'assigned',
    'compose_shards',
    'gather',
    'main',
    'narrowed',
    'shard_fields',
    'sharded_rows',
]

#: The record key a shard's run record carries its place in the set under; a composed part carries none.
SHARD_KEY: Final = 'shard'


@dataclass(frozen=True)
class Shard:
    """Piece *index* (1-based, as a matrix row spells it) of *count*."""

    index: int
    count: int

    @classmethod
    def parse(cls, text: str) -> Shard | None:
        """``"<i>/<N>"`` as a shard, ``''`` as none.

        Raises:
            ValueError: anything else, or an index outside ``1..N``.

        """
        if not text:
            return None
        index, slash, count = text.partition('/')
        if not (slash and index.isdigit() and count.isdigit() and 1 <= int(index) <= int(count)):
            msg = f'shard {text!r}: "<i>/<N>" with 1 <= i <= N (a matrix row\'s shard)'
            raise ValueError(msg)
        return cls(int(index), int(count))

    def __str__(self) -> str:
        """The row spelling, ``<i>/<N>``."""
        return f'{self.index}/{self.count}'


def _file(node: str) -> str:
    return node.split('::', 1)[0]


def _dealt(ids: Sequence[str]) -> set[str]:
    """The file-backed ids of *ids*, the population a shard set deals.

    A session row (``::family::<RULE>``) has no file, and its plugin appends it to EVERY session whatever files a
    slice names, so no slice can own it -- each shard runs or hands it as any run does.
    """
    return {node for node in ids if _file(node)}


def assigned(ids: Sequence[str], shard: Shard) -> tuple[str, ...]:
    """The file-backed ids of *ids* in *shard*'s slice, sorted: whole files, dealt round-robin over the sorted files."""
    population = _dealt(ids)
    files = tuple(sorted({_file(node) for node in population}))
    mine = set(partition(files, shard.index - 1, shard.count))
    return tuple(sorted(node for node in population if _file(node) in mine))


def _digest(ids: set[str]) -> str:
    return hashlib.sha256('\n'.join(sorted(ids)).encode('utf-8')).hexdigest()


def shard_fields(ids: Sequence[str], shard: Shard) -> dict[str, Any]:
    """What a shard's record says of its place: index, count, the dealt population's digest and size, its ids."""
    population = _dealt(ids)
    return {
        'index': shard.index,
        'count': shard.count,
        'population': _digest(population),
        'size': len(population),
        'assigned': list(assigned(ids, shard)),
    }


@dataclass(frozen=True)
class Sharded:
    """A producer's run narrowed to one shard: the slice it runs, and where its record goes instead of a post."""

    root: Path
    part: str
    shard: Shard
    population: tuple[str, ...]
    records: Path

    def post(self, log: Path, commit: str | None, *, settled: bool) -> str:
        """Write the shard's run record, never a post; one line. An unsettled run writes none: the shard is missing."""
        if commit is None or not settled:
            return f'shard {self.shard} of {self.part}: no record -- the run was unsettled or about no commit'
        cells, flaky = read_cells(outcomes_dir(log))
        owner = owners(self.root, commit, list(cells), pytest_collector(self.root))
        record = local_record(
            self.root,
            sha=commit,
            part=self.part,
            scope=INCREMENTAL,
            req=log.stem,
            cells=cells,
            owned=owner,
            flaky=flaky,
        )
        path = write_record({**record, SHARD_KEY: shard_fields(self.population, self.shard)}, self.records)
        return f'shard {self.shard} of {self.part}: record {path} (partshards gathers tests/{self.part})'


def narrowed(
    root: Path, part: str, arguments: tuple[str, ...], env: Mapping[str, str]
) -> tuple[tuple[str, ...], Sharded | None]:
    """*arguments* (a part's selection) narrowed to the shard *env* names, and that shard; unchanged without one.

    The slice's files are handed to pytest as an ``@argsfile`` beside the records, never on the command line.

    Raises:
        ValueError: a shard is named outside a part, or malformed.

    """
    given = env
    shard = Shard.parse(given.get(SHARD_VAR, ''))
    if shard is None:
        return arguments, None
    if not part or not given.get(RECORDS_VAR):
        msg = f'{SHARD_VAR}={shard}: a shard is a slice of a part (--part) writing its record to {RECORDS_VAR}'
        raise ValueError(msg)
    population = tuple(pytest_collector(root, arguments)(''))
    records = Path(given[RECORDS_VAR])
    listed = records / f'slice-{shard.index}-of-{shard.count}.txt'  # an argsfile: a Windows argv is 32767 chars
    durable_text(listed, ''.join(f'{one}\n' for one in sorted({_file(node) for node in assigned(population, shard)})))
    return (*arguments, f'@{listed}'), Sharded(root, part, shard, population, records)


def sharded_rows(matrix: Mapping[str, Any]) -> dict[str, int]:
    """``{row: shard count}`` of every sharded row of *matrix* (a :func:`dev_lab.dev.jobparts.matrix`)."""
    counts: dict[str, int] = {}
    for row in matrix['include']:
        if shard := Shard.parse(row.get('shard', '')):
            counts[row['part']] = shard.count
    return counts


def _outcome(record: Mapping[str, Any]) -> Conclusion:
    try:
        return part_of(record).result
    except PartRefusal:
        return Conclusion.INCONCLUSIVE


def _refused(reason: str, count: int) -> tuple[Composed, None]:
    return Composed(Conclusion.INCONCLUSIVE, reason, count, count), None


def _env_split(records: Mapping[int, Mapping[str, Any]], count: int) -> str:
    """Which shards of ONE tree ran which env, and the ``resolved`` lines each env alone holds; else ``''``.

    Measured 2026-12-17: one run's shards resolved two interpreters (a runner image's Python moved a patch mid-run).
    The words lead with the lines, since a status keeps only :data:`~dev_lab.dev.statuscontinuation.DESCRIPTION_LIMIT`
    characters of them; an env whose record lists none is named by its key.
    """
    shards: dict[str, list[int]] = {}
    for index in range(1, count + 1):
        shards.setdefault(str(records[index].get('env', '')), []).append(index)
    if len(shards) == 1 or len({str(records[index]['sha']) for index in range(1, count + 1)}) != 1:
        return ''
    lines = {env: list(records[held[0]].get('resolved', ())) for env, held in shards.items()}
    common = set.intersection(*(set(listed) for listed in lines.values()))
    only = {env: ' '.join(line for line in listed if line not in common) for env, listed in lines.items()}
    named = (
        f'{",".join(map(str, held))}/{count} {only[env] or f"env={env[:POLICY_CHARS]}"}' for env, held in shards.items()
    )
    return f'shard envs differ over one tree: {"; ".join(named)}'


def compose_shards(records: Mapping[int, Mapping[str, Any]], count: int) -> tuple[Composed, dict[str, Any] | None]:
    """The part *records* (shard index -> its record) of a *count*-shard set compose to, and its merged record.

    The merged record is ``None`` when the set is INCONCLUSIVE: missing, of mixed populations, short of its slices,
    or of one tree in two envs -- whose words name each env's shards and the resolved lines they differ by.
    """
    rows = tuple(
        (str(one['sha']), str(one.get('env', '')), _outcome(one)) if (one := records.get(index)) else None
        for index in range(1, count + 1)
    )
    if any(row is None for row in rows):
        return compose(rows, count), None
    places = [records[index][SHARD_KEY] for index in range(1, count + 1)]
    if (split := _env_split(records, count)) or len({(p['population'], p['size'], p['count']) for p in places}) != 1:
        return _refused(split or f'the {count} shards name different populations -- slices of different wholes', count)
    for index, place in enumerate(places, start=1):
        if uncovered := sorted(set(place['assigned']) - set(records[index]['cells'])):
            said = f'shard {index}/{count} did not cover {len(uncovered)} assigned id(s): {uncovered[:3]}'
            return _refused(said, count)
    union = [node for place in places for node in place['assigned']]
    if len(union) != len(set(union)) or len(union) != places[0]['size']:
        return _refused(f'the slices hold {len(union)} ids for a population of {places[0]["size"]}', count)
    composed = compose(rows, count)
    if composed.result is Conclusion.INCONCLUSIVE:
        return composed, None
    first = {key: value for key, value in records[1].items() if key != SHARD_KEY}
    cells = {node: cell for index in range(1, count + 1) for node, cell in records[index]['cells'].items()}
    flaky = sorted({node for index in range(1, count + 1) for node in records[index].get('flaky', ())})
    merged = {**first, 'cells': cells, 'flaky': flaky, 'scope': FULL, 'req': f'{first["req"]}-shards{count}'}
    return composed, merged


def _shard_records(directory: Path, sha: str, row: str) -> dict[int, dict[str, Any]]:
    found: dict[int, dict[str, Any]] = {}
    for path in sorted(directory.rglob('run-*.json.gz')) if directory.is_dir() else ():
        record = read_record(path)
        if record.get('sha') == sha and record.get('platform') == row and SHARD_KEY in record:
            found.setdefault(int(record[SHARD_KEY]['index']), record)
    return found


def gather(root: Path, sha: str, matrix: Mapping[str, Any], directory: Path, *, client: Client) -> list[str]:
    """Compose and post every sharded row of *matrix* at *sha* from the shard records under *directory*; the lines.

    It ends once the forge reads each post back (:func:`~dev_lab.dev.jobparts.reads_settled`): the job's next step asks
    which parts are absent, and a list lagging the posts made it write ``absent`` over four passes (2026-12-25).
    """
    lines: list[str] = []
    for row, count in sorted(sharded_rows(matrix).items()):
        composed, merged = compose_shards(_shard_records(directory, sha, row), count)
        if merged is None:
            description = owned(Owner.ENVIRONMENT, f'shards unsettled: {composed.reason}')
            status_post(
                client, sha, context=part_context(row), state='error', description=description,
                target_url=actions_run().url,
            )  # fmt: skip
            lines.append(f'{part_context(row)}: error {description}')
            continue
        lines.append(post(root, write_record(merged, record_directory(root, sha))))
    late = [one for one in map(part_context, sorted(sharded_rows(matrix))) if not reads_settled(client, sha, one)]
    return [*lines, *(f'{one}: posted, and not read back yet' for one in late)]


def main(argv: Sequence[str] | None = None) -> int:
    """``gather <sha> --matrix <json> --records <dir>``: post each sharded row's composed part."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.partshards', description='compose sharded parts')
    verbs = parser.add_subparsers(dest='verb', required=True)
    gathering = verbs.add_parser('gather', help="compose each sharded row's shard records and post its one part")
    gathering.add_argument('sha')
    gathering.add_argument('--matrix', required=True, help="the run's parts matrix (the parts job's output)")
    gathering.add_argument('--records', type=Path, required=True, help="where the shard jobs' records were fetched")
    gathering.add_argument('--root', type=Path, default=Path.cwd(), help='the checkout the parts are posted from')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    matrix: dict[str, Any] = json.loads(args.matrix) if args.matrix else {'include': []}
    for line in gather(args.root, args.sha, matrix, args.records, client=client_for(args.root)):
        emit(f'[partshards] {line}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


__provenance__ = ('original',)

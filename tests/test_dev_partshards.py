"""D179 (B): a part split across N runners is ONE part -- the union of every shard, or not settled at all."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import _CI_JOB_ENV
from lab_commons.hpc.testcells import TestCell
from lab_commons.outcomes import Cell, Conclusion, Reason, Status

from dev_lab.dev import partshards
from dev_lab.dev.ostiers import RECORDS_VAR, SHARD_VAR
from dev_lab.dev.partshards import Shard
from dev_lab.dev.producer import Owner, owned

SHA = 'b' * 40
IDS = (
    'tests/test_a.py::one',
    'tests/test_a.py::two',
    'tests/test_b.py::one',
    'tests/test_c.py::one',
    'tests/test_d.py::one',
)


def _cell(word: str) -> dict[str, object]:
    status = Status(word)
    return TestCell(Cell(status, reason=None if status is Status.OK else Reason('x', 'why'))).to_plain()


def _shard_record(shard: Shard, words: dict[str, str] | None = None, *, env: str = 'e' * 64) -> dict[str, Any]:
    assigned = partshards.assigned(IDS, shard)
    cells = {node: _cell((words or {}).get(node, 'ok')) for node in assigned}
    return {
        'sha': SHA,
        'platform': 'base@windows',
        'scope': 'incremental',
        'req': f'verify-{shard.index}',
        'cells': cells,
        'flaky': [],
        'handed': {'tests/test_f.py::one': 'femm'},
        'env': env,
        partshards.SHARD_KEY: partshards.shard_fields(IDS, shard),
    }


def test_a_shard_is_parsed_from_its_row_and_a_malformed_one_is_refused() -> None:
    assert Shard.parse('2/4') == Shard(2, 4)
    assert Shard.parse('') is None
    for bad in ('0/4', '5/4', '1/0', 'two/4', '1-4'):
        with pytest.raises(ValueError, match='shard'):
            Shard.parse(bad)


def test_the_split_is_deterministic_by_file_disjoint_and_covers_the_whole_population() -> None:
    pieces = [partshards.assigned(IDS, Shard(index, 3)) for index in (1, 2, 3)]
    assert pieces == [partshards.assigned(tuple(reversed(IDS)), Shard(index, 3)) for index in (1, 2, 3)], (
        'the order ids arrive in never moves one'
    )
    assert sorted(node for piece in pieces for node in piece) == sorted(IDS)
    assert {node.split('::')[0] for node in pieces[0]} == {'tests/test_a.py', 'tests/test_d.py'}, (
        'a file stays whole in one shard'
    )
    assert partshards.assigned(IDS, Shard(1, 1)) == IDS


def test_a_session_row_of_no_file_is_dealt_to_no_shard_and_the_part_still_settles() -> None:
    family = ('::family::ENV-IS-READ-ONCE', '::family::REM-RETIRED')
    population = (*family, *IDS)
    pieces = [partshards.assigned(population, Shard(index, 2)) for index in (1, 2)]
    assert sorted(node for piece in pieces for node in piece) == sorted(IDS), (
        'a session row runs in every shard (its plugin appends it to every session): no slice owns it'
    )
    assert partshards.shard_fields(population, Shard(1, 2))['size'] == len(IDS)
    records = {}
    for index in (1, 2):
        record = _shard_record(Shard(index, 2))
        record['handed'] = {**record['handed'], **dict.fromkeys(family, 'femm')}
        record[partshards.SHARD_KEY] = partshards.shard_fields(population, Shard(index, 2))
        records[index] = record
    composed, merged = partshards.compose_shards(records, 2)
    assert composed.result is Conclusion.PASS, composed.reason
    assert merged is not None


def test_every_shard_passing_composes_one_full_record_of_the_whole_part() -> None:
    records = {index: _shard_record(Shard(index, 3)) for index in (1, 2, 3)}
    composed, merged = partshards.compose_shards(records, 3)
    assert composed.result is Conclusion.PASS
    assert merged is not None
    assert sorted(merged['cells']) == sorted(IDS)
    assert merged['scope'] == 'full'
    assert partshards.SHARD_KEY not in merged
    assert merged['platform'] == 'base@windows'


def test_one_red_shard_fails_the_part() -> None:
    records = {index: _shard_record(Shard(index, 2)) for index in (1, 2)}
    records[2] = _shard_record(Shard(2, 2), {'tests/test_b.py::one': 'rejected'})
    composed, merged = partshards.compose_shards(records, 2)
    assert composed.result is Conclusion.FAIL
    assert merged is not None, 'a FAIL is a verdict: it is posted'


def test_a_red_step_of_one_shard_fails_the_part_and_is_kept_in_its_record() -> None:
    """The types ratchet runs in one shard; its red names no file, so it is no shard's slice and still counts."""
    records = {index: _shard_record(Shard(index, 2)) for index in (1, 2)}
    records[1]['cells']['::verify::pyright'] = _cell('rejected')
    composed, merged = partshards.compose_shards(records, 2)
    assert composed.result is Conclusion.FAIL
    assert merged is not None
    assert '::verify::pyright' in merged['cells']


def test_a_missing_shard_leaves_the_part_unsettled() -> None:
    records = {1: _shard_record(Shard(1, 3)), 3: _shard_record(Shard(3, 3))}
    composed, merged = partshards.compose_shards(records, 3)
    assert composed.result is Conclusion.INCONCLUSIVE
    assert merged is None
    assert '[1]' in composed.reason, 'the missing shard is named by its 0-based index'


def test_a_shard_that_did_not_cover_its_slice_leaves_the_part_unsettled() -> None:
    records = {index: _shard_record(Shard(index, 2)) for index in (1, 2)}
    first = _shard_record(Shard(1, 2))
    cells: dict[str, object] = dict(first['cells'])
    cells.pop(next(iter(cells)))
    records[1] = {**first, 'cells': cells}
    composed, merged = partshards.compose_shards(records, 2)
    assert composed.result is Conclusion.INCONCLUSIVE
    assert merged is None
    assert 'did not cover' in composed.reason


def test_shards_of_different_populations_or_envs_are_not_one_part() -> None:
    other = _shard_record(Shard(2, 2))
    other[partshards.SHARD_KEY] = {**partshards.shard_fields(IDS, Shard(2, 2)), 'population': '0' * 64}
    composed, _merged = partshards.compose_shards({1: _shard_record(Shard(1, 2)), 2: other}, 2)
    assert composed.result is Conclusion.INCONCLUSIVE
    assert 'population' in composed.reason
    split = {1: _shard_record(Shard(1, 2)), 2: _shard_record(Shard(2, 2), env='f' * 64)}
    assert partshards.compose_shards(split, 2)[0].result is Conclusion.INCONCLUSIVE


def test_shards_of_one_tree_in_two_envs_name_which_shard_ran_which_and_the_line_they_differ_by() -> None:
    """One tree in two envs: the posted evidence names each env's shards and the resolved line they differ by.

    Measured 2026-12-17 (tests/base@macos): Homebrew's python@3.14 moved a patch mid-run, so shard 4 of 4 resolved
    another interpreter. The evidence must survive a status's cut.

    PLANTED CONTROL: records carrying no ``resolved`` list still name the split, by env key.
    """
    common = ['pytest==9.0.1', 'ruff==0.14.0']
    records = {
        index: {**_shard_record(Shard(index, 4)), 'resolved': ['cpython-3.14.10-darwin', *common]}
        for index in (1, 2, 3)
    }
    records[4] = {**_shard_record(Shard(4, 4), env='f' * 64), 'resolved': ['cpython-3.14.11-darwin', *common]}
    composed, merged = partshards.compose_shards(records, 4)
    assert composed.result is Conclusion.INCONCLUSIVE
    assert merged is None
    posted = owned(Owner.ENVIRONMENT, f'shards unsettled: {composed.reason}')
    assert '1,2,3/4 cpython-3.14.10-darwin' in posted, posted
    assert '4/4 cpython-3.14.11-darwin' in posted, posted
    assert 'pytest' not in posted, 'a line every shard resolved is no difference'
    bare = {index: _shard_record(Shard(index, 4)) for index in (1, 2, 3)} | {
        4: _shard_record(Shard(4, 4), env='f' * 64)
    }
    said = partshards.compose_shards(bare, 4)[0].reason
    assert f'1,2,3/4 env={"e" * 8}' in said, said
    assert f'4/4 env={"f" * 8}' in said, said


def test_the_sharded_rows_of_a_matrix_are_grouped_with_their_count() -> None:
    matrix = {
        'include': [
            {'part': 'base', 'runs-on': 'ubuntu-latest'},
            {'part': 'base@windows', 'runs-on': 'windows-latest', 'shard': '1/2'},
            {'part': 'base@windows', 'runs-on': 'windows-latest', 'shard': '2/2'},
        ]
    }
    assert partshards.sharded_rows(matrix) == {'base@windows': 2}


def test_a_producer_named_a_shard_runs_its_slice_from_an_argsfile_and_without_one_runs_unchanged(
    tmp_path: Path, monkeypatch
) -> None:
    """The slice goes to pytest as ``@file`` (a Windows argv is 32767 chars); no shard leaves the arguments alone."""
    monkeypatch.setattr(partshards, 'pytest_collector', lambda _root, _arguments: lambda _expression: list(IDS))
    records = tmp_path / 'records'
    env = {partshards.SHARD_VAR: '2/3', partshards.RECORDS_VAR: str(records)}
    arguments, sharded = partshards.narrowed(tmp_path, 'base@windows', ('-m', 'not femm'), env)
    assert sharded is not None
    assert sharded.shard == Shard(2, 3)
    assert arguments[:2] == ('-m', 'not femm')
    listed = Path(arguments[2].removeprefix('@'))
    assert listed.read_text(encoding='utf-8').splitlines() == ['tests/test_b.py']
    assert partshards.narrowed(tmp_path, 'base', ('-m', 'x'), {}) == (('-m', 'x'), None), 'PLANTED CONTROL'
    with pytest.raises(ValueError, match='--part'):
        partshards.narrowed(tmp_path, '', (), env)


def test_a_shard_jobs_slice_never_reaches_a_test() -> None:
    """A sharded producer's ``DEV_LAB_SHARD``/``..._RECORDS`` are its own: a test's ``verify.main`` inherited them.

    Measured at bc9444d283a1 (tests/base@windows and @macos, 4 shards): every in-process ``verify.main([])`` read the
    job's shard without a ``--part`` and refused (:func:`partshards.narrowed`), so 19 verify tests failed off Linux.
    """
    assert _CI_JOB_ENV.fullmatch(SHARD_VAR)
    assert _CI_JOB_ENV.fullmatch(RECORDS_VAR)
    assert not _CI_JOB_ENV.fullmatch('DEV_LAB_SHARDS'), 'PLANTED CONTROL: only the two names'


def test_shards_whose_records_share_one_file_name_are_each_read_from_their_own_directory(tmp_path: Path) -> None:
    """A record is named to the second, so two shards that end together write one name (seen 2026-12-23)."""
    for index in (1, 2):
        path = tmp_path / f'shard-windows-{index}' / f'run-{SHA}-base@windows-verify-20261223T060123Z.json.gz'
        path.parent.mkdir()
        path.write_bytes(gzip.compress(json.dumps(_shard_record(Shard(index, 2))).encode()))
    found = partshards._shard_records(tmp_path, SHA, 'base@windows')
    assert sorted(found) == [1, 2]

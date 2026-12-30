"""PARTS: one per need-set, derived from the suite; a strict part from a run record; one declared producer."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import NoReturn

import pytest
from _forge_fake import git_out, make_repo, run_git
from lab_commons.hpc import __main__ as hpc_cli
from lab_commons.hpc.grants import Machine
from lab_commons.hpc.needsets import BASE, Vocabulary, read_vocabulary
from lab_commons.hpc.records import write_record
from lab_commons.hpc.shell import nothing_collected
from lab_commons.hpc.testcells import TestCell
from lab_commons.hpc.tree import NotSubmitted
from lab_commons.outcomes import Cell, Conclusion, Expectation, Reason, Status

from dev_lab.dev import forgerunpost, localpart, platformparts, producer
from dev_lab.dev.forgeoutbox import PostFailed
from dev_lab.dev.forgerunstate import Run
from dev_lab.dev.forgestatus import CommitStatus, state_for
from dev_lab.dev.producer import Owner, ProducerExit, owned, release_reason
from dev_lab.dev.verdictenv import verdict_env_record

SHA = 'a' * 40

PYPROJECT = """
[tool.lab_commons.tests]
resources = ["femm", "windows"]
"""


def _cell(word: str) -> TestCell:
    """A test cell by status word; ``xfail`` is REJECTED under an expectation of REJECTED."""
    if word == 'xfail':
        return TestCell(Cell(Status.REJECTED, reason=Reason('expected')), Expectation(Status.REJECTED, 'issue 7'))
    status = Status(word)
    return TestCell(Cell(status, reason=None if status in (Status.OK, Status.PENDING) else Reason('x', 'why')))


def _record(statuses: dict[str, str], handed: dict[str, str] | None = None, part: str = BASE) -> dict[str, object]:
    return {
        'sha': SHA,
        'platform': part,
        'system': 'linux-x86_64/glibc2.28',
        'scope': 'full',
        'req': 't0',
        'cluster': 'login.ada',
        'python': '3.13.1',
        'plan': {},
        'cells': {node: _cell(word).to_plain() for node, word in statuses.items()},
        'handed': handed or {},
    }


def test_the_part_is_derived_strictly_from_the_run() -> None:
    passing = _record(
        {'t::a': 'ok', 't::b': 'not_applicable', 't::c': 'xfail'},
        {'t::f': 'femm', 't::m': 'femm+windows'},
    )
    part = platformparts.part_of(passing)
    assert (part.platform, part.scope, part.result, part.state) == (BASE, 'full', Conclusion.PASS, 'success'), (
        "part and scope are the record's"
    )
    assert (part.ran, part.hands) == (3, {'femm': 1, 'femm+windows': 1})
    assert part.description() == 'scope=full ran=3 hands=femm:1,femm+windows:1'
    waiting = platformparts.part_of(passing | {'awaiting': {'t::long': 900.0}})
    assert (waiting.ran, waiting.awaiting) == (part.ran, 1), 'not run is counted apart, never as run'
    for bad in ('rejected', 'unavailable'):
        failing = platformparts.part_of(_record({'t::a': 'ok', 't::x': 'rejected', 't::y': bad}))
        assert (failing.result, failing.state) == (Conclusion.FAIL, 'failure'), 'a decided miss fails whatever else'


@pytest.mark.parametrize('unanswered', ['infra', 'pending', 'error', 'out_of_memory', 'timeout'])
def test_a_part_with_an_unanswered_id_is_inconclusive_and_never_posted(unanswered: str) -> None:
    """Measured 2026-10-09: 50349 ids lost to a build that never made a venv were written as a FAIL."""
    with pytest.raises(platformparts.PartRefusal, match=r'INCONCLUSIVE: 1 of 2 .*t::x'):
        platformparts.part_of(_record({'t::a': 'ok', 't::x': unanswered}))
    with pytest.raises(platformparts.PartRefusal, match='covers no test'):
        platformparts.part_of(_record({}, {'t::f': 'femm'}))


def test_a_part_with_a_flaky_id_is_inconclusive_and_never_posted() -> None:
    """A single run's conclusion is decided: the same id decided both ways proves nothing about it."""
    with pytest.raises(platformparts.PartRefusal, match=r'decided both ways \(t::a\)'):
        platformparts.part_of(_record({'t::a': 'ok'}) | {'flaky': ['t::a']})


def test_a_record_handing_off_its_own_ids_or_to_no_part_is_refused() -> None:
    """PLANTED CONTROL: base handing off a base id is a selection defect, not a part."""
    with pytest.raises(platformparts.PartRefusal, match='of its own part: t::a'):
        platformparts.part_of(_record({'t::b': 'ok'}, {'t::a': BASE}))
    with pytest.raises(platformparts.PartRefusal, match='to no part: t::a'):
        platformparts.part_of(_record({'t::b': 'ok'}, {'t::a': ''}))


def test_the_description_round_trips_through_a_status() -> None:
    part = platformparts.Part('femm+windows', 'full', Conclusion.FAIL, ran=7, hands={BASE: 1})
    status = CommitStatus(platformparts.part_context('femm+windows'), part.state, part.description(), 'u')
    parts, problems = platformparts.parts_of([status, CommitStatus('ci/foreign', 'success', 'not a part', '')])
    assert parts == {'femm+windows': part}
    assert problems == ()
    _, claimed = platformparts.parts_of([CommitStatus('tests/base', 'pending', 'claim machine=G', '')])
    assert 'not a settled part' in claimed[0]


def test_a_failed_part_names_its_first_red_ids_and_round_trips() -> None:
    """EVERY-WALL-TEACHES: a FAIL names its first red ids, then ``+K more``; a seat needs no other read to start."""
    reds = {f't::r{n}': 'rejected' for n in range(7)}
    part = platformparts.part_of(_record({'t::a': 'ok', **reds}))
    assert (part.failed, part.failing) == (7, tuple(f't::r{n}' for n in range(5)))
    assert part.description().endswith(' failing=7: t::r0, t::r1, t::r2, t::r3, t::r4, +2 more')
    one = platformparts.part_of(_record({'t::a': 'ok', 't::x': 'rejected'}))
    assert one.description() == 'scope=full ran=2 hands=- failing=1: t::x'
    for posted in (part, one):
        status = CommitStatus(platformparts.part_context(BASE), posted.state, posted.description(), 'u')
        assert platformparts.parts_of([status])[0] == {BASE: posted}


def _posted(*parts: platformparts.Part) -> list[CommitStatus]:
    return [CommitStatus(platformparts.part_context(one.platform), one.state, one.description(), '') for one in parts]


def test_the_env_and_policy_round_trip_and_key_the_fact() -> None:
    """CONTRACT 1: (part, env, policy) is one fact: ANOTHER env keeps the first post, the SAME replaces it.

    PLANTED CONTROL: were env not in the key, the later PASS would be the only fact and the FAIL lost.
    """
    fail_a = platformparts.Part(BASE, 'full', Conclusion.FAIL, ran=3, env='aaaaaaaa', policy='11111111')
    pass_b = dataclasses.replace(fail_a, result=Conclusion.PASS, env='bbbbbbbb')
    history = _posted(fail_a, pass_b)
    assert platformparts.facts_of(history) == {fail_a.fact: fail_a, pass_b.fact: pass_b}
    assert platformparts.parts_of(history)[0] == {BASE: pass_b}, 'unpinned: the latest post, as before'
    assert platformparts.parts_of(history, policy='11111111')[0] == {BASE: fail_a}, 'a FAIL of the policy outranks'
    assert platformparts.parts_of(history, policy='22222222')[0] == {}, 'another policy is no fact of this one'
    again = [*history, *_posted(dataclasses.replace(pass_b, env='aaaaaaaa'))]
    assert platformparts.parts_of(again, policy='11111111')[0][BASE].result is Conclusion.PASS


def test_a_declared_required_part_stands_even_unposted_and_a_part_names_its_env() -> None:
    """CONTRACT 2: *required* is the declaration's, not what was posted; under a policy a part names its env."""
    passed = platformparts.Part(BASE, 'full', Conclusion.PASS, ran=3, env='aaaaaaaa', policy='11111111')
    assert platformparts.standing(_posted(passed), head=SHA, policy='11111111').result is Conclusion.PASS
    missing = platformparts.standing(_posted(passed), head=SHA, required=frozenset({'jmag'}), policy='11111111')
    assert missing.result is Conclusion.INCONCLUSIVE
    assert any('missing the required jmag part' in problem for problem in missing.problems)
    nameless = _posted(dataclasses.replace(passed, env=''))
    assert platformparts.standing(nameless, head=SHA, policy='11111111').result is Conclusion.INCONCLUSIVE


def test_the_required_parts_are_read_from_the_commits_declaration(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    (repo / 'pyproject.toml').write_text('[tool.dev_lab.parts]\nrequired = ["jmag"]\n', encoding='utf-8')
    run_git(repo, 'add', 'pyproject.toml')
    run_git(repo, 'commit', '-q', '-m', 'declare')
    assert platformparts.required_at(repo, git_out(repo, 'rev-parse', 'HEAD')) == {BASE, 'jmag'}
    (repo / 'pyproject.toml').write_text('[tool.dev_lab.parts]\nrequired = ["No Part"]\n', encoding='utf-8')
    run_git(repo, 'commit', '-q', '-am', 'bad')
    with pytest.raises(platformparts.UndeclaredPart, match='required names no part'):
        platformparts.required_at(repo, git_out(repo, 'rev-parse', 'HEAD'))


def test_a_commits_parts_are_derived_from_what_its_parts_hand_to() -> None:
    """Nothing posted: base alone is known. A posted part names every part it handed ids to."""
    assert platformparts.derived([]) == (BASE,)
    base = platformparts.Part(BASE, 'full', Conclusion.PASS, ran=2, hands={'femm': 3, 'jmag': 1})
    posted = [CommitStatus('tests/base', base.state, base.description(), '')]
    assert platformparts.derived(posted) == (BASE, 'femm', 'jmag')


def test_every_id_belongs_to_exactly_one_part() -> None:
    owners = {'t::a': BASE, 't::f': 'femm', 't::w': 'windows'}
    for part in (BASE, 'femm', 'windows'):
        mine, handed = platformparts.split(owners, part)
        assert set(mine).isdisjoint(handed), part
        assert set(mine) | set(handed) == set(owners), part
    assert platformparts.split(owners, 'femm') == (['t::f'], {'t::a': BASE, 't::w': 'windows'})


def test_a_part_selects_from_its_own_collection_without_reading_any_ledger(tmp_path: Path, monkeypatch) -> None:
    """No part is recorded anywhere, and femm+windows still selects: it reads only the vocabulary and ids."""
    monkeypatch.setattr(platformparts, 'vocabulary_at', lambda _root, _sha: read_vocabulary(PYPROJECT))
    collected = {'': ['t::a', 't::f', 't::fw'], 'femm': ['t::f', 't::fw'], 'windows': ['t::fw']}
    mine, handed = platformparts.select(tmp_path, SHA, 'femm+windows', collect=collected.__getitem__)
    assert mine == ['t::fw']
    assert handed == {'t::a': BASE, 't::f': 'femm'}
    with pytest.raises(ValueError, match='not a part name'):
        platformparts.select(tmp_path, SHA, 'windows+femm', collect=collected.__getitem__)


def test_the_cli_queues_the_part_with_its_record_and_flushes(tmp_path: Path, monkeypatch, capsys) -> None:
    source = write_record(_record({'t::a': 'ok'}), tmp_path / 'runs')
    queued: list = []
    monkeypatch.setattr(platformparts, 'enqueue', lambda _root, post, *, record: queued.append((post, record)))
    monkeypatch.setattr(platformparts, 'flush', lambda _root: ['status: held tests/base'])
    assert platformparts.main(['post', str(source), '--root', str(tmp_path)]) == 0
    post, record = queued[0]
    assert (post.sha, post.context, post.state, post.description) == (
        SHA,
        'tests/base',
        'success',
        'scope=full ran=1 hands=-',
    )
    assert record == source
    assert 'status: held tests/base' in capsys.readouterr().out
    empty = write_record({**_record({}), 'req': 't1'}, tmp_path / 'runs')
    assert platformparts.main(['post', str(empty), '--root', str(tmp_path)]) == 1
    assert len(queued) == 1, 'a refused part is never queued'


DECLARED = """
[tool.lab_commons.hpc]
needs = ["cargo", "cc"]
collect = "tests"

[tool.dev_lab.parts]
output = "output/logs"

[tool.lab_commons.tests]
resources = ["femm", "jmag"]
produce = ["scripts/gate/runner.py", "part", "{part}", "--full"]
"""


def _checkout(tmp_path: Path, pyproject: str, remote: str = 'git@forge.example.org:o/r.git') -> tuple[Path, str]:
    """A repo whose COMMIT carries *pyproject*, and that commit; the working tree then declares nothing."""
    repo = make_repo(tmp_path, remote)
    (repo / 'pyproject.toml').write_text(pyproject, encoding='utf-8')
    run_git(repo, 'add', 'pyproject.toml')
    run_git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'declare')
    (repo / 'pyproject.toml').write_text('', encoding='utf-8')
    return repo, git_out(repo, 'rev-parse', 'HEAD')


def test_the_cluster_part_is_filled_from_the_declarations_alone(tmp_path: Path) -> None:
    """The build (its derived sync, needs) is NOT in it: hpc reads it from the commit itself."""
    repo, sha = _checkout(tmp_path, DECLARED)
    part = platformparts.cluster_part(repo, sha)
    assert (part.repo_url, part.collect) == ('https://forge.example.org/o/r.git', 'tests')
    assert part.output.relative_to(repo).parts[:2] == ('output', 'logs')
    assert part.output.relative_to(repo).parts[-2:] == ('parts', sha)
    assert part.outputs == (), 'nothing is uploaded by default'


def test_the_cluster_part_carries_the_declared_outputs_and_a_malformed_list_is_refused(tmp_path: Path) -> None:
    declared = DECLARED.replace('collect = "tests"\n', 'collect = "tests"\noutputs = ["f/*.h5"]\n')
    for name in ('ok', 'bad'):
        (tmp_path / name).mkdir()
    repo, sha = _checkout(tmp_path / 'ok', declared)
    assert platformparts.cluster_part(repo, sha).outputs == ('f/*.h5',)
    repo, sha = _checkout(tmp_path / 'bad', declared.replace('["f/*.h5"]', '"f/*.h5"'))
    with pytest.raises(platformparts.UndeclaredPart, match=r'\[tool\.lab_commons\.hpc\] outputs'):
        platformparts.cluster_part(repo, sha)


@pytest.mark.parametrize('part', [BASE, 'jmag', 'femm+jmag'])
def test_every_part_runs_the_one_declared_producer_told_its_part(tmp_path: Path, part: str) -> None:
    """The argv is the one the CLAIMED COMMIT declares (the working tree is emptied), {part} filled."""
    repo, sha = _checkout(tmp_path, DECLARED)
    assert platformparts.producer_argv(repo, part, sha=sha) == ['scripts/gate/runner.py', 'part', part, '--full']


@pytest.mark.parametrize(
    ('produce', 'named'),
    [
        ('', r'\[tool\.lab_commons\.tests\] produce as a non-empty array'),
        ('produce = ["-m", "dev_lab.dev.verify"]\n', r'must carry \{part\}'),
    ],
)
def test_a_producer_never_told_its_part_is_refused(tmp_path: Path, produce: str, named: str) -> None:
    """PLANTED CONTROL: the full declaration fills the argv; dropping {part} or the producer refuses by key."""
    line = 'produce = ["scripts/gate/runner.py", "part", "{part}", "--full"]\n'
    repo, sha = _checkout(tmp_path, DECLARED.replace(line, produce))
    with pytest.raises(platformparts.UndeclaredPart, match=named):
        platformparts.producer_argv(repo, BASE, sha=sha)


@pytest.mark.parametrize(
    ('drop', 'named'),
    [
        ('[tool.lab_commons.hpc]\n', r'declares no \[tool\.lab_commons\.hpc\] table'),
        ('output = "output/logs"\n', r'\[tool\.dev_lab\.parts\] output'),
    ],
)
def test_a_missing_cluster_declaration_is_refused_naming_its_key(tmp_path: Path, drop: str, named: str) -> None:
    """PLANTED CONTROL: the full declaration fills the part; removing one key refuses by that key."""
    assert DECLARED.count(drop) == 1
    repo, sha = _checkout(tmp_path, DECLARED.replace(drop, ''))
    with pytest.raises(platformparts.UndeclaredPart, match=named):
        platformparts.cluster_part(repo, sha)


def test_a_hand_run_submit_whose_build_failed_exits_inconclusive_naming_its_log(monkeypatch, capsys) -> None:
    """``hpc run submit`` by hand: a build that submitted nothing exits 3 (INCONCLUSIVE) and names its log.

    The tick's half is ``test_dev_forgerun::test_a_failed_build_is_released_inconclusive_naming_its_log``.
    """
    log = '/ci/native/k.log'

    def failed_build(*_a: object, **_k: object) -> NoReturn:
        msg = f'the build for {SHA[:12]} failed on h, nothing was submitted; log={log}'
        raise NotSubmitted(msg)

    monkeypatch.setattr(hpc_cli, 'load_grants', lambda: Machine(session=None, grants=()))
    monkeypatch.setattr(hpc_cli, 'builds_at', lambda *_a, **_k: ())
    monkeypatch.setattr(hpc_cli, 'vocabulary_at', lambda *_a: Vocabulary())
    monkeypatch.setattr(hpc_cli, 'submitter', lambda: None)
    monkeypatch.setattr(hpc_cli, 'submit_run', failed_build)
    flags = ['--repo-url', 'u', '--collect', 't']
    assert hpc_cli.main(['run', 'submit', '--sha', SHA, '--scope', 'full', *flags]) == ProducerExit.INCONCLUSIVE
    assert log in capsys.readouterr().err


def _status(part: str, state: str = 'success', *, scope: str = 'full', hands: str = '-') -> CommitStatus:
    return CommitStatus(f'tests/{part}', state, f'scope={scope} ran=2 hands={hands}', '')


def test_the_standing_requires_base_and_every_part_handed_to() -> None:
    """PASS only when base and every derived part stand; a FAIL part is FAIL whatever else; unsettled otherwise."""
    assert platformparts.standing([_status(BASE)], head=SHA).result is Conclusion.PASS
    assert platformparts.standing([], head=SHA).result is Conclusion.INCONCLUSIVE
    assert platformparts.standing([_status('jmag')], head=SHA).result is Conclusion.INCONCLUSIVE, (
        'no base: nothing proves the rest'
    )
    assert platformparts.standing([_status(BASE, hands='femm+windows:1')], head=SHA).result is Conclusion.INCONCLUSIVE
    both = [_status(BASE, hands='femm+windows:1'), _status('femm+windows')]
    assert platformparts.standing(both, head=SHA).result is Conclusion.PASS
    red = [_status(BASE, 'failure'), _status('femm', 'pending')]
    assert platformparts.standing(red, head=SHA).result is Conclusion.FAIL
    incremental = [_status(BASE, scope='incremental')]
    assert platformparts.standing(incremental, head=SHA).result is Conclusion.PASS
    full = platformparts.standing(incremental, head=SHA, scope='full')
    assert full.result is Conclusion.INCONCLUSIVE
    assert any('scope incremental' in problem for problem in full.problems)


def test_a_local_run_becomes_one_record_per_part_of_the_cluster_shape(tmp_path: Path, monkeypatch) -> None:
    """A local run covers the ids of the part it records and hands every other id to its own part."""
    monkeypatch.setattr(localpart, 'vocabulary_at', lambda _root, _sha: read_vocabulary(PYPROJECT))
    cells = {'t::a': _cell('ok'), 't::f': _cell('rejected'), 't::w': _cell('unavailable')}
    collected = {'': ['t::a', 't::f', 't::w', 't::fw'], 'femm': ['t::f', 't::fw'], 'windows': ['t::w', 't::fw']}
    owned = localpart.owners(tmp_path, SHA, list(cells), collected.__getitem__)
    assert owned == {'t::a': BASE, 't::f': 'femm', 't::w': 'windows', 't::fw': 'femm+windows'}

    def local(part: str) -> dict[str, object]:
        fields = {'sha': SHA, 'scope': 'full', 'req': 'verify-x', 'cells': cells}
        return localpart.local_record(tmp_path, part=part, owned=owned, **fields)

    base = local(BASE)
    assert base['cells'] == {'t::a': _cell('ok').to_plain()}, 'a handed id is no cell of this part'
    assert base['handed'] == {'t::f': 'femm', 't::w': 'windows', 't::fw': 'femm+windows'}
    part = platformparts.part_of(base)
    assert (part.platform, part.result, part.ran) == (BASE, Conclusion.PASS, 1)
    assert part.hands == {'femm': 1, 'windows': 1, 'femm+windows': 1}, 'the parts this commit needs, discovered'
    femm = platformparts.part_of(local('femm'))
    assert (femm.result, femm.ran, femm.hands) == (Conclusion.FAIL, 1, {BASE: 1, 'windows': 1, 'femm+windows': 1})


def test_a_repo_declaring_no_resource_is_all_base_and_collects_nothing(tmp_path: Path, monkeypatch) -> None:
    """Live 2026-10-11 (lab-commons ff3106e): a windows verify of a repo with no table covered nothing.

    PLANTED CONTROL: a run that judged no test is still refused, so an empty part is never a pass.
    """
    monkeypatch.setattr(localpart, 'vocabulary_at', lambda _root, _sha: Vocabulary())
    reported = {'t::a': _cell('ok'), 't::s': _cell('not_applicable')}
    owned = localpart.owners(tmp_path, SHA, list(reported), lambda _e: pytest.fail('nothing is declared'))
    assert owned == dict.fromkeys(reported, BASE)

    def local(cells: dict[str, TestCell]) -> dict[str, object]:
        return localpart.local_record(tmp_path, part=BASE, cells=cells, owned=owned, sha=SHA, scope='full', req='r')

    record = local(reported)
    assert record['cells'] == {node: one.to_plain() for node, one in reported.items()}
    assert {key: record[key] for key in ('env', 'resolved', 'policy')} == verdict_env_record(tmp_path), (
        'it names what it ran against'
    )
    probed = localpart.local_record(
        tmp_path,
        part=BASE,
        cells=reported,
        owned=owned,
        sha=SHA,
        scope='full',
        req='r',
        tools={'jmag': '25.2.01zp'},
    )
    assert probed['tools'] == {'jmag': '25.2.01zp'}, 'and the vendor versions its presence probe read'
    assert TestCell.from_plain(record['cells']['t::s']).why == 'why', 'a reason travels in its cell'
    assert platformparts.part_of(record).hands == {}
    with pytest.raises(platformparts.PartRefusal, match='covers no test'):
        platformparts.part_of(
            localpart.local_record(tmp_path, part=BASE, cells={}, owned={}, sha=SHA, scope='full', req='r')
        )


def test_a_forge_outage_on_post_is_unreachable_not_a_refusal(tmp_path: Path, monkeypatch) -> None:
    """PLANTED CONTROL: the same green record posts (0) when the forge answers."""
    source = write_record(_record({'t::a': 'ok'}), tmp_path / 'runs')
    monkeypatch.setattr(platformparts, 'enqueue', lambda *_a, **_k: None)
    monkeypatch.setattr(platformparts, 'flush', lambda _root: [])
    assert platformparts.main(['post', str(source), '--root', str(tmp_path)]) == 0

    def down(_root: Path) -> list[str]:
        msg = 'forge did not answer'
        raise PostFailed(msg)

    monkeypatch.setattr(platformparts, 'flush', down)
    assert platformparts.main(['post', str(source), '--root', str(tmp_path)]) == ProducerExit.UNREACHABLE


def test_a_local_part_the_forge_refused_declares_why_to_its_job(tmp_path: Path, monkeypatch) -> None:
    """A post the forge refused is declared to the part's job, so its row names the forge's reason.

    LIVE 2026-11-13 (dev-lab 6cc2d023..cdb5439b): the records home was full, so every ``tests/base`` read only
    "producer exited 1 (FAIL) but posted no part" -- the cause sat in the job log.

    PLANTED CONTROL: a post the forge accepts declares nothing.
    """
    outcome = tmp_path / 'outcome'
    monkeypatch.setenv(producer.OUTCOME_VAR, str(outcome))
    monkeypatch.setattr(localpart, 'post', lambda *_a: 'posted tests/base')
    assert localpart.post_local(tmp_path, _record({'t::a': 'ok'}), tmp_path / 'runs') == 'posted tests/base'
    assert not outcome.exists(), 'control: an accepted post declares nothing'

    def full(*_a: object) -> NoReturn:
        msg = 'RecordsHomeFull(the records home of dev-lab holds 1000 assets)'
        raise PostFailed(msg)

    monkeypatch.setattr(localpart, 'post', full)
    assert 'not posted' in localpart.post_local(tmp_path, _record({'t::a': 'ok'}), tmp_path / 'runs')
    said = producer.outage_said(outcome.read_text(encoding='utf-8'))
    assert said is not None
    assert 'RecordsHomeFull' in said
    assert said.endswith(f'class={Owner.STATUS_PUBLISHING}')


def test_a_part_posts_the_state_its_conclusion_names_and_an_error_status_is_no_part() -> None:
    """Plan A1.9: the ``tests/<part>`` state is ``forgestatus.state_for`` of the part's Conclusion."""
    for result in (Conclusion.PASS, Conclusion.FAIL):
        part = platformparts.Part(BASE, 'full', result, ran=1)
        assert part.state == state_for(result)
        assert platformparts.parts_of([_status(BASE, part.state)])[0][BASE].result is result
    parts, problems = platformparts.parts_of([_status(BASE, state_for(Conclusion.INCONCLUSIVE))])
    assert (parts, len(problems)) == ({}, 1), 'control: an INCONCLUSIVE (error) status is never a settled part'


def test_a_sha_nobody_posted_on_reads_unclaimed_and_never_inconclusive() -> None:
    """``UNCLAIMED`` is NOTHING posted; a posted claim or an unsettled part is INCONCLUSIVE (planted control)."""
    assert platformparts.standing([], head=SHA).reading == platformparts.UNCLAIMED
    claimed = CommitStatus('tests/base', 'pending', 'claim machine=G', '')
    assert platformparts.standing([claimed], head=SHA).reading == Conclusion.INCONCLUSIVE.name
    assert platformparts.standing([_status(BASE)], head=SHA).reading == Conclusion.PASS.name
    assert platformparts.standing([_status(BASE, 'failure')], head=SHA).reading == Conclusion.FAIL.name


def test_a_runs_log_prefix_names_its_part_and_its_short_sha() -> None:
    """Two runs of one part at once write to one serve.log: the prefix tells their lines apart by sha."""
    assert platformparts.run_tag('base', '46754ff8' + '0' * 32) == '[base@46754ff8]'
    assert platformparts.run_tag('base', 'a' * 40) != platformparts.run_tag('base', 'b' * 40)


def _passing_base() -> CommitStatus:
    part = platformparts.Part(platform=BASE, scope='full', result=Conclusion.PASS, ran=3)
    return CommitStatus(platformparts.part_context(BASE), part.state, part.description(), '')


def test_an_environment_error_is_not_the_authors_red_and_never_a_pass() -> None:
    """Contract 6: a non-code error leaves the commit INCONCLUSIVE (blocks main), named as not the author's."""
    broke = CommitStatus('tests/jmag', 'error', release_reason(ProducerExit.INCONCLUSIVE, outage=None), '')
    read = platformparts.standing([_passing_base(), broke], head='h')
    assert read.result is Conclusion.INCONCLUSIVE, 'never a PASS, never the author FAIL'
    assert any("not the author's (class=environment)" in one for one in read.problems), read.problems


def test_a_license_outage_reads_as_vendor_license_not_a_fail() -> None:
    outage = release_reason(ProducerExit.UNREACHABLE, outage=Owner.VENDOR_LICENSE)
    read = platformparts.standing([_passing_base(), CommitStatus('tests/jmag', 'error', outage, '')], head='h')
    assert read.result is Conclusion.INCONCLUSIVE
    assert any('class=vendor-license' in one for one in read.problems), read.problems


def test_a_code_failure_is_the_authors_red() -> None:
    """PLANTED: a real FAIL part, and the commit's own defect posted as error class=code, both read FAIL."""
    part = platformparts.Part(platform='jmag', scope='full', result=Conclusion.FAIL, ran=3)
    red = CommitStatus('tests/jmag', part.state, part.description(), '')
    assert platformparts.standing([_passing_base(), red], head='h').result is Conclusion.FAIL
    refused = CommitStatus('tests/jmag', 'error', owned(Owner.CODE, 'refused at this commit: no such need'), '')
    read = platformparts.standing([_passing_base(), refused], head='h')
    assert read.result is Conclusion.FAIL
    assert any("the author's red (class=code)" in one for one in read.problems)
    waived = platformparts.standing([_passing_base(), refused], head='h', waived=frozenset({'jmag'}))
    assert waived.result is Conclusion.PASS, 'CONTROL: a waived part is not read'


def test_a_retired_install_key_is_refused_by_name(tmp_path: Path) -> None:
    """FORMATS-MIGRATE-ONCE: the derived sync replaced the declared install; the old key is refused, never read."""
    repo, sha = _checkout(tmp_path, DECLARED.replace('needs = ', 'install = "uv sync"\nneeds = '))
    with pytest.raises(platformparts.UndeclaredPart, match='install is retired'):
        platformparts.cluster_part(repo, sha)


def _red(why: str) -> dict[str, object]:
    return TestCell(Cell(Status.REJECTED, reason=Reason('error', why))).to_plain()


def test_a_record_red_for_a_missing_native_build_is_the_environments_and_never_posted() -> None:
    """Measured 2026-12-11: a host without a stamped native posted FAIL; the same ids passed on a synced native."""
    stamp = 'Refused: pkg_native: missing BUILD_IDENTITY stamp under /x -- run dep --sync'
    reds = {'t::a': _red(stamp), 't::b': _red("ModuleNotFoundError: No module named 'pkg_native'")}
    record = _record({}) | {'cells': {'t::ok': _cell('ok').to_plain(), **reds}}
    with pytest.raises(platformparts.PartRefusal, match=r'^environment: native not built .* 2 of 2 red') as got:
        platformparts.part_of(record)
    reason = forgerunpost_reason(got.value)
    assert producer.owner_of('error', reason) is Owner.ENVIRONMENT, reason
    assert 'forge request full --sha' in reason, 'the release names its re-run door'


def test_a_minority_of_native_reds_beside_real_ones_stays_the_authors_fail() -> None:
    record = _record({}) | {
        'cells': {
            't::a': _red('missing BUILD_IDENTITY stamp'),
            't::b': _red('AssertionError: 1 != 2'),
            't::c': _red('AssertionError: 3 != 4'),
        }
    }
    assert platformparts.part_of(record).result is Conclusion.FAIL


def forgerunpost_reason(why: Exception) -> str:
    run = Run(repo_url='u', sha=SHA, ref='r', collect='tests', output='o', owner='o', platform=BASE)
    return forgerunpost.release_reason_for(run, why, lambda _alarm: None)


def test_a_release_naming_an_env_build_log_names_the_look_door_whole() -> None:
    """The released status names the read of its env log, never cut off by the forge's 140 characters."""
    key = 'a' * 24
    log = f'log=/gpfs01/home/ezztz/lab/envs/{key}.log'
    said = forgerunpost_reason(RuntimeError(f'env build failed {log}'))
    assert f'{log} (look envlog) class=environment' in said
    assert said.endswith('class=environment')


#: What the cluster collector writes when the run fails as a whole (lab_commons.hpc.collect), as measured 2026-12-17.
_MISSING = "No module named 'consumer.contracts.generated'"
TREE = f'/lab/runs/{SHA}/tree'
_COLLECTION_DIED = f'ERROR collection run failed -- pytest exit 4: E   ModuleNotFoundError: {_MISSING}'


def test_a_collection_that_died_is_released_naming_its_cause() -> None:
    """Every consumer base part on the serve host read ``inconclusive (exit 3) -- no part``: the cause was cut off."""
    said = forgerunpost_reason(NotSubmitted(nothing_collected(TREE, 'tests', _COLLECTION_DIED + '\n')))
    assert 'collection failed: ModuleNotFoundError: consumer.contracts.generated' in said, said
    assert said.endswith('class=environment')


def test_planted_an_empty_collection_names_no_collection_failure() -> None:
    said = forgerunpost_reason(NotSubmitted(nothing_collected(TREE, 'tests', '')))
    assert 'collection failed' not in said
    assert 'not submitted' in said


def test_a_part_refusal_leads_with_its_cause_not_the_record_name() -> None:
    """Measured 2026-12-19: 'released: part refused (exit 5) -- requeued by its class: the cargo record for <40-hex>'.

    The status limit cut the release there, before the cause; every refusal now opens with what it found.
    """
    record = _record({})
    with pytest.raises(platformparts.PartRefusal) as refused:
        platformparts.part_of(record)
    sha = str(record['sha'])
    assert str(refused.value).startswith(f'covers no test: the {record["platform"]} record of {sha[:12]} ')
    assert sha not in str(refused.value), 'the short sha, never the 40-hex one'

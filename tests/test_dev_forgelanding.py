"""THE LANDING GATE: one judgment for the forge's merge and break-glass -- admission, HPC verdicts, the review."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
from _branch_repos import clone_pair, commit
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev import forgebreakglass, forgelanding, forgemergecall
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgecontexts import REVIEW_CONTEXT
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgelanding import (
    ADMISSION,
    CLAIM_ONLY,
    HAND_EDITED,
    NEW_FAILURES,
    PRODUCER,
    REVIEW,
    breakglass_landing,
    landing_walls,
)
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.roles import CI, HPC, Roles

HEAD = 'b' * 40
BASE = 'c' * 40
VERDICT = 'VERDICT result=PASS tree=sha256:ab env=k log=sha256:cd@12 selector=tests/unit'
SCHEMA = 'src/pkg/contracts/schema/mesh.toml'


def _bound(monkeypatch: pytest.MonkeyPatch, tests: str) -> None:
    kinds = dict.fromkeys(('tests', 'review', 'merge', 'promote', 'prune'), 'ci') | {'tests': tests}
    monkeypatch.setattr(forgelanding, 'roles_at', lambda _root: Roles.of_kinds(**kinds))


def _repo(root: Path) -> None:
    (root / 'pyproject.toml').write_text(
        "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n\n"
        "[tool.dev_lab.ready]\nsubstantive = ['src/pkg/contracts/schema/**']\n",
        encoding='utf-8',
    )


def _pull(forge: StateForge, *, body: str = VERDICT, paths: tuple[str, ...] = ('src/pkg/x.py',)) -> int:
    number = forge.add_pull('pr/t/x', 'integrate/main', sha=HEAD, body=body)
    forge.files[number] = list(paths)
    return number


class _RecordForge(StateForge):
    """A forge whose ``tests/<part>`` statuses carry run records (``.json.gz``), as the producer stored them."""

    def __init__(self) -> None:
        super().__init__()
        self.records: dict[str, bytes] = {}

    def download(self, url: str) -> bytes:
        return self.records[url]


def _verdict(forge: _RecordForge, sha: str, *failing: str) -> None:
    """Plant the forge's tests/base verdict at *sha*: green, or red with a record naming each *failing* node."""
    url = f'https://forge.example.org/attachments/{sha[:8]}.json.gz'
    red = {'status': 'error', 'evidence': 'observed', 'reason': {'kind': 'fail', 'text': ''}}
    cells = dict.fromkeys(failing, red)
    forge.records[url] = gzip.compress(
        json.dumps({'cells': cells | {'t.py::ok': {'status': 'ok', 'evidence': 'observed'}}}).encode('utf-8')
    )
    state = 'failure' if failing else 'success'
    status_post(forge, sha, context='tests/base', state=state, description='scope=incremental', target_url=url)


def _cargo(forge: _RecordForge, sha: str, *failing: str) -> None:
    """Plant a red tests/cargo verdict at *sha* whose record holds exactly the *failing* cells."""
    url = f'https://forge.example.org/attachments/cargo-{sha[:8]}.json.gz'
    red = {'status': 'error', 'evidence': 'observed', 'reason': {'kind': 'fail', 'text': ''}}
    forge.records[url] = gzip.compress(json.dumps({'cells': dict.fromkeys(failing, red)}).encode('utf-8'))
    status_post(forge, sha, context='tests/cargo', state='failure', description='scope=full', target_url=url)


def _cargo_wave(monkeypatch: pytest.MonkeyPatch, forge: _RecordForge, number: int) -> None:
    monkeypatch.setattr(forgelanding, 'required_at', lambda _root, _sha: frozenset({'cargo'}))
    forge.pulls[number]['merge_base'] = BASE


TEST = 'cargo test rust/Cargo.toml'


def _wave(monkeypatch: pytest.MonkeyPatch, forge: _RecordForge, number: int) -> None:
    """A break-glass judgment: tests/base required, the PR's merge base named BASE."""
    monkeypatch.setattr(forgelanding, 'required_at', lambda _root, _sha: frozenset({'base'}))
    forge.pulls[number]['merge_base'] = BASE


def _rules(root: Path, forge: StateForge, number: int, *, breakglass: bool = False) -> list[str]:
    return [one.rule for one in landing_walls(root, forge, forge.pr_view(number), breakglass=breakglass)]


def test_an_admitted_head_with_hpc_verdicts_meets_no_wall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    assert _rules(tmp_path, forge, _pull(forge)) == []


@pytest.mark.parametrize('breakglass', [False, True])
def test_a_claim_only_head_is_refused_naming_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, breakglass: bool
) -> None:
    """A head that is only ``task start``'s empty claim commit changes no path: nothing lands, not even by a wave."""
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    number = _pull(forge, paths=())
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(number), breakglass=breakglass)
    assert wall.rule == CLAIM_ONLY == 'CLAIM-ONLY-HEAD'
    assert 'nothing to land yet' in wall.cause
    assert 'push the feature commits' in wall.door


def test_a_head_without_its_evidence_is_refused_naming_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    number = _pull(forge, body='trust me')
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(number), breakglass=False)
    assert wall.rule == ADMISSION
    assert 'needs-evidence: the forge tests/<part> verdict' in wall.cause  # VERDICTS-FROM-THE-FORGE
    assert f'forge admission {number}' in wall.door


def test_a_gitea_repo_lands_only_on_hpc_verdicts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """User ruling 2026-12-02: a gitea repo lands only on the HPC verification accounts' tests/<part> verdicts."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = StateForge()
    number = _pull(forge)
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(number), breakglass=False)
    assert wall.rule == PRODUCER
    assert 'o/r' in wall.cause
    assert 'gitea' in wall.cause
    assert 'bound to ci' in wall.cause
    assert 'hpc' in wall.cause
    assert f'pr breakglass {number} --queue' in wall.door


def test_a_github_repo_lands_only_on_ci_verdicts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """User ruling 2026-12-02: a GitHub repo lands only on GitHub CI's verdicts -- its CI binding meets no wall."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    github = StateForge(Forge('github.com', 'o', 'r'))
    assert _rules(tmp_path, github, _pull(github)) == []
    _bound(monkeypatch, HPC)  # PLANTED CONTROL: an HPC binding on GitHub is the wrong producer, refused by name
    (wall,) = landing_walls(tmp_path, github, github.pr_view(_pull(github)), breakglass=False)
    assert wall.rule == PRODUCER
    assert 'github' in wall.cause
    assert 'bound to hpc' in wall.cause


def test_a_manifest_with_its_own_merge_checks_is_the_declared_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """User ruling 2026-12-02: a gitea manifest gated by its own merge_checks (the config repo) lands on them."""
    (tmp_path / 'pyproject.toml').write_text(
        "[tool.dev_lab.integrator]\nintegration = 'main'\nmerge_checks = ['check / check (pull_request)']\n",
        encoding='utf-8',
    )
    _bound(monkeypatch, CI)
    forge = StateForge()
    assert PRODUCER not in _rules(tmp_path, forge, _pull(forge))


def test_a_manifest_lands_on_its_merge_checks_without_a_verdict_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repo gated by its merge_checks runs no ``verify``: its evidence is those checks, never a body VERDICT line.

    The config repo: every ready, clean, check-green PR was refused LANDING-NEEDS-ADMISSION on a VERDICT line its
    workflow cannot produce, so each waited for a hand merge.
    """
    (tmp_path / 'pyproject.toml').write_text(
        "[tool.dev_lab.integrator]\nintegration = 'main'\nmerge_checks = ['check / check (pull_request)']\n",
        encoding='utf-8',
    )
    _bound(monkeypatch, CI)
    forge = StateForge()
    assert _rules(tmp_path, forge, _pull(forge, body='a manifest change')) == []
    conflicted = _pull(forge, body='a manifest change')  # PLANTED CONTROL: a conflict is still refused by name
    forge.pulls[conflicted]['mergeable'] = False
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(conflicted), breakglass=False)
    assert wall.rule == ADMISSION
    assert 'merge conflict' in wall.cause
    assert 'VERDICT' not in wall.cause


def test_a_substantive_head_needs_a_review_status_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    number = _pull(forge, paths=(SCHEMA,))
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(number), breakglass=False)
    assert wall.rule == REVIEW
    assert SCHEMA in wall.cause
    status_post(forge, HEAD, context=REVIEW_CONTEXT, state='failure', description='red')
    assert _rules(tmp_path, forge, number) == [REVIEW]
    status_post(forge, HEAD, context=REVIEW_CONTEXT, state='success', description='reviewed')
    assert _rules(tmp_path, forge, number) == []


def test_break_glass_waives_tests_evidence_and_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D395/D396: a wave lands past the tests, the body's VERDICT line and the review."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    substantive = _pull(forge, body='', paths=(SCHEMA,))
    _wave(monkeypatch, forge, substantive)
    _verdict(forge, HEAD)
    _verdict(forge, BASE)
    assert breakglass_landing(tmp_path, forge, forge.pr_view(substantive)) == []


def test_break_glass_never_waives_a_merge_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge, body='')
    _wave(monkeypatch, forge, number)
    _verdict(forge, HEAD)
    _verdict(forge, BASE)
    forge.pulls[number]['mergeable'] = False
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == ADMISSION
    assert 'merge conflict' in wall.cause
    assert 'VERDICT' not in wall.cause


def test_a_break_glass_pr_without_a_verdict_line_still_lands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real door, not the gate alone: ``pr breakglass N`` sends the merge for a body with no VERDICT."""
    _repo(tmp_path)
    monkeypatch.setattr(forgelanding, 'breakglass_landing', breakglass_landing)  # undo conftest's stub
    forge = _RecordForge()
    number = _pull(forge, body='forge is down; no verdict here')
    _wave(monkeypatch, forge, number)
    _verdict(forge, HEAD)
    _verdict(forge, BASE)
    sent: list[dict[str, object]] = []

    def send(_table: object, request: dict[str, object]) -> tuple[int, str]:
        sent.append(request)  # the server merges on the forge as break-glass does; the door re-reads it merged
        forgemergecall.merge(forge, number, head=str(request['head']), message='bg', delete_branch=False, force=True)
        return 0, 'merged'

    monkeypatch.setattr(forgebreakglass, 'forge_from_remote', lambda _root: Forge('forge', 'o', 'r'))
    code = forgebreakglass.merge_main(
        [str(number), '--reason', 'forge down'], cwd=tmp_path, client=forge, table={'endpoint': 'bg@h'}, send=send
    )
    assert code == 0
    assert [one['pr'] for one in sent] == [number]


def test_one_gate_refuses_every_missing_condition_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = StateForge()
    number = _pull(forge, body='', paths=(SCHEMA,))
    assert _rules(tmp_path, forge, number) == [ADMISSION, PRODUCER, REVIEW]


def test_break_glass_names_the_files_git_finds_conflicted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Break-glass reads the same truth as admission: git's own merge of the exact shas, its files named."""
    _bare, work = clone_pair(tmp_path)
    base = git_out(work, 'rev-parse', 'origin/integrate/main')
    run_git(work, 'checkout', '-q', '-b', 'lane', base)
    head = commit(work, 'base.txt', 'lane\n')
    run_git(work, 'checkout', '-q', '-b', 'moved', base)
    moved = commit(work, 'base.txt', 'integration\n')
    _repo(work)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = forge.add_pull('pr/t/x', 'integrate/main', sha=head, body='')
    _wave(monkeypatch, forge, number)
    _verdict(forge, head)
    _verdict(forge, BASE)
    forge.files[number] = ['base.txt']
    forge.pulls[number]['mergeable'] = False
    forge.pulls[number]['base']['sha'] = moved
    (wall,) = breakglass_landing(work, forge, forge.pr_view(number))
    assert wall.rule == ADMISSION
    assert 'base.txt' in wall.cause


def test_break_glass_refuses_a_failure_new_to_the_head_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D107: the landing delta is the forge's own verdicts, the head's failing ids minus the merge base's."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _wave(monkeypatch, forge, number)
    _verdict(forge, HEAD, 't.py::old', 't.py::new')
    _verdict(forge, BASE, 't.py::old')
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == NEW_FAILURES
    assert 'tests/base: t.py::new' in wall.cause
    assert 't.py::old' not in wall.cause
    assert 'fix those tests' in wall.door


def test_break_glass_admits_reds_the_base_already_carries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An inherited red never blocks a wave."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _wave(monkeypatch, forge, number)
    _verdict(forge, HEAD, 't.py::old')
    _verdict(forge, BASE, 't.py::old', 't.py::fixed')
    assert breakglass_landing(tmp_path, forge, forge.pr_view(number)) == []


def test_break_glass_refuses_a_base_without_a_verdict_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No verdict is never read as no failure: the absent end is named, with the door that produces it."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _wave(monkeypatch, forge, number)
    _verdict(forge, HEAD)
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == NEW_FAILURES
    assert f'tests/base at base {BASE[:12]}: no verdict posted' in wall.cause
    assert 'request full --sha' in wall.door


CLIPPY = 'cargo clippy rust/Cargo.toml'


def _described(forge: _RecordForge, sha: str, description: str) -> None:
    """Plant a red tests/cargo verdict whose target is no record (a Gitea attachment page): only its description."""
    url = f'https://forge.example.org/attachments/{sha[:8]}'
    status_post(forge, sha, context='tests/cargo', state='failure', description=description, target_url=url)


def test_break_glass_admits_command_only_failures_the_base_shares_naming_them_inherited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """D108: until #2032 a command-only failing set equal to the base's is inherited, and said so."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _cargo_wave(monkeypatch, forge, number)
    _cargo(forge, HEAD, TEST, CLIPPY)
    _cargo(forge, BASE, TEST, CLIPPY)
    assert breakglass_landing(tmp_path, forge, forge.pr_view(number)) == []
    said = capsys.readouterr()
    said = said.err + said.out
    for command in (TEST, CLIPPY):
        assert f'tests/cargo: {command} inherited (command-only; per-node diff unavailable' in said


def test_break_glass_refuses_a_command_only_failure_new_to_the_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _cargo_wave(monkeypatch, forge, number)
    _cargo(forge, HEAD, TEST, CLIPPY)
    _cargo(forge, BASE, TEST)
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == NEW_FAILURES
    assert f'tests/cargo: {CLIPPY}' in wall.cause
    assert f'tests/cargo: {TEST}' not in wall.cause


def test_break_glass_admits_head_cells_under_a_command_the_base_fails_without_a_node_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An upgraded producer: the head names cells, the base only the command it fails."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _cargo_wave(monkeypatch, forge, number)
    _cargo(forge, HEAD, TEST, f'{TEST}::mesh::a')
    _cargo(forge, BASE, TEST)
    assert breakglass_landing(tmp_path, forge, forge.pr_view(number)) == []
    said = capsys.readouterr()
    assert f'{TEST}::mesh::a inherited (the base fails {TEST} with no node list)' in said.err + said.out


def test_break_glass_reads_a_description_only_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No record attached: the failing commands the description lists are the set."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _cargo_wave(monkeypatch, forge, number)
    doc = 'cargo doc rust/Cargo.toml'
    _described(forge, HEAD, f'scope=incremental ran=4 failing=3: {CLIPPY}, {doc}, {TEST}')
    _described(forge, BASE, f'scope=incremental ran=4 failing=2: {CLIPPY}, {TEST}')
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == NEW_FAILURES
    assert f'tests/cargo: {doc}' in wall.cause
    assert CLIPPY not in wall.cause


@pytest.mark.parametrize('tail', [f'failing=3: {CLIPPY}, +2 more', f'failing=2: {CLIPPY}, {TEST} >>1:0123abcd'])
def test_break_glass_refuses_a_truncated_description_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tail: str
) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _cargo_wave(monkeypatch, forge, number)
    _described(forge, HEAD, f'scope=incremental ran=4 {tail}')
    _described(forge, BASE, f'scope=incremental ran=4 failing=1: {CLIPPY}')
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == NEW_FAILURES
    assert f'tests/cargo at head {HEAD[:12]}' in wall.cause
    assert 'failing set is unknown' in wall.cause


def test_break_glass_admits_child_cells_the_base_carries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _cargo_wave(monkeypatch, forge, number)
    _cargo(forge, HEAD, TEST, f'{TEST}::mesh::old')
    _cargo(forge, BASE, TEST, f'{TEST}::mesh::old')
    assert breakglass_landing(tmp_path, forge, forge.pr_view(number)) == []


def test_break_glass_refuses_a_new_child_cell_naming_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = _RecordForge()
    number = _pull(forge)
    _cargo_wave(monkeypatch, forge, number)
    _cargo(forge, HEAD, TEST, f'{TEST}::mesh::old', f'{TEST}::mesh::new', 'cargo clippy rust/Cargo.toml::src/a.rs:3')
    _cargo(forge, BASE, TEST, f'{TEST}::mesh::old')
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == NEW_FAILURES
    assert f'tests/cargo: {TEST}::mesh::new' in wall.cause
    assert 'cargo clippy rust/Cargo.toml::src/a.rs:3' in wall.cause
    assert 'mesh::old' not in wall.cause


@pytest.mark.parametrize('breakglass', [False, True])
def test_a_hand_edited_ir_version_is_refused_and_break_glass_does_not_waive_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, breakglass: bool
) -> None:
    """IR-VERSION-HAND-EDITED (D220): the landing gate asks the wall at both doors, judged at the landed head."""
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    asked: list[str] = []

    def wall(_root: Path, _pull: object, head: str) -> list[Wall]:
        asked.append(head)
        return [Wall(HAND_EDITED, 'edits ir/VERSION', 'restore it')]

    monkeypatch.setattr(forgelanding, 'hand_edit_walls', wall)
    forge = StateForge()
    rules = _rules(tmp_path, forge, _pull(forge), breakglass=breakglass)
    assert HAND_EDITED in rules
    assert asked == [HEAD]

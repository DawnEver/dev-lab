"""THE LANDING GATE: one judgment for the forge's merge and break-glass -- admission, HPC verdicts, the review."""

from __future__ import annotations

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
    JUDGE_SECURITY,
    PRODUCER,
    PROPOSED,
    REVIEW,
    breakglass_landing,
    landing_walls,
)
from dev_lab.dev.forgemerge import Decision
from dev_lab.dev.forgereview_claim import CLAIMED, DUE
from dev_lab.dev.forgereview_stands import asked_again
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.judgefindings import ADVICE_HEADING, SECURITY_HEADING
from dev_lab.dev.reviewturn import REVIEW_DUE_SAID, review_turn
from dev_lab.dev.roles import CI, HPC, Roles

HEAD = 'b' * 40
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


def _pull(
    forge: StateForge, *, body: str = VERDICT, paths: tuple[str, ...] = ('src/pkg/x.py',), sha: str = HEAD
) -> int:
    number = forge.add_pull('pr/t/integration', 'integrate/main', sha=sha, body=body)
    forge.files[number] = list(paths)
    return number


def _rules(root: Path, forge: StateForge, number: int, *, breakglass: bool = False) -> list[str]:
    return [one.rule for one in landing_walls(root, forge, forge.pr_view(number), breakglass=breakglass)]


def test_an_admitted_head_with_hpc_verdicts_meets_no_wall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    assert _rules(tmp_path, forge, _pull(forge)) == []


def test_a_claim_only_head_is_refused_naming_the_door_and_break_glass_waives_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A head that is only ``task start``'s empty claim commit changes no path: nothing lands -- but a wave (D172)."""
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    number = _pull(forge, paths=())
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(number), breakglass=False)
    assert wall.rule == CLAIM_ONLY == 'CLAIM-ONLY-HEAD'
    assert 'nothing to land yet' in wall.cause
    assert 'push the feature commits' in wall.door
    assert _rules(tmp_path, forge, number, breakglass=True) == []


def test_a_head_without_its_evidence_is_refused_naming_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The head is a real commit of the judging checkout: its declaration reads, and the missing parts are named."""
    _repo(tmp_path)
    run_git(tmp_path, 'init', '-q', '-b', 'integrate/main')
    head = commit(tmp_path, 'pyproject.toml', (tmp_path / 'pyproject.toml').read_text(encoding='utf-8'))
    _bound(monkeypatch, HPC)
    forge = StateForge()
    number = _pull(forge, body='trust me', sha=head)
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(number), breakglass=False)
    assert wall.rule == ADMISSION
    assert f'needs-evidence: VERDICTS-FROM-THE-FORGE: the tests/<part> verdict at head {head[:12]}' in wall.cause
    assert 'unreadable' not in wall.cause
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
    assert _rules(tmp_path, forge, number) == [REVIEW], 'one cause, said once'
    status_post(forge, HEAD, context=REVIEW_CONTEXT, state='success', description='reviewed')
    assert _rules(tmp_path, forge, number) == [REVIEW]  # no judge verdict: held open (#2116 review)
    forge.add_review(number, login='judge', state='APPROVED', commit=HEAD)
    assert _rules(tmp_path, forge, number) == []


def test_break_glass_waives_tests_evidence_and_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D395/D396: a wave lands past the tests, the body's VERDICT line and the review."""
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = StateForge()
    substantive = _pull(forge, body='', paths=(SCHEMA,))
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(substantive))
    assert wall.rule == REVIEW  # a head needing review with no judge verdict is held open, even here
    assert 'not reviewed yet' in wall.cause, 'nothing was found: it never reads as a security finding'
    forge.add_review(substantive, login='judge', state='APPROVED', commit=HEAD)
    assert breakglass_landing(tmp_path, forge, forge.pr_view(substantive)) == []


def test_a_break_glass_attempt_on_an_unreviewed_head_asks_the_judge_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measured 2026-12-22: a wave waited for the judge, who waits for the tests the wave exists to go past.

    The call survives the next merge decision, which still misses the tests. PLANTED CONTROLS: a head that needs no
    review, and one a host is reviewing now, ask nothing.
    """
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = StateForge()
    plain = _pull(forge, sha='c' * 40)
    assert breakglass_landing(tmp_path, forge, forge.pr_view(plain)) == []
    assert status_list(forge, 'c' * 40) == ()
    number = _pull(forge, body='', paths=(SCHEMA,))

    def review() -> str:
        return next(one.description for one in status_list(forge, HEAD) if one.context == REVIEW_CONTEXT)

    breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert review() == DUE
    assert asked_again(forge, number, HEAD)
    missing = 'its review is missing'
    waiting = Decision(others=(missing, 'tests/base pending'), message='m', review=missing)
    assert review_turn(forge, number, HEAD, waiting, env={}) == REVIEW_DUE_SAID
    assert review() == DUE, 'the merge decision does not take the call back'
    status_post(forge, HEAD, context=REVIEW_CONTEXT, state='pending', description=f'{CLAIMED} h at t, reviewing')
    breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert review().startswith(CLAIMED), 'a review running now is left alone'


def test_break_glass_never_waives_a_merge_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, CI)
    forge = StateForge()
    number = _pull(forge, body='')
    forge.pulls[number]['mergeable'] = False
    (wall,) = breakglass_landing(tmp_path, forge, forge.pr_view(number))
    assert wall.rule == ADMISSION
    assert 'merge conflict' in wall.cause
    assert 'VERDICT' not in wall.cause


def test_a_break_glass_pr_without_a_verdict_line_still_lands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real door, not the gate alone: ``pr breakglass N`` sends the merge for a body with no VERDICT."""
    _repo(tmp_path)
    monkeypatch.setattr(forgelanding, 'breakglass_landing', breakglass_landing)  # undo conftest's stub
    forge = StateForge()
    number = _pull(forge, body='forge is down; no verdict here')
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
    forge = StateForge()
    number = forge.add_pull('pr/t/integration', 'integrate/main', sha=head, body='')
    forge.files[number] = ['base.txt']
    forge.pulls[number]['mergeable'] = False
    forge.pulls[number]['base']['sha'] = moved
    (wall,) = breakglass_landing(work, forge, forge.pr_view(number))
    assert wall.rule == ADMISSION
    assert 'base.txt' in wall.cause


@pytest.mark.parametrize('breakglass', [False, True])
def test_a_hand_edited_ir_version_is_refused_and_break_glass_waives_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, breakglass: bool
) -> None:
    """IR-VERSION-HAND-EDITED (D220): the merge decision asks the wall at the landed head; a wave waives it (D172)."""
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    asked: list[str] = []

    def wall(_root: Path, _pull: object, head: str) -> list[Wall]:
        asked.append(head)
        return [Wall(HAND_EDITED, 'edits ir/VERSION', 'restore it')]

    monkeypatch.setattr(forgelanding, 'hand_edit_walls', wall)
    forge = StateForge()
    rules = _rules(tmp_path, forge, _pull(forge), breakglass=breakglass)
    assert (HAND_EDITED in rules) is not breakglass
    assert asked == ([] if breakglass else [HEAD])


# ---- D172/D174: break-glass waives every landing gate but a security finding ---------------------------------------


def _security(forge: StateForge, number: int) -> None:
    """The judge's standing verdict at *number*'s head names one security finding."""
    forge.add_review(number, login='judge', state='REQUEST_CHANGES', commit=forge.pr_view(number).head_sha)
    forge.reviews[number][-1]['body'] = (
        f'### {SECURITY_HEADING}\n- `F-sec` **HIGH** src/pkg/x.py:4 [injection] a shell string built from input'
    )


def test_break_glass_waives_the_proposed_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    monkeypatch.setattr(forgelanding, 'proposed_walls', lambda *_a: [Wall(PROPOSED, 'adds verb x', 'a receipt')])
    forge = StateForge()
    number = _pull(forge)
    assert _rules(tmp_path, forge, number) == [PROPOSED]
    assert _rules(tmp_path, forge, number, breakglass=True) == []


@pytest.mark.parametrize('breakglass', [False, True])
def test_a_security_finding_holds_every_door_break_glass_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, breakglass: bool
) -> None:
    """PLANTED CONTROL for every waiver above: the one finding a wave never waives (D172)."""
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    number = _pull(forge, paths=())  # a claim-only head too: break-glass waives that, never the security finding
    _security(forge, number)
    rules = _rules(tmp_path, forge, number, breakglass=breakglass)
    assert rules == ([JUDGE_SECURITY] if breakglass else [CLAIM_ONLY])
    full = _pull(forge, sha='f' * 40)
    _security(forge, full)
    (wall,) = landing_walls(tmp_path, forge, forge.pr_view(full), breakglass=breakglass)
    assert wall.rule == JUDGE_SECURITY
    assert 'F-sec' in wall.cause


def test_a_design_finding_holds_no_door(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """D173: a design or correctness finding is filed as work at landing, never a wall."""
    _repo(tmp_path)
    _bound(monkeypatch, HPC)
    forge = StateForge()
    number = _pull(forge)
    forge.add_review(number, login='judge', state='APPROVED', commit=HEAD)
    forge.reviews[number][-1]['body'] = f'### {ADVICE_HEADING}\n- `F-d` **HIGH** src/pkg/x.py:4 [design] a second path'
    assert _rules(tmp_path, forge, number) == []

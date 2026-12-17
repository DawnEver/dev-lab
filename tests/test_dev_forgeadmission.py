"""``forge admission``: a PR's gates computed from its diff, its body and its conflict flag -- one status, in place."""

from __future__ import annotations

from pathlib import Path

import pytest
from _branch_repos import clone_pair, commit
from _forge_fake import run_git
from _forge_state import StateForge
from lab_commons.hpc.declared import pyproject_at
from lab_commons.outcomes import Conclusion

from dev_lab.dev import forgegates
from dev_lab.dev.forgeadmission import CONTEXT, admitted, main
from dev_lab.dev.forgegates import (
    ADMISSIBLE,
    CONFLICT,
    EVIDENCE,
    NEEDS_EVIDENCE,
    NEEDS_REVIEW,
    REVIEWER,
    admission,
    parts_gap,
    ready_walls,
    substantive,
)
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.increment import Verdict
from dev_lab.dev.trialmerge import present

#: The a product repo's declared substantive globs (ruling D394): a fixture, never a dev-lab default.
V1 = (
    'src/pkg/contracts/schema/**',
    'data/cases/**',
    'src/pkg/contracts/vocabulary/**',
    'src/pkg/cli/verbs.toml',
    'freeze.toml',
    'layout.toml',
    'dependencies.toml',
)
VERDICT = 'VERDICT result=PASS tree=sha256:ab env=k log=sha256:cd@12 selector=tests/unit'
CARGO = 'test result: ok. 41 passed; 0 failed; 0 ignored'
HEAD = 'b' * 40


def test_a_test_only_diff_needs_no_review() -> None:
    got = admission(('tests/unit/test_x.py', 'docs-src/x.md'), VERDICT, conflict=False, substantive=V1)
    assert not got.review_required
    assert got.review_paths == ()
    assert got.verdict == ADMISSIBLE


def test_a_schema_diff_needs_review_naming_its_paths() -> None:
    schema = 'src/pkg/contracts/schema/mesh.toml'
    got = admission((schema, 'tests/unit/test_x.py', 'freeze.toml'), VERDICT, conflict=False, substantive=V1)
    assert got.review_paths == (schema, 'freeze.toml')
    assert got.verdict == NEEDS_REVIEW
    assert schema in got.describe()
    approved = admission((schema,), VERDICT, conflict=False, substantive=V1, reviewed=True)
    assert approved.review_required
    assert approved.verdict == ADMISSIBLE


def test_a_body_without_a_verdict_line_needs_evidence() -> None:
    got = admission(('src/pkg/x.py',), 'VERDICT pending, trust me', conflict=False, substantive=V1)
    assert got.evidence_missing == ('missing a VERDICT line (the targeted verify output) in the PR body',)
    assert got.verdict == NEEDS_EVIDENCE


def test_a_failing_verdict_line_is_named_present_and_failing_with_its_doors() -> None:
    body = 'VERDICT result=FAIL tree=sha256:ab env=k log=sha256:cd@12 selector=tests/unit/test_x.py'
    got = admission(('src/pkg/x.py',), body, conflict=False, substantive=V1)
    assert got.verdict == NEEDS_EVIDENCE
    said = got.describe()
    assert 'missing' not in said
    assert 'present and failing' in said
    assert 'selector=tests/unit/test_x.py' in said
    assert 're-measure' in said
    assert 'breakglass' in said


def test_a_failing_verdict_is_judged_against_its_base_new_failures_apart_from_inherited() -> None:
    """D141: a failure that also fails on the base tree is no new failure and admits; only NEW ones block.

    PLANTED CONTROL: one id new to the tree refuses, listing it apart from the inherited ones.
    """
    stamp = 'VERDICT result=FAIL tree=sha256:ab env=k log=sha256:cd@12 selector=tests/unit/test_x.py'
    inherited = '  failed: ::family::NO-CJK -- its output: x.log\n  failed: ruff -- its output: x.log\n'
    base = lambda: frozenset({'::family::NO-CJK', 'ruff'})  # noqa: E731
    got = admission(('src/pkg/x.py',), f'{stamp}\n{inherited}', conflict=False, substantive=(), inherited=base)
    assert got.evidence_present, got.describe()
    body = f'{stamp}\n{inherited}  failed: tests/unit/test_x.py::test_new -- its output: x.log\n'
    said = admission(('src/pkg/x.py',), body, conflict=False, substantive=(), inherited=base).describe()
    assert 'NEW to this tree: tests/unit/test_x.py::test_new' in said
    assert 'inherited from the base (red there too, not blocking): ::family::NO-CJK, ruff' in said


def test_a_rust_diff_without_a_cargo_line_needs_evidence() -> None:
    paths = ('rust/crates/a/src/lib.rs',)
    got = admission(paths, VERDICT, conflict=False, substantive=V1)
    assert got.verdict == NEEDS_EVIDENCE
    assert 'missing a cargo' in got.evidence_missing[0]
    assert admission(paths, f'{VERDICT}\n{CARGO}', conflict=False, substantive=V1).verdict == ADMISSIBLE
    clippy = 'Finished `dev` profile [unoptimized] target(s) in 3.1s (cargo clippy)'
    assert admission(('rust/Cargo.toml',), f'{VERDICT}\n{clippy}', conflict=False, substantive=V1).evidence_present


def test_a_conflict_sends_the_pr_back_before_anything_else() -> None:
    got = admission(('freeze.toml',), '', conflict=True, substantive=V1)
    assert got.conflict
    assert got.verdict == CONFLICT


def test_behind_but_clean_is_admissible() -> None:
    """Behind is not an input at all: only a textual conflict blocks (D394 (3))."""
    assert admission(('src/pkg/x.py',), VERDICT, conflict=False, substantive=V1).verdict == ADMISSIBLE


def test_substantive_reads_the_declared_globs(tmp_path: Path) -> None:
    assert substantive(tmp_path) == ()
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.ready]\nsubstantive = ["data/**"]\n', encoding='utf-8')
    assert substantive(tmp_path) == ('data/**',)
    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.ready]\nsubstantive = "data/**"\n', encoding='utf-8')
    with pytest.raises(ValueError, match='substantive'):
        substantive(tmp_path)


def _repo(root: Path) -> Path:
    globs = ', '.join(f'"{g}"' for g in V1)
    (root / 'pyproject.toml').write_text(f'[tool.dev_lab.ready]\nsubstantive = [{globs}]\n', encoding='utf-8')
    return root


def test_the_ready_gates_read_the_body_verdict_and_the_declared_globs(tmp_path: Path) -> None:
    """EVIDENCE-AT-HEAD accepts the body's VERDICT line; D323-REVIEWER fires on exactly the declared globs."""
    forge = StateForge()
    root = _repo(tmp_path)
    (root / 'pyproject.toml').write_text(
        (root / 'pyproject.toml').read_text(encoding='utf-8') + 'evidence_at_head = true\nreviewer_at_head = true\n',
        encoding='utf-8',
    )
    number = forge.add_pull('pr/v1/x', 'integrate/main', body='no evidence', sha=HEAD)
    forge.files[number] = ['src/pkg/contracts/x.py', 'tests/unit/test_x.py']
    assert [w.rule for w in ready_walls(root, forge, forge.pr_view(number))] == [EVIDENCE]
    forge.pulls[number]['body'] = VERDICT
    assert ready_walls(root, forge, forge.pr_view(number)) == [], 'a contracts tree outside the globs is free'
    forge.files[number] = ['data/cases/a.toml']
    (wall,) = ready_walls(root, forge, forge.pr_view(number))
    assert wall.rule == REVIEWER
    assert 'data/cases/a.toml' in wall.cause


def test_the_verb_posts_one_admission_status_updated_in_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    forge = StateForge()
    root = _repo(tmp_path)
    number = forge.add_pull('pr/v1/x', 'integrate/main', body='no evidence', sha=HEAD)
    forge.files[number] = ['data/cases/a.toml']
    assert main([str(number)], cwd=root, client=forge) == 0
    (said,) = [s for s in status_list(forge, HEAD) if s.context == CONTEXT]
    assert said.state == 'pending'
    assert 'data/cases/a.toml' in said.description
    assert 'VERDICT' in said.description
    posts = len(forge.asked)
    assert main([str(number)], cwd=root, client=forge) == 0
    assert not any(a.startswith('POST') for a in forge.asked[posts:]), 'an unchanged record posts nothing'
    forge.pulls[number]['body'] = VERDICT
    forge.add_review(number, login='reviewer', state='APPROVED', commit=HEAD)
    assert main([str(number)], cwd=root, client=forge) == 0
    (said,) = [s for s in status_list(forge, HEAD) if s.context == CONTEXT]
    assert said.state == 'success'
    capsys.readouterr()


def test_the_verb_reads_the_conflict_flag_and_dry_run_posts_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    forge = StateForge()
    root = _repo(tmp_path)
    number = forge.add_pull('pr/v1/x', 'integrate/main', body=VERDICT, sha=HEAD)
    forge.files[number] = ['tests/unit/test_x.py']
    forge.pulls[number]['mergeable'] = False
    assert main([str(number), '--dry-run'], cwd=root, client=forge) == 0
    assert 'verdict=conflict' in capsys.readouterr().out
    assert [s for s in status_list(forge, HEAD) if s.context == CONTEXT] == []


def _stale_flag(tmp_path: Path, head_text: str) -> tuple[StateForge, Path, int, str, str]:
    """A PR the forge flags ``mergeable: false``: its head (``base.txt`` := *head_text*) lives only on origin."""
    _bare, work = clone_pair(tmp_path)
    run_git(work, 'checkout', '-q', '-b', 'integrate/main', 'origin/integrate/main')
    base = commit(work, 'base.txt', 'base\nmoved on integration\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'integrate/main')
    other = tmp_path / 'other'
    run_git(tmp_path, 'clone', '-q', str(tmp_path / 'origin.git'), str(other))
    run_git(other, 'checkout', '-q', '-b', 'lane', 'origin/main')
    head = commit(other, 'base.txt', head_text) if head_text else commit(other, 'lane.txt', 'lane\n')
    forge = StateForge()
    number = forge.add_pull('pr/v1/x', 'integrate/main', body=VERDICT, sha=head)
    run_git(other, 'push', '-q', '--no-verify', 'origin', f'lane:refs/pull/{number}/head')
    forge.files[number] = ['lane.txt']
    forge.pulls[number]['mergeable'] = False
    forge.pulls[number]['base']['sha'] = base
    return forge, _repo(work), number, base, head


def test_a_stale_forge_conflict_flag_is_overruled_by_a_clean_git_merge(tmp_path: Path) -> None:
    """#1873: Gitea's cached flag lags; git merging the exact shas cleanly does not send the head back."""
    forge, root, number, base, head = _stale_flag(tmp_path, '')
    _head, record = admitted(root, forge, number)
    assert record.verdict == ADMISSIBLE
    said = record.describe()
    assert 'stale' in said
    assert base[:12] in said
    assert head[:12] in said


def test_a_real_conflict_names_its_files(tmp_path: Path) -> None:
    forge, root, number, _base, _head = _stale_flag(tmp_path, 'base\nmoved on the lane\n')
    _sha, record = admitted(root, forge, number)
    assert record.verdict == CONFLICT
    assert 'base.txt' in record.describe()


def test_the_forges_parts_at_the_head_are_the_verdict_and_the_cargo_evidence() -> None:
    """VERDICTS-FROM-THE-FORGE: a standing tests/<part> verdict admits a Rust head whose body has no line at all.

    PLANTED CONTROL: a gap from the forge refuses, and only that gap is said (no demand for a body line).
    """
    paths = ('rust/crates/a/src/lib.rs', 'src/pkg/x.py')
    assert admission(paths, '', conflict=False, substantive=V1, parts=lambda: '').verdict == ADMISSIBLE
    gap = 'the forge tests/<part> verdict at head bbbb does not stand: tests/rust missing'
    got = admission(paths, '', conflict=False, substantive=V1, parts=lambda: gap)
    assert got.verdict == NEEDS_EVIDENCE
    assert got.evidence_missing == (gap,)


def test_a_body_verdict_is_corroboration_and_never_reads_the_forge() -> None:
    """A complete body admits without asking the forge (the parts reader is never called)."""

    def unread() -> str:
        raise AssertionError

    assert admission(('src/pkg/x.py',), VERDICT, conflict=False, substantive=V1, parts=unread).evidence_present


def _gap(
    monkeypatch: pytest.MonkeyPatch, judged: Verdict, *, reds: dict[str, frozenset[str]], base: frozenset[str]
) -> str:
    forge = StateForge()
    pull = forge.pr_view(forge.add_pull('pr/v1/x', 'integrate/main', sha=HEAD))
    monkeypatch.setattr(forgegates, 'known_reds', lambda _c, _s: reds)
    return parts_gap(
        Path(),
        forge,
        pull,
        judge=lambda _sha: judged,
        inherited=lambda: base,
        producer=lambda: 'the tests role, X',
        ci=lambda context: context == 'tests/base@macos',
    )


def test_parts_gap_stands_on_pass_or_on_reds_inherited_from_the_merge_base(monkeypatch: pytest.MonkeyPatch) -> None:
    """PASS (full, or incremental on a standing base, D141) stands; reds all red on the base too stand.

    PLANTED CONTROL: one red new to the head, or a missing part, is named with head, producer and door.
    """
    assert _gap(monkeypatch, Verdict(Conclusion.PASS), reds={}, base=frozenset()) == ''
    failed = Verdict(Conclusion.FAIL, ('tests/unit is FAIL',))
    assert _gap(monkeypatch, failed, reds={'tests/unit': frozenset({'t::a'})}, base=frozenset({'t::a', 't::b'})) == ''
    said = _gap(monkeypatch, failed, reds={'tests/unit': frozenset({'t::a', 't::new'})}, base=frozenset({'t::a'}))
    assert 'tests/unit is FAIL' in said
    missing = _gap(
        monkeypatch,
        Verdict(Conclusion.INCONCLUSIVE, ('tests/rust has no status at the head',)),
        reds={},
        base=frozenset(),
    )
    assert f'at head {HEAD[:12]}' in missing
    assert 'tests/rust has no status at the head' in missing
    assert 'the tests role, X' in missing
    assert 'forge request full' in missing


def test_an_unsettled_ci_part_names_its_ci_rerun_and_a_serve_part_keeps_its_door(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unsettled part forge Actions ran names ``forge request full --pr <N>`` (ci.yml re-run on the head) alone.

    Measured 2026-12-17 (#2064): tests/base@macos posted ``error`` named "wait for it" for a run that had finished.
    PLANTED CONTROL: a serve host's part keeps "wait for it, or forge request full".
    """
    said = "is error ('shards unsettled: shard envs differ class=environment') -- not a settled part"
    ci = Verdict(Conclusion.INCONCLUSIVE, (f'tests/base@macos {said}',))
    gap = _gap(monkeypatch, ci, reds={}, base=frozenset())
    assert 'python -m dev_lab.dev.forge request full --pr ' in gap, gap
    assert 'wait for it' not in gap
    assert 'forge sync' not in gap
    serve = _gap(monkeypatch, Verdict(Conclusion.INCONCLUSIVE, (f'tests/jmag {said}',)), reds={}, base=frozenset())
    assert 'wait for it, or python -m dev_lab.dev.forge request full' in serve, serve
    assert 'forge sync' not in serve


def test_the_rolling_relock_changing_only_pinned_inputs_is_admitted_on_its_frozen_resolution() -> None:
    gap = lambda: 'the forge tests/<part> verdict at head bbbbbbbbbbbb does not stand: MISSING'  # noqa: E731
    got = admission(('uv.lock',), 'relocked', conflict=False, substantive=V1, parts=gap, relock=True)
    assert got.verdict == ADMISSIBLE
    pinned = admission(('uv.lock', 'rust-toolchain.toml'), '', conflict=False, substantive=V1, parts=gap, relock=True)
    assert pinned.verdict == ADMISSIBLE


def test_a_relock_that_also_rerenders_a_file_still_needs_the_forge_verdict() -> None:
    gap = lambda: 'the forge tests/<part> verdict does not stand'  # noqa: E731
    got = admission(('uv.lock', '.github/workflows/ci.yml'), '', conflict=False, substantive=(), parts=gap, relock=True)
    assert got.verdict == NEEDS_EVIDENCE
    plain = admission(('uv.lock',), '', conflict=False, substantive=(), parts=gap)
    assert plain.verdict == NEEDS_EVIDENCE


def test_only_the_producers_own_branch_and_title_count_as_the_rolling_relock() -> None:
    from dataclasses import replace  # noqa: PLC0415

    from dev_lab.dev._forge_records import PullRequest  # noqa: PLC0415
    from dev_lab.dev.relock import BRANCH, TITLE  # noqa: PLC0415

    base = PullRequest(1, '', 'open', '', '', '', '', 'integrate/main')
    assert forgegates.rolling_relock(replace(base, head=BRANCH, title=TITLE))
    assert not forgegates.rolling_relock(replace(base, head='pr/x/integration', title=TITLE))
    assert not forgegates.rolling_relock(replace(base, head=BRANCH, title='feat: something else'))


def _box_without_head(tmp_path: Path) -> tuple[Path, str]:
    """A second clone (the admitting box) and a PR head pushed to origin after it cloned: its object is absent."""
    bare, work = clone_pair(tmp_path)
    box = tmp_path / 'box'
    run_git(tmp_path, 'clone', '-q', str(bare), str(box))
    head = commit(work, 'x.txt', 'x\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/pull/7/head')
    return box, head


def test_a_head_absent_from_the_judging_checkout_is_fetched_and_then_judged(tmp_path: Path) -> None:
    """The box lacks the head object (``git ls-tree`` would exit 128): the walk fetches that sha, then judges it."""
    box, head = _box_without_head(tmp_path)
    forge = StateForge()
    pull = forge.pr_view(forge.add_pull('pr/v1/x', 'integrate/main', sha=head))
    said = parts_gap(box, forge, pull, producer=lambda: 'X')
    assert present(box, (head,)) == {head}
    assert 'unreadable' not in said
    assert pyproject_at(box, head)


def test_a_failed_head_fetch_names_its_cause_and_the_fetch_door_never_the_producer(tmp_path: Path) -> None:
    """PLANTED CONTROL: origin unreachable -- the gap says the object is absent and the fetch failed."""
    box, head = _box_without_head(tmp_path)
    run_git(box, 'remote', 'set-url', 'origin', str(tmp_path / 'gone.git'))
    forge = StateForge()
    pull = forge.pr_view(forge.add_pull('pr/v1/x', 'integrate/main', sha=head))
    said = parts_gap(box, forge, pull, producer=lambda: 'X')
    assert f'head {head[:12]} is unreadable in this checkout: commit {head[:12]} is absent and its fetch failed' in said
    assert 'gone.git' in said
    assert f'git fetch origin {head}' in said
    assert 'forge request full' not in said
    assert 'produced by' not in said

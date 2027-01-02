"""LANDED-BRANCHES-SWEPT: after integration moves, every branch it now contains is deleted -- and nothing else.

User ruling 2026-10-29. Real git (a bare ``origin``, a clone, the real fetch, the real leased ``push --delete``)
and the stateful fake forge for the PRs; the evidence is what ``origin`` and the clone hold afterwards. PLANTED
CONTROLS: beside the landed branches that go, an unlanded branch, an unlanded open PR head, a declared session
branch, a busy local branch and an unlanded local branch all survive.
"""

from __future__ import annotations

import json
from pathlib import Path

from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev._branch_sweep import sweep
from dev_lab.dev.branchdelete import DELETED_EVENT
from dev_lab.dev.forge import fetch_origin

SESSION = 'session_aaaabbbbcccc'

_MANIFEST = """[project]
name = "planted"
version = "0"

[tool.dev_lab.branchset]
trunk = "main"
sessions = ["session/keep"]
ephemeral = ["pr/*"]

[tool.dev_lab.integrator]
integration = "integrate/main"
"""


def _repo(tmp_path: Path) -> Path:
    _, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text(_MANIFEST, encoding='utf-8')
    return work


def _on_origin(work: Path, branch: str) -> bool:
    return bool(git_out(work, 'ls-remote', '--heads', 'origin', branch))


def _local(work: Path, branch: str) -> bool:
    return bool(git_out(work, 'branch', '--list', branch))


def _sweep(work: Path, forge: StateForge, *, local: bool = False) -> tuple[int, list[str], list[object]]:
    said: list[str] = []
    alarms: list[object] = []
    code = sweep(
        work, client=forge, session=SESSION, fetch=fetch_origin, say=said.append, alarm=alarms.append, local=local
    )
    return code, said, alarms


def _squash_landed(work: Path, branch: str) -> str:
    """*branch* gets a file, integration takes it as a squash, *branch* syncs integration back in: its new tip."""
    advance(work, branch, f'{branch.replace("/", "-")}.txt', 'work\n')
    run_git(work, 'checkout', '-q', '-B', 'tmp-land', 'origin/integrate/main')
    run_git(work, 'merge', '-q', '--squash', f'origin/{branch}')
    run_git(work, 'commit', '-q', '--no-verify', '-m', 'land')
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/integrate/main')
    run_git(work, 'checkout', '-q', '-B', 'tmp-sync', f'origin/{branch}')
    run_git(work, 'merge', '-q', '--no-ff', '--no-verify', '-m', 'sync', 'tmp-land')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'HEAD:refs/heads/{branch}')
    run_git(work, 'fetch', '-q', 'origin')
    run_git(work, 'checkout', '-q', '--detach', 'origin/main')
    return git_out(work, 'rev-parse', f'origin/{branch}')


def test_landed_branches_are_deleted_and_every_other_branch_survives(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/feat/done')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/session/keep')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/pr/t/integration')  # landed task head
    squashed = _squash_landed(work, 'pr/squashed')
    advance(work, 'lane/mine', 'm.txt', 'm\n')
    opened = advance(work, 'pr/open', 'o.txt', 'o\n')
    forge = StateForge()
    number = forge.add_pull('pr/open', 'integrate/main', sha=opened)
    code, said, alarms = _sweep(work, forge)
    assert code == 0, said
    assert not _on_origin(work, 'feat/done')
    assert not _on_origin(work, 'pr/squashed'), 'content-landed under a different sha'
    assert squashed != git_out(work, 'rev-parse', 'origin/integrate/main')
    for kept in ('lane/mine', 'pr/open', 'session/keep', 'pr/t/integration', 'integrate/main', 'main'):  # D558
        assert _on_origin(work, kept), kept
    assert forge.pulls[number]['state'] == 'open'
    assert any('lane/mine' in line and 'm.txt' in line for line in said), said
    deleted = [json.loads(line)['ref'] for line in said if DELETED_EVENT in line]
    assert sorted(deleted) == ['feat/done', 'pr/squashed']
    assert len(alarms) == 1


def test_no_branch_of_an_untouched_task_goes_though_integration_holds_it(tmp_path: Path) -> None:
    """A campaign the user keeps as it is: 2027-01-02, some 85 branches of one task, and nobody touches them."""
    work = _repo(tmp_path)
    for branch in ('pr/campaign/kept', 'pr/other/kept'):
        run_git(work, 'push', '-q', '--no-verify', 'origin', f'origin/integrate/main:refs/heads/{branch}')
    manifest = work / 'pyproject.toml'
    text = manifest.read_text(encoding='utf-8')
    row = "[tool.dev_lab.branchset]\nuntouched_tasks = ['campaign']"
    manifest.write_text(text.replace('[tool.dev_lab.branchset]', row, 1), encoding='utf-8')
    _sweep(work, StateForge())
    assert _on_origin(work, 'pr/campaign/kept')
    assert not _on_origin(work, 'pr/other/kept'), 'PLANTED CONTROL: the same branch of another task goes'


def test_an_ancestor_landed_open_pr_is_closed_and_its_head_deleted(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    head = advance(work, 'integrate/main', 'a.txt', 'a\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{head}:refs/heads/pr/landed')
    forge = StateForge()
    number = forge.add_pull('pr/landed', 'integrate/main', sha=head)
    code, said, _ = _sweep(work, forge)
    assert code == 0, said
    assert forge.pulls[number]['state'] == 'closed'
    assert not _on_origin(work, 'pr/landed')


def test_an_open_pr_with_no_diff_but_no_ancestry_is_said_nothing_to_land_and_left_open(tmp_path: Path) -> None:
    """v1 #3611: a head synced to the base's content (empty diff) but no ancestor was closed "landed ... merged by".

    LANDED MEANS ANCESTRY: its content is already on the base or was dropped; the owner judges, nothing is closed.
    """
    work = _repo(tmp_path)
    head = _squash_landed(work, 'pr/synced')
    forge = StateForge()
    number = forge.add_pull('pr/synced', 'integrate/main', sha=head)
    _, said, _ = _sweep(work, forge)
    assert forge.pulls[number]['state'] == 'open', said
    assert not forge.comments[number]
    assert _on_origin(work, 'pr/synced')
    line = next(one for one in said if f'#{number}' in one)
    assert 'nothing to land' in line
    assert 'door: close it yourself' in line


def test_a_second_sweep_does_nothing(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/feat/done')
    _sweep(work, StateForge())
    code, said, alarms = _sweep(work, StateForge())
    assert code == 0
    assert not [line for line in said if DELETED_EVENT in line]
    assert alarms == []


def test_local_landed_branches_go_and_busy_or_unlanded_ones_stay(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    squashed = _squash_landed(work, 'pr/squashed')
    run_git(work, 'branch', 'pr/squashed', squashed)
    run_git(work, 'branch', 'feat/busy', 'origin/integrate/main')
    tree = tmp_path / 'busy-tree'
    run_git(work, 'worktree', 'add', '-q', str(tree), 'feat/busy')
    run_git(work, 'checkout', '-q', '-b', 'lane/local', 'origin/main')
    (work / 'l.txt').write_text('l\n', encoding='utf-8')
    run_git(work, 'add', 'l.txt')
    run_git(work, 'commit', '-q', '--no-verify', '-m', 'l')
    run_git(work, 'checkout', '-q', '--detach', 'origin/main')
    code, said, _ = _sweep(work, StateForge(), local=True)
    assert code == 0, said
    assert not _local(work, 'pr/squashed'), said
    assert _local(work, 'feat/busy'), 'checked out in a worktree'
    assert tree.is_dir(), 'a worktree touched within the quiet window is a live lease'
    assert _local(work, 'lane/local'), 'its commit is on no other ref'


def test_an_open_pr_whose_one_commit_only_relocks_is_neither_closed_nor_deleted(tmp_path: Path) -> None:
    """acme-consumer PR #439 (2026-11-02): one commit on integration's tip changing only ``uv.lock``, merged nowhere.

    ``uv.lock`` is a generated family file, and the content judge set generated files aside, so the sweep found
    no unlanded content, closed the PR "landed ... merged by <integration tip>" and deleted its branch.
    """
    work = _repo(tmp_path)
    base = advance(work, 'integrate/main', 'uv.lock', 'old\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{base}:refs/heads/pr/relock')
    run_git(work, 'fetch', '-q', 'origin')
    head = advance(work, 'pr/relock', 'uv.lock', 'relocked\n')
    assert git_out(work, 'rev-parse', f'{head}^') == base
    forge = StateForge()
    number = forge.add_pull('pr/relock', 'integrate/main', sha=head)
    code, said, alarms = _sweep(work, forge)
    assert code == 0, said
    assert forge.pulls[number]['state'] == 'open', said
    assert _on_origin(work, 'pr/relock')
    assert any('pr/relock' in line and 'uv.lock' in line for line in said), said
    assert alarms == []


def test_a_claim_only_open_pr_is_neither_closed_nor_deleted(tmp_path: Path) -> None:
    """``task start``'s EMPTY claim commit on integration's older tip wrote no file (4 PRs swept 2026-12-04).

    It is not on integration, so ancestry fails, and "no file it wrote differs" is vacuously true: never landed.
    """
    work = _repo(tmp_path)
    old = git_out(work, 'rev-parse', 'origin/integrate/main')
    run_git(work, 'checkout', '-q', '--detach', old)
    run_git(work, 'commit', '-q', '--no-verify', '--allow-empty', '-m', 'chore(claim): t/f')
    head = git_out(work, 'rev-parse', 'HEAD')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{head}:refs/heads/pr/claimed')
    advance(work, 'integrate/main', 'later.txt', 'later\n')
    forge = StateForge()
    number = forge.add_pull('pr/claimed', 'integrate/main', sha=head)
    code, said, alarms = _sweep(work, forge)
    assert code == 0, said
    assert forge.pulls[number]['state'] == 'open', said
    assert _on_origin(work, 'pr/claimed')
    assert any('pr/claimed' in line and 'wrote nothing yet' in line for line in said), said
    assert alarms == []


class _LateForge(StateForge):
    """Opens a PR on *head* the moment the sweep has listed the open PRs once (G-BG-BRANCH-GONE)."""

    def __init__(self, head: str, sha: str) -> None:
        super().__init__()
        self.late, self.listed = (head, sha), 0

    def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
        answer = super().call(method, path, body, durable)
        if method == 'GET' and path.partition('?')[0].endswith('/pulls') and self.late:
            self.listed += 1
            head, sha = self.late
            self.late = None
            self.add_pull(head, 'integrate/main', sha=sha)
        return answer


def test_a_landed_branch_an_open_pr_took_since_the_listing_is_kept(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/pr/late')
    forge = _LateForge('pr/late', tip)
    code, said, _ = _sweep(work, forge)
    assert code == 0, said
    assert _on_origin(work, 'pr/late'), 'an open PR head is never deleted'
    assert any('pr/late' in line and 'open PR' in line for line in said), said


def test_a_closed_unmerged_head_integration_holds_goes_and_only_an_unlanded_unfolded_one_stays(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    for name in ('pr/refused/x', 'pr/rescue/y', 'feat/done'):
        run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/{name}')
    unlanded = advance(work, 'pr/refused/kept', 'k.txt', 'k\n')
    forge = StateForge()
    for head, sha in (('pr/refused/x', tip), ('pr/refused/kept', unlanded)):
        number = forge.add_pull(head, 'integrate/main', sha=sha)
        forge.pulls[number] |= {'state': 'closed', 'merged': False}
    code, said, _ = _sweep(work, forge)
    assert code == 0, said
    assert not _on_origin(work, 'pr/refused/x'), 'its tip is an ancestor of integration: lossless, whatever its PR'
    assert _on_origin(work, 'pr/refused/kept'), 'closed unmerged, no fold note, unlanded commits: a refusal stays'
    assert any('a refusal stays' in line and 'pr/refused/kept' in line for line in said), said
    assert _on_origin(work, 'pr/rescue/y'), 'a rescue branch is dropped only by the discard door'
    assert not _on_origin(work, 'feat/done'), 'PLANTED CONTROL: a landed branch with no such PR goes'
    assert said[-1].startswith('summary  origin'), said[-1]


def _closed_with_note(forge: StateForge, head: str, sha: str, note: str, *, in_body: bool = False) -> int:
    number = forge.add_pull(head, 'integrate/main', sha=sha, body=note if in_body else '')
    forge.pulls[number] |= {'state': 'closed', 'merged': False}
    if not in_body:
        forge.call('POST', f'{forge.repo}/issues/{number}/comments', {'body': note})
    return number


def test_a_head_closed_as_folded_into_a_merged_pr_goes_when_that_merge_holds_its_changes(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    advance(work, 'integrate/main', 'i.txt', 'i\n')
    taken = advance(work, 'pr/fold/taken', 't.txt', 't\n')
    noted = advance(work, 'pr/fold/noted', 'n.txt', 'n\n')
    missing = advance(work, 'pr/fold/missing', 'm.txt', 'm\n')
    plain = advance(work, 'pr/fold/plain', 'p.txt', 'p\n')
    run_git(work, 'checkout', '-q', '-B', 'tmp-land', 'origin/integrate/main')
    run_git(work, 'merge', '-q', '--squash', 'origin/pr/fold/taken', 'origin/pr/fold/noted')
    run_git(work, 'commit', '-q', '--no-verify', '-m', 'task land')
    run_git(work, 'push', '-q', '--no-verify', 'origin', 'HEAD:refs/heads/integrate/main')
    merge = git_out(work, 'rev-parse', 'HEAD').strip()
    run_git(work, 'checkout', '-q', '--detach', 'origin/main')
    forge = StateForge()
    task = forge.add_pull('pr/elsewhere/integration', 'integrate/main', sha=merge)
    forge.pulls[task] |= {'state': 'closed', 'merged': True, 'merge_commit_sha': merge}
    _closed_with_note(forge, 'pr/fold/taken', taken, f'folded into #{task}')
    _closed_with_note(forge, 'pr/fold/noted', noted, f'Closed: folded into #{task}.', in_body=True)
    _closed_with_note(forge, 'pr/fold/missing', missing, f'folded into #{task}')
    _closed_with_note(forge, 'pr/fold/plain', plain, 'not wanted')
    said: list[str] = []
    sweep(work, client=forge, session=SESSION, fetch=fetch_origin, say=said.append, dry_run=True)
    assert any(line.startswith('would delete origin  pr/fold/taken') for line in said), said
    assert any(line.startswith('would delete origin  pr/fold/noted') for line in said), said
    assert any('pr/fold/missing' in line and f'not in #{task}' in line for line in said), said
    assert any('pr/fold/plain' in line and 'a refusal stays' in line for line in said), said
    summary = said[-1]
    assert 'would delete (folded) 2' in summary, summary
    assert 'kept (folded, changes not in the merged tree) 1' in summary, summary
    assert 'kept (refusal) 1' in summary, summary
    listings = [a for a in forge.asked if a.startswith(f'GET {forge.repo}/issues/comments')]
    assert len(listings) == 1, f'the comments are read once per sweep, batched: {listings}'
    code, said, _ = _sweep(work, forge)
    assert code == 0, said
    assert not _on_origin(work, 'pr/fold/taken'), said
    assert not _on_origin(work, 'pr/fold/noted'), said
    assert _on_origin(work, 'pr/fold/missing'), 'PLANTED CONTROL: its changes are not in the folding merge'
    assert _on_origin(work, 'pr/fold/plain'), 'PLANTED CONTROL: no fold note, unlanded: a refusal'


def test_a_dry_run_deletes_nothing_and_a_spent_budget_defers_every_branch(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/feat/done')
    said: list[str] = []
    sweep(work, client=StateForge(), session=SESSION, fetch=fetch_origin, say=said.append, dry_run=True)
    assert any(line.startswith('would delete origin  feat/done') for line in said), said
    assert _on_origin(work, 'feat/done'), 'a dry run touches nothing'
    said.clear()
    sweep(work, client=StateForge(), session=SESSION, fetch=fetch_origin, say=said.append, budget_s=0)
    assert any(line.startswith('deferred origin  feat/done') for line in said), said
    assert _on_origin(work, 'feat/done'), 'a deferred branch is never deleted'
    assert 'deferred 1' in said[-1], said[-1]


def test_an_unmerged_branch_idle_past_a_week_is_listed_stale_with_its_task_never_deleted(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    advance(work, 'pr/some-task/feature', 'u.txt', 'unlanded\n')
    said: list[str] = []
    later = lambda: 10**10  # noqa: E731 -- a clock far past every tip
    sweep(work, client=StateForge(), session=SESSION, fetch=fetch_origin, say=said.append, clock=later)
    stale = [line for line in said if line.startswith('stale    origin  pr/some-task/feature')]
    assert stale, said
    assert 'task some-task, seat' in stale[0], stale
    assert _on_origin(work, 'pr/some-task/feature'), 'stale is listed, never deleted'
    assert 'stale 1' in said[-1], said[-1]


def test_a_closed_head_folded_into_a_merged_task_pr_goes_once_its_content_is_on_integration(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/pr/folded/part')
    unlanded = advance(work, 'pr/folded/open-part', 'o.txt', 'o\n')
    forge = StateForge()
    for head, sha in (('pr/folded/part', tip), ('pr/folded/open-part', unlanded)):
        closed = forge.add_pull(head, 'integrate/main', sha=sha)
        forge.pulls[closed] |= {'state': 'closed', 'merged': False}
    task = forge.add_pull('pr/folded/integration', 'integrate/main', sha=tip)
    forge.pulls[task] |= {'state': 'closed', 'merged': True}
    code, said, _ = _sweep(work, forge)
    assert code == 0, said
    assert not _on_origin(work, 'pr/folded/part'), f'folded into merged #{task}, all on integration: it goes'
    assert _on_origin(work, 'pr/folded/open-part'), 'PLANTED CONTROL: folded but unlanded content stays'


def test_a_run_stopped_by_its_budget_resumes_where_it_stopped_and_a_dry_run_moves_nothing(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    tip = advance(work, 'integrate/main', 'i.txt', 'i\n')
    for name in ('feat/a', 'feat/b'):
        run_git(work, 'push', '-q', '--no-verify', 'origin', f'{tip}:refs/heads/{name}')
    said: list[str] = []
    sweep(work, client=StateForge(), session=SESSION, fetch=fetch_origin, say=said.append, budget_s=0, dry_run=True)
    sweep(work, client=StateForge(), session=SESSION, fetch=fetch_origin, say=said.append, budget_s=0)
    cursor = Path(git_out(work, 'rev-parse', '--path-format=absolute', '--git-common-dir').strip())
    assert (cursor / 'dev_lab' / 'sweep-cursor').read_text(encoding='utf-8') == 'feat/a', said
    said.clear()
    code, said, _ = _sweep(work, StateForge())
    assert code == 0, said
    assert not (cursor / 'dev_lab' / 'sweep-cursor').exists(), 'a run that deferred nothing clears the cursor'

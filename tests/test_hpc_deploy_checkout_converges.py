"""The deploy's ``checkouts`` step converges a checkout on its declared ref, whatever an interrupted deploy left.

MEASURED 2026-11-22: a first deploy's clone hit the file quota mid-checkout, leaving a ``.git`` and a partial work
tree git saw as untracked; every later ``git checkout -B`` exited 1 ("untracked working tree files would be
overwritten") and the repo was skipped by every later step, forever. A deploy clone is disposable (user ruling
2026-12-05): a commit the ref does not have, a local-only branch and a modified tracked file are REPORTED by name,
then the clone is reset to origin. PLANTED CONTROL: a clean clone reports nothing.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_fake import git_out, run_git

from dev_lab.dev import tickholder
from dev_lab.dev.hpcaccount import steps
from dev_lab.dev.hpcaccount.checkout import TICK_HELD, unticked
from dev_lab.dev.hpcaccount.spec import Deployment, Repo
from dev_lab.dev.hpcaccount.steps import Step, Tools
from dev_lab.dev.servelock import held

_WHO = ('-c', 'user.name=Example', '-c', 'user.email=example@example.org')
REF = 'trunk'


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """An origin whose ``trunk`` holds ``a.txt`` and ``pkg/b.txt``."""
    made = tmp_path / 'origin'
    (made / 'pkg').mkdir(parents=True)
    run_git(made, 'init', '-q', '-b', REF)
    (made / 'a.txt').write_text('declared a\n', encoding='utf-8')
    (made / 'pkg' / 'b.txt').write_text('declared b\n', encoding='utf-8')
    run_git(made, 'add', '.')
    run_git(made, *_WHO, 'commit', '-q', '-m', 'the declared ref')
    return made


def _update(tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[int, Path]:
    checkout = tmp_path / 'root' / 'repos' / 'example'
    monkeypatch.setattr(steps, 'checkout_of', lambda _spec, _repo: checkout)
    repo = Repo('example', origin.as_uri(), REF)
    spec = Deployment('login01.example', (tmp_path / 'root').as_posix(), '3.13', (repo,))
    return steps.update(Step(Tools(), dry=False), spec, tmp_path, repo), checkout


def _cloned(tmp_path: Path, origin: Path, *flags: str) -> Path:
    checkout = tmp_path / 'root' / 'repos' / 'example'
    checkout.parent.mkdir(parents=True)
    run_git(tmp_path, 'clone', '-q', *flags, '-b', REF, origin.as_uri(), str(checkout))
    return checkout


def _is_the_ref(checkout: Path, origin: Path) -> None:
    assert git_out(checkout, 'rev-parse', 'HEAD') == git_out(origin, 'rev-parse', REF)
    assert (checkout / 'a.txt').read_text(encoding='utf-8') == 'declared a\n'
    assert (checkout / 'pkg' / 'b.txt').read_text(encoding='utf-8') == 'declared b\n'
    assert git_out(checkout, 'status', '--porcelain', '--untracked-files=no') == ''


def test_a_clone_that_died_mid_checkout_is_made_the_declared_ref(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = _cloned(tmp_path, origin, '--no-checkout')  # a .git, no index, no work tree: the measured shape
    (checkout / 'a.txt').write_text('half-written', encoding='utf-8')  # what the dying checkout left: untracked
    (checkout / 'output').mkdir()  # PLANTED CONTROL: an untracked entry that is in nothing's way stays
    assert git_out(checkout, 'ls-files') == ''
    code, _ = _update(tmp_path, origin, monkeypatch)
    assert code == 0
    _is_the_ref(checkout, origin)
    assert (checkout / 'output').is_dir()


def test_a_git_directory_git_cannot_read_is_cloned_again(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / 'root' / 'repos' / 'example'
    (checkout / '.git').mkdir(parents=True)
    (checkout / '.git' / 'HEAD').write_text('', encoding='utf-8')
    code, _ = _update(tmp_path, origin, monkeypatch)
    assert code == 0
    _is_the_ref(checkout, origin)


def test_a_checkout_behind_its_ref_follows_it(tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = _cloned(tmp_path, origin)
    (origin / 'a.txt').write_text('declared a, moved\n', encoding='utf-8')
    run_git(origin, *_WHO, 'commit', '-q', '-am', 'the ref moves')
    code, _ = _update(tmp_path, origin, monkeypatch)
    assert code == 0
    assert git_out(checkout, 'rev-parse', 'HEAD') == git_out(origin, 'rev-parse', REF)
    assert (checkout / 'a.txt').read_text(encoding='utf-8') == 'declared a, moved\n'


def test_a_local_commit_and_branch_are_reported_then_the_clone_is_reset_to_origin(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A deploy clone is disposable (user ruling 2026-12-05): its own work is named first, then it is the ref."""
    checkout = _cloned(tmp_path, origin)
    (checkout / 'mine.txt').write_text('mine\n', encoding='utf-8')
    run_git(checkout, 'add', 'mine.txt')
    run_git(checkout, *_WHO, 'commit', '-q', '-m', 'a commit of the account')
    mine = git_out(checkout, 'rev-parse', 'HEAD')
    run_git(checkout, 'branch', 'side')
    code, _ = _update(tmp_path, origin, monkeypatch)
    assert code == 0
    _is_the_ref(checkout, origin)
    assert git_out(checkout, 'branch', '--format=%(refname:short)') == REF, 'the local-only branch is gone'
    said = capsys.readouterr().err
    assert 'example: salvage -- ' in said
    assert f'commit on no origin branch: {mine} a commit of the account' in said
    assert 'local-only branch: side' in said
    assert said.index('salvage') < said.index(mine), 'the report names the sha'


def test_a_modified_tracked_file_is_reported_then_restored(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = _cloned(tmp_path, origin)
    (checkout / 'a.txt').write_text('edited on the account\n', encoding='utf-8')
    code, _ = _update(tmp_path, origin, monkeypatch)
    assert code == 0
    _is_the_ref(checkout, origin)
    assert '1 modified tracked file(s): a.txt' in capsys.readouterr().err


def test_planted_control_a_clean_clone_reports_nothing(
    tmp_path: Path, origin: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = _cloned(tmp_path, origin)
    code, _ = _update(tmp_path, origin, monkeypatch)
    assert code == 0
    _is_the_ref(checkout, origin)
    assert 'salvage' not in capsys.readouterr().err


def test_the_kit_checkout_waits_for_a_live_tick_naming_it_then_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The deploy's kit checkout takes the tick lock: held, it says it waits (who, how long); free, it runs.

    PLANTED CONTROL: a lock still held past the wait refuses with :data:`TICK_HELD`, never running.
    """
    lock = tmp_path / 'serve' / 'tick.lock'
    holder = tickholder.Holder(4242, None, '2026-12-03T10:00:00+00:00', 1800.0, 'dev-lab')
    tickholder.write(tickholder.record_of(lock), holder)
    ran: list[str] = []

    def act() -> int:
        ran.append('ran')
        return 0

    with held(lock) as mine:
        assert mine
        times = iter([0.0, 10.0, 35 * 60 + 1.0])
        assert unticked(lock, 35 * 60, act, sleep=lambda _s: None, clock=lambda: next(times)) == TICK_HELD
    said = capsys.readouterr()
    assert (
        said.out.count('waiting for the live tick (pid 4242, since 2026-12-03T10:00:00+00:00) to end, up to 35 min')
        == 1
    )
    assert 'held past 35 min by a live tick' in said.err
    assert not ran
    assert unticked(lock, 35 * 60, act) == 0
    assert ran == ['ran']

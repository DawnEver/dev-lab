"""``forgecoalesce._resolves``: a ref that resolved is asked of git once per process; a missing one every time."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import lab_commons.launch as door
from _forge_fake import git_out, run_git

from dev_lab.dev import forgecoalesce

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_a_resolved_ref_is_asked_once_and_a_missing_one_every_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One ``forge queue`` read asked whether the integration branch resolves 16 times (2026-11-18).

    PLANTED CONTROL: a ref that does not resolve is never held -- it is asked again, and found once it exists.
    """
    run_git(tmp_path, 'init', '-q')
    run_git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'init')
    head = git_out(tmp_path, 'rev-parse', 'HEAD')
    spawned: list[str] = []
    real = door.run

    def counted(argv: list[str], *args: object, **kwargs: Any) -> object:  # noqa: ANN401 -- subprocess keywords, passed through
        spawned.extend(str(one) for one in argv if one == 'rev-parse')
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(door, 'run', counted)
    for _ in range(3):
        assert forgecoalesce._resolves(tmp_path, 'HEAD')
    assert len(spawned) == 1, 'a resolved ref was asked of git again'
    assert not forgecoalesce._resolves(tmp_path, 'refs/heads/later')
    assert not forgecoalesce._resolves(tmp_path, 'refs/heads/later')
    assert len(spawned) == 3, 'a missing ref was held'
    run_git(tmp_path, 'branch', 'later', head)
    assert forgecoalesce._resolves(tmp_path, 'refs/heads/later'), 'a ref that appeared later was not found'


def test_a_tips_history_is_read_once_per_held_read_and_never_held_past_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A consumer 2026-12-03: one ``rev-list`` per queue ROW, ~10 rows per sha (behind and the docs-only carry).

    PLANTED CONTROL: outside :func:`~dev_lab.dev.forgecoalesce.tips_held` every ask reads git (its *since* moves).
    """
    run_git(tmp_path, 'init', '-q')
    for subject in ('a', 'b'):
        run_git(tmp_path, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', subject)
    head = git_out(tmp_path, 'rev-parse', 'HEAD')
    spawned: list[str] = []
    real = door.run

    def counted(argv: list[str], *args: object, **kwargs: Any) -> object:  # noqa: ANN401 -- subprocess keywords, passed through
        spawned.extend(str(one) for one in argv if one == 'rev-list')
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(door, 'run', counted)
    with forgecoalesce.tips_held():
        answers = [forgecoalesce.earlier_tips(tmp_path, head) for _ in range(3)]
    assert answers == [[git_out(tmp_path, 'rev-parse', 'HEAD~1')]] * 3
    assert len(spawned) == 1, 'the same history was read again inside one read'
    forgecoalesce.earlier_tips(tmp_path, head)
    forgecoalesce.earlier_tips(tmp_path, head)
    assert len(spawned) == 3, 'an answer was held past its read'

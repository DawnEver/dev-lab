"""A relock re-renders the family files under the environment it just synced (v1 #442 item 4).

Measured 2026-11-28 (a consumer): ``dep --lock-upgrade --upgrade-package dev-lab`` moved
dev-lab, the new pin carried a deny row, and ``deny-rules.json`` stayed stale until a hand re-render a commit later.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import _dep_aftersync
from dev_lab.dev.famfiles import RENDER_COMMAND

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest


class _Done:
    returncode = 0


def _calls(monkeypatch: pytest.MonkeyPatch) -> tuple[list[list[str]], Callable[..., _Done]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(_dep_aftersync, 'migrate_box', lambda _python, run: 0)  # noqa: ARG005

    def run(argv: list[str], **_kw: object) -> _Done:
        calls.append(list(argv))
        return _Done()

    return calls, run


def test_a_relock_re_renders_under_the_new_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls, run = _calls(monkeypatch)
    assert _dep_aftersync.after_sync(tmp_path, 'new-python', run=run, relocked=True) == 0
    module = RENDER_COMMAND.split()[-1]
    assert ['new-python', '-m', module, '--repo', str(tmp_path)] in calls


def test_a_plain_sync_renders_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls, run = _calls(monkeypatch)
    _dep_aftersync.after_sync(tmp_path, 'new-python', run=run)
    assert not any(RENDER_COMMAND.split()[-1] in argv for argv in calls)


def test_a_failed_render_fails_the_relock_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_dep_aftersync, 'migrate_box', lambda _python, run: 0)  # noqa: ARG005

    class Failed:
        returncode = 3

    code = _dep_aftersync.after_sync(tmp_path, 'new-python', run=lambda _argv, **_kw: Failed(), relocked=True)
    assert code == 3
    assert RENDER_COMMAND in capsys.readouterr().out

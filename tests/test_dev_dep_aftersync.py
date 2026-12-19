"""A relock re-renders the family files under the environment it just synced (v1 #442 item 4).

Measured 2026-11-28 (a consumer): ``dep --lock-upgrade --upgrade-package dev-lab`` moved
dev-lab, the new pin carried a deny row, and ``deny-rules.json`` stayed stale until a hand re-render a commit later.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from _venv_fake import built_env

from dev_lab.dev import _dep_aftersync, boxmigrate
from dev_lab.dev.famfiles import RENDER_COMMAND
from dev_lab.dev.hpcaccount import steps

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_lab.dev.hpcaccount.spec import Deployment, Repo


class _Done:
    """A finished child: the faked ``launch.run`` also answers the box's own probes (``vm_stat`` on macOS)."""

    returncode = 0
    stdout = ''
    stderr = ''


def _calls(monkeypatch: pytest.MonkeyPatch) -> tuple[list[list[str]], Callable[..., _Done]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(_dep_aftersync, 'migrate_box', lambda *_a, **_k: 0)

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
    monkeypatch.setattr(_dep_aftersync, 'migrate_box', lambda *_a, **_k: 0)

    class Failed:
        returncode = 3

    code = _dep_aftersync.after_sync(tmp_path, 'new-python', run=lambda _argv, **_kw: Failed(), relocked=True)
    assert code == 3
    assert RENDER_COMMAND in capsys.readouterr().out


_IR = 'dev_lab.dev.irschema'


def _tree(root: Path, *, ir: bool) -> Path:
    table = '[tool.dev_lab.ir_schema]\npackage = "pkg.generated"\n' if ir else ''
    (root / 'pyproject.toml').write_text(f'[project]\nname = "pkg"\n{table}', encoding='utf-8')
    return root


def test_a_tree_declaring_an_ir_schema_generates_it_under_the_new_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh worktree's venv could not import its package: the generated IR is git-ignored and nothing wrote it."""
    calls, run = _calls(monkeypatch)
    assert _dep_aftersync.after_sync(_tree(tmp_path, ir=True), 'new-python', run=run) == 0
    assert ['new-python', '-m', _IR, '--root', str(tmp_path), 'generate'] in calls


def test_planted_a_tree_without_an_ir_schema_generates_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls, run = _calls(monkeypatch)
    assert _dep_aftersync.after_sync(_tree(tmp_path, ir=False), 'new-python', run=run) == 0
    assert calls, 'PLANTED CONTROL: the fake door ran'
    assert not any(_IR in argv for argv in calls)


def test_a_failed_generate_fails_the_sync_by_name_with_its_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_dep_aftersync, 'migrate_box', lambda *_a, **_k: 0)

    class Failed:
        returncode = 4

    def run(argv: list[str], **_kw: object) -> object:
        return Failed() if _IR in argv else _Done()

    assert _dep_aftersync.after_sync(_tree(tmp_path, ir=True), 'new-python', run=run) == 4
    said = capsys.readouterr().out
    assert 'REFUSED' in said
    assert f'-m {_IR} --root {tmp_path} generate' in said


def _prep_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, ir: bool) -> tuple[int, list[list[str]]]:
    """The HPC prep job's build of a served checkout, every child faked: its exit and the children it ran."""
    checkout = tmp_path / 'repo'
    checkout.mkdir()
    _tree(checkout, ir=ir)
    with (checkout / 'pyproject.toml').open('a', encoding='utf-8') as manifest:
        manifest.write('[tool.lab_commons.hpc]\n')
    monkeypatch.setattr(boxmigrate, 'migrate', lambda *_a, **_k: 0)
    monkeypatch.setattr(steps, 'checkout_of', lambda *_a: checkout)
    monkeypatch.setattr(steps, '_key', lambda *_a: 'k')
    calls: list[list[str]] = []

    def run(argv: list[str], **_kw: object) -> object:
        calls.append(list(argv))
        return Failed() if _IR in argv else _Done()

    class Failed:
        returncode = 6
        stdout = ''
        stderr = ''

    monkeypatch.setattr(steps._door, 'run', run)
    step = steps.Step(steps.Tools(sh=('true',)), dry=False)

    def sync(*_a: object, env: dict[str, str] | None = None, **_k: object) -> int:
        if env:
            built_env(Path(env['UV_PROJECT_ENVIRONMENT']))
        return 0

    monkeypatch.setattr(step, 'change', sync)
    root = (tmp_path / 'root').as_posix()
    spec = cast('Deployment', SimpleNamespace(python='3.14', root=root, uv_cache='', uv_link_mode=''))
    return steps.build(step, spec, tmp_path, cast('Repo', SimpleNamespace(name='repo'))), calls


def test_the_hpc_prep_job_generates_a_served_repos_ir_and_fails_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The serve host's env built fine and every collection died on ``No module named '<pkg>.generated'``."""
    code, calls = _prep_build(tmp_path, monkeypatch, ir=True)
    [generate] = [argv for argv in calls if _IR in argv]
    assert generate[0].endswith(str(Path('bin') / 'python'))
    assert generate[2:] == [_IR, '--root', str(tmp_path / 'repo'), 'generate']
    assert code == 6, 'a generate that failed fails the prep job'
    assert 'REFUSED' in capsys.readouterr().out


def test_planted_the_hpc_prep_job_of_a_repo_without_an_ir_schema_generates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, calls = _prep_build(tmp_path, monkeypatch, ir=False)
    assert code == 0
    assert not any(_IR in argv for argv in calls)

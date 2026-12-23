"""THE HEAVY CACHES LEAVE A FULL VOLUME: a host binds ``[storage.roots] venvs`` / ``build`` and every writer follows.

The wall: an FSLogix profile volume at ``C:/Users/<user>`` (63 GB, 1.17 GB free) held every worktree's
``.venvs`` and cargo's target while ``C:`` had 255 GB free; os error 112 stopped every native build. The machine
file's ``[storage.roots]`` already bound output and worktrees; the venv home and cargo's target now follow it too.
"""

from __future__ import annotations

import errno
from pathlib import Path

import pytest
from _venv_fake import built_env
from lab_commons.config import CONFIG_ENV

from dev_lab.dev import cargobox, diskfull, machinereclaim, venvcurrent, venvpointer, venvprune, venvshare


def _bind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **roots: str) -> None:
    machine = tmp_path / 'machine.toml'
    body = ''.join(f'{kind} = "{root}"\n' for kind, root in roots.items())
    machine.write_text(f'[storage.roots]\n{body}', encoding='utf-8')
    monkeypatch.setenv(CONFIG_ENV, str(machine))


def test_an_unbound_venv_home_stays_in_the_checkout(tmp_path: Path) -> None:
    assert venvpointer.home(tmp_path / 'repo') == tmp_path / 'repo' / venvpointer.HOME


def test_a_bound_venv_home_is_per_checkout_under_the_declared_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    big = (tmp_path / 'big').as_posix()
    _bind(tmp_path, monkeypatch, venvs=f'{big}/{{repo}}/venvs')
    root = tmp_path / 'repo'
    root.mkdir()
    assert venvpointer.home(root) == tmp_path / 'big' / 'repo' / 'venvs' / 'repo' / venvpointer.HOME


def test_a_published_env_in_a_bound_home_is_named_reclaimed_and_traced_to_its_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(tmp_path, monkeypatch, venvs=f'{(tmp_path / "big").as_posix()}/{{repo}}')
    root = tmp_path / 'repo'
    root.mkdir()
    home = venvpointer.home(root)
    for name in ('a-20261101T000000Z', 'a-20261102T000000Z'):
        built_env(home / name)
    venvcurrent.publish(root, home / 'a-20261102T000000Z', census=list)
    assert venvpointer.named(root) == (home / 'a-20261102T000000Z').resolve()
    assert venvpointer.env_checkout(home / 'a-20261102T000000Z') == root, 'the bound env names its checkout'
    assert not (root / venvpointer.HOME).exists(), 'nothing heavy lands in the checkout'
    assert root in list(venvprune.checkouts([root]))
    rows = {row.env.name: row.keep for row in venvprune.plan(root, census=list)}
    assert rows == {'a-20261101T000000Z': '', 'a-20261102T000000Z': rows['a-20261102T000000Z']}
    assert rows['a-20261102T000000Z'], 'the live env is kept'


def test_a_fresh_build_goes_to_the_bound_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _bind(tmp_path, monkeypatch, venvs=f'{(tmp_path / "big").as_posix()}/{{repo}}')
    root = tmp_path / 'repo'
    root.mkdir()
    (root / 'uv.lock').write_text('', encoding='utf-8')
    assert venvcurrent.fresh(root).parent == venvpointer.home(root)


def test_cargobox_builds_into_a_bound_build_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _bind(tmp_path, monkeypatch, build=f'{(tmp_path / "big").as_posix()}/{{repo}}/target')
    root = tmp_path / 'repo'
    root.mkdir()
    target = tmp_path / 'big' / 'repo' / 'target'
    assert cargobox.targeted(['test', '-p', 'x', '--', 'f'], root=root) == [
        'test', '--target-dir', str(target), '-p', 'x', '--', 'f',
    ]  # fmt: skip


def test_cargobox_leaves_an_unbound_or_spelled_target_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert cargobox.targeted(['test', '-p', 'x'], root=tmp_path) == ['test', '-p', 'x']
    _bind(tmp_path, monkeypatch, build=f'{(tmp_path / "big").as_posix()}/{{repo}}')
    mine = ['build', '--target-dir', 'elsewhere']
    assert cargobox.targeted(mine, root=tmp_path) == mine


def test_the_disk_full_refusal_names_the_host_key_that_moves_the_caches(tmp_path: Path) -> None:
    root = tmp_path / 'repo'
    root.mkdir()
    said = diskfull.refusal(OSError(errno.ENOSPC, 'No space left on device'), root, census=tuple)
    assert '[storage.roots]' in said
    assert 'venvs = ' in said
    assert 'build = ' in said
    assert 'dev_lab.dev.venvprune --apply' in said, 'the existing gc door is named'


def test_a_lent_environment_in_a_bound_home_is_kept_by_every_reclaim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-23: the environments lay outside the worktrees, the loan was looked for inside, and none was found."""
    _bind(tmp_path, monkeypatch, venvs=f'{(tmp_path / "big").as_posix()}/{{repo}}')
    lender, borrower = tmp_path / 'lender', tmp_path / 'borrower'
    names = ('a-20261101T000000Z', 'a-20261102T000000Z')
    for tree in (lender, borrower):
        tree.mkdir()
        for name in names:
            built_env(venvpointer.home(tree) / name)
        (venvpointer.home(tree) / venvpointer.CHECKOUT_MARK).write_text(str(tree), encoding='utf-8')
        venvcurrent.publish(tree, venvpointer.home(tree) / names[1], census=list)
    lent, overlay = venvpointer.home(lender) / names[0], venvpointer.home(borrower) / names[1]
    trees = (lender, borrower)
    assert venvshare.borrowers(lent, checkouts=trees) == (), 'PLANTED CONTROL: nothing is lent yet'
    assert venvshare.lends(lender, checkouts=trees) == ''
    (overlay / venvpointer.BORROWED).write_text(str(lent.resolve()), encoding='utf-8')
    assert venvshare.borrowers(lent, checkouts=trees) == (overlay,)
    assert str(lent) in venvshare.lends(lender, checkouts=trees)
    assert venvshare.lends(borrower, checkouts=trees) == '', 'a borrower lends nothing'
    assert set(machinereclaim._env_dirs(lender)) == {venvpointer.home(lender) / name for name in names}

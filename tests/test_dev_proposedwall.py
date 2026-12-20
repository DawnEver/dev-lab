"""PROPOSED-BEFORE-COMMIT at the landing: a new rule ID or verb lands only declared and covered by a user receipt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest
from _forge_fake import git_out

from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.proposedwall import PROPOSED, main, new_names, proposed_walls
from dev_lab.dev.taskledger import LedgerUnresolvedError

if TYPE_CHECKING:
    from pathlib import Path

RECEIPT = '- 2026-12-14 D1: (user, 2026-12-14, session s) adopt NEW-RULE and launch -- user words: "yes"\n'
_NO_CLONE: Final = 'no tasks clone'
NOT_USER = '- 2026-12-14 D1: the seat thinks NEW-RULE is fine\n'


def _git(root: Path, *args: str) -> str:
    return git_out(root, *args)


def _repo(root: Path, *, rule: str = '', verb: str = '', message: str = 'feat: x') -> PullRequest:
    """A base declaring OLD-RULE and verb ``old``; a head adding *rule* / *verb* in a commit saying *message*."""
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'config', 'user.email', 't@t')
    _git(root, 'config', 'user.name', 't')
    (root / 'docs').mkdir()
    (root / 'src').mkdir()
    (root / 'docs' / 'refusals.md').write_text('# Refusals\n\n## OLD-RULE\n\ntext\n', encoding='utf-8')
    (root / 'src' / 'cli.py').write_text("verbs.add_parser('old')\n", encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '-m', 'base')
    _git(root, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    if rule:
        with (root / 'docs' / 'refusals.md').open('a', encoding='utf-8') as out:
            out.write(f'\n## {rule}\n\nwhy\n')
    if verb:
        with (root / 'src' / 'cli.py').open('a', encoding='utf-8') as out:
            out.write(f"verbs.add_parser('{verb}', help='x')\n")
    (root / 'src' / 'other.py').write_text('x = 1\n', encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '-m', message)
    head = _git(root, 'rev-parse', 'HEAD')
    return PullRequest(7, 'x', 'open', '', 'u', 'a', 'pr/toolchain/integration', 'integrate/main', head_sha=head)


def _walls(root: Path, pull: PullRequest, journal: str = '') -> list[str]:
    return [f'{w.rule}: {w.cause} || {w.door}' for w in proposed_walls(root, pull, journal=lambda _slug: journal)]


def test_new_rule_ids_and_verbs_are_found_mechanically(tmp_path: Path) -> None:
    pull = _repo(tmp_path, rule='NEW-RULE', verb='launch')
    assert new_names(tmp_path, _git(tmp_path, 'rev-parse', 'HEAD~1'), pull.head_sha) == ['NEW-RULE', 'launch']


def test_a_head_adding_no_new_name_is_unaffected(tmp_path: Path) -> None:
    assert _walls(tmp_path, _repo(tmp_path)) == []


def test_a_new_rule_id_declared_by_no_trailer_is_refused_as_undeclared(tmp_path: Path) -> None:
    (said,) = _walls(tmp_path, _repo(tmp_path, rule='NEW-RULE'), RECEIPT)
    assert said.startswith(f'{PROPOSED}: ')
    assert 'adds NEW-RULE' in said
    assert 'Proposed: <NAME>' in said


def test_a_declared_rule_id_without_a_receipt_is_pending_naming_it_and_the_ruling_door(tmp_path: Path) -> None:
    pull = _repo(tmp_path, rule='NEW-RULE', message='feat: x\n\nProposed: NEW-RULE')
    for journal in ('', NOT_USER):
        (said,) = _walls(tmp_path, pull, journal)
        assert 'declares PROPOSED NEW-RULE' in said
        assert 'task --task toolchain decide' in said


def test_a_declared_rule_id_with_a_journaled_receipt_is_ready(tmp_path: Path) -> None:
    pull = _repo(tmp_path, rule='NEW-RULE', message='feat: x\n\nProposed: NEW-RULE')
    assert _walls(tmp_path, pull, RECEIPT) == []


def test_a_new_verb_waits_like_a_rule_id(tmp_path: Path) -> None:
    pull = _repo(tmp_path, verb='launch', message='feat: x\n\nProposed: launch')
    assert _walls(tmp_path, pull, '') != []
    assert _walls(tmp_path, pull, RECEIPT) == []


def _private_repo(root: Path, trailer: str) -> PullRequest:
    """A head adding only private code (a module ``pkg/mod.py`` and a name ``reach_mem_gb``) under *trailer*."""
    _repo(root, message=f'feat: x\n\nProposed: {trailer}' if trailer else 'feat: x')
    (root / 'src' / 'pkg').mkdir()
    (root / 'src' / 'pkg' / 'mod.py').write_text('class Tap: ...\n', encoding='utf-8')
    (root / 'src' / 'other.py').write_text('reach_mem_gb = 1\n', encoding='utf-8')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-q', '--amend', '--no-edit')
    head = _git(root, 'rev-parse', 'HEAD')
    return PullRequest(7, 'x', 'open', '', 'u', 'a', 'pr/toolchain/integration', 'integrate/main', head_sha=head)


PR_2003: Final = 'dev_lab.dev._cargo_failures.item_result/step_report/Tap'


def test_a_pushed_private_trailer_does_not_block_the_landing(tmp_path: Path) -> None:
    for i, name in enumerate((PR_2003, '_cargo_failures.Tap', 'pkg.mod.Tap', 'reach_mem_gb')):
        root = tmp_path / str(i)
        root.mkdir()
        assert _walls(root, _private_repo(root, name), '') == []


def test_a_pushed_private_trailer_beside_a_receipted_verb_lands(tmp_path: Path) -> None:
    pull = _repo(tmp_path, verb='launch', message=f'feat: x\n\nProposed: launch\nProposed: {PR_2003}')
    assert _walls(tmp_path, pull, RECEIPT) == []


def test_the_commit_msg_row_refuses_a_private_trailer_naming_d227_and_the_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _private_repo(tmp_path, '')
    monkeypatch.chdir(tmp_path)
    for name in (PR_2003, '_cargo_failures.Tap', 'pkg.mod.Tap', 'reach_mem_gb'):
        message = tmp_path / 'MSG'
        message.write_text(f'feat: x\n\nProposed: {name}\n', encoding='utf-8')
        assert main(['--commit-msg-file', str(message)]) == 1
        said = capsys.readouterr()
        said = said.out + said.err
        assert name in said
        assert 'D227' in said
        assert 'drop that `Proposed:` trailer line and commit again' in said


def test_the_commit_msg_row_admits_public_trailers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _private_repo(tmp_path, '')
    monkeypatch.chdir(tmp_path)
    message = tmp_path / 'MSG'
    message.write_text('feat: x\n\nProposed: launch\nProposed: NEW-RULE\nProposed: --dry-run\n', encoding='utf-8')
    assert main(['--commit-msg-file', str(message)]) == 0


def test_a_private_name_with_no_trailer_is_admitted(tmp_path: Path) -> None:
    assert _walls(tmp_path, _private_repo(tmp_path, ''), '') == []


def test_a_public_verb_without_a_receipt_is_refused_and_with_one_admitted(tmp_path: Path) -> None:
    pull = _repo(tmp_path, verb='launch', message='feat: x\n\nProposed: launch')
    (said,) = _walls(tmp_path, pull, '')
    assert 'declares PROPOSED launch' in said
    assert _walls(tmp_path, pull, RECEIPT) == []


def test_public_shaped_trailers_without_new_code_are_not_called_private(tmp_path: Path) -> None:
    for i, name in enumerate(('--dry-run', 'IR-Schema-Major', 'tool.dev_lab.freeze.repo', 'standing-orders')):
        root = tmp_path / str(i)
        root.mkdir()
        assert _walls(root, _private_repo(root, name), '') == []


def test_a_host_without_the_task_ledger_walls_the_receipt_as_unreadable_never_errors_or_passes(tmp_path: Path) -> None:
    def no_ledger(_slug: str) -> str:
        raise LedgerUnresolvedError(_NO_CLONE)

    pull = _repo(tmp_path, rule='NEW-RULE', message='feat: x\n\nProposed: NEW-RULE')
    (wall,) = proposed_walls(tmp_path, pull, journal=no_ledger)
    assert wall.rule == PROPOSED
    assert 'cannot be read on this host' in wall.cause
    assert 'NEW-RULE' in wall.cause
    assert 'forge land 7' in wall.door
    # the planted control: a host holding the ledger still judges the receipt
    assert _walls(tmp_path, pull, RECEIPT) == []

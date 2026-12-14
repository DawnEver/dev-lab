"""PROPOSED-BEFORE-COMMIT at the landing: a new rule ID or verb lands only declared and covered by a user receipt."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from _forge_fake import git_out

from dev_lab.dev.proposedwall import PROPOSED, new_names, proposed_walls

if TYPE_CHECKING:
    from pathlib import Path

RECEIPT = '- 2026-12-14 D1: (user, 2026-12-14, session s) adopt NEW-RULE and launch -- user words: "yes"\n'
NOT_USER = '- 2026-12-14 D1: the seat thinks NEW-RULE is fine\n'


@dataclass(frozen=True)
class _Pull:
    number: int
    head: str
    base: str
    head_sha: str


def _git(root: Path, *args: str) -> str:
    return git_out(root, *args)


def _repo(root: Path, *, rule: str = '', verb: str = '', message: str = 'feat: x') -> _Pull:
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
    return _Pull(7, 'pr/toolchain/integration', 'integrate/main', _git(root, 'rev-parse', 'HEAD'))


def _walls(root: Path, pull: _Pull, journal: str = '') -> list[str]:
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

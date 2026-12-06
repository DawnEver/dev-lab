"""The catalogue is a repo's forge home: it beats a stale origin, names itself on "archived"; --repo overrides."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from dev_lab.dev import _forgecli_args, forgeclient, forgehome
from dev_lab.dev.forge import Forge, UnreadableRemote

LIVE = {'family_repos': {'alpha': {'remote': 'https://new.example/o/alpha.git', 'branch': 'integrate/main'}}}
STALE = Forge(host='old.example', owner='o', repo='alpha')


def test_the_catalogue_wins_over_a_disagreeing_origin_and_says_the_door(tmp_path: Path) -> None:
    where = forgehome.home(tmp_path, STALE, LIVE)
    assert where.forge == Forge(host='new.example', owner='o', repo='alpha')
    assert 'old.example/o/alpha' in where.said
    assert 'new.example/o/alpha' in where.said
    assert f'git -C {tmp_path.as_posix()} remote set-url origin https://new.example/o/alpha.git' in where.said


def test_an_agreeing_origin_is_silent_and_an_uncatalogued_one_is_kept(tmp_path: Path) -> None:
    same = Forge(host='new.example', owner='o', repo='alpha')
    assert forgehome.home(tmp_path, same, LIVE) == forgehome.Home(same, 'https://new.example/o/alpha.git')
    other = Forge(host='old.example', owner='o', repo='beta')
    assert forgehome.home(tmp_path, other, LIVE) == forgehome.Home(other)


def test_an_archived_refusal_names_the_catalogued_home(tmp_path: Path) -> None:
    where = forgehome.home(tmp_path, Forge(host='new.example', owner='o', repo='alpha'), LIVE)
    said = forgehome.archived_line('the forge answered 403: Repository was archived so is read-only.', where)
    assert 'is archived' in said
    assert 'https://new.example/o/alpha.git' in said
    assert forgehome.archived_line('the forge answered 404: not found', where) == ''
    lone = forgehome.archived_line('archived', forgehome.Home(STALE))
    assert '--repo <owner/name>' in lone


def test_repo_overrides_the_catalogue_and_a_malformed_one_is_refused(tmp_path: Path) -> None:
    where = forgehome.home(tmp_path, STALE, LIVE, repo='elsewhere/thing')
    assert where == forgehome.Home(Forge(host='old.example', owner='elsewhere', repo='thing'))
    with pytest.raises(UnreadableRemote, match='not <owner>/<name>'):
        forgehome.home(tmp_path, STALE, LIVE, repo='nothing')


def test_client_for_uses_the_catalogue_and_says_the_mismatch_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[Forge] = []
    monkeypatch.setattr(forgeclient, 'forge_from_remote', lambda *_a, **_k: STALE)
    monkeypatch.setattr(forgeclient, 'provenance', lambda *_a: None)

    def stored(forge: Forge, **_kwargs: object) -> argparse.Namespace:
        built.append(forge)
        return argparse.Namespace()

    monkeypatch.setattr(forgeclient, 'stored_client', stored)
    forgeclient.client_for(tmp_path, live=LIVE, outbox=tmp_path)
    forgeclient.client_for(tmp_path, live=LIVE, outbox=tmp_path, repo='elsewhere/thing')
    assert built == [Forge('new.example', 'o', 'alpha'), Forge('old.example', 'elsewhere', 'thing')]
    assert capsys.readouterr().err.count('remote set-url origin https://new.example/o/alpha.git') == 1


@pytest.mark.parametrize('argv', [['issue', 'comment', '7', '--body', 'x'], ['pr', 'view', '7']])
def test_issue_and_pr_verbs_take_repo(argv: list[str]) -> None:
    assert _forgecli_args.parser().parse_args([*argv, '--repo', 'elsewhere/thing']).repo == 'elsewhere/thing'

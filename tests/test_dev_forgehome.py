"""The catalogue is a repo's forge home: it beats a stale origin, names itself on "archived"; --repo overrides."""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from dev_lab.dev import _forgecli_args, forgecli, forgeclient, forgehome, forgeissuepr
from dev_lab.dev.forge import Forge, UnreadableRemote

LIVE = {'family_repos': {'alpha': {'remote': 'https://new.example/o/alpha.git', 'branch': 'integrate/main'}}}
STALE = Forge(host='old.example', owner='o', repo='alpha')


def test_the_catalogue_wins_over_a_disagreeing_origin_and_says_the_door(tmp_path: Path) -> None:
    where = forgehome.home(tmp_path, STALE, LIVE)
    assert where.forge == Forge(host='new.example', owner='o', repo='alpha')
    assert 'old.example/o/alpha' in where.said
    assert 'new.example/o/alpha' in where.said
    assert f'git -C {tmp_path.as_posix()} remote set-url origin https://new.example/o/alpha.git' in where.said


def test_an_agreeing_origin_is_silent_and_an_uncataloged_one_is_kept(tmp_path: Path) -> None:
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
    with pytest.raises(UnreadableRemote, match=r"--repo 'nothing' names no family repo.*known: alpha"):
        forgehome.home(tmp_path, STALE, LIVE, repo='nothing')
    with pytest.raises(UnreadableRemote, match='not <owner>/<name>'):
        forgehome.home(tmp_path, STALE, LIVE, repo='a/b/c')


def test_a_bare_repo_name_resolves_through_the_catalogue(tmp_path: Path) -> None:
    where = forgehome.home(tmp_path, STALE, LIVE, repo='Alpha')
    assert where == forgehome.Home(
        Forge(host='new.example', owner='o', repo='alpha'), 'https://new.example/o/alpha.git'
    )
    twins = {'family_repos': {'alpha': {'remote': 'https://a.example/o/alpha.git'},
                              'alpha-fork': {'remote': 'https://b.example/p/alpha.git'}}}  # fmt: skip
    with pytest.raises(UnreadableRemote, match=r'ambiguous.*a\.example/o/alpha.*b\.example/p/alpha'):
        forgehome.home(tmp_path, STALE, twins, repo='alpha')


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


def test_an_unreadable_remote_is_one_refusal_line_with_its_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    def refuse(_args: list[str]) -> int:
        forgehome.home(tmp_path, STALE, LIVE, repo='nothing')
        return 0

    monkeypatch.setattr(forgeissuepr, 'issue_and_pr', refuse)
    assert forgecli.main(['issue', 'view', '213', '--repo', 'nothing']) == 2
    err = capsys.readouterr().err
    assert 'Traceback' not in err
    assert "UNREADABLE-REMOTE: forge issue view: --repo 'nothing' names no family repo" in err
    assert 'door:' in err


def test_a_retired_placement_table_is_one_refusal_line_through_forge_land(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from dev_lab.dev import codeplace, forgeland  # noqa: PLC0415 -- the planted wall's reader and door

    (tmp_path / 'pyproject.toml').write_text('[tool.dev_lab.placement]\ncode = ["src"]\n', encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    def refuse(_args: list[str]) -> int:
        codeplace.placement_table(tmp_path)
        return 0

    monkeypatch.setattr(forgeland, 'main', refuse)
    assert forgecli.main(['land', '202']) == 2
    err = capsys.readouterr().err
    assert 'Traceback' not in err
    assert 'PLACEMENT-NOT-DECLARED: forge land 202:' in err
    assert 'FORMATS-MIGRATE-ONCE' in err
    assert 'door:' in err

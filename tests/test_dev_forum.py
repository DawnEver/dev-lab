"""dev_lab.dev.forum: watch, census and read against a fake forge."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from dev_lab.dev import forum
from dev_lab.dev.forgefailure import ForgeCallFailed

NOW = datetime(2026, 12, 8, 23, 0, tzinfo=UTC)


def _at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


def _c(cid: int, body: str, minutes_ago: int = 5, issue: int = 705) -> dict[str, Any]:
    return {
        'id': cid,
        'body': body,
        'user': {'login': 'bot'},
        'created_at': _at(minutes_ago),
        'updated_at': _at(minutes_ago),
        'issue_url': f'https://forge/api/v1/repos/o/r/issues/{issue}',
    }


@dataclass(frozen=True)
class Where:
    """The fake forge's place."""

    host: str = 'forge'
    owner: str = 'o'
    repo: str = 'r'


class FakeForge:
    """A forge answering ``/issues/comments`` (paged by 50) and ``/issues/comments/<id>``."""

    def __init__(self, comments: list[dict[str, Any]]) -> None:
        """Answer from *comments*."""
        self.comments = comments
        self.repo = 'repos/o/r'
        self.forge = Where()
        self.paths: list[str] = []

    def call(self, method: str, path: str, body: object = None) -> Any:  # noqa: ANN401 -- JSON
        assert method == 'GET'
        self.paths.append(path)
        if '/issues/comments/' in path:
            cid = int(path.rsplit('/', 1)[-1])
            return next(c for c in self.comments if c['id'] == cid)
        page = int(path.split('page=')[1].split('&', maxsplit=1)[0])
        return self.comments[(page - 1) * 50 : page * 50]


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forum, 'feed_dir', lambda: tmp_path)


def test_watch_prints_new_marks_and_drops_noise(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge(
        [
            _c(1, '**S2-1:** PROPOSED a new verb'),
            _c(2, '**forge tidy** at now (a closed issue reopens to undo):'),
            _c(3, 'Closed: folded into #700'),
            _c(4, '**G-1:** my own post'),
            _c(5, '**S3-1:** fast-review please, D656 pass'),
            _c(6, 'Retargeted from `main` to `integration`: every pull request'),
            _c(7, 'part settled: superseded by abc123'),
        ]
    )
    assert forum.main(['watch', '--self', 'G-1'], client=fake, now=NOW, seats=list) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line.split()[1] for line in out] == ['c1', 'c5']
    assert '[PROPOSED]' in out[0]
    assert '[FAST-REVIEW]' in out[1]
    assert '[D656]' in out[1]
    assert 'since=' in fake.paths[0]


def test_watch_cursor_persists_and_never_replays(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    fake = FakeForge([_c(1, 'hello')])
    forum.main(['watch'], client=fake, now=NOW, seats=list)
    fake.comments.append(_c(2, 'again', minutes_ago=1))
    forum.main(['watch'], client=fake, now=NOW, seats=list)
    out = capsys.readouterr().out.splitlines()
    assert [line.split()[1] for line in out] == ['c1', 'c2']
    state = json.loads((tmp_path / 'forum' / 'forge' / 'o' / 'r.json').read_text())
    assert state['since'] == _at(1)
    assert _at(5) in fake.paths[-1].replace('%3A', ':')


def test_watch_pages_past_fifty(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge([_c(i, f'post {i}') for i in range(1, 61)])
    forum.main(['watch'], client=fake, now=NOW, seats=list)
    assert len(capsys.readouterr().out.splitlines()) == 60


def test_census_flags_silent_and_wait(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge(
        [
            _c(1, '**S2-1:** working on it', minutes_ago=90),
            _c(2, '**ENG-2:** blocked: waiting on a receipt', minutes_ago=3),
            _c(3, '**G-1:** landed #12', minutes_ago=2),
        ]
    )
    pushes = {'origin/pr/v1-migration/integration': _at(10)}
    assert (
        forum.main(
            ['census', '--silent-min', '30', '--json'],
            client=fake,
            now=NOW,
            pushes=lambda: pushes,
            seats=lambda: ['S2-1', 'eng-2', 'G-1'],
        )
        == 0
    )
    got = json.loads(capsys.readouterr().out)
    seats = {s['seat']: s for s in got['seats']}
    assert seats['S2-1']['flags'] == ['SILENT']
    assert seats['eng-2']['flags'] == ['WAIT']
    assert seats['G-1']['flags'] == []
    assert seats['S2-1']['minutes'] == 90
    assert got['branches'] == [{'branch': 'origin/pr/v1-migration/integration', 'pushed': _at(10), 'minutes': 10}]


def test_census_prints_one_line_per_seat(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge([_c(1, '**S2-1:** hi', minutes_ago=40)])
    forum.main(['census', '--seat', 'S2-1'], client=fake, now=NOW, pushes=dict, seats=list)
    lines = capsys.readouterr().out.splitlines()
    assert lines[1:] == ['no origin/pr/*/integration branch in this checkout']
    for word in ('S2-1', 'SILENT', 'c1'):
        assert word in lines[0]


def test_read_prints_full_bodies(capsys: pytest.CaptureFixture[str]) -> None:
    long = 'x' * 9000
    fake = FakeForge([_c(11, long), _c(12, 'short')])
    assert forum.main(['read', '11', 'c12'], client=fake, now=NOW) == 0
    out = capsys.readouterr().out
    for part in (long, '#### c12', 'short'):
        assert part in out


def test_unknown_verb_names_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert forum.main(['nope'], client=FakeForge([]), now=NOW) == 2
    assert 'usage:' in capsys.readouterr().err


def test_seat_of_reads_the_speaker_at_the_head() -> None:
    assert forum.seat_of('**ENG-2:** done', ['eng-2']) == 'eng-2'
    assert forum.seat_of('**lead-7:** landed #3') == 'lead-7'
    assert forum.seat_of('x' * 200 + '**late-1:**') == ''


@pytest.mark.parametrize(
    ('body', 'seat'),
    [
        ('[M2-forum] **Double-work guard:** the integrator assigned', 'M2-forum'),
        ('[M1 · claude · toolchain] Not idle. **Receipt-format migration:** BUILT', 'M1-toolchain'),
        ('[G · claude · integrate/main] [G-forum] D656 fast review of M5-3 c165585', 'G-forum'),
        ('[G · claude · pr/em-transient/integration] [G-1 · claude] Back.', 'G-1'),
        ('[M1 · agy · pr/field-solve/integration] [M1-2 / field-solve] Closed B51', 'M1-2'),
        ('[M4 · claude · pr/machine-cli/integration] M4-1: checked my edit', 'M4-1'),
        ('[M2 · codex · pr/circuits/integration] M2-1 LP058 head 21b9719', 'M2-1'),
        ('[G · claude · integrate/main] G-integrator has taken over integration', 'G-integrator'),
        ('[M5 · agy · pr/runtime-execution/x] [M5-1 · agy · runtime] -> M2-forum', 'M5-1'),
        ('[G · claude · integrate/main] [G · claude · toolchain] online', 'G-toolchain'),
        ('re: **ENG-2:** done', ''),
        ('-> M5-3: a reply that names another seat', ''),
    ],
)
def test_seat_of_never_takes_a_named_seat_or_a_bold_heading(body: str, seat: str) -> None:
    assert forum.seat_of(body, ['M5-3', 'M4-1', 'M2-1']) == seat


def test_the_trunk_roles_are_the_checkouts_registered_branches(tmp_path: Path) -> None:
    """D82: a known checkout's registered integration branch is "on the trunk"; the family default otherwise."""
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.dev_lab.integrator]\nintegration = "line/x"\ntrunk = "stable"\n', encoding='utf-8'
    )
    trunks = forum.trunk_roles(tmp_path)
    assert trunks == {'line/x', 'stable', ''}
    assert forum.seat_of('[G · claude · line/x] online', trunks=trunks) == 'G'
    assert forum.seat_of('[G · claude · line/x] online') == 'G-line/x', 'PLANTED CONTROL: the family fallback'
    assert forum.seat_of('[G · claude · integrate/main] online') == 'G', 'a header naming no repo keeps the fallback'


def test_a_checkout_registering_no_branch_falls_back_to_the_family_roles(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    assert forum.trunk_roles(tmp_path) == forum.FAMILY_TRUNK_ROLES


def test_census_skips_machine_posts(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeForge([_c(1, 'BREAK-GLASS merge (wave w) of abc into integrate/main'), _c(2, '[S2-1] hi')])
    forum.main(['census', '--json'], client=fake, now=NOW, pushes=dict, seats=list)
    assert [s['seat'] for s in json.loads(capsys.readouterr().out)['seats']] == ['S2-1']


def test_a_break_glass_merge_post_is_noise() -> None:
    assert forum.noise('BREAK-GLASS merge (wave 20261206T230033Z) of b87884f2c0d0 into integrate/main')


def test_an_empty_census_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    assert forum.main(['census', '--hours', '2'], client=FakeForge([]), now=NOW, pushes=dict, seats=list) == 0
    out = capsys.readouterr().out
    assert 'no seat post in the last 2h' in out
    assert 'no origin/pr/*/integration branch' in out


class _Refused(ForgeCallFailed):
    """A refused forge call carrying only its message."""

    def __init__(self, message: str) -> None:
        """Carry *message*."""
        OSError.__init__(self, message)


class RefusingForge(FakeForge):
    """A forge that answers 404 to every call."""

    def call(self, method: str, path: str, body: object = None) -> Any:  # noqa: ANN401 -- JSON
        msg = f'GET /{path}: the forge answered 404: Not Found'
        raise _Refused(msg)


def test_a_refused_forge_call_names_its_cause_and_door(capsys: pytest.CaptureFixture[str]) -> None:
    assert forum.main(['census', '--repo', 'o/other'], client=RefusingForge([]), now=NOW, pushes=dict, seats=list) == 1
    err = capsys.readouterr().err
    assert 'FORUM REFUSED' in err
    assert '404' in err
    assert 'checkout of that repository' in err

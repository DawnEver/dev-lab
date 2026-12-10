"""A SILENT FAILURE REACHES A HUMAN: one structured line always, the configured channels too, no paging storm."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from lab_commons.config import CONFIG_ENV

from dev_lab.dev import forgealarm as forgealarm_module
from dev_lab.dev.forgealarm import (
    AUTH,
    EVENT,
    INTEGRATION,
    Alarm,
    linked,
    main,
    repeat_window,
    running_checkout,
    sound,
)
from dev_lab.dev.metrics import HOST_FAILURE, read
from dev_lab.supervise.alert import Delivery
from dev_lab.supervise.notice import Context, Notice
from dev_lab.supervise.verdict import Severity

NOW = datetime(2026, 10, 11, 12, tzinfo=UTC)
ALARM = Alarm(AUTH, 'https://f/o/r.git', 'the forge refused the stored credential', 'remedy: auth login')
#: ``auth`` is a digest kind by default (ruling 2026-12-10); these tests promote it to page through ``[alerts] page``.
PAGED = {'page': [AUTH]}


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(CONFIG_ENV, str(tmp_path / 'config.toml'))


def _line(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    return json.loads(capsys.readouterr().err.strip().splitlines()[-1])


def test_every_alarm_is_one_structured_line_a_consumer_routes(capsys) -> None:
    """A digest kind is recorded for the daily digest -- and the line carries no token, only what happened."""
    assert sound(ALARM, alerts={}, now=NOW) == ('digest',)
    line = _line(capsys)
    assert (line['event'], line['kind'], line['repo'], line['delivered'], line['repeat']) == (
        EVENT,
        AUTH,
        'https://f/o/r.git',
        ['digest'],
        False,
    )


def test_a_configured_channel_takes_it_and_a_repeat_inside_the_window_is_not_delivered_again(capsys) -> None:
    sent: list[Notice] = []

    def telegram(notice: Notice) -> list[Delivery]:
        sent.append(notice)
        return [Delivery('telegram', ok=True)]

    assert sound(ALARM, alerts=PAGED, send=telegram, now=NOW) == ('telegram',)
    assert sent[0].title == ALARM.subject
    assert sent[0].findings == tuple(ALARM.body.splitlines())
    assert sound(ALARM, alerts=PAGED, send=telegram, now=NOW + timedelta(minutes=5)) == ()
    assert _line(capsys)['repeat'] is True, 'a five-minute cron does not page every five minutes'
    assert len(sent) == 1
    assert sound(ALARM, alerts=PAGED, send=telegram, now=NOW + timedelta(hours=6)) == ('telegram',), (
        'PLANTED CONTROL: past it'
    )


def test_the_repeat_window_is_the_receivers_declaration() -> None:
    """``[alerts] repeat``: the person paged decides how often, as a duration; absent, six hours."""
    sent: list[Notice] = []

    def telegram(notice: Notice) -> list[Delivery]:
        sent.append(notice)
        return [Delivery('telegram', ok=True)]

    assert repeat_window({}) == timedelta(hours=6)
    hourly = {'repeat': '1 h', **PAGED}
    assert sound(ALARM, alerts=hourly, send=telegram, now=NOW) == ('telegram',)
    assert sound(ALARM, alerts=hourly, send=telegram, now=NOW + timedelta(minutes=30)) == ()
    assert sound(ALARM, alerts=hourly, send=telegram, now=NOW + timedelta(hours=1)) == ('telegram',)
    assert len(sent) == 2


def test_the_repeat_window_carries_its_unit_and_the_retired_key_is_refused_with_its_line() -> None:
    assert repeat_window({'repeat': '30 min'}) == timedelta(minutes=30)
    with pytest.raises(ValueError, match=r'\[alerts\] repeat = 1 is a bare number'):
        repeat_window({'repeat': 1})
    with pytest.raises(ValueError, match=r'repeat_hours = 1 is retired.*write repeat = "1 h"'):
        repeat_window({'repeat_hours': 1})


def test_a_channel_that_failed_is_tried_again_next_tick() -> None:
    tries: list[bool] = []

    def flaky(_notice: Notice) -> list[Delivery]:
        tries.append(True)
        return [Delivery('telegram', ok=len(tries) > 1, detail='timeout')]

    assert sound(ALARM, alerts=PAGED, send=flaky, now=NOW) == ()
    assert sound(ALARM, alerts=PAGED, send=flaky, now=NOW + timedelta(minutes=5)) == ('telegram',)


def test_a_process_that_imports_no_dev_code_raises_one_through_the_cli(capsys) -> None:
    """``python -m dev_lab.dev.forgealarm <kind> <repo> <subject> <body>``: the hpc deploy's channel."""
    assert main(['run', 'https://f/o/r.git', 'the deploy refused r', 'its retired table']) == 0
    line = _line(capsys)
    assert (line['kind'], line['repo'], line['subject'], line['body']) == (
        'run',
        'https://f/o/r.git',
        'the deploy refused r',
        'its retired table',
    )


def test_a_failure_alarm_is_a_host_failure_once_per_window_and_a_prompt_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 metrics: a failure that reached a person by alarm, not as a PR status; a repeat is the same failure."""
    monkeypatch.chdir(tmp_path)
    sound(ALARM, alerts={}, now=NOW, root=tmp_path)
    sound(ALARM, alerts={}, now=NOW + timedelta(minutes=1), root=tmp_path)
    sound(Alarm(INTEGRATION, 'https://f/o/r.git', 'lane ready', ''), alerts={}, now=NOW, root=tmp_path)
    assert [(line['lab.rule.id'], line['vcs.repository.url.full']) for line in read(HOST_FAILURE, root=tmp_path)] == [
        (AUTH, 'https://f/o/r.git')
    ]


def test_a_forge_alarm_is_sent_with_its_pr_and_commit_linked() -> None:
    """The alarm's context reaches the notice; a forge URL links the PR and the commit; a prompt is a WARNING."""
    repo = 'https://git.example.org/org-x/acme-consumer.git'
    alarm = Alarm(
        INTEGRATION, repo, 'review blocks 3f2a9c81d7e4 (#5443)', 'fix it', context=Context(pr=5443, sha='3f2a9c81d7e4')
    )
    notice = alarm.as_notice()
    assert notice.severity is Severity.WARNING
    assert notice.context == Context(
        repo='org-x/acme-consumer',
        pr=5443,
        pr_url='https://git.example.org/org-x/acme-consumer/pulls/5443',
        sha='3f2a9c81d7e4',
        sha_url='https://git.example.org/org-x/acme-consumer/commit/3f2a9c81d7e4',
    )
    assert linked(Context(pr=1), 'owner/name') == Context(repo='owner/name', pr=1)  # control: no URL, no link


def test_an_alarm_started_in_the_home_dir_writes_nothing_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The hpc deploy starts the CLI in ``~``: its metrics line lands under --root, the cwd stays empty.

    PLANTED CONTROL: the same alarm read back from --root proves the line was written at all.
    """
    home, checkout = tmp_path / 'home', tmp_path / 'checkout'
    home.mkdir()
    monkeypatch.chdir(home)
    monkeypatch.setattr('dev_lab.dev.forgealarm.section', lambda _name: {})
    assert main(['--root', str(checkout), AUTH, 'https://f/o/r.git', 'subject', 'body']) == 0
    assert list(home.iterdir()) == []
    assert [line['lab.rule.id'] for line in read(HOST_FAILURE, root=checkout)] == [AUTH]


def test_the_default_metrics_root_is_the_running_checkout_never_the_cwd() -> None:
    """The default root holds ``.git`` and contains this very module: the checkout running the code."""
    root = running_checkout()
    assert (root / '.git').exists()
    assert Path(forgealarm_module.__file__).resolve().is_relative_to(root)

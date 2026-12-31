"""A SEND IS HANDED TO THE RESIDENT HEARER (toolchain D298): posted once, whoever posts it, and never sent twice."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import mail, mailpost

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

ROW = {'to': 'G', 'body': 'line one\nline two', 'sender': 'WSa', 'harness': 'codex', 'reply_to': '', 'session': ''}
SEND = ['send', 'G', '--body-file', '-', '--from', 'WSa', '--harness', 'codex']


@pytest.fixture(autouse=True)
def _spool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mailpost, 'spool', lambda: tmp_path)


@pytest.fixture
def hearer() -> Iterator[Callable[[Callable[[Mapping[str, str]], str]], None]]:
    """Start a hearer posting through the function given; it ends with the test."""
    ended = threading.Event()
    threads: list[threading.Thread] = []

    def start(post: Callable[[Mapping[str, str]], str]) -> None:
        def run() -> None:
            while not ended.wait(0.005):
                mailpost.beat()
                mailpost.post_waiting(post)

        mailpost.beat()
        threads.append(threading.Thread(target=run, daemon=True))
        threads[-1].start()

    yield start
    ended.set()
    for thread in threads:
        thread.join(5)


def test_the_hearer_posts_the_whole_message_once_and_leaves_nothing(
    hearer: Callable[..., None], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[Mapping[str, str]] = []

    def post(row: Mapping[str, str]) -> str:
        posted.append(row)
        return '77'

    hearer(post)
    assert mail.main(SEND, env={}, stdin=ROW['body']) == 0
    assert capsys.readouterr().out.strip() == 'sent c77 to G'
    assert posted == [ROW]
    assert [p.name for p in tmp_path.iterdir()] == ['live']


def test_a_refusal_of_the_server_is_the_senders(
    hearer: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    def post(_row: Mapping[str, str]) -> str:
        msg = 'POST /mail: 401'
        raise ValueError(msg)

    hearer(post)
    assert mail.main(SEND, env={}, stdin='x') == 1
    assert 'MAIL REFUSED by the server mailbox: POST /mail: 401' in capsys.readouterr().err


def test_the_sender_posts_itself_without_a_live_hearer_or_a_server_it_reaches(hearer: Callable[..., None]) -> None:
    assert mailpost.hand_over(ROW) is None, 'no hearer ever ran'

    def post(_row: Mapping[str, str]) -> str:
        msg = 'no route'
        raise OSError(msg)

    hearer(post)
    assert mailpost.hand_over(ROW) is None


def test_a_message_is_held_by_one_side_only(tmp_path: Path) -> None:
    mailpost.beat()
    assert mailpost.hand_over(ROW, take_s=0.05) is None, 'nobody took it: the sender took it back'
    assert mailpost.post_waiting(lambda _: '1') == 0, 'PLANTED CONTROL: a hearer waking late posts nothing'

    def takes_and_dies() -> None:
        while not (waiting := list(tmp_path.glob('*.out'))):
            pass
        waiting[0].rename(waiting[0].with_suffix('.taken'))

    thread = threading.Thread(target=takes_and_dies, daemon=True)
    thread.start()
    with pytest.raises(mailpost.Unanswered, match='may have been posted'):
        mailpost.hand_over(ROW, take_s=0.05, answer_s=0.3)
    thread.join(5)


def test_a_send_loads_no_forge_client() -> None:
    """2026-12-30: the client brought the server and the forge with it, 1.2 s of imports a message."""
    code = 'import sys, dev_lab.dev.mail; print(sorted(m for m in sys.modules if m.startswith("dev_lab.")))'
    done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, encoding='utf-8', check=True)
    assert 'dev_lab.dev.mailpost' in done.stdout
    for heavy in ('forgeclient', 'forgework', 'mailserver', 'mailverbs', 'netverb'):
        assert f"dev_lab.dev.{heavy}'" not in done.stdout, heavy


def test_the_door_prints_the_spool_a_sender_outside_python_writes_to() -> None:
    done = subprocess.run([sys.executable, '-m', 'dev_lab.dev.mailpost'], capture_output=True, text=True,
                          encoding='utf-8', check=True)  # fmt: skip
    printed = Path(done.stdout.strip())
    assert printed.is_absolute()
    assert printed.name == 'mailpost'


def test_an_answer_the_box_still_holds_is_read_a_moment_later(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-31: the message was posted and the send ended in a bare PermissionError."""
    answer = tmp_path / 'a.ans'
    answer.write_text('{"id": "7"}', encoding='utf-8')
    held, real = [1, 1], Path.read_text

    def read_text(self: Path, encoding: str | None = None) -> str:
        if held:
            held.pop()
            raise PermissionError(self)
        return real(self, encoding=encoding)

    monkeypatch.setattr(Path, 'read_text', read_text)
    assert mailpost._read(answer, until=mailpost.time.monotonic() + 5) == '{"id": "7"}'
    held.extend([1] * 9)
    with pytest.raises(mailpost.Unanswered, match='may have been posted'):
        mailpost._read(answer, until=0.0)

"""``forge serve`` -- a repo declaration the host cannot read is told on the repo's heads, never a traceback alone.

MEASURED 2026-12-13: a cluster serve host's kit predated a ``[tool.dev_lab.integrator]`` key, so ``load_policy``
raised out of every tick before anything was posted; the heads showed no status at all. PLANTED CONTROLS: a context
that already carries a status is never posted over (once per head), and a readable declaration posts nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
from lab_commons.compute.serves import Serves
from lab_commons.hpc.account import ClusterAccount

from dev_lab.dev import forgeserve, forgeserveunread
from dev_lab.dev.forgerunstate import Cluster
from dev_lab.dev.forgeservedeclared import DeclarationRefused
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import Client
from dev_lab.dev.producer import RETRYABLE

POLICY = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
SEAT = ClusterAccount('ada', 'alice')
LOCK = '[[package]]\nname = "dev-lab"\nsource = { git = "https://h/o/dev-lab.git?rev=x#0123456789abcdef0123" }\n'


def _no_client(_root: Path) -> Client:
    return cast('Client', None)  # every forge read is faked in the module


class _Pull:
    def __init__(self, sha: str) -> None:
        self.head_sha = sha


@dataclass
class _Forge:
    posted: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    held: list[CommitStatus] = field(default_factory=list)


@pytest.fixture
def forge(monkeypatch: pytest.MonkeyPatch) -> _Forge:
    seen = _Forge()
    monkeypatch.setattr(forgeserveunread, 'pr_list', lambda _c: (_Pull('a' * 40), _Pull('')))
    monkeypatch.setattr(forgeserveunread, 'status_list', lambda _c, _sha: tuple(seen.held))
    monkeypatch.setattr(forgeserveunread, 'required_at', lambda _root, _sha: frozenset({'base'}))
    monkeypatch.setattr(forgeserveunread, 'installed_sha', lambda: 'feedface' * 5)

    def post(_c: object, sha: str, **body: str) -> None:
        seen.posted.append((sha, body))

    monkeypatch.setattr(forgeserveunread, 'status_post', post)
    return seen


def _read(root: Path, said: list[str]) -> None:
    forgeserveunread.readable(root, _no_client, host='ada-alice', seat=SEAT, serves=Serves(), say=said.append)


def test_an_unknown_key_posts_kit_behind_on_each_head_and_releases_the_tick(forge: _Forge, tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(POLICY + 'from_a_newer_kit = 1\n', encoding='utf-8')
    (tmp_path / 'uv.lock').write_text(LOCK, encoding='utf-8')
    said: list[str] = []
    with pytest.raises(forgeserveunread.RepoUnread) as released:
        _read(tmp_path, said)
    assert isinstance(released.value, DeclarationRefused), 'forge serve exits 2 naming it'
    [(sha, body)] = forge.posted
    assert sha == 'a' * 40
    assert body['context'] == 'tests/base'
    assert body['state'] == 'error'
    text = body['description']
    assert text.startswith(RETRYABLE), 'retried once the host can read the repo'
    assert 'class=environment' in text
    assert "serve host ada-alice's dev-lab KIT is behind this repo (kit feedfacefeed" in text
    assert 'the repo pins dev-lab 0123456789ab' in text
    assert "'from_a_newer_kit'" in text
    assert 'deploy-fleet --account alice --at-integration' in text
    assert said == [f'[serve] told {"a" * 12} tests/base: this host cannot read the repo']


def test_any_other_refusal_names_the_host_and_door_not_the_kit(forge: _Forge, tmp_path: Path) -> None:
    said: list[str] = []
    with pytest.raises(forgeserveunread.RepoUnread) as released:
        _read(tmp_path, said)  # no pyproject.toml: the policy names no integration branch
    assert "serve host ada-alice cannot read this repo's declaration" in str(released.value)
    assert 'KIT is behind' not in str(released.value)
    assert len(forge.posted) == 1


def test_a_context_already_carrying_a_status_is_never_posted_over(forge: _Forge, tmp_path: Path) -> None:
    forge.held.append(CommitStatus('tests/base', 'error', 'told already', ''))
    with pytest.raises(forgeserveunread.RepoUnread):
        _read(tmp_path, [])
    assert forge.posted == [], 'once per head: no spam, and never over another host verdict'


def test_a_readable_declaration_posts_nothing(forge: _Forge, tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(POLICY, encoding='utf-8')
    _read(tmp_path, [])
    assert forge.posted == []


def test_a_workstation_serve_reads_nothing_here(forge: _Forge, tmp_path: Path) -> None:
    """Its own venv's kit is the repo's pinned one: only a seat's host kit can drift."""
    forgeserveunread.readable(tmp_path, _no_client, host='w', seat=None, serves=Serves(), say=print)
    assert forge.posted == []


def test_the_seat_serve_reads_the_repo_before_any_dispatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The live wall: the tick refused in ``seat_yields``; now the read before it releases the tick by name."""
    monkeypatch.setattr(forgeserve, 'origin_url', lambda _root: 'https://f/o/r.git')
    monkeypatch.setattr(forgeserve, 'declaration', lambda *_a, **_k: ({}, {}, None, Serves(), (), 'verification'))

    def refuse(*_a: object, **_k: object) -> None:
        msg = 'released, not served this tick: cannot read'
        raise forgeserveunread.RepoUnread(msg)

    monkeypatch.setattr(forgeserve, 'readable', refuse)
    monkeypatch.setattr(forgeserve, 'seat_yields', lambda *_a, **_k: pytest.fail('dispatched past an unread repo'))
    with pytest.raises(forgeserveunread.RepoUnread):
        forgeserve.serve(
            tmp_path, client=_no_client, machine='m', seat=SEAT, cluster=lambda: cast('Cluster', None),
            present=lambda _here: {},
            say=lambda _line: None, alarm=lambda _alarm: None,
        )  # fmt: skip

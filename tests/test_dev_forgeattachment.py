"""``forge attachment get`` / ``forge issue attachments``: the download side of ``issue comment --attach``."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest

from dev_lab.dev import _forgework_verbs, forgeattachment
from dev_lab.dev._forgebackends import GITHUB, backend_for
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgeattachment import fetch, issue_attachments
from dev_lab.dev.forgework import AttachRefused

if TYPE_CHECKING:
    from pathlib import Path

UUID = '4486b29b-b1e7-484e-8543-cb38b1e5549d'
DATA = b'reference data\n' * 10


@dataclass
class _Client:
    """A fake forge client: the attachment bytes at their URL, and the issue's raw comments."""

    forge: Forge = field(default_factory=lambda: Forge('f.example', 'o', 'r'))
    files: dict[str, bytes] = field(default_factory=dict)
    comments: list[dict[str, Any]] = field(default_factory=list)
    fetched: list[str] = field(default_factory=list)

    @property
    def backend(self) -> Any:  # noqa: ANN401
        return backend_for(self.forge)

    @property
    def repo(self) -> str:
        return self.backend.repo_path(self.forge)

    def download(self, url: str) -> bytes:
        self.fetched.append(url)
        return self.files[url]

    def call(self, method: str, path: str) -> list[dict[str, Any]]:
        assert (method, path) == ('GET', f'{self.repo}/issues/26/comments')
        return self.comments


def test_a_uuid_downloads_from_the_forge_host_and_is_saved_with_its_sha256(tmp_path: Path) -> None:
    url = f'https://f.example/attachments/{UUID}'
    client = _Client(files={url: DATA})
    digest = hashlib.sha256(DATA).hexdigest()
    saved = fetch(client, UUID, tmp_path / 'sub' / 'ref.bin', sha256=digest.upper())
    assert client.fetched == [url]
    assert (saved.sha256, saved.bytes) == (digest, len(DATA))
    assert (tmp_path / 'sub' / 'ref.bin').read_bytes() == DATA
    assert fetch(client, url, tmp_path / 'by-url.bin').sha256 == digest, 'a URL is taken as given'


def test_a_sha256_mismatch_writes_nothing_and_names_both_hashes(tmp_path: Path) -> None:
    client = _Client(files={f'https://f.example/attachments/{UUID}': DATA})
    with pytest.raises(AttachRefused, match=f'hashes to sha256={hashlib.sha256(DATA).hexdigest()}.*not the named 0+'):
        fetch(client, UUID, tmp_path / 'ref.bin', sha256='0' * 64)
    assert not list(tmp_path.iterdir())


def test_past_the_bound_github_and_a_non_ref_are_refused_naming_their_door(tmp_path: Path, monkeypatch) -> None:
    client = _Client(files={f'https://f.example/attachments/{UUID}': DATA})
    monkeypatch.setattr(_forgework_verbs, 'ATTACH_MAX_BYTES', 4)
    with pytest.raises(AttachRefused, match='past the attachment bound of 4 bytes'):
        fetch(client, UUID, tmp_path / 'ref.bin')
    with pytest.raises(AttachRefused, match='neither an attachment uuid nor a URL.*issue attachments'):
        fetch(client, 'ref.bin', tmp_path / 'ref.bin')
    hub = _Client(forge=Forge('github.com', 'o', 'r'))
    assert hub.backend is GITHUB
    with pytest.raises(AttachRefused, match='GitHub has no comment attachments.*records get'):
        fetch(hub, UUID, tmp_path / 'ref.bin')
    assert not list(tmp_path.iterdir())


def test_issue_attachments_lists_each_comments_assets() -> None:
    asset = {'name': 'ref.bin', 'uuid': UUID, 'size': 5194731, 'browser_download_url': 'https://f.example/attachments/x'}
    client = _Client(comments=[{'id': 77625, 'assets': []}, {'id': 77626, 'assets': [asset]}, {'id': 77627}])
    [listed] = issue_attachments(client, 26)
    assert (listed.comment, listed.name, listed.uuid, listed.size) == (77626, 'ref.bin', UUID, 5194731)


def test_the_cli_prints_saved_path_sha256_and_bytes(tmp_path: Path, monkeypatch, capsys) -> None:
    client = _Client(files={f'https://f.example/attachments/{UUID}': DATA})
    monkeypatch.setattr(forgeattachment, 'client_for', lambda *_a, **_k: client)
    out = tmp_path / 'ref.bin'
    assert forgeattachment.main(['get', UUID, '-o', str(out)], cwd=tmp_path) == 0
    assert f'saved {out} sha256={hashlib.sha256(DATA).hexdigest()} bytes={len(DATA)}' in capsys.readouterr().out
    assert forgeattachment.main(['get', UUID, '-o', str(out), '--sha256', 'f' * 64], cwd=tmp_path) == 2
    assert 'nothing was written' in capsys.readouterr().err

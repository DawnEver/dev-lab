"""The issue and pull-request verbs a forge :class:`~dev_lab.dev.forgework.Client` offers.

They are written once against the client's one REST door (:meth:`~dev_lab.dev.forgework.Client.call`) and the
repository it names; the client itself -- credential, retries, journal --
is :mod:`dev_lab.dev.forgework`.
"""

from __future__ import annotations

import hashlib
import urllib.parse
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev import sessionprs
from dev_lab.dev._forge_journal import LOOKBACK, Durable, Probe, since
from dev_lab.dev._forge_records import Comment, Issue, PullRequest, _issue, comment_of, draft_title, pull_of
from dev_lab.dev._forgebackends import GITHUB, Backend, backend_for
from dev_lab.dev.forgepages import issues
from dev_lab.dev.forgethreads import record_own

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from datetime import datetime

    from dev_lab.dev.forge import Forge

__all__ = ['ATTACH_MAX_BYTES', 'GITHUB_NO_ATTACH', 'AttachRefused', 'Attached', 'Verbs', 'bounded']

#: This door's bound on one comment attachment: the whole file is read into memory and sent in one request. The
#: forge's own ``[attachment] MAX_SIZE`` and ``ALLOWED_TYPES`` may refuse less; its refusal is quoted as it came.
ATTACH_MAX_BYTES: Final = 100 * 1024 * 1024
#: GitHub has no REST endpoint that attaches a file to a comment (its web editor's upload is not an API).
GITHUB_NO_ATTACH: Final = (
    'GitHub has no REST API that attaches a file to a comment, so nothing was posted. Door: commit the file and '
    'link its blob URL in the body, or attach it to a release (python -m dev_lab.dev.forge records put <name>) '
    'and link that'
)


class AttachRefused(ValueError):
    """A comment or attachment this door will not send: its cause and door are the message."""


def bounded(name: str, content: bytes) -> None:
    """Raise :class:`AttachRefused` when *content* is past :data:`ATTACH_MAX_BYTES`, naming its size and door."""
    if len(content) > ATTACH_MAX_BYTES:
        msg = (
            f'{name} is {len(content)} bytes, past the attachment bound of {ATTACH_MAX_BYTES} bytes. '
            'Door: split or compress it, or commit it and link its blob URL'
        )
        raise AttachRefused(msg)


@dataclass(frozen=True)
class Attached:
    """One file attached to a comment: its name, where it downloads from, its size and sha256."""

    name: str
    url: str
    size: int
    sha256: str


def _recent(door: Verbs, collection: str) -> str:
    return f'{door.repo}/{collection}?state=all&{door.backend.page_param}={LOOKBACK}'


def _stamped(door: Verbs, text: str) -> str:
    return text if door.stamp is None else f'{door.stamp}\n\n{text}'


class Verbs:
    """The issue and pull-request verbs, mixed into :class:`~dev_lab.dev.forgework.Client`, which supplies the rest.

    The client's fields the verbs read are declared here; :meth:`call` is the client's REST door.
    """

    forge: Forge
    stamp: str | None
    clock: Callable[[], datetime]

    if TYPE_CHECKING:

        def call(
            self, method: str, path: str, body: Mapping[str, Any] | None = None, durable: Durable | None = None
        ) -> Any:  # noqa: ANN401 -- JSON
            """One REST call: :meth:`dev_lab.dev.forgework.Client.call`."""
            ...

        def upload(
            self, path: str, *, field: str, filename: str, content: bytes, durable: Durable | None = None
        ) -> Any:  # noqa: ANN401 -- JSON
            """One multipart POST: :meth:`dev_lab.dev.forgework.Client.upload`."""
            ...

    @property
    def backend(self) -> Backend:
        """The backend this repository's host selects."""
        return backend_for(self.forge)

    @property
    def repo(self) -> str:
        """The repository's API collection path, which every verb's path starts with."""
        return self.backend.repo_path(self.forge)

    def issue_list(self, *, state: str = 'open', limit: int = 30, labels: Sequence[str] = ()) -> tuple[Issue, ...]:
        """Issues in *state* carrying every one of *labels*, read page by page (:func:`forgepages.issues`)."""
        return issues(self.call, f'{self.repo}/issues?{self.backend.list_query}', state, limit, labels)

    def issue_view(self, number: int) -> Issue:
        """One issue."""
        return _issue(self.call('GET', f'{self.repo}/issues/{number}'))

    def issue_create(self, title: str, body: str) -> Issue:
        """A new issue; the body carries the provenance line."""
        payload = {'title': title, 'body': _stamped(self, body)}
        probe = Probe(_recent(self, 'issues'), payload)
        return _issue(self.call('POST', f'{self.repo}/issues', payload, Durable(probe=probe)))

    def issue_comment(self, number: int, body: str) -> Comment:
        """A comment on an issue (or a PR, which both forges number as an issue)."""
        path, payload = f'{self.repo}/issues/{number}/comments', {'body': _stamped(self, body)}
        probe = Probe(f'{path}?since={since(self.clock())}', payload)
        posted = comment_of(self.call('POST', path, payload, Durable(probe=probe)))
        record_own(f'{self.forge.identity}#{number}', comment=posted.id)  # TASK-HEARS-ITS-FORGE-EVENTS: never news
        return posted

    def comment_attach(self, comment: int, name: str, content: bytes) -> Attached:
        """Attach *content* as *name* to comment *comment* (Gitea's comment assets API).

        Raises:
            AttachRefused: on GitHub (:data:`GITHUB_NO_ATTACH`), or past :data:`ATTACH_MAX_BYTES`.

        """
        if self.backend is GITHUB:
            raise AttachRefused(GITHUB_NO_ATTACH)
        bounded(name, content)
        path = f'{self.repo}/issues/comments/{comment}/assets?name={urllib.parse.quote(name)}'
        raw = self.upload(path, field='attachment', filename=name, content=content)
        url = str(raw.get('browser_download_url') or '')
        return Attached(str(raw.get('name') or name), url, len(content), hashlib.sha256(content).hexdigest())

    def issue_edit(self, number: int, body: str) -> Issue:
        """Replace an issue's body; the body is state, so no provenance line is added."""
        return _issue(self.call('PATCH', f'{self.repo}/issues/{number}', {'body': body}))

    def issue_close(self, number: int) -> Issue:
        """Close an issue; nothing is written but the state."""
        return _issue(self.call('PATCH', f'{self.repo}/issues/{number}', {'state': 'closed'}))

    def pr_create(self, title: str, body: str, *, head: str, base: str, draft: bool) -> PullRequest:
        """A new pull request from *head* into *base*; a *draft* in the forge's own way (:mod:`dev_lab.dev.forgedraft`).

        GitHub takes ``draft: true``; Gitea has no draft field, and reads its ``WIP:`` title prefix as one. Every
        door that opens a PR comes through here, so here it is recorded as the running agent session's
        (TASK-HEARS-ITS-FORGE-EVENTS, :func:`~dev_lab.dev.sessionprs.record_opened`), whatever a shell line printed.
        """
        if draft and self.backend is not GITHUB:
            title = draft_title(title)
        payload: dict[str, Any] = {'title': title, 'body': _stamped(self, body), 'head': head, 'base': base}
        if draft and self.backend is GITHUB:
            payload['draft'] = True
        durable = Durable(probe=Probe(_recent(self, 'pulls'), {'title': title, 'body': payload['body']}))
        made = self.call('POST', f'{self.repo}/pulls', payload, durable)
        return sessionprs.noted(self.forge, pull_of(made), branch=head)

    def pr_view(self, number: int) -> PullRequest:
        """One pull request."""
        return pull_of(self.call('GET', f'{self.repo}/pulls/{number}'))

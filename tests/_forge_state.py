"""A STATEFUL forge: issues, pull requests, comments and commit statuses that persist between calls, paged.

Gitea-shaped by default; built over a ``github.com`` :class:`Forge` it answers the GitHub paths of the same
verbs (the repository collection is the backend's, so one handler table serves both).

The recorder in ``_forge_fake.py`` replays canned answers, so it cannot show that running a tick twice
leaves ONE issue. This one holds the state, and it answers exactly as gitea does in the detail that
caused the 2026-10-12 flood: every plain issue carries ``"pull_request": null``.
"""

from __future__ import annotations

import base64
import itertools
import urllib.parse
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from dev_lab.dev.forge import Forge
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgereview_claim import DUE
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.forgework import GITEA_ACTIONS_LOGIN, Client
from dev_lab.dev.netverb import Attempt, Diagnosis, Report
from dev_lab.dev.platformparts import REVIEW_CONTEXT

API = '/api/v1/repos/o/r'
FORGE = Forge('forge.example.org', 'o', 'r')
NOW_HTTP = 'Mon, 12 Oct 2026 12:00:00 GMT'
#: Every pull write's order, as gitea's ``updated_unix`` keeps it: ``sort=recentupdate`` lists by it.
_TOUCHES = itertools.count()


class StateForge(Client):
    """A :class:`Client` whose every call is answered from in-memory issues; *fail_lists* refuses listings."""

    def __init__(self, forge: Forge = FORGE) -> None:
        super().__init__(forge, 'T', sleep=lambda _s: None)
        self.issues_by_number: dict[int, dict[str, Any]] = {}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.statuses: dict[str, list[dict[str, Any]]] = {}
        #: Every merge the forge was asked for, as sent: ``(number, body)``.
        self.merges: list[tuple[int, dict[str, Any]]] = []
        self.comments: dict[int, list[dict[str, Any]]] = {}
        #: The repository's Actions runs, as Gitea's ``GET .../actions/runs`` lists them.
        self.runs: list[dict[str, Any]] = []
        #: The repository's Actions workflows by file name and their state (``active``, ``disabled_manually``...).
        self.workflows: dict[str, str] = {}
        #: Every ``workflow_dispatch`` asked, as sent: ``(file, body)``.
        self.dispatched: list[tuple[str, dict[str, Any]]] = []
        #: The repository's default branch, as ``GET /repos/{o}/{r}`` names it.
        self.default_branch = 'main'
        #: Every branch the forge holds, by name: whether it is protected (``GET .../branches/<b>``).
        self.branches: dict[str, bool] = {'main': True}
        self.fail_lists = False
        self.deny_delete = False
        #: Every branch the forge was asked to delete (GitHub ``git/refs/heads/<b>``, Gitea ``branches/<b>``).
        self.deleted_refs: list[str] = []
        #: A branch tip that differs from its PR's head (a push after the merge); absent: the PR head's sha.
        self.tips: dict[str, str] = {}
        self.private: bool | None = True  # the repository's visibility, as the forge's `private` flag answers it
        self.login = 'a'  # who the token authenticates as: every comment it writes is authored by it
        #: ``{login: repository permission}`` as the forge records it; an absent login reads ``read``.
        self.permissions: dict[str, str] = {'a': 'write'}  # the default PR author is a maintainer: internal
        self._next_comment = 1000
        #: The forge's clock, the ``Date`` of every answer; an issue written is updated at it.
        self.now_http = NOW_HTTP
        #: Every call as ``METHOD path?query``, in order: what a test counts requests by.
        self.asked: list[str] = []
        #: ``pyproject.toml`` at every ref, ``pyproject_at`` overriding one ref.
        self.pyproject = "[project]\nname = 'r'\n"
        self.pyproject_at: dict[str, str | None] = {}  # ``None``: the file is absent at that ref
        #: Every PR review by pull number, as ``GET .../pulls/{n}/reviews`` lists them (:meth:`add_review`).
        self.reviews: dict[int, list[dict[str, Any]]] = {}
        #: Every PR's changed paths by pull number, as ``GET .../pulls/{n}/files`` lists them.
        self.files: dict[int, list[str]] = {}
        #: The repository's labels, and each issue's or PR's label ids, as the label routes answer them.
        self.labels: list[dict[str, Any]] = []
        self.issue_labels: dict[int, list[int]] = {}
        #: Every ``labeled`` event the forge raised: ``(number, label name)``, in order.
        self.labeled: list[tuple[int, str]] = []

    def add_run(
        self, head: str, *, repo: str = 'o/r', event: str = 'pull_request_target',
        path: str = 'review.yml@refs/pull/1/head', conclusion: str = 'success',
    ) -> tuple[int, str]:  # fmt: skip
        """An Actions run of *repo* at *head*: its id (``GITHUB_RUN_ID``) and its web URL, as Gitea answers them.

        By default the base's review run (``pull_request_target``, ``review.yml@<ref>``) concluded ``success``;
        ``conclusion=''`` is a run still in progress.
        """
        run_id = 7000 + len(self.runs)
        url = f'https://{self.forge.host}/{repo}/actions/runs/{len(self.runs) + 1}'
        self.runs.append(
            {'id': run_id, 'head_sha': head, 'html_url': url, 'event': event, 'path': path, 'conclusion': conclusion}
        )
        return run_id, url

    def add_review(self, number: int, *, login: str, state: str, commit: str) -> None:
        """*login*'s PR review on pull *number* at *commit*, ids ascending as the forge assigns them."""
        self._next_comment += 1
        row = {'id': self._next_comment, 'user': {'login': login}, 'state': state, 'commit_id': commit}
        self.reviews.setdefault(number, []).append(row)

    def _pulls_of(self, sha: str) -> list[dict[str, Any]]:
        return [pull for pull in self.pulls.values() if pull['head']['sha'] == sha]

    def _pull_of(self, sha: str) -> dict[str, Any]:
        """Gitea's ``commits/{sha}/pull``: the one pull at *sha*, else a 404."""
        found = self._pulls_of(sha)
        if not found:
            missing = Attempt(1, 404, 'not found', Diagnosis.FORGE_REFUSED)
            raise ForgeCallFailed(Report(('GET', 'commit pull'), (missing,), 1))
        return found[-1]

    def _runs(self, query: dict[str, str]) -> dict[str, Any]:
        mine = [r for r in self.runs if f'/{self.forge.owner}/{self.forge.repo}/' in r['html_url']]
        listed = [r for r in mine if r['head_sha'] == query.get('head_sha', r['head_sha'])][::-1]  # newest first
        return {'workflow_runs': listed, 'total_count': len(listed)}

    def _contents(self, path: str, ref: str) -> dict[str, Any]:
        text = self.pyproject_at.get(ref, self.pyproject) if path == 'pyproject.toml' else None
        if text is None:
            missing = Attempt(1, 404, 'not found', Diagnosis.UNCLASSIFIED)
            raise ForgeCallFailed(Report(('GET', 'contents'), (missing,), 1))
        return {'content': base64.b64encode(text.encode()).decode()}

    def _number(self) -> int:
        """Issues and pulls share one number space, as on both forges."""
        return max([*self.issues_by_number, *self.pulls], default=0) + 1

    def add_pull(
        self,
        head: str,
        base: str,
        *,
        title: str = 't',
        body: str = '',
        sha: str = '',
        fork: bool = False,
        draft: bool = False,
    ) -> int:
        number = self._number()
        self.branches.setdefault(head, False)
        self.branches.setdefault(base, False)
        self.pulls[number] = {
            'number': number,
            'title': title,
            'state': 'open',
            'merged': False,
            'draft': draft,
            'touched': next(_TOUCHES),
            'body': body,
            'html_url': f'https://{self.forge.host}/o/r/pulls/{number}',
            'user': {'login': 'a'},
            'head': {'ref': head, 'sha': sha, 'repo': {'full_name': 'fork/r' if fork else 'o/r'}},
            'base': {'ref': base, 'repo': {'full_name': 'o/r'}},
        }
        self.comments[number] = []
        return number

    def add_issue(self, title: str, body: str = '', *, state: str = 'open', **extra: object) -> int:
        number = self._number()
        self.issues_by_number[number] = {
            'number': number,
            'title': title,
            'state': state,
            'body': body,
            'html_url': f'https://forge.example.org/o/r/issues/{number}',
            'user': {'login': 'a'},
            'pull_request': None,
            'labels': [],
            'created_at': '2026-10-12T12:00:00+00:00',
            'updated_at': self._updated(),
        } | extra
        self.comments[number] = []
        return number

    def _updated(self) -> str:
        return parsedate_to_datetime(self.now_http).astimezone(UTC).isoformat()

    def titled(self, title: str, state: str = 'open') -> list[int]:
        return [n for n, i in self.issues_by_number.items() if i['title'] == title and i['state'] == state]

    @staticmethod
    def _page(items: list[dict[str, Any]], query: dict[str, str]) -> list[dict[str, Any]]:
        size = int(query.get('limit', '30'))
        page = int(query.get('page', '1'))
        return items[(page - 1) * size : page * size]

    def _shape(self, route: str) -> tuple[str, str]:  # noqa: PLR0911 -- one return per route family
        """The route's kind and the key in it (a number or a sha; ``''`` when none)."""
        api = self.repo
        fixed = {
            f'{self.backend.api_root}/user': 'user',
            api: 'repo',
            f'{api}/issues': 'issues',
            f'{api}/pulls': 'pulls',
            f'{api}/actions/runs': 'runs',
            f'{api}/labels': 'labels',
        }
        if route in fixed:
            return fixed[route], ''
        for prefix, kind in (
            (f'{api}/actions/runs/', 'run'),
            (f'{api}/actions/workflows/', 'workflow'),  # the key is ``<file>`` or ``<file>/dispatches``
            (f'{api}/contents/', 'contents'),
            (f'{api}/statuses/', 'statuses'),
            (f'{api}/git/refs/heads/', 'ref'),
            (f'{api}/branches/', 'branch'),
            (f'{api}/collaborators/', 'permission'),  # the key is ``<quoted login>/permission``
        ):
            if route.startswith(prefix):
                return kind, route.removeprefix(prefix)
        if route.startswith(f'{api}/commits/') and route.endswith(('/pull', '/pulls')):
            sha, _, tail = route.removeprefix(f'{api}/commits/').partition('/')
            return f'commit_{tail}', sha
        if route.startswith(f'{api}/commits/') and route.endswith('/check-runs'):  # GitHub's check runs: none here
            return 'check_runs', ''
        if route.startswith(f'{api}/commits/') and route.endswith('/statuses'):  # GitHub's list, with creators
            return 'statuses', route.removeprefix(f'{api}/commits/').removesuffix('/statuses')
        if route.startswith(f'{api}/pulls/'):
            rest = route.removeprefix(f'{api}/pulls/')
            number, _, tail = rest.partition('/')
            # gitea's ``pulls/{base}/{head}`` is the OLDEST PR of that pair
            kind = 'pull_pair' if not number.isdigit() else 'merge' if tail == 'merge' else 'pull'
            kind = tail if tail in {'reviews', 'files'} else kind
            return kind, rest if kind == 'pull_pair' else number
        head, _, tail = route.removeprefix(f'{api}/issues/').partition('/')
        if tail == 'labels' or tail.startswith('labels/'):
            return ('issue_labels' if tail == 'labels' else 'issue_label'), f'{head}/{tail.removeprefix("labels")}'
        if head == 'comments':
            return 'comment', tail
        return ('comments' if tail == 'comments' else 'issue'), head

    def _listed(self, query: dict[str, str]) -> list[dict[str, Any]]:
        if self.fail_lists:
            failed = Attempt(1, 502, 'bad gateway', Diagnosis.UNCLASSIFIED)
            raise ForgeCallFailed(Report(('GET', 'issues'), (failed,), 1))
        state = query.get('state', 'open')
        since = datetime.fromisoformat(query['since']) if 'since' in query else None
        newest = sorted(self.issues_by_number.items(), reverse=True)
        listed = [
            i | {'comments': len(self.comments[n]), 'labels': [*i['labels'], *self._issue_labels(str(n))]}
            for n, i in newest
            if state in ('all', i['state']) and (since is None or datetime.fromisoformat(i['updated_at']) >= since)
        ]
        return self._page(listed, query)

    def _workflow(self, name: str) -> str:
        """``GET .../actions/workflows/<file>``'s state, else GitHub's 404."""
        if name not in self.workflows:
            raise ForgeCallFailed(
                Report(('GET', 'workflow'), (Attempt(1, 404, 'Not Found', Diagnosis.FORGE_REFUSED),), 1)
            )
        return self.workflows[name]

    def _dispatch(self, name: str, sent: dict[str, Any]) -> None:
        """``POST .../dispatches``: recorded on an active workflow; GitHub's 422 on a disabled one."""
        if self._workflow(name) != 'active':
            refused = Attempt(
                1, 422, "Cannot trigger a 'workflow_dispatch' on a disabled workflow", Diagnosis.FORGE_REFUSED
            )
            raise ForgeCallFailed(Report(('POST', 'dispatches'), (refused,), 1))
        self.dispatched.append((name, sent))

    def _viewed(self, number: int) -> dict[str, Any]:
        """One issue as gitea's ``GET issues/{n}`` answers it: its labels inline, as in the listing."""
        held = self.issues_by_number[number]
        return held | {'labels': [*held['labels'], *self._issue_labels(str(number))]}

    def _comment(self, number: int, body: dict[str, Any]) -> dict[str, Any]:
        self._next_comment += 1
        made = {
            'id': self._next_comment,
            'body': body['body'],
            'html_url': f'c/{self._next_comment}',
            'issue_url': f'https://{self.forge.host}/o/r/issues/{number}',
            'user': {'login': self.login},
        }
        self.comments[number].append(made)
        return made

    def _edit_comment(self, comment_id: int, body: dict[str, Any]) -> dict[str, Any]:
        found = next(c for cs in self.comments.values() for c in cs if c['id'] == comment_id)
        found['body'] = body['body']
        return found

    def _pulls_listed(self, query: dict[str, str]) -> list[dict[str, Any]]:
        state = query.get('state', 'open')
        head = query.get('head', ':').partition(':')[2]  # GitHub's ``<owner>:<branch>`` filter
        listed = [
            p
            for _, p in sorted(self.pulls.items())
            if state in ('all', p['state'])
            and (not head or p['head']['ref'] == head)
            and query.get('base', p['base']['ref']) == p['base']['ref']
        ]
        if query.get('sort') == 'recentupdate':  # gitea: the most recently updated first
            listed.sort(key=lambda p: p['touched'], reverse=True)
        return self._page(listed, query)

    def _pull_pair(self, key: str) -> dict[str, Any]:
        """Gitea's ``GET pulls/{base}/{head}``: the OLDEST PR of the pair, whatever its state, else 404.

        Measured 2026-11-10 on a consumer forge: the pair answered closed #6078 while open draft #6151 had the
        same head and base, so the route is no "newest" lookup and a fake saying it was hid the defect. It matches
        the head BRANCH, which a PR whose branch was deleted keeps only as ``head.label`` (v1 #1116, measured
        2026-12-02: #995's ``head.ref`` read ``refs/pull/995/head``).
        """
        base, _, head = key.partition('/')
        base = urllib.parse.unquote(base)
        found = [
            p
            for _, p in sorted(self.pulls.items())
            if p['base']['ref'] == base and p['head'].get('label', p['head']['ref']) == head
        ]
        if not found:
            raise ForgeCallFailed(Report(('GET', 'pull'), (Attempt(1, 404, 'not found', Diagnosis.UNCLASSIFIED),), 1))
        return found[0]

    def _branch(self, name: str) -> dict[str, Any]:
        """``GET .../branches/<name>``: the branch and its protection, else 404."""
        if name not in self.branches:
            raise ForgeCallFailed(Report(('GET', 'branch'), (Attempt(1, 404, 'not found', Diagnosis.UNCLASSIFIED),), 1))
        heads = (p['head']['sha'] for p in self.pulls.values() if p['head']['ref'] == name)
        tip = self.tips.get(name) or next(heads, '')
        return {'name': name, 'protected': self.branches[name], 'commit': {'id': tip}}

    def _delete_branch(self, name: str) -> None:
        """``DELETE .../branches/<name>`` (Gitea): gone from the forge, recorded; 404 when it is not there."""
        if name not in self.branches:
            raise ForgeCallFailed(Report(('DELETE', 'branch'), (Attempt(1, 404, 'gone', Diagnosis.UNCLASSIFIED),), 1))
        del self.branches[name]
        self.deleted_refs.append(name)

    def _create_pull(self, body: dict[str, Any]) -> dict[str, Any]:
        number = self.add_pull(body['head'], body['base'], title=body['title'], body=body['body'])
        return self.pulls[number]

    def _edit_pull(self, number: int, body: dict[str, Any]) -> dict[str, Any]:
        if 'base' in body:  # both forges take the new base as a branch NAME and answer it as an object
            body = body | {'base': self.pulls[number]['base'] | {'ref': body['base']}}
        self.pulls[number] |= body | {'touched': next(_TOUCHES)}
        return self.pulls[number]

    def _merge(self, number: int, body: dict[str, Any]) -> None:
        self.merges.append((number, body))
        merged = {'state': 'closed', 'merged': True, 'merge_commit_sha': 'e' * 40, 'touched': next(_TOUCHES)}
        self.pulls[number] |= merged

    def _merge_github(self, number: int, body: dict[str, Any]) -> dict[str, Any]:
        """GitHub refuses a merge pinned to a sha that is no longer the PR head (409)."""
        if body.get('sha') != self.pulls[number]['head']['sha']:
            moved = Attempt(
                1, 409, 'Head branch was modified. Review and try the merge again.', Diagnosis.FORGE_REFUSED
            )
            raise ForgeCallFailed(Report(('PUT', 'merge'), (moved,), 1))
        self._merge(number, body)
        return {'merged': True}

    def _post_status(self, sha: str, body: dict[str, Any]) -> dict[str, Any]:
        """Gitea keeps every post, answering the state as ``status``; ids ascend across the forge."""
        self._next_comment += 1
        # Gitea records a job token's status as its Actions ghost (user -2) and answers ``"creator": null``, while
        # the same token's comments name its Actions user (D11, measured 2026-11-01).
        creator = None if self.login == GITEA_ACTIONS_LOGIN else {'login': self.login}
        # Gitea stamps every status with its own post time, which a reader parses into a datetime.
        made = {
            'id': self._next_comment,
            'status': body['state'],
            'creator': creator,
            'created_at': self._updated(),
        } | body
        self.statuses.setdefault(sha, []).append(made)
        return made

    def _permission(self, key: str) -> str:
        return self.permissions.get(urllib.parse.unquote(key.removesuffix('/permission')), 'read')

    def _delete_comment(self, comment_id: int) -> None:
        for listed in self.comments.values():
            listed[:] = [c for c in listed if c['id'] != comment_id]

    def _delete(self, number: int) -> None:
        if self.deny_delete:  # gitea answers a non-admin token 403
            refused = Attempt(1, 403, 'token does not have at least one of required scope(s)', Diagnosis.FORGE_REFUSED)
            raise ForgeCallFailed(Report(('DELETE', 'issue'), (refused,), 1))
        del self.issues_by_number[number]

    def _edit_issue(self, number: int, body: dict[str, Any]) -> dict[str, Any]:
        self.issues_by_number[number] |= body | {'updated_at': self._updated()}
        return self.issues_by_number[number]

    def _label(self, body: dict[str, Any]) -> dict[str, Any]:
        made = {'id': len(self.labels) + 1, 'name': body['name'], 'color': body.get('color', '')}
        self.labels.append(made)
        return made

    def _issue_labels(self, key: str) -> list[dict[str, Any]]:
        held = self.issue_labels.get(int(key.partition('/')[0]), [])
        return [one for one in self.labels if one['id'] in held]

    def _add_labels(self, key: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        number = int(key.partition('/')[0])
        held = self.issue_labels.setdefault(number, [])
        for given in body['labels']:  # gitea sends ids, GitHub names
            label = next((one['id'] for one in self.labels if one['name'] == given), given)
            if label not in held:
                held.append(label)
                self.labeled.append((number, next(one['name'] for one in self.labels if one['id'] == label)))
        return self._issue_labels(key)

    def _remove_label(self, key: str) -> None:
        number, _, label = key.partition('/')
        given = urllib.parse.unquote(label.strip('/'))
        ident = next((one['id'] for one in self.labels if one['name'] == given), None)
        self.issue_labels[int(number)].remove(ident if ident is not None else int(given))

    def call(self, method: str, path: str, body: object = None, durable: object = None) -> object:
        """Answer from the in-memory state, as gitea would; a create needs no read-back here."""
        del durable
        self.answered = self.now_http
        self.asked.append(f'{method} {path}')
        route, _, raw_query = path.partition('?')
        query = dict(urllib.parse.parse_qsl(raw_query))
        sent: dict[str, Any] = body if isinstance(body, dict) else {}
        kind, key = self._shape(route)
        number = int(key) if key.isdigit() else 0
        opened = sum(i['state'] == 'open' for i in self.issues_by_number.values())
        handlers = {
            ('GET', 'user'): lambda: {'login': self.login},
            ('GET', 'permission'): lambda: {'permission': self._permission(key)},
            ('GET', 'runs'): lambda: self._runs(query),
            ('GET', 'contents'): lambda: self._contents(key, query['ref']),
            ('GET', 'run'): lambda: next(r for r in self.runs if r['id'] == number),
            ('GET', 'workflow'): lambda: {'path': f'.github/workflows/{key}', 'state': self._workflow(key)},
            ('POST', 'workflow'): lambda: self._dispatch(key.removesuffix('/dispatches'), sent),
            ('GET', 'repo'): lambda: {
                'open_issues_count': opened,
                'open_pr_counter': 0,
                'has_pull_requests': True,
                'private': self.private,
                'default_branch': self.default_branch,
            },
            ('GET', 'issues'): lambda: self._listed(query),
            ('POST', 'issues'): lambda: self.issues_by_number[self.add_issue(sent['title'], sent['body'])],
            ('GET', 'issue'): lambda: self._viewed(number),
            ('PATCH', 'issue'): lambda: self._edit_issue(number, sent),
            ('GET', 'comments'): lambda: self._page(self.comments[number], query),
            ('POST', 'comments'): lambda: self._comment(number, sent),
            ('PATCH', 'comment'): lambda: self._edit_comment(number, sent),
            ('GET', 'comment'): lambda: (
                self._page([c for cs in self.comments.values() for c in cs], query)
                if not key
                else next(c for cs in self.comments.values() for c in cs if c['id'] == number)
            ),
            ('DELETE', 'issue'): lambda: self._delete(number),
            ('DELETE', 'comment'): lambda: self._delete_comment(number),
            ('GET', 'pulls'): lambda: self._pulls_listed(query),
            ('POST', 'pulls'): lambda: self._create_pull(sent),
            ('GET', 'pull'): lambda: self.pulls[number] | {'labels': self._issue_labels(str(number))},
            ('GET', 'check_runs'): lambda: {'check_runs': []},
            ('GET', 'reviews'): lambda: self._page(self.reviews.get(number, []), query),
            ('GET', 'files'): lambda: self._page([{'filename': f} for f in self.files.get(number, [])], query),
            ('GET', 'commit_pull'): lambda: self._pull_of(key),
            ('GET', 'commit_pulls'): lambda: self._pulls_of(key),
            ('GET', 'pull_pair'): lambda: self._pull_pair(key),
            ('PATCH', 'pull'): lambda: self._edit_pull(number, sent),
            ('POST', 'merge'): lambda: self._merge(number, sent),
            ('PUT', 'merge'): lambda: self._merge_github(number, sent),
            ('DELETE', 'ref'): lambda: self.deleted_refs.append(key),
            ('GET', 'branch'): lambda: self._branch(urllib.parse.unquote(key)),
            ('DELETE', 'branch'): lambda: self._delete_branch(urllib.parse.unquote(key)),
            ('GET', 'statuses'): lambda: self.statuses.get(key, []),
            ('POST', 'statuses'): lambda: self._post_status(key, sent),
            ('GET', 'labels'): lambda: list(self.labels),
            ('POST', 'labels'): lambda: self._label(sent),
            ('GET', 'issue_labels'): lambda: self._issue_labels(key),
            ('POST', 'issue_labels'): lambda: self._add_labels(key, sent),
            ('DELETE', 'issue_label'): lambda: self._remove_label(key),
        }
        return handlers[method, kind]()


def called_due(forge: Client, head: str) -> None:
    """The merge decision's DUE on *head* (``reviewturn.review_turn``): what a review reads before it runs.

    REVIEW IS THE LAST GATE: a test of the review ROUND starts here, as the forge's decision would leave the head.
    """
    status_post(forge, head, context=REVIEW_CONTEXT, state='pending', description=DUE)

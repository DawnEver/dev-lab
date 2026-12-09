"""LABELS BY NAME on both forges -- found, created, and put on an issue.

Gitea takes label IDS on an issue and silently drops a name it does not know (live: an issue created with
an unknown label returned 201 and never queued), so a name is resolved to its id first and a missing one
is refused by name (:class:`LabelMissing`) unless the caller creates it (:func:`ensure_labels`). GitHub
takes names; the same resolution still proves the label exists.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev._forgebackends import GITHUB

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = [
    'LABEL_COLOR', 'LabelMissing', 'NotOneIssue', 'add_label', 'ensure_labels', 'label_ids', 'labeled_issues',
    'one_labeled_issue', 'relabel', 'remove_label',
]  # fmt: skip

#: The color a label this module creates gets (neutral grey).
LABEL_COLOR: Final = 'cccccc'
#: Labels read per page.
_PAGE: Final = 50


class LabelMissing(LookupError):
    """A label the repository does not have; the message names it."""


class NotOneIssue(LookupError):
    """A role label carried by no open issue, or by two; the message names the label and every carrier."""


def _listed(client: Client) -> dict[str, Any]:
    found: dict[str, Any] = {}
    page = 1
    while True:
        query = f'{client.backend.page_param}={_PAGE}&page={page}'
        batch = client.call('GET', f'{client.repo}/labels?{query}') or []
        found |= {str(raw['name']): raw['id'] for raw in batch}
        if len(batch) < _PAGE:
            return found
        page += 1


def label_ids(client: Client, names: Iterable[str]) -> dict[str, Any]:
    """``name -> id`` of every label in *names*.

    Raises:
        LabelMissing: one is not a label of the repository; the message names every missing one.

    """
    wanted = list(names)
    found = _listed(client)
    missing = [name for name in wanted if name not in found]
    if missing:
        msg = f'{client.repo} has no label {", ".join(missing)}: create it (forge request does) before using it'
        raise LabelMissing(msg)
    return {name: found[name] for name in wanted}


def ensure_labels(client: Client, names: Iterable[str]) -> dict[str, Any]:
    """``name -> id`` of every label in *names*, each one missing created first; a list of what was created."""
    wanted = list(names)
    found = _listed(client)
    for name in wanted:
        if name not in found:
            made = client.call('POST', f'{client.repo}/labels', {'name': name, 'color': LABEL_COLOR})
            found[name] = made['id']
    return {name: found[name] for name in wanted}


def add_label(client: Client, number: int, name: str) -> None:
    """Put label *name* on issue *number*, PROVEN by the forge's answer (the issue's labels after the write).

    Raises:
        LabelMissing: the repository lacks the label, or the forge answered without it on the issue -- Gitea's
            silent drop (v1 #2: ``create --label`` and ``label --add`` printed the issue and it carried none).

    """
    (ident,) = label_ids(client, [name]).values()
    answered = client.call(
        'POST', f'{client.repo}/issues/{number}/labels', {'labels': [name if client.backend is GITHUB else ident]}
    )
    rows = cast('list[object]', answered) if isinstance(answered, list) else []
    labels = [cast('dict[str, object]', one) for one in rows if isinstance(one, dict)]
    held = {label.get('id'): str(label.get('name')) for label in labels}
    if ident not in held:  # the label's repository id, which the write never sent to GitHub: not an echo
        msg = (
            f'{client.repo} #{number}: the forge answered the label write without {name!r} on the issue '
            f'(it holds {sorted(held.values())}); read it back with `forge issue view {number} --json`'
        )
        raise LabelMissing(msg)


def remove_label(client: Client, number: int, name: str) -> None:
    """Take label *name* off issue *number*; a label the repository lacks raises :class:`LabelMissing`."""
    (ident,) = label_ids(client, [name]).values()
    client.call('DELETE', f'{client.repo}/issues/{number}/labels/{name if client.backend is GITHUB else ident}')


def relabel(client: Client, number: int, *, add: Iterable[str], remove: Iterable[str]) -> None:
    """``forge issue label N --add A... --remove B...``: each *add* put on, then each *remove* taken off.

    A missing *add* label is created first; nothing to do is refused before any call.
    """
    adding, removing = list(dict.fromkeys(add)), list(dict.fromkeys(remove))
    if not adding and not removing:
        msg = f'issue label {number}: name a label with --add or --remove'
        raise ValueError(msg)
    if adding:
        ensure_labels(client, adding)
        for name in adding:
            add_label(client, number, name)
    for name in removing:
        remove_label(client, number, name)


def labeled_issues(client: Client, label: str) -> tuple[int, ...]:
    """The number of every open issue of *client*'s repository labeled *label*, ascending."""
    return tuple(sorted(one.number for one in client.issue_list(state='open', limit=50, labels=(label,))))


def one_labeled_issue(numbers: Iterable[int], label: str, repo: str) -> int:
    """The ONE issue in *numbers* (the open carriers of role label *label* in *repo*).

    Raises:
        NotOneIssue: none carries it, or two do; the message names the label and each carrier.

    """
    found = sorted(numbers)
    if len(found) == 1:
        return found[0]
    held = ', '.join(f'#{n}' for n in found)
    said = f'{len(found)} open issues ({held})' if found else 'no open issue'
    msg = (
        f'{repo}: {said} carry the label `{label}`, which names ONE issue by its role.\n'
        f'Door: `forge issue label <N> --add {label}` on the one issue'
        + (f', `--remove {label}` from the others' if found else '')
    )
    raise NotOneIssue(msg)


__provenance__ = ('original',)

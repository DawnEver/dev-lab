"""A FULL RUN'S RED ROW IS A FIX, RAISED LOUDLY (D178, user ruling 2026-12-10).

A pull request runs Linux alone unless it touches a platform path (:mod:`dev_lab.dev.ostiers`), so the Windows and
macOS legs of most changes run only on the nightly schedule and the promotion dispatch. A red there is the only
place such a break shows -- and it was silent: dev-lab's macOS row read red every night from 12-01, unnoticed.

``python -m dev_lab.dev.nightlyred <sha> --matrix <json>`` (ci.yml's ``nightly-red`` job, after ``absent-parts``)
reads each row of the run's own matrix at *sha*. A row not standing ``success`` -- failed, errored, or still absent
-- is RED, and for each:

* ONE open ``kind:defect`` issue titled :func:`title` (:mod:`dev_lab.dev.issuekind`) -- a defect is a need, so it is
  an issue, not only a card event: opened the first night, commented on each night after, never a second one;
* an alarm (:data:`~dev_lab.dev.forgealarm.NIGHTLY`, :func:`~dev_lab.dev.forgealarm.sound`), keyed by the row: its
  structured line on stderr, and the machine's ``[alerts]`` channels where the runner has them.

A row green again has its open FIX commented and closed: the issue is derived from the rows, never left stale. The
command exits 1 on any red row, so the run itself reads red as well.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from lab_commons.log import emit

from dev_lab.dev.forgealarm import NIGHTLY, Alarm, sound
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.harness import actions_run
from dev_lab.dev.issuekind import create
from dev_lab.dev.platformparts import part_context

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['FIX_LABEL', 'main', 'raise_reds', 'title']

#: The kind a nightly red is (:data:`dev_lab.dev.issuekind.KINDS`): something wrong now.
_ISSUE_TYPE: Final = 'defect'
#: The label beside the kind every nightly FIX carries, so the open ones are listed without a title scan of all.
FIX_LABEL: Final = 'nightly-red'


def title(context: str) -> str:
    """The one FIX issue's title for row *context* (``tests/base@macos``)."""
    return f'FIX: nightly red {context}'


def raise_reds(client: Client, sha: str, matrix: Mapping[str, Any], *, url: str) -> list[str]:
    """Open or comment a FIX and sound an alarm per red row of *matrix* at *sha*; close each green row's FIX.

    Returns the red contexts, sorted. *url* names the run.
    """
    latest = {status.context: status for status in status_list(client, sha)}
    contexts = sorted({part_context(row['part']) for row in matrix['include']})
    open_fixes = {issue.title: issue for issue in client.issue_list(state='open', limit=1000, labels=[FIX_LABEL])}
    red: list[str] = []
    for context in contexts:
        status = latest.get(context)
        held = open_fixes.get(title(context))
        if status is not None and status.state == 'success':
            if held is not None:
                client.issue_comment(held.number, f'{context} is green again at {sha[:12]} ({url}); closing.')
                client.issue_close(held.number)
            continue
        red.append(context)
        said = f'{status.state} ({status.description})' if status is not None else 'never posted'
        body = f'{context} at {sha[:12]} is {said}. Run: {url}'
        if held is None:
            create(client, title(context), body, _ISSUE_TYPE, [FIX_LABEL])
        else:
            client.issue_comment(held.number, f'Still red: {body}')
        sound(Alarm(NIGHTLY, client.repo, title(context), body, about=context), root=Path.cwd())
    return red


def main(argv: Sequence[str] | None = None) -> int:
    """``<sha> --matrix <json>``: raise every red row of the run's matrix; exit 1 when any is red."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.nightlyred', description='raise red rows as FIXes')
    parser.add_argument('sha')
    parser.add_argument('--matrix', required=True, help="the run's parts matrix (the parts job's output)")
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='the checkout whose forge holds the rows')
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    red = raise_reds(client_for(args.root), args.sha, json.loads(args.matrix), url=actions_run().url)
    for context in red:
        emit(f'[nightlyred] RED {context}: opened or commented its FIX ({title(context)})', err=True)
    return 1 if red else 0


if __name__ == '__main__':
    raise SystemExit(main())


__provenance__ = ('original',)

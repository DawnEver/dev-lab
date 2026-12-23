"""TRUNK RED IS FILED AS WORK (user ruling integrator D178, item 1): each failing base test becomes its owner's row.

After every ``tests/base`` verdict on the integration tip, the serve tick (:func:`tick`, from
:func:`dev_lab.dev.forgeservesteps.prompt`) reads the red ids of that verdict's run record
(:func:`dev_lab.dev.forgerecordfailures.record_of`) and files each as a backlog row through the D173 filing channel
(:func:`dev_lab.dev.taskbacklog.add`, as :func:`dev_lab.dev.judgefindings.file_findings` does):

* ONE ROW PER RAISE SITE: a row is keyed by the failing test id and the ``path:line`` its reason names first
  (:func:`raise_site`); its title carries ``[trunk-red <key>]``, so filing is idempotent -- an open row with that key
  files nothing again, whatever tip it was filed from;
* THE OWNER is the open task whose ``TASK.md`` ``modules:`` covers the test (:func:`owner_of`, by
  :func:`dev_lab.dev.taskmodules.module_owner`): the test file itself, then the source file a ``tests/unit`` test
  mirrors (``tests/unit/<dir>/test_<name>.py`` -> ``src/<pkg>/<dir>/<name>.py``), then each path its reason names
  (an architecture test maps by the module it names); none covers it -> the integrator task;
* CLOSED WHEN GREEN: an open row whose test is no longer red at a later judged tip (a PASS, or a FAIL not naming
  it) is marked done (:func:`dev_lab.dev.taskbacklog.done`).

Never raising: a ledger, forge or record that cannot be read is said, and the next tick files what this one could
not.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.hpc.needsets import BASE
from lab_commons.hpc.records import cells_of
from lab_commons.outcomes import Conclusion

from dev_lab.dev import taskbacklog, taskledger
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev.checkout import git_out
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgerecordfailures import record_of
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.hpcaccount.session import INTEGRATOR
from dev_lab.dev.partfacts import facts_of
from dev_lab.dev.taskmodules import module_owner, open_slugs

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['ESTIMATE', 'Red', 'file_reds', 'owner_of', 'raise_site', 'reds_at', 'tick']

#: A trunk-red row's estimate, in working days.
ESTIMATE: Final = '0.5d'
_TAG: Final = re.compile(r'^\[trunk-red (?P<key>[0-9a-f]{12})\] (?P<test>\S+)')
_SITE: Final = re.compile(r'(?P<path>[\w.-]+(?:/[\w.-]+)*\.(?:py|rs|toml|md)):(?P<line>\d+)')
_PATH: Final = re.compile(r'(?<![\w/.-])(?:src|rust|data|tests)/[\w./-]+')
_SHOWN: Final = 120


@dataclass(frozen=True)
class Red:
    """One red id of a base verdict and its reason."""

    test: str
    why: str = ''

    @property
    def site(self) -> str:
        """Where it raised (:func:`raise_site`)."""
        return raise_site(self.why)

    @property
    def key(self) -> str:
        """The row's stable key: the test id and its raise site."""
        return hashlib.sha256(f'{self.test} @ {self.site}'.encode()).hexdigest()[:12]

    def title(self) -> str:
        """The backlog row's title, its key first."""
        first = ' '.join(self.why.split())[:_SHOWN]
        return f'[trunk-red {self.key}] {self.test} raised at {self.site}' + (f': {first}' if first else '')


def raise_site(why: str) -> str:
    """The first ``path:line`` *why* names (a backslash read as a slash), else ``unknown``."""
    found = _SITE.search(why.replace('\\', '/'))
    return f'{found["path"]}:{found["line"]}' if found else 'unknown'


def _mirrored(root: Path, test_path: str) -> list[str]:
    """The source files a ``tests/unit/<dir>/test_<name>.py`` mirrors: ``src/<pkg>/<dir>/<name>.py`` per package."""
    rest = test_path.removeprefix('tests/unit/')
    if rest == test_path:
        return []
    folder, _, name = rest.rpartition('/')
    stem = name.removeprefix('test_')
    src = root / 'src'
    packages = sorted(p.name for p in src.iterdir() if p.is_dir()) if src.is_dir() else []
    return [f'src/{pkg}/{folder}/{stem}'.replace('//', '/') for pkg in packages]


def owner_of(ledger: Path, root: Path, red: Red) -> str:
    """The open task carrying *red*'s test (module docstring), else the integrator task."""
    test_path = red.test.split('::')[0].replace('\\', '/')
    named = [m.rstrip('.,:;)') for m in _PATH.findall(red.why.replace('\\', '/'))]
    for path in (test_path, *_mirrored(root, test_path), *named):
        if (owner := module_owner(ledger, path)) is not None:
            return owner.task
    return INTEGRATOR


def _open_rows(ledger: Path) -> dict[str, tuple[str, str, str]]:
    """Every open trunk-red row of the ledger: key -> (task, item id, test id)."""
    rows: dict[str, tuple[str, str, str]] = {}
    for slug in open_slugs(ledger):
        for item in taskbacklog.items(ledger, slug):
            if item.state == 'open' and (m := _TAG.match(item.title)):
                rows[m['key']] = (slug, item.id, m['test'])
    return rows


def file_reds(
    ledger: Path,
    root: Path,
    sha: str,
    reds: Sequence[Red],
    *,
    add: Callable[..., taskbacklog.Item] | None = None,
    done: Callable[..., taskbacklog.Item] | None = None,
) -> list[str]:
    """File each red of the tip *sha* once, close each open row whose test is green there; the lines said."""
    add = add or taskbacklog.add
    done = done or taskbacklog.done
    rows = _open_rows(ledger)
    said: list[str] = []
    for red in reds:
        if red.key in rows:
            continue
        slug = owner_of(ledger, root, red)
        item = add(ledger, slug, red.title(), source=f'trunk@{sha[:12]}', estimate=ESTIMATE)
        rows[red.key] = (slug, item.id, red.test)
        said.append(f'trunk red {red.test} at {red.site} filed as {slug} {item.id}')
    still = {red.test for red in reds}
    for slug, item_id, test in rows.values():
        if test not in still:
            done(ledger, slug, item_id)
            said.append(f'trunk red {test} is green at {sha[:12]}: {slug} {item_id} done')
    return said


def reds_at(client: Client, sha: str) -> list[Red] | None:
    """The red ids of *sha*'s ``tests/base`` verdict: ``[]`` on a PASS, ``None`` while it stands unjudged."""
    parts = [p for p in facts_of(status_list(client, sha)).values() if p.platform == BASE]
    if not parts:
        return None
    if all(p.result is Conclusion.PASS for p in parts):
        return []
    if not any(p.result is Conclusion.FAIL for p in parts):
        return None
    found = record_of(client, sha, BASE)
    if found is None:
        return None
    cells = cells_of(json.loads(gzip.decompress(client.download(found.url))))
    return [Red(node, cell.why or '') for node, cell in sorted(cells.items()) if cell.red]


def tick(root: Path, client: Client, integration: str) -> list[str]:
    """File the integration tip's base reds (module docstring); the lines said, never raised."""
    try:
        sha = (git_out(root, 'rev-parse', f'refs/remotes/origin/{integration}') or '').strip()
        reds = reds_at(client, sha) if sha else None
        if reds is None:
            return []
        return file_reds(taskledger.ledger(), root, sha, reds)
    except (taskledger.LedgerUnresolvedError, TaskRefused, ForgeCallFailed, OSError, LookupError, ValueError) as why:
        return [f'the trunk red could not be filed ({why}); the next tick files it']


# ORIGINAL: user ruling integrator D178 (1): a red trunk is filed to the task owning each failing test
__provenance__ = ('original',)

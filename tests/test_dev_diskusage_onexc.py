"""The removal's ``onexc`` retries only a removal; a refused path never aborts a retention sweep.

Regression (2026-12-22): under Python 3.14 ``shutil.rmtree``'s fd walk calls ``onexc`` with ``func=os.open``;
``writable`` called ``func(path)`` -> ``TypeError: open() missing required argument 'flags'``, and the first such
path aborted the whole cluster retention sweep, deleting nothing.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from dev_lab.dev import diskusage, retention
from dev_lab.dev._retention_paths import Doomed


def test_a_failed_directory_open_is_never_retried_with_the_path_alone(tmp_path: Path) -> None:
    """The 3.14 shape: ``os.open`` failed on a file -- the error comes back as it was, not a TypeError."""
    target = tmp_path / 'plain'
    target.write_text('x', encoding='utf-8')
    refused = OSError('planted open failure')
    with pytest.raises(OSError, match='planted open failure'):
        diskusage.writable(os.open, str(target), refused)


def test_a_read_only_file_is_made_writable_and_unlinked(tmp_path: Path) -> None:
    """Control: the Windows read-only git object is still removed by the unlink retry."""
    target = tmp_path / 'object'
    target.write_text('x', encoding='utf-8')
    target.chmod(stat.S_IREAD)
    diskusage.writable(os.unlink, str(target), PermissionError('read-only'))
    assert not target.exists()


@pytest.mark.skipif(sys.platform == 'win32', reason='an owner-unreadable directory is a POSIX mode')
def test_an_owner_unreadable_directory_is_removed_whole(tmp_path: Path) -> None:
    """The cluster case: a directory the walk cannot open goes, with what it holds."""
    tree = tmp_path / 'tree'
    locked = tree / 'locked'
    locked.mkdir(parents=True)
    (locked / 'inside').write_text('x', encoding='utf-8')
    locked.chmod(stat.S_IWUSR | stat.S_IXUSR)  # not readable: the walk cannot list it
    diskusage.remove_tree(tree)
    assert not tree.exists()


def test_one_refused_path_is_reported_and_the_sweep_goes_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A path whose removal raises is kept and said; the next path is still removed."""
    bad, good = tmp_path / 'bad', tmp_path / 'good'
    for path in (bad, good):
        path.mkdir()
        (path / 'f').write_text('x', encoding='utf-8')
    real = retention.remove

    def planted(doomed: Doomed) -> None:
        if doomed.path == bad:
            msg = 'planted refusal'
            raise PermissionError(msg)
        real(doomed)

    monkeypatch.setattr(retention, 'remove', planted)
    said: list[str] = []
    kept = retention._guarded_remove(Doomed(bad, 'rule'), dry_run=False, say=said.append)
    freed = retention._guarded_remove(Doomed(good, 'rule'), dry_run=False, say=said.append)
    assert kept is None
    assert 'planted refusal' in json.loads(said[0])['kept']
    assert freed is not None
    assert not good.exists()
    assert bad.exists()

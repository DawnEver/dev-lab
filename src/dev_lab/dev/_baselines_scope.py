"""Which tracked test data H2 refuses: the object store is PRIVATE, so only a private repo is sent there.

User ruling 2026-11-30: a public repo never depends on the family's private object store. Its tracked synthetic
fixtures (render goldens, sample report formats, anonymised dumps) stay in git -- but each is scanned for a
private marker (:mod:`dev_lab.dev.privatemarkers`), since a public fixture naming a private host is still wrong.

Visibility has one source, the forge's ``private`` flag (:func:`~dev_lab.dev.privatemarkers.repo_is_private`).
Only a READ ``public`` lifts H2; a private repo, or one whose visibility cannot be read, keeps it -- and an
unread one says why in each refusal.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path

from dev_lab.dev.privatemarkers import MARKERS_FILE, load_markers, public_names, repo_is_private, scan_text

__all__ = ['data_refusals']


def data_refusals(
    root: Path,
    found: Iterable[str],
    door: str,
    *,
    say: Callable[[str], None],
    visibility: Callable[[Path], tuple[bool, str]] = repo_is_private,
    markers: tuple[re.Pattern[str], ...] | None = None,
) -> list[str]:
    """The refusals for *root*'s tracked test data *found*: H2 in a private repo, private markers in a public one.

    A public repo's skip is told through *say*, in one line.
    """
    paths = list(found)
    if not paths:
        return []
    private, why = visibility(root)
    if private or why:
        unread = f' (visibility unread: {why}; H2 applies)' if why else ''
        return [
            f'{path}: a tracked data file under tests/ -- move it to the object store with {door} put '
            f'and delete it{unread}'
            for path in paths
        ]
    say(
        f'baselines: {root.name} is public -- its {len(paths)} tracked test fixtures stay in git (H2 binds private '
        'repos only); each is scanned for private markers instead'
    )
    patterns = load_markers(MARKERS_FILE) if markers is None else markers
    public = public_names(root)
    refusals: list[str] = []
    for path in paths:
        data = (root / path).read_bytes()
        if b'\0' in data:
            continue
        text = data.decode('utf-8', errors='replace')
        refusals += [
            f'{path}:{n}: a public fixture names a private value ({kind}: {match!r}) -- replace it with a placeholder'
            for n, kind, match in scan_text(text, patterns, path=path, public=public)
        ]
    return refusals

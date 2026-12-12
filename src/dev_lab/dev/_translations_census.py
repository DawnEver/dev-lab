"""THE FINAL GOAL's reading for :mod:`dev_lab.dev.translations`: the distance of a corpus to all-ASCII.

Re-exported by :mod:`dev_lab.dev.translations`; it scans under the same exemptions and languages as the CJK scan.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dev_lab.dev._translations_scripts import (
    EXEMPT_PREFIXES,
    NO_TRANSLATIONS,
    Translations,
    _named,
    exempted,
    file_language,
    is_cjk,
    native_ranges,
)
from dev_lab.dev.memoryentry import memory_history

# -- THE FINAL GOAL: no non-ASCII at all, measured as a DISTANCE rather than refused one site at a time.
#
# THE CJK RULE ABOVE IS THE RULE AS RULED ON 2026-09-16; THE USER'S FINAL GOAL (2026-09-23) IS WIDER:
# no non-ASCII character in any tracked file, under the SAME exemptions and the same translation
# mechanism. The population is far too large for one commit, so this half publishes a READING -- how
# far a corpus is from that goal, by file and by character class -- and a consumer asserts on it so
# the distance is shown as a real test failure until it reaches zero.

#: Unicode general categories, spelled for a reader. A character class is its category's name, so a
#: report groups an em dash with the other dashes and a multiplication sign with the math symbols.
_CATEGORY_NAMES: Final[dict[str, str]] = {
    'Lu': 'letter (upper)',
    'Ll': 'letter (lower)',
    'Lt': 'letter (title)',
    'Lm': 'letter (modifier)',
    'Lo': 'letter (other)',
    'Mn': 'mark',
    'Mc': 'mark',
    'Me': 'mark',
    'And': 'digit',
    'Nl': 'number',
    'No': 'number (other)',
    'Pc': 'punctuation (connector)',
    'Pd': 'dash',
    'Ps': 'bracket',
    'Pe': 'bracket',
    'Pi': 'quote',
    'Pf': 'quote',
    'Po': 'punctuation (other)',
    'Sm': 'math symbol',
    'Sc': 'currency symbol',
    'Sk': 'modifier symbol',
    'So': 'symbol (other)',
    'Zs': 'space',
    'Zl': 'line separator',
    'Zp': 'paragraph separator',
    'Cc': 'control',
    'Cf': 'format',
    'Co': 'private use',
    'Cn': 'unassigned',
}


def char_class(char: str) -> str:
    """The class a non-ASCII *char* is reported under: ``CJK`` for :data:`CJK_RANGES`, else its category."""
    if is_cjk(char):
        return 'CJK'
    return _CATEGORY_NAMES.get(unicodedata.category(char), unicodedata.category(char))


@dataclass(frozen=True, slots=True)
class NonAsciiScan:
    """Every non-ASCII character in a corpus, counted per FILE and per CLASS. Names, not just totals."""

    by_file: dict[str, Counter[str]]
    files_read: int

    @property
    def total(self) -> int:
        """How many non-ASCII characters remain across the corpus -- the headline distance."""
        return sum(sum(counts.values()) for counts in self.by_file.values())


def scan_non_ascii(
    paths: Iterable[Path | str],
    *,
    exempt_prefixes: Collection[str] = EXEMPT_PREFIXES,
    root: Path | None = None,
    translations: Translations = NO_TRANSLATIONS,
    corpus: Collection[str] | None = None,
) -> NonAsciiScan:
    """Every non-ASCII character in *paths*, under exactly the exemptions and languages :func:`scan_files` uses.

    Undecodable files are skipped exactly as there; a translation beside its source is judged in its
    language exactly as there -- its own script is not counted, every other non-ASCII character is --
    so the two readings can never disagree about which files are in scope.
    """
    base = Path(root).resolve() if root is not None else None
    named_paths = [(Path(item), _named(Path(item), base)) for item in paths]
    names = frozenset(named for _, named in named_paths) if corpus is None else frozenset(corpus)
    by_file: dict[str, Counter[str]] = {}
    read = 0
    for path, named in named_paths:
        if not path.is_file() or exempted(named, exempt_prefixes) or memory_history(named):
            continue  # a submodule's tracked path is a directory: not a regular file, never read
        try:
            text = path.read_bytes().decode('utf-8')
        except UnicodeDecodeError:
            continue
        read += 1
        native = native_ranges(file_language(named, names, translations))
        counts = Counter(char_class(char) for char in text if not char.isascii() and not is_cjk(char, native))
        if counts:
            by_file[named] = counts
    return NonAsciiScan(by_file=by_file, files_read=read)


def non_ascii_distance(scan: NonAsciiScan, *, top: int = 15) -> str:
    """The distance to an all-ASCII corpus, as a report a failing test can print verbatim.

    Totals first (characters, files), then the per-class breakdown across the corpus, then the *top*
    offending files with their own per-class counts -- the order a reader needs to price the work.
    """
    classes: Counter[str] = Counter()
    for counts in scan.by_file.values():
        classes.update(counts)
    ranked = sorted(scan.by_file.items(), key=lambda item: (-sum(item[1].values()), item[0]))
    lines = [
        f'{scan.total} non-ASCII character(s) remain in {len(scan.by_file)} of {scan.files_read} file(s) read.',
        'by character class: ' + ', '.join(f'{name} {count}' for name, count in classes.most_common()),
        f'top {min(top, len(ranked))} file(s):',
    ]
    lines.extend(
        f'  {sum(counts.values()):>6}  {name}  (' + ', '.join(f'{cls} {n}' for cls, n in counts.most_common()) + ')'
        for name, counts in ranked[:top]
    )
    return '\n'.join(lines)

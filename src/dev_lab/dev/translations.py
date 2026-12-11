"""The family's ONE script guard (SCRIPT-MATCHES-LANGUAGE) -- the scan, the exemptions, the floor.

THE USER DIRECTIVE, 2026-09-16, translated rather than quoted: across every repo in this family,
no content that git tracks may contain CJK (Chinese/Japanese/Korean) characters -- only English
letters, digits and symbols. Exempt: ``attic/`` and ``archived/`` (the last at the repo root only,
since 2026-09-23). A TRANSLATION is not exempt but judged by its own language: English is the source of
every fact and each further language is a twin over it, declared once per repo in
``[tool.dev_lab.translations] languages`` (:class:`Translations`, :func:`declared_translations`). A twin
``<stem>.<tag>.<ext>`` beside its English ``<stem>.<ext>`` (:data:`TRANSLATION_EXTENSIONS`), or
``<root>/<tag>/<rel>`` beside ``<root>/<rel>`` under a declared root, may carry its language's script
(:data:`LANGUAGE_SCRIPTS` -> :data:`SCRIPT_RANGES`) and no other script; adding a language is a
declaration, never a tool change. ``.claude/memory/`` is NOT
exempt (D26, user, 2026-11-17): it is English only, as is the global task ledger. D26 STANDS, and the
user ruling 2026-12-06 (option A) records beside it: a dated memory entry before the cutoff
(:data:`dev_lab.dev.memoryentry.MEMORY_CUTOFF`, :func:`~dev_lab.dev.memoryentry.memory_history`) is
immutable history, exempt from this guard as from the typos check; a new entry stays English only, a
user's words translated and marked ``(user, translated)``. It is not kept
here in the source language on purpose: this module is itself tracked, and a literal quotation would
be the one violation its own guard could never let through.

THE RULE AS RULED IS CJK, NOT NON-ASCII. Measured 2026-09-16, over ``consumer-a``: refusing
CJK touches 287 tracked files; refusing every non-ASCII character touches 732, because this family
writes em dashes, ``~=``, a multiplication sign and other ordinary symbols constantly in its prose. The
user's own wording names the CJK script family, not the ASCII table, so :data:`CJK_RANGES` matches
exactly the blocks below and nothing wider -- an em dash stays legal everywhere.

THE RANGES, and each is a real CJK block rather than a guess:

* ``U+1100-11FF`` -- Hangul Jamo (user ruling 2026-11-13: Korean hangul is CJK under this rule).
* ``U+3000-303F`` -- CJK Symbols and Punctuation (the ideographic space, full-width brackets).
* ``U+3040-30FF`` -- Hiragana and Katakana, adjacent blocks matched as one span (user ruling
  2026-11-13: Japanese kana is CJK under this rule).
* ``U+3130-318F`` -- Hangul Compatibility Jamo.
* ``U+31F0-31FF`` -- Katakana Phonetic Extensions.
* ``U+3400-4DBF`` -- CJK Unified Ideographs Extension A.
* ``U+4E00-9FFF`` -- CJK Unified Ideographs, the block that carries ordinary Chinese/Japanese text.
* ``U+A960-A97F`` -- Hangul Jamo Extended-A.
* ``U+AC00-D7AF`` -- Hangul Syllables, the block that carries ordinary Korean text.
* ``U+D7B0-D7FF`` -- Hangul Jamo Extended-B.
* ``U+F900-FAFF`` -- CJK Compatibility Ideographs.
* ``U+FF00-FFEF`` -- Halfwidth and Fullwidth Forms, which is where a full-width Latin letter or a
  full-width punctuation mark used inside CJK prose lives, and which plain "is this Han" tests miss. Half-width
  katakana (``U+FF66-FF9F``) and half-width hangul (``U+FFA0-FFDC``) already live inside it.

THIS CANNOT BE A FLAT ASSERTION ON DAY ONE, and the ratchet shape is not a stylistic choice: measured
population at authoring time was 287 files / 22162 characters in consumer-a alone, and a single
commit cannot clear that. So this module supplies the SCAN, the EXEMPTION LIST and the FLOOR; each
adopting repo supplies its own DECLARATION -- a named set of files still carrying CJK, exactly the
shape ``tests/test_arch_suppressions_are_a_named_set.py`` already uses for a suppression ratchet.
:func:`ratchet` is the two-sided check: a file with CJK and no declaration REFUSES; a declared file
that has been cleaned REFUSES too, so the declaration can only shrink and never rot into a permanent
waiver nobody re-reads.

TRACKED, NOT PRESENT. The corpus is ``git ls-files`` (:func:`dev_lab.dev.rules.tracked_files`,
reused rather than re-implemented): an untracked scratch file is not the subject the directive names,
and a mechanism keyed on the working tree would refuse content nobody will ever push.

BINARY FILES ARE SKIPPED, NAMED. A file is read as bytes and decoded as UTF-8; a
:class:`UnicodeDecodeError` means it is not text this guard can read at all (a compiled artifact, an
image checked in by accident) and it is recorded in :attr:`Scan.undecodable` rather than silently
treated as clean -- "not decodable" and "decodable and free of CJK" are different facts and the
first one is not evidence of the second.

FLOORS BEFORE ANY VERDICT. :func:`assert_floor` refuses a scan that read fewer files than the caller
declares as a floor, for the reason every scan-style guard in this family gives: a clean tree and an
unread one produce the same empty result, and only a floor tells them apart.

THERE IS NO CONTENT-BASED EXEMPTION, ONLY THE PATH PREFIXES AND THE TRANSLATION NAME ABOVE, and this was a real design
question rather than an oversight: ``consumer-b`` has a test that PASSES a CJK literal on purpose, to
assert a naming guard rejects non-ASCII input (``naming.assert_ascii(...)``, called with the CJK
character itself). Translating that literal would test a different string and stop testing the
rejection; waiving the file would open a permanent CJK island. Asked directly, the user's answer was
to translate -- which for THIS shape means a backslash-u ESCAPE SEQUENCE rather than English prose:
the source text becomes pure ASCII while the runtime value stays byte-identical, so the test goes on
testing exactly what it tested. THIS GUARD NEEDS NO SPECIAL CASE FOR IT, and that is the point of the
remedy rather than a coincidence: a backslash-u escape in source is eight plain ASCII characters --
a backslash, a ``u`` and six hex digits -- this module scans the FILE TEXT as it is
written, never a decoded runtime string, so an escaped literal contains no character in
:data:`CJK_RANGES` and passes on its own. A scanner that decoded escape sequences before matching
would refuse the very remedy it recommends, which is why :func:`find_cjk` operates on ``text`` taken
verbatim from ``read_bytes().decode('utf-8')`` and never through anything that interprets a backslash.

THE REFUSAL NAMES THE REMEDY AND THE FILE:LINE, and it is itself CJK-free by construction: it is an
f-string built from the offending path, line and code point, never from a repeated CJK literal.
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final, NamedTuple

from dev_lab.dev.family import NAMESPACE, declared_table
from dev_lab.dev.memoryentry import memory_history

__all__ = [
    'CJK_RANGES',
    'EXEMPT_PREFIXES',
    'LANGUAGE_SCRIPTS',
    'SCRIPT_RANGES',
    'TABLE',
    'TRANSLATION_EXTENSIONS',
    'NonAsciiScan',
    'Occurrence',
    'Scan',
    'Translations',
    'Twin',
    'UnknownLanguage',
    'VacuousScan',
    'assert_floor',
    'char_class',
    'declared_translations',
    'exempted',
    'file_language',
    'find_cjk',
    'forbidden_ranges',
    'is_cjk',
    'language_scripts',
    'native_ranges',
    'non_ascii_distance',
    'orphaned_translations',
    'ratchet',
    'remedy',
    'scan_files',
    'scan_non_ascii',
    'script_of',
    'translation_twin',
]

#: Where CJK is permitted without a declaration. DATA, not a literal scattered through the scan, so
#: an adopting repo can read what it inherited rather than re-deriving it from behavior.
#:
#: TWO SHAPES, AND THE LEADING ``/`` IS WHAT TELLS THEM APART. A bare prefix matches as a path
#: SEGMENT ANYWHERE in the path; a prefix spelled with a leading ``/`` is ANCHORED AT THE REPO ROOT
#: and matches nowhere else. See :func:`exempted` for the match itself.
#:
#: ``attic/`` MATCHES AT ANY DEPTH, and this is measured rather than a stylistic choice: consumer-a's
#: ``attic/`` holds one subtree per migrated repo, and its trees are SCOPED per module, where a
#: root-prefix-only match once reported 47,521 phantom CJK characters under ``src/consumer_a/**``.
#:
#: ``.claude/memory/`` IS NOT HERE (D26, user, 2026-11-17). It was exempt
#: until then; now it is English only, and a user's words quoted in them are translated and marked
#: ``(user, translated)``. Dated memory before the cutoff is history and is skipped by the scans, not by
#: a prefix here (user ruling 2026-12-06, option A; :func:`dev_lab.dev.memoryentry.memory_history`).
#: A repo migrates its remaining files through its declared named set
#: (``[tool.dev_lab.translations] declared``, :func:`declared_translations`), which may only shrink.
#:
#: ``archived/`` IS ROOT-ONLY (user directive, 2026-09-23). It names ONE repo-root directory in every
#: family repo that has it, and a segment match made ``x/archived/f.py`` exempt too -- a directory of
#: that name created anywhere in a source tree would have opened a CJK island nobody declared.
EXEMPT_PREFIXES: Final[tuple[str, ...]] = ('attic/', '/archived/')

#: THE TRANSLATION MECHANISM (``TRANSLATION-HAS-ITS-SOURCE``, user directive 2026-09-23; locale data
#: added by D26, 2026-11-17; generalized to every declared language by the adopting-repo ruling that
#: language is not essential to any fact). A tracked ``<stem>.<tag>.<ext>`` for a declared language
#: ``<tag>`` and an ``<ext>`` here is a TRANSLATION while its English SOURCE ``<stem>.<ext>`` sits beside
#: it in the same corpus; an ORPHANED one is read as English and :func:`orphaned_translations` refuses
#: it by name.
TRANSLATION_EXTENSIONS: Final[tuple[str, ...]] = ('.md', '.toml', '.json')

#: Every script a translation may be written in, as code-point ranges -- LETTERS of the script (plus,
#: for Han, the CJK punctuation and full-width forms its prose uses), never a shared symbol block, so
#: an em dash or a degree sign is no script's and stays legal everywhere the English rule allows it.
#: A script missing here is added here, once, with its blocks.
SCRIPT_RANGES: Final[dict[str, tuple[tuple[int, int], ...]]] = {
    'Han': (
        (0x3000, 0x303F),
        (0x3400, 0x4DBF),
        (0x4E00, 0x9FFF),
        (0xF900, 0xFAFF),
        (0xFF00, 0xFF65),
        (0xFFE0, 0xFFEF),
    ),
    'Kana': ((0x3040, 0x30FF), (0x31F0, 0x31FF), (0xFF66, 0xFF9F)),
    'Hangul': (
        (0x1100, 0x11FF),
        (0x3130, 0x318F),
        (0xA960, 0xA97F),
        (0xAC00, 0xD7AF),
        (0xD7B0, 0xD7FF),
        (0xFFA0, 0xFFDC),
    ),
    'Cyrillic': ((0x0400, 0x052F), (0x1C80, 0x1C8F), (0x2DE0, 0x2DFF), (0xA640, 0xA69F)),
    'Greek': ((0x0370, 0x03FF), (0x1F00, 0x1FFF)),
    'Latin': ((0x00C0, 0x00D6), (0x00D8, 0x00F6), (0x00F8, 0x024F), (0x1E00, 0x1EFF)),
}

#: A language tag -> the scripts its translation may carry beside ASCII. Looked up by the full tag,
#: then by its primary subtag (``fr-CA`` -> ``fr``). A declared tag with no row here is REFUSED by
#: :class:`Translations` naming this table: a guessed script would let any text through.
LANGUAGE_SCRIPTS: Final[dict[str, tuple[str, ...]]] = {
    'zh': ('Han',),
    'zh-Hans': ('Han',),
    'zh-Hant': ('Han',),
    'ja': ('Han', 'Kana'),
    'ko': ('Hangul',),
    **dict.fromkeys(('ru', 'uk', 'be', 'bg', 'sr', 'mk', 'kk'), ('Cyrillic',)),
    'el': ('Greek',),
    **dict.fromkeys(
        (
            'fr', 'it', 'de', 'es', 'pt', 'nl', 'ca', 'ro', 'pl', 'cs', 'sk', 'sl', 'hr', 'hu',
            'sv', 'da', 'nb', 'nn', 'no', 'fi', 'et', 'lv', 'lt', 'is', 'ga', 'tr', 'vi', 'id', 'ms',
        ),
        ('Latin',),
    ),
}  # fmt: skip

_TAG: Final = re.compile(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*')


def _union(scripts: Iterable[str]) -> tuple[tuple[int, int], ...]:
    return tuple(sorted(span for script in scripts for span in SCRIPT_RANGES[script]))


#: The CJK blocks the directive refuses in English source -- Han, kana and hangul (kana and hangul
#: ruled 2026-11-13), DERIVED from :data:`SCRIPT_RANGES` so the two can never disagree.
CJK_RANGES: Final[tuple[tuple[int, int], ...]] = _union(('Han', 'Kana', 'Hangul'))


class UnknownLanguage(ValueError):
    """A declared language tag is malformed or has no row in :data:`LANGUAGE_SCRIPTS`."""


def language_scripts(tag: str) -> tuple[str, ...]:
    """The scripts a *tag* translation may carry; raises :class:`UnknownLanguage` naming the table to extend."""
    scripts = LANGUAGE_SCRIPTS.get(tag) or LANGUAGE_SCRIPTS.get(tag.split('-', maxsplit=1)[0])
    if not _TAG.fullmatch(tag) or scripts is None:
        msg = (
            f'declared language {tag!r} has no script mapping: add a row to dev_lab.dev.translations.LANGUAGE_SCRIPTS '
            f'(and its blocks to SCRIPT_RANGES if the script is new), or correct the tag in '
            f'[tool.dev_lab.translations] languages.'
        )
        raise UnknownLanguage(msg)
    return scripts


@dataclass(frozen=True, slots=True)
class Translations:
    """A repo's declared languages and translation roots -- validated when built, so a bad tag never scans.

    *languages* are BCP 47-style tags (``zh``, ``zh-Hant``, ``fr``); *roots* are repo-relative directories
    whose ``<root>/<tag>/<rel>`` renders ``<root>/<rel>``. The empty default declares no language, so
    every file is English source.
    """

    languages: tuple[str, ...] = ()
    roots: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a tag with no script mapping before any scan runs."""
        for tag in self.languages:
            language_scripts(tag)


class Twin(NamedTuple):
    """A translation's English *source* name and its *language* tag."""

    source: str
    language: str


#: The pyproject table a repo declares its languages, roots and migration set in.
TABLE: Final = 'translations'


def declared_translations(root: Path) -> tuple[Translations, tuple[str, ...]]:
    """``[tool.dev_lab.translations]`` in *root*'s ``pyproject.toml``: ``(Translations, declared)``.

    *declared* is the migration ledger -- files still carrying text outside their language's script, a set
    that may only shrink (:func:`ratchet`). No manifest or no table declares nothing. A malformed value,
    an unknown language, and the retired table this one replaced (``dev_lab/dev/retired.toml``) are each
    refused by name.
    """
    try:
        text = (root / 'pyproject.toml').read_text(encoding='utf-8')
    except OSError:
        return Translations(), ()
    data = tomllib.loads(text)
    if declared_table(data, 'cjk') is not None:
        msg = (
            f'[tool.{NAMESPACE}.cjk] is retired: move its keys to [tool.{NAMESPACE}.{TABLE}] -- '
            f'`declared` stays, its directory list becomes `roots`, and every translation '
            f'language is listed in `languages` (e.g. ["zh"]).'
        )
        raise UnknownLanguage(msg)
    table = declared_table(data, TABLE, {})
    values: dict[str, tuple[str, ...]] = {}
    for key in ('languages', 'roots', 'declared'):
        entries = table.get(key, [])
        if not isinstance(entries, list) or not all(isinstance(e, str) and e.strip('/') for e in entries):
            msg = f'[tool.{NAMESPACE}.{TABLE}] {key} must be a list of non-empty strings, not {entries!r}'
            raise UnknownLanguage(msg)
        values[key] = tuple(entries)
    return Translations(values['languages'], values['roots']), values['declared']


class VacuousScan(RuntimeError):
    """A scan reached fewer files than its floor, so finding nothing proves nothing."""


class Occurrence(NamedTuple):
    """One CJK character, at the place a reader will find it: ``(path, line, col, char)``.

    *path* is as the caller named it, or relative to *root* when :func:`scan_files` was given one --
    an absolute path is a fact about one box, and a reader elsewhere cannot check it. *line* and
    *col* are both 1-based, matching how an editor and a ``file:line`` citation both count.
    *language* is the tag of the translation the character was found in, or ``''`` for English source.
    """

    path: str
    line: int
    col: int
    char: str
    language: str = ''


@dataclass(frozen=True, slots=True)
class Scan:
    """What a scan found, together with what it could not read -- the three facts are one answer.

    *occurrences* is every character its file's language forbids (:func:`forbidden_ranges`) in a non-exempt,
    decodable, tracked file. *exempted* names
    every file the exemption list excused, and *undecodable* names every file that could not be read
    as UTF-8 text -- both NAMED rather than folded into a count, for the same reason
    :class:`~dev_lab.dev.units.Scan` names its own carve-outs: a count cannot say which file, and
    the honest-looking repair when a pin disagrees is to edit the number.
    """

    occurrences: tuple[Occurrence, ...]
    files_read: int
    exempted: tuple[str, ...]
    undecodable: tuple[str, ...]

    def __iter__(self) -> Iterator[Occurrence]:
        """Iterate the occurrences, so the report can be read as its own rows."""
        return iter(self.occurrences)


def is_cjk(char: str, ranges: Collection[tuple[int, int]] = CJK_RANGES) -> bool:
    """Whether *char* falls in one of *ranges* -- the one place a code point is checked."""
    point = ord(char)
    return any(lo <= point <= hi for lo, hi in ranges)


@cache
def _pattern(ranges: tuple[tuple[int, int], ...]) -> re.Pattern[str]:
    """One compiled character class DERIVED from *ranges* -- never a second, retyped range list.

    Deriving it is the whole point: widening :data:`CJK_RANGES` stays a one-line change, and the
    fast path cannot drift away from the code points :func:`is_cjk` answers for. ``re.escape`` is
    applied to each endpoint so a range whose bounds are regex metacharacters (``-``, ``]``, ``^``)
    could not silently build a class that means something else.
    """
    spans = ''.join(f'{re.escape(chr(lo))}-{re.escape(chr(hi))}' for lo, hi in ranges)
    return re.compile(f'[{spans}]')


def find_cjk(text: str, ranges: Collection[tuple[int, int]] = CJK_RANGES) -> tuple[tuple[int, int, str], ...]:
    r"""Every ``(line, col, char)`` in *text* where a character falls in *ranges*. Both 1-based.

    THE PREFILTER SKIPS WORK, NEVER SOFTENS A VERDICT. Measured 2026-09-17 over consumer-a
    (8489 tracked files, 93.9 M characters): the per-character walk cost 193.52 s and answering
    "does this text contain any CJK at all?" with the same class costs 0.66 s, because 7686 of
    those files contain none and the walk was proving that one character at a time. A text the
    class rejects provably holds no code point in *ranges* -- the class IS *ranges* -- so returning
    the empty tuple for it is the identical answer, reached without the walk. Text that does match
    pays the detailed pass, which reports exactly what it always did.

    The detailed pass scans each line with the same class rather than per character, keeping
    ``splitlines()`` as the line authority so every line and column is unchanged -- including the
    boundaries ``splitlines()`` counts that ``\\n`` alone does not.
    """
    pattern = _pattern(tuple(ranges))
    if not pattern.search(text):
        return ()
    found: list[tuple[int, int, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        found.extend((line_no, match.start() + 1, match.group()) for match in pattern.finditer(line))
    return tuple(found)


def exempted(name: str, prefixes: Collection[str] = EXEMPT_PREFIXES) -> bool:
    """Whether *name* (a repo-relative POSIX path) sits under one of *prefixes*.

    A prefix with a leading ``/`` is ANCHORED: it matches only at the repo root, so ``/archived/``
    exempts ``archived/f.py`` and not ``x/archived/f.py``. Any other prefix is checked both at the
    ROOT (``name.startswith(prefix)``) and as a SEGMENT nested deeper (``f'/{prefix}'`` appearing in
    *name*) -- see :data:`EXEMPT_PREFIXES` for the measured tree that made a root-only match wrong for
    those. The leading ``/`` in the nested check is what keeps ``notattic/x`` from matching
    ``attic/``: the prefix must start a path SEGMENT, not merely appear as a substring.
    """
    for prefix in prefixes:
        if prefix.startswith('/'):
            if name.startswith(prefix[1:]):
                return True
        elif name.startswith(prefix) or f'/{prefix}' in name:
            return True
    return False


def translation_twin(name: str, translations: Translations) -> Twin | None:
    """The English source and language a translation *name* renders, or ``None`` when it is no translation.

    ``a/b.fr.md`` -> ``Twin('a/b.md', 'fr')`` for a declared ``fr``; under a declared root,
    ``<root>/<tag>/<rel>`` -> ``Twin('<root>/<rel>', tag)``. An undeclared tag names no translation, so
    its file is English source. The answer is a NAME, not a verdict: whether the source exists is a fact
    about the corpus, which :func:`file_language` and :func:`orphaned_translations` are handed.
    """
    for root in translations.roots:
        base = root.strip('/')
        for tag in translations.languages:
            prefix = f'{base}/{tag}/'
            if name.startswith(prefix) and len(name) > len(prefix):
                return Twin(f'{base}/{name[len(prefix) :]}', tag)
    for tag in translations.languages:
        for ext in TRANSLATION_EXTENSIONS:
            suffix = f'.{tag}{ext}'
            stem = name[: -len(suffix)]
            if name.endswith(suffix) and stem and not stem.endswith('/'):
                return Twin(stem + ext, tag)
    return None


def file_language(name: str, corpus: Collection[str], translations: Translations) -> str:
    """The language *name* is judged in: a translation's tag beside its source, else ``''`` (English)."""
    twin = translation_twin(name, translations)
    return twin.language if twin is not None and twin.source in corpus else ''


def native_ranges(language: str) -> tuple[tuple[int, int], ...]:
    """The script ranges a *language* file may carry beyond ASCII; English (``''``) has none."""
    return _union(language_scripts(language)) if language else ()


def forbidden_ranges(language: str) -> tuple[tuple[int, int], ...]:
    """What a *language* file may NOT carry: CJK for English source, every other known script for a translation."""
    if not language:
        return CJK_RANGES
    own = language_scripts(language)
    return _union(script for script in SCRIPT_RANGES if script not in own)


def script_of(char: str) -> str:
    """The :data:`SCRIPT_RANGES` script *char* belongs to, or ``'no script'``."""
    return next((s for s, spans in SCRIPT_RANGES.items() if is_cjk(char, spans)), 'no script')


def orphaned_translations(corpus: Iterable[str], translations: Translations) -> tuple[str, ...]:
    """One refusal per translation in *corpus* with no English source in *corpus*, naming the remedy.

    *corpus* is repo-relative POSIX names -- a repo's tracked files. A translation whose source is
    absent is not exempt from anything, and saying so by name is the point: without this refusal an
    orphan would surface only as an anonymous CJK hit, and the cheapest-looking repair would be to
    declare it rather than to restore the page it was translated from.
    """
    names = frozenset(corpus)
    problems: list[str] = []
    for name in sorted(names):
        twin = translation_twin(name, translations)
        if twin is not None and twin.source not in names:
            source = twin.source
            problems.append(
                f'ORPHANED TRANSLATION {name!r} ({twin.language}) -- its English source {source!r} is not '
                f'tracked. The English file is the source of truth and a translation stands only beside it: add '
                f'(or restore) {source!r} with the English text, or delete the translation.'
            )
    return tuple(problems)


def _named(path: Path, base: Path | None) -> str:
    """*path* as the record names it: as given, or relative to *base* when one was declared."""
    if base is None:
        return path.as_posix()
    resolved = path.resolve()
    if resolved != base and base not in resolved.parents:
        msg = f'{path} is not under {base}, so it cannot be named relative to it.'
        raise ValueError(msg)
    return resolved.relative_to(base).as_posix()


def scan_files(
    paths: Iterable[Path | str],
    *,
    exempt_prefixes: Collection[str] = EXEMPT_PREFIXES,
    root: Path | None = None,
    translations: Translations = Translations(),
    corpus: Collection[str] | None = None,
) -> Scan:
    """Every forbidden character in *paths*, skipping exempt and undecodable files. Never raises a verdict.

    Forbidden is per file (:func:`file_language`, :func:`forbidden_ranges`): CJK in English source, and
    any script but its own in a translation beside its source. *paths* is the caller's own list and is
    never walked: this function reads exactly the files it is handed, which is what lets a control drive
    it against a planted tree instead of a real checkout. *corpus* (repo-relative names) is what a twin's
    source is looked up in, defaulting to the paths handed over.
    Pair it with :func:`dev_lab.dev.rules.tracked_files` to scan a repo's real corpus.

    Raises:
        ValueError: *root* was declared and a path is not under it.
        OSError: a file could not be opened.

    """
    occurrences: list[Occurrence] = []
    skipped: list[str] = []
    undecodable: list[str] = []
    base = Path(root).resolve() if root is not None else None
    named_paths = [(Path(item), _named(Path(item), base)) for item in paths]
    names = frozenset(named for _, named in named_paths) if corpus is None else frozenset(corpus)
    read = 0
    for path, named in named_paths:
        if not path.is_file():
            continue  # not a regular file: a submodule's tracked path is a directory, never read
        if exempted(named, exempt_prefixes) or memory_history(named):
            skipped.append(named)
            continue
        try:
            text = path.read_bytes().decode('utf-8')
        except UnicodeDecodeError:
            undecodable.append(named)
            continue
        read += 1
        language = file_language(named, names, translations)
        occurrences.extend(
            Occurrence(named, line, col, char, language)
            for line, col, char in find_cjk(text, forbidden_ranges(language))
        )
    return Scan(
        occurrences=tuple(sorted(occurrences)),
        files_read=read,
        exempted=tuple(sorted(skipped)),
        undecodable=tuple(sorted(undecodable)),
    )


def assert_floor(reached: int, floor: int, what: str = 'CJK') -> None:
    """Raise unless *reached* (a scan's ``files_read``) meets *floor* -- naming what was scanned.

    A clean tree and an unread one both produce zero occurrences; only a floor set below a real
    measurement (never the exact count, which reds on every file added) tells them apart.
    """
    if reached < floor:
        msg = (
            f'the {what} scan reached only {reached} file(s), below the {floor} floor. Finding no CJK '
            f'is vacuous rather than clean: a clean tree and an unread one produce the same empty '
            f'result, and only one of them means the guard held. Fix the file list, do not lower the floor.'
        )
        raise VacuousScan(msg)


def twin_shaped_tag(name: str) -> str:
    """The tag *name* is shaped as a translation in (``a/b.zh.md`` -> ``'zh'``), or ``''``.

    Shape only: the tag must have a :data:`LANGUAGE_SCRIPTS` row and the extension be one of
    :data:`TRANSLATION_EXTENSIONS`. It is how an English-source refusal tells an UNDECLARED translation
    (a repo adopting the table) from English text that needs translating, and names the one line to add.
    """
    for ext in TRANSLATION_EXTENSIONS:
        stem, dot, tag = name.removesuffix(ext).rpartition('.')
        if name.endswith(ext) and dot and stem and not stem.endswith('/') and _TAG.fullmatch(tag):
            try:
                language_scripts(tag)
            except UnknownLanguage:
                continue
            return tag
    return ''


def remedy(occurrence: Occurrence) -> str:
    """One refusal line for *occurrence* -- the exact file:line and the remedy, no CJK in the text."""
    point = ord(occurrence.char)
    tag = '' if occurrence.language else twin_shaped_tag(occurrence.path)
    if tag:
        return (
            f'{occurrence.path}:{occurrence.line}: a {script_of(occurrence.char)} character (U+{point:04X}) in a '
            f'file named as a {tag!r} translation, but {tag!r} is not a declared language, so the file is judged '
            f'as English source. Declare it in pyproject.toml: [tool.{NAMESPACE}.{TABLE}] languages = ["{tag}"] '
            f'(add "{tag}" to the list if the table exists; docs-src/dev/translations.md#adopting).'
        )
    if occurrence.language:
        allowed = ' + '.join(language_scripts(occurrence.language))
        return (
            f'{occurrence.path}:{occurrence.line}: a {script_of(occurrence.char)} character (U+{point:04X}) at '
            f'column {occurrence.col} is outside the script of this {occurrence.language!r} translation, which '
            f'carries ASCII and {allowed} only. Render the fragment in {occurrence.language!r}, or move text of '
            f"another language to that language's own twin; a value that must survive verbatim is written as a "
            f'\\uXXXX escape. While a file is still being migrated, declare it in [tool.dev_lab.translations] '
            f'declared = ["<path>", ...] -- a named set that may only shrink.'
        )
    return (
        f'{occurrence.path}:{occurrence.line}: a CJK character (U+{point:04X}) at column {occurrence.col} is not '
        f'permitted in tracked source. Translate it to English letters, digits and symbols, faithfully rather '
        f'than by deleting the information. If the character must survive verbatim -- for example a test '
        f'asserting that a guard REJECTS non-ASCII input -- write it as a \\uXXXX escape sequence instead: the '
        f'source becomes plain ASCII while the runtime value stays byte-identical, so the test still tests '
        f"what it tested. Memory and task files are English only (D26): a user's words quoted there are "
        f'translated and marked (user, translated). A translation is named <stem>.<tag>.md / .toml / .json '
        f"beside its English <stem>.md / .toml / .json, for a <tag> declared in the repo's pyproject.toml as "
        f'[tool.dev_lab.translations] languages = ["zh", ...]. While a file is still being migrated, declare it '
        f'under [tool.dev_lab.translations] declared = ["<path>", ...] -- a named set that '
        f'may only shrink.'
    )


def ratchet(occurrences: Sequence[Occurrence], declared: Collection[str]) -> tuple[str, ...]:
    """BOTH SIDES of the CJK ratchet: an undeclared file with CJK, and a declared file with none left.

    *declared* is the adopting repo's own named set of files it still carries CJK in -- the migration
    ledger. A file found here and not in *declared* refuses NAMING the remedy; a file in *declared*
    and not found here refuses too, because a waiver nothing uses reads as a decision nobody made.
    """
    by_path: dict[str, Occurrence] = {}
    for occurrence in occurrences:
        by_path.setdefault(occurrence.path, occurrence)
    found = frozenset(by_path)
    pinned = frozenset(declared)
    problems = [f'UNDECLARED CJK -- {remedy(by_path[path])}' for path in sorted(found - pinned)]
    problems.extend(
        f'ORPHANED CJK declaration {path!r} -- no CJK remains in this file; remove it from the declared '
        f'set in this same commit.'
        for path in sorted(pinned - found)
    )
    return tuple(problems)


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
    translations: Translations = Translations(),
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

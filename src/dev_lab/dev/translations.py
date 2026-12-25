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
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import NamedTuple

from dev_lab.dev._translations_census import NonAsciiScan, char_class, non_ascii_distance, scan_non_ascii
from dev_lab.dev._translations_scripts import (
    CJK_RANGES,
    EXEMPT_PREFIXES,
    LANGUAGE_SCRIPTS,
    NO_TRANSLATIONS,
    SCRIPT_RANGES,
    TABLE,
    TRANSLATION_EXTENSIONS,
    Translations,
    Twin,
    UnknownLanguage,
    _named,
    declared_translations,
    exempted,
    file_language,
    forbidden_ranges,
    is_cjk,
    language_scripts,
    native_ranges,
    orphaned_translations,
    script_of,
    translation_twin,
    twin_shaped_tag,
)
from dev_lab.dev.family import NAMESPACE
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


def scan_files(
    paths: Iterable[Path | str],
    *,
    exempt_prefixes: Collection[str] = EXEMPT_PREFIXES,
    root: Path | None = None,
    translations: Translations = NO_TRANSLATIONS,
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
        f'[tool.dev_lab.translations] languages = ["zh", ...]; or, under a root declared there as roots = ["<dir>"], '
        f'<dir>/<tag>/<page> beside its English <dir>/<page>. While a file is still being migrated, declare it '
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

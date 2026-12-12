"""What a tracked file may carry, for :mod:`dev_lab.dev.translations`: the scripts, the languages, the twins.

The exemption prefixes, :data:`SCRIPT_RANGES` and :data:`LANGUAGE_SCRIPTS` (a script per language), the repo's
``[tool.dev_lab.translations]`` declaration, and the twin naming that makes a file a translation judged in its own
language. The scan, the ratchet and the refusal text live in :mod:`dev_lab.dev.translations`, which re-exports these.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NamedTuple

from dev_lab.dev.family import NAMESPACE, declared_table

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

#: The scripts English source carries as symbols and loanwords (Greek letters as math symbols, accented
#: Latin) -- the ONE source both rules read: English source admits them, and every translation admits
#: them beside its own script, so a twin is refused only for a script that is neither.
ENGLISH_SYMBOL_SCRIPTS: Final[tuple[str, ...]] = ('Greek', 'Latin')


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


#: The declaration of a repo that declares no language: every file is English source.
NO_TRANSLATIONS: Final = Translations()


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


def is_cjk(char: str, ranges: Collection[tuple[int, int]] = CJK_RANGES) -> bool:
    """Whether *char* falls in one of *ranges* -- the one place a code point is checked."""
    point = ord(char)
    return any(lo <= point <= hi for lo, hi in ranges)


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
    """What a *language* file may NOT carry: CJK for English source, else every script it does not admit.

    A translation admits its own script and every script English source carries (:data:`ENGLISH_SYMBOL_SCRIPTS`).
    """
    if not language:
        return CJK_RANGES
    admitted = (*language_scripts(language), *ENGLISH_SYMBOL_SCRIPTS)
    return _union(script for script in SCRIPT_RANGES if script not in admitted)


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

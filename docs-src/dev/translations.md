# Translations

No tracked file may contain a CJK character (`NO-CJK-IN-TRACKED-SOURCE`), with one named exception: a
translation `<stem>.zh.md`, `<stem>.zh.toml` or `<stem>.zh.json` beside its English `<stem>.md`, `<stem>.toml`
or `<stem>.json`. Write or change the English file first, then put the translation beside it in the same commit.
The English file is the source of truth.

## The rule

- Exempt everywhere: `attic/` at any depth, and `archived/` at the repo root only.
- `.claude/memory/` and the task ledger are English only (user). A user's words quoted there are
  translated and marked `(user, translated)`.
- Dated memory before the cutoff (`dev_lab.dev.memoryentry.MEMORY_CUTOFF`) is immutable history and exempt
  (option A); a newer entry is English only.
- A `<stem>.zh.<ext>` is exempt **only while `<stem>.<ext>` is tracked beside it**. An orphaned translation is
  scanned like any other file, and the `TRANSLATION-HAS-ITS-SOURCE` refusal names the English file to add.
- Translation roots: a repo that keeps its English pages under a directory and their translations under
  `<dir>/zh/` at the same relative path declares the directory in its `pyproject.toml` as
  `[tool.dev_lab.cjk] translation_roots = ["docs-src"]`. Then `<dir>/zh/<rel>` is exempt **only while
  `<dir>/<rel>` is tracked**; an orphan is refused naming that twin, and a `zh/` tree under an undeclared
  directory is scanned like any other file.
- Migration: a repo lists the files that still carry CJK in its `pyproject.toml` as
  `[tool.dev_lab.cjk] declared = ["<repo-relative path>", ...]`. The set may only shrink: a declared file with no
  CJK left is refused until its entry is removed in the same commit.

## Where it is implemented

- `dev_lab.dev.cjk`: `TRANSLATION_SUFFIXES`, `translation_source`, `translation_exempted`,
  `orphaned_translations`. `scan_files` treats the paths it is handed as the corpus.
- `dev_lab.dev.famtests.trackedcjk.assert_every_translation_has_its_source`: each repo calls it from its own
  architecture suite over its tracked corpus.
- `dev_lab.dev.famtests.alwayson.check_no_cjk`: the always-on row; `declared_cjk` reads the migration set and
  `translation_roots` the declared translation roots.

## Adding or updating a translation

1. Write or change the English page.
2. Put the translation beside it as `<stem>.zh.md`; link it from the index as secondary.
3. When the English page changes, update the translation in the same commit or mark it stale at its top. The
   guard checks that the source exists, not that the two agree.
4. Never put CJK anywhere else. A CJK value a program must send or compare verbatim is written as `\uXXXX`
   escapes, so the source stays ASCII.

## The goal: no non-ASCII at all

- `dev_lab.dev.cjk.scan_non_ascii` applies the same exemptions to every non-ASCII character, and
  `non_ascii_distance` reports how far a repo is from zero. `famtests.trackedcjk.assert_no_tracked_non_ascii` is
  the goal test a repo wires, failing on purpose until the distance is zero.

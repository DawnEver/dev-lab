# Translations

English is the source of every tracked fact. Each further language (`zh`, `zh-Hant`, `fr`, `ja`, ...) is a
translation over the English file, declared once per repo; adding a language is a declaration, never a tool change.
Each file keeps to its language's script (`SCRIPT-MATCHES-LANGUAGE`): English source carries no CJK; a
translation carries its own language's script and no other. Write or change the English file first, then the
translation beside it in the same commit.

## Declaring the languages

In the repo's `pyproject.toml`:

```toml
[tool.dev_lab.translations]
languages = ["zh", "zh-Hant", "fr"]   # every translation tag the repo carries
roots = ["docs-src"]                  # optional: directories holding <root>/<tag>/<rel> trees
declared = []                         # optional: the migration set, may only shrink
```

A tag with no script mapping is refused naming `dev_lab.dev.translations.LANGUAGE_SCRIPTS`, the table to extend (with
`SCRIPT_RANGES` for a new script). A tag is looked up whole, then by its primary subtag (`fr-CA` -> `fr`).

## Adopting

A repo that already tracks translations (`<stem>.zh.md` beside `<stem>.md`, or a `<root>/zh/` tree) before it
declares a language is judged as English source in every such file: each non-English character is refused at its
`file:line`, and the refusal for a twin-shaped name (`<stem>.<tag>.<ext>` with a mapped tag) names the line to add.
Each adopter adds one line per language it carries, in the same commit that takes this dev-lab:

```toml
[tool.dev_lab.translations]
languages = ["zh"]        # every tag its twins use: "zh", "ja", "fr", ...
```

A repo with `<root>/<tag>/<rel>` trees also adds `roots = ["<root>"]`; a repo still on the retired
CJK table (its row in `src/dev_lab/dev/retired.toml`) is refused naming it and moves its keys here (`declared` stays, its directory list becomes
`roots`). A repo with no translation adds nothing.

## The rule

- Exempt everywhere: `attic/` at any depth, and `archived/` at the repo root only.
- `.claude/memory/` and the task ledger are English only (user). A user's words quoted there are
  translated and marked `(user, translated)`.
- Dated memory before the cutoff (`dev_lab.dev.memoryentry.MEMORY_CUTOFF`) is immutable history and exempt
  (option A); a newer entry is English only.
- Twins, for every declared tag: `<stem>.<tag>.<ext>` beside a tracked `<stem>.<ext>` (`<ext>` one of `.md`,
  `.toml`, `.json`), and `<root>/<tag>/<rel>` beside `<root>/<rel>` for a declared root.
- A twin beside its source carries ASCII and its language's scripts only: `zh`/`zh-Hans`/`zh-Hant` Han (with CJK
  punctuation and full-width forms), `ja` Han + kana, `ko` Hangul, `ru` and the other Cyrillic languages
  Cyrillic, `el` Greek, the Latin-script languages Latin letters with accents. A letter of any other script is
  refused at its `file:line`; symbols such as an em dash belong to no script and stay legal.
- An orphan (no English source tracked) is refused naming the missing source, and is read as English source.
  A file whose tag is not declared is English source too.
- Migration: a file that still carries forbidden text is listed in `declared`; a declared file with none left is
  refused until its entry is removed in the same commit.

## Where it is implemented

- `dev_lab.dev.translations`: `Translations`, `declared_translations` (reads the table), `LANGUAGE_SCRIPTS`,
  `SCRIPT_RANGES`, `TRANSLATION_EXTENSIONS`, `translation_twin`, `file_language`, `forbidden_ranges`,
  `orphaned_translations`. `scan_files` and `scan_non_ascii` take `translations=` and an optional `corpus=`.
- `dev_lab.dev.famtests.trackedscripts`: `take_scan` and `assert_every_translation_has_its_source` take the repo's
  `translations=`; each repo calls them from its own architecture suite over its tracked corpus.
- `dev_lab.dev.famtests.alwayson.check_scripts`: the always-on row, reading the table itself.

## Adding or updating a translation

1. Write or change the English page.
2. Put the translation beside it as `<stem>.<tag>.md` (or under `<root>/<tag>/`); declare the tag if it is new;
   link it from the index as secondary.
3. When the English page changes, update the translation in the same commit or mark it stale at its top. The
   guard checks that the source exists, not that the two agree.
4. Never put CJK in English source. A value a program must send or compare verbatim is written as `\uXXXX`
   escapes, so the source stays ASCII.

## The goal: no non-ASCII at all

- `dev_lab.dev.translations.scan_non_ascii` applies the same exemptions and languages to every non-ASCII character (a
  translation's own script is not counted), and `non_ascii_distance` reports how far a repo is from zero.
  `famtests.trackedscripts.assert_no_tracked_non_ascii` is the goal test a repo wires, failing on purpose until the
  distance is zero.

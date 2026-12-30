# IR schemas: one TOML declaration, generated Python and Rust

A repo declares its intermediate representations (IR) once, as TOML. Python and Rust types, their
validation, the unit codec and the canonical serialization are generated from it. Nothing generated is
committed.

- The schema is the single source of truth for a record's shape. The quantities catalogue is the single
  source of truth for a quantity's SI unit.
- Units exist only at the boundary. Generated types hold linear, absolute SI values and nothing else.
- dev-lab hard-codes no path: the repo declares every path in its `pyproject.toml`.
- The generator is `dev_lab.dev.irschema` (CLI: `python -m dev_lab.dev.irschema --help`).
- The worked example is a fixture repo: `tests/_ir_fixture_repo.py`, built under a test's `tmp_path`.

## The declaration

```toml
[tool.dev_lab.ir_schema]
version_file = "ir/VERSION"          # one MAJOR.MINOR.PATCH line, written ONLY by a landing (see Versioning)
package = "sample_pkg"               # importable package the Python modules go into
package_dir = "src/sample_pkg"       # its directory, relative to the repo root
quantities = "ir/quantities.toml"
migrations = "sample_pkg.ir_migrations"   # module holding MIGRATIONS (see Reading and migration)
boundary = "sample_pkg.units"        # REQUIRED: the ONE unit boundary (see Units cross once, at the boundary)

[tool.dev_lab.ir_schema.modules]     # several schema files; one generated module each
widgets = "ir/widgets.toml"          # -> sample_pkg/_ir_widgets.py, Rust mod ir_widgets
samples = "ir/samples.toml"

[tool.dev_lab.ir_schema.external]    # another repo's IR: alias -> its generated Python module
base = "other_pkg._ir_base"          # which embeds its schema as SCHEMA_TOML

[tool.dev_lab.ir_schema.external_rust]   # the same alias -> its Rust module path
base = "other_crate::ir::ir_base"
```

A repo with no `[tool.dev_lab.ir_schema]` has no IR, and every IR check is silent for it.

## A schema file

```toml
[dim.n]                               # optional bounds of a symbolic dim
min = 1                               # and/or max = <int>

[enum.<Name>]
values = ["a", "b"]                   # non-empty, unique, lower_snake
# or, instead of values: the keys of a terms table, in file order
# terms = "vocabulary/terms.toml"     # repo-relative
# table = "finish"                    # dotted key of the table whose keys are the values
# or: signed = "<Enum>"               # +<word> and -<word> per value of that earlier enum (member plus_<w>/minus_<w>)

[registry.<Name>]
constructors = ["record:<R>", ...]    # an open set: any module registers into it

[record.<Name>]
doc = "..."
rest = "foreign:<package>.<name>"     # every undeclared key is kept as written, typed by that package
string = "<field>"                    # a bare string written for the record is that str/enum/id field
array = ["<field>", ...]              # an entry written as an array is these fields, in order
fill = ["<field>", ...]               # a bare number written for the record fills these int/float fields
one_of = ["<field>", "<field>", ...]  # exactly one of these optional fields is present
status = "proposed"                   # provenance: the row's freeze state
decided_by = ["D401"]                 # provenance: the rulings that froze the row (also on a field or enum)
[record.<Name>.field.<name>]
type = "float"                        # see the table
optional = false                      # default false; a required field never has a default
quantity = "<quantity>"               # float, complex and float/complex arrays only
difference = true                     # a number or numbers only: the distance between two values, never a value
doc = "..."
dtype = "float64"                     # arrays only
shape = ["n", 3]                      # arrays only: ints and symbolic dims
unique_by = "id"                      # list:record:<R> only; or ["a", "b"]: the TUPLE is unique
positional = true                     # lists only, never beside unique_by: identity is position, repeats allowed
csr_values = "<array field>"          # int64 1-d array only: this is the CSR offsets of that field
gauge_reference = "<float field>"     # pressure only: gauge at the boundary, relative to that field
default = 293.15                      # optional fields only; any type, lists and tables included: CARRIED, never filled
default_consumer = "compile"          # optional: the consumer that fills the default; the reader never does
default_from = { facet = "space.order", scale = 1, offset = -1 }   # instead of default: scale * facet + offset
nonempty = true                       # lists only: at least one entry
requires = "<field>"                  # optional fields only: written only beside that sibling
minimum = "0.5 mm"                    # int/float only; "<number> <unit>" of the field's quantity, a bare number
maximum = 1                           #   without one (TOLERANCE-CARRIES-A-UNIT); generated in absolute SI
exclusive_minimum = "0 mm"            # as minimum (unit with a quantity), strictly inside (and exclusive_maximum)
length = 2                            # list or 1-d array: exactly this many entries (minimum_items: at least)
unique_items = true                   # lists only: no entry twice
finite = true                         # float, list:float or float array
strictly_increasing = true            # a list or array of numbers
exceeds = "<field>"                   # a sibling number of the same kind this one is strictly above
status_of = "<list field>"            # a status list aligned entry by entry with that sibling list
# instead of type: registry = "<Name>" -- one constructor of [registry.<Name>], kept as written
```

| `type` | Python | Rust | Canonical JSON |
|---|---|---|---|
| `bool` | `bool` | `bool` | `true` / `false` |
| `int` | `int` (signed 64-bit) | `i64` | decimal |
| `float` | `float` (finite) | `f64` | float rule |
| `complex` | `complex` (finite) | `Complex` (`re`, `im`) | `[re, im]` |
| `str` | `str` | `String` | string |
| `enum:<E>` | `Enum` subclass | `enum` (exhaustive) | value string |
| `record:<R>` | the dataclass | the struct | object |
| `id:<R>` | `NewType('<R>Id', str)` | `struct <R>Id(String)` | string |
| `list:<type>` | `tuple[T, ...]` | `Vec<T>` | array |
| `foreign:<package>.<name>` | `object`, kept as written | `serde_json::Value` | as written |
| `over:<set>:<inner>` | `object`, kept as written (one inner per element of the set; its forms are the owner's) | `serde_json::Value` | as written |
| `array` | `NDArray[np.<dtype>]`, read-only | `ndarray::ArrayD<T>` | `{"data": base64, "shape": [...]}` |

- A reference `<R>` or `<E>` is local, `<module>.<R>` for another module of this repo, or `<alias>.<R>`
  for an external one. The owner repo's version governs its records.
- Records and enums are `UpperCamel`; fields and enum values are `lower_snake`.
- A field spelled as a keyword (`from`, `with`, `use`) keeps its spelling in the TOML and on the wire; generated
  code escapes it: a Python keyword becomes the attribute `from_`, a Rust keyword the raw identifier `r#use`
  (`self`/`super`/`crate` become `self_`, with a serde rename).
- A terms enum (`terms` + `table`) reads its values from that file, which joins the module's freshness sources;
  the generated module carries them as `ENUM_VALUES`, so a consumer of an external module reads them there.
- `dtype`: `bool`, `int32`, `int64`, `float32`, `float64`, `complex128`.
- `id:<R>` needs `<R>` to have a field `id` of type `id:<R>`.
- **Symbolic dims** are scoped to the whole top-record tree: every array under one top-level record that
  names `n` has the same extent. `[dim.<n>]` bounds apply everywhere `n` is used.
- **Lists**: `list:<type>` nests one level and holds no `array` (a list of arrays is a list of records). A
  `unique_by = "id"` list refuses duplicates and is stored and serialized in ascending id order. It is
  the IR's map: there is no map type. A `positional = true` list says its order is its identity (repeats
  allowed, order kept); it is the one alternative to `unique_by`, and a list writes at most one of the two.
- **Ragged data** is explicit CSR. An int64 `offsets` array names its values with `csr_values`. Offsets
  start at 0, never decrease and end at the values' first extent.
- No quantity on `int`; counts are pure numbers.
- A **difference** (`difference = true`: a tolerance, an amplitude) is the distance between two values of its
  quantity. It changes no type; a reader of units refuses one with an offset there (degC, degF) and names the unit
  without (K). It needs no `quantity`: a field whose quantity its context states may be one.
- **Provenance** (`decided_by`, a record's `status`) is admitted and checked in shape, never generated: it changes
  no type. **Constraints** (`length`, `minimum_items`, `unique_items`, `finite`, `strictly_increasing`, `exceeds`,
  `exclusive_minimum`, `exclusive_maximum`, `status_of`) are checked in shape and GENERATED: the Python reader and
  the Rust `validate()` refuse a violating value alike, `<Record>.<field>[<i>]: expected <rule> (<key>), got
  <value>` (`finite` is the float rule every float obeys, IR-NON-FINITE; `exceeds` and `status_of` apply when the
  sibling is present; `status_of` means one entry per entry of that list; an exclusive bound takes `minimum`'s
  grammar, crosses to absolute SI once and is compared and shown there). A consumer's reader never repeats them.
  Any other key is refused (IR-FIELD-SPEC), naming every key the row holds.
- A `quantity` on a `list:float` (or `list:complex`) applies to each item: each crosses the unit boundary.
- **Metadata** (`default`, `default_from`, `one_of`, `requires`, `nonempty`, `string`, `array`, `fill`,
  `minimum`, `maximum`) is ADMITTED and validated in shape: each names fields that exist, of a kind it can apply
  to, and a `default` fits its field's type (a float with a quantity writes it `"<number> <unit>"`, like a bound).
  Readers validate the elaborated form and never fill, desugar or enforce it: that is a later resolver's. A
  `foreign:` value and a record's `rest` are their owner package's to validate; a record with `rest` declares no
  field named `rest`.
- A **`unique_by` key** is an id, str, int or enum field, a list of those, or optional (absent is `null`). Each
  item's key is its canonical JSON (a tuple of keys a JSON array) in both languages, ordered null < number <
  string < array; a duplicate is refused as `duplicate <key JSON>`.

## The quantities catalogue

```toml
[quantity.<name>]
unit = "<coherent SI unit>"           # "m", "kg", "m/s", "K", "Pa"
dimension = "M L T I Theta N J"       # seven integer exponents, e.g. "1 1 -2 0 0 0 0"
db_reference = 2e-5                   # optional: the 0 dB value, in `unit`
db_scale = 20                         # with db_reference: 20 (field) or 10 (power)

[port_domain.<name>]
effort = "<quantity>"
flow = "<quantity>"                   # effort x flow must be a power ("1 2 -3 0 0 0 0")
power_conjugate = false               # optional: a pseudo-power pair (thermal T x heat flow) skips that check
```

`unit` is coherent SI: no prefix, no offset (`K`, never `degC`), absolute (`Pa`, never gauge), never `dB`.
`unit` and `dimension` must agree.

## Constants

The catalogue also declares the repo's physical and convention constants, once, for both languages.

```toml
[constant.<lower_snake>]
value = "4e-7 * pi"                   # a finite number, or an expression over numbers, pi and e (+ - * / **)
unit = "H/m"                          # coherent SI, as a quantity's unit; "1" when dimensionless
citation = "pre-2019 SI definition of the ampere (CGPM 1948)"
reason = "the exact pre-2019 value, not CODATA's measured one: pointwise FEMM/JMAG agreement"
```

- All four keys are required and nothing else is allowed. `citation` says where the value comes from; `reason`
  says why THIS value was chosen over its alternatives (the convention). A missing or empty key, an unknown key,
  a non-finite value or an expression outside the grammar is refused (`IR-CONSTANT-SPEC`); a unit that is not
  coherent SI is `IR-NON-SI-UNIT`.
- The generator evaluates the expression once, in Python float arithmetic, and writes the result as its
  shortest round-trip decimal (`repr`) into both languages, so Python and Rust hold the same `f64` bits.
- Python: `<package>/_ir_constants.py` holds `MU0: Final = 1.2566370614359173e-06` per constant and
  `CONSTANTS = {name: {value, unit, expression, citation, reason}}`; it raises `IR-STALE-GENERATED` on import
  once the catalogue moves.
- Rust: `mod ir_constants` in `ir.rs` holds `pub const MU0: f64` per constant (its doc comment carries the
  expression, unit, citation and reason) and `ALL: &[(name, value, unit, citation, reason)]`.
- `constants` is reserved: no schema module may take the name.

## Units cross once, at the boundary

- **The input codec** (`_ir_codec.from_boundary(Record, mapping)`) takes a number or a string with a unit (`"250 g"`,
  `"85 degC"`, `"94 dB"`).
- It converts once, through the consumer's declared `boundary` module, to the catalogue unit. That module
  is the only code that reads a unit, affine, gauge and logarithmic included:
  `to_si(magnitude, unit, si_unit, reference=None)` returns the absolute SI magnitude (and raises when the unit
  does not convert, refused as `IR-BOUNDARY-UNIT`); `from_si(magnitude, si_unit, unit, reference=None)` renders
  one back. A declaration without `boundary` is refused (`IR-NO-BOUNDARY`).
- The codec passes the `reference` it reads from the schema and computes nothing with it: for a
  `gauge_reference` field, the named field's converted absolute value (the reference field converts first);
  for a quantity with `db_reference`/`db_scale`, the pair `(db_reference, db_scale)`. Affine temperatures need
  none. A bare number of a gauge field is gauge in the SI unit, and still crosses the boundary.
- **Output rendering** (`_ir_codec.to_boundary(record, {"field.path": "unit"})`) converts back to a requested
  display unit through `from_si`, gauge and dB included. Its output reads back through `from_boundary` unchanged.
- Generated code holds absolute SI values only, imports no unit library and does no unit arithmetic, the codec
  included. The generator refuses its own output otherwise (`IR-UNIT-LIBRARY`: a generated Python file importing
  `pint`, calling `log`/`log10`/`power`/`exp`, or doing arithmetic on a field's `gauge`/`db` reference; an
  `ir.rs` naming a unit crate such as `uom`).

## Versioning

The version is `MAJOR.MINOR.PATCH`, one per repo, held in the file `version_file` names. No branch writes it: it
is DERIVED AT LANDING (D220, D221). Every door that lands on the integration branch (`forge merge ready`, break-glass)
classifies the change from the integration tip it lands on to the merged tree, steps the tip's version, writes it into
the merge commit's `version_file` and adds the trailer `IR-Schema-Version: x.y.z (CLASS)` (audit only;
`dev_lab.dev.irstamp`, `dev_lab.dev.stampedland`). Two landings racing for one tip serialize at the non-forced push:
the second rebuilds its merge and stamp from the new tip, so the numbers follow landing order.

- Below 1.0.0 a MAJOR-class change steps MINOR and any other change steps PATCH (Cargo's 0.x convention); from
  1.0.0, semver.
- A MAJOR step (0.x to 1.0.0, or N to N+1) is never derived: a commit the landing brings declares it with the
  trailer `IR-Schema-Major: <reason>` (PROPOSED, D221).
- A head that edits `version_file` does not land (`IR-VERSION-HAND-EDITED`; break-glass does not waive it).
- `integrate promote` replays the stamp over every first-parent landing it carries (`IR-VERSION-UNSTAMPED`).
- The pre-push row `ir-change-class` prints each pushed head's class since its merge base and exits 0.
- The compatibility epoch a reader and the migrate door judge is MAJOR from 1.0.0 on and `0.MINOR` below it.

| class | what changed | migration | what is retested |
|---|---|---|---|
| PATCH | docs only | none | none; regenerate |
| MINOR | new optional field, record, enum, enum value, quantity, constant, port domain, dim, module | none | modules consuming the changed records, and their tests |
| MAJOR | anything else: a removed or renamed field, a changed type, dtype, shape or quantity, an optional made required, a removed enum value, a changed unit, a removed constant or a changed constant value or unit | tracked records migrate ONCE in the same change (`FORMATS-MIGRATE-ONCE`) | everything |

- A consumer of a record is a module that imports it from the generated module.
- `python -m dev_lab.dev.irschema affected` names the class and the consuming modules.
- `verify --changed` reads an IR change by its class. PATCH adds nothing, MINOR adds the consumers, and MAJOR
  adds `pyproject.toml`, which every test's footprint reaches. The `version_file` reaches nothing of its own.
- A new enum value is MINOR. Rust's `match` stays exhaustive, so a Rust consumer fails to compile until it
  handles the value. That compile error is the retest.

## Canonical serialization and the content hash

One byte sequence per value; `content_hash = sha256(canonical bytes)`, hex.

- JSON (RFC 8259), UTF-8, no BOM, no insignificant whitespace, no trailing newline.
- Object keys are sorted by Unicode code point at every level.
- Absent optionals are omitted; `null` never appears. An added optional field keeps every old hash.
- `int`: decimal. `float`: Python `repr` -- the shortest round-trip digits, exponent form when the decimal
  exponent is below -4 or at least 16 (`1e-05`, `1e+16`, `0.0001`, `1.0`, `-0.0`). NaN and infinities are
  refused at construction.
- `str`: escape only `"`, `\` and U+0000..U+001F (`\b \f \n \r \t`, else `\u00XX` lowercase hex). No
  Unicode normalization.
- `complex`: `[re, im]`, each by the float rule.
- `array`: `{"data": "<base64>", "shape": [extents]}`. The data is standard base64 (with padding) of the
  C-order little-endian bytes. A complex element is `re` then `im`; a bool is one byte, 0 or 1.
- The dtype is the schema's. The extents are stored because a shape with two symbolic dims cannot be
  recovered from the byte count.
- A `unique_by` list is in ascending key order; any other list keeps its order.
- **The hash never includes the version.** A stored record is an envelope, and the hash is over `value`
  alone:

```json
{"record":"widgets.Widget","schema_version":"1.4.0","value":{...}}
```

## Reading and migration

- A reader accepts only the current shape.
- An envelope of an older epoch (MAJOR, or `0.MINOR` below 1.0.0) is refused by name, with the migrate door:
  `python -m dev_lab.dev.irschema migrate <path>`.
- A field it does not know is refused by name. From a newer MINOR the door is regenerate
  (`python -m dev_lab.dev.irschema generate`).
- The migrate door is generic. It runs the repo's registered functions, `MIGRATIONS: dict[int | str, Callable]`
  in the `migrations` module.
- Key `k` turns a MAJOR-`k` value into MAJOR `k+1`, and key `"0.m"` a `0.m` value into `0.m+1`:
  `fn(record_name, value_dict) -> value_dict`. The door chains them and rewrites the file at the current version.
  A record across the 0.x -> 1.x opt-in is refused by name.
- `migrate --renumbered-from X.Y.Z` (PROPOSED, D221) re-stamps, once, every named record holding exactly that
  version at the current one with no step: the door for a renumbered series.

## Python output

`python -m dev_lab.dev.irschema generate` writes `<package_dir>/_ir_<module>.py` for each module. The
files are git-ignored by the repository's root `.gitignore` (`IR-GENERATED-NOT-IGNORED` otherwise); no other file is
generated inside the package directory. Every `dep --bootstrap`, `dep --sync` and HPC prep job runs it under the
environment it just published, and the family pytest plugin runs it before collection, so a fresh tree (a worktree,
a serve host's run tree) imports its package. No Pydantic; the runtime and codec need `numpy` only,
and the codec imports the declared `boundary` module.

- Records are `@dataclass(frozen=True, slots=True, kw_only=True)`; `__post_init__` validates and
  normalizes. An array is copied C-contiguous and made read-only; a list becomes a tuple, sorted when
  `unique_by`.
- `IRValidationError(ValueError)` messages read `<path>: expected <x>, got <y>`, with a dotted path from the
  top record (`Batch.samples[2].position.shape[1]: expected 3, got 2`).
- Each record has `to_json() -> bytes`, `content_hash() -> str`, `from_json(bytes)`, `dump(path)` and
  `load(path)`. Equality is equality of canonical bytes.
- Beside the modules sit `_ir_runtime.py` (validation, freshness; numpy only), `_ir_tree.py` (the JSON tree and
  canonical bytes), `_ir_surface.py` (the envelope and record surface) and `_ir_codec.py` (the record walk delegating
  to `boundary`), copied from the `dev_lab.dev` templates of the same names.

- Ids live in one shared `_ir_ids.py`, and a field names its record or enum target as text resolved through the
  runtime's registry. Two modules may therefore reference each other: each imports the other only after
  defining its own classes.
- **At package build**, the hatchling hook `dev_lab.dev.irhatch` runs the same generation and ships the files
  in the wheel. A consumer declares it:

```toml
[build-system]
requires = ["hatchling", "dev-lab"]
build-backend = "hatchling.build"

[tool.hatch.build.hooks.ir-schema]
```

### Freshness

- The first line of a generated module is `# ir-schema-fingerprint: <sources>:<generator>`. The first
  half is the sha256 of this module's schema file, the catalogue and the declared version. The second is
  the generator's version.
- `python -m dev_lab.dev.irschema check` refuses a missing or stale module by name (`IR-STALE-GENERATED`)
  and a package directory the root `.gitignore` does not ignore (`IR-GENERATED-NOT-IGNORED`).
  `verify` runs the same check on every run of a repo that declares an IR.
- At import, the module re-hashes its sources when they are present (an editable checkout) and raises
  `IR-STALE-GENERATED` on a mismatch. A wheel ships no sources: its module was generated in the same
  build.

## Rust output

The consuming crate's `build.rs` runs the generator into `OUT_DIR`; nothing is committed. Print it with
`python -m dev_lab.dev.irschema build-rs` (`_irrust_buildrs.build_rs`) and keep it as printed:

- It finds the interpreter by probing every `venvpath.VENV_LAYOUTS` spelling (`.venv/Scripts/python.exe`,
  `.venv/bin/python`) upward from the crate, and runs the generator with that checkout as `--root`. No `PYTHON`
  variable and no PATH guess; with no venv it panics naming the bootstrap door.
- It reads only `OUT_DIR`, the build-script door of ENV-IS-READ-ONCE (`envreads.BUILD_SCRIPT`).
- `lib.rs`: `include!(concat!(env!("OUT_DIR"), "/ir.rs"));`

- One `mod ir_<module>` per schema module, written to `ir.rs`. Dependencies: `serde` (derive),
  `serde_json` and `ndarray`.
- Records derive `Serialize`/`Deserialize` with `deny_unknown_fields`; optionals are
  `Option<T>` with `skip_serializing_if`. A record with `rest` drops `deny_unknown_fields` and carries
  `#[serde(flatten)] pub rest: serde_json::Map<String, serde_json::Value>` (Python: `rest: dict | None`).
- Each record exposes its metadata as associated consts: `REST`, `STRING` (`Option<&str>`), `ARRAY`, `FILL`,
  `ONE_OF`, `NONEMPTY` (`&[&str]`), `REQUIRES` (`(field, sibling)`), `FIELD_BOUNDS` (`(field, Option<f64>,
  Option<f64>)`, absolute SI), `DEFAULTS` (`(field, canonical JSON)`) and `DEFAULT_FROM` (`(field, facet, scale,
  offset)`).
- `validate()` gives the same path messages as Python. `to_json()` writes the canonical bytes with a
  generated writer, because serde_json's float format and key order are not canonical.
- Behind the crate feature `pyo3` (pyo3 and numpy at `irrustpy.PYO3_VERSION` / `NUMPY_VERSION`, ndarray
  0.17), records convert FIELD BY FIELD and never through the canonical bytes. Those bytes are only for hashing, persistence and the
  byte-equality test.
  - `<Record>View<'py>` reads a Python record with its arrays as `numpy::PyReadonlyArrayDyn`: zero-copy.
  - `view.into_owned()` and `FromPyObject` for the record copy each array at most once.
  - `IntoPyObject` builds the dataclass by keyword and moves each array into numpy without a copy.
  - Enums convert by value; ids convert as `str`.
  - `tests/test_dev_irrustpy.py` checks two things. A record round-tripped through pyo3 equals the original
    while `to_json`/`from_json` raise. A view's buffer pointer is numpy's own, with a planted control: the
    owned record's pointer differs.
- `tests/test_dev_irrust.py` builds the generated Rust offline and checks it against the Python: the same
  bytes for every fixture value, and the same error for a refused one.

## Refusals

| refusal | cause | door |
|---|---|---|
| `IR-UNKNOWN-TYPE` | a `type` not in the table, or a dangling reference | fix the name or declare the target |
| `IR-RECORD-CYCLE` | a chain of required, non-list `record:` fields reaches its own record (never constructible) | make one link optional or a list (or an `id:` reference) |
| `IR-ID-WITHOUT-ID-FIELD` | `id:<R>` but `<R>` has no `id` field of that type | add the field |
| `IR-UNIT-IN-SCHEMA` | a unit where a quantity name belongs | name a catalogue quantity |
| `IR-UNKNOWN-QUANTITY` | a quantity missing from the catalogue | add it to the catalogue |
| `IR-QUANTITY-ON-NON-FLOAT` | a quantity on bool/int/str/enum/id/record, a list of those, or an int array | remove it |
| `IR-NON-SI-UNIT` | a catalogue unit that is prefixed, affine, gauge or logarithmic | use the coherent SI unit |
| `IR-DIMENSION-MISMATCH` | a catalogue unit disagrees with its dimension, or a port domain is not a power | correct the row |
| `IR-CONSTANT-SPEC` | a constant missing or emptying `value`/`unit`/`citation`/`reason`, an unknown key, a non-lower_snake name, a non-finite value or an expression outside numbers, `pi`, `e`, `+ - * / **`; a schema module named `constants` | the message names the key or the expression |
| `IR-FIELD-SPEC` | an unknown field or record key, or a misplaced, ill-typed or incomplete one (`dtype`, `shape`, `unique_by`, `positional`, `csr_values`, `gauge_reference`, `default`, `default_from`, `one_of`, `requires`, `rest`, `string`, `array`, `fill`, `nonempty`, `difference`, `minimum`, `maximum`) | the message names the key |
| `IR-NO-VERSION-FILE` | `[tool.dev_lab.ir_schema]` declares no `version_file` | declare it (PROPOSED, D220) |
| `IR-VERSION-FILE-MISSING` | the declared `version_file` is absent or not one `MAJOR.MINOR.PATCH` line | restore it from the integration branch; only a landing writes it |
| `IR-VERSION-HAND-EDITED` | a landing head edits `version_file` (break-glass does not waive it) | restore the file; `IR-Schema-Major: <reason>` opts into a MAJOR |
| `IR-VERSION-UNSTAMPED` | `integrate promote` finds a first-parent landing whose version is not the stamp's | promote below it, or the emergency door |
| `IR-OLD-RECORD` | a stored record of an older epoch | `python -m dev_lab.dev.irschema migrate <path>` |
| `IR-UNKNOWN-FIELD` | a stored record carries a field this reader does not know | regenerate; if MAJOR-older, migrate |
| `IR-NO-MIGRATION` | the migrate door finds no function for an epoch step, or the record crosses the 0.x -> 1.x opt-in | register it in `MIGRATIONS` |
| `IR-STALE-GENERATED` | a generated module is missing or its fingerprint differs | `python -m dev_lab.dev.irschema generate` |
| `IR-GENERATED-NOT-IGNORED` | the root `.gitignore` does not ignore `<package_dir>/_ir_*.py` (nothing but the modules is generated inside the package directory) | add `/<package_dir>/` or `_ir_*.py` to the root `.gitignore` |
| `IR-NON-FINITE` | NaN or infinity in a float, complex or array | fix the producer |
| `IR-BOUNDARY-UNIT` | a boundary unit unparsable, of the wrong dimension, or dB without a reference | give a unit of the field's quantity |

## Worked example

The fixture repo `tests/_ir_fixture_repo.py`, built under a test's `tmp_path` declares two modules.

- `widgets` holds the enum `Finish` and the record `Widget`, which has a gauge pressure.
- `samples` holds `Sample` (a complex gain, `n`-shaped arrays, a list and an optional dB-capable level)
  and `Batch` (a `unique_by` widget list and a CSR pair).

To read the exact output, copy the fixture repo to a scratch directory and run
`python -m dev_lab.dev.irschema generate --root <copy>`. An abridged excerpt:

```python
# ir-schema-fingerprint: 3f0c...:0.4.2
@dataclass(frozen=True, slots=True, kw_only=True)
class Widget:
    """One manufactured widget."""

    id: WidgetId
    finish: Finish
    mass: float  # kg
    ambient_pressure: float  # Pa
    seal_pressure: float  # Pa; gauge at the boundary, relative to ambient_pressure
    operating_temperature: float | None = None  # K
```

```rust
#[derive(Debug, Clone, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Widget {
    pub id: WidgetId,
    pub finish: Finish,
    pub mass: f64,
    pub ambient_pressure: f64,
    pub seal_pressure: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub operating_temperature: Option<f64>,
}
```

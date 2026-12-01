# ruff: noqa: E501 -- the embedded files are byte-for-byte inputs; their lines keep their own length.
"""A consumer's v1 draft declaration (its skeleton at 73772a1), the input of the ownerdag acceptance test.

Private names are neutralized; see ``test_the_v1_draft_declaration_is_read_and_judged_before_its_code_exists``.
"""

from __future__ import annotations

from typing import Final

#: The draft dependencies.toml, byte for byte.
DEPENDENCIES_TOML: Final = r"""# Who may depend on what (D63). Versions live in pyproject.toml / Cargo.toml and their locks; this file names
# only permission. Paths are layout.toml rows; a row here naming no layout row is refused. Every row says why.
# Python: a third-party or family package no row names is refused everywhere; a standard-library module is
# allowed unless a row restricts it. Rust: an external crate no row names is refused.

# ---------------------------------------------------------------------------------------------------------
# Python: internal layers
# ---------------------------------------------------------------------------------------------------------
[python.owners]
# The owner DAG: each top-level owner lists exactly the owners it may import (least privilege, no implied
# order). The table must be acyclic. Inside an owner, children import each other only along the edges its
# [python.siblings.<owner>] table declares (default: none); what two siblings share otherwise moves to their parent or to contracts (D69).
# A child may import its parent; a parent never imports its children (D112 C6). Every sibling table lists ALL children,
# an empty list meaning no edge, so the table is also the closed list of the owner's children.
contracts = []                                   # the dependency-free leaf every layer talks through (D13)
models = ["contracts"]                           # declares physics, laws, signals, geometry (D22)
compile = ["contracts", "models"]                # lowers declarations to IR; transforms only declare (D38, D107)
runtime = ["contracts", "models", "compile"]     # executes IR: one entry, native or external (D111)
presentation = ["contracts", "models"]           # generic: results -> display units, view descriptions, reports
ingest = ["contracts", "models"]                 # generic input boundary: foreign inputs -> typed objects (D71)
applications = ["contracts", "models", "compile", "runtime", "presentation", "ingest"]   # the only domain knowledge composes everything below (D71, D106)
benchmarks = ["contracts", "models", "compile", "runtime", "presentation", "applications"]   # never parses vendor files: references arrive as result records (D71, D72)
agent = ["contracts", "models", "compile", "runtime", "presentation", "ingest", "applications", "benchmarks"]   # tools derive from the verb table + the owners' typed action entry points (D104 E1, D107)
cli = ["contracts", "models", "compile", "runtime", "presentation", "ingest", "applications", "benchmarks"]   # the thin entry point: parse, call a typed entry, render (D104 E1)

[python.siblings.applications]
# Edges BETWEEN the children of one owner (default: none). Applications follow product containment (D71):
# a part used by two or more applications is its own application (D47) and its users import it directly.
electric_machine = []
magnetic_component = []
power_converter = ["magnetic_component"]
drive_unit = ["electric_machine", "power_converter"]
vehicle = ["drive_unit"]

[python.siblings.compile]
# elaborate, transform and emit exchange only contracts IR; runtime/execution chains them (D112 C1).
# discretize, analyze_structure and assemble are Rust-owned children (no Python folder, D36); they join the ONE
# graph so their crate edges have Python edges to be a subset of (D121, D123).
elaborate = []
transform = []
emit = []
discretize = []
analyze_structure = []
assemble = ["discretize"]

[python.siblings."compile/transform"]
# transforms chain by declared pre/post conditions, never by import (D112 C2).
formulation = []
symmetry_reduction = []
dimension_reduction = []
coordinate_change = []
frequency_domain = []
linearization = []
sensitivity = []
model_order_reduction = []
asymptotic_limits = []
switching_averaging = []
coupling_simplification = []

[python.siblings."compile/emit"]
# real nesting of generated content only (D112 C4).
c_code = []
fmi = ["c_code"]
spice = []
jmag = []
aedt = []
femm = []
fluent = []
openfoam = []
plecs = ["c_code"]
matlab = []
simba = []
mapdl = []
lsdyna = []
smtlib = []

[python.siblings.presentation]
views = []
tables = []
reports = ["views", "tables"]

[python.siblings."models/geometry"]
# assembly composes construction trees; reconstruction fits emit the same tree (D77, D112 M1/M2); exchange writes it.
construction = []
assembly = ["construction"]
reconstruction = ["construction"]
exchange = ["construction"]

[python.siblings.contracts]
# generated holds the types built from schema; serialization and foreign_formats read them (D38, D108).
serialization = ["generated"]
foreign_formats = ["generated"]
generated = []

[python.siblings.models]
geometry = []
governing_equations = []
constitutive_relations = []
signal = []

[python.siblings.benchmarks]
accuracy = ["references"]   # verdicts read the reference rung (D30, D54)
references = []
performance = []
strategies = []

[python.importers]
# A child whose importers are narrower than its owner's: only these may import it (D72).
"contracts/foreign_formats" = ["compile/emit", "ingest", "runtime/external", "tests"]

[python.siblings.runtime]
# execution dispatches every problem class; outer classes go to nested_problems with execution passed in as the
# inner evaluator (recursion by callback, adds = control), so no child imports execution (D106, D111).
execution = ["nested_problems", "external", "result_cache"]
nested_problems = []
external = ["result_cache"]
result_cache = []

# ---------------------------------------------------------------------------------------------------------
# Python: third-party and family packages (refused unless listed)
# ---------------------------------------------------------------------------------------------------------
[python.packages]
numpy = { owners = ["*"], reason = "the array format of every contract and of the FFI buffers (D49)" }
scipy = { owners = ["src/product/benchmarks/references", "tests/unit"], load = "deferred", reason = "1.1-7.5 s import; analytic reference solutions (the top rung, D76) and independent checks; solves are Rust (D51)" }
"lab_commons.log" = { owners = ["*"], reason = "the one structured log (JSONL, OpenTelemetry names)" }
"lab_commons.hostenv" = { owners = ["tests"], reason = "tests isolate the family home via its HOME_ENV constant (monkeypatch) or home(Host()); src never reads env (D65, env-is-read-once)" }
"lab_commons.quantity" = { owners = ["src/product/contracts/generated", "src/product/contracts/serialization", "src/product/presentation"], reason = "the family unit door: values with units parsed once to SI, to_si/from_si for the IR codec incl. affine, gauge and dB, display conversion (D126 F1)" }
"lab_commons.viz" = { owners = ["src/product/presentation"], reason = "figure DESCRIPTIONS as data; presentation imports no plotting library (D64)" }
"lab_commons.viz.mpl" = { owners = ["src/product/cli"], load = "deferred", reason = "2.6 s import; the entry point picks the renderer" }
"lab_commons.viz.bokeh" = { owners = ["src/product/cli"], load = "deferred", reason = "8.8 s import; the entry point picks the renderer" }
"lab_commons.html" = { owners = ["src/product/presentation"], reason = "HTML reports" }
"lab_commons.graph_layout" = { owners = ["src/product/presentation/views", "src/product/compile/emit"], reason = "the one schematic placement and orthogonal routing engine (lab-commons pr/toolchain/graph-layout d9190d62); v1 adapters keep the circuit domain: component -> Node/Net, pins, symbols, ladder layout, vendor writers (D83, D112 R1)" }
"lab_commons.compute" = { owners = ["src/product/runtime"], reason = "the result store is compute.unit + compute.store (D125 M1); vendor presence/version checks are compute.presence (M2); parallel jobs; free-space floor (M7)" }
"lab_commons.outcomes" = { owners = ["src/product/runtime", "src/product/benchmarks"], reason = "every execution yields one outcomes Cell; action records are outcomes Records (D125 M3, D126)" }
"lab_commons.storage" = { owners = ["src/product/runtime/result_cache"], reason = "where output/store lives on this machine (D125 M7)" }
"lab_commons.headroom" = { owners = ["src/product/runtime/result_cache"], reason = "what the store may still write (D125 M7)" }
"lab_commons.objects" = { owners = ["src/product/runtime/result_cache"], reason = "Oracle objects named by `references.lock`: fetch by sha256 (refused unless locked), write-once verified upload; the one owner touching the remote, case pack lives here (lab-commons pr/toolchain/objects 580e44e1; D76, D86, D112 O2)" }
"lab_commons.launch" = { owners = ["src/product/runtime/external"], reason = "the one process-launch door (D125 M4)" }
"lab_commons.box" = { owners = ["src/product/runtime/external", "src/product/runtime/execution"], reason = "machine resource ledger: vendor license seats, local parallel runs (D125 M5)" }
"lab_commons.liveness" = { owners = ["src/product/runtime/external"], reason = "is a recorded job pid still that job (status/stop, D125 M6)" }
"lab_commons.proccpu" = { owners = ["src/product/runtime/external"], reason = "cpu-seconds of a vendor job tree (D125 M6)" }
"lab_commons.census" = { owners = ["src/product/runtime/external"], reason = "the live process census for status/stop (D125 M6)" }
"lab_commons.proc" = { owners = ["src/product/runtime"], reason = "memory, process trees, ending a process tree (D125 M6)" }
"lab_commons.hpc" = { owners = ["src/product/runtime"], reason = "cluster submission" }
"lab_commons.temp" = { owners = ["src/product/runtime"], reason = "the family temp tree (replaces tempfile)" }
"lab_commons.paths" = { owners = ["src/product/cli", "src/product/runtime"], reason = "the family path roots" }
"lab_commons.file_io" = { owners = ["src/product/cli", "src/product/runtime"], reason = "atomic file writes" }
"lab_commons.config" = { owners = ["src/product/cli"], reason = "machine facts (threads, cache limits, retention, user data roots, vendor homes) come from hosts-config through the family config, read at the entry point; v1 has no config/ root (D112)" }
"lab_commons.credentials" = { owners = ["src/product/runtime/external"], reason = "vendor licenses" }
"lab_commons.desktop" = { owners = ["src/product/runtime/external"], reason = "reading and operating vendor windows (D80, D83)" }
learn_lab = { owners = ["src/product/runtime/nested_problems"], reason = "fitting is an outer problem (D19, D61, D64 R1)" }
optimi_lab = { owners = ["src/product/runtime/nested_problems"], load = "deferred", reason = "9.7 s import (measured 2026-11-26, a family defect to fix); optimization AND sampling/sensitivity are outer problems (D19, D64 R1, D125)" }
numerics_lab = { owners = ["src/product/runtime/nested_problems"], reason = "basic numerical methods only, e.g. enclosure for certify (D83, D125); the Rust numerics crate is the crates' direct dependency (D79, D107)" }
ai_lab = { owners = ["src/product/benchmarks/strategies"], reason = "the AI-strategy campaign's spend and usage ledger; strategies call ai-lab inside optimizer-lab (D50)" }
winding_lab = { owners = ["src/product/applications/electric_machine"], reason = "the machine winding layout; its topology diagrams come from winding-lab itself (D52, D97)" }
gmsh = { owners = ["tests/unit"], reason = "a reference mesher only, in tests: GPLv2+ never enters shipped src; benchmarks/performance measures it live as a separate program via runtime/external/gmsh (D78, D86, D107)" }
OCP = { owners = ["src/product/models/geometry/exchange", "tests/unit"], load = "deferred", reason = "2.3-2.9 s import; STEP/CAD exchange, and the geometry kernel's test oracle (D52)" }
ezdxf = { owners = ["src/product/models/geometry/exchange"], load = "deferred", reason = "3.6 s import; DXF in and out is CAD exchange" }
openpyxl = { owners = ["src/product/presentation"], load = "deferred", reason = "2.5 s import; result tables to .xlsx in display units (convert/xlsx, D95); MIT" }
meshio = { owners = ["src/product/contracts/foreign_formats"], reason = "mesh syntax used by both ingest and emit lives once (a syntax with two or more users goes to foreign_formats, D107); adoption waits on the O8 round-trip measurement" }
PIL = { owners = ["src/product/models/geometry/reconstruction"], reason = "photos to geometry" }
cv2 = { owners = ["src/product/models/geometry/reconstruction"], load = "deferred", reason = "1.4 s import; photo and drawing to geometry" }
pdfminer = { owners = ["src/product/models/geometry/reconstruction"], load = "deferred", reason = "1.4 s import; vector paths of CAD-exported PDF drawings" }
sympy = { owners = ["src/product/compile/transform"], load = "deferred", reason = "4.9 s import; symbolic small-signal models (D51)" }
tomlkit = { owners = ["src/product/contracts/serialization", "migration/converters"], reason = "only serialization writes TOML (incl. the pack manifest.toml); ingest returns typed records" }
win32com = { owners = ["src/product/runtime/external"], reason = "COM automation of JMAG, FEMM, AEDT" }
pythoncom = { owners = ["src/product/runtime/external"], reason = "COM automation (pywin32)" }
pywintypes = { owners = ["src/product/runtime/external"], reason = "COM automation (pywin32)" }
aesim = { owners = ["src/product/runtime/external"], reason = "SIMBA's Python API (the simba extra, D104 P2)" }
pytest = { owners = ["tests", "migration/equivalence"], reason = "the test runner; migration has its own test root, archived with it (D44)" }
dev_lab = { owners = ["tests"], reason = "family test helpers: famtests.configrender, famtests.cratepin (toolchain family-bases)" }
hypothesis = { owners = ["tests"], reason = "property tests" }

# ---------------------------------------------------------------------------------------------------------
# Python: restricted standard-library modules ([] = nowhere)
# ---------------------------------------------------------------------------------------------------------
[python.stdlib]
hashlib = { owners = ["src/product/contracts", "src/product/runtime/result_cache"], reason = "one hashing rule: generated content_hash + the result cache (D61)" }
logging = { owners = [], reason = "logs go through lab_commons.log" }
tomllib = { owners = ["src/product/contracts/serialization", "tests", "migration/converters"], reason = "only serialization parses TOML; every other owner receives typed records" }
zipfile = { owners = ["src/product/contracts/foreign_formats", "src/product/runtime/result_cache", "src/product/runtime/external"], reason = "container syntax (FMU, vendor projects) once in foreign_formats; case pack in runtime/result_cache (D112 O2); vendor job archives" }
shutil = { owners = ["src/product/runtime/external", "src/product/runtime/result_cache"], reason = "vendor work directories and the cache store" }
tempfile = { owners = [], reason = "lab_commons.temp" }
importlib = { owners = ["src/product/cli", "src/product/contracts/serialization"], reason = "cli: the ONE declared deferred import -- dispatch imports only the chosen verb's entry, nouns are parsed from the verb-table data (D126); serialization: importlib.resources for packaged TOML" }
subprocess = { owners = [], reason = "programs are launched only through lab_commons.launch (D125 M4)" }
"os.system" = { owners = [], reason = "programs are launched only through lab_commons.launch (D125)" }
"os.popen" = { owners = [], reason = "programs are launched only through lab_commons.launch (D125)" }
_thread = { owners = [], reason = "parallel jobs go through lab_commons.compute" }
"builtins.open" = { owners = ["src/product/contracts/serialization", "src/product/contracts/foreign_formats", "src/product/runtime/external", "src/product/runtime/result_cache", "tests", "migration"], reason = "files are read and written only at the format boundaries and the store; everything else receives typed records" }
threading = { owners = [], reason = "parallel jobs go through lab_commons.compute" }
concurrent = { owners = [], reason = "parallel jobs go through lab_commons.compute" }
multiprocessing = { owners = [], reason = "parallel jobs go through lab_commons.compute" }
asyncio = { owners = [], reason = "parallel jobs go through lab_commons.compute" }
signal = { owners = [], reason = "cancellation goes through lab_commons.supervise" }
uuid = { owners = [], reason = "job ids are lab_commons.compute; result ids are content hashes" }
socket = { owners = ["src/product/runtime/external"], reason = "vendor servers" }
winreg = { owners = ["src/product/runtime/external"], reason = "locate ONLY: first-use detection that proposes explicit configuration for the user to confirm; runs never read it (D80, D107)" }
platform = { owners = [], reason = "vendor platform facts come from explicit configuration (D65)" }
ctypes = { owners = [], reason = "FFI is Rust's (D51)" }
mmap = { owners = [], reason = "FFI and shared memory are Rust's" }
pickle = { owners = [], reason = "not portable, executes on load; TOML/JSONL/npz only" }
secrets = { owners = [], reason = "no secrets in this repo" }
urllib = { owners = [], reason = "network only through family doors" }
"http.client" = { owners = [], reason = "network only through family doors" }
ftplib = { owners = [], reason = "network only through family doors" }
runpy = { owners = [], reason = "no code run by path" }
"os.environ" = { owners = [], reason = "explicit configuration files only (D65); src, rust and tests alike" }
"os.getenv" = { owners = [], reason = "explicit configuration files only (D65)" }
"os.putenv" = { owners = [], reason = "explicit configuration files only (D65)" }
"nt.environ" = { owners = [], reason = "explicit configuration files only (D65); the Windows spelling of os.environ" }
"posix.environ" = { owners = [], reason = "explicit configuration files only (D65)" }

# ---------------------------------------------------------------------------------------------------------
# Rust: crate graph and external crates
# ---------------------------------------------------------------------------------------------------------
# There is no [rust.crates] table (D121, D123): a crate lives at rust/crates/<owner>/<child>, the path of the Python
# owner it belongs to, and its Cargo dependencies must be a subset of the [python.owners] + [python.siblings.*] edges
# between those owners -- one graph, derived and checked. product_native (rust/pybind) is the one Python exit and
# may depend on every crate; its submodules derive from the crate paths.

[rust.external]
numerics = { crates = ["models_geometry", "compile_discretize", "compile_assemble", "runtime_execution", "models_signal", "models_constitutive_relations"], reason = "the family solver library, depended on directly (no door crate, D64); discretize: dense ops, condensation (D79); geometry: dual numbers and bit-reproducible transcendentals (D107)" }
rayon = { crates = ["models_geometry", "compile_discretize", "compile_assemble", "models_constitutive_relations", "runtime_execution"], reason = "the one data-parallel mechanism; thread count from configuration, reductions independent of it" }
robust = { crates = ["models_geometry", "compile_discretize"], reason = "exact geometric predicates (Shewchuk)" }
libm = { crates = ["models_geometry"], reason = "bit-identical math across platforms (rust-lang)" }
pyo3 = { crates = ["product_native", "contracts"], reason = "Python binding; moves with numpy (pins live in Cargo.toml)" }
numpy = { crates = ["product_native", "contracts"], reason = "numpy buffers; tracks pyo3's minor" }
ndarray = { crates = ["*"], reason = "the array type of generated IR records (ArrayD) and numpy's buffers; pyo3/numpy in contracts only behind its pyo3 feature (dev-lab irrust)" }
serde = { crates = ["contracts"], features = ["derive"], reason = "generated IR records derive (de)serialization (dev-lab irrust)" }
cc = { crates = ["runtime_external_jmag"], kind = "build", reason = "compiles the C++ shim (rust-lang)" }
serde_json = { crates = ["contracts"], dev_crates = ["*"], features = ["float_roundtrip"], reason = "generated IR record encoding in `contracts` (dev-lab irrust); every crate's tests read .jsonl goldens; float_roundtrip is mandatory (1-ulp misreads measured)" }
sha2 = { crates = ["contracts"], kind = "dev", reason = "cross-checks the generated content_hash against Python" }
tract-onnx = { crates = ["runtime_execution"], reason = "pure-Rust ONNX inference of learned field operators (U-Net/FNO measured 3e-7..9e-7 rel L2 vs torch f32); constitutive laws never go through ONNX (D82)" }
num-complex = { crates = ["compile_discretize", "compile_assemble", "runtime_execution", "models_constitutive_relations"], reason = "complex harmonic quantities; MIT/Apache (D99 recording correction)" }
libloading = { crates = ["runtime_external_c_compiler"], reason = "loads a compiled C-Script library in process (D85)" }
memmap2 = { crates = ["runtime_external_c_compiler"], reason = "buffers shared with the isolated host process (D85)" }
windows-sys = { crates = ["runtime_external_c_compiler"], reason = "named-event doorbell and PE section table for static-image checkpoints on Windows (D85)" }
libc = { crates = ["runtime_external_c_compiler"], reason = "the stable line only, never an alpha; futex doorbell and dl_iterate_phdr for static-image checkpoints on Linux (D85)" }
num-rational = { crates = ["models_geometry"], reason = "exact rational arithmetic for the certified NURBS offset (D79); MIT OR Apache-2.0" }
num-bigint = { crates = ["models_geometry"], reason = "arbitrary-precision integers under num-rational (D79); MIT OR Apache-2.0" }
faer = { crates = [], reason = "linear algebra is numerics-lab's" }

[rust.std]
# std items restricted by crate; anything unlisted is allowed. Tests may use std::fs.
"std::sync::Arc" = { crates = ["*"], reason = "shared read-only data, no side effect" }
"std::sync::atomic" = { crates = ["runtime_execution"], reason = "cancellation flags and progress counters" }
"std::sync::Mutex" = { crates = ["runtime_external_jmag", "runtime_external_c_compiler"], reason = "a DLL loads once per process; no shared mutable state elsewhere (D64)" }
"std::sync::RwLock" = { crates = [], reason = "no shared mutable state" }
"std::sync::OnceLock" = { crates = ["runtime_external_jmag"], reason = "the one process-wide jbdll handle; C-Script blocks load one copy per instance (D85); no global caches" }
"std::sync::LazyLock" = { crates = [], reason = "no global caches" }
"std::env" = { crates = [], reason = "explicit configuration only (D65)" }
"std::fs" = { crates = ["runtime_external_jmag", "runtime_external_c_compiler"], reason = "IO is Python's; tests read goldens" }
"std::process" = { crates = ["runtime_external_jmag", "runtime_external_c_compiler"], reason = "the guard process" }
"std::net" = { crates = [], reason = "no network" }
"std::thread" = { crates = ["runtime_execution"], reason = "real-time loop and co-simulation pacing only; parallel computation is rayon" }
unsafe = { crates = ["runtime_external_jmag", "runtime_external_jmag_guard", "runtime_external_c_compiler"], reason = "the JMAG jbdll FFI and the PLECS block ABI (D85); elsewhere only by receipt with a benchmark" }
'extern "C"' = { crates = ["runtime_external_jmag", "runtime_external_jmag_guard", "runtime_external_c_compiler"], reason = "the JMAG jbdll FFI and the PLECS block ABI (D85)" }
"""

#: The draft layout.toml, byte for byte.
LAYOUT_TOML: Final = r"""# The closed inventory of this checkout: every directory and the file formats it allows (dev-lab DECLARED-LAYOUT).
# No inheritance: every directory matches a row of its own; a directory no row matches is refused.

read_only = ["temp", "attic"]
scratch = "scratch/"
max_age = "3 d"
pruned_paths = [".claude/worktrees"]
# Tool caches under output/cache/<tool>/: each tool's private format, unjudged. oracle = the Oracle client's cache.
tool_caches = ["pytest", "ruff", "coverage", "hypothesis", "pyright", "oracle"]
# Vendor job trees under output/logs/<yy>/<mm>/<dd>/vendor/<program>/<job>/: the emitted model and scripts plus the
# program's own files, unjudged, written only by runtime/external/<program> (D95; dev-lab pr/toolchain/vendor-jobs ae88c990).
vendor_jobs = ["jmag", "aedt", "femm", "fluent", "openfoam", "plecs", "ngspice", "matlab", "simba", "mapdl", "lsdyna", "freecad", "gmsh", "z3", "c_compiler"]   # equals the runtime/external children (architecture test)

[layout]
"." = [
  "pyproject.toml", "uv.lock", "rust-toolchain.toml", "freeze.toml", "layout.toml", "dependencies.toml",
  "AGENTS.md", "CLAUDE.md", "README.md", ".gitignore", ".gitattributes",
]

# --- agent and editor configuration
".vscode" = ["settings.json"]
".claude" = ["settings.json", "settings.local.json", "automode.json"]
".claude/hooks" = ["deny-commands.js", "venv_resolver.js", "py.js", "deny-rules.json", "native_session.json"]
".claude/memory" = []
".claude/memory/[0-9][0-9][0-9][0-9]" = []
".claude/memory/[0-9][0-9][0-9][0-9]/[0-9][0-9]" = []
".claude/memory/[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]" = [".md"]
".codex" = []
".codex/rules" = ["family-doors.rules", "family-denies.rules"]

# --- docs: one cross-owner map; owner responsibilities live in their __init__ docstrings (pdoc)
"docs-src" = ["index.md", "architecture.md"]

# --- src: Python-owned stages only (a Rust-owned stage has no Python folder)
"src" = []
"src/product" = [".py", "py.typed"]
"src/product/contracts" = [".py"]
"src/product/contracts/schema" = [".toml"]
"src/product/contracts/generated" = [".py"]          # types generated from contracts/schema at install/build time, never committed (D38, D104)
"src/product/contracts/quantities" = [".toml"]
"src/product/contracts/serialization" = [".py"]     # our files <-> typed objects: schema checks, units -> SI, base variants
"src/product/contracts/foreign_formats" = [".py"]   # foreign file syntax both ways (file <-> format tree), named by FORMAT; no physics
"src/product/contracts/foreign_formats/c_code" = [".py"]   # C expression syntax shared by emit c_code, simba, matlab (D107 rule, D112)
"src/product/contracts/foreign_formats/jmag" = [".py"]
"src/product/contracts/foreign_formats/aedt" = [".py"]
"src/product/contracts/foreign_formats/femm" = [".py"]
"src/product/contracts/foreign_formats/fluent" = [".py"]
"src/product/contracts/foreign_formats/openfoam" = [".py"]
"src/product/contracts/foreign_formats/plecs" = [".py"]
"src/product/contracts/foreign_formats/spice" = [".py"]
"src/product/contracts/foreign_formats/matlab" = [".py"]
"src/product/contracts/foreign_formats/simba" = [".py"]
"src/product/contracts/foreign_formats/mapdl" = [".py"]
"src/product/contracts/foreign_formats/lsdyna" = [".py"]
"src/product/contracts/foreign_formats/fmi" = [".py"]
"src/product/models" = [".py"]
"src/product/models/governing_equations" = [".py"]
"src/product/models/governing_equations/electromagnetism" = [".py"]
"src/product/models/governing_equations/solid_mechanics" = [".py"]
"src/product/models/governing_equations/fluid_mechanics" = [".py"]
"src/product/models/governing_equations/heat_transfer" = [".py"]
"src/product/models/governing_equations/species_transport" = [".py"]
"src/product/models/governing_equations/entity_flow" = [".py"]
"src/product/models/constitutive_relations" = [".py"]
"src/product/models/constitutive_relations/electromagnetism" = [".py"]
"src/product/models/constitutive_relations/solid_mechanics" = [".py"]
"src/product/models/constitutive_relations/fluid_mechanics" = [".py"]
"src/product/models/constitutive_relations/heat_transfer" = [".py"]
"src/product/models/constitutive_relations/species_transport" = [".py"]
"src/product/models/constitutive_relations/entity_flow" = [".py"]
"src/product/models/constitutive_relations/coupled" = [".py"]
"src/product/models/signal" = [".py"]
"src/product/models/geometry" = [".py"]
"src/product/models/geometry/assembly" = [".py"]      # declares the recursive assembly tree: templates -> subtrees, within, frames, members, count relations (D101-D103, D112)
"src/product/models/geometry/construction" = [".py"]
"src/product/models/geometry/reconstruction" = [".py"]
"src/product/models/geometry/exchange" = [".py"]
"src/product/compile" = [".py"]
"src/product/compile/elaborate" = [".py"]
"src/product/compile/transform" = [".py"]
"src/product/compile/transform/asymptotic_limits" = [".py"]
"src/product/compile/transform/formulation" = [".py"]
"src/product/compile/transform/coordinate_change" = [".py"]
"src/product/compile/transform/dimension_reduction" = [".py"]
"src/product/compile/transform/symmetry_reduction" = [".py"]
"src/product/compile/transform/frequency_domain" = [".py"]
"src/product/compile/transform/linearization" = [".py"]
"src/product/compile/transform/switching_averaging" = [".py"]
"src/product/compile/transform/sensitivity" = [".py"]
"src/product/compile/transform/model_order_reduction" = [".py"]
"src/product/compile/transform/coupling_simplification" = [".py"]
"src/product/compile/emit" = [".py"]
"src/product/compile/emit/c_code" = [".py"]
"src/product/compile/emit/fmi" = [".py"]
"src/product/compile/emit/spice" = [".py"]
"src/product/compile/emit/jmag" = [".py"]
"src/product/compile/emit/aedt" = [".py"]
"src/product/compile/emit/femm" = [".py"]
"src/product/compile/emit/fluent" = [".py"]
"src/product/compile/emit/openfoam" = [".py"]
"src/product/compile/emit/plecs" = [".py"]
"src/product/compile/emit/matlab" = [".py"]
"src/product/compile/emit/simba" = [".py"]
"src/product/compile/emit/mapdl" = [".py"]
"src/product/compile/emit/lsdyna" = [".py"]
"src/product/compile/emit/smtlib" = [".py"]          # stability certificates as SMT-LIB2 for external solvers (D83)
"src/product/runtime" = [".py"]
"src/product/runtime/execution" = [".py"]           # the one entry that executes any problem; passes itself to nested_problems as the inner evaluator
"src/product/runtime/nested_problems" = [".py"]
"src/product/runtime/external" = [".py"]
"src/product/runtime/external/jmag" = [".py"]
"src/product/runtime/external/aedt" = [".py"]
"src/product/runtime/external/femm" = [".py"]
"src/product/runtime/external/fluent" = [".py"]
"src/product/runtime/external/openfoam" = [".py"]
"src/product/runtime/external/plecs" = [".py"]
"src/product/runtime/external/ngspice" = [".py"]
"src/product/runtime/external/matlab" = [".py"]
"src/product/runtime/external/simba" = [".py"]
"src/product/runtime/external/mapdl" = [".py"]
"src/product/runtime/external/lsdyna" = [".py"]
"src/product/runtime/external/freecad" = [".py"]     # runs FreeCAD (timed STEP open); its bars live in benchmarks
"src/product/runtime/external/gmsh" = [".py"]        # gmsh as a separate program: live reference timings (D107)
"src/product/runtime/external/z3" = [".py"]          # SMT solver that re-checks certify certificates (D107)
"src/product/runtime/external/c_compiler" = [".py"]  # trust gate, include confinement, compile user C (C-Script, charts); libraries cached by content (D85)
"src/product/runtime/result_cache" = [".py"]
"src/product/applications" = [".py"]
"src/product/applications/electric_machine" = [".py"]
"src/product/applications/electric_machine/winding" = [".py"]         # layout, connection, cage, parallel paths (D97, D105 R2)
"src/product/applications/electric_machine/manufacturing" = [".py"]   # hairpin process, magnetization step (D105 R2); template fitting itself is models/geometry/reconstruction (D112 M2)
"src/product/applications/*/schema" = [".toml"]                         # each application's design schema + layer-2 terms (D105 R1)
"src/product/applications/magnetic_component" = [".py"]
"src/product/applications/power_converter" = [".py"]
"src/product/applications/drive_unit" = [".py"]
"src/product/applications/vehicle" = [".py"]
"src/product/applications/*/templates" = [".toml"]
"src/product/benchmarks" = [".py"]
"src/product/benchmarks/references" = [".py", ".toml"]
"src/product/benchmarks/accuracy" = [".py"]
"src/product/benchmarks/performance" = [".py"]
"src/product/benchmarks/strategies" = [".py"]        # the AI-strategy campaign: search strategies measured at equal budget (D50, D100)
"src/product/presentation" = [".py"]
"src/product/presentation/views" = [".py"]     # result schema -> viz descriptions, schematics, animation frames (D112)
"src/product/presentation/reports" = [".py"]   # report documents assembled from application report_contents (D105 R8, D112)
"src/product/presentation/tables" = [".py"]    # csv / xlsx in display units (D95, D112)
"src/product/ingest" = [".py"]                       # foreign inputs -> typed objects; no file writes, no vendor runs (D71)
"src/product/ingest/jmag" = [".py"]
"src/product/ingest/aedt" = [".py"]
"src/product/ingest/femm" = [".py"]
"src/product/ingest/fluent" = [".py"]
"src/product/ingest/openfoam" = [".py"]
"src/product/ingest/plecs" = [".py"]
"src/product/ingest/spice" = [".py"]
"src/product/ingest/matlab" = [".py"]
"src/product/ingest/simba" = [".py"]
"src/product/ingest/mapdl" = [".py"]
"src/product/ingest/lsdyna" = [".py"]
"src/product/agent" = [".py"]
"src/product/cli" = [".py"]

# --- rust: the crate tree MIRRORS the owner tree (D121, D123): rust/crates/<owner>/<child> is the path of the
# Python owner it belongs to; package = the path joined by underscores; module folders are declared as each crate migrates
"rust" = ["Cargo.toml", "Cargo.lock"]
"rust/crates" = []
"rust/crates/contracts" = ["Cargo.toml", "build.rs"]   # types generated from contracts/schema into OUT_DIR, incl. the co-simulation participant interface (D123)
"rust/crates/models" = []
"rust/crates/models/geometry" = ["Cargo.toml"]
"rust/crates/models/constitutive_relations" = ["Cargo.toml"]
"rust/crates/models/signal" = ["Cargo.toml"]                  # causal-block evaluation (D51)
"rust/crates/compile" = []
"rust/crates/compile/discretize" = ["Cargo.toml"]
"rust/crates/compile/analyze_structure" = ["Cargo.toml"]
"rust/crates/compile/assemble" = ["Cargo.toml"]
"rust/crates/runtime" = []
"rust/crates/runtime/execution" = ["Cargo.toml"]              # the per-problem half of runtime/execution (D38, D123)
"rust/crates/runtime/external" = []
"rust/crates/runtime/external/jmag" = ["Cargo.toml", "build.rs"]   # build.rs compiles the C++ shim (cc)
"rust/crates/runtime/external/jmag/shim" = [".cpp", ".h"]
"rust/crates/runtime/external/jmag/guard" = ["Cargo.toml"]     # the jbdll guard proxy DLL: its own cdylib crate (D99, D123)
"rust/crates/runtime/external/jmag/guard/src" = [".rs"]
"rust/crates/runtime/external/c_compiler" = ["Cargo.toml"]     # loads and calls compiled C-Script blocks (PLECS block ABI); in-process or isolated (D85, D123)
"rust/crates/runtime/external/c_compiler/src/bin" = [".rs"]    # the isolated host process
"rust/crates/contracts/src" = [".rs"]
"rust/crates/contracts/tests" = [".rs"]
"rust/crates/*/*/src" = [".rs"]
"rust/crates/*/*/tests" = [".rs"]
"rust/crates/runtime/external/*/src" = [".rs"]
"rust/crates/runtime/external/*/tests" = [".rs"]
"rust/crates/models/constitutive_relations/src/electromagnetism" = [".rs"]
"rust/crates/models/constitutive_relations/src/solid_mechanics" = [".rs"]
"rust/crates/models/constitutive_relations/src/fluid_mechanics" = [".rs"]
"rust/crates/models/constitutive_relations/src/heat_transfer" = [".rs"]
"rust/crates/models/constitutive_relations/src/species_transport" = [".rs"]
"rust/crates/models/constitutive_relations/src/entity_flow" = [".rs"]
"rust/crates/models/constitutive_relations/src/coupled" = [".rs"]
"rust/crates/models/geometry/src/coordinate_systems" = [".rs"]
"rust/crates/models/geometry/src/construction" = [".rs"]       # evaluates construction trees declared in Python (D52)
"rust/crates/models/geometry/src/queries" = [".rs"]
"rust/crates/models/geometry/src/assembly" = [".rs"]            # flattens the recursive assembly tree (D101-D103, D107)
"rust/crates/models/geometry/src/reconstruction" = [".rs"]      # exact sections and fits from measured sources (D107)
"rust/crates/compile/discretize/src/carriers" = [".rs"]
"rust/crates/compile/discretize/src/carriers/mesh" = [".rs"]
"rust/crates/compile/discretize/src/carriers/mesh/planar" = [".rs"]
"rust/crates/compile/discretize/src/carriers/mesh/volume" = [".rs"]
"rust/crates/compile/discretize/src/carriers/mesh/operators" = [".rs"]
"rust/crates/compile/discretize/src/carriers/spline_patch" = [".rs"]
"rust/crates/compile/discretize/src/carriers/point_cloud" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/lagrange" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/nedelec" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/raviart_thomas" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/discontinuous" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/bspline" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/modal" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/virtual_element" = [".rs"]
"rust/crates/compile/discretize/src/function_spaces/neural" = [".rs"]
"rust/crates/compile/discretize/src/quadrature" = [".rs"]
"rust/crates/compile/discretize/src/weighted_residuals" = [".rs"]
"rust/crates/compile/discretize/src/weighted_residuals/galerkin" = [".rs"]
"rust/crates/compile/discretize/src/weighted_residuals/collocation" = [".rs"]
"rust/crates/compile/discretize/src/weighted_residuals/finite_volume" = [".rs"]
"rust/crates/compile/discretize/src/interface_conditions" = [".rs"]
"rust/crates/compile/analyze_structure/src/equation_structure" = [".rs"]
"rust/crates/compile/analyze_structure/src/causality" = [".rs"]
"rust/crates/compile/analyze_structure/src/switching_modes" = [".rs"]
"rust/crates/compile/analyze_structure/src/coupling_partition" = [".rs"]
"rust/crates/compile/assemble/src/dof_layout" = [".rs"]
"rust/crates/compile/assemble/src/kernels" = [".rs"]
"rust/crates/compile/assemble/src/kernels/terms" = [".rs"]      # domain-free weak-form terms; a statement is a sum of terms (D28, D107)
"rust/crates/compile/assemble/src/kernels/integral" = [".rs"]   # integral-statement kernels: Green's functions (Biot-Savart), BEM (D107)
"rust/crates/compile/assemble/src/kernels/network" = [".rs"]    # 0-D graph stamping: MNA branches and ports (D107)
"rust/crates/compile/assemble/src/output_functionals" = [".rs"]
"rust/crates/compile/assemble/src/back_mapping" = [".rs"]
"rust/crates/models/signal/src/graph" = [".rs"]
"rust/crates/models/signal/src/blocks" = [".rs"]
"rust/crates/models/signal/src/state_charts" = [".rs"]
"rust/crates/models/signal/src/control_laws" = [".rs"]
"rust/crates/models/signal/src/observers" = [".rs"]
"rust/crates/models/signal/src/modulation" = [".rs"]
"rust/crates/models/signal/src/commutation" = [".rs"]
"rust/crates/models/signal/src/transforms" = [".rs"]
"rust/crates/models/signal/src/foreign_blocks" = [".rs"]
"rust/crates/runtime/execution/src/problem_kinds" = [".rs"]       # one driver per problem kind (stationary, evolution, eigen, periodic_steady_state) for any carrier x space x weighting (D107, D110)
"rust/crates/runtime/execution/src/initialization" = [".rs"]
"rust/crates/runtime/execution/src/time_stepping" = [".rs"]
"rust/crates/runtime/execution/src/events" = [".rs"]
"rust/crates/runtime/execution/src/state_history" = [".rs"]
"rust/crates/runtime/execution/src/coupling_iteration" = [".rs"]
"rust/crates/runtime/execution/src/structure_change" = [".rs"]
"rust/crates/runtime/execution/src/real_time" = [".rs"]
"rust/pybind" = []
"rust/pybind/product_native" = ["Cargo.toml", "pyproject.toml"]
"rust/pybind/product_native/src" = [".rs"]

# --- tests: kind by directory; recorded data lives in Oracle (baselines.lock)
"tests" = ["conftest.py", "baselines.lock"]
"tests/unit" = { mirror = "src/product", allow = [".py"] }
"tests/architecture" = [".py"]
"tests/cases" = [".py"]                          # the one generic runner: every case x every applicable solver/variant

# --- data (D58, D59): curated, small, text data reviewed and frozen in git; large/binary/raw lives in Oracle
"data" = []
"data/cases" = { mirror = "src/product/applications", allow = [], depth = 1, extra = ["verification"] }
# one engineering object = one case (D89, D90); one row per application so verification's closed theory list holds (D108)
"data/cases/electric_machine/*" = ["case.toml", "evidence.toml", "references.lock", "README.md"]
"data/cases/magnetic_component/*" = ["case.toml", "evidence.toml", "references.lock", "README.md"]
"data/cases/power_converter/*" = ["case.toml", "evidence.toml", "references.lock", "README.md"]
"data/cases/drive_unit/*" = ["case.toml", "evidence.toml", "references.lock", "README.md"]
"data/cases/vehicle/*" = ["case.toml", "evidence.toml", "references.lock", "README.md"]
"data/cases/power_converter/*/code" = [".c", ".h"]        # controller source (C-Script) archived with the case, hashed into the closure (D111)
"data/cases/drive_unit/*/code" = [".c", ".h"]             # controller source (C-Script) archived with the case (D111)
"data/cases/verification" = { mirror = "src/product/models/governing_equations", allow = [], depth = 1, extra = ["coupled", "signal"] }   # circuits go by physics (D110); structure-acoustic coupling in coupled, pure acoustics in fluid_mechanics (D104)
"data/cases/verification/*/*" = ["case.toml", "evidence.toml", "references.lock", "README.md"]
"data/cases/verification/signal/*/code" = [".c", ".h"]   # control-only problems with C-Script source (D111)
"data/standards" = []
"data/standards/iec" = []                          # bodies are a closed list: a new body needs a receipt (D60)
"data/standards/iso" = []
"data/standards/unece" = []
"data/standards/gb" = []
"data/standards/en" = []
"data/standards/*/*" = [".toml"]                  # <number>/<part>.toml, filed under the ORIGINATING body; adoption and edition read go in each citation
"data/materials" = []
"data/materials/*" = [".toml"]                    # <family>: steel, ferrite, ndfeb, smco, copper, insulation, ... (D105)
"data/applications" = { mirror = "src/product/applications", allow = [".toml"], depth = 1 }   # data an application owns and many cases cite (e.g. electric_machine power-scaling laws, factory capability) (D105, D108)
"data/vendor_parts" = []
"data/vendor_parts/*" = [".toml"]                 # <part kind>: magnetic_core, conductor, power_semiconductor, ...; one file per vendor source, vendor is a field (D59, D105)

# --- attic: archived code, read-only; v1 starts empty and carries none of the old attic (D118, D123)
"attic" = ["*"]
"attic/*" = ["*"]

# --- migration: temporary, archived in one commit when the migration completes
"migration" = ["README.md", "baselines.lock"]
"migration/equivalence" = [".py"]
"migration/converters" = [".py"]
"migration/maps" = [".toml"]

# --- untracked roots
"output" = []
# Four roles (D95): RECORDS (what happened, .jsonl only), EXPORTS (report, convert/<format>, pack), VENDOR JOBS, and
# the ONE result store (its row below). Results are stored once; a record cites their hashes.
# Only v1's own actions are listed: the dated levels and the family kinds (verify, coverage, durations, ...) come
# from dev-lab and are never repeated here.
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/run" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/explore" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/optimize" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/fit" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/certify" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/judge" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/compare" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/agent" = [".jsonl"]    # the agent's decision ledger (D112)
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/config" = [".jsonl"]   # config locate proposals and confirmations (D112)
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/report" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/report/*" = [".jsonl", ".html", ".md", ".svg", ".png", ".gif"]   # one <HH-MM-SS> folder per report (lab_commons run_output_dir)
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert" = [".jsonl"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/csv" = [".csv"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/xlsx" = [".xlsx"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/dxf" = [".dxf"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/step" = [".step"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/c_code" = [".zip"]    # generated C is code, so it leaves as one archive (no single-letter folders, D109)
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/fmi" = [".fmu"]
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/matlab_code" = [".zip"]   # generated MATLAB .m scripts (e.g. descriptor models) leave as one archive (D104, D107)
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/convert/smtlib" = [".smt2"]  # certificates as SMT-LIB2, re-checked by runtime/external/z3 (D107)
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/pack" = [".jsonl", ".zip"]    # manifest.toml inside the zip; client delivery is a pack option (--for client)
"output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/vendor" = [".jsonl"]          # vendor operation records; job trees below come with the vendor_jobs exemption
"output/cache" = []
"output/store" = [".npz", ".onnx", ".dll", ".so", ".dylib", ".jsonl"]   # THE result store (not a cache): input hash + producer identity, per stage; compiled C-Script libraries are a stage (D61, D71, D78, D85, D107)
"scratch" = ["*"]
"scratch/*" = ["*"]
"""

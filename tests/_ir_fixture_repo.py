# ruff: noqa: E501 -- the embedded files are byte-for-byte inputs; their lines keep their own length.
"""The IR fixture repo, built from code: the worked example of ``docs-src/dev/ir-schema.md``.

A fake consumer repo the IR tests read as INPUT; :func:`build` writes it under a test's ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

#: Every file of the fixture repo: its POSIX path relative to the repo root -> its exact text.
FILES: Final[dict[str, str]] = {
    'input_widget.toml': r"""# Boundary input: units here, absolute SI after the codec.
id = "w-001"
finish = "painted"
mass = "250 g"
operating_temperature = "85 degC"
ambient_pressure = "1 atm"
seal_pressure = "2 bar"
""",
    'ir/drafts.toml': r"""# The draft-schema grammar admitted as metadata (irmodel Part A, a consumer's draft-grammar request):
# defaults of any type, default_from, multi-key unique_by, one_of/requires, foreign:/rest, string/array/fill,
# nonempty and unit-carrying bounds. Declared as module `drafts` only by tests/test_dev_ir_drafts.py.

[enum.Generator]
values = ["lap", "wave"]

[record.Connection]
doc = "Exactly one form: a library path, a generator (with its parameters) or explicit paths."
string = "library"
one_of = ["library", "generator", "paths"]
[record.Connection.field.library]
type = "str"
optional = true
[record.Connection.field.generator]
type = "enum:Generator"
optional = true
[record.Connection.field.parameters]
type = "record:Parameters"
optional = true
requires = "generator"
[record.Connection.field.paths]
type = "list:record:Path"
optional = true
nonempty = true

[record.Parameters]
doc = "Typed counts; every other key is the generator package's own."
rest = "foreign:coil_pkg.connection"
[record.Parameters.field.pole_count]
type = "int"
optional = true
minimum = 2
[record.Parameters.field.hidden]
type = "list:int"
optional = true
default = [16, 16]

[record.Path]
doc = "One port's cells."
[record.Path.field.name]
type = "str"
[record.Path.field.cells]
type = "list:int"
nonempty = true

[record.Point]
doc = "A 2-D point, written [x, y]."
array = ["x_axis", "y_axis"]
[record.Point.field.x_axis]
type = "float"
quantity = "length"
minimum = "-0.5 m"
maximum = "500 mm"
[record.Point.field.y_axis]
type = "float"
quantity = "length"

[record.Flare]
doc = "A bare number fills both arms."
fill = ["start", "end"]
[record.Flare.field.start]
type = "float"
minimum = 0
maximum = 1
[record.Flare.field.end]
type = "float"

[record.Isogeometric]
doc = "Facets one method reads."
[record.Isogeometric.field.continuity]
type = "int"
optional = true
default_from = { facet = "space.order", offset = -1 }
[record.Isogeometric.field.axis]
type = "list:float"
optional = true
default = [0.0, 0.0, 1.0]
[record.Isogeometric.field.lead]
type = "float"
quantity = "length"
optional = true
default = "5 mm"
[record.Isogeometric.field.flare]
type = "record:Flare"
optional = true
default = { start = 0.25, end = 0.5 }

[record.FieldReference]
doc = "One stored field per cell per rung."
[record.FieldReference.field.selection]
type = "list:str"
[record.FieldReference.field.refinement_factor]
type = "int"
optional = true
[record.FieldReference.field.status]
type = "foreign:lab_commons.outcomes.Status"

[record.StageRetention]
doc = "One stage's retention, keyed by an enum."
[record.StageRetention.field.stage]
type = "enum:Generator"
[record.StageRetention.field.days]
type = "int"

[record.Result]
doc = "Fields keyed by the (selection, refinement_factor) tuple."
[record.Result.field.fields]
type = "list:record:FieldReference"
unique_by = ["selection", "refinement_factor"]
[record.Result.field.stages]
type = "list:record:StageRetention"
unique_by = "stage"
optional = true
[record.Result.field.connection]
type = "record:Connection"
optional = true
""",
    'ir/quantities.toml': r"""# dimension = exponents of M L T I Theta N J.
[quantity.mass]
unit = "kg"
dimension = "1 0 0 0 0 0 0"
[quantity.length]
unit = "m"
dimension = "0 1 0 0 0 0 0"
[quantity.time]
unit = "s"
dimension = "0 0 1 0 0 0 0"
[quantity.temperature]
unit = "K"
dimension = "0 0 0 0 1 0 0"
[quantity.pressure]
unit = "Pa"
dimension = "1 -1 -2 0 0 0 0"
[quantity.sound_pressure]
unit = "Pa"
dimension = "1 -1 -2 0 0 0 0"
db_reference = 2e-5
db_scale = 20
[quantity.force]
unit = "N"
dimension = "1 1 -2 0 0 0 0"
[quantity.velocity]
unit = "m/s"
dimension = "0 1 -1 0 0 0 0"
[quantity.voltage]
unit = "V"
dimension = "1 2 -3 -1 0 0 0"
[quantity.current]
unit = "A"
dimension = "0 0 0 1 0 0 0"

[port_domain.electrical]
effort = "voltage"
flow = "current"
[port_domain.translational]
effort = "force"
flow = "velocity"

# value: a number, or an expression over numbers, pi and e (+ - * / **); unit: coherent SI ("1": dimensionless).
[constant.mu0]
value = "4e-7 * pi"
unit = "H/m"
citation = "pre-2019 SI definition of the ampere (CGPM 1948); FEMM and JMAG both hard-code it"
reason = "the exact pre-2019 value, not CODATA 2018's measured 1.25663706212e-6: pointwise FEMM/JMAG agreement"
[constant.boltzmann]
value = 1.380649e-23
unit = "J/K"
citation = "SI Brochure, 9th edition (BIPM 2019), Table 1"
reason = "exact by the 2019 SI definition"
[constant.turns_ratio]
value = 2
unit = "1"
citation = "fixture: a dimensionless constant"
reason = "exercises the dimensionless unit"
""",
    'ir/samples.toml': r"""[dim.n]
min = 1

[record.Sample]
doc = "A measured trace taken from one widget."
[record.Sample.field.widget]
type = "id:widgets.Widget"
[record.Sample.field.label]
type = "str"
[record.Sample.field.calibrated]
type = "bool"
[record.Sample.field.count]
type = "int"
[record.Sample.field.gain]
type = "complex"
[record.Sample.field.time]
type = "array"
dtype = "float64"
shape = ["n"]
quantity = "time"
[record.Sample.field.position]
type = "array"
dtype = "float64"
shape = ["n", 3]
quantity = "length"
doc = "Cartesian position at each time step."
[record.Sample.field.tags]
type = "list:str"
[record.Sample.field.level]
type = "float"
quantity = "sound_pressure"
optional = true
[record.Sample.field.source]
type = "record:widgets.Widget"
optional = true

[record.Batch]
doc = "Samples and the widgets they came from; hits per sample in CSR form."
[record.Batch.field.widgets]
type = "list:record:widgets.Widget"
unique_by = "id"
[record.Batch.field.samples]
type = "list:record:Sample"
[record.Batch.field.hit_offsets]
type = "array"
dtype = "int64"
shape = ["m"]
csr_values = "hit_times"
[record.Batch.field.hit_times]
type = "array"
dtype = "float64"
shape = ["k"]
quantity = "time"
""",
    'ir/VERSION': '1.0.0\n',
    'ir/widgets.toml': r"""[enum.Finish]
values = ["raw", "painted", "anodized"]

[record.Widget]
doc = "One manufactured widget."
[record.Widget.field.id]
type = "id:Widget"
doc = "Stable identity of this widget."
[record.Widget.field.finish]
type = "enum:Finish"
[record.Widget.field.mass]
type = "float"
quantity = "mass"
[record.Widget.field.operating_temperature]
type = "float"
quantity = "temperature"
optional = true
doc = "Absent when the widget has no rated temperature."
[record.Widget.field.ambient_pressure]
type = "float"
quantity = "pressure"
[record.Widget.field.seal_pressure]
type = "float"
quantity = "pressure"
gauge_reference = "ambient_pressure"
doc = "Gauge at the boundary, absolute inside."
""",
    'pyproject.toml': r"""# Illustrative consumer declaration: the worked example of docs-src/dev/ir-schema.md.
[build-system]
requires = ["hatchling", "dev-lab"]
build-backend = "hatchling.build"

[project]
name = "sample-pkg"
version = "0.0.0"

[tool.hatch.build.targets.wheel]
packages = ["src/sample_pkg"]

[tool.hatch.build.hooks.ir-schema]

[tool.dev_lab.ir_schema]
version_file = "ir/VERSION"
package = "sample_pkg"
package_dir = "src/sample_pkg"
quantities = "ir/quantities.toml"
migrations = "sample_pkg.ir_migrations"
boundary = "sample_units"

[tool.dev_lab.ir_schema.modules]
widgets = "ir/widgets.toml"
samples = "ir/samples.toml"
""",
    'src/sample_units.py': r'''"""The fixture consumer's ONE unit boundary: the generated codec delegates every unit conversion here.

A consumer declares it as ``boundary = "<module>"`` in ``[tool.dev_lab.ir_schema]``. This is the only module that
reads a unit -- affine (degC), gauge and logarithmic (dB) included -- so the generated code holds SI values and does
no unit arithmetic. *reference* is what the codec reads from the schema: for ``dB`` the catalogue's
``(db_reference, db_scale)``; for a gauge field the absolute SI value of its ``gauge_reference`` field.
"""

from __future__ import annotations

import numpy as np
import pint

UREG = pint.get_application_registry()
_LOGARITHMIC = 'dB'


def to_si(magnitude: object, unit: str, si_unit: str, reference: object = None) -> object:
    """*magnitude* in *unit* as an absolute *si_unit* magnitude; raises when *unit* does not convert."""
    if unit == _LOGARITHMIC:
        if not isinstance(reference, tuple):
            msg = f'{si_unit} declares no dB reference'
            raise ValueError(msg)
        level, scale = reference
        return level * np.power(10.0, np.asarray(magnitude) / scale)
    absolute = UREG.Quantity(magnitude, unit).to(si_unit).magnitude
    return absolute + reference if isinstance(reference, float) else absolute


def from_si(magnitude: object, si_unit: str, unit: str, reference: object = None) -> object:
    """An absolute *si_unit* *magnitude* in the display *unit* (gauge above *reference*, or dB against it)."""
    if unit == _LOGARITHMIC:
        level, scale = reference
        return scale * np.log10(np.asarray(magnitude) / level)
    gauge = magnitude - reference if isinstance(reference, float) else magnitude
    return UREG.Quantity(gauge, si_unit).to(unit).magnitude
''',
}


def build(dest: Path) -> Path:
    """Write the fixture repo at *dest* (created) and return it."""
    for rel, text in FILES.items():
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
    return dest


#: A self-referencing record (D643): an optional parent and a list of children reach the record itself.
NODE: Final[str] = """
[record.Node]
doc = "One node of a tree."
[record.Node.field.label]
type = "str"
[record.Node.field.parent]
type = "record:Node"
optional = true
[record.Node.field.children]
type = "list:record:Node"
"""


def add_node(root: Path) -> Path:
    """Append :data:`NODE` to the fixture's ``samples`` module and return *root*."""
    with (root / 'ir' / 'samples.toml').open('a', encoding='utf-8', newline='\n') as handle:
        handle.write(NODE)
    return root

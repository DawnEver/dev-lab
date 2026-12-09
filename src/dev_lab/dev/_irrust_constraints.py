"""A GENERATED RUST RECORD'S CONSTRAINT ENFORCEMENT: each constraint key as a ``validate()`` line, and its runtime.

The Rust twin of the Python runtime's ``_constrain`` (:mod:`dev_lab.dev._ir_runtime`): the same keys, in the same
order, refused with the same ``<path>: expected <x>, got <y>`` text. :data:`CONSTRAINTS_RS` is appended inside
``pub mod ir_runtime`` by :mod:`dev_lab.dev._irrust_runtime`; :func:`constraint_lines` renders a record's calls.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, cast

from dev_lab.dev._irrust_metadata import rust_str
from dev_lab.dev.ircheck import enforced

if TYPE_CHECKING:
    from dev_lab.dev.irmodel import IR, Field, Record

__all__ = ['CONSTRAINTS_RS', 'constraint_lines']

CONSTRAINTS_RS: Final = r"""
    /// A number a constraint compares: its value as f64, and shown as the Python runtime shows it.
    pub trait Num: Copy + PartialOrd {
        fn real(self) -> f64;
        fn shown(self) -> String;
    }

    impl Num for f64 {
        fn real(self) -> f64 { self }
        fn shown(self) -> String { py_float(self) }
    }

    impl Num for f32 {
        fn real(self) -> f64 { f64::from(self) }
        fn shown(self) -> String { py_float(f64::from(self)) }
    }

    macro_rules! int_num {
        ($($t:ty),*) => {$(
            impl Num for $t {
                #[allow(clippy::cast_precision_loss)]
                fn real(self) -> f64 { self as f64 }
                fn shown(self) -> String { self.to_string() }
            }
        )*};
    }
    int_num!(i32, i64);

    pub fn check_count(path: &str, got: usize, want: usize, exact: bool) -> Res {
        if exact && got != want {
            return fail(path, format!("{want} entries (length)"), got.to_string());
        }
        if !exact && got < want {
            return fail(path, format!("at least {want} entries (minimum_items)"), got.to_string());
        }
        Ok(())
    }

    pub fn check_distinct(tokens: Vec<String>, path: &str) -> Res {
        for (i, token) in tokens.iter().enumerate() {
            if let Some(j) = tokens[..i].iter().position(|t| t == token) {
                let at = format!("{path}[{i}]");
                return fail(&at, "no entry twice (unique_items)", format!("{token}, a repeat of entry {j}"));
            }
        }
        Ok(())
    }

    #[allow(clippy::neg_cmp_op_on_partial_ord)]
    pub fn check_increasing<T: Num>(items: impl Iterator<Item = T>, path: &str) -> Res {
        let mut before: Option<T> = None;
        for (i, x) in items.enumerate() {
            if let Some(b) = before {
                if !(x > b) {
                    let at = format!("{path}[{i}]");
                    return fail(&at, format!("above {} (strictly_increasing)", b.shown()), x.shown());
                }
            }
            before = Some(x);
        }
        Ok(())
    }

    pub fn check_beyond<T: Num>(x: T, bound: f64, shown: &str, above: bool, path: &str) -> Res {
        if (above && x.real() > bound) || (!above && x.real() < bound) {
            return Ok(());
        }
        let (side, key) = if above { ("above", "exclusive_minimum") } else { ("below", "exclusive_maximum") };
        fail(path, format!("{side} {shown} ({key})"), x.shown())
    }

    pub fn check_exceeds<T: Num>(x: T, other: T, name: &str, path: &str) -> Res {
        if x > other { Ok(()) } else { fail(path, format!("above {name} = {} (exceeds)", other.shown()), x.shown()) }
    }

    pub fn check_aligned(got: usize, want: usize, name: &str, path: &str) -> Res {
        if got == want {
            return Ok(());
        }
        fail(path, format!("{want} entries, one per {name} entry (status_of)"), got.to_string())
    }
"""


def _sibling(record: Record, name: str) -> str:
    """The sibling *name* as an ``Option<&T>``."""
    f = record.field(name)
    return f'self.{f.rust_name}.as_ref()' if f.optional else f'Some(&self.{f.rust_name})'


def _calls(ir: IR, record: Record, f: Field) -> list[str]:
    """The checks of field *f*, its value bound to ``v`` (a reference) and its path to ``p``."""
    lines: list[str] = []
    for key, want in enforced(ir, f):
        if key in ('length', 'minimum_items'):
            lines.append(f'ir_runtime::check_count(&p, v.len(), {want}, {str(key == "length").lower()})?;')
        elif key == 'unique_items':
            entry = 'serde_json::to_string(w).expect("an entry serializes")'
            lines.append(f'ir_runtime::check_distinct(v.iter().map(|w| {entry}).collect(), &p)?;')
        elif key == 'strictly_increasing':
            lines.append('ir_runtime::check_increasing(v.iter().copied(), &p)?;')
        elif key in ('exclusive_minimum', 'exclusive_maximum'):
            above = str(key == 'exclusive_minimum').lower()
            bound = float(cast('float', want))
            lines.append(f'ir_runtime::check_beyond(*v, {bound!r}, {rust_str(repr(want))}, {above}, &p)?;')
        elif key == 'exceeds':
            call = f'ir_runtime::check_exceeds(*v, *o, {rust_str(str(want))}, &p)?;'
            lines.append(f'if let Some(o) = {_sibling(record, str(want))} {{ {call} }}')
        elif key == 'status_of':
            call = f'ir_runtime::check_aligned(v.len(), o.len(), {rust_str(str(want))}, &p)?;'
            lines.append(f'if let Some(o) = {_sibling(record, str(want))} {{ {call} }}')
    return lines


def constraint_lines(ir: IR, record: Record) -> list[str]:
    """Every constrained field's checks, inside ``validate_into`` (whose ``path`` is the record's)."""
    lines: list[str] = []
    for f in record.fields:
        if not (calls := _calls(ir, record, f)):
            continue
        bind = f'if let Some(v) = &self.{f.rust_name} {{' if f.optional else f'{{ let v = &self.{f.rust_name};'
        lines += [bind, f'    let p = format!("{{path}}.{f.name}");', *(f'    {c}' for c in calls), '}']
    return lines

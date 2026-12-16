"""The ``Cargo.toml`` tables the family OWNS: one ``[workspace.lints]`` base, rustc and clippy.

User-agreed 2026-11-25 (consumer v1 ledger D107). Measured that day: no family workspace declared any lint table
(a consumer's ``rust/Cargo.toml`` and numerics-lab's root ``Cargo.toml``), and famfiles rendered no ``Cargo.toml``
table at all -- so every lint level was each crate's silent default. The base is the floor the family agrees on;
:mod:`dev_lab.dev.cargolints` refuses a workspace whose tables drift from it, and a member crate that does not
inherit them (``[lints] workspace = true``), since a workspace table no member reads lints nothing.

WHY THESE KEYS. ``clippy::all`` denied is the lint set clippy itself calls correct-or-useless; ``pedantic`` warns,
never denies, because it is opinion. ``dbg_macro`` and ``todo`` are left-in debugging and unfinished code.
``unsafe_op_in_unsafe_fn`` makes every unsafe operation its own audited block (Rust 2024's default), and
``unused_must_use`` turns an ignored ``Result`` into an error; every rustc warn-by-default lint denied keeps a
plain rustc warning fatal without denying ``warnings`` (which would deny pedantic). ``unsafe_code`` is NOT
forbidden: a workspace's FFI crates need it, and which crates may is ``dependencies.toml`` ``[rust.std] unsafe``'s
(OWNER-DAG), not a lint's.

THE NAMED PEDANTIC TABLE (toolchain D243, 2026-12-16: the per-lint table measured and proposed in dev-lab #2040, ruled
as ONE family-wide table). ``pedantic`` stays warn as the base (machine-application-cli D46); over it
:data:`DENIED_PEDANTIC` (33) denies the machine-fixable idioms (one ``cargo clippy --fix`` pass clears them) and the
lints that catch real bugs, including the value-losing casts ``cast_possible_truncation`` and ``cast_sign_loss``;
:data:`WARNED_PEDANTIC` (25) names the signals kept warn, ``cast_precision_loss`` among them (usize->f64, exact below
2^53); :data:`ALLOWED_PEDANTIC` (11) silences the lints that fight math notation and reference data, or are taste.
They are declared HERE once: the rendered ``[workspace.lints.clippy]`` carries every row, and the cargo step's clippy
flags restate the same rows (:func:`clippy_flags`), so CI denies exactly what the manifest denies and a pedantic
warning outside the deny set warns, never fails the step.
"""

from __future__ import annotations

import re
from typing import Final, cast

__all__ = [
    'ALLOWED_PEDANTIC',
    'CARGO_FILE',
    'CARGO_SECTION_PREFIX',
    'CARGO_SECTION_ROWS',
    'CLIPPY_LINTS',
    'DENIED_PEDANTIC',
    'RUST_LINTS',
    'WARNED_PEDANTIC',
    'clippy_flags',
    'denied_lints',
    'unknown_lints',
    'warn_by_default',
]

CARGO_FILE: Final = 'Cargo.toml'
RUST_LINTS: Final = '[workspace.lints.rust]'
CLIPPY_LINTS: Final = '[workspace.lints.clippy]'
#: One home, as the pyproject tables: the tables live in the workspace manifest under their full path.
CARGO_SECTION_PREFIX: Final[tuple[str, ...]] = ()

#: The pedantic lints denied by name (toolchain D243, the dev-lab #2040 table): machine-fixable idioms and real bugs.
DENIED_PEDANTIC: Final[tuple[str, ...]] = (
    'assert_is_empty',
    'assigning_clones',
    'bool_to_int_with_if',
    'borrow_as_ptr',
    'case_sensitive_file_extension_comparisons',
    'cast_lossless',
    'cast_possible_truncation',
    'cast_sign_loss',
    'checked_conversions',
    'elidable_lifetime_names',
    'explicit_iter_loop',
    'ignored_unit_patterns',
    'implicit_clone',
    'inconsistent_struct_constructor',
    'manual_assert',
    'manual_assert_eq',
    'manual_bit_width',
    'manual_ilog2',
    'map_unwrap_or',
    'match_wildcard_for_single_variants',
    'must_use_candidate',
    'needless_continue',
    'range_minus_one',
    'range_plus_one',
    'redundant_closure_for_method_calls',
    'semicolon_if_nothing_returned',
    'single_char_pattern',
    'stable_sort_primitive',
    'uninlined_format_args',
    'unnecessary_trailing_comma',
    'unnested_or_patterns',
    'used_underscore_binding',
    'verbose_bit_mask',
)

#: The pedantic lints the #2040 table rules ``warn`` by name: a signal worth seeing, not a defect worth failing.
WARNED_PEDANTIC: Final[tuple[str, ...]] = (
    'cast_possible_wrap',
    'cast_precision_loss',
    'doc_markdown',
    'fn_params_excessive_bools',
    'format_collect',
    'format_push_string',
    'index_refutable_slice',
    'large_stack_arrays',
    'large_types_passed_by_value',
    'manual_let_else',
    'manual_midpoint',
    'match_same_arms',
    'missing_errors_doc',
    'missing_panics_doc',
    'needless_for_each',
    'needless_pass_by_value',
    'nonminimal_bool',
    'option_option',
    'struct_excessive_bools',
    'too_many_lines',
    'trivially_copy_pass_by_ref',
    'unnecessary_wraps',
    'unused_self',
    'wildcard_imports',
    'zero_sized_map_values',
)

#: The pedantic lints the #2040 table rules ``allow``: math notation, verbatim reference data, or pure taste.
ALLOWED_PEDANTIC: Final[tuple[str, ...]] = (
    'comparison_chain',
    'default_trait_access',
    'float_cmp',
    'if_not_else',
    'implicit_hasher',
    'items_after_statements',
    'many_single_char_names',
    'similar_names',
    'single_match_else',
    'struct_field_names',
    'unreadable_literal',
)

#: EVERY rustc lint warn-by-default under the family toolchain (:data:`dev_lab.dev.rusttoolchain.CHANNEL`), GENERATED
#: from its ``rustc -W help`` (:func:`warn_by_default`), ``warnings`` itself and the unstable lints a stable build
#: refuses as unknown (:func:`unknown_lints`) left out: denied at priority -1 they keep
#: "a plain rustc warning fails the step" (toolchain 2026-12-14, replacing ``-D warnings``, which would deny every
#: pedantic warning machine-application-cli D46 keeps ``warn``). Clippy's lints are not rustc's, so none is here.
#: REGENERATE on a toolchain bump: ``tests/test_dev_cargostep.py`` re-reads the pinned rustc and, on a difference,
#: names the lints and prints the tuple to paste here.
_RUSTC_WARN_BY_DEFAULT: Final[tuple[str, ...]] = (
    'ambiguous_derive_helpers',
    'ambiguous_glob_imported_traits',
    'ambiguous_glob_reexports',
    'ambiguous_import_visibilities',
    'ambiguous_panic_imports',
    'ambiguous_wide_pointer_comparisons',
    'anonymous_parameters',
    'array_into_iter',
    'asm_sub_register',
    'async_fn_in_trait',
    'bad_asm_style',
    'bare_trait_objects',
    'boxed_slice_into_iter',
    'break_with_label_and_loop',
    'c_void_returns',
    'clashing_extern_declarations',
    'coherence_leak_check',
    'confusable_idents',
    'const_evaluatable_unchecked',
    'const_item_interior_mutations',
    'const_item_mutation',
    'dangling_pointers_from_locals',
    'dangling_pointers_from_temporaries',
    'dead_code',
    'deprecated',
    'deprecated_where_clause_location',
    'double_negations',
    'drop_bounds',
    'dropping_copy_types',
    'dropping_references',
    'duplicate_macro_attributes',
    'dyn_drop',
    'ellipsis_inclusive_range_patterns',
    'exported_private_dependencies',
    'float_literal_f32_fallback',
    'for_loops_over_fallibles',
    'forbidden_lint_groups',
    'forgetting_copy_types',
    'forgetting_references',
    'function_casts_as_integer',
    'function_item_references',
    'hidden_glob_reexports',
    'improper_ctypes',
    'improper_ctypes_definitions',
    'improper_gpu_kernel_arg',
    'incomplete_features',
    'inline_no_sanitize',
    'integer_to_ptr_transmutes',
    'internal_eq_trait_method_impls',
    'internal_features',
    'invalid_doc_attributes',
    'invalid_from_utf8',
    'invalid_nan_comparisons',
    'invalid_value',
    'irrefutable_let_patterns',
    'large_assignments',
    'late_bound_lifetime_arguments',
    'linker_messages',
    'malformed_diagnostic_attributes',
    'malformed_diagnostic_format_literals',
    'map_unit_fn',
    'method_call_on_diverging_infer_var',
    'mismatched_lifetime_syntaxes',
    'misplaced_diagnostic_attributes',
    'missing_abi',
    'missing_gpu_kernel_export_name',
    'mixed_script_confusables',
    'named_arguments_used_positionally',
    'non_camel_case_types',
    'non_contiguous_range_endpoints',
    'non_fmt_panics',
    'non_local_definitions',
    'non_shorthand_field_patterns',
    'non_snake_case',
    'non_upper_case_globals',
    'noop_method_call',
    'opaque_hidden_inferred_bound',
    'overlapping_range_endpoints',
    'path_statements',
    'private_bounds',
    'private_interfaces',
    'ptr_to_integer_transmute_in_consts',
    'recursion_depth_exceeding_limit',
    'redundant_semicolons',
    'refining_impl_trait_internal',
    'refining_impl_trait_reachable',
    'renamed_and_removed_lints',
    'repeated_reprs',
    'repr_c_enums_larger_than_int',
    'rtsan_nonblocking_async',
    'self_constructor_from_outer_item',
    'semicolon_in_expressions_from_non_local_macros',
    'special_module_name',
    'stable_features',
    'static_mut_refs',
    'suspicious_double_ref_op',
    'suspicious_runtime_symbol_definitions',
    'trivial_bounds',
    'type_alias_bounds',
    'tyvar_behind_raw_pointer',
    'uncommon_codepoints',
    'unconditional_recursion',
    'uncovered_param_in_projection',
    'unexpected_cfgs',
    'unfulfilled_lint_expectations',
    'ungated_async_fn_track_caller',
    'unknown_diagnostic_attributes',
    'unknown_lints',
    'unnameable_test_items',
    'unnecessary_transmutes',
    'unpredictable_function_pointer_comparisons',
    'unreachable_cfg_select_predicates',
    'unreachable_code',
    'unreachable_patterns',
    'unstable_name_collisions',
    'unstable_syntax_pre_expansion',
    'unsupported_calling_conventions',
    'unused_allocation',
    'unused_assignments',
    'unused_associated_type_bounds',
    'unused_attributes',
    'unused_braces',
    'unused_comparisons',
    'unused_doc_comments',
    'unused_features',
    'unused_imports',
    'unused_labels',
    'unused_macros',
    'unused_must_use',
    'unused_mut',
    'unused_parens',
    'unused_unsafe',
    'unused_variables',
    'unused_visibilities',
    'useless_ptr_null_checks',
    'uses_power_alignment',
    'while_true',
)


#: ``(dotted path, EXACT scalars, SETS)``, the shape of every section rows table.
CARGO_SECTION_ROWS: Final[dict[str, tuple[tuple[str, ...], dict[str, object], dict[str, tuple[str, ...]]]]] = {
    RUST_LINTS: (
        ('workspace', 'lints', 'rust'),
        {
            **{lint: {'level': 'deny', 'priority': -1} for lint in _RUSTC_WARN_BY_DEFAULT},
            'unsafe_op_in_unsafe_fn': 'deny',
        },
        {},
    ),
    CLIPPY_LINTS: (
        ('workspace', 'lints', 'clippy'),
        {
            'all': {'level': 'deny', 'priority': -1},
            'pedantic': {'level': 'warn', 'priority': -1},
            'dbg_macro': 'deny',
            'todo': 'deny',
            **dict.fromkeys(DENIED_PEDANTIC, 'deny'),
            **dict.fromkeys(WARNED_PEDANTIC, 'warn'),
            **dict.fromkeys(ALLOWED_PEDANTIC, 'allow'),
        },
        {},
    ),
}


#: The line of ``rustc -W help`` that ends its lint table: the group table after it has no level column.
_GROUPS_HEADING: Final = 'Lint groups provided by rustc'


def warn_by_default(help_text: str) -> tuple[str, ...]:
    """The lints a ``rustc -W help`` text lists at level ``warn``, as ``[lints]`` keys, ``warnings`` excluded."""
    table = help_text.split(_GROUPS_HEADING, 1)[0]
    found = {m.group(1).replace('-', '_') for m in re.finditer(r'^ +([a-z0-9-]+) +warn ', table, re.MULTILINE)}
    return tuple(sorted(found - {'warnings'}))


def unknown_lints(stderr: str) -> frozenset[str]:
    """The lints a rustc run's *stderr* names ``unknown lint`` -- listed by ``-W help`` yet unstable on this channel."""
    return frozenset(re.findall(r'unknown lint: `([a-z0-9_]+)`', stderr))


def _level(value: object) -> object:
    """A lint row's level: the scalar itself, or a table's ``level``."""
    return cast('dict[str, object]', value).get('level') if isinstance(value, dict) else value


def denied_lints() -> tuple[str, ...]:
    """Every lint the rows deny, as a ``-D`` flag names it: ``clippy::<lint>`` for clippy's, bare for rustc's."""
    found: list[str] = []
    for table, prefix in ((CLIPPY_LINTS, 'clippy::'), (RUST_LINTS, '')):
        _, exact, _ = CARGO_SECTION_ROWS[table]
        found += [f'{prefix}{lint}' for lint, value in exact.items() if _level(value) == 'deny']
    return tuple(found)


#: A row's level as the rustc flag that sets it.
_FLAG: Final = {'forbid': '-F', 'deny': '-D', 'warn': '-W', 'allow': '-A'}


def _priority(value: object) -> int:
    """A lint row's priority: a table's ``priority``, else cargo's default 0."""
    return int(cast('dict[str, int]', value).get('priority', 0)) if isinstance(value, dict) else 0


def clippy_flags() -> list[str]:
    """Clippy's lint flags: every row of the rendered ``[workspace.lints]`` as its own level, nothing else.

    The rows are the one source (machine-application-cli D46, 2026-12-14: pedantic WARNS workspace-wide, enforced as
    a ratchet on the files a change touches, never a one-shot sweep). rustc applies lint flags in order and the last
    one naming a lint wins, so the rows go lowest priority first, as cargo orders them: the ``clippy::all`` deny and the
    ``pedantic`` warn, then the named pedantic denies over the group. No ``-D warnings``: it would deny every pedantic
    warning the rows leave ``warn``; and no ``-A clippy::pedantic``: it would silence the warnings the rows keep.
    """
    rows = [
        (_priority(value), f'{prefix}{lint}', _level(value))
        for table, prefix in ((CLIPPY_LINTS, 'clippy::'), (RUST_LINTS, ''))
        for lint, value in CARGO_SECTION_ROWS[table][1].items()
    ]
    return [f for _, lint, level in sorted(rows, key=lambda row: row[0]) for f in (_FLAG[cast('str', level)], lint)]

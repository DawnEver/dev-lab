//! The one `#[kernel(...)]` grammar, id rule and statement hash (B66, D569).
//!
//! The macro (`kernel_macro`) and the registry scanner (`kernel_scan`) both parse through [`parse_attr`], so the
//! two can never disagree on what a claim says. The grammar:
//!
//! ```text
//! field := leaf = STR | statement = STR | pre = [STR,*] | refs = [STR,*] | proof = (required | none)
//! ```
//!
//! `verified`/`heavy` are refused (derived from evidence); `diff complexity error properties precision hardware`
//! are refused as UNSUPPORTED until their checkers land (P3).

use std::fmt;
use std::fmt::Write as _;

use proc_macro2::{Span, TokenStream, TokenTree};
use quote::ToTokens;
use sha2::{Digest, Sha256};
use syn::parse::Parser;
use syn::punctuated::Punctuated;
use syn::spanned::Spanned;
use syn::{Expr, Lit, MetaNameValue, Token};

/// Whether a sorry-free Lean theorem must be bound at the current hash; the theorem name is derived, never written.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Proof {
    Required,
    None,
}

impl Proof {
    #[must_use]
    pub fn as_str(self) -> &'static str {
        match self {
            Proof::Required => "required",
            Proof::None => "none",
        }
    }
}

/// One parsed claim. `statement` is kept as written; [`normalize`] is applied where it matters.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct KernelAttr {
    pub leaf: String,
    pub statement: String,
    pub pre: Vec<String>,
    pub refs: Vec<String>,
    pub proof: Proof,
}

/// The claim fields that exist in the design but whose checker has not landed (P3).
pub const UNSUPPORTED: [&str; 6] = [
    "diff",
    "complexity",
    "error",
    "properties",
    "precision",
    "hardware",
];
/// The fields derived from evidence; writing one would be a second copy.
pub const DERIVED: [&str; 2] = ["verified", "heavy"];

/// Why a claim is refused; [`fmt::Display`] names the cause and its door.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ErrorKind {
    Syntax(String),
    Missing(&'static str),
    BadLeaf(String),
    EmptyStatement,
    Derived(String),
    Unsupported(String),
    UnknownKey(String),
    RepeatedKey(String),
    BadValue {
        field: String,
        expected: &'static str,
    },
}

#[derive(Debug, Clone)]
pub struct KernelError {
    pub kind: ErrorKind,
    pub span: Span,
}

impl fmt::Display for KernelError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match &self.kind {
            ErrorKind::Syntax(e) => write!(f, "kernel: unparsable attribute ({e}); door: write `field = value` pairs separated by commas"),
            ErrorKind::Missing(k) => write!(f, "kernel: `{k}` is required; door: add `{k} = \"...\"`"),
            ErrorKind::BadLeaf(l) => write!(
                f,
                "kernel: leaf `{l}` does not match {SEGMENT}(\\.{SEGMENT})*; door: write lower snake_case segments joined by `.`, no `__` and no trailing `_` (two names must not map to one Lean theorem; the owner, child and module prefix are derived, never written)"
            ),
            ErrorKind::EmptyStatement => write!(f, "kernel: `statement` is empty after whitespace normalization; door: state the claim the kernel computes"),
            ErrorKind::Derived(k) => write!(
                f,
                "kernel: `{k}` is derived from evidence (verified: the Lean/Kani/test evidence at the hash; heavy: the duration ledger, D44), never written; door: remove `{k}`"
            ),
            ErrorKind::Unsupported(k) => write!(
                f,
                "kernel: `{k}` is UNSUPPORTED until its checker lands (B66 P3); door: remove `{k}` until then -- nothing is accepted that nothing verifies (D595)"
            ),
            ErrorKind::UnknownKey(k) => write!(
                f,
                "kernel: unknown field `{k}`; door: use only leaf, statement, pre, refs, proof"
            ),
            ErrorKind::RepeatedKey(k) => write!(f, "kernel: field `{k}` is repeated; door: write it once"),
            ErrorKind::BadValue { field, expected } => {
                write!(f, "kernel: `{field}` must be {expected}; door: write `{field} = {expected}`")
            }
        }
    }
}

impl std::error::Error for KernelError {}

impl KernelError {
    fn new(kind: ErrorKind, span: Span) -> Self {
        KernelError { kind, span }
    }

    /// The refusal as a spanned `syn::Error` (the macro turns it into `compile_error!`).
    #[must_use]
    pub fn to_syn(&self) -> syn::Error {
        syn::Error::new(self.span, self.to_string())
    }
}

/// Parses the tokens inside `#[kernel(...)]`.
///
/// # Errors
/// A [`KernelError`] naming the refusal (syntax, a missing or unknown key, a derived or unsupported field, a bad
/// leaf or value) and its span.
pub fn parse_attr(tokens: TokenStream) -> Result<KernelAttr, KernelError> {
    let whole = tokens.span();
    let fields = Punctuated::<MetaNameValue, Token![,]>::parse_terminated
        .parse2(tokens)
        .map_err(|e| KernelError::new(ErrorKind::Syntax(e.to_string()), e.span()))?;
    let (mut leaf, mut statement, mut pre, mut refs, mut proof) = (None, None, None, None, None);
    for field in fields {
        let span = field.path.span();
        let key = field.path.to_token_stream().to_string();
        let slot_taken = match key.as_str() {
            "leaf" => leaf.replace(string(&key, &field.value)?).is_some(),
            "statement" => statement.replace(string(&key, &field.value)?).is_some(),
            "pre" => pre.replace(strings(&key, &field.value)?).is_some(),
            "refs" => refs.replace(strings(&key, &field.value)?).is_some(),
            "proof" => proof.replace(proof_value(&field.value)?).is_some(),
            k if DERIVED.contains(&k) => {
                return Err(KernelError::new(ErrorKind::Derived(key), span))
            }
            k if UNSUPPORTED.contains(&k) => {
                return Err(KernelError::new(ErrorKind::Unsupported(key), span))
            }
            _ => return Err(KernelError::new(ErrorKind::UnknownKey(key), span)),
        };
        if slot_taken {
            return Err(KernelError::new(ErrorKind::RepeatedKey(key), span));
        }
    }
    let (leaf, leaf_span) =
        leaf.ok_or_else(|| KernelError::new(ErrorKind::Missing("leaf"), whole))?;
    if !valid_leaf(&leaf) {
        return Err(KernelError::new(ErrorKind::BadLeaf(leaf), leaf_span));
    }
    let (statement, statement_span) =
        statement.ok_or_else(|| KernelError::new(ErrorKind::Missing("statement"), whole))?;
    if normalize(&statement).is_empty() {
        return Err(KernelError::new(ErrorKind::EmptyStatement, statement_span));
    }
    Ok(KernelAttr {
        leaf,
        statement,
        pre: pre.unwrap_or_default(),
        refs: refs.unwrap_or_default(),
        proof: proof.unwrap_or(Proof::None),
    })
}

fn bad(field: &str, expected: &'static str, span: Span) -> KernelError {
    KernelError::new(
        ErrorKind::BadValue {
            field: field.to_owned(),
            expected,
        },
        span,
    )
}

fn string(field: &str, value: &Expr) -> Result<(String, Span), KernelError> {
    match value {
        Expr::Lit(l) => match &l.lit {
            Lit::Str(s) => Ok((s.value(), s.span())),
            _ => Err(bad(field, "\"...\"", value.span())),
        },
        _ => Err(bad(field, "\"...\"", value.span())),
    }
}

fn strings(field: &str, value: &Expr) -> Result<Vec<String>, KernelError> {
    let Expr::Array(array) = value else {
        return Err(bad(field, "[\"...\", ...]", value.span()));
    };
    array
        .elems
        .iter()
        .map(|e| {
            string(field, e)
                .map(|(s, _)| s)
                .map_err(|_| bad(field, "[\"...\", ...]", e.span()))
        })
        .collect()
}

fn proof_value(value: &Expr) -> Result<Proof, KernelError> {
    match value.to_token_stream().to_string().as_str() {
        "required" => Ok(Proof::Required),
        "none" => Ok(Proof::None),
        _ => Err(bad("proof", "required | none", value.span())),
    }
}

/// One id segment (crate directory, module or leaf part): lower snake case with no `__` and no trailing `_`, so
/// two segments never map to one `UpperCamel` Lean name.
pub const SEGMENT: &str = "[a-z][a-z0-9]*(_[a-z0-9]+)*";

/// Whether `seg` matches [`SEGMENT`].
#[must_use]
pub fn valid_segment(seg: &str) -> bool {
    let mut chars = seg.chars();
    matches!(chars.next(), Some('a'..='z'))
        && seg.split('_').all(|w| !w.is_empty())
        && chars.all(|c| matches!(c, 'a'..='z' | '0'..='9' | '_'))
}

/// `SEGMENT(\.SEGMENT)*`
#[must_use]
pub fn valid_leaf(leaf: &str) -> bool {
    leaf.split('.').all(valid_segment)
}

/// Collapses every whitespace run to one space and trims.
#[must_use]
pub fn normalize(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// A token stream rendered as its tokens joined by single spaces: independent of source spacing and of whether the
/// tokens came from the compiler (macro) or from a file parse (scanner), so both compute one hash.
#[must_use]
pub fn canonical_tokens(tokens: TokenStream) -> String {
    let mut out = Vec::new();
    push_tokens(tokens, &mut out);
    out.join(" ")
}

fn push_tokens(tokens: TokenStream, out: &mut Vec<String>) {
    for tree in tokens {
        match tree {
            TokenTree::Group(g) => {
                let (open, close) = match g.delimiter() {
                    proc_macro2::Delimiter::Parenthesis => ("(", ")"),
                    proc_macro2::Delimiter::Brace => ("{", "}"),
                    proc_macro2::Delimiter::Bracket => ("[", "]"),
                    proc_macro2::Delimiter::None => ("", ""),
                };
                if !open.is_empty() {
                    out.push(open.to_owned());
                }
                push_tokens(g.stream(), out);
                if !close.is_empty() {
                    out.push(close.to_owned());
                }
            }
            other => out.push(other.to_string()),
        }
    }
}

const SEPARATOR: &str = "\u{1f}";

/// The s5 hash: SHA-256 over normalized statement, the signature's canonical tokens and `pre`, joined by U+001F;
/// the first 16 hex chars. The body is deliberately outside it (a body-only change keeps a proof valid).
#[must_use]
pub fn hash(attr: &KernelAttr, signature: &syn::Signature) -> String {
    let mut parts = vec![
        normalize(&attr.statement),
        canonical_tokens(signature.to_token_stream()),
    ];
    parts.extend(attr.pre.iter().cloned());
    let digest = Sha256::digest(parts.join(SEPARATOR).as_bytes());
    digest
        .iter()
        .take(8)
        .fold(String::with_capacity(16), |mut s, b| {
            let _ = write!(s, "{b:02x}");
            s
        })
}

/// The kernel id: the crate's path under `rust/crates/` with `/` as `.`, then the module path, then the leaf.
#[must_use]
pub fn derive_id(crate_rel_path: &str, module_path: &[&str], leaf: &str) -> String {
    let mut segments: Vec<&str> = crate_rel_path
        .split('/')
        .filter(|s| !s.is_empty())
        .collect();
    segments.extend_from_slice(module_path);
    segments.push(leaf);
    segments.join(".")
}

/// The Lean theorem a `proof = required` claim binds: `<lean_root>.<UpperCamel segments>.statement`, where
/// `lean_root` is the consuming lab's Lean root namespace.
pub fn derive_theorem(lean_root: &str, id: &str) -> String {
    let mut parts = vec![lean_root.to_owned()];
    parts.extend(id.split('.').map(upper_camel));
    parts.push("statement".to_owned());
    parts.join(".")
}

fn upper_camel(snake: &str) -> String {
    snake
        .split('_')
        .map(|w| {
            let mut c = w.chars();
            c.next().map_or_else(String::new, |f| {
                f.to_ascii_uppercase().to_string() + c.as_str()
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use quote::quote;

    fn kind(tokens: TokenStream) -> ErrorKind {
        parse_attr(tokens).unwrap_err().kind
    }

    #[test]
    fn parses_every_field() {
        let a = parse_attr(quote!(
            leaf = "stiffness",
            statement = "K is  SPD ",
            pre = ["h > 0"],
            refs = ["zienkiewicz"],
            proof = required,
        ))
        .unwrap();
        assert_eq!(a.leaf, "stiffness");
        assert_eq!(a.pre, vec!["h > 0"]);
        assert_eq!(a.refs, vec!["zienkiewicz"]);
        assert_eq!(a.proof, Proof::Required);
    }

    #[test]
    fn defaults_apply() {
        let a = parse_attr(quote!(leaf = "a.b", statement = "x")).unwrap();
        assert!(a.pre.is_empty() && a.refs.is_empty());
        assert_eq!(a.proof, Proof::None);
    }

    #[test]
    fn refusals_name_their_cause() {
        assert_eq!(kind(quote!(statement = "x")), ErrorKind::Missing("leaf"));
        assert_eq!(kind(quote!(leaf = "a")), ErrorKind::Missing("statement"));
        assert_eq!(
            kind(quote!(leaf = "A", statement = "x")),
            ErrorKind::BadLeaf("A".into())
        );
        assert_eq!(
            kind(quote!(leaf = "a", statement = " \n ")),
            ErrorKind::EmptyStatement
        );
        assert_eq!(
            kind(quote!(leaf = "a", statement = "x", verified = true)),
            ErrorKind::Derived("verified".into())
        );
        assert_eq!(
            kind(quote!(leaf = "a", statement = "x", heavy = true)),
            ErrorKind::Derived("heavy".into())
        );
        for f in UNSUPPORTED {
            let key = syn::Ident::new(f, Span::call_site());
            assert_eq!(
                kind(quote!(leaf = "a", statement = "x", #key = 1)),
                ErrorKind::Unsupported(f.into())
            );
        }
        assert_eq!(
            kind(quote!(leaf = "a", statement = "x", owner = "y")),
            ErrorKind::UnknownKey("owner".into())
        );
        assert_eq!(
            kind(quote!(leaf = "a", leaf = "b", statement = "x")),
            ErrorKind::RepeatedKey("leaf".into())
        );
        assert!(matches!(
            kind(quote!(leaf = "a", statement = "x", proof = maybe)),
            ErrorKind::BadValue { .. }
        ));
        assert!(matches!(kind(quote!(leaf a)), ErrorKind::Syntax(_)));
    }

    #[test]
    fn unsupported_message_names_field_and_p3() {
        let e = parse_attr(quote!(leaf = "a", statement = "x", diff = analytic)).unwrap_err();
        let m = e.to_string();
        assert!(
            m.contains("`diff`") && m.contains("UNSUPPORTED") && m.contains("P3"),
            "{m}"
        );
    }

    #[test]
    fn leaf_grammar() {
        for ok in ["a", "iso_p2.stiffness", "a1_b"] {
            assert!(valid_leaf(ok), "{ok}");
        }
        for bad in [
            "", "1a", "_a", "a..b", "a.", "a-b", "aB", "a__b", "a_", "a.b_",
        ] {
            assert!(!valid_leaf(bad), "{bad}");
        }
    }

    #[test]
    fn hash_is_stable_under_spacing_and_moves_with_signature_and_pre() {
        let sig = |t: TokenStream| syn::parse2::<syn::ItemFn>(t).unwrap().sig;
        let a = parse_attr(quote!(leaf = "a", statement = "K  is SPD")).unwrap();
        let b = parse_attr(quote!(leaf = "a", statement = " K is\nSPD ")).unwrap();
        let s1 = sig("fn f(x: &[f64]) -> f64 { 0.0 }".parse().unwrap());
        let s2 = sig("fn  f( x :&[ f64 ] )->f64 { 1.0 }".parse().unwrap());
        let h = hash(&a, &s1);
        assert_eq!(h.len(), 16);
        assert_eq!(h, hash(&b, &s2));
        assert_ne!(
            h,
            hash(&a, &sig("fn f(x: &[f32]) -> f64 {}".parse().unwrap()))
        );
        let c = parse_attr(quote!(leaf = "a", statement = "K is SPD", pre = ["n > 0"])).unwrap();
        assert_ne!(h, hash(&c, &s1));
    }

    #[test]
    fn ids_and_theorems_are_derived() {
        let id = derive_id("compile/discretize", &["lagrange", "iso_p2"], "stiffness");
        assert_eq!(id, "compile.discretize.lagrange.iso_p2.stiffness");
        assert_eq!(
            derive_theorem("Lab", &id),
            "Lab.Compile.Discretize.Lagrange.IsoP2.Stiffness.statement"
        );
        assert_eq!(
            derive_id("models/geometry", &[], "area"),
            "models.geometry.area"
        );
    }
}

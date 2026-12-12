//! The kernel registry scanner (B66, D569): walks `<repo>/rust/crates/**/src/**/*.rs`, finds every
//! `#[kernel(...)]` fn with a full `syn` parse, derives each id from the crate path and the module path, and renders
//! the registry TOML (`[kernel."<id>"]`). One grammar: every claim is parsed by `kernel_meta`.
//!
//! Refused, never dropped: a claim `kernel_meta` refuses, a duplicate id, two crates whose id prefixes collide, and a
//! `kernel(` the scanner cannot see as a fn (inside a macro, an `include!`d file or a `#[path]` module).

use std::collections::BTreeMap;
use std::fmt;
use std::path::{Path, PathBuf};

use kernel_meta::{derive_id, derive_theorem, hash, parse_attr, KernelAttr};
use proc_macro2::{TokenStream, TokenTree};
use syn::spanned::Spanned;
use syn::visit::Visit;
use walkdir::WalkDir;

/// One scanned kernel.
#[derive(Debug, Clone)]
pub struct Entry {
    pub id: String,
    pub hash: String,
    pub source: String,
    pub attr: KernelAttr,
}

/// One refusal: where, and why with its door.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal {
    pub source: String,
    pub message: String,
}

impl fmt::Display for Refusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.source, self.message)
    }
}

const OUT_OF_SIGHT: &str = "door: annotate the expanded fn";

/// Scans `<repo>/rust/crates`; returns the kernels sorted by id, or every refusal found.
///
/// # Errors
/// Every [`Refusal`] found (unreadable source, bad attribute, duplicate id, colliding prefix, out-of-sight kernel).
pub fn scan(repo: &Path) -> Result<Vec<Entry>, Vec<Refusal>> {
    let crates_root = repo.join("rust").join("crates");
    let mut refusals = Vec::new();
    let crates = find_crates(&crates_root);
    refusals.extend(prefix_collisions(&crates));
    let mut entries: Vec<Entry> = Vec::new();
    for (rel, dir) in &crates {
        for file in WalkDir::new(dir.join("src"))
            .sort_by_file_name()
            .into_iter()
            .filter_map(Result::ok)
        {
            let path = file.path();
            if path.extension().is_some_and(|e| e == "rs") {
                scan_file(
                    repo,
                    rel,
                    &dir.join("src"),
                    path,
                    &mut entries,
                    &mut refusals,
                );
            }
        }
    }
    let mut by_id: BTreeMap<String, Entry> = BTreeMap::new();
    for entry in entries {
        if let Some(first) = by_id.get(&entry.id) {
            refusals.push(Refusal {
                source: entry.source.clone(),
                message: format!(
                    "duplicate kernel id `{}` (also at {}); door: give one of them another leaf",
                    entry.id, first.source
                ),
            });
        } else {
            by_id.insert(entry.id.clone(), entry);
        }
    }
    if refusals.is_empty() {
        Ok(by_id.into_values().collect())
    } else {
        Err(refusals)
    }
}

/// Every directory under `crates_root` holding a `Cargo.toml`, as (`owner/child` path, dir).
fn find_crates(crates_root: &Path) -> Vec<(String, PathBuf)> {
    let mut out: Vec<(String, PathBuf)> = WalkDir::new(crates_root)
        .sort_by_file_name()
        .into_iter()
        .filter_entry(|e| e.file_name() != "target" && e.file_name() != "src")
        .filter_map(Result::ok)
        .filter(|e| e.file_name() == "Cargo.toml")
        .filter_map(|e| {
            let dir = e.path().parent()?.to_path_buf();
            Some((rel_slash(crates_root, &dir), dir))
        })
        .collect();
    out.sort();
    out
}

fn rel_slash(base: &Path, path: &Path) -> String {
    let rel = path.strip_prefix(base).unwrap_or(path);
    rel.components()
        .map(|c| c.as_os_str().to_string_lossy().into_owned())
        .collect::<Vec<_>>()
        .join("/")
}

/// Two crates collide when one's derived id prefix equals or extends the other's (`a.b` vs `a.b.c`).
#[must_use]
pub fn prefix_collisions(crates: &[(String, PathBuf)]) -> Vec<Refusal> {
    let mut out = Vec::new();
    for (i, (a, _)) in crates.iter().enumerate() {
        for (b, _) in &crates[i + 1..] {
            let (pa, pb) = (a.replace('/', "."), b.replace('/', "."));
            if pa == pb || pb.starts_with(&format!("{pa}.")) || pa.starts_with(&format!("{pb}.")) {
                out.push(Refusal {
                    source: format!("rust/crates/{b}"),
                    message: format!(
                        "crate id prefix `{pb}` collides with `{pa}` (rust/crates/{a}); door: rename or move one crate so no prefix extends another"
                    ),
                });
            }
        }
    }
    out
}

/// The module path of a file under `src/`: `lib.rs`/`main.rs`/`mod.rs` are their directory's module.
pub fn module_path(src: &Path, file: &Path) -> Vec<String> {
    let rel = rel_slash(src, file);
    let mut segs: Vec<String> = rel.split('/').map(str::to_owned).collect();
    let last = segs.pop().unwrap_or_default();
    let stem = last.trim_end_matches(".rs");
    let root = segs.is_empty() && (stem == "lib" || stem == "main");
    if stem != "mod" && !root {
        segs.push(stem.to_owned());
    }
    segs
}

fn scan_file(
    repo: &Path,
    crate_rel: &str,
    src: &Path,
    file: &Path,
    entries: &mut Vec<Entry>,
    refusals: &mut Vec<Refusal>,
) {
    let shown = rel_slash(repo, file);
    let text = match std::fs::read_to_string(file) {
        Ok(t) => t,
        Err(e) => {
            refusals.push(Refusal {
                source: shown,
                message: format!("unreadable ({e}); door: fix the file"),
            });
            return;
        }
    };
    let ast = match syn::parse_file(&text) {
        Ok(a) => a,
        Err(e) => {
            if text.contains("kernel(") {
                refusals.push(Refusal {
                    source: format!("{shown}:{}", e.span().start().line),
                    message: format!("unparsable file holding a kernel ({e}); door: make it parse"),
                });
            }
            return;
        }
    };
    let mut visitor = FileVisitor {
        crate_rel,
        dir: file.parent().unwrap_or(src).to_path_buf(),
        shown: &shown,
        modules: module_path(src, file),
        entries,
        refusals,
    };
    visitor.visit_file(&ast);
}

struct FileVisitor<'a> {
    crate_rel: &'a str,
    dir: PathBuf,
    shown: &'a str,
    modules: Vec<String>,
    entries: &'a mut Vec<Entry>,
    refusals: &'a mut Vec<Refusal>,
}

fn kernel_attr(attrs: &[syn::Attribute]) -> Option<&syn::Attribute> {
    attrs.iter().find(|a| {
        a.path()
            .segments
            .last()
            .is_some_and(|s| s.ident == "kernel")
    })
}

fn has_kernel_call(tokens: TokenStream) -> bool {
    let trees: Vec<TokenTree> = tokens.into_iter().collect();
    trees.iter().enumerate().any(|(i, t)| match t {
        TokenTree::Ident(id) if id == "kernel" => {
            matches!(trees.get(i + 1), Some(TokenTree::Group(g)) if g.delimiter() == proc_macro2::Delimiter::Parenthesis)
        }
        TokenTree::Group(g) => has_kernel_call(g.stream()),
        _ => false,
    })
}

impl FileVisitor<'_> {
    fn at(&self, span: proc_macro2::Span) -> String {
        format!("{}:{}", self.shown, span.start().line)
    }

    fn refuse(&mut self, span: proc_macro2::Span, message: String) {
        let source = self.at(span);
        self.refusals.push(Refusal { source, message });
    }

    fn claim(&mut self, attrs: &[syn::Attribute], sig: &syn::Signature) {
        let Some(attr) = kernel_attr(attrs) else {
            return;
        };
        let tokens = match &attr.meta {
            syn::Meta::List(list) => list.tokens.clone(),
            _ => TokenStream::new(),
        };
        match parse_attr(tokens) {
            Ok(parsed) => {
                let modules: Vec<&str> = self.modules.iter().map(String::as_str).collect();
                self.entries.push(Entry {
                    id: derive_id(self.crate_rel, &modules, &parsed.leaf),
                    hash: hash(&parsed, sig),
                    source: self.at(attr.span()),
                    attr: parsed,
                });
            }
            Err(e) => self.refuse(attr.span(), e.to_string()),
        }
    }
}

impl<'ast> Visit<'ast> for FileVisitor<'_> {
    fn visit_item_fn(&mut self, f: &'ast syn::ItemFn) {
        self.claim(&f.attrs, &f.sig);
        syn::visit::visit_item_fn(self, f);
    }

    fn visit_impl_item_fn(&mut self, f: &'ast syn::ImplItemFn) {
        self.claim(&f.attrs, &f.sig);
        syn::visit::visit_impl_item_fn(self, f);
    }

    fn visit_item_mod(&mut self, m: &'ast syn::ItemMod) {
        if m.attrs.iter().any(|a| a.path().is_ident("path")) {
            self.refuse(
                m.span(),
                format!("`#[path]` module `{}` is out of the scanner's sight; {OUT_OF_SIGHT} in a module at its path-derived file", m.ident),
            );
            return;
        }
        if m.content.is_some() {
            self.modules.push(m.ident.to_string());
            syn::visit::visit_item_mod(self, m);
            self.modules.pop();
        }
    }

    fn visit_macro(&mut self, mac: &'ast syn::Macro) {
        let name = mac
            .path
            .segments
            .last()
            .map_or_else(String::new, |s| s.ident.to_string());
        if name == "include" {
            let target = syn::parse2::<syn::LitStr>(mac.tokens.clone())
                .ok()
                .map(|l| self.dir.join(l.value()));
            let sees_kernel = target
                .and_then(|p| std::fs::read_to_string(p).ok())
                .is_none_or(|t| t.contains("kernel("));
            if sees_kernel {
                self.refuse(mac.span(), format!("an `include!`d file holds (or may hold) a `kernel(` claim out of the scanner's sight; {OUT_OF_SIGHT}"));
            }
        } else if has_kernel_call(mac.tokens.clone()) {
            self.refuse(mac.span(), format!("a `kernel(` inside the macro `{name}!` is out of the scanner's sight; {OUT_OF_SIGHT}"));
        }
    }

    fn visit_item_macro(&mut self, m: &'ast syn::ItemMacro) {
        if m.mac.path.is_ident("macro_rules") && has_kernel_call(m.mac.tokens.clone()) {
            self.refuse(m.span(), format!("a `kernel(` inside `macro_rules!` is out of the scanner's sight; {OUT_OF_SIGHT}"));
            return;
        }
        syn::visit::visit_item_macro(self, m);
    }
}

/// The registry TOML: one `[kernel."<id>"]` table per kernel; `lean_root` roots each derived theorem name.
///
/// # Panics
/// Never in practice: a table of strings and string arrays always serializes to TOML.
#[must_use]
pub fn render(lean_root: &str, entries: &[Entry]) -> String {
    let mut kernels = toml::Table::new();
    for e in entries {
        let mut row = toml::Table::new();
        let list =
            |v: &[String]| toml::Value::Array(v.iter().cloned().map(toml::Value::String).collect());
        row.insert("hash".into(), e.hash.clone().into());
        row.insert("proof".into(), e.attr.proof.as_str().into());
        row.insert("theorem".into(), derive_theorem(lean_root, &e.id).into());
        row.insert("source".into(), e.source.clone().into());
        row.insert("statement".into(), e.attr.statement.clone().into());
        row.insert("pre".into(), list(&e.attr.pre));
        row.insert("refs".into(), list(&e.attr.refs));
        kernels.insert(e.id.clone(), row.into());
    }
    let mut root = toml::Table::new();
    root.insert("kernel".into(), kernels.into());
    toml::to_string(&root).expect("a table of strings always renders")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn module_paths() {
        let src = Path::new("c/src");
        assert_eq!(
            module_path(src, Path::new("c/src/lib.rs")),
            Vec::<String>::new()
        );
        assert_eq!(
            module_path(src, Path::new("c/src/main.rs")),
            Vec::<String>::new()
        );
        assert_eq!(module_path(src, Path::new("c/src/a/mod.rs")), vec!["a"]);
        assert_eq!(module_path(src, Path::new("c/src/a/b.rs")), vec!["a", "b"]);
        assert_eq!(
            module_path(src, Path::new("c/src/a/lib.rs")),
            vec!["a", "lib"]
        );
    }

    #[test]
    fn prefixes_collide_when_one_extends_another() {
        let c = |s: &str| (s.to_owned(), PathBuf::new());
        assert_eq!(prefix_collisions(&[c("a/b"), c("a/b/c")]).len(), 1);
        assert_eq!(
            prefix_collisions(&[c("a/b"), c("a/bc"), c("a_b/c")]),
            Vec::<Refusal>::new()
        );
    }

    #[test]
    fn kernel_calls_are_found_in_nested_groups() {
        assert!(has_kernel_call(
            "{ #[kernel(leaf = \"a\")] fn f() {} }".parse().unwrap()
        ));
        assert!(!has_kernel_call("kernel + kernel_x(1)".parse().unwrap()));
    }
}

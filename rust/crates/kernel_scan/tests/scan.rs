use std::path::PathBuf;

fn fixture(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("fixtures")
        .join(name)
}

#[test]
fn derives_ids_from_crate_and_module_paths() {
    let entries = kernel_scan::scan(&fixture("ok")).expect("ok fixture scans");
    let ids: Vec<&str> = entries.iter().map(|e| e.id.as_str()).collect();
    assert_eq!(
        ids,
        [
            "compile.discretize.lagrange.iso_p2.inner.area",
            "compile.discretize.lagrange.iso_p2.stiffness",
            "compile.discretize.lumped_mass",
            "models.geometry.polygon.area",
        ]
    );
    let toml = kernel_scan::render("Lab", &entries);
    assert!(
        toml.contains("[kernel.\"compile.discretize.lagrange.iso_p2.stiffness\"]"),
        "{toml}"
    );
    assert!(
        toml.contains("theorem = \"Lab.Compile.Discretize.Lagrange.IsoP2.Stiffness.statement\""),
        "{toml}"
    );
    assert!(toml.contains("proof = \"required\""), "{toml}");
    assert!(
        toml.contains("source = \"rust/crates/compile/discretize/src/lagrange/iso_p2.rs:1\""),
        "{toml}"
    );
    assert!(toml.contains("refs = [\"zienkiewicz2013\"]"), "{toml}");
    let parsed: toml::Table = toml.parse().unwrap();
    assert_eq!(parsed["kernel"].as_table().unwrap().len(), 4);
}

#[test]
fn refuses_a_duplicate_id() {
    let refusals = kernel_scan::scan(&fixture("duplicate")).unwrap_err();
    assert_eq!(refusals.len(), 1, "{refusals:?}");
    assert!(
        refusals[0]
            .message
            .contains("duplicate kernel id `models.geometry.area`"),
        "{refusals:?}"
    );
    assert_eq!(
        refusals[0].source,
        "rust/crates/models/geometry/src/lib.rs:4"
    );
}

#[test]
fn refuses_a_kernel_inside_macro_rules() {
    let refusals = kernel_scan::scan(&fixture("macro_rules")).unwrap_err();
    assert_eq!(refusals.len(), 1, "{refusals:?}");
    assert!(refusals[0].message.contains("macro_rules!"), "{refusals:?}");
    assert!(
        refusals[0].message.contains("annotate the expanded fn"),
        "{refusals:?}"
    );
}

fn refused(name: &str) -> Vec<String> {
    kernel_scan::scan(&fixture(name))
        .unwrap_err()
        .iter()
        .map(ToString::to_string)
        .collect()
}

fn assert_one(refusals: &[String], cause: &str, door: &str) {
    assert!(
        refusals
            .iter()
            .any(|r| r.contains(cause) && r.contains(door)),
        "{refusals:?}"
    );
}

#[test]
fn refuses_a_kernel_in_an_included_file() {
    assert_one(&refused("include"), "`include!`d file", "door:");
}

#[test]
fn refuses_a_path_module() {
    let r = refused("path");
    assert_eq!(r.len(), 1, "{r:?}");
    assert_one(&r, "`#[path]` module `moved`", "door:");
}

#[test]
fn refuses_a_cfg_attr_path_module() {
    let r = refused("cfg_attr_path");
    assert_eq!(r.len(), 1, "{r:?}");
    assert_one(&r, "`#[path]` module `moved`", "door:");
}

#[test]
fn refuses_a_kernel_inside_a_macro_call() {
    let r = refused("in_macro");
    assert_eq!(r.len(), 1, "{r:?}");
    assert_one(&r, "inside the macro `wrap!`", "annotate the expanded fn");
}

#[test]
fn refuses_a_crate_directory_outside_the_grammar() {
    let r = refused("bad_crate_name");
    assert_eq!(r.len(), 1, "{r:?}");
    assert_one(&r, "`Geo-Metry`", "door: rename");
}

#[test]
fn refuses_two_ids_deriving_one_theorem() {
    let r = refused("theorem_collision");
    assert_eq!(r.len(), 1, "{r:?}");
    assert_one(
        &r,
        "theorem `<lean_root>.Models.Geometry.P2.statement`",
        "door:",
    );
}

#[test]
fn refuses_kernels_in_binary_crate_roots() {
    let r = refused("bin");
    assert_eq!(r.len(), 2, "{r:?}");
    assert_one(
        &r,
        "src/main.rs",
        "door: put the kernel in the library crate",
    );
    assert_one(
        &r,
        "src/bin/tool.rs",
        "door: put the kernel in the library crate",
    );
}

#[test]
fn refuses_colliding_crate_prefixes_through_scan() {
    let repo = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join("prefix_collision");
    for (krate, leaf) in [("models/geometry", "a"), ("models/geometry/extra", "b")] {
        let dir = repo.join("rust").join("crates").join(krate);
        std::fs::create_dir_all(dir.join("src")).unwrap();
        std::fs::write(dir.join("Cargo.toml"), "[package]\nname = \"x\"\n").unwrap();
        std::fs::write(
            dir.join("src").join("lib.rs"),
            format!("#[kernel(leaf = \"{leaf}\", statement = \"s\")]\npub fn f() {{}}\n"),
        )
        .unwrap();
    }
    let r: Vec<String> = kernel_scan::scan(&repo)
        .unwrap_err()
        .iter()
        .map(ToString::to_string)
        .collect();
    assert_one(
        &r,
        "crate id prefix `models.geometry.extra` collides",
        "door: rename",
    );
}

#[test]
fn scanning_is_deterministic() {
    let render = || kernel_scan::render("Lab", &kernel_scan::scan(&fixture("ok")).unwrap());
    assert_eq!(render().as_bytes(), render().as_bytes());
}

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

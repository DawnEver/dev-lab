//! `kernel-scan --repo <path> --lean-root <Namespace> --out <file>`: writes the kernel registry, or lists every
//! refusal and exits 1. `--lean-root` is the consuming lab's Lean root namespace (each theorem name derives from it).

use std::path::PathBuf;
use std::process::ExitCode;

const USAGE: &str = "usage: kernel-scan --repo <path> --lean-root <Namespace> --out <file>";

fn main() -> ExitCode {
    let mut args = std::env::args().skip(1);
    let (mut repo, mut root, mut out) = (None, None, None);
    while let Some(flag) = args.next() {
        match flag.as_str() {
            "--repo" => repo = args.next().map(PathBuf::from),
            "--lean-root" => root = args.next(),
            "--out" => out = args.next().map(PathBuf::from),
            other => {
                eprintln!("kernel-scan: unknown argument `{other}`; {USAGE}");
                return ExitCode::from(2);
            }
        }
    }
    let (Some(repo), Some(root), Some(out)) = (repo, root, out) else {
        eprintln!("kernel-scan: --repo, --lean-root and --out are required; {USAGE}");
        return ExitCode::from(2);
    };
    match kernel_scan::scan(&repo) {
        Ok(entries) => {
            if let Some(dir) = out.parent().filter(|d| !d.as_os_str().is_empty()) {
                if let Err(e) = std::fs::create_dir_all(dir) {
                    eprintln!("kernel-scan: cannot create {} ({e})", dir.display());
                    return ExitCode::FAILURE;
                }
            }
            if let Err(e) = std::fs::write(&out, kernel_scan::render(&root, &entries)) {
                eprintln!("kernel-scan: cannot write {} ({e})", out.display());
                return ExitCode::FAILURE;
            }
            println!(
                "kernel-scan: {} kernel(s) -> {}",
                entries.len(),
                out.display()
            );
            ExitCode::SUCCESS
        }
        Err(refusals) => {
            eprintln!("kernel-scan: {} refusal(s):", refusals.len());
            for r in refusals {
                eprintln!("  {r}");
            }
            ExitCode::FAILURE
        }
    }
}

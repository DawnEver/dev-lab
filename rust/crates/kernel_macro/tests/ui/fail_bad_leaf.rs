use kernel_macro::kernel;

#[kernel(leaf = "Ident.f", statement = "identity")]
fn f(x: f64) -> f64 {
    x
}

fn main() {
    let _ = f(1.0);
}

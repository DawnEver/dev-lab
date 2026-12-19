use kernel_macro::kernel;

#[kernel(leaf = "f", statement = "identity", statement = "again")]
fn f(x: f64) -> f64 {
    x
}

fn main() {
    let _ = f(1.0);
}

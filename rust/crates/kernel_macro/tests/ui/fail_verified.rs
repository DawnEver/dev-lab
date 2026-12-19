use kernel_macro::kernel;

#[kernel(leaf = "f", statement = "identity", verified = true)]
fn f(x: f64) -> f64 {
    x
}

fn main() {
    let _ = f(1.0);
}

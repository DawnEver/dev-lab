use kernel_macro::kernel;

#[kernel(leaf = "s", statement = "a struct is no kernel")]
struct S;

fn main() {
    let _ = S;
}

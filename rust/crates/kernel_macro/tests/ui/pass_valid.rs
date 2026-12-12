use kernel_macro::kernel;

/// Sums a slice.
#[kernel(leaf = "sum", statement = "returns the sum of x", pre = ["x is finite"], refs = ["knuth"], proof = none)]
pub fn sum(x: &[f64]) -> f64 {
    x.iter().sum()
}

struct S;

impl S {
    #[kernel(leaf = "twice", statement = "returns 2 v", proof = required)]
    fn twice(&self, v: f64) -> f64 {
        2.0 * v
    }
}

fn main() {
    assert_eq!(sum(&[1.0, 2.0]), 3.0);
    assert_eq!(S.twice(1.5), 3.0);
}

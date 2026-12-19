#[kernel(
    leaf = "stiffness",
    statement = "K is symmetric   positive semi-definite",
    pre = ["every element has positive area"],
    refs = ["zienkiewicz2013"],
    proof = required
)]
pub fn stiffness(nodes: &[[f64; 2]]) -> Vec<f64> {
    Vec::with_capacity(nodes.len())
}

mod inner {
    struct Element;

    impl Element {
        #[kernel(leaf = "area", statement = "the signed area of the element")]
        fn area(&self) -> f64 {
            0.0
        }
    }
}

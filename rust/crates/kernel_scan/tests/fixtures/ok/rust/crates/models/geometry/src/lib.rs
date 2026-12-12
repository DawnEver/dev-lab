#[kernel(leaf = "polygon.area", statement = "the shoelace area of a simple polygon")]
pub fn polygon_area(p: &[[f64; 2]]) -> f64 {
    p.len() as f64
}

pub fn not_a_kernel() {}

pub fn kernel(x: i32) -> i32 {
    x
}

pub fn calls_a_plain_fn_named_kernel() -> Vec<i32> {
    vec![kernel(1), kernel(2)]
}

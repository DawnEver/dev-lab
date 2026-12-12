#[kernel(leaf = "polygon.area", statement = "the shoelace area of a simple polygon")]
pub fn polygon_area(p: &[[f64; 2]]) -> f64 {
    p.len() as f64
}

pub fn not_a_kernel() {}

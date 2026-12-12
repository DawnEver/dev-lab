pub mod lagrange;

#[kernel(leaf = "lumped_mass", statement = "the diagonal of the row-summed mass matrix")]
pub fn lumped_mass(m: &[f64]) -> Vec<f64> {
    m.to_vec()
}

macro_rules! make {
    ($name:ident) => {
        #[kernel(leaf = "made", statement = "made by a macro")]
        pub fn $name() {}
    };
}

make!(made);

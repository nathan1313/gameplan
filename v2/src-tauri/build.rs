fn main() {
    tauri_build::build();
    println!(
        "cargo:rustc-env=GAMEPLAN_VERSION={}",
        env!("CARGO_PKG_VERSION")
    );
}

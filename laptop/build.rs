use std::{env, fs, path::PathBuf, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=jarvis.ico");
    println!("cargo:rerun-if-changed=build.rs");
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());

    // Microsoft's loader for this kind of processor, as it comes with webview2-com-sys. src/loader.rs puts it in the program
    let kind = if env::var("CARGO_CFG_TARGET_ARCH").unwrap() == "aarch64" { "arm64" } else { "x64" };
    let about = Command::new(env::var("CARGO").unwrap()).args(["metadata", "--format-version=1", "--offline"]).output().expect("cargo metadata");
    let about = String::from_utf8(about.stdout).unwrap().replace("\\\\", "/");
    let named = about.find("/webview2-com-sys-").expect("webview2-com-sys") + 1;
    let (start, end) = (about[..named].rfind('"').unwrap() + 1, named + about[named..].find('/').unwrap());
    fs::copy(PathBuf::from(&about[start..end]).join(kind).join("WebView2Loader.dll"), out.join("WebView2Loader.dll")).expect("the loader");

    // The icon and the name that Windows shows
    let mut parts = winresource::WindowsResource::new();
    parts.set_icon("jarvis.ico").set("ProductName", "Jarvis").set("FileDescription", "Jarvis");
    if env::var("CARGO_CFG_TARGET_ENV").unwrap() == "msvc" {
        parts.compile().expect("the icon");
    } else {
        // Built with Zig (build.cmd), which has its own tool for this
        let (from, to) = (out.join("jarvis.rc"), out.join("jarvis.res"));
        parts.write_resource_file(&from).expect("the icon");
        let done = Command::new(".build/Scripts/python.exe").args(["-m", "ziglang", "rc", "/:auto-includes", "none", "/fo"]).arg(&to).arg("--").arg(&from).status().expect("run build.cmd");
        assert!(done.success(), "the icon");
        println!("cargo:rustc-link-arg-bins={}", to.display());
    }
}

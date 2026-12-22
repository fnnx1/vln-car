use std::{env, path::PathBuf, process::Command};
fn main() {
    let arm = env::var("CARGO_CFG_TARGET_ARCH").unwrap() == "arm";
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let sys = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../target/native/sys");
    let mut libs = vec![
        "opencv_core",
        "opencv_imgproc",
        "opencv_imgcodecs",
        "opencv_video",
        "stdc++",
    ];
    if arm {
        libs.extend(["opencv_calib3d", "xrt_coreutil", "xrt_core"]);
        println!("cargo:rustc-link-search={}", sys.display());
        println!("cargo:rustc-link-arg=-Wl,--allow-shlib-undefined");
    } else {
        libs.extend(["opencv_features", "opencv_geometry"]);
    }
    let mut objects = vec![];
    for src in ["vision.cpp", "dma.c", "../vision/camera.c"] {
        if !arm && src != "vision.cpp" {
            continue;
        }
        let cpp = src.ends_with(".cpp");
        let obj = out.join(format!("{}.o", src.rsplit('/').next().unwrap()));
        let compiler = if cpp { "g++" } else { "gcc" };
        let mut cmd = if arm {
            Command::new(format!("arm-linux-gnueabihf-{compiler}"))
        } else {
            Command::new(compiler)
        };
        if arm {
            if cfg!(feature = "fused-score") {
                cmd.arg("-DFUSED_SCORE");
                println!("cargo:rerun-if-changed=score/model.hpp");
            }
            cmd.args([
                "-Wno-psabi",
                "-DBOARD",
                "-DVLN_CAPTURE_ONLY",
                "-mcpu=cortex-a9",
                "-mfpu=neon",
                "-I",
            ])
            .arg(sys.join("opencv4"))
            .arg("-I")
            .arg(sys.join("xrt"))
            .args(["-idirafter", "/usr/include"]);
        } else {
            cmd.args(["-std=c++20", "-I/usr/include/opencv5"]);
        }
        assert!(cmd
            .args(["-O3", "-fPIC", "-c", src, "-o"])
            .arg(&obj)
            .status()
            .unwrap()
            .success());
        println!("cargo:rerun-if-changed={src}");
        objects.push(obj);
    }
    let ar = if arm { "arm-linux-gnueabihf-ar" } else { "ar" };
    assert!(Command::new(ar)
        .arg("crs")
        .arg(out.join("libground.a"))
        .args(objects)
        .status()
        .unwrap()
        .success());
    println!("cargo:rustc-link-search={}", out.display());
    println!("cargo:rustc-link-lib=static=ground");
    for lib in libs {
        println!("cargo:rustc-link-lib={lib}");
    }
}

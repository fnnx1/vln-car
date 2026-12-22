// Run the same generated packets on ARM as in the RTL tests.
// No file input, camera, HTTP, motor access, or bitstream switching.
#[cfg(target_arch = "arm")]
use std::time::Instant;
#[cfg(target_arch = "arm")]
extern "C" {
    fn compute_init() -> i32;
    fn compute_run(src: *const u32, bytes: u32, dst: *mut u32, expected: u32) -> i32;
}
fn packets(src: &str) -> Vec<Vec<u32>> {
    let mut list = vec![];
    let mut v = vec![];
    for line in src.lines() {
        let (w, last) = line.split_once(' ').unwrap();
        v.push(u32::from_str_radix(w, 16).unwrap());
        if last == "1" {
            list.push(std::mem::take(&mut v))
        } else {
            assert_eq!(last, "0")
        }
    }
    assert!(v.is_empty() && !list.is_empty());
    list
}
fn main() {
    let inputs = packets(include_str!("../target/compute/input.txt"));
    let outputs = packets(include_str!("../target/compute/output.txt"));
    assert_eq!(inputs.len(), outputs.len());
    #[cfg(target_arch = "arm")]
    assert_eq!(unsafe { compute_init() }, 0, "XRT/FPGA initialization");
    let mut words = 0;
    for (i, (src, gold)) in inputs.iter().zip(&outputs).enumerate() {
        assert!(src.len() <= 65536 && gold.len() <= 131072 && gold.len() % 2 == 0);
        words += gold.len();
        #[cfg(target_arch = "arm")]
        {
            let mut out = vec![0u32; gold.len()];
            let mut us = vec![];
            for _ in 0..21 {
                for (d, &g) in out.iter_mut().zip(gold) {
                    *d = !g
                }
                let start = Instant::now();
                assert_eq!(
                    unsafe {
                        compute_run(
                            src.as_ptr(),
                            src.len() as u32 * 4,
                            out.as_mut_ptr(),
                            out.len() as u32 * 4,
                        )
                    },
                    0,
                    "DMA packet {}",
                    i + 1
                );
                us.push(start.elapsed().as_nanos() as f64 / 1000.);
                for (j, (&a, &b)) in out.iter().zip(gold).enumerate() {
                    assert_eq!(a, b, "packet {} word {}", i + 1, j)
                }
            }
            us.sort_by(f64::total_cmp);
            println!(
                "packet {} in={} out={} DMA+copy us p50={:.1} p95={:.1}",
                i + 1,
                src.len() * 4,
                gold.len() * 4,
                us[10],
                us[19]
            );
        }
        #[cfg(not(target_arch = "arm"))]
        let _ = i;
    }
    println!(
        "{} packets, {words} expected output words, ARM DMA enabled={}",
        inputs.len(),
        cfg!(target_arch = "arm")
    );
}

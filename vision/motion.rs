#![no_std]
// C ABI for a fixed 640x480 YUYV input, 160x120 grayscale output.
// Caller supplies aligned, disjoint buffers of the indicated sizes.
#[no_mangle]
pub extern "C" fn gray(raw: &[u8; 614400], out: &mut [u8; 19200]) {
    for y in 0..120 {
        for x in 0..160 {
            let i = y * 5120 + x * 8;
            let mut sum = 0u16;
            for j in 0..4 {
                for k in 0..4 {
                    sum += raw[i + j * 1280 + k * 2] as u16;
                }
            }
            out[19199 - y * 160 - x] = (sum >> 4) as u8;
        }
    }
}
#[no_mangle]
pub extern "C" fn pack_tiles(a: &[u8; 19200], b: &[u8; 19200], out: &mut [u32; 19200]) {
    for t in 0..48 {
        for y in 0..20 {
            for x in 0..20 {
                let i = (t / 8 * 20 + y) * 160 + t % 8 * 20 + x;
                out[t * 400 + y * 20 + x] = a[i] as u32 | ((b[i] as u32) << 8);
            }
        }
    }
}
#[no_mangle]
pub extern "C" fn reference(p: &[u32; 19200], out: &mut [u32; 8112]) {
    for t in 0..48 {
        for d in 0..169 {
            let mut sum = 0;
            for y in 0..8 {
                for x in 0..8 {
                    let i = t * 400 + y * 20 + x;
                    sum += (p[i + 126] & 255).abs_diff(p[i + d / 13 * 20 + d % 13] >> 8);
                }
            }
            out[t * 169 + d] = sum;
        }
    }
}
// Median flow of unambiguous interior matches, in downsampled pixels/frame.
#[no_mangle]
pub extern "C" fn estimate(cost: &[u32; 8112], state: &mut [i32; 3]) {
    let mut xs = [0; 48];
    let mut ys = [0; 48];
    let mut n = 0;
    for row in cost.chunks_exact(169) {
        let (mut best, mut second, mut idx) = (u32::MAX, u32::MAX, 0);
        for (i, &v) in row.iter().enumerate() {
            if v < best {
                second = best;
                best = v;
                idx = i;
            } else if v < second {
                second = v;
            }
        }
        let (x, y) = ((idx % 13) as i32 - 6, (idx / 13) as i32 - 6);
        if x.abs() < 6 && y.abs() < 6 && second - best >= 64 && best < 1280 {
            xs[n] = x;
            ys[n] = y;
            n += 1;
        }
    }
    for a in [&mut xs, &mut ys] {
        for i in 1..n {
            let mut j = i;
            while j > 0 && a[j] < a[j - 1] {
                a.swap(j, j - 1);
                j -= 1;
            }
        }
    }
    *state = [xs[n / 2], ys[n / 2], n as i32];
}

#[cfg(not(test))]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    extern "C" {
        fn abort() -> !;
    }
    unsafe { abort() }
}

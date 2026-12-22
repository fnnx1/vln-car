// Single-thread CPU comparison for packets 4 and 13. Reads already
// prepared inputs. No DMA or device access, same 64-bit result layout.
use std::{hint::black_box, time::Instant};
fn packet(text: &str, index: usize) -> Vec<u32> {
    let mut id = 1;
    let mut out = vec![];
    for line in text.lines() {
        let (w, last) = line.split_once(' ').unwrap();
        if id == index {
            out.push(u32::from_str_radix(w, 16).unwrap())
        }
        if last == "1" {
            id += 1
        }
    }
    out
}
fn load(words: &mut &[u32]) -> Vec<i16> {
    assert_eq!(words[0] >> 29, 0);
    let n = ((words[1] >> 11) & 4095) as usize * 16;
    let (a, b) = words[3..].split_at(n);
    *words = b;
    a.iter()
        .flat_map(|&w| [w as i16, (w >> 16) as i16])
        .collect()
}
fn multiply(a: &[i16], b: &[i16], o: &mut [i64]) {
    for (row, out) in a.chunks_exact(32).zip(o.chunks_exact_mut(32)) {
        let mut sums = [0i64; 32];
        for (&x, y) in row.iter().zip(b.chunks_exact(32)) {
            for j in 0..32 {
                sums[j] += x as i64 * y[j] as i64;
            }
        }
        out.copy_from_slice(&sums);
    }
}
fn chain(a: &[i16], b: &[i16], c: &[i16], o: &mut [i64]) {
    multiply(a, b, o);
    let mut tmp = [0i16; 1024];
    for (t, &x) in tmp.iter_mut().zip(o.iter()) {
        *t = (x >> 17).clamp(-32768, 32767) as i16;
    }
    multiply(&tmp, c, o);
}
fn windows(a: &[i16], b: &[i16], c: &[i16], o: &mut [i64]) {
    let mut dst = o.chunks_exact_mut(5);
    for y in [0, 15, 30, 45] {
        for x in (0..12).map(|i| i * 27 + 6) {
            let mut s = [0i64; 5];
            for j in y..y + 15 {
                let off = j * 320 + x;
                for ((&u, &v), &w) in a[off..off + 15]
                    .iter()
                    .zip(&b[off..off + 15])
                    .zip(&c[off..off + 15])
                {
                    let (u, v, w) = (u as i64, v as i64, w as i64);
                    s[0] += u * u;
                    s[1] += u * v;
                    s[2] += v * v;
                    s[3] += u * w;
                    s[4] += v * w;
                }
            }
            dst.next().unwrap().copy_from_slice(&s);
        }
    }
}
fn main() {
    for id in [4, 13] {
        let input = packet(include_str!("../target/compute/input.txt"), id);
        let expected = packet(include_str!("../target/compute/output.txt"), id);
        let mut src = &input[..];
        let (a, b, c) = (load(&mut src), load(&mut src), load(&mut src));
        let gold: Vec<i64> = expected
            .chunks_exact(2)
            .map(|p| p[0] as i64 | ((p[1] as i64) << 32))
            .collect();
        let mut o = vec![0; gold.len()];
        let run = if id == 4 { chain } else { windows };
        let mut us = vec![];
        for _ in 0..21 {
            o.fill(i64::MIN);
            let start = Instant::now();
            run(
                black_box(&a),
                black_box(&b),
                black_box(&c),
                black_box(&mut o),
            );
            us.push(start.elapsed().as_nanos() as f64 / 1000.);
            assert_eq!(o, gold);
        }
        us.sort_by(f64::total_cmp);
        println!(
            "packet {id} CPU exact={} runs=21 us p50={:.1} p95={:.1}",
            o.len(),
            us[10],
            us[19]
        );
    }
}

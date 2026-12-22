mod program;
use program::*;
use std::{
    fs::File,
    io::{BufWriter, Write},
};
fn matmul(a: &[i16], b: &[i16], k: usize, n: usize) -> Vec<i64> {
    a.chunks(k)
        .flat_map(|row| {
            (0..n).map(move |j| {
                row.iter()
                    .enumerate()
                    .map(|(i, &v)| v as i64 * b[i * n + j] as i64)
                    .sum()
            })
        })
        .collect()
}
fn narrow(x: &[i64], s: u8) -> Vec<i16> {
    x.iter()
        .map(|v| (v >> s).clamp(-32768, 32767) as i16)
        .collect()
}
fn main() {
    let mut input = BufWriter::new(File::create("input.txt").unwrap());
    let mut output = BufWriter::new(File::create("output.txt").unwrap());
    let mut count = 0;
    let mut send = |p: Program, gold: Vec<i64>| {
        let (words, n) = p.finish();
        assert_eq!(gold.len() * 2, n);
        for (i, w) in words.iter().enumerate() {
            writeln!(input, "{w:08x} {}", (i + 1 == words.len()) as u8).unwrap()
        }
        for (i, &v) in gold.iter().enumerate() {
            writeln!(
                output,
                "{:08x} 0\n{:08x} {}",
                v as u32,
                (v >> 32) as u32,
                (i + 1 == gold.len()) as u8
            )
            .unwrap()
        }
        count += 1;
    };
    let mut seed = 20261222u32;
    let mut rand = |n| -> Vec<i16> {
        (0..n)
            .map(|_| {
                seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                (seed >> 16) as i16
            })
            .collect()
    };
    for (m, k, n, r, s) in [
        (1, 1, 1, 1, 0),
        (3, 2, 7, 5, 31),
        (5, 15, 8, 17, 10),
        (32, 32, 32, 32, 17),
        (10, 31, 29, 11, 16),
    ] {
        let mut p = Program::default();
        let (a, b, c) = (rand(m * k), rand(k * n), rand(n * r));
        let (x, y, z) = (p.load(k, &a), p.load(n, &b), p.load(r, &c));
        let t = p.matmul(x, y, s, false);
        p.matmul(t, z, 0, true);
        send(p, matmul(&narrow(&matmul(&a, &b, k, n), s), &c, n, r));
    }
    for n in [1, 5, 15, 31, 32] {
        let mut p = Program::default();
        let (a, b, c) = (rand(3 * n), rand(3 * n), rand(3 * n));
        let (x, y, d) = (p.load(n, &a), p.load(n, &b), p.load(n, &c));
        p.mac(x, y, d, 13, true);
        p.mac(x, y, d, 0, true);
        let f = |bias: &[i16]| -> Vec<i64> {
            (0..a.len())
                .map(|i| a[i] as i64 * b[i] as i64 + bias[i] as i64)
                .collect()
        };
        let mut v = f(&c);
        v.extend(f(&narrow(&v, 13)));
        send(p, v);
    }
    // Extreme signed products require more than 32 bits.
    let mut p = Program::default();
    let t = p.load(32, &[-32768; 1024]);
    p.matmul(t, t, 0, true);
    send(p, vec![1i64 << 35; 1024]);
    // LK normal equations, patches crossing 32-lane boundaries, same planes reused.
    let mut p = Program::default();
    let (w, h) = (160, 120);
    let planes = [rand(w * h), rand(w * h), rand(w * h)];
    let tiles = planes.each_ref().map(|v| p.image(w, v));
    let mut gold = vec![];
    for (x, y, cols, rows) in [
        (0, 0, 1, 1),
        (27, 2, 15, 15),
        (31, 3, 32, 16),
        (145, 105, 15, 15),
        (64, 0, 32, 120),
    ] {
        for (u, v) in [(0, 0), (0, 1), (1, 1), (0, 2), (1, 2), (2, 3)] {
            p.window(
                tiles[u],
                tiles.get(v).copied(),
                w / 32,
                [x, y],
                [cols, rows],
                0,
                true,
            );
            let mut s = 0i64;
            for j in y..y + rows {
                for i in x..x + cols {
                    let idx = j * w + i;
                    s += planes[u][idx] as i64 * planes.get(v).map_or(1, |r| r[idx]) as i64;
                }
            }
            gold.push(s);
        }
    }
    send(p, gold);
    println!("Rust reference: {count} programs");
}

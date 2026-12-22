//! Checked AXI packet builder. All offsets and strides are in 32-lane rows.
//! Programs start with no initialized memory. Only completed writes are visible.
use std::ops::Range;
pub const LANES: usize = 32;
pub const ROWS: usize = 2048;
pub struct Program {
    words: Vec<u32>,
    outputs: usize,
    last_emit: bool,
    next: usize,
    loaded: [bool; ROWS],
}
#[derive(Clone, Copy, Debug)]
pub struct Tile {
    base: usize,
    rows: usize,
    cols: usize,
}
impl Tile {
    fn range(self) -> Range<usize> {
        self.base..self.base + self.rows
    }
}
impl Default for Program {
    fn default() -> Self {
        Self {
            words: vec![],
            outputs: 0,
            last_emit: false,
            next: 0,
            loaded: [false; ROWS],
        }
    }
}
impl Program {
    fn alloc(&mut self, rows: usize, cols: usize) -> Tile {
        assert!((1..=ROWS - self.next).contains(&rows) && (1..=LANES).contains(&cols));
        let t = Tile {
            base: self.next,
            rows,
            cols,
        };
        self.next += rows;
        t
    }
    fn check(&self, t: Tile) {
        assert!(t.range().end <= self.next && self.loaded[t.range()].iter().all(|&x| x));
    }
    fn header(
        &mut self,
        op: u32,
        a: usize,
        b: usize,
        d: Tile,
        rows: usize,
        width: usize,
        arg: u32,
        emit: bool,
    ) {
        assert!(d.range().end <= self.next);
        self.words.extend([
            op << 29 | (emit as u32) << 28 | (b as u32) << 11 | a as u32,
            (width as u32) << 23 | (rows as u32) << 11 | d.base as u32,
            arg,
        ]);
        self.last_emit = emit;
        self.loaded[d.range()].fill(true);
        if emit {
            self.outputs += 2 * d.rows * d.cols
        }
    }
    pub fn load(&mut self, cols: usize, x: &[i16]) -> Tile {
        assert!(cols > 0 && x.len() % cols == 0);
        let d = self.alloc(x.len() / cols, cols);
        self.header(0, 0, 0, d, d.rows, cols, 0, false);
        for row in x.chunks(cols) {
            let mut v = [0i16; 32];
            v[..cols].copy_from_slice(row);
            self.words.extend(
                v.chunks_exact(2)
                    .map(|p| p[0] as u16 as u32 | ((p[1] as u32) << 16)),
            );
        }
        d
    }
    pub fn matmul(&mut self, a: Tile, b: Tile, shift: u8, emit: bool) -> Tile {
        self.check(a);
        self.check(b);
        assert!(a.cols == b.rows && shift < 32);
        let d = self.alloc(a.rows, b.cols);
        self.header(
            2,
            a.base,
            b.base,
            d,
            a.rows,
            b.cols,
            (shift as u32) << 27 | a.cols as u32,
            emit,
        );
        d
    }
    pub fn mac(&mut self, a: Tile, b: Tile, d: Tile, shift: u8, emit: bool) {
        for t in [a, b, d] {
            self.check(t);
            assert_eq!((t.rows, t.cols), (d.rows, d.cols))
        }
        assert!(shift < 32);
        self.header(
            1,
            a.base,
            b.base,
            d,
            d.rows,
            d.cols,
            (shift as u32) << 27,
            emit,
        )
    }
    // Width-32 image strips are adjacent within each image row.
    pub fn image(&mut self, width: usize, x: &[i16]) -> Tile {
        assert!(width > 0 && width <= ROWS * 32 && x.len() % width == 0);
        let pitch = width.div_ceil(32) * 32;
        let mut padded = vec![0; x.len() / width * pitch];
        for (a, b) in x.chunks(width).zip(padded.chunks_mut(pitch)) {
            b[..width].copy_from_slice(a)
        }
        self.load(32, &padded)
    }
    pub fn window(
        &mut self,
        a: Tile,
        b: Option<Tile>,
        pitch: usize,
        xy: [usize; 2],
        size: [usize; 2],
        shift: u8,
        emit: bool,
    ) -> Tile {
        let [x, y] = xy;
        let [w, h] = size;
        let other = b.unwrap_or(a);
        assert!((1..1024).contains(&pitch) && shift < 32 && (1..=32).contains(&w) && h > 0);
        for t in [a, other] {
            self.check(t);
            assert_eq!(t.cols, 32);
            assert!(x <= pitch * 32 - w && h <= t.rows / pitch && y <= t.rows / pitch - h);
        }
        let offset = y * pitch + x / 32;
        let d = self.alloc(1, 1);
        let arg =
            (shift as u32) << 27 | ((x % 32) as u32) << 20 | (pitch as u32) << 10 | pitch as u32;
        self.header(
            if b.is_some() { 3 } else { 4 },
            a.base + offset,
            other.base + offset,
            d,
            h,
            w,
            arg,
            emit,
        );
        d
    }
    pub fn finish(self) -> (Vec<u32>, usize) {
        let n = self.words.len();
        assert!(n >= 3 && self.last_emit && self.outputs > 0);
        (self.words, self.outputs)
    }
}

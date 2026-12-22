// ZIP32 stored entries. Bounded to 24 re-encoded 640x480 JPEGs + manifest.
use super::*;
fn u16le(b: &mut Vec<u8>, n: u16) {
    b.extend(n.to_le_bytes())
}
fn u32le(b: &mut Vec<u8>, n: usize) {
    b.extend((n as u32).to_le_bytes())
}
pub fn archive(shots: &[Arc<Frame>]) -> Option<Vec<u8>> {
    let (mut out, mut directory, mut manifest) = (vec![], vec![], vec![]);
    let mut entry = |name: &str, bytes: &[u8]| {
        let off = out.len();
        let mut fields = vec![];
        for v in [20, 0, 0, 0, 33] {
            u16le(&mut fields, v)
        }
        fields.extend(crc32fast::hash(bytes).to_le_bytes());
        u32le(&mut fields, bytes.len());
        u32le(&mut fields, bytes.len());
        u16le(&mut fields, name.len() as u16);
        u16le(&mut fields, 0);
        out.extend(b"PK\x03\x04");
        out.extend(&fields);
        out.extend(name.as_bytes());
        out.extend(bytes);
        directory.extend(b"PK\x01\x02");
        u16le(&mut directory, 20);
        directory.extend(fields);
        directory.extend([0; 10]);
        u32le(&mut directory, off);
        directory.extend(name.as_bytes());
    };
    for (i, f) in shots.iter().enumerate() {
        let name = format!("view-{:02}.jpg", i + 1);
        entry(&name, &vision::rotate(&f.jpg)?);
        manifest.push(json!({"file":name,"seq":f.seq,"monotonic_s":f.ts,"yaw_deg":null}));
    }
    entry("views.json", &serde_json::to_vec_pretty(&manifest).ok()?);
    let start = out.len();
    out.extend(&directory);
    out.extend(b"PK\x05\x06");
    u32le(&mut out, 0);
    for _ in 0..2 {
        u16le(&mut out, shots.len() as u16 + 1)
    }
    u32le(&mut out, directory.len());
    u32le(&mut out, start);
    u16le(&mut out, 0);
    Some(out)
}

const fs = require("node:fs"),
  bit = fs.readFileSync("vision.bit");
let n = bit.readUInt16BE(0) + 4;
for (const key of "abcd") {
  if (bit[n++] !== key.charCodeAt(0)) throw Error("bit header");
  n += 2 + bit.readUInt16BE(n);
}
if (bit[n++] !== 101 || bit.readUInt32BE(n) !== bit.length - n - 4)
  throw Error("payload");
fs.writeFileSync(
  process.argv[2] || "corners.bin",
  bit.subarray(n + 4).swap32(),
);

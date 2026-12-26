import * as T from "./node_modules/three/build/three.module.js";

// Painted surfaces only. Cache by finish and tint, independently of furniture.
export function finishes(random) {
  const cache = new Map();
  function paint(kind, w, h) {
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    function rect(color, x, y, width, height) {
      ctx.fillStyle = color;
      ctx.fillRect(x, y, width, height);
    }
    const shade = "#182d39",
      edge = "#dae3df";
    function screw(x, y) {
      for (const [r, c] of [
        [5, edge],
        [4, shade],
        [2, "#809496"],
      ]) {
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fillStyle = c;
        ctx.fill();
      }
    }
    rect("#fff", 0, 0, w, h);
    if (kind === "door") {
      // Recessed louvres above a brushed metal kick plate.
      rect("#658b94", 92, 1350, 584, 416);
      rect("#efefef", 98, 1356, 572, 404);
      for (let i = 0; i < 12; i++) {
        const y = 1380 + i * 30;
        rect(shade, 122, y, 524, 20);
        rect("#aac1c2", 122, y, 524, 8);
        rect("#fff", 122, y, 524, 2);
      }
      rect(shade, 16, 1820, w - 32, 195);
      rect("#bccacc", 18, 1822, w - 36, 190);
      for (let i = 0; i < 320; i++)
        rect(
          "#23323830",
          18 + random() * 610,
          1823 + random() * 187,
          random() * 120,
          1,
        );
      for (const x of [34, 244, 512, 734])
        for (const y of [1838, 1994]) screw(x, y);
      for (const x of [108, 660]) for (const y of [1368, 1746]) screw(x, y);
    } else {
      for (let x = 13; x < w; x += Math.round(165 + random() * 130)) {
        rect("#26384099", x, 0, 3, h);
        rect("#fff", x + 3, 0, 3, h);
        if (kind !== "jamb") for (const y of [16, h - 16]) screw(x + 20, y);
      }
      rect("#2b405580", 0, 0, w, 6);
      rect("#2b40555e", 0, h - 10, w, 10);
      if (kind === "hall") {
        rect(shade, 320, 34, 245, 146);
        rect("#c4d3dd", 324, 38, 237, 138);
        for (let x = 350; x < 540; x += 19) rect("#495569", x, 62, 8, 84);
        for (const x of [336, 550]) for (const y of [50, 164]) screw(x, y);
      }
    }
    // Small chips and scuffs, concentrated near the floor.
    for (let i = 0; i < (w * h) / 380; i++) {
      const y = h * (1 - random() ** 2);
      rect(
        random() < 0.5 ? "#25354135" : "#5a514322",
        random() * w,
        y,
        1 + random() * 10,
        1 + random() * 3,
      );
    }
    const map = new T.CanvasTexture(canvas);
    map.colorSpace = T.SRGBColorSpace;
    return map;
  }
  const maps = {
    door: paint("door", 768, 2048),
    base: paint("base", 2048, 128),
    panel: paint("panel", 640, 400),
    hall: paint("hall", 3072, 200),
    jamb: paint("jamb", 96, 1024),
  };
  return (m, kind) => {
    const key = kind + m.material.uuid;
    if (!cache.has(key)) {
      const material = m.material.clone();
      material.map = maps[kind];
      cache.set(key, material);
    }
    m.material = cache.get(key);
  };
}

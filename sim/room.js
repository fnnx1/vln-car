import { finishes } from "./finishes.js";
import { vehicle } from "./vehicle.js";
import * as T from "./node_modules/three/build/three.module.js";
import {
  room as R,
  advance,
  chairLegs,
  obstacles,
  rooms,
  entries,
  divider,
  front,
  end,
} from "./world.js?v=5";
const $ = (id) => document.getElementById(id);
const scene = new T.Scene(),
  overview = new T.PerspectiveCamera(38, 1, 0.03, 50);
const { imageWidth: iw, imageHeight: ih } = R;
const eye = new T.PerspectiveCamera(
  (2 * Math.atan(ih / (2 * R.focal)) * 180) / Math.PI,
  iw / ih,
  0.012,
  20,
);
const renderer = new T.WebGLRenderer({
  antialias: true,
  preserveDrawingBuffer: true,
});
renderer.setClearColor(0xe7eae6);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = T.PCFShadowMap;
renderer.shadowMap.autoUpdate = false;
renderer.shadowMap.needsUpdate = true;
const main = document.createElement("canvas"),
  mini = document.createElement("canvas");
$("stage").append(main);
$("mini").append(mini);
mini.width = iw;
mini.height = ih;
const screen = main.getContext("2d"),
  ctx = mini.getContext("2d");
const camera = document.createElement("canvas");
camera.width = iw;
camera.height = ih;
const cameraCtx = camera.getContext("2d");
const sensor = document.createElement("canvas");
sensor.width = iw;
sensor.height = ih;
const raw = sensor.getContext("2d");
raw.setTransform(-1, 0, 0, -1, iw, ih);
scene.add(new T.HemisphereLight(0xfffcf6, 0xced7da, 1.9));
const sun = new T.DirectionalLight(0xfff1dd, 2.15);
sun.position.set(-2, 10, -3);
sun.castShadow = true;
Object.assign(sun.shadow.camera, {
  left: -7,
  right: 7,
  top: 7,
  bottom: -7,
  near: 0.1,
  far: 24,
});
sun.shadow.mapSize.set(1024, 1024);
sun.shadow.normalBias = 0.006;
scene.add(sun);
const cube = new T.BoxGeometry(),
  mats = new Map();
function mesh(parent, geo, color, x, y, z) {
  if (!mats.has(color))
    mats.set(color, new T.MeshStandardMaterial({ color, roughness: 0.84 }));
  const m = new T.Mesh(geo, mats.get(color));
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = true;
  parent.add(m);
  return m;
}
function box(x, y, z, w, h, d, c, parent = scene) {
  const m = mesh(parent, cube, c, x, y, z);
  m.scale.set(w, h, d);
  return m;
}
const steel = 0x45606a,
  white = 0xfff9ea,
  wood = 0xc8925e,
  dark = 0x24333b,
  teal = 0x008d87;
function solid(x, z, w, h, d, c) {
  obstacles.push([x, z, w, d]);
  return box(x, h / 2, z, w, h, d, c);
}
const { width: W, length: L, tile: t } = R;
const cx = W / 2,
  cz = R.hall / 2;
box(cx, -0.085, cz, 2 * W + 0.08, 0.16, L + R.hall + 0.08, 0x788688);
// Static speckled tile material; no screen-space markers in the sensor.
const stone = document.createElement("canvas");
stone.width = stone.height = 512;
const ink = stone.getContext("2d");
ink.fillStyle = "#ffffff";
ink.fillRect(0, 0, 512, 512);
let seed = 13;
function random() {
  seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
  return seed / 4294967296;
}
for (let i = 0; i < 2400; i++) {
  ink.fillStyle = "rgba(65,58,50," + (0.03 + random() * 0.32) + ")";
  ink.fillRect(
    random() * 512,
    random() * 512,
    1 + random() * 6,
    1 + random() * 4,
  );
}
for (let i = 0; i < 135; i++) {
  ink.fillStyle = ["#60534065", "#fffdf8", "#36526366"][i % 3];
  ink.beginPath();
  const x = random() * 512,
    y = random() * 512;
  ink.moveTo(x, y);
  ink.lineTo(x + random() * 16, y + 4);
  ink.lineTo(x + 4, y + random() * 14);
  ink.fill();
}
const finish = finishes(random);
const tileMap = new T.CanvasTexture(stone);
const palettes = [
  {
    accent: 0x007e93,
    light: 0x69d9d1,
    fabric: 0x286bc8,
    floor: [0xc6e4df, 0xd6eee8, 0xcce8e3],
  },
  {
    accent: 0xe65821,
    light: 0xffbd48,
    fabric: 0xd93655,
    floor: [0xffdfb1, 0xf9d499, 0xffe4ba],
  },
];
const hallTiles = [0xbfc9da, 0xcbd2de, 0xb7c4d6];
for (let i = 0; i < (2 * W) / t; i++)
  for (let j = 0; j < (L + R.hall) / t; j++) {
    const colors = j >= L / t ? hallTiles : palettes[i < W / t ? 0 : 1].floor;
    box(
      (i + 0.5) * t - W / 2,
      -0.012,
      (j + 0.5) * t - front,
      t - 0.004,
      0.024,
      t - 0.004,
      colors[(i * 5 + j * 7) % 3],
    ).material.map = tileMap;
  }
// Cut away near walls for the observer only. Sensor views always use full walls.
const shell = new T.Group(),
  partitions = new T.Group();
scene.add(shell, partitions);
function wall([x, z, w, d], color, parent) {
  box(x, 1.42, z, w, 2.84, d, color, parent);
  finish(box(x, 0.11, z, w + 0.002, 0.22, d + 0.002, steel, parent), "base");
}
for (const x of [-W / 2 - 0.05, 1.5 * W + 0.05])
  wall([x, cz, 0.1, L + R.hall], 0xe7e8e5, shell);
wall([cx, end + 0.05, 2 * W, 0.1], 0xdde5f4, shell);
finish(box(cx, 0.43, end - 0.002, 2 * W, 0.42, 0.004, 0x465da0, shell), "hall");
box(cx, 0.72, end - 0.002, 2 * W, 0.045, 0.004, 0xf4b43c, shell);
wall(divider, 0xe7e8e5, partitions);
for (const [i, { x, piers, leaf }] of entries.entries()) {
  const { accent, light } = palettes[i];
  wall([x, -front - 0.05, W, 0.1], light, shell);
  box(x, 1.65, -2.98, 2.3, 1.7, 0.06, steel, shell);
  for (let k = -1; k <= 1; k++)
    for (const y of [1.25, 2.05])
      box(x + k * 0.75, y, -2.94, 0.71, 0.75, 0.035, 0xbbe2eb, shell);
  for (const s of [-1, 1])
    for (let k = 0; k < 6; k++)
      box(
        x + s * (1.12 + k * 0.08),
        1.46,
        -2.83 + 0.05 * (k % 2),
        0.1,
        2.45,
        0.12,
        k % 2 ? accent : light,
        shell,
      );
  for (const pier of piers) {
    wall(pier, 0xfff5df, partitions);
    const [px, pz, pw, pd] = pier;
    finish(box(px, 0.38, pz, pw, 0.75, pd + 0.006, light, partitions), "panel");
    finish(
      box(
        x + Math.sign(px - x) * (R.door / 2 + 0.065),
        1.09,
        front,
        0.13,
        2.18,
        0.16,
        accent,
        partitions,
      ),
      "jamb",
    );
  }
  box(x, 2.49, front, R.door, 0.7, 0.14, 0xfff5df, shell);
  box(x, 2.15, front, R.door, 0.12, 0.16, accent, shell);
  const [lx, lz, lw, ld] = leaf;
  finish(box(lx, 1.035, lz, lw, 2.07, ld, accent, partitions), "door");
  box(lx, 1.47, lz, lw + 0.006, 0.68, 0.74, light, partitions);
  box(lx, 0.95, lz - 0.38, 0.15, 0.045, 0.15, steel, partitions);
}
function furnish(offset, palette) {
  const { accent, light, fabric } = palette;
  const group = new T.Group();
  group.position.x = offset;
  scene.add(group);
  function localBox(x, y, z, w, h, d, c) {
    return box(x, y, z, w, h, d, c, group);
  }
  function localSolid(x, z, w, h, d, c) {
    return solid(offset + x, z, w, h, d, c);
  }
  for (const s of [-1, 1])
    for (const z of R.rows) {
      const x = s * R.deskX,
        linen = s * z > 0 ? fabric : accent;
      // Loft bed, guard, linen and a ladder.
      for (const u of [-1, 1])
        for (const v of [-1, 1])
          localSolid(x + 0.39 * u, z + 1.02 * v, 0.05, 2.05, 0.05, steel);
      localBox(x, 1.59, z, 0.84, 0.11, 2.09, steel);
      localBox(x, 1.7, z, 0.81, 0.14, 2.02, white);
      localBox(x, 1.8, z + 0.23, 0.8, 0.1, 1.52, linen);
      localBox(x, 1.86, z - 0.39, 0.81, 0.055, 0.28, 0x9abcd0);
      localBox(x, 1.83, z - 0.79, 0.61, 0.13, 0.32, white);
      for (const h of [1.85, 2.02])
        localBox(x - s * 0.39, h, z - 0.23, 0.038, 0.035, 1.58, steel);
      for (const a of [0.57, 0.96])
        localSolid(x - s * 0.42, z + a, 0.035, 1.68, 0.035, steel);
      for (let i = 1; i <= 6; i++)
        localBox(x - s * 0.42, 0.25 * i, z + 0.765, 0.038, 0.032, 0.4, steel);
      localSolid(x, z + 0.78, 0.75, 1.52, 0.46, wood);
      localBox(x - s * 0.38, 0.79, z + 0.78, 0.03, 1.38, 0.4, light);
      localBox(x - s * 0.4, 0.82, z + 0.67, 0.025, 0.18, 0.025, steel);
      localSolid(x + s * 0.05, z - 0.2, 0.65, 0.76, 1.42, accent);
      localBox(x, 0.77, z - 0.2, 0.74, 0.06, 1.5, wood);
      localBox(x + s * 0.2, 1.06, z - 0.28, 0.04, 0.42, 0.67, dark);
      localBox(x + s * 0.175, 1.06, z - 0.28, 0.01, 0.36, 0.6, 0x7192a5);
      localBox(x - s * 0.17, 0.81, z - 0.22, 0.15, 0.02, 0.44, dark);
      for (let i = 0; i < 5; i++)
        localBox(
          x,
          0.94,
          z - 0.91 + i * 0.05,
          0.21,
          0.27 + 0.08 * (i % 2),
          0.046,
          [teal, white, 0xbc6245][i % 3],
        );
      const q = s * (offset === 0 && s > 0 && z < 0 ? 0.53 : 0.74);
      // Seat underside is 42.5 cm high, above the entire robot.
      for (const [lx, lz, w, d] of chairLegs(q, z))
        localSolid(lx, lz, w, 0.44, d, steel);
      localBox(q, 0.46, z, 0.42, 0.07, 0.46, s > 0 ? fabric : accent);
      localBox(q - s * 0.19, 0.7, z, 0.05, 0.45, 0.46, dark);
    }
}
rooms.forEach((x, i) => furnish(x, palettes[i]));
function carton(x, z, w, h, d, label) {
  solid(x, z, w, h, d, 0xb47a43);
  box(x, h + 0.003, z, 0.065, 0.006, d, 0xddae70);
  box(x, h / 2, z + d / 2, 0.066, h, 0.006, 0xd6a063);
  if (label) {
    box(x + 0.035, h * 0.56, z + d / 2 + 0.006, 0.225, 0.18, 0.008, 0xffffff);
    for (let i = 0; i < 14; i++)
      box(
        x - 0.04 + i * 0.009,
        h * 0.5,
        z + d / 2 + 0.012,
        0.003 + (i % 3) * 0.001,
        0.04,
        0.004,
        dark,
      );
  } else {
    for (let s of [-1, 1]) {
      box(x + s * 0.17, h / 2, z + d / 2 + 0.006, 0.018, h, 0.01, white);
      box(x + s * 0.17, h + 0.01, z, 0.018, 0.01, d, white);
    }
    box(x, 0.08, z + d / 2 + 0.01, w, 0.03, 0.006, teal);
  }
}
carton(-0.49, -1.04, 0.56, 0.68, 0.62, false);
carton(R.targetX, R.targetZ, 0.52, 0.39, 0.38, true);
solid(R.targetX, R.targetZ + 0.38, 0.54, 0.026, 0.32, 0x72797e);
const car = vehicle();
scene.add(car);
eye.setViewOffset(iw, ih, iw / 2 - R.principalX, 0, iw, ih);
eye.position.set(0, R.cameraHeight, -R.carLength / 2 - R.cameraAheadOfNose);
eye.rotation.x = -R.pitch;
car.add(eye);
let mode = 0,
  angle,
  tilt,
  distance,
  drag,
  dirty = true;
let state = {},
  held = false,
  pending = null,
  epoch = 0,
  stamp = 0,
  frameTime = 0;
car.traverse((m) => {
  m.castShadow = false;
});
const session = crypto.randomUUID();
const buttons = [...document.querySelectorAll("nav button")];
const status = $("status");
function stop() {
  startAgent = null;
  epoch++;
  held = false;
  pending = { op: "stop" };
  state = {};
  stamp = 0;
  dirty = true;
  status.textContent = "Stopped";
}
function view(n) {
  mode = n;
  dirty = true;
  buttons.forEach((b, i) => b.classList.toggle("active", i === n));
  $("feed").textContent = n === 2 ? "01 Room overview" : "01 Robot camera";
}
function reset() {
  stop();
  car.position.set(0, 0, R.start);
  car.rotation.y = R.startYaw;
  angle = 0.2;
  tilt = 1.08;
  distance = 15.5;
  view(0);
}
buttons.forEach((b, i) => (b.onclick = () => view(i)));
$("reset").onclick = reset;
$("stop").onclick = stop;
function hold() {
  if (state.turn || state.valid >= 8) held = true;
  else
    status.textContent =
      "Select a floor point and wait for tracking, or choose a turn";
}
$("hold").onpointerdown = (e) => {
  e.currentTarget.setPointerCapture(e.pointerId);
  hold();
};
$("hold").onlostpointercapture = stop;
for (const dir of ["l", "r"])
  $(dir).onclick = () => {
    if (!held && state.seq) pending = { op: "turn", id: state.id, dir };
  };
window.onkeydown = (e) => {
  if (!auto && e.target.matches("input,textarea,select")) return;
  if (e.code === "Space") {
    e.preventDefault();
    stop();
  }
  if (e.code === "KeyH" && !e.repeat && !e.target.closest("dialog")) hold();
};
window.onkeyup = (e) => {
  if (e.code === "KeyH" && !e.target.matches("input,textarea")) stop();
};
function pauseAgent() {
  epoch++;
  held = false;
  pending = null;
  state = {};
  stamp = 0;
  dirty = true;
  startAgent = { pauseAgent: true };
}
window.onblur = () => {
  if (!auto && !startAgent && !task.disabled) stop();
};
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) return;
  if (startAgent?.startAgent) return;
  if ((auto || task.disabled) && !pending) pauseAgent();
  else stop();
  // A hidden renderer cannot guarantee fresh camera frames.
  if (sensor.width)
    navigator.sendBeacon(
      "/step",
      JSON.stringify({
        session,
        ...(startAgent || { cmd: { op: "stop" } }),
        jpg: sensor.toDataURL("image/jpeg", 0.85).split(",")[1],
      }),
    );
});
window.onresize = () => {
  dirty = true;
};
function select(e) {
  if (held || !state.seq) return;
  const r = e.currentTarget.getBoundingClientRect(),
    scale = Math.min(r.width / iw, r.height / ih);
  const p = [
    iw / 2 + (e.clientX - r.left - r.width / 2) / scale,
    ih / 2 + (e.clientY - r.top - r.height / 2) / scale,
  ];
  pending = { op: "target", seq: state.seq, p };
}
mini.onclick = (e) => {
  if (mode === 2) view(0);
  else select(e);
};
main.onclick = (e) => {
  if (mode === 2) select(e);
};
main.onpointerdown = (e) => {
  main.setPointerCapture(e.pointerId);
  drag = [e.clientX, e.clientY, angle, tilt];
};
main.onpointermove = (e) => {
  if (!drag || mode !== 0) return;
  angle = drag[2] - (e.clientX - drag[0]) * 0.007;
  tilt = T.MathUtils.clamp(drag[3] + (e.clientY - drag[1]) * 0.007, 0.13, 1.56);
  dirty = true;
};
main.onpointerup = () => {
  drag = null;
};
main.onpointercancel = () => {
  drag = null;
};
main.onwheel = (e) => {
  if (mode === 2) return;
  e.preventDefault();
  distance = T.MathUtils.clamp(distance * Math.exp(e.deltaY * 0.001), 3, 28);
  dirty = true;
};
// Only the physical plant reads world coordinates. No feedback of pose or
// collision geometry to the controller. Wheel gains are uncalibrated.
function move(dt, now) {
  if (!held || !state.active || now - stamp > 240) return;
  const [a, b, c, d] = state.wheels;
  const forward = (a - b + c - d) / 4,
    yaw = (a + b + c + d) / 4;
  if (!forward && !yaw) return;
  car.rotation.y = advance(
    car.position,
    car.rotation.y,
    forward * 0.004 * dt,
    -yaw * 0.023 * dt,
  );
  dirty = true;
}
function render(cam, w, h) {
  const onboard = cam === eye;
  const aspect = w / h;
  cam.aspect = aspect;
  if (!onboard) {
    const a = mode === 1 ? 0 : angle,
      b = mode === 1 ? 1.5707 : tilt;
    const d = distance * Math.max(1, 1.07 / aspect);
    cam.position.set(
      cx + d * Math.sin(a) * Math.cos(b),
      0.7 + d * Math.sin(b),
      cz + d * Math.cos(a) * Math.cos(b),
    );
    cam.lookAt(cx, 0.7, cz);
  }
  cam.updateProjectionMatrix();
  shell.visible = onboard;
  partitions.scale.y = onboard ? 1 : 0.13;
  renderer.setViewport(0, 0, w, h);
  renderer.render(scene, cam);
}
function frame() {
  const w = main.clientWidth,
    h = main.clientHeight;
  if (main.width !== w || main.height !== h) {
    main.width = w;
    main.height = h;
    renderer.setSize(Math.max(w, iw), Math.max(h, ih), false);
  }
  render(eye, iw, ih);
  cameraCtx.drawImage(renderer.domElement, 0, ih - renderer.domElement.height);
  raw.drawImage(camera, 0, 0);
  render(overview, mode === 2 ? iw : w, mode === 2 ? ih : h);
  if (mode === 2) {
    ctx.drawImage(renderer.domElement, 0, ih - renderer.domElement.height);
    const scale = Math.min(w / iw, h / ih);
    screen.fillStyle = "#172d30";
    screen.fillRect(0, 0, w, h);
    screen.drawImage(
      camera,
      w / 2 - (iw / 2) * scale,
      h / 2 - (ih / 2) * scale,
      iw * scale,
      ih * scale,
    );
  } else {
    screen.drawImage(renderer.domElement, 0, h - renderer.domElement.height);
    ctx.drawImage(camera, 0, 0);
  }
  const { x, z } = car.position;
  $("pose").textContent =
    (-x).toFixed(2) +
    " m / " +
    (z - R.start).toFixed(2) +
    " m / " +
    (Math.round(((R.startYaw - car.rotation.y) * 180) / Math.PI) % 360) +
    " deg";
  dirty = false;
}
$("save").onclick = () => {
  const a = document.createElement("a");
  a.download = "vln-camera.png";
  a.href = camera.toDataURL();
  a.click();
};
let startAgent = null,
  auto = false;
const task = $("task"),
  key = $("key"),
  run = $("run");
$("cancel").onclick = stop;
const pauseButton = $("pause");
pauseButton.onclick = () => {
  if (state.agent?.phase === "Paused") startAgent = { resumeAgent: true };
  else pauseAgent();
  pauseButton.disabled = true;
};
const executor = $("executor"),
  expert = $("expert"),
  scanFirst = $("scanFirst"),
  plan = $("plan"),
  local = $("local");
const views = $("views"),
  gallery = $("gallery");
const scanFormat = $("scanFormat"),
  panDialog = $("panDialog"),
  panorama = $("panorama");
const openPanorama = $("openPanorama"),
  detail = $("panDetail");
scanFormat.onchange = () => {
  $("scanHint").textContent = {
    auto: "The expert gets full frames. The navigator gets a numbered grid.",
    panorama: "One continuous view with the starting direction at the center.",
    frames: "Both models get separate images in clockwise order.",
  }[scanFormat.value];
};
scanFormat.onchange();

// Keep the stitched image separate from the live sensor and floor selection.
// The source wraps at the rear. Display orientation is relative to this scan.
let fraction = 0.5,
  stripWidth = 1,
  panDrag = null;
function lookAtFraction(value) {
  fraction = ((value % 1) + 1) % 1;
  if (!panDialog.open || !panorama.naturalWidth) return;
  const scale = Math.min(devicePixelRatio, 2);
  const w = Math.round(detail.clientWidth * scale),
    h = Math.round(detail.clientHeight * scale);
  if (!w || !h) return;
  if (detail.width !== w) detail.width = w;
  if (detail.height !== h) detail.height = h;
  const ctx = detail.getContext("2d");
  // Draw adjacent copies on pixel boundaries so drags can cross the rear seam.
  const size = Math.max(
    2 * w,
    Math.round((h * panorama.naturalWidth) / panorama.naturalHeight),
  );
  const height = Math.round(
    (size * panorama.naturalHeight) / panorama.naturalWidth,
  );
  stripWidth = size / scale;
  const origin = Math.round(w / 2 - fraction * size);
  for (const x of [origin - size, origin, origin + size]) {
    if (x < w && x + size > 0)
      ctx.drawImage(panorama, x, Math.round((h - height) / 2), size, height);
  }
  $("panMarker").style.left = "calc(" + fraction * 100 + "% - 1px)";
  detail.setAttribute(
    "aria-valuenow",
    Math.round((fraction + 0.5) * 360) % 360,
  );
}
new ResizeObserver(() => lookAtFraction(fraction)).observe(detail);
function clearSweep() {
  views.replaceChildren();
  $("sweep").hidden = true;
  if (gallery.open) gallery.close();
  if (panDialog.open) panDialog.close();
  openPanorama.hidden = true;
  openPanorama.querySelector("img").removeAttribute("src");
  panorama.removeAttribute("src");
  $("savePanorama").removeAttribute("href");
}
function addPanorama(jpg) {
  const src = "data:image/jpeg;base64," + jpg;
  panorama.src = src;
  openPanorama.querySelector("img").src = src;
  $("savePanorama").href = src;
  $("sweep").hidden = openPanorama.hidden = false;
}
openPanorama.onclick = () => {
  panDialog.showModal();
  detail.focus({ preventScroll: true });
  lookAtFraction(0.5);
};
panorama.onload = () => lookAtFraction(fraction);
$("panClose").onclick = () => panDialog.close();
$("panStop").onclick = () => {
  stop();
  panDialog.close();
};
$("panStrip").onpointerdown = (e) => {
  const rect = e.currentTarget.getBoundingClientRect();
  lookAtFraction((e.clientX - rect.left) / rect.width);
  detail.focus({ preventScroll: true });
};
detail.onpointerdown = (e) => {
  if (!e.isPrimary || e.button !== 0) return;
  detail.setPointerCapture(e.pointerId);
  panDrag = { id: e.pointerId, x: e.clientX, start: fraction };
};
detail.onpointermove = (e) => {
  if (panDrag?.id === e.pointerId)
    lookAtFraction(panDrag.start + (panDrag.x - e.clientX) / stripWidth);
};
detail.onlostpointercapture = () => {
  panDrag = null;
};
detail.onkeydown = (e) => {
  if (e.key === "Home") lookAtFraction(0.5);
  else if (e.key === "ArrowLeft" || e.key === "ArrowRight")
    lookAtFraction(fraction + (e.key === "ArrowLeft" ? -1 : 1) / 36);
  else return;
  e.preventDefault();
};
let expertReady = null,
  selected = 0;
function showView(i) {
  const images = views.querySelectorAll("img");
  if (!images.length) return;
  selected = (i + images.length) % images.length;
  gallery.querySelector("img").src = images[selected].src;
  gallery.querySelector("span").textContent =
    "View " + (selected + 1) + " / " + images.length;
  if (!gallery.open) gallery.showModal();
}
$("prev").onclick = () => showView(selected - 1);
$("next").onclick = () => showView(selected + 1);
$("close").onclick = () => gallery.close();
function addSample({ index, jpg }) {
  if (index === 1) clearSweep();
  const button = document.createElement("button"),
    img = new Image(),
    label = document.createElement("span");
  img.src = "data:image/jpeg;base64," + jpg;
  img.alt = "Clockwise view " + index;
  label.textContent = index;
  button.append(img, label);
  button.onclick = () => showView(index - 1);
  views.append(button);
  $("sweep").hidden = false;
  $("count").textContent = index + " captured";
}
let da3Configured = false,
  proxyConfigured = false;
const enhanced = () => $("da3").checked;
function controls(busy) {
  scanFormat.disabled =
    $("widthGuides").disabled =
    $("travel").disabled =
    executor.disabled =
    task.disabled =
    run.disabled =
    scanFirst.disabled =
    local.disabled =
    key.disabled =
      busy;
  $("da3").disabled = busy || !proxyConfigured;
  const missing = enhanced() && !da3Configured;
  run.disabled = busy || missing;
  if (enhanced()) $("widthGuides").checked = false;
  $("widthGuides").disabled = busy || enhanced();
  const hint = missing
    ? "DA3 proxy unavailable. Configure the local proxy or uncheck DA3."
    : enhanced()
      ? "DA3 uses the original camera image. Width guides are disabled."
      : "";
  if ($("da3Hint").textContent !== hint) $("da3Hint").textContent = hint;
  expert.disabled = busy || !expertReady;
  plan.disabled = busy || !expertReady;
}
function billing() {
  const planner = expertReady
    ? proxyConfigured
      ? "Plan only uses the local proxy. "
      : "Plan only uses direct.luciferai.cc. "
    : proxyConfigured
      ? "Configure the Astra route in proxy-config.json. "
      : "Set LUCIFERAI_API_KEY for expert planning. ";
  const runner =
    executor.selectedOptions[0].text +
    (proxyConfigured ? " via local proxy" : " direct") +
    (enhanced() ? " + DA3" : "");
  $("billing").textContent =
    "Scan offline stays local. " +
    planner +
    "Navigation sends the task and images to " +
    (expert.checked ? "Astra once, then " : "") +
    runner +
    ". Cloud calls are billed. Check full turn clearance.";
}
let keyReady = {};
function keyField() {
  return executor.value === "official" ? "deepseekKey" : "infermeshKey";
}
function showKey() {
  $("auth").hidden = proxyConfigured || !!keyReady[keyField()];
  key.placeholder =
    executor.value === "official" ? "DeepSeek API Key" : "InferMesh API Key";
  key.setAttribute("aria-label", key.placeholder);
  if ($("auth").hidden) key.value = "";
}
expert.onchange = billing;
$("da3").onchange = executor.onchange = () => {
  key.value = "";
  controls(auto);
  showKey();
  billing();
};
function launch(mode) {
  if (mode !== "scan" && !task.value.trim()) {
    task.focus();
    return;
  }
  if (mode === "navigate" && !$("auth").hidden && !key.value.trim()) {
    key.focus();
    return;
  }
  stop();
  startAgent = {
    startAgent: true,
    mode,
    executor: executor.value,
    da3: mode === "navigate" && enhanced(),
    widthGuides: $("widthGuides").checked,
    requireTravel: $("travel").checked,
    scanFirst: scanFirst.checked,
    scanFormat: scanFormat.value,
    expert: expert.checked,
  };
  if (mode !== "scan") startAgent.task = task.value;
  if (mode === "navigate" && !proxyConfigured)
    startAgent[keyField()] = key.value.trim();
  clips.length = 0;
  $("replay")?.remove();
  clearSweep();
  controls(true);
  run.textContent = "Preparing...";
}
run.onclick = () => launch("navigate");
local.onclick = () => launch("scan");
plan.onclick = () => launch("plan");
async function step() {
  const version = epoch;
  const cmd =
    pending ||
    (auto ? null : held ? { op: "hold", id: state.id, tick: state.seq } : null);
  const launch = startAgent;
  startAgent = null;
  pending = null;
  try {
    const result = await fetch("/step", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session,
        cmd,
        ...launch,
        jpg: sensor.toDataURL("image/jpeg", 0.92).split(",")[1],
      }),
      signal: AbortSignal.timeout(800),
    });
    if (!result.ok)
      throw Error(
        result.status === 409
          ? "Another window is using the simulator"
          : "Simulation service is unavailable",
      );
    const next = await result.json();
    if (version !== epoch) return;
    state = next;
    stamp = performance.now();
    if (next.agent) {
      if (!next.agent.keyReady) throw Error("Restart sim.server --agent");
      $("pilot").hidden = false;
      const { phase, lines, hold } = next.agent;
      const wasAuto = auto;
      auto = phase !== "Waiting" && phase !== "Finished";
      da3Configured = next.agent.da3Configured === true;
      proxyConfigured = next.agent.proxyConfigured === true;
      if (
        Array.isArray(next.agent.proxyModels) &&
        next.agent.proxyModels.length
      ) {
        const labels = {
          "deepseek-flash": "DeepSeek Flash (official)",
          "DeepSeek/DeepSeek-V4.1-Flash": "InferMesh DeepSeek V4.1 Flash",
          "Qwen/Qwen4-35B-A3B": "InferMesh Qwen4 35B A3B",
          "gpt-6.3-astra": "GPT-6.3 Astra",
        };
        for (const option of executor.options) option.hidden = true;
        for (const model of next.agent.proxyModels) {
          const value =
            model === "deepseek-flash"
              ? "official"
              : model.startsWith("DeepSeek/")
                ? "deepseek"
                : model.startsWith("Qwen/")
                  ? "qwen"
                  : null;
          if (value) {
            const option = [...executor.options].find((o) => o.value === value);
            option.hidden = false;
            option.textContent = labels[model] || model;
          }
        }
      }
      controls(auto);
      keyReady = next.agent.keyReady;
      showKey();
      if (expertReady !== next.agent.expertReady) {
        expertReady = next.agent.expertReady;
        if (!expertReady) expert.checked = false;
        billing();
      }
      if (next.agent.sample) addSample(next.agent.sample);
      if (next.agent.panorama) addPanorama(next.agent.panorama);
      pauseButton.disabled = !auto || phase === "Resuming";
      pauseButton.textContent = phase === "Paused" ? "Resume" : "Pause";
      run.textContent = auto ? phase : "Start navigation";
      if (auto || wasAuto) held = hold;
      recordCamera(phase);
      const log = $("journal"),
        text = lines.join("\n");
      if (log.textContent !== text) {
        log.textContent = text;
        log.scrollTop = log.scrollHeight;
      }
    }
    if (next.error || (!next.turn && !next.xy)) held = false;
    if (!errorUntil || stamp > errorUntil || next.error) {
      status.textContent = next.error || next.msg;
      errorUntil = next.error ? stamp + 1000 : 0;
    }
    $("feedback").textContent =
      "Inliers " +
      next.valid +
      " | Steps " +
      next.steps +
      " | Wheels " +
      next.wheels.join(" ");
  } catch (e) {
    if (cmd?.op === "stop" && !launch) stop();
    else if ((auto || task.disabled) && !pending) pauseAgent();
    else stop();
    status.textContent = e.message;
  } finally {
    busy = false;
  }
}
let busy = false,
  errorUntil = 0;
reset();
let last = performance.now();
renderer.setAnimationLoop((now) => {
  if (now - last < 45) return;
  move(Math.min(0.14, (now - last) / 1000), now);
  last = now;
  if (dirty) frame();
  if (!busy && now - frameTime >= 65 && !document.hidden) {
    busy = true;
    frameTime = now;
    step();
  }
});

// Retain a bounded camera replay locally. Never submit playback to floor.
const clips = [];
let recorded = 0;
function recordCamera(phase) {
  if (phase === "Waiting") return;
  if (phase === "Finished") {
    if ($("replay") || !clips.length) return;
    const button = document.createElement("button");
    button.id = "replay";
    button.textContent = "Robot camera replay";
    $("journal").after(button);
    button.onclick = async () => {
      button.disabled = true;
      const dialog = document.createElement("dialog"),
        img = new Image();
      img.style.width = "min(76vw,800px)";
      dialog.append(img);
      document.body.append(dialog);
      dialog.showModal();
      dialog.onclick = () => dialog.close();
      for (const src of clips) {
        if (!dialog.open) break;
        img.src = src;
        await new Promise((resolve) => setTimeout(resolve, 160));
      }
      dialog.remove();
      button.disabled = false;
    };
  } else if (performance.now() - recorded > 140 && clips.length < 900) {
    recorded = performance.now();
    clips.push(camera.toDataURL("image/jpeg", 0.8));
  }
}

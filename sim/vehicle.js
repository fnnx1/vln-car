import * as T from "./node_modules/three/build/three.module.js";
import { room as R } from "./world.js?v=5";

export function vehicle() {
  const car = new T.Group();
  const dark = 0x24333b,
    teal = 0x008d87,
    steel = 0x45606a;
  const cube = new T.BoxGeometry();
  function mesh(parent, geo, color, x, y, z) {
    const m = new T.Mesh(
      geo,
      new T.MeshStandardMaterial({ color, roughness: 0.84 }),
    );
    m.position.set(x, y, z);
    m.castShadow = m.receiveShadow = true;
    parent.add(m);
    return m;
  }
  function box(x, y, z, w, h, d, c) {
    mesh(car, cube, c, x, y, z).scale.set(w, h, d);
  }
  box(0, 0.07, 0, R.carWidth - 0.06, 0.045, R.carLength, 0xe96726);
  box(0, 0.1, 0, 0.135, 0.021, 0.19, dark);
  box(0, 0.117, 0.02, 0.122, 0.012, 0.13, teal);
  box(0, 0.128, 0.02, 0.058, 0.015, 0.065, steel);
  box(0, 0.14, -0.096, 0.04, 0.086, 0.035, dark);
  box(0, R.cameraHeight, -0.11, 0.1, 0.05, 0.036, dark);
  const cylinder = new T.CylinderGeometry(1, 1, 1, 16);
  function wheel(x, y, z, r, h, c) {
    const m = mesh(car, cylinder, c, x, y, z);
    m.scale.set(r, h, r);
    m.rotation.z = Math.PI / 2;
    return m;
  }
  for (let s of [-1, 1])
    for (let b of [-1, 1]) {
      const x = s * (R.carWidth / 2 - 0.02),
        z = b * (R.carLength / 2 - 0.044);
      wheel(x, 0.043, z, 0.036, 0.036, dark);
      wheel(x + s * 0.018, 0.043, z, 0.021, 0.006, 0xffb348);
      for (let i = 0; i < 8; i++) {
        const a = (i * Math.PI) / 4;
        const roller = wheel(
          x,
          0.043 + 0.035 * Math.cos(a),
          z + 0.035 * Math.sin(a),
          0.008,
          0.042,
          0x303336,
        );
        roller.rotateOnWorldAxis(
          new T.Vector3(0, Math.cos(a), Math.sin(a)),
          s * b * 0.53,
        );
      }
    }
  const lens = wheel(0, R.cameraHeight, -0.134, 0.018, 0.014, 0x448db1);
  lens.rotation.set(Math.PI / 2, 0, 0);
  return car;
}

import assert from "node:assert/strict";
import { room, advance, chairLegs, clear, obstacles } from "./world.js";

assert.deepEqual([room.imageWidth, room.imageHeight], [640, 360]);
assert.equal(2 * Math.atan(room.imageWidth / (2 * room.focal)), Math.PI / 2);
assert.equal(room.principalX, room.imageWidth / 2);

obstacles.push(...chairLegs(0.74, 1.05));
// Old chair edge at .53 minus old radius .17 blocked this aisle.
const aisle = { x: 0.37, z: 1.6 };
advance(aisle, 0, 1, 0);
assert.ok(Math.abs(aisle.z - 0.6) < 1e-8);
const leg = { x: 0.57, z: 1.6 };
advance(leg, 0, 1, 0);
assert.ok(Math.abs(leg.z - (1.23 + 0.017 + 0.13)) < 0.002);
const under = { x: 0.74, z: 1.6 };
advance(under, 0, 1, 0);
assert.ok(Math.abs(under.z - 0.6) < 1e-8);
assert.ok(clear(0.42, 1.23, 0));
assert.ok(!clear(0.42, 1.23, Math.PI / 4));
const angle = advance({ x: 0.42, z: 1.23 }, 0, 0, Math.PI);
assert.ok(angle > 0 && angle < Math.PI / 4);
assert.ok(clear(0.42, 1.23, angle));
assert.ok(clear(-1.64, 0, 0));
assert.ok(!clear(-1.64, 0, Math.PI / 2));

// Physics-only checks. No route or pose is supplied to the agent.
assert.ok(!clear(room.width / 2, 0, 0));
assert.ok(!clear(0.7, 3, 0));
assert.ok(!clear(-0.52, 2.5, 0));
assert.ok(!clear(room.width + 0.52, 2.5, 0));
assert.ok(!clear(0, 4.9, 0));
const car = { x: 0, z: room.start };
let heading = advance(car, room.startYaw, 4 - room.start, 0);
assert.ok(Math.abs(car.z - 4) < 1e-8);
heading = advance(car, heading, 0, Math.PI / 2);
heading = advance(car, heading, room.width, 0);
assert.ok(Math.abs(car.x - room.width) < 1e-8);
heading = advance(car, heading, 0, Math.PI / 2);
advance(car, heading, 2.5, 0);
assert.ok(Math.abs(car.z - 1.5) < 1e-8);
const blocked = { x: 1, z: 4 };
advance(blocked, 0, 2, 0);
assert.ok(Math.abs(blocked.z - 3.2) < 0.003);

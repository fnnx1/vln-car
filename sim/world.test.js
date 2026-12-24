import assert from 'node:assert/strict'
import {advance,chairLegs,clear,obstacles} from './world.js'

obstacles.push(...chairLegs(.74,1.05))
// Old chair edge at .53 minus old radius .17 blocked this aisle.
const aisle={x:.37,z:1.6}
advance(aisle,0,1,0)
assert.ok(Math.abs(aisle.z-.6)<1e-8)
const leg={x:.57,z:1.6}
advance(leg,0,1,0)
assert.ok(Math.abs(leg.z-(1.23+.017+.13))<.002)
const under={x:.74,z:1.6}
advance(under,0,1,0)
assert.ok(Math.abs(under.z-.6)<1e-8)
assert.ok(clear(.42,1.23,0))
assert.ok(!clear(.42,1.23,Math.PI/4))
const angle=advance({x:.42,z:1.23},0,0,Math.PI)
assert.ok(angle>0 && angle<Math.PI/4)
assert.ok(clear(.42,1.23,angle))
assert.ok(clear(1.63,0,0))
assert.ok(!clear(1.63,0,Math.PI/2))

// Metres. Y is up, the entrance faces -Z. Layout estimates, not a survey.
export const room = {width:3.5, length:6, tile:0.5, start:2.45,
  carWidth:0.22, carLength:0.26, cameraHeight:0.166, pitch:0.0865, focal:536, principalX:287,
  targetX:0.12, targetZ:-2.26, deskX:1.33, rows:[-1.4,1.05]}
export const obstacles=[]
export const radius=Math.hypot(room.carLength,room.carWidth)/2
export function clear(x,z){
  if(Math.abs(x)+radius>room.width/2 || Math.abs(z)+radius>room.length/2)return false
  return obstacles.every(([cx,cz,w,d])=>Math.hypot(Math.max(0,Math.abs(x-cx)-w/2),
    Math.max(0,Math.abs(z-cz)-d/2))>=radius)
}

// The principal X (~287 px) and horizon (~194 px) follow the projected
// centreline and tile seams in point/tile-50cm.json. Intrinsics are estimates.

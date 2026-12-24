import camera from './camera.json' with {type:'json'}
// Metres. Y is up, the entrance faces -Z. Layout estimates, not a survey.
export const room = {width:3.5, length:6, tile:0.5, start:2.45,
  carWidth:0.22, carLength:0.26, ...camera,
  targetX:0.12, targetZ:-2.26, deskX:1.33, rows:[-1.4,1.05]}
export const obstacles=[]
export function chairLegs(x,z){
  const legs=[]
  for(const a of [-1,1])for(const b of [-1,1])legs.push([x+a*.17,z+b*.18,.034,.034])
  return legs
}

// Separating axes of the car and the axis-aligned furniture, in Three.js XZ.
export function clear(x,z,yaw){
  const c=Math.cos(yaw),s=Math.sin(yaw),C=Math.abs(c),S=Math.abs(s)
  const u=room.carWidth/2,v=room.carLength/2
  const rx=C*u+S*v,rz=S*u+C*v
  if(Math.abs(x)+rx>room.width/2 || Math.abs(z)+rz>room.length/2)return false
  return obstacles.every(([cx,cz,w,d])=>{
    const dx=x-cx,dz=z-cz
    return Math.abs(dx)>=rx+w/2 || Math.abs(dz)>=rz+d/2 ||
      Math.abs(c*dx-s*dz)>=u+(C*w+S*d)/2 ||
      Math.abs(s*dx+c*dz)>=v+(S*w+C*d)/2
  })
}

// Limit corner travel to 2 mm per check, including rotation during slow frames.
export function advance(p,yaw,distance,turn){
  const radius=Math.hypot(room.carLength,room.carWidth)/2
  const steps=Math.ceil((Math.abs(distance)+radius*Math.abs(turn))/.002)
  for(let i=0;i<steps;i++){
    const angle=yaw+turn/steps
    const x=p.x-Math.sin(angle)*distance/steps,z=p.z-Math.cos(angle)*distance/steps
    if(!clear(x,z,angle))break
    p.x=x
    p.z=z
    yaw=angle
  }
  return yaw
}

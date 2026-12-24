import * as T from './node_modules/three/build/three.module.js'
import {room as R} from './world.js?v=5'

export function vehicle(){
 const car=new T.Group()
 const dark=0x24333b,teal=0x008d87,steel=0x45606a
 const cube=new T.BoxGeometry()
 function mesh(parent,geo,color,x,y,z){
  const m=new T.Mesh(geo,new T.MeshStandardMaterial({color,roughness:.84}))
  m.position.set(x,y,z);m.castShadow=m.receiveShadow=true;parent.add(m);return m
 }
 function box(x,y,z,w,h,d,c){
  mesh(car,cube,c,x,y,z).scale.set(w,h,d)
 }
 box(0,.07,0,R.carWidth-.06,.045,R.carLength,0xe96726)
 box(0,.1,0,.135,.021,.19,dark)
 box(0,.117,.02,.122,.012,.13,teal)
 box(0,.128,.02,.058,.015,.065,steel)
 box(0,.14,-.096,.04,.086,.035,dark)
 box(0,R.cameraHeight,-.11,.1,.05,.036,dark)
 const cylinder=new T.CylinderGeometry(1,1,1,16)
 function wheel(x,y,z,r,h,c){
  const m=mesh(car,cylinder,c,x,y,z);m.scale.set(r,h,r);m.rotation.z=Math.PI/2;return m
 }
 for(let s of [-1,1])for(let b of [-1,1]){
  const x=s*(R.carWidth/2-.02),z=b*(R.carLength/2-.044)
  wheel(x,.043,z,.036,.036,dark);wheel(x+s*.018,.043,z,.021,.006,0xffb348)
  for(let i=0;i<8;i++){
   const a=i*Math.PI/4
   const roller=wheel(x,.043+.035*Math.cos(a),z+.035*Math.sin(a),.008,.042,0x303336)
   roller.rotateOnWorldAxis(new T.Vector3(0,Math.cos(a),Math.sin(a)),s*b*.53)
  }
 }
 const lens=wheel(0,R.cameraHeight,-.134,.018,.014,0x448db1);lens.rotation.set(Math.PI/2,0,0)
 return car
}

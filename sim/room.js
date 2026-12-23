import * as T from './node_modules/three/build/three.module.js'
import {room as R,clear,obstacles} from './world.js'
const $=id=>document.getElementById(id)
const scene=new T.Scene(), overview=new T.PerspectiveCamera(38,1,.03,50)
const eye=new T.PerspectiveCamera(2*Math.atan(240/R.focal)*180/Math.PI,4/3,.012,20)
const renderer=new T.WebGLRenderer({antialias:true,preserveDrawingBuffer:true})
renderer.setClearColor(0xe7eae6)
renderer.shadowMap.enabled=true
renderer.shadowMap.type=T.PCFShadowMap
renderer.shadowMap.autoUpdate=false
renderer.shadowMap.needsUpdate=true
const main=document.createElement("canvas"), mini=document.createElement('canvas')
$('stage').append(main); $('mini').append(mini)
mini.width=640;mini.height=480
const screen=main.getContext('2d'),ctx=mini.getContext('2d')
const camera=document.createElement('canvas')
camera.width=640;camera.height=480
const cameraCtx=camera.getContext('2d')
const sensor=document.createElement('canvas')
sensor.width=640;sensor.height=480
const raw=sensor.getContext('2d')
raw.setTransform(-1,0,0,-1,640,480)
scene.add(new T.HemisphereLight(0xfffcf6,0xced7da,1.9))
const sun=new T.DirectionalLight(0xfff1dd,2.15)
sun.position.set(-2,8,-3);sun.castShadow=true
Object.assign(sun.shadow.camera,{left:-5,right:5,top:5,bottom:-5,near:.1,far:18})
sun.shadow.mapSize.set(1024,1024);sun.shadow.normalBias=.006;scene.add(sun)
const cube=new T.BoxGeometry(), mats=new Map()
function mesh(parent,geo,color,x,y,z){
 if(!mats.has(color))mats.set(color,new T.MeshStandardMaterial({color,roughness:.84}))
 const m=new T.Mesh(geo,mats.get(color));m.position.set(x,y,z);m.castShadow=m.receiveShadow=true;parent.add(m);return m
}
function box(x,y,z,w,h,d,c,parent=scene){
 const m=mesh(parent,cube,c,x,y,z);m.scale.set(w,h,d);return m
}
const steel=0x45606a,white=0xfff9ea,wood=0xc8925e,dark=0x24333b,teal=0x267d79
function solid(x,z,w,h,d,c){
 obstacles.push([x,z,w,d]);return box(x,h/2,z,w,h,d,c)
}
const {width:W,length:L,tile:t}=R
box(0,-.085,0,W+.08,.16,L+.08,0x889697)
// Static speckled tile material; no screen-space markers in the sensor.
const stone=document.createElement('canvas');stone.width=stone.height=512
const ink=stone.getContext('2d')
ink.fillStyle='#ffffff';ink.fillRect(0,0,512,512)
let seed=13
function random(){seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296}
for(let i=0;i<2400;i++){
 ink.fillStyle='rgba(65,58,50,'+(.03+random()*.32)+')'
 ink.fillRect(random()*512,random()*512,1+random()*6,1+random()*4)
}
const tileMap=new T.CanvasTexture(stone)
for(let i=0;i<W/t;i++)for(let j=0;j<L/t;j++)
 box((i+.5)*t-W/2,-.012,(j+.5)*t-L/2,t-.004,.024,t-.004,[0xe3ded1,0xe6e4d9,0xdeddd3][(i*5+j*7)%3]).material.map=tileMap
// Walls are culled from outside to expose the room.
const walls=[]
for(const s of [-1,1]){
 const wall=new T.Group();scene.add(wall);walls.push(wall)
 box(s*(W/2+.04),1.42,0,.08,2.84,L,0xe6e5da,wall)
 box(s*W/2,.07,0,.04,.14,L,steel,wall)
}
const back=new T.Group();scene.add(back);walls.push(back)
box(0,1.42,-L/2-.04,W,2.84,.08,0xd0dfdb,back)
box(0,1.65,-2.98,2.3,1.7,.06,steel,back)
for(let i=-1;i<=1;i++)for(let j of [1.25,2.05])
 box(i*.75,j,-2.94,.71,.75,.035,0xbbe2eb,back)
for(let s of [-1,1])for(let i=0;i<6;i++)
 box(s*(1.12+i*.08),1.46,-2.83+.05*(i%2),.1,2.45,.12,i%2?teal:0x42948d,back)
const front=new T.Group();scene.add(front);walls.push(front)
box(0,1.43,L/2+.04,W,2.86,.08,white,front)
box(0,1.04,L/2,.94,2.08,.04,wood,front)
box(.36,1,L/2-.04,.12,.05,.08,steel,front)
for(const s of [-1,1])for(const z of R.rows){
 const x=s*R.deskX,linen=(s*z>0)?0x507695:0x478d85
 // Loft bed, guard, linen and a ladder.
 for(const u of [-1,1])for(const v of [-1,1])
  solid(x+.39*u,z+1.02*v,.05,2.05,.05,steel)
 box(x,1.59,z,.84,.11,2.09,steel)
 box(x,1.7,z,.81,.14,2.02,white)
 box(x,1.8,z+.23,.8,.1,1.52,linen)
 box(x,1.86,z-.39,.81,.055,.28,0x9abcd0)
 box(x,1.83,z-.79,.61,.13,.32,white)
 for(const h of [1.85,2.02])box(x-s*.39,h,z-.23,.038,.035,1.58,steel)
 for(const a of [.57,.96])solid(x-s*.42,z+a,.035,1.68,.035,steel)
 for(let i=1;i<=6;i++)box(x-s*.42,.25*i,z+.765,.038,.032,.4,steel)
 solid(x,z+.78,.75,1.52,.46,wood)
 box(x-s*.38,.79,z+.78,.03,1.38,.4,0xe7c197)
 box(x-s*.4,.82,z+.67,.025,.18,.025,steel)
 solid(x+s*.05,z-.2,.65,.76,1.42,0xd9b68b)
 box(x,.77,z-.2,.74,.06,1.5,wood)
 box(x+s*.2,1.06,z-.28,.04,.42,.67,dark)
 box(x+s*.175,1.06,z-.28,.01,.36,.6,0x7192a5)
 box(x-s*.17,.81,z-.22,.15,.02,.44,dark)
 for(let i=0;i<5;i++)box(x,.94,z-.91+i*.05,.21,.27+.08*(i%2),.046,[teal,white,0xbc6245][i%3])
 const q=s*(s>0&&z<0?.53:.74)
 obstacles.push([q,z,.42,.46])
 for(let a of [-1,1])for(let b of [-1,1])box(q+a*.17,.22,z+b*.18,.034,.44,.034,steel)
 box(q,.46,z,.42,.07,.46,s>0?0xca7042:teal)
 box(q-s*.19,.7,z,.05,.45,.46,dark)
}
function carton(x,z,w,h,d,label){
 solid(x,z,w,h,d,0xb47a43)
 box(x,h+.003,z,.065,.006,d,0xddae70)
 box(x,h/2,z+d/2,.066,h,.006,0xd6a063)
 if(label){
  box(x+.035,h*.56,z+d/2+.006,.225,.18,.008,0xffffff)
  for(let i=0;i<14;i++)box(x-.04+i*.009,h*.5,z+d/2+.012,.003+i%3*.001,.04,.004,dark)
 }else{
  for(let s of [-1,1]){
   box(x+s*.17,h/2,z+d/2+.006,.018,h,.01,white)
   box(x+s*.17,h+.01,z,.018,.01,d,white)
  }
  box(x,.08,z+d/2+.01,w,.03,.006,teal)
 }
}
carton(-.49,-1.04,.56,.68,.62,false)
carton(R.targetX,R.targetZ,.52,.39,.38,true)
solid(R.targetX,R.targetZ+.38,.54,.026,.32,0x72797e)
const car=new T.Group();scene.add(car)
box(0,.07,0,R.carWidth-.06,.045,R.carLength,0xe96726,car)
box(0,.1,0,.135,.021,.19,dark,car)
box(0,.117,.02,.122,.012,.13,teal,car)
box(0,.128,.02,.058,.015,.065,steel,car)
box(0,.14,-.096,.04,.086,.035,dark,car)
box(0,R.cameraHeight,-.11,.1,.05,.036,dark,car)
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
eye.setViewOffset(640,480,320-R.principalX,0,640,480)
eye.position.set(0,R.cameraHeight,-.143);eye.rotation.x=-R.pitch;car.add(eye)
let mode=0, angle, tilt, distance, drag, dirty=true
let state={},held=false,pending=null,epoch=0,stamp=0,frameTime=0
car.traverse(m=>{m.castShadow=false})
const session=crypto.randomUUID()
const buttons=[...document.querySelectorAll('nav button')]
const status=$('status')
function stop(){
 startAgent=null
 epoch++;held=false;pending={op:'stop'};state={};stamp=0;dirty=true
 status.textContent='Stopped'
}
function view(n){
 mode=n;dirty=true
 buttons.forEach((b,i)=>b.classList.toggle('active',i===n))
 $('feed').textContent=n===2?'01 Room overview':'01 Robot camera'
}
function reset(){
 stop();car.position.set(0,0,R.start);car.rotation.y=0
 angle=.57;tilt=.88;distance=10.8;view(0)
}
buttons.forEach((b,i)=>b.onclick=()=>view(i))
$('reset').onclick=reset;$('stop').onclick=stop
function hold(){
 if(state.turn||state.valid>=8)held=true
 else status.textContent='Select a floor point and wait for tracking, or choose a turn'
}
$('hold').onpointerdown=e=>{e.currentTarget.setPointerCapture(e.pointerId);hold()}
$('hold').onlostpointercapture=stop
for(const dir of ['l','r'])$(dir).onclick=()=>{
 if(!held&&state.seq)pending={op:'turn',id:state.id,dir}
}
window.onkeydown=e=>{
 if(e.target.matches('input,textarea'))return
 if(e.code==='Space'){e.preventDefault();stop()}
 if(e.code==='KeyH'&&!e.repeat)hold()
}
window.onkeyup=e=>{if(e.code==='KeyH'&&!e.target.matches('input,textarea'))stop()}
window.onblur=stop
window.onresize=()=>{dirty=true}
function select(e){
 if(held||!state.seq)return
 const r=e.currentTarget.getBoundingClientRect(),scale=Math.min(r.width/640,r.height/480)
 const p=[320+(e.clientX-r.left-r.width/2)/scale,240+(e.clientY-r.top-r.height/2)/scale]
 pending={op:'target',seq:state.seq,p}
}
mini.onclick=e=>{if(mode===2)view(0);else select(e)}
main.onclick=e=>{if(mode===2)select(e)}
main.onpointerdown=e=>{main.setPointerCapture(e.pointerId);drag=[e.clientX,e.clientY,angle,tilt]}
main.onpointermove=e=>{
 if(!drag||mode!==0)return
 angle=drag[2]-(e.clientX-drag[0])*.007
 tilt=T.MathUtils.clamp(drag[3]+(e.clientY-drag[1])*.007,.13,1.56);dirty=true
}
main.onpointerup=()=>{drag=null}
main.onpointercancel=()=>{drag=null}
main.onwheel=e=>{
 if(mode===2)return
 e.preventDefault();distance=T.MathUtils.clamp(distance*Math.exp(e.deltaY*.001),3,17);dirty=true
}
// Only the physical plant reads world coordinates. No feedback of pose or
// collision geometry to the controller. Wheel gains are uncalibrated.
function move(dt,now){
 if(!held||!state.active||now-stamp>240)return
 const [a,b,c,d]=state.wheels
 const forward=(a-b+c-d)/4, yaw=(a+b+c+d)/4
 if(!forward&&!yaw)return
 car.rotation.y-=yaw*.023*dt
 const p=car.position,ds=forward*.004*dt
 const x=p.x-Math.sin(car.rotation.y)*ds,z=p.z-Math.cos(car.rotation.y)*ds
 if(clear(x,z))p.set(x,0,z)
 dirty=true
}
function render(cam,w,h){
 const onboard=cam===eye
 const aspect=w/h
 cam.aspect=aspect
 if(onboard)cam.fov=2*Math.atan(240/R.focal*Math.max(1,4/3/aspect))*180/Math.PI
 else{
  const a=mode===1?0:angle,b=mode===1?1.5707:tilt
  const d=distance*Math.max(1,1.07/aspect)
  cam.position.set(d*Math.sin(a)*Math.cos(b),.7+d*Math.sin(b),d*Math.cos(a)*Math.cos(b))
  cam.lookAt(0,.7,0)
 }
 cam.updateProjectionMatrix()
 walls[0].visible=onboard||cam.position.x>-W/2
 walls[1].visible=onboard||cam.position.x<W/2
 walls[2].visible=onboard||cam.position.z>-L/2
 walls[3].visible=onboard||cam.position.z<L/2

 renderer.setViewport(0,0,w,h)
 renderer.render(scene,cam)
}
function frame(){
 const w=main.clientWidth,h=main.clientHeight
 if(main.width!==w||main.height!==h){
  main.width=w;main.height=h
  renderer.setSize(Math.max(w,640),Math.max(h,480),false)
 }
 render(eye,640,480);cameraCtx.drawImage(renderer.domElement,0,480-renderer.domElement.height)
 raw.drawImage(camera,0,0)
 render(overview,mode===2?640:w,mode===2?480:h)
 if(mode===2){
  ctx.drawImage(renderer.domElement,0,480-renderer.domElement.height)
  const scale=Math.min(w/640,h/480)
  screen.fillStyle='#172d30';screen.fillRect(0,0,w,h)
  screen.drawImage(camera,w/2-320*scale,h/2-240*scale,640*scale,480*scale)
 }else{
  screen.drawImage(renderer.domElement,0,h-renderer.domElement.height);ctx.drawImage(camera,0,0)
 }
 const {x,z}=car.position
 $('pose').textContent=x.toFixed(2)+' m / '+(R.start-z).toFixed(2)+' m / '+Math.round(-car.rotation.y*180/Math.PI)%360+' deg'
 dirty=false
}
$('save').onclick=()=>{
 const a=document.createElement('a');a.download='vln-camera.png';a.href=camera.toDataURL();a.click()
}
let startAgent=null,auto=false
const task=$('task'),key=$('key'),run=$('run')
$('cancel').onclick=stop
run.onclick=()=>{
 if(!task.value.trim()){task.focus();return}
 if(!$('auth').hidden&&!key.value.trim()){key.focus();return}
 stop()
 startAgent={startAgent:true,task:task.value.trim(),key:key.value.trim()}
 clips.length=0;$('replay')?.remove()
 run.disabled=true;run.textContent='Preparing...'
 run.blur()
}
async function step(){
 const version=epoch
 const cmd=pending||(auto?null:(held?{op:'hold',id:state.id,tick:state.seq}:null))
 const launch=startAgent
 startAgent=null
 pending=null
 try{
  const result=await fetch('/step',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({session,cmd,...launch,jpg:sensor.toDataURL('image/jpeg',.92).split(',')[1]}),
   signal:AbortSignal.timeout(800)})
  if(!result.ok)throw Error(result.status===409?'Another window is using the simulator':'Simulation service is unavailable')
  const next=await result.json()
  if(version!==epoch)return
  state=next;stamp=performance.now()
  if(next.agent){
   $("pilot").hidden=false
   const {phase,lines,hold}=next.agent
   auto=phase!=="Waiting"&&phase!=="Finished"
   $('auth').hidden=!next.agent.needsKey
   if(!next.agent.needsKey)key.value=''
   task.disabled=run.disabled=auto
   run.textContent=auto?phase:'Start navigation'
   if(auto)held=hold
   recordCamera(phase)
   const log=$("journal"),text=lines.join("\n")
   if(log.textContent!==text){log.textContent=text;log.scrollTop=log.scrollHeight}
  }
  if(next.error||(!next.turn&&!next.xy))held=false
  if(!errorUntil||stamp>errorUntil||next.error){
   status.textContent=next.error||next.msg
   errorUntil=next.error?stamp+1000:0
  }
  $('feedback').textContent='Inliers '+next.valid+' | Steps '+next.steps+' | Wheels '+next.wheels.join(' ')
 }catch(e){
  stop();status.textContent=e.message
 }finally{busy=false}
}
let busy=false,errorUntil=0
reset()
let last=performance.now()
renderer.setAnimationLoop(now=>{
 if(now-last<45)return
 move(Math.min(.14,(now-last)/1000),now);last=now
 if(dirty)frame()
 if(!busy&&now-frameTime>=65&&!document.hidden){
  busy=true;frameTime=now;step()
 }
})

// Retain a bounded camera replay locally. Never submit playback to floor.
const clips=[]
let recorded=0
function recordCamera(phase){
 if(phase==='Waiting')return
 if(phase==='Finished'){
  if($('replay')||!clips.length)return
  const button=document.createElement('button')
  button.id='replay';button.textContent='Robot camera replay'
  $('journal').after(button)
  button.onclick=async()=>{
   button.disabled=true
   const dialog=document.createElement('dialog'),img=new Image()
   img.style.width='min(76vw,800px)'
   dialog.append(img);document.body.append(dialog);dialog.showModal()
   dialog.onclick=()=>dialog.close()
   for(const src of clips){
    if(!dialog.open)break
    img.src=src
    await new Promise(resolve=>setTimeout(resolve,160))
   }
   dialog.remove();button.disabled=false
  }
 }else if(performance.now()-recorded>140&&clips.length<900){
  recorded=performance.now();clips.push(camera.toDataURL('image/jpeg',.8))
 }
}

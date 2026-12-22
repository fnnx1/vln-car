// The host binary binds a kernel-assigned port and accepts only a PTY.
const {spawn,execFileSync}=require('node:child_process')
const fs=require('node:fs'),assert=require('node:assert/strict'),http=require('node:http')
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms))
const tmp=fs.mkdtempSync(process.cwd()+'/target/native/test-')
const cable=spawn('socat',['pty,raw,echo=0,link='+tmp+'/serial','-'],{stdio:['pipe','pipe','inherit']})
let serial='',child,port,key
cable.stdout.on('data',d=>serial+=d)
function request(path,body,auth=true){
 return new Promise((resolve,reject)=>{
  const req=http.request({host:'127.0.0.1',port,path,method:body?'POST':'GET',headers:{Host:'127.0.0.1:8765',...auth&&key?{'X-Key':key}:{}}},res=>{
   const chunks=[]
   res.on('data',d=>chunks.push(d))
   res.on('end',()=>resolve([res.statusCode,Buffer.concat(chunks)]))
  })
  req.on('error',reject);req.end(body?JSON.stringify(body):undefined)
 })
}
const get=async path=>JSON.parse((await request(path))[1])
const send=async (op,extra={},fail=false)=>{
 const [code,data]=await request('/',{op,...extra})
 assert.equal(code,200)
 const result=JSON.parse(data)
 assert.equal(Boolean(result.error),fail,op+' '+data)
}
const wheels=d=>d.map((v,i)=>'#00'+(6+i)+'P'+(1500+v)+'T0000!').join('')
const stop=wheels([0,0,0,0])
async function main(){
 for(let i=0;i<100&&!fs.existsSync(tmp+'/serial');i++)await wait(10)
 fs.symlinkSync(process.cwd()+'/target/debug/vln-car',tmp+'/motor')
 child=spawn(process.cwd()+'/native/target/debug/floor',['--simulate',fs.realpathSync(tmp+'/serial'),process.cwd()+'/target/record/915.jpg'],{cwd:tmp,stdio:['ignore','pipe','inherit']})
 port=await new Promise((resolve,reject)=>{
  child.once('exit',()=>reject(Error('startup')))
  child.stdout.once('data',d=>resolve(Number(String(d).split(':').at(-1))))
 })
 await wait(130)
 key=String((await request('/'))[1]).match(/'X-Key':'([0-9a-f]+)'/)[1]
 assert.equal((await request('/',{op:'stop'},false))[0],403)
 assert.equal((await request('/views.zip',null,false))[0],403)
 await send('target',{seq:(await get('/frame')).seq,p:[305,280]},true)
 for(const [dir,p,first] of [['l',null,[-1,-1,-1,-1]],['r',null,[1,1,1,1]],[null,[305,411],[1,-1,1,-1]],[null,[10,479],[-1,-1,-1,-1]],[null,[638,479],[1,1,1,1]]]){
  serial=''
  const frame=await get('/frame')
  if(dir)await send('turn',{id:frame.id,dir})
  else await send('target',{seq:frame.seq,p})
  await wait(150)
  const st=await get('/frame')
  assert(!p||st.valid>=8,st.msg)
  assert.equal(serial,'')
  const tick=await get('/tick')
  await send('hold',{...tick,tick:0},true)
  await send('hold',tick)
  await wait(125)
  assert.equal(serial.slice(0,60),wheels(first))
  await send('view',{},true)
  if(dir==='r')await wait(520)
  else await send('stop')
  await wait(60)
  assert(serial.endsWith(stop.repeat(3)))
  await send('hold',tick,true)
  assert.equal((await get('/frame')).xy,null)
  await wait(550)
 }
 await send('view');await wait(90);await send('view')
 const [code,zip]=await request('/views.zip')
 assert.equal(code,200)
 fs.writeFileSync(tmp+'/views.zip',zip)
 execFileSync('unzip',['-t',tmp+'/views.zip'])
 const views=JSON.parse(execFileSync('unzip',['-p',tmp+'/views.zip','views.json']))
 assert.equal(views.length,2);assert.equal(views[0].yaw_deg,null);assert(views[1].seq>views[0].seq)
 await send('clear');assert.equal((await get('/frame')).views,0)
 console.log('HTTP + PTY: auth, hold, both turns, forward, both side targets, release, expiry, ZIP OK')
}
main().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>{child?.kill();cable.kill()})

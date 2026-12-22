const fs=require('node:fs'),assert=require('node:assert/strict')
const html=fs.readFileSync('point/index.html','utf8')
new (require('node:vm').Script)(html.split('<script>')[1].split('</script>')[0])
const src=html.slice(html.indexOf('const hold='),html.indexOf("el('cal').onclick"))
const handlers={},window={addEventListener:(k,f)=>handlers[k]=f},document={...window,hidden:false}
const button={style:{},setPointerCapture(){}},el=()=>button,calls=[],note=()=>{}
let holding=false,pts=null,busy=false,state={live:true,xy:[1,40],id:1},timer,okAt=performance.now()
const send=async op=>calls.push(op)
const fetch=async()=>({json:async()=>({id:1,tick:42})})
eval(src)
const event={pointerId:1,isPrimary:true,button:0,preventDefault(){},code:'KeyH',target:{}}
button.onpointerdown(event)
setTimeout(async()=>{
 assert(holding&&calls.length>=3&&calls.every(x=>x==='hold'))
 handlers.pointerup(event)
 assert(!holding&&calls.at(-1)==='stop')
 handlers.keydown(event);await new Promise(r=>setImmediate(r));assert(holding&&calls.at(-1)==='hold')
 handlers.keyup(event);assert(!holding&&calls.at(-1)==='stop')
 state.xy=null;state.turn='r';okAt=performance.now()
 handlers.keydown(event);await new Promise(r=>setImmediate(r));assert(holding&&calls.at(-1)==='hold')
 handlers.keyup(event);assert(!holding&&calls.at(-1)==='stop')
 state.turn='l'
 handlers.keydown(event);handlers.blur();assert(!holding)
 okAt=performance.now()-400;handlers.keydown(event);assert(!holding)
 console.log('JS syntax, pointer, repeat, keyboard, turn, blur, timeout OK')
},245)

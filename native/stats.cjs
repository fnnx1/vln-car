// Usage: node native/stats.cjs result.log
const fs = require('node:fs'), assert = require('node:assert')
const log = fs.readFileSync(process.argv[2], 'utf8')
const rows = log.replace(/point difference [^\n]*\nopencv=[^\n]*\n/g, '')
  .split('\n').filter(l=>/^\d+\.jpg /.test(l)).map(l=>l.split(' '))
const keys = new Set(rows.map(r=>r.slice(0,3).join(' ')))
assert.equal(keys.size, rows.length)
for(const r of rows){
  assert.equal(r.length,9)
  for(let j=0;j<3;j++) for(let p=0;p<3;p++) assert(keys.has([r[0],j,p].join(' ')))
}
assert(rows.length)
for(let p=0;p<3;p++){
  const samples=rows.filter(r=>+r[2]===p)
  console.log('path',p,'n',samples.length,'mean p50 p95 (ms)')
  for(let i=p?3:5;i<=6;i++){
    const v=samples.map(r=>+r[i]/1000).sort((a,b)=>a-b)
    assert(v.every(x=>x>0))
    console.log(['tensor','score','local','both'][i-3],...[v.reduce((a,b)=>a+b)/v.length,...[.5,.95].map(q=>v[Math.ceil(q*v.length)-1])].map(x=>x.toFixed(4)))
  }
}

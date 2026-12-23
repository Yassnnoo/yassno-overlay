'use strict'
// A button-only summary. No binary telemetry, archive extraction or simulation.
const fs=require('node:fs/promises'),path=require('node:path')
const {log,parse}=require('./scan.cjs')
async function small(file){
 const h=await fs.open(file,'r')
 try{
 const st=await h.stat()
 if(st.size<1||st.size>262144||Date.now()-st.mtimeMs<3000)throw Error('Файл недоступен или ещё записывается')
 const b=Buffer.alloc(st.size)
 let read=await h.read(b,0,b.length,0)
 if(read.bytesRead!==b.length)throw Error('Неполный файл')
 return b.toString('utf8')
 }finally{await h.close()}
}
let saved,pending
async function summary(){
 const list=await fs.readdir(log)
 const file=list.filter(n=>/^\d{4}-\d\d-\d\d - \d\d-\d\d-\d\d - .+\.ldx$/i.test(n)).sort().pop()
 if(!file)throw Error('Нет LDX')
 const stem=path.join(log,file.slice(0,-4))
 const meta=await small(stem+'.ldx'),txt=await small(stem+'.svm')
 const s=parse(txt)
 const time=meta.match(/Id="Fastest Time" Value="([\d:.]+)"/)?.[1]
 const lap=meta.match(/Id="Fastest Lap" Value="(\d+)"/)?.[1]
 return {file,time,lap,liters:s.liters,front:8.5+.5*s.z[12],rear:30+4*s.z[13],power:s.z[4],coast:s.z[5],notes:txt.match(/^Notes="(.*)"/m)?.[1]||'',date:Date.now()}
}
module.exports=async()=>{
 if(saved&&Date.now()-saved.date<5000)return saved
 if(!pending)pending=summary().then(r=>saved=r).finally(()=>{pending=null})
 return pending
}

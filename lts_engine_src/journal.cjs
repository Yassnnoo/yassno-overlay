'use strict'
const fs=require('fs'),path=require('path'),{parse}=require('./scan.cjs'),{median}=require('./telemetry.cjs')
function history(track,sessions){
 const dir=path.join(__dirname,'history',track)
 const list=[...sessions],files=new Set(list.map(s=>s.file))
 if(fs.existsSync(dir))for(let n of fs.readdirSync(dir).filter(n=>/^[a-f0-9]{64}\.json$/.test(n))){
 const {key,record,file}=JSON.parse(fs.readFileSync(path.join(dir,n),'utf8'))
 if(files.has(file)||!record.driver||(record.car&&record.car!==sessions[0]?.car))continue
 list.push({...record,file,stamp:Number(key.split('-')[2])})
 }
 return list
}
function review(track,a,variants,sessions){
 const dir=path.join(__dirname,'history',track)
 fs.mkdirSync(dir,{recursive:true})
 const file=path.join(dir,'forecasts.json')
 let journal=fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):[]
 const checks=[],seen=new Set()
 for(const rec of journal){
 const attempts=sessions.filter(s=>s.stamp>rec.date&&s.liters===rec.liters&&Math.abs(s.fuel-rec.fuel)<=3&&Math.abs((s.trackC??0)-(rec.trackC??0))<4&&JSON.stringify(Object.entries(s.settings).sort())===rec.signature)
 if(!attempts.length||seen.has(rec.signature))continue
 seen.add(rec.signature)
 const times=attempts.map(s=>s.t)
 checks.push({mode:rec.mode,n:times.length,predicted:rec.delta,actual:median(times)-rec.baseTime})
 }
 const date=Date.now()
 for(const [mode,v] of Object.entries(variants)){
 const signature=parse(Buffer.from(v.svm,'base64').toString('utf8')).signature
 if(v.changes.length===0||Math.abs(v.liters-a.liters)>3||journal.some(r=>r.base===a.id&&r.signature===signature))continue
 journal.push({date,base:a.id,baseTime:a.t,mode,signature,delta:v.delta[0],liters:v.liters,fuel:a.fuel,trackC:a.trackC})
 }
 if(Object.keys(variants).length){
 fs.writeFileSync(file+'.tmp',JSON.stringify(journal.slice(-200)))
 fs.renameSync(file+'.tmp',file)
 }
 return {checks,stored:journal.length}
}
function corrections(track,a,sessions,controls){
 const file=path.join(__dirname,'history',track,'forecasts.json')
 let corrections=new Map()
 if(fs.existsSync(file))for(const rec of JSON.parse(fs.readFileSync(file,'utf8'))){
 if(rec.base!==a.id)continue
 const attempts=sessions.filter(s=>s.stamp>rec.date&&s.liters===rec.liters&&Math.abs(s.fuel-rec.fuel)<=3&&Math.abs((s.trackC??0)-(rec.trackC??0))<4&&JSON.stringify(Object.entries(s.settings).sort())===rec.signature)
 if(attempts.length<2)continue
 let residual=median(attempts.map(s=>s.t))-rec.baseTime-rec.delta
 corrections.set(attempts[0].z.join(),Math.max(-.15,Math.min(.15,residual*attempts.length/(attempts.length+4))))
 }
 return corrections
}
module.exports={review,history,corrections}

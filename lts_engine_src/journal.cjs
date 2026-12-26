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
const signatureOf=s=>JSON.stringify(Object.entries(s.settings).sort())
function comparisons(records,rows){
 const sessions=rows.filter(s=>s.settings&&s.z&&s.t>0&&s.fuel>0)
 const index=new Map(sessions.map(s=>[s.id,s]))
 const bySetup=new Map()
 for(const s of sessions){
  const key=signatureOf(s)
  if(!bySetup.has(key))bySetup.set(key,[])
  bySetup.get(key).push(s)
 }
 // One result per outing. Prefer the latest matching forecast made before it.
 const assigned=new Map()
 for(const rec of records){
  const base=index.get(rec.base)
  if(!base||!Number.isFinite(rec.date)||!Number.isFinite(rec.delta)||base.t!==rec.baseTime||base.stamp>rec.date)continue
  if(signatureOf(base)===rec.signature)continue
  if(rec.original&&rec.original!==signatureOf(base))continue
  for(const s of bySetup.get(rec.signature)||[]){
   if(s.id===base.id||s.stamp<=rec.date||s.liters!==rec.liters||base.car!==s.car)continue
   const old=assigned.get(s.id)
   if(old&&old.rec.date>=rec.date)continue
   let reason=''
   if(Math.abs(s.fuel-rec.fuel)>3)reason='разница топлива больше 3 л'
   else if(s.trackC!=null&&rec.trackC!=null&&Math.abs(s.trackC-rec.trackC)>=4)reason='температура трассы отличается на 4 °C или больше'
   assigned.set(s.id,{rec,base,s,reason})
  }
 }
 return [...assigned.values()].sort((x,y)=>y.s.stamp-x.s.stamp)
}
function verification({rec,base,s,reason}){
 const result={mode:rec.mode,modes:rec.modes||[rec.mode],base:base.id,test:s.id,date:rec.date,
  predicted:rec.delta,adjust:rec.adjust||0,actual:s.t-base.t,reason,missingTemp:base.trackC==null||s.trackC==null}
 if(reason)return result
 if(base.sectors?.length===8&&s.sectors?.length===8){
  result.sections=s.sectors.map((time,i)=>({before:base.sectors[i],after:time,
   actual:time-base.sectors[i],predicted:rec.parts?.[i]??null}))
  result.approx=!!(base.estimated||s.estimated)
 }
 return result
}
function review(track,a,variants,sessions){
 const dir=path.join(__dirname,'history',track)
 fs.mkdirSync(dir,{recursive:true})
 const file=path.join(dir,'forecasts.json')
 let journal=fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):[]
 const tests=comparisons(journal,sessions).map(verification)
 const checks=tests.filter(x=>!x.reason)
 const date=Date.now(),original=signatureOf(a)
 for(const [mode,v] of Object.entries(variants)){
  const signature=parse(Buffer.from(v.svm,'base64').toString('utf8')).signature
  if(signature===original||!v.isolated.length||!Number.isFinite(v.forecast.delta))continue
  const existing=journal.find(r=>r.base===a.id&&r.signature===signature&&r.original===original)
  if(existing){
   if(!existing.modes.includes(mode))existing.modes.push(mode)
   continue
  }
  journal.push({date,base:a.id,baseTime:a.t,mode,modes:[mode],signature,original,
   delta:v.forecast.delta,parts:v.forecast.parts,adjust:v.adjust,liters:v.liters,fuel:a.fuel,trackC:a.trackC})
 }
 if(Object.keys(variants).length){
 fs.writeFileSync(file+'.tmp',JSON.stringify(journal.slice(-200)))
 fs.renameSync(file+'.tmp',file)
 }
 return {tests,checks,stored:journal.length}
}
function corrections(track,a,sessions,controls){
 const file=path.join(__dirname,'history',track,'forecasts.json')
 let corrections=new Map()
 const journal=fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):[]
 const groups=new Map()
 for(const {rec,s,reason} of comparisons(journal,sessions)){
  if(reason||rec.base!==a.id)continue
  if(!groups.has(rec))groups.set(rec,[])
  groups.get(rec).push(s)
 }
 for(const [rec,attempts] of groups){
 if(attempts.length<2)continue
 let residual=median(attempts.map(s=>s.t))-rec.baseTime-rec.delta
 corrections.set(attempts[0].z.join(),Math.max(-.15,Math.min(.15,residual*attempts.length/(attempts.length+4))))
 }
 return corrections
}
module.exports={review,history,corrections,comparisons,verification}

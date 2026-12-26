'use strict'
const fs=require('node:fs'),path=require('node:path')

// Try one click at a time. At high speed prioritise the wings over mechanical balance.
const symptoms={
 pushIn:[[5,-1],[2,-1],[12,1]],
 pushMid:[[2,-1],[12,1]],
 looseIn:[[5,1],[3,-1],[13,1]],
 looseOut:[[3,-1],[13,1]],
 pushOut:[[4,-1],[2,-1]],
 locks:[[19,-1]],
 straight:[[13,-1],[12,-1]]
}
function restore(track,sessions){
 if(!/^[a-zA-Z0-9_]+$/.test(track))return
 for(const s of sessions){
  if(!/^[a-f0-9]{16}$/.test(s.id)||!/^\w+$/.test(s.car))continue
  try{
   const record=JSON.parse(fs.readFileSync(path.join(__dirname,'pilot',track,s.car,s.id+'.json'),'utf8'))
   if(record.stamp===s.stamp&&Object.hasOwn(symptoms,record.issue))s.issue=record.issue
  }catch(e){if(e.code!=='ENOENT')throw Error('Не удалось прочитать отзыв для '+s.file)}
 }
}
function propose(a,controls){
 if(!Object.hasOwn(symptoms,a.issue)||!a.settings||!a.z)return null
 const steps=[...symptoms[a.issue]]
 const speed=a.evidence?.speed?.[a.issue]
 if(speed>160&&!['straight','locks'].includes(a.issue)){
  const wing=a.issue.startsWith('loose')?13:12
  const idx=steps.findIndex(([i])=>i===wing)
  if(idx>=0)steps.splice(idx,1)
  steps.unshift([wing,1])
 }
 for(const [i,direction] of steps){
  const [,key,low,step,limit]=controls[i]
  const index=(a.z[i]-low)/step
  if(!Number.isInteger(index)||index<0||index>limit||index+direction<0||index+direction>limit)continue
  const matching=Object.keys(a.settings).filter(k=>k.endsWith(']'+key+'Setting'))
  if(matching.length!==1||a.settings[matching[0]]!==index)continue
  const z=a.z.slice()
  z[i]=low+step*(index+direction)
  return {z,index:i}
 }
 return null
}

// One best lap, eight equal distance intervals shared with the forecast map.
// Estimate each wheel's free rolling scale independently from coasting/straight samples.
function observe(points,length){
 const {median}=require('./telemetry.cjs')
 const neutral=points.filter(p=>p.kmh>85&&p.brake<.03&&(p.gas<.9||p.kmh>145)&&p.turn<.12)
 const scales=[0,1,2,3].map(i=>median(neutral.map(p=>p.spin?.[i]>0?p.spin[i]/p.kmh:null)))
 const valid=scales.every(v=>v>.35&&v<1.6)&&neutral.length>=6
 const bins=Array.from({length:8},()=>({pushIn:0,pushMid:0,looseOut:0,pushOut:0,locks:0,spin:0}))
 const samples={pushIn:[],pushMid:[],looseOut:[],pushOut:[]}
 let last=null,locking=0,spinning=0
 for(const p of points){
  const k=Math.floor(8*p.d/length)
  if(!bins[k]||p.kmh<55||!Number.isFinite(p.turn+p.gas+p.brake+p.kmh)){last=null;continue}
  const b=bins[k],turning=p.turn>.12
  const consecutive=last&&p.time>last.time&&p.time-last.time<=.35
  if(turning&&p.brake>.1){b.pushIn++;samples.pushIn.push(p.kmh)}
  if(turning&&p.brake<.05&&p.gas<.6){b.pushMid++;samples.pushMid.push(p.kmh)}
  if(turning&&p.gas>.6){b.pushOut++;samples.pushOut.push(p.kmh)}
  if(turning&&consecutive&&last.gas-p.gas>.22&&p.brake<.05){b.looseOut++;samples.looseOut.push(p.kmh)}
  // A single bad wheel sample must not count as a lock-up or spin.
  const ratios=valid&&p.spin?.map((v,i)=>v/(scales[i]*p.kmh))
  const lock=ratios&&p.brake>.2&&Math.min(...ratios)<.65
  const slip=ratios&&p.gas>.5&&turning&&Math.max(...ratios.slice(2))>1.18
  locking=lock?(consecutive?locking+1:1):0
  spinning=slip?(consecutive?spinning+1:1):0
  if(locking===2)bins[Math.floor(8*last.d/length)].locks++
  if(spinning===2)bins[Math.floor(8*last.d/length)].spin++
  last=p
 }
 const speed=Object.fromEntries(Object.entries(samples).map(([k,v])=>[k,v.length>=3?median(v):null]))
 speed.looseIn=speed.pushIn
 return {valid,bins,speed}
}
module.exports={restore,propose,observe}

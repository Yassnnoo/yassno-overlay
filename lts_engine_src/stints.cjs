'use strict'
const {median}=require('./telemetry.cjs')

const round=x=>Number.isFinite(x)?+x.toFixed(5):null
const avg=values=>values.length?values.reduce((sum,x)=>sum+x,0)/values.length:null
const full=values=>values.length>0&&values.every(Number.isFinite)
const wheels=[0,1,2,3]

function measure(laps){
 const times=laps.map(l=>l.time),mean=avg(times)
 const pace=median(times.slice(0,3))
 const tolerance=Math.max(.25,pace*.003,2*median(times.slice(0,3).map(t=>Math.abs(t-pace))))
 const start=times.findIndex((t,i)=>i>=3&&t>pace+tolerance&&times[i+1]>pace+tolerance)
 const wear=wheels.map(i=>{
  const losses=laps.map(l=>l.loss?.[i])
  return full(losses)?round(Math.max(0,avg(losses))):null
 })
 return {mean:round(mean),best:Math.min(...times),total:round(mean*times.length),
  sigma:round(Math.sqrt(avg(times.map(t=>(t-mean)**2)))),
  fade:round(avg(times.slice(-2))-avg(times.slice(0,2))),drop:start<0?null:laps[start].lap,
  fuel:round(laps[0].fuel),burn:round(avg(laps.map(l=>l.burn))),wear}
}

// Keep complete runs separate even if the invalid lap between them was filtered by the reader.
function split(s){
 const parts=[]
 let group=[]
 function finish(){
  let offset=0
  while(group.length-offset>=5){
   const left=group.length-offset
   // Leave at least five laps for a second, independent sample whenever possible.
   const n=left>10&&left<15?left-5:Math.min(left,10)
   const chunk=group.slice(offset,offset+n)
   const first=chunk[0]
   const stats={}
   for(let size=5;size<=n;size++)stats[size]=measure(chunk.slice(0,size))
   parts.push({session:s.id,first:first.lap,times:chunk.map(l=>l.time),stats,
    temperature:first.trackC??s.trackC??null,
    initial:first.startWear??null})
   offset+=n
  }
  group=[]
 }
 for(const row of s.laps.slice().sort((x,y)=>x.lap-y.lap)){
  if(!Number.isInteger(row.lap)||row.pit||row.partial||!Number.isFinite(row.time)||row.time<=0||
     !(Number.isFinite(row.fuel)&&row.fuel>0&&row.burn>0&&row.burn<=12)||row.loss?.some(x=>Number.isFinite(x)&&x<-.2)){
   finish();continue
  }
  const prev=group.at(-1)
  if(prev){
   const refuel=Math.abs(prev.fuel-prev.burn-row.fuel)>.85
   const fresh=row.startWear?.some((x,i)=>Number.isFinite(x)&&Number.isFinite(prev.startWear?.[i])&&
    Number.isFinite(prev.loss?.[i])&&x<prev.startWear[i]+prev.loss[i]-.5)
   if(row.lap!==prev.lap+1||refuel||fresh)finish()
  }
  group.push(row)
 }
 finish()
 return parts
}

// One candidate must describe an actual setup, including unmodelled garage settings.
const ignored=/\](?:Fuel|NumPitstops|Pitstop\w*|SteerLock)Setting$/
function sameHardware(a,b,controls){
 if(a.car!==b.car||!a.z||!b.z||!a.settings||!b.settings||a.z.length!==b.z.length)return false
 if(!a.z.every(Number.isFinite)||!b.z.every(Number.isFinite))return false
 const keys=new Set([...Object.keys(a.settings),...Object.keys(b.settings)])
 for(const key of keys){
  if(ignored.test(key)||a.settings[key]===b.settings[key])continue
  const i=controls.findIndex(([,k,,,,,ax])=>key.endsWith(']'+k+'Setting')&&
   (!ax||key==='['+ax+'LEFT]'+k+'Setting'||key==='['+ax+'RIGHT]'+k+'Setting'))
  if(i<0||!Number.isInteger(a.settings[key])||!Number.isInteger(b.settings[key]))return false
  if(Math.abs((b.settings[key]-a.settings[key])*controls[i][3]-(b.z[i]-a.z[i]))>.00001)return false
 }
 return true
}
function match(a,b){
 if(Math.abs(a.stats[5].fuel-b.stats[5].fuel)>5)return null
 if(a.temperature!=null&&b.temperature!=null&&Math.abs(a.temperature-b.temperature)>4)return null
 let quality=(a.temperature==null||b.temperature==null) ? .65 : 1
 for(const i of wheels){
  const x=a.initial?.[i],y=b.initial?.[i]
  if(x==null||y==null){quality=Math.min(quality,.55);continue}
  if(Math.abs(x-y)>4)return null
 }
 return quality
}
function compare(a,b){
 const quality=match(a,b)
 if(!quality)return null
 const n=Math.min(a.times.length,b.times.length)
 const x=a.stats[n],y=b.stats[n]
 const pace=y.mean-x.mean,scatter=y.sigma-x.sigma,fade=y.fade-x.fade
 const wear=full(x.wear)&&full(y.wear)?Math.max(...y.wear)-Math.max(...x.wear):null
 // All terms are expressed in seconds per lap. Pace dominates the bounded penalties.
 const penalty=.35*scatter+.20*fade+.08*(wear??0)
 return {n,pace,scatter,fade,wear,quality,score:pace+Math.max(-.25,Math.min(.25,penalty))}
}

function learn(sessions,sets,base,controls){
 const byId=new Map(sessions.filter(s=>s.z&&s.settings).map(s=>[s.id,s]))
 const keys=new Map()
 for(const outing of sets){
  const s=byId.get(outing.session)
  if(!s||!sameHardware(base,s,controls))continue
  const k=s.z.join()
  if(!keys.has(k))keys.set(k,[])
  keys.get(k).push(outing)
 }
 const ref=keys.get(base.z.join())||[]
 const direct=new Map()
 for(const [key,runs] of keys){
  if(key===base.z.join())continue
  const pairs=[]
  const paired=new Set()
  // Prefer the selected outing. Match by conditions, never by the result.
  for(const test of runs){
   if(paired.has(test.session))continue
   const candidates=ref.filter(r=>!paired.has(r.session)&&r.session!==test.session&&match(r,test))
   const merit=r=>(r.session===base.id?20:0)+match(r,test)*10-Math.abs(r.stats[5].fuel-test.stats[5].fuel)
   candidates.sort((r,t)=>merit(t)-merit(r))
   const source=candidates[0]
   if(!source)continue
   const diff=compare(source,test)
   paired.add(source.session);paired.add(test.session)
   pairs.push({...diff,baseline:source.session,trial:test.session,from:source.first,to:test.first})
  }
  if(!pairs.length)continue
  const confidence=pairs.reduce((sum,p)=>sum+p.quality*p.n/10,0)
  const weight=Math.min(.65,confidence/(confidence+1.5))
  const value=median(pairs.map(p=>p.score))
  direct.set(key,{value,weight,pairs})
 }
 const summary={series:sets.length,base:ref.length,matched:direct.size,
  pairs:[...direct.values()].reduce((sum,x)=>sum+x.pairs.length,0),tested:0}
 // Even with just one recorded setup we can estimate the driver's tolerance for risk.
 // Multiple windows from one file count as one outing for confidence.
 if(ref.length){
  const baselines=ref.map(r=>r.stats[r.times.length])
  const sigma=median(baselines.map(r=>r.sigma))
  const fade=median(baselines.map(r=>r.fade))
  const wear=median(baselines.filter(r=>full(r.wear)).map(r=>Math.max(...r.wear)))
  const count=new Set(ref.map(r=>r.session)).size
  // Risk preferences change only in the race reranker; the physical lap forecast stays separate.
  const cost=.08*Math.max(0,sigma-.2)+.04*Math.max(0,fade-.25)+.025*Math.max(0,(wear??0)-1)
  Object.assign(summary,{sigma:round(sigma),fade:round(fade),wear:round(wear),outings:count,
   caution:round(Math.min(.14,cost)*count/(count+1))})
 }
 function rank(z,prediction){
  const e=direct.get(z.join())
  if(!e)return null
  summary.tested++
  const correction=Math.max(-.2,Math.min(.2,(e.value-prediction)*e.weight))
  return {correction:round(correction),score:round(e.value),count:e.pairs.length,
   pace:round(median(e.pairs.map(p=>p.pace))),sigma:round(median(e.pairs.map(p=>p.scatter))),
   fade:round(median(e.pairs.map(p=>p.fade))),wear:round(median(e.pairs.map(p=>p.wear))),pair:e.pairs[0]}
 }
 return {summary,rank,targets:[...direct.keys()].map(k=>k.split(',').map(Number))}
}
module.exports={measure,split,learn,compare}

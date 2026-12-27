'use strict'
const {avg,median}=require('./telemetry.cjs'),{clip}=require('./learn.cjs'),model=require('./model.cjs')
const modes=['Race','Qualifying','Stable','Personal','Experimental']
function search({line,cal,a,pool,controls,learning,raceHistory,deep=false,notify=()=>{},budget}){
 const measured=pool.flatMap(x=>x.laps).filter(l=>l.burn>0&&l.time<pool[0].t*1.05)
 const burn=median(measured.map(l=>l.burn))||0
 if(!burn)throw Error('Недостаточно данных о расходе топлива')
 const losses=[0,1,2,3].map(i=>median(measured.map(l=>l.loss[i])))
 const perLap=median(losses)??0
 const liters=a.liters>=50?a.liters:90,qLiters=Math.max(10,Math.ceil(burn*3+1))
 const span=Math.max(1,Math.min(50,Math.floor((liters-1)/burn)-1))
 const driver=Object.fromEntries(['power','trail','corrections'].map(k=>[k,median(pool.map(x=>x.driver[k]))]))
 const start=f=>Math.max(1,f-burn)
 const specs=[{fuel:start(liters),wear:perLap},{fuel:start(qLiters),wear:perLap},
 ...[.5,1].map(f=>({fuel:Math.max(1,start(liters)-(span-1)*burn*f),wear:Math.min(95,perLap*(1+(span-1)*f))})),
 ...[1,2,3,4].map(mode=>({fuel:start(liters),wear:perLap,mode}))]
 const run=model.plan(line,cal.scale,cal,specs)
 let runs=0,count=0,random=3179
 const rand=()=>((random=(Math.imul(random,1664525)+1013904223)>>>0)/4294967296)
 function calc(z,j){runs++;return run(z,j)}
 const base=specs.map((_,j)=>calc(a.z,j))
 const knobs=controls.flatMap(([,key,lo,step,limit,,axle],i)=>{
 // Brake settings stay fixed. Secondary controls need isolated, repeated tests.
 if([16,19].includes(i)||i>=20&&learning.weights[i].length<2)return []
 if(axle&&(a.settings['['+axle+'LEFT]'+key+'Setting']==null||a.settings['['+axle+'LEFT]'+key+'Setting']!==a.settings['['+axle+'RIGHT]'+key+'Setting']))return []
 return [i]
 })
 const observed=new Map()
 const tested=new Set((raceHistory?.targets||[]).map(z=>z.join()))
 const seen=new Set(),top=new Map(modes.map(m=>[m,[]]))
 const initial={z:a.z,changes:[],scores:Object.fromEntries(modes.map(m=>[m,0])),delta:specs.map(()=>0),risk:0,exit:0,adjust:0}
 const add=r=>{
 for(let mode of modes){
 let score=r.scores[mode]
 if(!Number.isFinite(score))continue
 const list=top.get(mode)
 if(list.length<12||score<list.at(-1).scores[mode]){
 list.push(r);list.sort((x,y)=>x.scores[mode]-y.scores[mode]);list.length=Math.min(12,list.length)
 }
 }
 }
 add(initial)
 function evaluate(z,raceOnly=false){
 const key=z.join()
 if(seen.has(key))return
 seen.add(key)
 const gears=z.slice(7,12).map((v,j)=>model.ratio(j+2,v))
 if(!gears.every((v,j)=>v>0&&(!j||v<gears[j-1])))return
 const changes=knobs.filter(i=>Math.abs(z[i]-a.z[i])>1e-6)
 if(!changes.length||changes.length>7)return
 const steps=i=>(z[i]-a.z[i])/controls[i][3]
 const adjustment=clip(changes.reduce((s,i)=>s+learning.predict(i,steps(i)),0)+(learning.corrections?.get(key)||0),-.18,.18)
 const dist=changes.reduce((s,i)=>s+Math.abs(steps(i)),0)
 count++
 const r=calc(z,0),q=calc(z,1)
 if(!Number.isFinite(r.t+q.t)||r.minF<base[0].minF-150||r.minR<base[0].minR-150)return
 const d0=r.t-base[0].t+adjustment,d1=q.t-base[1].t+adjustment
 if(!tested.has(key)&&count>60&&d0>top.get('Race')[0].scores.Race+.14&&d1>top.get('Qualifying')[0].scores.Qualifying+.12)return
 const all=[r,q,...specs.slice(2).map((_,j)=>calc(z,j+2))]
 const delta=all.map((v,j)=>v.t-base[j].t+adjustment)
 if(!delta.every(Number.isFinite))return
 const race=(delta[0]+4*delta[2]+delta[3])/6
 const worst=Math.max(d0,...delta.slice(2)),spread=worst-Math.min(d0,...delta.slice(2))
 const unloading=Math.max(0,...all.map((v,j)=>Math.max(base[j].minF-v.minF,base[j].minR-v.minR)))
 const exit=r.ex-base[0].ex
 const risk=spread*.3+unloading*.001+Math.max(0,-exit)*1.5
 const scores={
 Race:race+.18*risk+.006*dist,
 Qualifying:d1+.003*dist,
 Stable:changes.length<=3&&unloading<65&&worst<0?worst+risk+.02*dist:Infinity,
 Personal:changes.length<=4&&z[7]===a.z[7]&&z[12]>=a.z[12]&&z[13]>=a.z[13]?
 race+risk*(.45+(driver.trail??.3)*.4)-exit*(.5+(driver.power??.5)+.08*(driver.corrections??2))+.012*dist:Infinity,
 Experimental:Math.min(d0,delta[2],...delta.slice(4))+.005*dist
 }
 const candidate={z,changes,scores,delta,risk,exit,adjust:adjustment}
 if(tested.has(key))observed.set(key,candidate)
 if(!raceOnly)add(candidate)
 }
 function move(z,i,n){
 const [,,lo,step,limit]=controls[i],index=Math.round((z[i]-lo)/step)+n
 if(index<0||index>limit||Math.abs(lo+step*index-a.z[i])>step*(deep?3.01:1.01))return false
 z[i]=+(lo+index*step).toFixed(5);return true
 }
 const target=budget||(deep?20000:350)
 let mark=Date.now(),wall=mark
 const wait=new Int32Array(new SharedArrayBuffer(4))
 function progress(){
 const now=Date.now()
 if(now-mark>350){notify({count,target,runs});mark=now}
 if(deep&&now-wall>=120){Atomics.wait(wait,0,0,120);wall=Date.now()}
 }
 for(let pass=0;pass<3;pass++){
 const seeds=new Set(modes.map(m=>top.get(m)[0]))
 for(const seed of seeds)for(const i of knobs)for(const dir of [-1,1]){
 const z=seed.z.slice()
 if(move(z,i,dir))evaluate(z)
 progress()
 }
 }
 for(let j=0;count<target&&j<target*30;j++){
 const list=top.get(modes[j%5])
 let z=(rand()<.25?a.z:list[Math.floor(rand()*list.length)].z).slice()
 const n=1+Math.floor(rand()*5)
 for(let m=0;m<n;m++)move(z,knobs[Math.floor(rand()*knobs.length)],rand()<.5?-1:1)
 evaluate(z);progress()
 }
 // Rerank after the standard search so the other profiles keep their original candidate pool.
 let raceChoice=top.get('Race')[0]
 if(tested.size||raceHistory?.summary.caution){
  const bestModel=raceChoice
  for(const z of raceHistory.targets){
   const allowed=z.every((v,i)=>{
    if(v===a.z[i])return true
    if(!knobs.includes(i))return false
    const copy=a.z.slice()
    return move(copy,i,Math.round((v-a.z[i])/controls[i][3]))&&Math.abs(copy[i]-v)<1e-6
   })
   if(!allowed)continue
   evaluate(z,true)
   progress()
  }
  let bestScoreAdjusted=Infinity
  for(const r of new Set([...top.get('Race'),...observed.values(),initial])){
   const forecast=r.changes.length?(r.delta[0]+4*r.delta[2]+r.delta[3])/6:0
   const evidence=raceHistory.rank(r.z,forecast)
   const riskCost=(raceHistory.summary.caution||0)*r.risk
   const score=r.scores.Race+(evidence?.correction||0)+riskCost
   if(evidence&&(!raceHistory.summary.example||r===bestModel))raceHistory.summary.example=evidence
   if(score<bestScoreAdjusted){
    bestScoreAdjusted=score
    raceChoice=r
    raceHistory.summary.applied=evidence
    raceHistory.summary.riskCost=riskCost
   }
  }
  raceHistory.summary.changed=raceChoice.z.join()!==bestModel.z.join()
 }
 const details=new Map()
 function compare(z,index){
  const key=index+':'+z.join()
  if(!details.has(key))details.set(key,run(z,index,true))
  return details.get(key)
 }
 function difference(before,after){
  const values={speed:after.max-before.max}
  for(const key of ['entry','corner','brake','exit']){
   const a=before.capacity[key],b=after.capacity[key]
   values[key]=a>0&&Number.isFinite(b)?100*(b/a-1):null
  }
  return values
 }
 const results={}
 const pilot=require('./pilot.cjs').propose(a,controls)
 const profiles=pilot?[...modes,'Pilot']:modes
 for(let mode of profiles){
 let r=mode==='Pilot'?{z:pilot.z,changes:[pilot.index],adjust:0,risk:0,exit:0}:mode==='Race'?raceChoice:top.get(mode)[0]
 if(mode==="Experimental")r=top.get(mode).find(x=>x.changes.length&&x.scores.Experimental<0&&!Object.values(results).some(y=>y.z.join()===x.z.join()))||r
 if(!r.changes.length)r=initial
 const spec=mode==='Qualifying'?1:0
 const standard=compare(a.z,spec),candidate=compare(r.z,spec)
 const impact=difference(standard,candidate)
 if(mode==='Pilot'){
  // Keep the other profiles and their learned adjustments independent of this A/B test.
  if(!Number.isFinite(candidate.t+candidate.minF+candidate.minR)||candidate.minF<standard.minF-150||candidate.minR<standard.minR-150)continue
  r.delta=specs.map((_,j)=>calc(r.z,j).t-base[j].t)
  if(!r.delta.every(Number.isFinite))continue
  r.exit=candidate.ex-standard.ex
 }
 const isolated=r.changes.map(i=>{
  const copy=a.z.slice()
  copy[i]=r.z[i]
  const trial=compare(copy,spec)
  return {index:i,up:r.z[i]>a.z[i],delta:trial.t-standard.t,...difference(standard,trial)}
 })
 results[mode]={...r,impact,isolated,liters:mode==='Pilot'?a.liters:mode==='Qualifying'?qLiters:liters,expected:mode==='Qualifying'?r.delta[1]:(r.delta[0]+4*r.delta[2]+r.delta[3])/6}
 }
 // Predict a single test lap at the actual baseline fuel load, separate from stint pace.
 const trial=model.plan(line,cal.scale,cal,[{fuel:a.fuel,wear:require('./learn.cjs').loss(a)}])
 function timedLap(z){
  const sim=trial(z,0,true)
  const length=Math.round(line.at(-1).d+line.at(-1).ds)
  let clock=0
  const stamps=sim.times.map(dt=>{const start=clock;clock+=dt;return start})
  const parts=require('./telemetry.cjs').splits(length,sim.t,line.length,i=>line[i].d,i=>stamps[i])
  return {t:sim.t,parts}
 }
 const reference=timedLap(a.z)
 for(const r of Object.values(results)){
  const next=timedLap(r.z)
  const parts=next.parts&&reference.parts?next.parts.map((t,i)=>t-reference.parts[i]):null
  r.forecast={delta:next.t-reference.t+r.adjust,parts}
  if(r===results.Pilot){r.expected=r.forecast.delta;r.isolated[0].delta=r.expected}
 }
 return {results,count,runs,driver,span,burn,losses,measured:measured.length,specs,deep}
}
module.exports={search,modes}

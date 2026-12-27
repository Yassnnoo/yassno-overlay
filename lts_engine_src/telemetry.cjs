'use strict'
const avg=a=>a.length?a.reduce((s,x)=>s+x,0)/a.length:null
const median=a=>{a=a.filter(Number.isFinite).sort((a,b)=>a-b);return a.length?(a[(a.length-1)>>1]+a[a.length>>1])/2:null}
const wheels=['FL','FR','RL','RR']
function extract({starts,hz,o,v,i,end,t,lap}){
 // An LD can start during the out-lap. Anchor the numbering at the LDX timed lap.
 const offset=Number.isInteger(lap)&&starts.includes(i)?lap-starts.indexOf(i):1
 const sample=(n,j)=>o[n]?v(n,j):null
 const wear=j=>wheels.map(w=>sample('Tyre Wear '+w,j))
 let laps=[]
 for(let k=0;k<starts.length-1;k++){
 const l=starts[k],r=starts[k+1],time=(r-l)/hz
 if(time<t-.5||time>t*1.08)continue
 const fuel=v('Fuel Level',l),burn=fuel-v('Fuel Level',r)
 const a=wear(l),b=wear(r)
 if(burn<=0||burn>12)continue
 const loss=a.map((x,j)=>x!=null&&b[j]!=null?b[j]-x:null)
 if(loss.some(x=>x!=null&&x<-.2))continue
 laps.push({time:l===i?t:time,burn,fuel,loss,lap:k+offset,startWear:a,trackC:sample('Track Temperature',l)})
 }
 const step=Math.max(1,Math.round(hz/10))
 let corrections=0,overlap=0,braking=0,turns=0,onPower=0,samples=0
 const corner=wheels.map(()=>({height:[],pressure:[],travel:[],rate:[]}))
 for(let j=i+step;j<end;j+=step){
 let speed=v('Ground Speed',j)
 if(speed<55)continue
 samples++
 const steer=Math.abs(sample('Steering Wheel Position',j)??0)
 const throttle=sample('Throttle Pos',j),brake=sample('Brake Pos',j)
 if(brake>10){braking++;if(steer>15)overlap++}
 if(steer>20){
 turns++;if(throttle>60)onPower++
 if(throttle!=null&&v('Throttle Pos',j-step)-throttle>25&&brake<5)corrections++
 }
 for(let [k,w] of wheels.entries()){
 let c=corner[k],h=sample('Ride Height '+w,j),p=sample('Tyre Pressure '+w,j),x=sample('Susp Pos '+w,j)
 if(h!=null)c.height.push(h)
 if(p!=null)c.pressure.push(p)
 if(x!=null){c.travel.push(x);c.rate.push((x-v('Susp Pos '+w,j-step))*hz/step)}
 }
 }
 const percentile=(a,q)=>a.length?a.sort((x,y)=>x-y)[Math.floor((a.length-1)*q)]:null
 return {laps,wear:wear(i),trackC:sample('Track Temperature',i),weather:sample('Ambient Temperature',i),
 driver:{corrections:turns?corrections:null,trail:braking&&turns?overlap/braking:null,power:turns?onPower/turns:null},
 wheels:corner.map(c=>({low:percentile(c.height,.02),pressure:median(c.pressure),travel:percentile(c.travel,.98),rate:percentile(c.rate.map(Math.abs),.9)}))}
}
module.exports={extract,avg,median}

// stats/tel is written by the overlay. Only the guarded worker decompresses laps.
const fs=require('node:fs'),path=require('node:path'),zlib=require('node:zlib')
const stats=process.env.YASSNO_STATS
function identify(meta){
 if(meta?.game!=='rf2')return
 const number=String(meta.car||'').match(/#\s*(\d{1,2})\b/)?.[1]
 if(!number)return
 const suffix='_RP94_'+number.padStart(2,'0')
 const {grid}=require('./physics.cjs')
 const text=(meta.cls+' '+meta.model+' '+meta.car).toUpperCase()
 return [...grid.keys()].find(id=>id.endsWith(suffix)&&text.includes(id.split('_')[0]))
}
function listSessions(entries,track,car){
 if(!stats||!fs.existsSync(path.join(stats,'tel')))return []
 const found=[]
 for(const dir of fs.readdirSync(path.join(stats,'tel'),{withFileTypes:true})){
  if(!dir.isDirectory()||dir.isSymbolicLink()||!/^rf2_\d{8}-\d{6}_/i.test(dir.name))continue
  try{
   const json=path.join(stats,dir.name+'.json')
   if(fs.statSync(json).size>4e6)continue
   const meta=JSON.parse(fs.readFileSync(json,'utf8')),key=identify(meta)
   if(!key||car&&car!==key)continue
   const id=Object.keys(entries).find(k=>entries[k].title.trim().toLowerCase()===meta.track?.trim().toLowerCase())
   if(!id||track&&track!==id)continue
   const folder=path.join(stats,'tel',dir.name)
   const laps=fs.readdirSync(folder).filter(n=>/^lap\d+\.json\.gz$/i.test(n))
   if(laps.length)found.push({id,car:key,folder,stem:dir.name,stamp:fs.statSync(folder).mtimeMs,laps,
    summary:Array.isArray(meta.laps)?meta.laps:[]})
  }catch{}
 }
 return found.sort((a,b)=>b.stamp-a.stamp)
}
// The same eight distance gates for recorded laps and the physics model.
function splits(length,time,count,distance,elapsed){
 if(!(length>0&&time>0&&count>1))return null
 const parts=[]
 let prevD=0,prevT=0,start=0
 for(let j=0;j<=count;j++){
  const d=j===count?length:distance(j),t=j===count?time:elapsed(j)
  if(!Number.isFinite(d+t)||t<prevT||d<prevD-5||d-prevD>100||t-prevT>.75)return null
  if(d<=prevD)continue
  const gate=length*(parts.length+1)/8
  if(d>=gate&&parts.length<7){
   const crossing=prevT+(gate-prevD)*(t-prevT)/(d-prevD)
   parts.push(crossing-start)
   start=crossing
  }
  prevD=d;prevT=t
 }
 if(parts.length!==7||start>=time)return null
 return [...parts,time-start]
}
module.exports.splits=splits
function readLap(filename,length){
 if(fs.statSync(filename).size>2000000)throw Error('Слишком большая запись круга')
 const lap=JSON.parse(zlib.gunzipSync(fs.readFileSync(filename),{maxOutputLength:8000000}).toString('utf8'))
 const c=lap.cols,n=c?.t?.length,t=lap.time
 if(lap.pit||lap.partial||!Number.isFinite(t)||t<20||t>600||!Number.isInteger(n)||n<100||n>25000)return null
 if(!['t','spd','d','fuel','brk','thr','str'].every(k=>Array.isArray(c[k])&&c[k].length===n&&c[k].every(Number.isFinite)))return null
 const last=n-1
 if(Math.abs(c.t[last]-c.t[0]-t)>Math.max(1,t*.02)||Math.abs(c.d[last]-length)>Math.max(70,.02*length)||Math.abs(c.d[0])>length*.03)return null
 const bins=Array.from({length:Math.ceil(length/10)+1},()=>[0,0])
 let max=0,braking=0,overlap=0,turns=0,onPower=0,corrections=0,limit=0
 for(let j=0;j<n;j++){
  const speed=c.spd[j],k=Math.round(c.d[j]/10)
  if(speed<0||speed>500||j&&c.d[j]<c.d[j-1]-100)return null
  if(bins[k]){bins[k][0]+=speed;bins[k][1]++}
  max=Math.max(max,speed)
  if(speed<55)continue
  const steer=Math.abs(c.str[j])
  if(c.brk[j]>.1){braking++;if(steer>.15)overlap++}
  if(steer>.2){
   turns++;if(c.thr[j]>.6)onPower++
   if(j>1&&c.thr[j-2]-c.thr[j]>.25&&c.brk[j]<.05)corrections++
  }
  if(j&&c.rpm?.[j]>14850&&c.thr[j]>.95)limit+=Math.max(0,c.t[j]-c.t[j-1])
 }
 const profile=bins.map(([sum,count])=>count?Math.round(sum/count*10)/10:null)
 if(profile.filter(Number.isFinite).length<bins.length*.5||!(max>50))return null
 const fuel=c.fuel[0],burn=fuel-c.fuel[last],loss=Array(4).fill(null)
 const sectors=splits(length,t,n,j=>c.d[j],j=>(c.t[j]-c.t[0])*t/(c.t[last]-c.t[0]))
 const inputs=[]
 let lastTime=-Infinity
 for(let j=0;j<n;j++){
  if(c.t[j]-lastTime<.099)continue
  lastTime=c.t[j]
  inputs.push({time:lastTime,d:c.d[j],kmh:c.spd[j],turn:Math.abs(c.str[j]),gas:c.thr[j],brake:c.brk[j]})
 }
 const evidence=require('./pilot.cjs').observe(inputs,length)
 return {t,lap:lap.lap,max,profile,sectors,evidence,fuel,burn,limit,loss,wear:loss,temps:[],estimated:false,trackC:null,weather:null,
  driver:{corrections:turns?corrections:null,trail:braking&&turns?overlap/braking:null,power:turns?onPower/turns:null},
  wheels:Array.from({length:4},()=>({low:null,pressure:null,travel:null,rate:null}))}
}
function basePath(id){
 if(!/^[a-f0-9]{16}$/.test(id))throw Error('Идентификатор записи изменился')
 return path.join(__dirname,'bases',id+'.svm')
}
function fullLaps(row,length){
 const laps=[]
 let best=null
 for(const lap of row.laps.sort()){
  try{
   const item=readLap(path.join(row.folder,lap),length)
   if(!item)continue
   if(!best||item.t<best.t)best=item
   laps.push({t:item.t,lap:item.lap,fuel:item.fuel,burn:item.burn,loss:item.loss})
  }catch{}
 }
 if(!laps.length)throw Error('Нет полного круга без пит-стопа или длина трассы не совпала')
 return {best,laps}
}
// Reuse compact summaries on refresh. Read the attached SVM separately every time.
// The launcher already stores tyre life and spent fraction in the session summary.
function tyreData(lap,record){
 if(!record||record.pit||!Number.isFinite(record.time)||Math.abs(record.time-lap.t)>.05)return {}
 const end=record.tyres,used=record.tyre_used
 if(!Array.isArray(end)||!Array.isArray(used)||end.length!==4||used.length!==4)return {}
 const loss=end.map((x,j)=>Number.isFinite(x)&&x>0&&x<=1&&Number.isFinite(used[j])&&used[j]>=0&&used[j]<=.2&&x+used[j]<=1.002?100*used[j]:null)
 const startWear=loss.map((x,j)=>x==null?null:Math.max(0,100*(1-end[j])-x))
 return {loss,startWear}
}
function outing(row,length,parse){
 const id=require('crypto').createHash('sha256').update(row.stem+row.car+row.id).digest('hex').slice(0,16)
 const file=row.stem+'.json',base=basePath(id)
 const versions=row.laps.map(name=>{
  const st=fs.statSync(path.join(row.folder,name))
  return [name,st.size,st.mtimeMs]
 })
 const key=JSON.stringify(['pilot3',length,versions])
 const dest=path.join(__dirname,'local-cache',id+'.json')
 let cache
 try{cache=JSON.parse(fs.readFileSync(dest,'utf8'))}catch{}
 if(cache?.key!==key||!cache.best||!Array.isArray(cache.laps)){
  cache={key,...fullLaps(row,length)}
  try{
   fs.mkdirSync(path.dirname(dest),{recursive:true})
   const tmp=dest+'.'+process.pid+'.tmp'
   fs.writeFileSync(tmp,JSON.stringify(cache))
   fs.renameSync(tmp,dest)
  }catch{} // A read-only folder still permits analysis.
 }
 const {best:a,laps}=cache
 const records=new Map((row.summary||[]).map(r=>[r.lap,r]))
 const measured=laps.filter(l=>l.burn>0&&l.burn<12&&l.t<a.t*1.08).map(l=>{
  const meta=records.get(l.lap)
  return {time:l.t,lap:l.lap,fuel:l.fuel,burn:l.burn,loss:l.loss,...tyreData(l,meta)}
 })
 const item={...a,id,stamp:row.stamp,file,car:row.car,laps:measured,source:'launcher',lapCount:laps.length,name:'Лаунчер · круг '+a.lap}
 Object.assign(item,tyreData(a,records.get(a.lap)))
 if(fs.existsSync(base)){
  const sv=parse(fs.readFileSync(base,'latin1'))
  if(sv.car!==row.car||!sv.z.every(Number.isFinite))throw Error('Базовый SVM не соответствует выезду')
  Object.assign(item,{settings:sv.sig,z:sv.z,liters:sv.liters,name:item.name+' · SVM'})
 }
 return item
}
module.exports.listSessions=listSessions
module.exports.outing=outing
module.exports.basePath=basePath

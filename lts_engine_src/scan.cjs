'use strict'
const fs=require('node:fs'),path=require('node:path')
const game=process.env.RF2_ROOT||path.join(process.env['ProgramFiles(x86)']||'C:/Program Files (x86)','Steam/steamapps/common/rFactor 2')
const log=path.join(game,'LOG')
function setup(file){
 return parse(fs.readFileSync(file,'latin1'))
}
const {grid}=require('./physics.cjs')
function vehicle(txt){
 const id=txt.match(/^\s*\/\/VEH\s*=\s*(?:.*[\\/])?([A-Z]+_RP94_\d{2})\.VEH\s*$/im)?.[1]?.toUpperCase()
 if(!grid.has(id))throw Error('Нужен сетап AOS RP 94')
 return id
}
function parse(txt){
 const car=vehicle(txt)
 let group='',keys={},sig={}
 for(let line of txt.split(/\r?\n/)){
 if(line.startsWith('[')) group=line.trim()
 let a=line.match(/^(?:\/\/)?(\w+Setting)=(-?\d+)/)
 if(a){keys[a[1]]=+a[2];sig[group+a[1]]=+a[2]}
 }
 const z=[150+10*sig['[FRONTLEFT]SpringSetting'],50+10*sig['[REARLEFT]SpringSetting'],keys.FrontAntiSwaySetting*10,keys.RearAntiSwaySetting*10,keys.DiffPowerSetting+2,keys.DiffCoastSetting+6,10+10*keys.DiffPreloadSetting,...[2,3,4,5,6].map(g=>keys['Gear'+g+'Setting']),keys.FWSetting,keys.RWSetting,40+sig['[REARLEFT]RideHeightSetting']]
 z.push(.58+keys.CGRearSetting*.001,.4+keys.RearBrakeSetting*.005,20+sig["[FRONTLEFT]RideHeightSetting"],keys.FinalDriveSetting,keys.BrakePressureSetting)
 for(const ax of ['FRONT','REAR'])for(const key of ['Camber','Pressure','Packer','SlowBump','FastBump','SlowRebound','FastRebound']){
 z.push(sig['['+ax+'LEFT]'+key+'Setting']??0)
 }
 return {car,z,sig,signature:JSON.stringify(Object.entries(sig).sort()),liters:keys.FuelSetting+1}
}
function session(stem,length=4235){
 const meta=fs.readFileSync(stem+'.ldx','utf8'),time=meta.match(/Id="Fastest Time" Value="(\d+):([\d.]+)"/),lap=+meta.match(/Id="Fastest Lap" Value="(\d+)"/)?.[1]
 if(!time||!lap||+time[1]<1)return null
 const t=+time[1]*60+ +time[2],sv=setup(stem+'.svm')
 let b=fs.readFileSync(stem+'.ld'),u=p=>b.readUInt32LE(p),s=p=>b.readInt16LE(p),o={},seen=new Set()
 for(let p=u(8);p;p=u(p+4)){
 if(seen.has(p)||seen.size>2048)throw Error('Повреждён заголовок')
 seen.add(p)
 const n=b.toString('latin1',p+32,p+64).split('\0')[0]
 o[n]=[u(p+8),u(p+12),...[18,20,22,24,26,28,30].map(k=>s(p+k))]
 }
 const estimated=!o['Lap Distance']
 if(estimated&&!o['Lap Number'])throw Error('Нет границ круга')
 const [,count,,,hz]=o['Lap Distance']||o['Lap Number']
 if(count>5e6||hz<=0)throw Error('Неверная частота записи')
 function v(n,j){
 let [p,l,k,w,h,a,m,d,e]=o[n],pos=p+w*Math.min(l-1,Math.floor(j*h/hz))
 if(k===7)return b.readFloatLE(pos)
 return b.readIntLE(pos,w)*10**(-e)*m/d+a
 }
 let starts=[],prev=-1
 for(let j=0;j<count;j++){
 let x=v(estimated?'Lap Number':'Lap Distance',j)
 if(estimated?(j>0&&x>prev):(x<100&&prev>length*.86))starts.push(j)
 prev=x
 }
 let i=starts[lap-1],end=starts[lap]
 if(i==null||end==null||Math.abs((end-i)/hz-t)>(estimated?.045:.45)){
 let candidates=starts.filter((j,k)=>Math.abs((starts[k+1]-j)/hz-t)<(estimated?.045:.25))
 if(candidates.length!==1)throw Error('Нет однозначной границы круга')
 i=candidates[0];end=starts[starts.indexOf(i)+1]
 }
 let meters=0,dist=0
 if(estimated){
 for(let j=i;j<end;j++)meters+=v('Ground Speed',j)/(3.6*hz)
 if(Math.abs(meters-length)>length*.035)throw Error('Путь по скорости не совпадает с AIW')
 }
 const tires=['FL','FR','RL','RR'].map(k=>({k,n:0,total:[0,0,0]}))
 const measured=tires.every(({k})=>['Inner','Centre','Outer'].every(side=>o['Tyre Temp '+k+' '+side])&&o['Susp Force '+k])
 let bins=Array.from({length:Math.ceil(length/10)+1},()=>[0,0]),max=0,limit=0
 for(let j=i;j<end;j++){
 let speed=v('Ground Speed',j),x=Math.round((estimated?dist*length/meters:v('Lap Distance',j))/10)
 if(measured&&speed>110&&j%Math.max(1,Math.floor(hz/10))===0){
 for(let [i,tire] of tires.entries()){
 let load=v('Susp Force '+tire.k,j)
 if(load<500||load<1.6*v('Susp Force '+tires[i^1].k,j))continue
 tire.n++
 for(let [m,side] of ['Inner','Centre','Outer'].entries())tire.total[m]+=v('Tyre Temp '+tire.k+' '+side,j)
 }
 }
 dist+=speed/(3.6*hz)
 if(bins[x]){bins[x][0]+=speed;bins[x][1]++}
 max=Math.max(max,speed)
 if(o['Engine RPM']&&o['Throttle Pos']&&v('Engine RPM',j)>14850&&v('Throttle Pos',j)>95)limit++
 }
 if(Math.abs(Math.max(...bins.map((v,i)=>v[1]?i*10:0))-length)>50)throw Error('Длина круга не совпадает с AIW')
 let profile=bins.map(([sum,n])=>n?Math.round(sum/n*10)/10:null)
 return {...require('./telemetry.cjs').extract({starts,hz,o,v,i,end,t}),car:sv.car,liters:sv.liters,temps:tires.filter(t=>t.n>=10).map(t=>[t.k,...t.total.map(v=>Math.round(v/t.n))]),estimated,settings:sv.sig,t,lap,fuel:+v('Fuel Level',i).toFixed(2),max:+max.toFixed(2),limit:limit/hz,profile,signature:sv.signature,z:sv.z}
}

const locations=require('./locations.cjs')
function catalog(){
 const entries={}
 for(let [key,meta] of Object.entries(locations.list())){
 try{
 let item=locations.importOne(key,meta)
 if(item.title)entries[key]={...item,name:item.title.split(', ').pop()}
 }catch(e){if(process.env.LTS_DEBUG)console.error(key,e.message)}
 }
 return entries
}
function scan(choice='auto'){
 const [trackChoice,wanted]=choice.split('~')
 if(wanted&&!grid.has(wanted))throw Error('Нет такой машины AOS RP 94')
 const logs=(fs.existsSync(log)?fs.readdirSync(log,{withFileTypes:true}):[]).filter(e=>e.isFile()&&/\.ld$/i.test(e.name)).map(e=>({file:e.name,mtime:fs.statSync(path.join(log,e.name)).mtimeMs})).sort((a,b)=>b.mtime-a.mtime)
 const entries=catalog(),options=Object.entries(entries).map(([id,t])=>[id,t.name])
 const byCar=new Map()
 let id=trackChoice==='auto'?null:Object.keys(entries).find(k=>k===trackChoice||entries[k].name===trackChoice)
 for(const row of logs){
  const key=id||Object.keys(entries).find(k=>row.file.includes(' - '+entries[k].title+' - '))
  if(!key||!row.file.includes(' - '+entries[key].title+' - '))continue
  const stem=path.join(log,row.file.slice(0,-3))
  if(!fs.existsSync(stem+'.ldx'))continue
  let car
  try{car=vehicle(fs.readFileSync(stem+'.svm','latin1'))}catch{continue}
  if(!id){
   if(trackChoice!=='auto'||(wanted&&wanted!==car))continue
   id=key
  }
  if(!byCar.has(car))byCar.set(car,[])
  const group=byCar.get(car)
  if(group.length<32)group.push(row)
 }
 const cars=[...byCar.keys()].map(k=>[k,grid.get(k).name])
 const car=wanted||cars[0]?.[0],carName=grid.get(car)?.name
 if(!id)return {track:'Нет трассы AOS',options,cars,line:[],length:0,sessions:[],setups:[],errors:['Нет подходящей записи AOS RP 94 с LD, LDX и SVM']}
 // Keep the original Ferrari history at the pre-multi-car location.
 const scope=car==='FERRARI_RP94_27'?id:id+'_'+car
 const {file:aiw,name:track,folder}=entries[id]
 const garages=[folder].map(n=>path.join(game,'UserData/player/Settings',n))
 const line=require('./track.cjs')(aiw)
 const length=Math.round(line.at(-1).d+line.at(-1).ds)
 let setups=[],sessions=[],errors=[]
 for(let garage of garages)if(fs.existsSync(garage))for(let n of fs.readdirSync(garage).filter(n=>/\.svm$/i.test(n))){
 try{let {signature,z,liters,car:owner}=setup(path.join(garage,n));if(owner!==car)continue;setups.push({name:n.slice(0,-4),signature,z,liters})}catch{}
 }
 for(let {file} of byCar.get(car)||[]){
 let stem=path.join(log,file.slice(0,-3))
 try{
 let st=fs.statSync(stem+'.ld')
 if(st.size>300e6||Date.now()-st.mtimeMs<3000){errors.push(file+' — запись или слишком большой файл');continue}
 let key=[length,...['.ld','.ldx','.svm'].flatMap(ext=>{const stat=fs.statSync(stem+ext);return [stat.size,stat.mtimeMs]})].join('-')
 const dir=path.join(__dirname,'history',scope)
 const dest=path.join(dir,require('crypto').createHash('sha256').update(file).digest('hex')+'.json')
 let cached
 try{cached=JSON.parse(fs.readFileSync(dest,'utf8'))}catch{}
 let a=cached?.key===key&&cached.record.car===car&&cached.record.driver?cached.record:session(stem,length)
 if(a&&a!==cached?.record&&a.car===car){
 fs.mkdirSync(dir,{recursive:true})
 fs.writeFileSync(dest+'.tmp',JSON.stringify({key,record:a,file}))
 fs.renameSync(dest+'.tmp',dest)
 }
 if(!a||a.car!==car||!a.z.every(Number.isFinite))continue
 let {signature,...rest}=a
 sessions.push({...rest,stamp:st.mtimeMs,id:require('crypto').createHash('sha256').update(file+signature).digest('hex').slice(0,16),file,name:setups.find(s=>s.signature===signature)?.name||'SVM из LOG'})
 }catch(e){errors.push(file+' — '+(e.code||e.message))}
 }
 if(!sessions.length)errors.unshift('Нет подходящих полных кругов '+(carName||'AOS RP 94')+' на этой трассе')
 return {track,id,options,car,carName,cars,scope,line,length,sessions,errors,setups:setups.map(({signature,...s})=>s)}
}
module.exports={parse,catalog,setup,scan,session,log,game}

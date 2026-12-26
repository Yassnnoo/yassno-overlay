'use strict'
// Lightweight pit summary and paused preview. No binary telemetry, archive extraction or simulation.
const fs=require('node:fs/promises'),path=require('node:path')
const {log,parse,metadata,logFiles,recordingIssue}=require('./scan.cjs')
const {grid}=require('./physics.cjs')
const locations=require('./locations.cjs')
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
 const list=logFiles()
 const file=list.filter(n=>/\.ldx$/i.test(n)).sort((a,b)=>path.basename(a).localeCompare(path.basename(b))).pop()
 if(!file)throw Error(recordingIssue(list))
 const stem=path.join(log,file.slice(0,-4))
 const meta=await small(stem+'.ldx'),txt=await small(stem+'.svm')
 const s=parse(txt)
 const {time,lap}=metadata(meta)
 return {file,time,lap,carName:grid.get(s.car).name,liters:s.liters,front:8.5+.5*s.z[12],rear:30+4*s.z[13],power:s.z[4],coast:s.z[5],notes:txt.match(/^Notes="(.*)"/m)?.[1]||'',date:Date.now()}
}
module.exports=async()=>{
 if(saved&&Date.now()-saved.date<5000)return saved
 if(!pending)pending=summary().then(r=>saved=r).finally(()=>{pending=null})
 return pending
}

// On the grid only inspect small sidecars. Do not open LD or unpack tracks.
const titles={Belgium:'Belgium, Spa-Francorchamps',Brazil:'Brazil, Interlagos',Canada:'Canada, Montreal',
 France:'France, Magny-Cours',Germany:'Germany, Hockenheim',Hungary:'Hungary, Budapest',Imola:'Italy, Imola',
 Italy:'Italy, Monza',Japan:'Japan, Suzuka',Jerez:'Europe, Jerez',Monaco:'Monaco, Monte-Carlo',
 Silverstone:'Great Britain, Silverstone',Spain:'Spain, Barcelona'}
module.exports.preview=async choice=>{
 const [track,wanted]=choice.replace(/^(TEL|DAM)_/,'').split('~')
 const known=Object.keys(locations.list()).map(id=>[id,titles[id.slice(4)]||id.slice(4)])
 const options=known.map(([id,title])=>[id,title.split(', ').pop()])
 const recorded=choice.startsWith('DAM_')?[]:require('./telemetry.cjs').listSessions(Object.fromEntries(known.map(([id,title])=>[id,{title}])),track==='auto'?null:track,null)
 const recent=recorded.find(a=>!wanted||a.car===wanted)
 let names=[]
 if(!choice.startsWith('TEL_')){
  try{names=logFiles()}catch(e){if(!recent)throw e}
 }
 const files=new Set(names.map(n=>n.toLowerCase()))
 const rows=names.filter(n=>/\.ldx?$/i.test(n)).sort((a,b)=>path.basename(b).localeCompare(path.basename(a)))
 const entries=new Set(rows.map(n=>n.replace(/\.ldx?$/i,'')))
 const cars=new Map()
 let selected=track==='auto'?null:track,latest,issue=''
 let checked=0
 for(const stem of entries){
  const pair=known.find(([id,title])=>(!selected||selected===id)&&stem.includes(' - '+title+' - '))
  if(!pair)continue
  if(++checked>128)break
  if(!files.has(stem.toLowerCase()+'.svm')){
   issue||='Нет SVM рядом с записью. В DAMPlugin.ini проверь Save Setup File = 1 и Append laptime to setup = 0.'
   continue
  }
  try{
   const car=parse(await small(path.join(log,stem+'.svm'))).car
   const carName=grid.get(car).name
   if(!selected&&wanted&&wanted!==car)continue
   selected=pair[0]
   cars.set(car,carName)
   if(latest||wanted&&car!==wanted)continue
   const {time}=metadata(await small(path.join(log,stem+'.ldx')))
   if(!files.has(stem.toLowerCase()+'.ld'))throw Error('Ещё нет LD с телеметрией. Дождись сохранения выезда.')
   const binary=await fs.stat(path.join(log,stem+'.ld'))
   if(!binary.size||Date.now()-binary.mtimeMs<3000)throw Error('Продолжается запись LD. Дождись сохранения выезда.')
   latest={id:selected,track:pair[1].split(', ').pop(),car,carName,time}
  }catch(e){issue||=e.code==='ENOENT'?'Ожидаю LDX с временем круга':e.message}
 }
 if(recent&&(!latest||choice.startsWith('TEL_'))){
  const group=recorded.filter(r=>r.id===recent.id)
  return {options,cars:[...new Map(group.map(x=>[x.car,grid.get(x.car).name]))],note:'Запись лаунчера · '+known.find(r=>r[0]===recent.id)[1]+' · '+grid.get(recent.car).name+' · '+recent.laps.length+' записей. Анализ после остановки игры и оверлея.'}
 }
 if(choice.startsWith('TEL_'))return {options,cars:[],note:'Включи «Запись лаунчера», запусти оверлей и проедь полный круг.'}
 const note=latest?(issue?'Последний выезд: '+issue+'  Из прошлых записей · ':'Последний сохранённый выезд · ')+latest.track+' · '+latest.carName+' · лучший круг '+latest.time:
  issue||(!options.length?'Нет установленных трасс AOS в Installed/Locations':recordingIssue(names))
 return {options,cars:[...cars],note,latest}
}

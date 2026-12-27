'use strict'
const fs=require('node:fs'),path=require('node:path')
const game=process.env.RF2_ROOT||path.join(process.env['ProgramFiles(x86)']||'C:/Program Files (x86)','Steam/steamapps/common/rFactor 2')
const ini=path.join(game,'UserData','player','DAMPlugin.ini')
let dam=''
try{dam=fs.readFileSync(ini,'utf8')}catch{}
const setting=name=>dam.match(new RegExp('^\\s*'+name+'\\s*=\\s*(?:"([^"]*)"|(\\d+))','im'))?.slice(1).find(x=>x!=null)
const folder=(setting('Log dir')||'LOG').replace(/^<DATA_PATH>/i,()=>game).replace(/^<USER_PATH>/i,()=>path.join(game,'UserData','player'))
const log=path.resolve(game,folder)
const depth=Number(setting('Use class subfolder')==='1')+Number(setting('Use track subfolder')==='1')
function logFiles(){
 const files=[]
 function visit(dir,left){
  for(const entry of fs.readdirSync(dir,{withFileTypes:true})){
   const file=path.join(dir,entry.name)
   if(entry.isFile()&&/\.(ldx?|svm)$/i.test(entry.name))files.push(path.relative(log,file))
   else if(left&&entry.isDirectory()&&!entry.isSymbolicLink())visit(file,left-1)
  }
 }
 if(fs.existsSync(log))visit(log,depth)
 return files
}
function metadata(txt){
 const get=name=>txt.match(new RegExp('Id="'+name+'"\\s+Value="([^"]*)"','i'))?.[1]
 const time=get('Fastest Time'),lap=Number(get('Fastest Lap')),parts=time?.match(/^(\d+):(\d+(?:\.\d+)?)$/)
 const t=parts&&Number(parts[1])*60+Number(parts[2])
 if(!(lap>0&&t>0&&Number(parts[2])<60))throw Error('В LDX нет времени полного круга. Заверши быстрый круг и вернись в боксы.')
 return {time,lap,t}
}
function recordingIssue(files){
 if(!fs.existsSync(log)||!files.length){
  if(!dam&&!fs.existsSync(path.join(game,'Bin64','Plugins','DAMPlugin.dll')))return 'Включи «Запись лаунчера» и проедь полный круг с оверлеем. Для автозаписи сетапа нажми «Установить DAMPlugin». '
  if(setting('Active on startup')==='2')return 'Автозапись DAMPlugin выключена. Включи запись перед выездом.'
  return 'Пока нет записей DAMPlugin. Вернись в боксы и дождись сохранения LOG.'
 }
 if(!files.some(n=>/\.svm$/i.test(n)))return 'Нет сетапов SVM. В DAMPlugin.ini включи Save Setup File = 1 и запиши новый выезд.'
 if(!files.some(n=>/\.ldx$/i.test(n)))return 'В LOG нет LDX с временем круга. Дождись сохранения выезда.'
 if(!files.some(n=>/\.ld$/i.test(n)))return 'В LOG нет LD с телеметрией. Проверь запись DAMPlugin.'
 return 'Нет комплекта LD, LDX и SVM для AOS RP 94. Проверь трассу и машину.'
}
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
 const {t,lap}=metadata(fs.readFileSync(stem+'.ldx','utf8')),sv=setup(stem+'.svm')
 let b=fs.readFileSync(stem+'.ld'),u=p=>b.readUInt32LE(p),s=p=>b.readInt16LE(p),o={},seen=new Set()
 for(let p=u(8);p;p=u(p+4)){
 if(seen.has(p)||seen.size>2048)throw Error('Повреждён заголовок')
 seen.add(p)
 const n=b.toString('latin1',p+32,p+64).split('\0')[0]
 o[n]=[u(p+8),u(p+12),...[18,20,22,24,26,28,30].map(k=>s(p+k))]
 }
 const estimated=!o['Lap Distance']
 if(estimated&&!o['Lap Number'])throw Error('В LD нет каналов Lap Distance и Lap Number. Проверь настройки DAMPlugin.')
 const [,count,,,hz]=o['Lap Distance']||o['Lap Number']
 if(count>5e6||hz<=0)throw Error('Неверная частота записи')
 function v(n,j){
 let [p,l,k,w,h,a,m,d,e]=o[n],pos=p+w*Math.min(l-1,Math.floor(j*h/hz))
 if(k===7)return b.readFloatLE(pos)
 return b.readIntLE(pos,w)*10**(-e)*m/d+a
 }
 for(const channel of ['Ground Speed','Fuel Level'])if(!o[channel])throw Error('В LD нет канала '+channel)
 let starts=[],prev=-1
 for(let j=0;j<count;j++){
 let x=v(estimated?'Lap Number':'Lap Distance',j)
 if(estimated?(j>0&&x>prev):(x<100&&prev>length*.86))starts.push(j)
 prev=x
 }
 // Accept a file boundary only near the timing line with a matching lap time.
 if(!estimated&&starts.length<2){
  const first=v('Lap Distance',0),last=v('Lap Distance',count-1)
  if(first>=0&&first<30&&Math.abs((starts[0]??count)/hz-t)<=.25)starts.unshift(0)
  if(starts.length===1&&Math.abs(last-length)<30&&Math.abs((count-starts[0])/hz-t)<=.25)starts.push(count)
 }
 let i=starts[lap-1],end=starts[lap]
 if(i==null||end==null||Math.abs((end-i)/hz-t)>(estimated?.045:.45)){
 let candidates=starts.filter((j,k)=>Math.abs((starts[k+1]-j)/hz-t)<(estimated?.045:.25))
 if(candidates.length!==1)throw Error('Не найдены обе границы быстрого круга. Запиши круг от линии до линии и ещё несколько секунд после финиша.')
 i=candidates[0];end=starts[starts.indexOf(i)+1]
 }
 let meters=0,dist=0
 if(estimated){
 for(let j=i;j<end;j++)meters+=v('Ground Speed',j)/(3.6*hz)
 if(Math.abs(meters-length)>length*.035)throw Error('Путь по скорости не совпадает с AIW')
 }
 const tires=['FL','FR','RL','RR'].map(k=>({k,n:0,total:[0,0,0]}))
 const measured=tires.every(({k})=>['Inner','Centre','Outer'].every(side=>o['Tyre Temp '+k+' '+side])&&o['Susp Force '+k])
 const distances=[],inputs=[]
 let bins=Array.from({length:Math.ceil(length/10)+1},()=>[0,0]),max=0,limit=0
 for(let j=i;j<end;j++){
 let speed=v('Ground Speed',j),d=estimated?dist*length/meters:v('Lap Distance',j),x=Math.round(d/10)
 distances.push(d)
 if((j-i)%Math.max(1,Math.round(hz/10))===0){
  const read=k=>o[k]?v(k,j):NaN
  const turn=o['Steering']?Math.abs(read('Steering'))/100:Math.abs(read('Steering Wheel Position'))/225
  inputs.push({d,time:(j-i)/hz,kmh:speed,turn,gas:read('Throttle Pos')/100,brake:read('Brake Pos')/100,
   spin:['FL','FR','RL','RR'].map(w=>read('Wheel Rot Speed '+w))})
 }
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
 const evidence=require('./pilot.cjs').observe(inputs,length)
 const sectors=require('./telemetry.cjs').splits(length,t,end-i,k=>distances[k],k=>k*t/(end-i))
 let profile=bins.map(([sum,n])=>n?Math.round(sum/n*10)/10:null)
 return {...require('./telemetry.cjs').extract({starts,hz,o,v,i,end,t,lap}),car:sv.car,liters:sv.liters,temps:tires.filter(t=>t.n>=10).map(t=>[t.k,...t.total.map(v=>Math.round(v/t.n))]),estimated,sectors,evidence,settings:sv.sig,t,lap,fuel:+v('Fuel Level',i).toFixed(2),max:+max.toFixed(2),limit:limit/hz,profile,signature:sv.signature,z:sv.z}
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
 const sourceMode=choice.match(/^(TEL|DAM)_/)?.[1]
 const [trackChoice,wanted]=choice.replace(/^(TEL|DAM)_/,'').split('~')
 if(wanted&&!grid.has(wanted))throw Error('Нет такой машины AOS RP 94')
 let files=[]
 if(sourceMode!=='TEL'){
  try{files=logFiles()}catch(e){if(sourceMode==='DAM')throw e}
 }

 const logs=files.filter(n=>/\.ld$/i.test(n)).flatMap(file=>{
  try{return [{file,mtime:fs.statSync(path.join(log,file)).mtimeMs}]}catch{return []}
 }).sort((a,b)=>b.mtime-a.mtime)

 const entries=catalog(),options=Object.entries(entries).map(([id,t])=>[id,t.name])
 const byCar=new Map(),issues=[]
 if(!Object.keys(entries).length)throw Error('Не найдены трассы AOS. Проверь Installed/Locations и Bin64/ModMgr.exe.')

 let id=trackChoice==='auto'?null:Object.keys(entries).find(k=>k===trackChoice||entries[k].name===trackChoice)
 const own=require('./telemetry.cjs')
 const records=sourceMode==='DAM'?[]:own.listSessions(entries,id,null)
 const recorded=new Map()
 for(const entry of records){
  if(!recorded.has(entry.id))recorded.set(entry.id,new Map())
  const map=recorded.get(entry.id)
  if(!map.has(entry.car))map.set(entry.car,[])
  const list=map.get(entry.car)
  list.push(entry)
 }
 let newest=0
 for(const row of logs){
  const key=id||Object.keys(entries).find(k=>row.file.includes(' - '+entries[k].title+' - '))
  if(!key||!row.file.includes(' - '+entries[key].title+' - '))continue
  const stem=path.join(log,row.file.slice(0,-3))
  if(!fs.existsSync(stem+'.ldx')){issues.push('Ожидаю LDX с временем круга');continue}
  if(!fs.existsSync(stem+'.svm')){issues.push('Нет парного SVM. Проверь Save Setup File = 1 и Append laptime to setup = 0 в DAMPlugin.ini');continue}
  let car
  try{car=vehicle(fs.readFileSync(stem+'.svm','latin1'))}catch(e){issues.push(e.message);continue}
  if(!id){
   if(trackChoice!=='auto'||(wanted&&wanted!==car))continue
   id=key
  }
  newest ||= row.mtime
  if(!byCar.has(car))byCar.set(car,[])
  const group=byCar.get(car)
  group.push(row)
 }
 const lastLocal=records.find(r=>!wanted||wanted===r.car)
 if(lastLocal&&trackChoice==='auto'&&lastLocal.stamp>newest){
  const next=lastLocal.id
  if(next!==id)byCar.clear()
  id=next
 }
 const ownCars=recorded.get(id)||new Map()
 for(const code of ownCars.keys())if(!byCar.has(code))byCar.set(code,[])
 const recent=code=>Math.max(ownCars.get(code)?.[0]?.stamp||0,byCar.get(code)?.[0]?.mtime||0)
 const cars=[...byCar.keys()].sort((a,b)=>recent(b)-recent(a)).map(k=>[k,grid.get(k).name])
 const car=wanted||cars[0]?.[0],carName=grid.get(car)?.name
 if(!id&&sourceMode==='TEL')issues.push('Нет записей лаунчера AOS RP 94. Включи запись, запусти оверлей и заверши полный круг.')
 if(!id)return {track:'Нет трассы AOS',options,cars,line:[],length:0,sessions:[],setups:[],errors:[issues[0]||recordingIssue(files)]}
 // Keep the original Ferrari history at the pre-multi-car location.
 let scope=car==='FERRARI_RP94_27'?id:id+'_'+car
 const {file:aiw,name:track,folder}=entries[id]
 const garages=[folder].map(n=>path.join(game,'UserData/player/Settings',n))
 const line=require('./track.cjs')(aiw)
 const length=Math.round(line.at(-1).d+line.at(-1).ds)
 let setups=[],sessions=[],errors=[]
 if(!byCar.size&&!ownCars.size)errors.push(issues[0]||recordingIssue(files))
 for(let garage of garages)if(fs.existsSync(garage))for(let n of fs.readdirSync(garage).filter(n=>/\.svm$/i.test(n))){
 try{let {signature,z,liters,car:owner}=setup(path.join(garage,n));if(owner!==car)continue;setups.push({name:n.slice(0,-4),signature,z,liters})}catch{}
 }
 for(let {file} of byCar.get(car)||[]){
 let stem=path.join(log,file.slice(0,-3))
 try{
 let st=fs.statSync(stem+'.ld')
 if(st.size>300e6||Date.now()-st.mtimeMs<3000){errors.push(file+' — запись или слишком большой файл');continue}
 let key=['stints2',length,...['.ld','.ldx','.svm'].flatMap(ext=>{const stat=fs.statSync(stem+ext);return [stat.size,stat.mtimeMs]})].join('-')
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
 if(!a||a.car!==car||!a.z.every(Number.isFinite)){errors.push(file+' — неполные настройки в SVM');continue}
 let {signature,...rest}=a
 sessions.push({...rest,source:'dam',stamp:st.mtimeMs,id:require('crypto').createHash('sha256').update(file+signature).digest('hex').slice(0,16),file,name:setups.find(s=>s.signature===signature)?.name||'SVM из LOG'})
 }catch(e){errors.push(file+' — '+(e.code||e.message))}
 }
 const complete=sessions.length
 const local=ownCars.get(car)||[]
 const duplicates=new Set()
 for(const entry of local){
  try{
   const lap=own.outing(entry,length,parse)
   const pair=sessions.find(x=>x.source!=='launcher'&&!duplicates.has(x.id)&&Math.abs(x.stamp-lap.stamp)<=180000&&
    (Math.abs(x.t-lap.t)<.025||lap.laps.some(r=>Math.abs(r.time-x.t)<.025)))
   if(pair){duplicates.add(pair.id);pair.paired=true;continue}
   sessions.push(lap)
  }catch(e){errors.push(entry.stem+' — '+e.message)}
 }
 sessions.sort((x,y)=>y.stamp-x.stamp||x.file.localeCompare(y.file))
 const source=!complete&&local.length?'launcher':sessions.length===complete?'dam':'mixed'
 const inventory={dam:byCar.get(car)?.length||0,launcher:local.length,paired:duplicates.size}
 if(source==='launcher'&&sessions.length)scope+='_launcher'
 if(!sessions.length&&!errors.length)errors.push('Нет подходящих полных кругов '+(carName||'AOS RP 94')+' на этой трассе')
 return {source,inventory,track,id,options,car,carName,cars,scope,line,length,sessions,errors,setups:setups.map(({signature,...s})=>s)}
}
module.exports={parse,catalog,setup,scan,session,log,game,logFiles,metadata,recordingIssue}

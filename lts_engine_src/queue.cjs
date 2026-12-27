'use strict'
const fs=require('fs'),cp=require('child_process'),path=require('path')
const {log}=require('./scan.cjs')
const cache=new Map(),file=k=>path.join(__dirname,'result-'+k+'.json')
let active=null,wait=null,dirty=true,status='',lastBlocked=0
let preview=null
const pauses={
 2:'Не удалось получить список процессов. Нажми «Обновить» для повторной проверки.',
 7:'Оверлей активен. Останови его после выезда — расчёт продолжится автоматически.',
 8:'rFactor 2 запущен. Для расчёта закрой игру и останови оверлей.',
 9:'Запущен другой симулятор. Для расчёта закрой его и останови оверлей.'
}
const opts={windowsHide:true,cwd:__dirname,stdio:['ignore','pipe','pipe']}
function request(k,manual=false,id,mode='normal',limit=0){
 if(!/^(?:TEL_|DAM_)?(auto|Jerez|Suzuka|AOS_[A-Za-z0-9_]+)(~[A-Z]+_RP94_\d{2})?$/.test(k))throw Error('track')
 if(mode==='stop'&&active){active.stop();lastBlocked=Date.now();dirty=false}
 if(mode==='saved'){
 const nightKey=cache.get(k)?.scope
 if(!nightKey)return {status:'Сначала выбери машину и трассу',pending:false}
 const dest=file('night-'+nightKey)
 if(fs.existsSync(dest)){
  const data=JSON.parse(fs.readFileSync(dest,'utf8'))
  if(data.stintVersion===2&&data.report?.feedback?.tests&&data.usage&&data.id===cache.get(k).id&&(data.car||'FERRARI_RP94_27')===cache.get(k).car)
   return {data,status:'Сохранённый ночной расчёт',pending:false}
 }
 return {status:'Нет сохранённого ночного расчёта',pending:false}
 }

 if(!cache.has(k)){
 try{const d=JSON.parse(fs.readFileSync(file(k),'utf8'));cache.set(k,d.stintVersion===2&&d.usage&&d.sessions?.[0]?.evidence&&d.car&&(d.report?.feedback?.tests||(!d.report&&d.summary))?d:null)}catch{cache.set(k,null)}
 }
 if(!active&&mode!=="stop"&&(manual||dirty||!cache.get(k)?.report&&!cache.get(k)?.summary)&&(manual||Date.now()-lastBlocked>30000))start(k,id,mode==="night",limit)
 return {status,preview:preview?.key===k?preview.data:undefined,pending:!!active||!!preview?.reading,deep:active?.deep,progress:active?.progress,data:cache.get(k)}
}
function start(k,id,deep,limit){
 dirty=false;preview=null;status='Проверяю игру и оверлей…'
 const guard=cp.spawn(path.join(__dirname,'guard.exe'),[String(process.pid),String(limit)],opts)
 const job=active={guard,k,deep,stop:()=>end("Расчёт остановлен")}
 const timer=setTimeout(()=>end('Расчёт остановлен по таймеру',true),deep?7200000:300000)
 function end(message,retry=false){
 if(active!==job)return
 clearTimeout(timer);active=null;status=message
 if(retry){dirty=true;lastBlocked=Date.now()}
 if(job.child)job.child.kill()
 guard.kill()
 }
 guard.on('error',()=>end('Не удалось проверить процессы. Расчёт приостановлен.',true))
 guard.on('exit',code=>{
 if(code===5||code===6)return end(code===5?'Датчик CPU недоступен. Для контроля температуры запусти LibreHardwareMonitor.':'Достигнут предел температуры CPU. Ночной расчёт остановлен.')
 if(active!==job)return
 const reason=pauses[code]
 if(!reason)return end(code===4?'Расчёт уже запущен в другом окне':'Пауза · нет контроля процессов',true)
 end(reason,true)
 const ticket=preview={key:k,reading:true}
 require('./pit.cjs').preview(k).then(data=>ticket.data=data).catch(e=>{ticket.data={note:'Не удалось прочитать LOG: '+e.message}}).finally(()=>{ticket.reading=false})
 })
 guard.stdout.once('data',msg=>{
 if(active!==job||String(msg).trim()!=='ready')return
 status='Читаю LOG и считаю варианты…'
 const child=job.child=cp.spawn(process.execPath,['--max-old-space-size=256','engine.cjs',k,id||'',deep?'night':'normal',String(process.pid)],opts)
 let out='',err=''
 child.stdout.setEncoding('utf8');child.stderr.setEncoding('utf8')
 child.stdout.on('data',b=>out+=b);let tail=''
 child.stderr.on('data',b=>{
 const lines=(tail+b).split('\n');tail=lines.pop()
 for(let s of lines){
 if(s.startsWith('PROGRESS ')){
 try{job.progress=JSON.parse(s.slice(9));status=(deep?'Ночной поиск':'Подбор')+' · '+job.progress.count+' / '+job.progress.target+' · '+job.progress.runs+' прогонов'}catch{}
 }else err+=s+'\n'
 }
 })
 child.on('error',e=>end(e.message,true))
 child.on('close',code=>{
 if(active!==job)return
 if(code!==0)return end(err.match(/Error: (.*)/)?.[1]||'Ошибка расчёта',true)
 try{
 const result=JSON.parse(out)
 const dest=file(deep?'night-'+(result.scope||k):k)
 fs.writeFileSync(dest+'.'+process.pid+'.tmp',out)
 fs.renameSync(dest+'.'+process.pid+'.tmp',dest)

 cache.set(k,result)
 if(result.id&&result.car&&!id&&!deep){
  cache.set((k.match(/^(?:TEL|DAM)_/)?.[0]||'')+result.id+'~'+result.car,result)
  if(k==='auto')cache.set(result.id,result)
 }
 if(result.summary&&!result.report)return end(result.errors[0])
 const latestError=result.errors?.[0]
 if(!result.sessions?.length)return end(latestError||'Нет полных кругов')
 const skipped=latestError&&latestError.split(' — ')[0]>result.sessions[0].file
 end(skipped?'Предыдущий выезд · новая запись пропущена: '+latestError:'')
 }catch(e){end(e.message,true)}
 })
 })
}
try{fs.watch(log,{persistent:false},(_,n)=>{
 if(!n||!/\.(ldx?|svm)$/i.test(n))return
 clearTimeout(wait);wait=setTimeout(()=>{dirty=true},6000).unref()
}).on('error',()=>{dirty=true})}catch{}
if(process.env.YASSNO_STATS)try{
 fs.watch(path.join(process.env.YASSNO_STATS,'tel'),{persistent:false,recursive:true},(_,n)=>{
  if(n&&/^rf2_.*\.json\.gz$/i.test(n)){
   clearTimeout(wait);wait=setTimeout(()=>{dirty=true},6000).unref()
  }
 }).on('error',()=>{dirty=true})
}catch{}
module.exports={request,running:()=>!!active}

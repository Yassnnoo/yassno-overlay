'use strict'
const fs=require('fs'),path=require('path'),{scan,log}=require('./scan.cjs')
let model
const mean=a=>a.reduce((s,x)=>s+x,0)/a.length
const controls=[
 ['Пружины перед','Spring',150,10,10,' N/mm','FRONT'],
 ['Пружины зад','Spring',50,10,10,' N/mm','REAR'],
 ['Стабилизатор перед','FrontAntiSway',0,10,26,' N/mm'],
 ['Стабилизатор зад','RearAntiSway',0,10,10,' N/mm'],
 ['Power','DiffPower',2,1,48,'%'],['Coast','DiffCoast',6,1,74,'%'],
 ['Преднатяг','DiffPreload',10,10,24,' Nm'],
 ...[2,3,4,5,6].map((g,j)=>[g+'-я','Gear'+g,0,1,[8,12,11,19,19][j],'']),
 ['Переднее крыло','FW',0,1,59,' °'],['Заднее крыло','RW',0,1,11,''],
 ['Клиренс зад','RideHeight',40,1,20,' cm','REAR'],
 ['Вес сзади','CGRear',.58,.001,15,''],['Тормоза зад','RearBrake',.4,.005,22,''],
 ['Клиренс перед','RideHeight',20,1,10,' cm','FRONT'],['Главная пара','FinalDrive',0,1,6,''],['Давление тормозов','BrakePressure',0,1,40,''],
 ...['FRONT','REAR'].flatMap((ax,i)=>['Camber','Pressure','Packer','SlowBump','FastBump','SlowRebound','FastRebound'].map((key,j)=>[['Развал','Давление','Пакер','Медленное сжатие','Быстрое сжатие','Медленный отбой','Быстрый отбой'][j]+(i?' зад':' перед'),key,0,1,[i?7:11,50,i?45:25,10,10,10,10][j],'',ax]))
]
function label(i,x){
 if(i>=20){let j=(i-20)%7;return j===0?((i<27?-3.6:-2)+.2*x).toFixed(1)+' deg':j===1?(100+x)+' kPa':j===2?(x/10).toFixed(1)+' cm':String(x+1)}
 if(i>=7&&i<=11)return model.ratio(i-5,x).toFixed(2)
 if(i===18)return (Math.round(model.finals[x]*100)/100).toFixed(2)
 if(i===12)return (8.5+x/2).toFixed(1)+' °'
 if(i===13)return String(30+x*4)
 if(i===15||i===16)return ((1-x)*100).toFixed(1)+':'+(x*100).toFixed(1)
 if(i===14||i===17)return (x/10).toFixed(1)+' cm'
 return x+controls[i][5]
}
function generate(source,z,changes,mode,liters){
 let section='',seen={},text=source.replace(/^Notes=.*$/m,'Notes="Yassno LTS '+mode+'"')
 if(liters!=null)text=text.replace(/^(?:\/\/)?FuelSetting=.*$/m,'FuelSetting='+(liters-1)+'//'+liters+'L')
 text=text.replace(/^\[([^\]]+)\]|^(?:\/\/)?(\w+)Setting=-?\d+[^\r\n]*/gm,(all,group,key)=>{
 if(group){section=group;return all}
 let i=changes.find(i=>controls[i][1]===key&&(!controls[i][6]||[controls[i][6]+'LEFT',controls[i][6]+'RIGHT'].includes(section)))
 if(i==null)return all
 seen[i]=(seen[i]||0)+1
 return key+'Setting='+Math.round((z[i]-controls[i][2])/controls[i][3])+'//'+label(i,z[i])
 })
 if(changes.some(i=>seen[i]!== (controls[i][6]?2:1)))throw Error('Неоднозначный SVM')
 return Buffer.from(text,'utf8').toString('base64')
}
function analyze(choice,id,options={}){
 let {line,sessions,track,length,...rest}=scan(choice)
 const data={...rest,sessions,track,length,points:line.map(p=>[p.x,p.z,p.d]),date:Date.now()}
 if(!sessions.length)return data
 const selected=id?sessions.find(s=>s.id===id):null
 if(id&&!selected)throw Error('Заезд изменился или больше не доступен')
 if(rest.source==='launcher'){
  const fast=sessions.slice().sort((a,b)=>a.t-b.t)[0]
  const burn=require('./telemetry.cjs').median(sessions.flatMap(s=>s.laps.map(l=>l.burn)))
  data.summary={best:fast.t,speed:fast.max,burn,laps:sessions.reduce((count,r)=>count+r.lapCount,0)}
  const usable=sessions.filter(s=>s.z&&s.laps.length&&s.fuel>0)
  if(selected&&!usable.includes(selected)||!usable.length){
   const ref=selected||fast
   data.errors.unshift(ref.z?'Для расчёта нужен измеренный расход топлива.':'Выбери выезд A и укажи исходный сетап кнопкой «Сетап выезда…».')
   return data
  }
  sessions=usable
 }
 const refSession=selected||sessions[0]

 require('./physics.cjs').prepare(rest.car)
 model=require('./model.cjs')
 const {conditions,profile,evaluate,fit,learn}=require('./learn.cjs')
 const pool=sessions.filter(a=>conditions(a,refSession)).sort((a,b)=>a.t-b.t)
 const a=selected||pool[0],source=fs.readFileSync(a.source==='launcher'?require('./telemetry.cjs').basePath(a.id):path.join(log,a.file.slice(0,-3)+'.svm'),'utf8')
 if(require('./scan.cjs').parse(source).car!==rest.car)throw Error('Машина в исходном SVM изменилась')
 model.setReference(a.z)
 const train=pool.filter(s=>s!==a&&s.t<pool[0].t*1.04).slice(0,4)
 if(!train.length)train.push(a)
 const cal=fit(line,train),check=profile(line,a,evaluate(line,a,cal))
 const journal=require('./journal.cjs')
 const history=rest.source==='launcher'?sessions:journal.history(rest.scope,sessions)
 const learning=learn(history.filter(s=>conditions(a,s)).sort((x,y)=>x.t-y.t),a,controls,line,cal)
 learning.corrections=journal.corrections(rest.scope,a,history,controls)
 const {results,...stats}=require('./search.cjs').search({line,cal,a,pool,controls,learning,...options})
 const variants={}
 for(const [mode,r] of Object.entries(results)){
 const svm=generate(source,r.z,r.changes,mode,r.liters)
 const parsed=require('./scan.cjs').parse(Buffer.from(svm,'base64').toString('utf8'))
 if(parsed.car!==rest.car||parsed.liters!==r.liters||r.z.some((v,i)=>Math.abs(v-parsed.z[i])>.0001))throw Error('Ошибка проверки '+mode)
 const changes=r.changes.map(i=>[controls[i][0],label(i,a.z[i]),label(i,r.z[i])])
 if(a.liters!==r.liters)changes.push(['Топливо',a.liters+' л',r.liters+' л'])
 variants[mode]={liters:r.liters,delta:r.delta,expected:r.expected,exit:r.exit,risk:r.risk,adjust:r.adjust,changes,svm}
 }
 const feedback=require('./journal.cjs').review(rest.scope,a,variants,history)
 data.report={manual:!!id,base:a.file,train:train.length,validated:!train.includes(a),cal,...check,...stats,variants,feedback,effects:learning.effects,hit:learning.hit,total:learning.total,...variants.Race}
 data.date=Date.now()
 return data
}
module.exports={analyze,controls,label,generate}
if(require.main===module){
 require('os').setPriority(0,19)
 let deep=process.argv[4]==='night'
 let result=analyze(process.argv[2],process.argv[3]||null,{deep,notify:p=>{if(process.argv[5])process.kill(+process.argv[5],0);return process.stderr.write('PROGRESS '+JSON.stringify(p)+'\n')}})
 process.stdout.write(JSON.stringify(result))
}

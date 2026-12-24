'use strict'
const el=id=>document.getElementById(id),fmt=t=>Math.floor(t/60)+':'+(t%60).toFixed(3).padStart(6,'0'),delta=t=>(t>0?'+':'')+t.toFixed(3)
let D,busy=false
function table(id,head,rows){
 const t=el(id);t.replaceChildren()
 for(let row of [head,...rows]){
 let tr=t.insertRow();for(let x of row){let cell=document.createElement(row===head?'th':'td');cell.textContent=x;tr.append(cell)}
 }}
function draw(graphOnly=false){
 if(!D?.sessions.length)return
 let [a,b]=['a','b'].map(id=>D.sessions[el(id).selectedIndex])
 if(!a||!b)return
 if(graphOnly!==true){
 el('warning').textContent=(a.estimated||b.estimated?'Дистанция восстановлена по скорости. ':'')+(Math.abs(a.fuel-b.fuel)>3?'Разная заправка на старте, разница '+Math.abs(a.fuel-b.fuel).toFixed(1)+' л.':'')
 const m=el('metrics');m.replaceChildren()
 for(let [key,value] of [['Время',fmt(a.t)],['Разница, с',delta(a.t-b.t)],['Макс. км/ч',a.max.toFixed(1)],['Топливо, л',a.fuel.toFixed(2)],['Выше 14 850, с',a.limit.toFixed(2)]]){
 let d=document.createElement('div'),s=document.createElement('strong');s.textContent=value;d.textContent=key;d.append(s);m.append(d)}
 el('tyres').hidden=!a.wheels
 table('wheelstats',['Колесо','Давление, кПа','Клиренс P2, мм','Ход P98, мм','Скорость хода P90, мм/с'],(a.wheels||[]).map((w,i)=>[['FL','FR','RL','RR'][i],num(w.pressure),num(w.low),num(w.travel),num(w.rate)]))
 table('thermal',['Колесо','Внутри °C','Центр °C','Снаружи °C'],a.temps||[])
 const keys=new Set([...Object.keys(a.settings),...Object.keys(b.settings)])
 table('diff',['Параметр','Выезд','Сравнение'],[...keys].filter(k=>a.settings[k]!==b.settings[k]).map(k=>[k,a.settings[k],b.settings[k]]))
 }
 const c=el('graph').getContext('2d'),x=i=>65+1410*i/(a.profile.length-1),y=v=>310-v*.95,j=+el('pos').value
 c.clearRect(0,0,1500,340);c.font='20px Segoe UI';c.fillStyle='#98adbf';c.strokeStyle='#304254';c.lineWidth=1
 for(let v=50;v<=300;v+=50){c.fillText(v,4,y(v));c.beginPath();c.moveTo(65,y(v));c.lineTo(1475,y(v));c.stroke()}
 for(let i=0;i<a.profile.length;i+=50)c.fillText(i*10,x(i),331)
 for(let p of [b,a]){c.beginPath();c.lineWidth=4;c.strokeStyle=p===a?'#62dfc4':'#ffc270';p.profile.forEach((v,i)=>{if(v!=null)c.lineTo(x(i),y(v))});c.stroke()}
 c.strokeStyle='#eee';c.lineWidth=2;c.beginPath();c.moveTo(x(j),15);c.lineTo(x(j),302);c.stroke()
 route(j)
 el('val').textContent=j*10+' м · '+(a.profile[j]??'—')+' / '+(b.profile[j]??'—')+' км/ч'
}
let url,timer,saved=false
function route(j){
 const c=el('map').getContext('2d'),p=D.points,x=p.map(a=>a[0]),y=p.map(a=>a[1])
 let l=Math.min(...x),h=Math.min(...y),w=Math.max(...x)-l,b=Math.max(...y)-h,k=Math.min(700/w,400/b)
 const at=([u,v])=>[380+(u-l-w/2)*k,230+(v-h-b/2)*k]
 c.clearRect(0,0,760,460);c.lineJoin='round';c.beginPath()
 for(let a of p)c.lineTo(...at(a))
 c.closePath();c.strokeStyle='#34495c';c.lineWidth=17;c.stroke();c.strokeStyle='#62dfc4';c.lineWidth=4;c.stroke()
 for(let [a,color] of [[p[0],'white'],[p.find(a=>a[2]>=j*10)||p[0],'#ffc270']]){
 c.beginPath();c.arc(...at(a),10,0,7);c.fillStyle=color;c.fill()}
}
function show(data){
 D=data
 if(D.options){let sel=el("track"),old=sel.value;sel.replaceChildren(new Option("Авто · последний LOG","auto"));for(let [id,name] of D.options)sel.add(new Option(name,id));sel.value=old==="auto"?"auto":D.id}
 const r=D.report,a=D.sessions.find(s=>s.file===r?.base)
 el('title').textContent=D.track+' · '+(D.carName||'AOS RP 94')
 el('stamp').textContent='Расчёт от '+new Date(D.date).toLocaleString()+' · '+D.sessions.length+' выездов'
 el('err').textContent=D.errors.slice(0,3).join('\n')
 el('plan').hidden=!r?.variants;el('profiles').replaceChildren();el('panel').hidden=!D.points.length;el('compare').hidden=el('brief').hidden=!a
 if(D.points.length){route(0);el('distance').textContent='AIW · '+D.length+' м · '+D.points.length+' точек'}
 if(!a||!r.variants){el('err').textContent+='\nНет подходящих полных кругов AOS RP 94';return}
 el('distance').textContent='AIW · '+D.length+' м · '+D.points.length+' точек · ползунок под графиком'
 el('base').textContent=(r.manual?'Твой выбор · ':'Автобаза · ' )+a.name+' · '+fmt(a.t)+' · '+a.fuel+' л · '+a.file
 renderProfiles(r,a)
 for(let id of ['a','b']){
 let s=el(id);s.replaceChildren()
 for(let z of D.sessions)s.add(new Option(z.file.slice(5,21)+' · '+z.name+(z.estimated?' ≈':'')+' · '+fmt(z.t)+' · '+z.fuel.toFixed(1)+' л',z.file))
 if(id==='b'||r.manual)s.value=r.base}
 el('pos').max=a.profile.length-1;draw()
}
async function refresh(manual=false,id,action){
 if(busy)return
 busy=true;clearTimeout(timer)
 if(action==='saved')saved=true;else if(manual||action==='stop')saved=false
 let delay=15000,k=el('track').value
 try{
 let resp=await fetch(action?'task/'+k+'/'+action+'/'+el('temp').value+(id?'/'+id:''):'scan?'+k+(manual?'&refresh'+(id?'='+id:''):''),{headers:{'X-Version':String(D?.date||0)}})
 if(!resp.ok)throw Error('HTTP '+resp.status)
 let result=await resp.json()
 if(result.pending)delay=1200
 if(action==='saved'&&!result.data)saved=false
 if(k!==el('track').value){delay=1;return}
 el('state').textContent=result.status||'Готово'
 el('progress').hidden=!result.progress
 if(result.progress){el('progress').max=result.progress.target;el('progress').value=result.progress.count}
 el('stop').hidden=!result.pending
 el('night').disabled=el('saved').disabled=el('choose').disabled=el('refresh').disabled=el('track').disabled=result.pending
 if(result.data){show(result.data);el('night').disabled=result.pending||!D.report?.variants}
 }catch(e){el('state').textContent='Перезапусти LTS · '+e.message}
 finally{busy=false;timer=setTimeout(()=>{if(!document.hidden&&!saved)refresh()},delay)}
}
el('graph').onpointermove=e=>{if(D?.sessions.length){el('pos').value=Math.round((e.offsetX*1500/el('graph').clientWidth-65)*el('pos').max/1410);draw(true)}}
el('pos').oninput=el('a').onchange=el('b').onchange=draw
el('choose').onclick=()=>refresh(true,D.sessions[el('a').selectedIndex].id)
el('pit').onclick=async()=>{
 const p=el('pitinfo');p.hidden=false;el('pit').disabled=true
 try{
 const d=await (await fetch('pit')).json()
 p.textContent=d.error||[d.file,d.notes,d.lap>0?'Лучший круг №'+d.lap+' · '+d.time:'Нет полного круга','заправка '+d.liters+' л','крылья '+d.front+' / '+d.rear,'Power '+d.power+'%','Coast '+d.coast+'%'].filter(Boolean).join(' · ')
 }catch{p.textContent='Не удалось прочитать сводку. Перезапусти LTS.'}
 finally{el('pit').disabled=false}
}
el('night').onclick=()=>refresh(true,D?.sessions.find(a=>a.file===D?.report?.base)?.id,'night')
el('saved').onclick=()=>refresh(false,null,'saved')
el('stop').onclick=()=>refresh(false,null,'stop')
el('refresh').onclick=()=>refresh(true)
el('track').onchange=()=>{D=null;saved=false;el('plan').hidden=el('compare').hidden=el('panel').hidden=true;el('title').textContent='Анализ телеметрии';el('stamp').textContent=el('err').textContent='';refresh(true)}
document.onvisibilitychange=()=>{if(!document.hidden&&!saved)refresh()}
refresh()

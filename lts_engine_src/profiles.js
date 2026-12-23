'use strict'
const goals={
 Race:['Гонка','Средний темп серии с учётом расхода топлива и износа.'],
 Qualifying:['Квалификация','Один круг при малой заправке.'],
 Stable:['Стабильный','До трёх изменений. Приоритет у запаса нагрузки и худшего сценария.'],
 Personal:['Под тебя','Сохраняет вторую передачу. Учитывает ранний газ, торможение с поворотом руля и тягу на выходах.'],
 Experimental:['Эксперимент','Потенциал в отдельных сценариях. Возможны потери в остальных.']
}
let mode='Race'
function num(v,d=1){return Number.isFinite(v)?v.toFixed(d):'—'}
function renderProfiles(r,a){
 const labels=Object.keys(goals)
 el('profiles').replaceChildren()
 for(const k of labels){
 const button=document.createElement('button')
 button.textContent=goals[k][0]
 button.onclick=()=>{mode=k;renderProfiles(r,a)}
 button.setAttribute('aria-pressed',String(k===mode));el('profiles').append(button)
 }
 const v=r.variants[mode]
 const q=mode==='Qualifying'
 const d=v.delta,range=[d[0],...d.slice(2)]
 el('choice').textContent=goals[mode][0]+' · '+v.liters+' л'
 el('purpose').textContent=goals[mode][1]
 table('changes',['Настройка','База','Тест'],v.changes.length?v.changes:[['Оставить базу','—','—']])
 el('estimate').textContent=(r.deep?'Ночной поиск':'Быстрый поиск')+' · '+r.count+' вариантов · '+r.runs+' прогонов'
 el('risk').textContent='Калибровка по '+r.train+' выездам. '+(r.validated?'На отдельном круге ':'Без независимой проверки. На исходном круге ')+delta(r.err)+' с, средняя ошибка скорости '+num(r.mae)+' км/ч.'
 el('outcome').textContent=(q?'Δ круга ':'Δ среднего круга ')+delta(v.expected)+' с'+(q?'':' · разброс от '+delta(Math.min(...range))+' до '+delta(Math.max(...range))+' с')+'. '+(Math.abs(r.err)>=Math.abs(v.expected)||!r.validated?'Эффект требует проверки, точности пока недостаточно.':'Оценка модели, проверь на трассе.')
 if(url)URL.revokeObjectURL(url)
 url=URL.createObjectURL(new Blob([Uint8Array.from(atob(v.svm),c=>c.charCodeAt(0))]))
 el('save').href=url;el('save').download='LTS_'+D.track+'_'+mode+(r.deep?'_Night':'')+'.svm'
 el('save').textContent='Скачать '+mode+' · SVM'
 el('stint').textContent='Расход '+num(r.burn,2)+' л/круг по '+r.measured+' кругам. Заправка '+r.variants.Race.liters+' л, прогноз на '+r.span+' кругов после выезда. Износ за круг по колёсам FL / FR / RL / RR — '+r.losses.map(x=>num(x,2)).join(' / ')+' п. п.'
 table('race',['Этап','Топливо','Износ, оценка','Δ Race'],[0,2,3].map((j,i)=>[['Начало','Середина','Конец'][i],num(r.specs[j].fuel)+' л',r.losses.some(Number.isFinite)?num(r.specs[j].wear)+'%':'—',delta(r.variants.Race.delta[j])+' с']))
 const pct=x=>x==null?'—':Math.round(x*100)+'%'
 el('driver').textContent='Твой профиль · газ выше 60% в поворотах '+pct(r.driver.power)+' · доля торможения с поворотом руля '+pct(r.driver.trail)+' · резких сбросов газа за круг '+num(r.driver.corrections)
 el('learn').textContent='Для поправки нужны две независимые пары с одним изменением. Направление после накопления пар проверено на '+r.total+' сравнениях, совпало '+r.hit+'. Будущие заезды проверяются по полному совпадению SVM. Совпадений с прогнозами — '+r.feedback.checks.length+'.'
 table('pairs',['Параметр','Пар','Поправка за шаг'],r.effects.map(x=>[x.name,x.pairs,x.pairs<2?'Мало данных':delta(x.value)+' с']))
 table('checks',['Вариант','Выездов','Прогноз','Факт'],r.feedback.checks.map(x=>[x.mode,x.n,delta(x.predicted),delta(x.actual)]))
 el('checks').hidden=!r.feedback.checks.length
}

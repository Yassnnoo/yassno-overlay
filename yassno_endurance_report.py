"""Endurance finish report. Only completed laps and measured stops enter comparisons."""
from collections import defaultdict
from datetime import datetime
from html import escape
import json
import math
import os
from pathlib import Path
from statistics import mean, pstdev
import tempfile

import yassno_endurance as e

GAMES={'iracing':'iRacing','rf2':'rFactor 2','lmu':'Le Mans Ultimate'}
NA='—'


def number(x, low=0, high=1e7):
    return x if type(x) in (int,float) and low<=x<=high else None


def sample(d, plan, frame, me, estimate):
    """Keep one record per car lap. A pit or driver change invalidates pace and consumption."""
    laps=int(number(me.get('laps'),0,100000) or 0)
    rank=number(me.get('place'),1,500)
    name=d['driver'] or 'Без имени'
    if 'book' not in d:
        rows=e.schedule(plan)
        d['book']=dict(grid=rank if not laps and d['elapsed']<=10 else None,
            length=number(frame.get('track_len'),100,200000),laps={},first=d['elapsed'],
            plan=[[plan['names'][k],a,b,c] for k,a,b,c in rows],start=plan['start'])
    b=d['book']
    b.update(position=rank or b.get('position'),total=laps,finish=me.get('finish') or 0)
    if not b.get('length'):
        b['length']=number(frame.get('track_len'),100,200000)
    if d['elapsed']<=10 and not laps and not b.get('grid'):
        b['grid']=rank
    prev=d.get('line')
    lane=bool(me.get('in_pits') or me.get('garage'))
    if prev and laps==prev['n']:
        prev['dirty'] |= lane or bool(me.get('lap_invalid')) or name!=prev['driver']
        if name!=prev['driver']:
            prev.update(driver=name,inc=e.incident_counter(me))
        return
    fuel=number(me.get('fuel'),0,2000)
    snap=e.snapshot(frame,me,estimate)
    approx=frame['game']=='iracing'
    tyres=[w['estimate' if approx else 'wear'] for w in snap['wheels']]
    wear=mean(tyres) if len(tyres)==4 and all(number(x,0,100) is not None for x in tyres) else None
    inc=e.incident_counter(me)
    if prev and laps==prev['n']+1:
        same=name==prev['driver']
        valid=same and not (prev['dirty'] or lane or me.get('lap_invalid'))
        pace=number(me.get('last'),1,3599) if valid else None
        def drop(key,x,limit):
            old=prev.get(key)
            if valid and old is not None and x is not None and 0<=old-x<=limit:
                return round(old-x,3)
        base=prev.get('inc')
        points=inc[1]-base[1] if same and inc and base and inc[0]==base[0] and inc[1]>=base[1] else None
        b['laps'][str(laps)]=[name,pace,rank,drop('fuel',fuel,150),
                              drop('wear',wear,100),points,snap['weather']]
    d['line']=dict(n=laps,driver=name,dirty=lane or (not prev and d['elapsed']>10),
                   fuel=fuel,wear=wear,inc=inc)


def merge(local,remote):
    if not remote or not local:
        return remote or local
    first=min((remote,local),key=lambda b:b['first'])
    return dict(local,first=first['first'],plan=first['plan'],start=first['start'],
                grid=first.get('grid'),length=local.get('length') or remote.get('length'),
                laps={**local['laps'],**remote['laps']})


def chunks(book):
    if not book:
        return []
    raw=json.dumps(book,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    return [raw[i:i+20000] for i in range(0,len(raw),20000)]


def unpack(parts):
    # The workbook can be edited in a browser. Treat its contents as untrusted.
    try:
        if not 0<len(parts)<=160:
            return None
        b=json.loads(''.join(row[0] for row in parts))
        if not isinstance(b,dict) or not isinstance(b['laps'],dict) or len(b['laps'])>20000:
            return None
        if not isinstance(b['plan'],list) or not 1<=len(b['plan'])<=2880:
            return None
        for name,a,x,c in b['plan']:
            if not isinstance(name,str) or len(name)>64 or not 0<=a<=x<=c<=172800:
                return None
        for key,row in b['laps'].items():
            driver,t,pos,f,w,inc,weather=row
            if not 0<int(key)<=100000 or not all(isinstance(s,str) and len(s)<=80 for s in (driver,weather)):
                return None
            if any(v is not None and number(v) is None for v in (t,pos,f,w,inc)):
                return None
        for key in ('first','start','total','finish','grid','position','length'):
            if b[key] is not None and number(b[key],0,5e9) is None:
                return None
        if any(type(b[k]) is not int for k in ('first','start','total','finish')):
            return None
        return b
    except (ValueError,TypeError,KeyError,IndexError,RecursionError):
        return None


def lap(t):
    if not t:
        return NA
    m,ms=divmod(round(t*1000),60000)
    return f'{m}:{ms/1000:06.3f}'


def position(p):
    return f'P{int(p)}' if p else NA


def delta(s):
    return f'{s:+.1f} с' if s is not None else NA


def analyze(d):
    b=d['book']
    game,track=d['key'][:2]
    total=b['total']
    pilots=defaultdict(list)
    points=[]
    weather=defaultdict(list)
    for k,row in sorted(b['laps'].items(),key=lambda x:int(x[0])):
        pilots[row[0]].append(row)
        if row[2]:
            points.append((int(k),int(row[2])))
        if row[1] and row[6]!=NA:
            weather[row[6]].append(row[1])
    if b['grid']:
        points.insert(0,(0,int(b['grid'])))
    if total and b['position'] and (not points or points[-1][0]!=total):
        points.append((int(total),int(b['position'])))
    metrics=[]
    for name,rows in pilots.items():
        times=[r[1] for r in rows if r[1]]
        def avg(col):
            vs=[r[col] for r in rows if r[col] is not None]
            return mean(vs) if vs else None
        inc=[r[5] for r in rows if r[5] is not None]
        metrics.append(dict(name=name,laps=len(rows),clean=len(times),pace=mean(times) if times else None,
            best=min(times,default=None),sd=pstdev(times) if len(times)>=3 else None,
            fuel=avg(3),wear=avg(4),inc=sum(inc) if len(inc)==len(rows) else None))
    metrics.sort(key=lambda m:m['pace'] or math.inf)
    awards=[]
    for title,key in [('Самый быстрый','best'),('Самый стабильный','sd'),('Самый аккуратный','inc'),('Самый экономный','fuel')]:
        eligible=[m for m in metrics if m[key] is not None and (key=='best' or m['clean']>=3)]
        if len(eligible)>=2:
            def score(m):
                return m[key]/m['laps'] if key=='inc' else m[key]
            best=min(map(score,eligible))
            awards.append([title,' · '.join(m['name'] for m in eligible if score(m)==best)])
    visits=d['pits']
    plan=b['plan']
    index=d.get('missed',0)
    stops=[]
    spent=0
    for v in visits:
        duration=v['exit']-v['entry']
        spent+=duration
        original=plan[index] if index<len(plan) else None
        extra=v.get('extra',False)
        planned=original[3]-original[2] if original and not extra else 0
        stops.append([v['lap'],v['before'].get('driver') or NA,original[0] if original else NA,
                      e.clock(original[2]) if planned else NA,e.clock(v['entry']),e.clock(duration),
                      delta(duration-planned),e.stop_label(v),v['before'].get('weather',NA)])
        if not extra:
            index+=1
    if len(visits)>1:
        longest=max(visits,key=lambda v:v['exit']-v['entry'])
        if longest['before'].get('driver'):
            awards.append(['Король пит-лейна',longest['before']['driver']+' · самый долгий пит, '+e.clock(longest['exit']-longest['entry'])])
    stints=[]
    recorded=[v for v in visits if not v.get('extra')]
    missed=d.get('missed',0)
    actual=0 if b['first']<=10 and not missed else None
    for i in range(max(len(plan),missed+len(recorded)+1)):
        expected=plan[i] if i<len(plan) else None
        j=i-missed
        v=recorded[j] if 0<=j<len(recorded) else None
        last=j==len(recorded)
        driver=v['before'].get('driver') if v else d.get('driver') if last else None
        end=v['entry'] if v else d['elapsed'] if last else None
        duration=end-actual if end is not None and actual is not None and end>=actual else None
        stints.append([i+1,expected[0] if expected else NA,driver or NA,
            e.clock(expected[1]) if expected else NA,e.clock(actual) if actual is not None else NA,
            e.clock(expected[2]-expected[1]) if expected else NA,
            e.clock(duration) if duration is not None else NA,
            delta(actual-expected[1]) if expected and actual is not None else NA])
        actual=v['exit'] if v else None
    planned_total=sum(c-x for _,a,x,c in plan)
    missing=d.get('missed',0) or b['first']>10 or len(b['laps'])!=total
    summary=[['Старт → финиш',position(b['grid'])+' → '+position(b['position'])],
             ['Круги',total],['Дистанция',f"{total*b['length']/1000:.1f} км" if b['length'] else NA],
             ['На пит-лейне',e.clock(spent)],['Питы по плану / вне плана',f"{sum(not v.get('unplanned') for v in visits)} / {sum(bool(v.get('unplanned')) for v in visits)}"],
             ['Пит-лейн к плану',delta(spent-planned_total) if not missing and b['finish'] in (0,1) else NA]]
    info=[]
    if missing:
        info.append(f"Неполная запись. В статистике пилотов {len(b['laps'])} из {total} кругов. Питы указаны за время записи.")
    if b['first']<=10:
        info.append('Старт относительно плана · '+delta(d['start']-b['start']))
    if b['finish'] not in (0,1):
        info.append({2:'Сход',3:'Дисквалификация',4:'Не стартовали'}.get(b['finish'],'Гонка прервана'))
    changes=[(a[1]-z[1],a[0],z[0]) for a,z in zip(points,points[1:]) if a[1]!=z[1]]
    for title,sign in [('Лучший отрезок по позиции',1),('Наибольшая потеря позиций',-1)]:
        options=[r for r in changes if sign*r[0]>0]
        if options:
            change,a,z=max(options,key=lambda r:abs(r[0]))
            info.append(f'{title} · круги {a}–{z} ({change:+d})')
    for condition,times in weather.items():
        info.append(f'{condition} · средний темп {lap(mean(times))} за {len(times)} кр.')
    typical={m['name']:m['pace'] for m in metrics}
    pace_delta=[(r[1]-typical[r[0]],n,r[0]) for n,r in b['laps'].items() if r[1] and len(pilots[r[0]])>=3]
    for title_delta,fn in [('Выигрыш к своему среднему',min),('Потеря к своему среднему',max)]:
        if pace_delta:
            diff,n,name=fn(pace_delta)
            if abs(diff)>.05:
                info.append(f'{title_delta} · {name}, круг {n} ({delta(diff)})')
    drivers=[]
    for m in metrics:
        def fmt(key):
            return f'{m[key]:.2f}' if m[key] is not None else NA
        wear=fmt('wear')
        drivers.append([m['name'],m['laps'],m['clean'],lap(m['pace']),lap(m['best']),fmt('sd'),fmt('fuel'),
                        ('≈' if game=='iracing' and wear!=NA else '')+wear,m['inc'] if m['inc'] is not None else NA])
    title=f"{GAMES[game]} · {str(track)[:100]} · {datetime.fromtimestamp(d['start']):%d.%m.%Y %H:%M}"
    short=[f'🏁 **{title}**',f"{summary[0][1]} · {total} кр. · Пит-стопы · {len(visits)} · на пит-лейне {e.clock(spent)}"]
    if metrics and metrics[0]['best']:
        fastest=min(metrics,key=lambda m:m['best'] or math.inf)
        short.append(f"🚀 Лучший круг — {fastest['name']} · {lap(fastest['best'])}")
    if missing:
        short.append('Запись неполная')
    pace=[[m['name'],round(m['pace']-metrics[0]['pace'],3)] for m in metrics if m['pace']]
    return dict(title=title,summary=summary,drivers=drivers,points=points,stops=stops,info=info,awards=awards,
                stints=stints,pace=pace,
                discord='\n'.join(short).replace('@','＠'),game=game,start=d['start'])

DRIVER_COLS=['Пилот','Круги','В темпе','Средний','Лучший','Разброс, с','Л/круг','Износ, п.п./кр.','Инки']
STINT_COLS=['Стинт','План','Факт','Старт · план','Старт · факт','Длина · план','Длина · факт','Δ старта']
STOP_COLS=['Круг','За рулём','План','Въезд по плану','Въезд','Пит-лейн','Δ пит','Остановка','Погода']
NOTE='Время от старта. Δ пит — разница времени на пит-лейне с исходным планом. Плюс означает дольше. Разброс — стандартное отклонение от трёх зачётных кругов. Прочерк — нет полных данных. ≈ — оценка.'


def sheet_rows(r):
    return [['Yassno Endurance · Итоги',r['title']],*r['summary'],[],DRIVER_COLS,*r['drivers'],[],
            STINT_COLS,*r['stints'],[],STOP_COLS,*r['stops'],[],['Разбор'],*[[line] for line in r['info']],[],
            ['Номинации'],*r['awards'],[],[NOTE],[],['Круг','Позиция'],*r['points']]


def html(r):
    def esc(x):
        return escape(str(x))
    def table(headers,rows):
        if not rows:
            return '<p>Нет записей</p>'
        return '<div class="scroll"><table><thead><tr>'+''.join(f'<th>{esc(v)}</th>' for v in headers)+'</tr></thead><tbody>'+''.join(
            '<tr>'+''.join(f'<td>{esc(v)}</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table></div>'
    graph=''
    pts=r['points']
    if len(pts)>1:
        low=min(y for x,y in pts)
        high=max(y for x,y in pts)
        end=max(1,pts[-1][0])
        coords=[(44+900*x/end,24+124*(y-low)/max(1,high-low)) for x,y in pts]
        path=' '.join(f'{x:.2f},{y:.2f}' for x,y in coords)
        graph=f'<svg viewBox="0 0 990 184"><path d="M44 24H944 M44 86H944 M44 148H944" stroke="#30434e"/><text x="0" y="29">P{low}</text>'
        if low!=high:
            graph+=f'<text x="0" y="151">P{high}</text>'
        graph+=f'<polyline points="{path}" fill="none" stroke="#c6ef73" stroke-width="2.5"/>'
        for (n,pos),(x,y) in zip(pts,coords):
            graph+=f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="#c6ef73" opacity=".25"><title>Круг {n} · P{pos}</title></circle>'
        graph+=f'<text x="44" y="178">Старт</text><text x="944" y="178" text-anchor="end">Круг {end}</text></svg>'
    cards=''.join(f'<div><small>{esc(k)}</small><b>{esc(v)}</b></div>' for k,v in r['summary'])
    bars=''
    if len(r['pace'])>1:
        scale=max(.001,max(diff for _,diff in r['pace']))
        bars='<h2>Разница в среднем темпе за круг</h2>'+''.join(
            f'<div class="bar"><span>{esc(n)}</span><i style="width:{max(0.5,diff/scale*100):.2f}%"></i><strong>+{diff:.3f} с</strong></div>'
            for n,diff in r['pace'])
    notes=''.join(f'<li>{esc(v)}</li>' for v in r['info'])
    awards=''.join(f'<div><small>{esc(k)}</small><b>{esc(v)}</b></div>' for k,v in r['awards'])
    return """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Yassno · Итоги гонки</title><style>
*{box-sizing:border-box}body{margin:0 auto;background:#0e151b;color:#eff4f7;font:15px/1.5 "Segoe UI",sans-serif;max-width:1280px;padding:4vw;font-variant-numeric:tabular-nums}
header{border-top:4px solid #c6ef73;padding:22px 0;color:#c6ef73;letter-spacing:3px;font-weight:700}
h1{font-size:clamp(23px,3vw,40px);margin:0 0 22px;line-height:1.2}h2{font-size:20px;margin-top:30px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:10px}
.grid div,svg,.scroll,pre{background:#18242d;border:1px solid #30434e;border-radius:12px;padding:15px}
small,p,th,text{color:#afc5d5;fill:#afc5d5;font-size:13px}b{display:block;color:#c6ef73;font-size:21px;margin-top:8px}
.scroll{overflow:auto;padding:0}table{width:100%;border-collapse:collapse;white-space:nowrap}th,td{text-align:right;padding:12px;border-bottom:1px solid #30434e}
td:first-child,th:first-child{text-align:left}tr:hover{background:#243845}svg{width:100%}li{margin:6px 0}
.bar{display:grid;grid-template-columns:24% 1fr 100px;align-items:center;margin:10px 0;gap:12px}.bar i{height:8px;background:#ffb765;border-radius:20px}.bar strong{text-align:right;font-size:14px}
pre{white-space:pre-wrap;overflow-wrap:anywhere}button{background:#c6ef73;color:#101920;border:none;padding:10px 18px;font-weight:700;border-radius:8px;cursor:pointer}
@media print{body{background:white;color:black}button{display:none}.scroll{overflow:visible}td,th{font-size:10px;padding:4px;white-space:normal}}
</style><header>YASSNO &nbsp; / &nbsp; ENDURANCE &nbsp; / &nbsp; 5.1.5</header>"""+f"""
<h1>{esc(r['title'])}</h1><section class="grid">{cards}</section>
<h2>Позиция по кругам</h2>{graph or '<p>Недостаточно замеров</p>'}
<h2>Пилоты</h2>{table(DRIVER_COLS,r['drivers'])}
<p>В темпе учтены круги с валидным временем без заезда в боксы и смены пилота. Износ усреднён по четырём колёсам.</p>
{bars}<h2>Смены · исходное расписание и факт</h2>{table(STINT_COLS,r['stints'])}
<h2>Пит-стопы · план и факт</h2>{table(STOP_COLS,r['stops'])}<p>{esc(NOTE)}</p>
<h2>Разбор гонки</h2><ul>{notes}</ul>
{'<h2>Номинации</h2>' if awards else ''}<section class="grid">{awards}</section>
<h2>Для Discord</h2><pre id="post">{esc(r['discord'])}</pre>"""+"""
<button onclick="navigator.clipboard.writeText(document.getElementById('post').innerText).then(()=>this.textContent='Скопировано').catch(()=>this.textContent='Выдели текст выше и нажми Ctrl+C')">Скопировать для Discord</button></html>"""


def archive(root,d):
    if not d.get('finished') or not d.get('linked') or not d.get('book'):
        return None
    r=analyze(d)
    folder=Path(root)/'reports'
    folder.mkdir(exist_ok=True,parents=True)
    name=folder/(r['game']+'-'+str(int(r['start'])))
    for ext,text in [('.html',html(r)),('.json',json.dumps(r,ensure_ascii=False))]:
        with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=folder,delete=False) as tmp:
            tmp.write(text)
        os.replace(tmp.name,name.with_suffix(ext))
    return r


def history(page):
    import tkinter as tk
    from tkinter import ttk,messagebox,filedialog
    import shutil,webbrowser
    folder=page.owner_path.parent/'reports'
    win=tk.Toplevel(page)
    win.title('Эндуранс · Итоги')
    win.geometry('800x465')
    win.configure(bg=page.ui.UI_BG,padx=22,pady=20)
    win.transient(page.winfo_toplevel())
    page.label(win,'История эндурансов',17,bold=True).pack(anchor='w')
    page.label(win,'Отчёт сохраняется после финиша связанной гонки. Двойной щелчок открывает его в браузере.',10,page.ui.UI_DIM).pack(anchor='w',pady=8)
    grid=ttk.Treeview(win,columns=('Заезд','Позиция','Круги'),show='headings',selectmode='browse',style='Card.Treeview')
    for col,w in zip(grid['columns'],(475,130,70)):
        grid.heading(col,text=col,anchor='w')
        grid.column(col,width=w,anchor='w')
    grid.pack(fill='both',expand=True)
    items={}
    for path in sorted(folder.glob('*.json'),key=lambda f:f.name.rsplit('-',1)[-1],reverse=True):
        report=e.live_read(path)
        if not report or not path.with_suffix('.html').exists():
            continue
        try:
            row=grid.insert('','end',values=(report['title'],report['summary'][0][1],report['summary'][1][1]))
            items[row]=(path.with_suffix('.html'),report)
        except (IndexError,KeyError,TypeError):
            continue
    if not items:
        grid.insert('','end',values=('Здесь появится первая завершённая гонка',))
        return
    grid.selection_set(next(iter(items)))
    def action(kind):
        if not grid.selection():
            return
        path,r=items[grid.selection()[0]]
        if kind=='view':
            webbrowser.open(path.resolve().as_uri())
        elif kind=='copy':
            page.clipboard_clear()
            page.clipboard_append(r['discord'])
            copy.configure(text='Скопировано')
        else:
            target=filedialog.asksaveasfilename(parent=win,defaultextension='.html',initialfile=path.name,filetypes=[('HTML','*.html')])
            if target:
                try:
                    shutil.copyfile(path,target)
                except OSError as ex:
                    messagebox.showwarning('Итоги',str(ex),parent=win)
    grid.bind('<Double-1>',lambda ev:action('view'))
    grid.bind('<Return>',lambda ev:action('view'))
    ttk.Button(win,text='Открыть отчёт',command=lambda:action('view'),style='Launch.TButton').pack(side='left',pady=10)
    ttk.Button(win,text='Сохранить HTML',command=lambda:action('save')).pack(side='left',padx=8)
    copy=ttk.Button(win,text='Скопировать для Discord',command=lambda:action('copy'))
    copy.pack(side='right')
    grid.bind('<<TreeviewSelect>>',lambda ev:copy.configure(text='Скопировать для Discord'))

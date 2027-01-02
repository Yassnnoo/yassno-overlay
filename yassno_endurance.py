"""Local endurance schedule. The simulator clock and race controls are untouched."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import os
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

COLORS = ("#62c6ff","#ffc56a","#81dda9","#bda3ff","#ff8c9c","#53ddd7",
          "#ef95e9","#b4d877","#f89666","#91a8ff","#ecdc86","#a8c9d3")


def clock(seconds):
    m,s = divmod(max(0,int(seconds)),60)
    return f"{m//60:02}:{m%60:02}:{s:02}"


def duration(value):
    h,sep,m = value.strip().partition(":")
    if not h.isdecimal() or (sep and (not m.isdecimal() or len(m)!=2 or int(m)>59)):
        raise ValueError("Укажи длительность в часах или в формате ЧЧ:ММ.")
    return bounded(int(h)*60+int(m or 0),1,2880,"Длительность, мин")


def bounded(value,lo,hi,title):
    if not str(value).strip().isdecimal() or not lo<=int(value)<=hi:
        raise ValueError(f"{title} · от {lo} до {hi}")
    return int(value)


def default_plan():
    start = datetime.now().replace(minute=0,second=0,microsecond=0)+timedelta(hours=1)
    return dict(start=int(start.timestamp()),minutes=360,count=3,block=2,stint=55,pit=60,
                names=[f"Пилот {i+1}" for i in range(len(COLORS))],edits={})


def schedule(p):
    end = p["minutes"]*60
    result = []
    t = 0
    while t<end:
        i = len(result)
        edit = p["edits"].get(str(i),{})
        pilot = edit.get("pilot",(i//p["block"])%p["count"])
        stint = edit.get("stint",p["stint"])
        pit = edit.get("pit",p["pit"])
        if not (0<=pilot<p["count"] and 1<=stint<=720 and 0<=pit<=3600):
            raise ValueError("Проверь настройки отрезка.")
        stop = min(end,t+stint*60)
        leave = min(end,stop+pit)
        result.append((pilot,t,stop,leave))
        t = leave
    return result


def phase(rows,elapsed):
    if elapsed<0:
        return -1,"До старта",-elapsed
    for i,(_,start,stop,leave) in enumerate(rows):
        if elapsed<stop:
            return i,"На трассе",stop-elapsed
        if elapsed<leave:
            return i,"На пит-стопе",leave-elapsed
    return len(rows),"Финиш",0


def stamp(start,delta,seconds=False):
    dt = datetime.fromtimestamp(start+delta)
    days = (dt.date()-datetime.fromtimestamp(start).date()).days
    return dt.strftime("%H:%M:%S" if seconds or dt.second else "%H:%M")+(f" +{days}" if days else "")


def guest_file(path):
    return path.with_name("guest-"+path.name)


def active_plan(path):
    guest=guest_file(path)
    return guest if guest.is_file() else path


def read_plan(path):
    if not path.exists():
        return default_plan()
    p=json.loads(path.read_text("utf8"))
    if type(p["start"]) is not int or not isinstance(p["names"],list) or not isinstance(p["edits"],dict):
        raise ValueError("Неверный формат плана")
    datetime.fromtimestamp(p["start"])
    for k,hi in (("count",12),("block",24),("minutes",2880),("stint",720),("pit",3600)):
        bounded(p[k],int(k!="pit"),hi,k)
        if type(p[k]) is not int:
            raise ValueError(k)
    if len(p["names"])!=12 or not all(isinstance(s,str) and s.strip() for s in p["names"]):
        raise ValueError("Состав")
    for k,item in p["edits"].items():
        if not k.isdecimal() or not isinstance(item,dict) or any(type(v) is not int for v in item.values()):
            raise ValueError("Стинт")
    schedule(p)
    return p


def save_plan(path,p):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(p,ensure_ascii=False,indent=2),"utf8")
    os.replace(tmp,path)


def live_file(root,game):
    return Path(root)/f"live-{game}.json"


def live_read(path):
    try:
        d=json.loads(path.read_bytes())
        return d if isinstance(d,dict) else {}
    except (ValueError,OSError):
        return {}


def active_games(root,games,now):
    found=[]
    for g in games:
        live=live_read(live_file(root,g))
        if now-6<=live.get("updated",0)<=now+1 and not live.get("finished"):
            found.append(g)
    return found


def snapshot(frame,me,estimate=None):
    """No synthetic tyre temperatures. iRacing carcass channels may be old."""
    def val(x,mult=1,zero=False):
        if type(x) in (float,int) and (0<=x if zero else 0<x) and x<10000:
            return round(x*mult,2)
    ir=frame.get("game")=="iracing"
    wheels=[]
    for j,w in enumerate((me.get("wheels") or [])[:4]):
        measured=val(w.get("wear"),100,True) if w.get("wear_known",True) else None
        pct=(estimate or {}).get("pct") or []
        wheels.append(dict(wear=measured,estimate=val(pct[j],1,True) if ir and j<len(pct) else None,
                           temp=val(w.get("temp")),pressure=val(w.get("press"),.01),
                           brake=val(w.get("brake")),last=ir and not w.get("live_surface")))
    aero=frame.get("aero") or {}
    def degrees(x):
        return round(x,1) if type(x) in (int,float) and -60<=x<=100 else None
    return dict(weather=weather_text(frame),ir=ir,sets=me.get("ir_sets"),metres=me.get("ir_tyre_m"),
                damage=bool(aero.get("damage") or aero.get("wheel_damage")),
                puncture=bool(aero.get("puncture") or any(w.get("puncture") for w in me.get("wheels") or [])),
                driver=str(me.get("driver") or "")[:64],wheels=wheels,
                fuel=val(me.get("fuel"),1,bool(me.get("has_tel") and me.get("fuel_cap"))),
                energy=val(me.get("ve"),100) if frame.get("game")=="lmu" else None,
                air=degrees(frame.get("air")),track=degrees(frame.get("track_temp")),
                rain=val(frame.get("rain"),100,True) if frame.get("rain_known",frame.get("weather_valid",True)) else None,
                rank=val(me.get("place")),compound=me.get("ir_tyre_name") or " / ".join(dict.fromkeys(str(x) for x in (me.get("front"),me.get("rear")) if x)))


PIT_COLUMNS=["Пит · круг","Резина · ПЛ / ПП / ЗЛ / ЗП, %","Погода","Воздух °C","Асфальт °C","Инки, x"]


def weather_text(frame):
    rain=frame.get("rain") if frame.get("rain_known",frame.get("weather_valid",True)) else None
    fog=frame.get("fog")
    sky=frame.get("skies")
    result=[]
    if isinstance(rain,(int,float)) and 0<rain<=1:
        result.append("Дождь")
    if isinstance(fog,(int,float)) and .05<=fog<=1:
        result.append("Туман")
    if not result:
        if sky in (0,1,2,3):
            return ("Ясно","Малооблачно","Облачно","Пасмурно")[sky]
        if rain==0:
            return "Без осадков"
    return " · ".join(result) or "—"


def incident_counter(me):
    for k in ("ir_team_incidents","ir_incidents","incident_points"):
        if k=="ir_incidents" and not me.get("ir_incidents_known",True):
            continue
        v=me.get(k)
        if type(v) is int and v>=0:
            return [k,v]
    return None


def tyre_report(v):
    a,b=v["before"],v.get("after",{})
    ir=a.get("ir",False)
    def value(s,k,i):
        values=s.get(k) or []
        if i<len(values) and isinstance(values[i],(float,int)) and values[i]>=0:
            return values[i]
    def wheel(s,i):
        return (s.get("wheels",[])+[{}]*4)[i]
    changed=[]
    pct=[]
    for i in range(4):
        old,new=wheel(a,i),wheel(b,i)
        x,y=old.get("wear"),new.get("wear")
        was,now=value(a,"sets",i),value(b,"sets",i)
        dist,left=value(a,"metres",i),value(b,"metres",i)
        flag=None
        if b:
            if was is not None and now is not None and now>was:
                flag=True
            elif dist is not None and left is not None and dist>=500:
                if left<=500 and dist-left>=500:
                    flag=True
                elif left>=dist:
                    flag=False
            if flag is None and not ir and x is not None and y is not None:
                if y-x>1:
                    flag=True
                elif x<99 and y<=x+.1:
                    flag=False
            if flag is None and ir and was is not None and was>0 and now==was:
                flag=False
        changed.append(flag)
        if ir:
            # Only a fresh pit measurement can replace the pre-stop estimate.
            fresh=next((wear for wear in (wheel(v.get("box") or {},i).get("wear"),y)
                        if wear is not None and wear!=x and (wear<99.9 or flag is False)),None)
            if fresh is None:
                estimate=old.get("estimate")
                pct.append("≈"+str(round(estimate)) if estimate is not None else "—")
            else:
                pct.append(str(round(fresh)))
        else:
            pct.append(str(round(x)) if x is not None else "—")
    idx=tuple(i for i,vv in enumerate(changed) if vv)
    if not b:
        label="На пите"
    elif idx:
        label={(0,1,2,3):"Все",(0,1):"Передние",(2,3):"Задние"}.get(idx,
              " + ".join(("ПЛ","ПП","ЗЛ","ЗП")[i] for i in idx))
        if None in changed:
            label+="*"
    elif a.get("compound") and b.get("compound") and a["compound"]!=b["compound"]:
        label="Смена состава"
    elif all(x is False for x in changed):
        label="Без замены"
    else:
        label="Смена ?"
    return label+" · "+" / ".join(pct)+" %"


def pit_summary(i,v):
    a=v["before"]
    def show(k):
        return a[k] if a.get(k) is not None else "—"
    return [f"{i} · {v['lap']}",tyre_report(v),show("weather"),show("air"),show("track"),
            v["incidents"] if v.get("incidents") is not None else "—"]




def schedule_stats(live):
    """Show the latest stop per scheduled driver slot, including repair stops."""
    index=live.get("missed",0)
    result={}
    visits=live.get("pits",[])
    for v in visits+([live["visit"]] if live.get("visit") else []):
        row=pit_summary(index+1,v)[1:]
        row[0]=row[0].removesuffix(" %").replace(" / ","/").replace("Без замены","Нет").replace("Смена состава","Состав")
        if row[0].count("≈")==4:
            label,values=row[0].split(" · ",1)
            row[0]=label+" · ≈"+values.replace("≈","")
        if index in result:
            prev=result[index][-1]
            row[-1]=prev+row[-1] if isinstance(prev,int) and isinstance(row[-1],int) else "—"
        result[index]=row
        if not v.get("extra"):
            index+=1
    return result


def classify_stop(p,d,v):
    """Compare with the pre-stop forecast. Evidence describes symptoms, not intent."""
    rows=adjusted(p,d)
    i=d.get("missed",0)+completed_stints(d)
    if i>=len(rows):
        return
    delta=v["entry"]-rows[i][2]
    window=max(60,min(300,(rows[i][2]-rows[i][1])//10))
    before,after=v["before"],v["after"]
    signals=[]
    if before.get("puncture"):
        signals.append("прокол")
    if before.get("damage"):
        signals.append("повреждения")
    rain=max(before.get("rain") or 0,after.get("rain") or 0)
    if rain>=1:
        signals.append("дождь")
    if before.get("compound") and before["compound"]!=after.get("compound") and after.get("compound"):
        signals.append("смена состава")
    if v["stopped"]>max(90,2*(rows[i][3]-rows[i][2])):
        signals.append("долгая стоянка")
    early=delta < -window
    v.update(delta=delta,unplanned=early or delta>window or i==len(rows)-1,
             reason=", ".join(signals),planned=rows[i][2])
    if early and before["driver"] and before["driver"]==after["driver"]:
        # An extra repair stop does not consume another driver's scheduled slot.
        v["extra"]=True
        refuel=(after.get("fuel") or 0)-(before.get("fuel") or 0)>3
        v["resume"]=0 if refuel else rows[i][2]


def stop_label(v):
    if "delta" not in v:
        return "Пит-стоп"
    diff=v["delta"]
    label="Вне плана" if v["unplanned"] else "По плану"
    if abs(diff)>=5:
        label+=(" · раньше " if diff<0 else " · позже ")+clock(abs(diff))
    if v.get("estimated_exit"):
        label+=" · выезд ≈"
    return label+(" · "+v["reason"] if v.get("reason") else "")


def completed_stints(d):
    return sum(not v.get("extra") for v in d.get("pits",[]))


def adjusted(plan,live):
    """Anchor past stints to actual lane entry/exit. Future times remain estimates."""
    if not live:
        return schedule(plan)
    end=live["length"]
    visits=[None]*live.get("missed",0)
    extra={}
    for v in live.get("pits",[]):
        if v.get("extra"):
            extra[len(visits)]=v
        else:
            visits.append(v)
    out=[]
    t=0
    while t<end:
        i=len(out)
        k=i
        edit=plan["edits"].get(str(k),{})
        pilot=edit.get("pilot",(k//plan["block"])%plan["count"])
        actual=visits[i] if i<len(visits) else None
        if actual:
            stop=max(t,min(end,actual["entry"]))
            leave=min(end,actual["exit"])
        else:
            stop=min(end,t+60*edit.get("stint",plan["stint"]))
            if i in extra:
                v=extra[i]
                stop=min(end,v["resume"] if v["resume"]>v["exit"]+60 else v["exit"]+stop-t)
            leave=min(end,stop+edit.get("pit",plan["pit"]))
        if leave<=t:
            break
        out.append((pilot,t,stop,leave))
        t=leave
    return out


class RaceSync:
    """One writer in the overlay. Only a saved, matching race plan is armed."""
    def __init__(self,root):
        self.root=Path(root)
        self.key=None
        self.next_poll=0
        self.next_write=0
        self.notice=None
        self.plan=None
        self.visit=None
        self.data={}
        self.last=None
        self.was_out=False

    def update(self,frame,now,estimate=None):
        if now<self.next_poll:
            return
        self.next_poll=now+.25
        if not frame or frame.get("kind")!="RACE" or frame.get("in_realtime") is False or frame.get("track")=="DEMO TRACK":
            self.notice=None
            return
        game=frame.get("game")
        if game not in ("lmu","rf2","iracing"):
            return
        me=next((x for x in frame.get("cars",()) if x.get("player")),None)
        if not me:
            return
        phase_id=frame.get("game_phase")
        if phase_id not in (5,6,7,8,9) and not me.get("finish"):
            if phase_id in (2,3,4):
                self.grid=(game,frame.get("track"),frame.get("session_start"),now)
            return
        elapsed=frame.get("elapsed")
        if not isinstance(elapsed,(int,float)) or not 0<=elapsed<=360000:
            return
        key=[game,frame.get("track"),str(frame.get("track_config")),str(frame.get("session_start")),
             str(frame.get("event_id")),str(frame.get("session_type"))]
        path=live_file(self.root,game)
        grid=getattr(self,"grid",None)
        green=bool(grid and grid[:3]==(game,frame.get("track"),frame.get("session_start"))
                   and 0<=now-grid[3]<=5 and phase_id in (5,6) and not me.get("finish"))
        self.grid=None
        raw=elapsed
        new=(self.key!=key or self.last is not None and raw-self.data.get("origin",0)<self.last-3 or
             self.data.get("finished") and frame.get("game_phase")==5 and not me.get("finish"))
        if new:
            old=live_read(path)
            resume=(self.key is None and old.get("key")==key and now-old.get("updated",0)<180
                    and abs(old.get("elapsed",0)+old.get("origin",0)-raw)<180 and not old.get("finished") and not green)
            self.key=key
            origin=raw if green else 0
            self.data=old if resume else dict(key=key,pits=[],warned=[],origin=origin,start=round(now-raw+origin))
            self.visit=self.notice=self.last=None
            self.approach=None
            self.was_out=False
            self.next_write=0
        d=self.data
        elapsed=max(0,raw-d.get("origin",0))
        if now>=self.next_write:
            try:
                file=active_plan(self.root/(game+".json"))
                self.plan=read_plan(file) if file.is_file() else None
            except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
                self.plan=None
        p=self.plan
        end=frame.get("end_et") or 0
        if d.get("origin") and (not p or abs(end-d["origin"]-p["minutes"]*60)<abs(end-p["minutes"]*60)):
            end=max(0,end-d["origin"])
        timed=0<end<=172800 and end>=elapsed and not (0<(frame.get("max_laps") or 0)<100000 and end>100000)
        length=round(end) if timed else p["minutes"]*60 if p else 0
        linked=bool(p and p.get("sync",True) and (abs(d["start"]-p["start"])<=3600 or
                    p.get("bind")==d["start"]) and (not timed or abs(end-p["minutes"]*60)<=300 or p.get("bind")==d["start"]))
        finished=bool(me.get("finish") or frame.get("game_phase") in (7,8,9))
        if linked and "missed" not in d:
            predicted=phase(schedule(p),elapsed)[0]
            d["missed"]=max(0,min(int(me.get("pitstops") or 0),predicted))
        was_finished=d.get('finished',False)
        if finished and not d.get("finished"):
            self.next_write=0
        d.update(updated=now,elapsed=int(elapsed),length=length,linked=linked,finished=finished,timed=timed,
                 driver=str(me.get("driver") or "")[:64] if linked else "")
        if linked and not was_finished and not frame.get("teammate_driving"):
            import yassno_endurance_report as report
            report.sample(d,p,frame,me,estimate)
            if finished:
                d['sample']=dict(snapshot(frame,me,estimate),laps=int(me.get("laps") or 0),last=me.get('last'))
        d["observer"]=bool(frame.get("teammate_driving"))
        d["garage"]=bool(me.get("garage"))
        d["lane"]=bool(me.get("in_pits"))
        if self.last is None or elapsed-self.last>4 or me.get("garage") or now-getattr(self,"seen",now)>5:
            self.visit=None
            self.was_out=False
        step=max(0,elapsed-self.last) if self.last is not None else 0
        self.last=elapsed
        self.seen=now
        if linked and not finished and not me.get("garage"):
            lane=bool(me.get("in_pits"))
            laps=int(me.get("laps") or 0)
            last=me.get("last") or 0
            if d["driver"] and not lane and 0<step<=4:
                crew=d.setdefault("crew",{})
                rec=crew.setdefault(d["driver"],dict(time=0,laps=0,total=0,n=0))
                rec["time"]+=step
                if laps==d.get("lap_count",laps)+1:
                    rec["laps"]+=1
                    if 0<last<3600 and not me.get("lap_invalid"):
                        rec["total"]+=last
                        rec["n"]+=1
            counter=incident_counter(me)
            if "inc_base" not in d:
                d["inc_base"]=counter if elapsed<=5 or laps==0 and elapsed<60 else None
            initial=d["inc_base"]
            if counter and initial and (counter[0]!=initial[0] or counter[1]<initial[1]):
                d["inc_base"]=initial=None
            d["lap_count"]=laps
            if not lane and estimate:
                self.approach=(now,estimate)
            if lane and self.was_out and not self.visit:
                self.next_write=0
                self.visit=dict(entry=int(elapsed),lap=int(me.get("laps") or 0)+1,
                                before=snapshot(frame,me,estimate or (self.approach[1] if self.approach and now-self.approach[0]<5 else None)),stopped=0,
                                incidents=counter[1]-initial[1] if counter and initial else None)
            if lane and self.visit:
                if me.get("speed") is not None and me["speed"]<1 and me.get("has_tel"):
                    self.visit["stopped"]+=min(1,step)
                    if self.visit.get("box") is None or now>=self.next_write:
                        self.visit["box"]=snapshot(frame,me,estimate)
            elif not lane:
                self.was_out=True
                if self.visit:
                    v,self.visit=self.visit,None
                    if v["stopped"]>=2 and elapsed-v["entry"]>=3:
                        v.update(exit=int(elapsed),after=snapshot(frame,me,estimate),stopped=round(v["stopped"],1))
                        self.approach=None
                        d["inc_base"]=counter
                        classify_stop(p,d,v)
                        d["pits"].append(v)
                        self.next_write=0
            if now>=self.next_write:
                d["sample"]=dict(snapshot(frame,me,estimate),laps=laps,last=round(last,3) if last>0 else None)
            d["visit"]=self.visit
            if lane or frame.get("teammate_driving"):
                self.notice=None
            elif now>=self.next_write:
                self.check_swap(p,d)
        else:
            self.notice=self.visit=None
            d["visit"]=None
        if now>=self.next_write:
            self.next_write=now+2
            save_plan(path,d)
            if linked and finished and d.get('book') and not d.get('archived'):
                import yassno_endurance_report as report
                report.archive(self.root,d)
                d['archived']=True
            if linked and d["pits"]:
                history=self.root/f"pits-{game}.json"
                sig=(d["start"],len(d["pits"]))
                if sig!=getattr(self,"saved",None):
                    save_plan(history,d)
                    self.saved=sig

    def check_swap(self,p,d):
        rows=adjusted(p,d)
        i=completed_stints(d)+d.get("missed",0)
        if self.notice and self.notice[0]<d["elapsed"]:
            self.notice=None
        if i+1>=len(rows) or rows[i][0]==rows[i+1][0]:
            return
        left=rows[i][2]-d["elapsed"]
        for limit in (300,60):
            key=f"{i}-{limit}"
            if limit-12<=left<=limit and key not in d["warned"]:
                d["warned"].append(key)
                name=p["names"][rows[i+1][0]]
                self.notice=(d["elapsed"]+16,limit,name)

    def announce(self,radio,cfg,frame,now):
        if (not self.notice or not frame or frame.get("kind")!="RACE" or frame.get("teammate_driving")
                or frame.get("game_phase") not in (5,6) or frame.get("game")!=self.key[0] or frame.get("track")!=self.key[1]):
            return
        expires,limit,name=self.notice
        if (frame.get("elapsed") or 0)-self.data.get("origin",0)>expires or not cfg.get("radio_enabled") or not cfg.get("radio_cat_pit",True):
            self.notice=None
            return
        if (not radio.session or radio.muted or radio.caption or radio.player.busy or radio.pending or
                radio.contact.mode or not radio.timing.free or now<radio.until):
            return
        self.notice=None
        msg=f"Пит со сменой через {limit//60} мин · {name}"
        radio.caption=(4,"endurance.swap",msg)
        radio.current=None
        radio.until=now+5
        radio.gate=max(radio.gate,now+5)
        if not cfg.get("radio_text"):
            radio.player.play(cfg,"endurance."+str(limit))


def export_plan(plan,rows,game,live=None):
    """Export a static team schedule only, never raw telemetry or player IDs."""
    start=(live or {}).get("start",plan["start"])
    def date(t):
        return datetime.fromtimestamp(start+t).strftime("%d.%m.%Y %H:%M:%S")
    offset=(live or {}).get("missed",0)
    completed=completed_stints(live or {})
    result=[["Симулятор","Стинт","Пилот","Выезд (местное)","За рулём","Конец (местное)","Пит","Источник"]]
    for i,(driver,a,b,c) in enumerate(rows):
        result.append([game,str(i+1),plan["names"][driver],date(a),clock(b-a),date(b),clock(c-b),
                       "Пит зафиксирован" if offset<=i<offset+completed else "План"])
    return result


def share_file(path,table):
    import csv
    from html import escape
    path=Path(path)
    if path.suffix.lower()==".csv":
        with path.open("w",encoding="utf-8-sig",newline="") as out:
            writer=csv.writer(out,delimiter=";")
            for row in table:
                writer.writerow(["'"+s if s.lstrip().startswith(("=","+","-","@")) else s for s in row])
        return
    body=[]
    for i,row in enumerate(table):
        tag="td" if i else "th"
        body.append("<tr>"+"".join(f"<{tag}>{escape(s)}</{tag}>" for s in row)+"</tr>")
    path.write_text("""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Yassno · Эндуранс</title>
<style>body{background:#121920;color:#edfafc;font:16px system-ui;margin:4vw}h1,th{color:#c6ed76}
table{width:100%;border-collapse:collapse;white-space:nowrap}td,th{padding:10px;text-align:left}
tr:nth-child(even){background:#1c2933}th{position:sticky;top:0;background:#121920}
@media print{body,th,h1{color:black;background:white}}</style>
<h1>Yassno / Эндуранс</h1><p>Время на компьютере организатора. Состав по плану. Снимок расписания без автообновления.</p><table>"""
                    +"".join(body)+"</table></html>","utf8")


def pit_details(pit):
    def fmt(x,unit="",digits=1):
        return f"{x:.{digits}f}{unit}" if x is not None else "—"
    def cell(data,k):
        if not data:
            return "—"
        if k=="fuel": return fmt(data.get(k)," л")
        if k=="energy" or k=="rain": return fmt(data.get(k),"%")
        if k in ("air","track"): return fmt(data.get(k)," °C")
        if k=="rank": return fmt(data.get(k),"",0)
        return data.get(k) or "—"
    columns=[pit.get(k) or {} for k in ("before","box","after")]
    rows=[["План",stop_label(pit),"",""]] if "delta" in pit else []
    rows.append(["Погода",*(s.get("weather","—") for s in columns)])
    rows.append(["Инки за стинт",pit.get("incidents") if pit.get("incidents") is not None else "—","",""])
    for title,k in (("Пилот","driver"),("Позиция","rank"),("Топливо","fuel"),("Энергия","energy"),
                    ("Состав шин","compound"),("Трасса","track"),("Воздух","air"),("Дождь","rain")):
        values=[cell(c,k) for c in columns]
        if k=="fuel" or any(v!="—" for v in values):
            rows.append([title,*values])
    for i,pos in enumerate(("ПЛ","ПП","ЗЛ","ЗП")):
        wheels=[(col.get("wheels",[])+[{}]*4)[i] for col in columns]
        for k,title,unit,digits in (("wear","Остаток","%",1),("estimate","Расчёт","%",1),
                                  ("temp","Температура"," °C",1),("pressure","Давление"," бар",2),("brake","Тормоз"," °C",0)):
            values=[fmt(w.get(k),unit,digits)+(" *" if w.get("last") and k=="temp" and w.get(k) else "") for w in wheels]
            if any(v!="—" for v in values):
                rows.append([pos+"   "+title,*values])
    return rows


class EndurancePage(tk.Frame):
    def __init__(self,parent,app,ui):
        super().__init__(parent,bg=ui.UI_BG)
        self.app,self.ui=app,ui
        self.job=None
        self.bind("<Unmap>",self.pause)
        self.bind("<Map>",lambda e:self.tick() if hasattr(self,"rows") else None)
        self.now=time.time

    def pause(self,event=None):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job=None

    def label(self,parent,text,size=10,color=None,bold=False,**kw):
        ui=self.ui
        return tk.Label(parent,text=text,font=("Segoe UI Semibold" if bold else "Segoe UI",size),
                        bg=parent.cget("bg"),fg=color or ui.UI_FG,bd=0,padx=0,pady=0,anchor="w",**kw)

    def panel(self,parent):
        ui=self.ui
        return tk.Frame(parent,bg=ui.UI_PANEL,padx=14,pady=10,highlightthickness=1,
                        highlightbackground=ui.UI_BORDER)

    def rebuild(self):
        self.pause()
        for w in self.winfo_children():
            w.destroy()
        ui=self.ui
        self.live={}
        self.live_key=None
        self.game=self.app.selected
        self.owner_path=Path(ui.HERE)/"endurance"/(self.game+".json")
        self.path=active_plan(self.owner_path)
        try:
            self.plan=read_plan(self.path)
        except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
            self.plan=default_plan()
            messagebox.showwarning("Эндуранс","Не удалось прочитать план. Открыт новый пример.",parent=self)
        self.columnconfigure(0,weight=1)
        self.rowconfigure(4,weight=1)
        head=tk.Frame(self,bg=ui.UI_BG)
        head.grid(row=0,column=0,sticky="ew",pady=(0,10))
        self.label(head,"Эндуранс",21,bold=True).pack(side="left")
        self.label(head,ui.GAMES[self.game],11,ui.UI_DIM).pack(side="left",padx=16)
        ttk.Button(head,text="Старт сейчас",command=self.start_now).pack(side="right")
        ttk.Button(head,text="Поделиться",command=self.share).pack(side="right",padx=5)
        import yassno_team as team
        self.bridge=team.service(self.owner_path)
        self.cloud=ttk.Button(head,text="Google Таблицы",command=lambda:team.dialog(self))
        self.cloud.pack(side="right",padx=(5,0))
        from yassno_endurance_report import history
        self.results=ttk.Button(head,text="Итоги",command=lambda:history(self))
        self.results.pack(side="right",padx=(4,0))
        self.pitbutton=ttk.Button(head,text="Пит-стопы",command=self.show_pits)
        self.pitbutton.pack(side="right")
        self.wall=self.label(head,"",9,ui.UI_DIM)
        self.wall.pack(side="right",padx=14)
        settings=self.panel(self)
        settings.grid(row=1,column=0,sticky="ew")
        self.fields={}
        for i,(k,title,choices,w) in enumerate((
                ("minutes","Гонка, ч:мин",("01:00","02:00","03:00","04:00","06:00","08:00","10:00","12:00","24:00"),9),
                ("date","Дата старта",(),12),("time","Старт",(),9),
                ("count","Пилотов",range(1,13),6),("block","Стинтов подряд",range(1,9),6),
                ("stint","Стинт, мин",(30,40,45,50,55,60,65,70,75,90),7),
                ("pit","Пит, сек",(0,30,45,60,75,90,120,180),6))):
            settings.columnconfigure(i,weight=1)
            self.label(settings,title,9,ui.UI_DIM).grid(row=0,column=i,sticky="w")
            v=self.fields[k]=tk.StringVar(self)
            box=ttk.Combobox(settings,textvariable=v,values=list(choices),width=w) if choices else ttk.Entry(settings,textvariable=v,width=w)
            box.grid(row=1,column=i,sticky="ew",padx=(0,12),pady=(4,0))
            box.bind("<Return>",lambda e:self.apply())
        ttk.Button(settings,text="Рассчитать",style="Launch.TButton",command=self.apply).grid(row=0,column=7,rowspan=2,sticky="se")
        strip=tk.Frame(self,bg=ui.UI_BG)
        strip.grid(row=2,column=0,sticky="ew",pady=10)
        self.metrics=[]
        for i in range(4):
            strip.columnconfigure(i,weight=1,uniform="kpi")
            card=self.panel(strip)
            card.grid(row=0,column=i,sticky="ew",padx=(0,9 if i!=3 else 0))
            labels=[self.label(card,"",9,ui.UI_DIM),self.label(card,"",17,bold=True),self.label(card,"",9,ui.UI_DIM)]
            for w in labels:
                w.pack(fill="x")
            self.metrics.append(labels)
        self.line=tk.Canvas(self,height=77,highlightthickness=1,highlightbackground=ui.UI_BORDER,bg=ui.UI_PANEL,bd=0)
        self.line.grid(row=3,column=0,sticky="ew",pady=(0,10))
        self.line.bind("<Configure>",lambda e:self.timeline())
        self.line.bind("<Button-1>",self.locate)
        self.line.configure(cursor="hand2")
        body=tk.Frame(self,bg=ui.UI_BG)
        body.grid(row=4,column=0,sticky="nsew")
        body.columnconfigure(0,weight=1)
        body.rowconfigure(0,weight=1)
        left=self.panel(body)
        left.grid(row=0,column=0,sticky="nsew",padx=(0,10))
        actions=tk.Frame(left,bg=ui.UI_PANEL)
        actions.pack(fill="x",pady=(0,8))
        self.heading=self.label(actions,"Расписание",12,bold=True)
        self.heading.pack(side="left")
        if self.bridge.current_id:
            ttk.Button(actions,text="Журнал",command=lambda:team.team_view(self,5)).pack(side="right",padx=3)
        if self.bridge.guest:
            ttk.Button(actions,text="Данные команды",command=lambda:team.team_view(self)).pack(side="right")
        ttk.Button(actions,text="Изменить стинт",command=self.edit).pack(side="right")
        ttk.Button(actions,text="К текущему",command=self.follow).pack(side="right",padx=5)
        names=("№","Пилот","Начало","За рулём","Конец","Пит","Резина, %","Погода","Воздух °C","Асфальт °C","Инки","Статус")
        self.label(left,"Данные последнего пита за стинт   ·   Остаток до замены (ПЛ / ПП / ЗЛ / ЗП)   ·   ≈ расчёт   ·   — нет данных",9,ui.UI_DIM).pack(fill="x",pady=(0,6))
        style=ttk.Style(self)
        style.configure("Schedule.Card.Treeview",rowheight=31)
        style.configure("Schedule.Card.Treeview.Heading",foreground=ui.UI_FG)
        self.table=tree=ttk.Treeview(left,columns=names,show="headings",style="Schedule.Card.Treeview",height=3,selectmode="browse")
        for k,w in zip(names,(44,165,60,67,56,48,192,87,74,83,44,90)):
            tree.heading(k,text=k,anchor="w")
            tree.column(k,width=w,minwidth=w,anchor="w")
        horizontal=ttk.Scrollbar(left,orient="horizontal",command=tree.xview)
        def scroll_x(first,last):
            horizontal.set(first,last)
            if float(first)>0 or float(last)<1:
                if not horizontal.winfo_manager():
                    horizontal.pack(side="bottom",fill="x",before=tree)
            elif horizontal.winfo_manager():
                horizontal.pack_forget()
        tree.configure(xscrollcommand=scroll_x)
        bar=ttk.Scrollbar(left,command=tree.yview)
        bar.pack(side="right",fill="y")
        tree.configure(yscrollcommand=bar.set)
        tree.pack(fill="both",expand=True)
        tree.tag_configure("live",background=ui.mix(ui.UI_PANEL,ui.UI_GREEN,.17),foreground=ui.UI_FG)
        tree.tag_configure("stripe",background=ui.mix(ui.UI_PANEL,ui.UI_FG,.035))
        self.cell_colors=int(tree.tk.call("info","patchlevel").split(".")[0])>=9
        light=sum(int(ui.UI_PANEL[i:i+2],16) for i in (1,3,5))>400
        for driver,color in enumerate(COLORS):
            ink=ui.mix(color,"#081825",.63) if light else color
            tree.tag_configure(f"pilot{driver}",foreground=ink,background=ui.mix(ui.UI_PANEL,color,.21 if light else .12),
                               font=("Segoe UI Semibold",10))
        tree.tag_configure("past",foreground=ui.UI_DIM)
        tree.bind("<Double-1>",lambda e:self.edit() if tree.identify_row(e.y) else None)
        tree.bind("<Return>",lambda e:self.edit())
        side=self.panel(body)
        side.grid(row=0,column=1,sticky="ns")
        sidehead=tk.Frame(side,bg=ui.UI_PANEL)
        sidehead.pack(fill="x",pady=(0,7))
        self.label(sidehead,"Экипаж",12,bold=True).pack(side="left")
        ttk.Button(sidehead,text="Имена",command=self.rename).pack(side="right")
        self.team=tk.Canvas(side,width=267,height=50,bg=ui.UI_PANEL,bd=0,highlightthickness=0)
        self.team.pack(fill="both",expand=True)
        self.team.bind("<Configure>",lambda e:self.draw_team())
        self.team.bind("<MouseWheel>",lambda e:self.team.yview_scroll(-1 if e.delta>0 else 1,"units"))
        for widget in (self.team,self.table):
            widget.bind('<ButtonPress-1>',self.start_drag,add='+')
            widget.bind('<ButtonRelease-1>',self.end_drag,add='+')
        self.team.configure(cursor="hand2")
        self.total=self.label(side,"",9,ui.UI_DIM)
        self.total.pack(fill="x",pady=(7,0))
        footer=tk.Frame(self,bg=ui.UI_BG)
        footer.grid(row=5,column=0,sticky="ew",pady=(7,0))
        self.sync=tk.BooleanVar(self,self.plan.get("sync",True))
        ttk.Checkbutton(footer,text="Синхронизация",variable=self.sync,command=self.toggle_sync).pack(side="left",padx=(0,10))
        self.link=ttk.Button(footer,text="Связать с гонкой",command=self.connect)
        self.note=self.label(footer,"",9,ui.UI_DIM)
        self.note.pack(side="left")
        ttk.Button(footer,text="Сбросить правки стинтов",command=self.reset).pack(side="right")
        if self.bridge.guest:
            for parent in (settings,head,sidehead,footer):
                for w in parent.winfo_children():
                    if isinstance(w,(ttk.Entry,ttk.Combobox)) or isinstance(w,ttk.Button) and w.cget('text') in ('Рассчитать','Старт сейчас','Имена','Сбросить правки стинтов'):
                        w.configure(state='disabled')
        self.refresh()

    def commit(self,p,keep_fields=False):
        try:
            schedule(p)
            import yassno_team as team
            with team.LOCK:
                if self.path!=active_plan(self.owner_path):
                    raise ValueError("Обновляется командный план.")
                if self.bridge.guest and any(p.get(k)!=self.plan.get(k) for k in set(p)|set(self.plan) if k not in ('sync','bind')):
                    raise ValueError("Расписание команды редактируется в Google Таблицах.")
                if self.bridge.current_id and self.path.exists() and read_plan(self.path)!=self.plan:
                    raise ValueError("Команда изменила план. Закрой редактор и повтори правку.")
                save_plan(self.path,p)
                if self.bridge.state and not self.bridge.guest and p["edits"]!=self.plan["edits"]:
                    lines=[]
                    for i in range(len(self.rows)):
                        a,b=team.settings(self.plan,i),team.settings(p,i)
                        for j,label in enumerate(("пилот","мин","пит")):
                            if a[j]!=b[j]:
                                lines.append(f"№{i+1} {label}: {a[j]} → {b[j]}")
                    if lines:
                        self.bridge.local_notes.append(", ".join(lines)[:1000])
            if self.bridge.state:
                self.bridge.wake.set()
        except (ValueError,OSError) as exc:
            messagebox.showerror("Эндуранс",str(exc),parent=self)
            return False
        draft={k:v.get() for k,v in self.fields.items()} if keep_fields else {}
        self.plan=p
        self.refresh()
        for k,value in draft.items():
            self.fields[k].set(value)
        return True

    def apply(self,now=False):
        f={k:v.get().strip() for k,v in self.fields.items()}
        try:
            if now:
                start=int(self.now())
            else:
                fmt="%d.%m.%Y %H:%M"+(":%S" if f["time"].count(":")==2 else "")
                dt=datetime.strptime(f["date"]+" "+f["time"],fmt)
                start=int(dt.timestamp())
                if datetime.fromtimestamp(start)!=dt:
                    raise ValueError
        except (ValueError,OverflowError,OSError):
            messagebox.showerror("Старт","Проверь местную дату ДД.ММ.ГГГГ и время ЧЧ:ММ.",parent=self)
            return
        try:
            p=dict(self.plan,start=start,minutes=duration(f["minutes"]),
                   count=bounded(f["count"],1,12,"Пилотов"),block=bounded(f["block"],1,24,"Стинтов подряд"),
                   stint=bounded(f["stint"],1,720,"Стинт, мин"),pit=bounded(f["pit"],0,3600,"Пит, сек"))
            if start!=self.plan["start"] or p["minutes"]!=self.plan["minutes"]:
                p.pop("bind",None)
            edits={k:v for k,v in p["edits"].items() if v.get("pilot",0)<p["count"]}
            p["edits"]=edits
            n=len(schedule(p))
            p["edits"]={k:v for k,v in edits.items() if int(k)<n}
            if len(p["edits"])!=len(self.plan["edits"]) and not messagebox.askyesno("Пересчёт",
                    "Некоторые правки больше не подходят новому составу или длине гонки. Убрать их?",parent=self):
                return
            self.commit(p)
        except ValueError as exc:
            messagebox.showerror("План гонки",str(exc),parent=self)

    def start_now(self):
        if self.elapsed>=0 and self.elapsed<self.plan["minutes"]*60:
            if not messagebox.askyesno("Старт сейчас","Гонка уже идёт по плану. Перенести старт на сейчас?",parent=self):
                return
        self.apply(True)

    def share(self):
        import yassno_team as team
        import webbrowser
        sid=self.bridge.current_id
        uri=team.invite_url(self.game,sid) if sid else ''
        win=tk.Toplevel(self)
        win.title("Приглашение в команду")
        win.transient(self.winfo_toplevel())
        win.configure(bg=self.ui.UI_PANEL,padx=22,pady=18)
        win.resizable(False,False)
        win.grab_set()
        self.label(win,"Эндуранс   ·   "+self.ui.GAMES[self.game],16,bold=True).pack(anchor="w")
        def create():
            win.destroy()
            team.dialog(self)
        if uri:
            url="https://docs.google.com/spreadsheets/d/"+sid+"/edit"
            shown=tk.StringVar(win)
            def copy(launcher=False):
                link=uri if launcher else url
                self.clipboard_clear()
                self.clipboard_append(link)
                shown.set(link)
                notice.configure(text="Приглашение для лаунчера скопировано" if launcher else "Ссылка Google скопирована · можно отправить команде")
                hint.configure(text=("Для пилотов с настроенным Yassno. Если ссылка не открывается, вставь её в «Эндуранс → Google Таблицы»." if launcher else
                    "В браузере нажми «Поделиться» и укажи почту пилотов. Читатель видит план, редактор может менять зелёные поля H–J. Сама ссылка прав не даёт."))
            notice=self.label(win,"",11,self.ui.UI_FG,bold=True)
            notice.pack(anchor="w",pady=(12,5))
            ttk.Entry(win,width=86,textvariable=shown,state="readonly").pack(fill="x")
            hint=self.label(win,"",10,self.ui.UI_DIM,wraplength=565,justify="left")
            hint.pack(anchor="w",pady=12)
            bar=tk.Frame(win,bg=self.ui.UI_PANEL)
            bar.pack(fill="x",pady=(0,10))
            ttk.Button(bar,text="Открыть в Google",command=lambda:webbrowser.open(url)).pack(side="left")
            ttk.Button(bar,text="Копировать ссылку Google",command=copy).pack(side="left",padx=6)
            ttk.Button(win,text="Приглашение в Yassno",command=lambda:copy(True)).pack(side="left")
            copy()
        else:
            self.label(win,"Для приглашения по ссылке подключи командную таблицу.",10,self.ui.UI_DIM).pack(anchor="w",pady=12)
            ttk.Button(win,text="Google Таблицы",command=create).pack(side="left")
        ttk.Button(win,text="Сохранить HTML / CSV",command=lambda:(win.destroy(),self.export_file())).pack(side="right")

    def export_file(self):
        path=filedialog.asksaveasfilename(parent=self,title="Сохранить расписание для команды",
             initialfile=f"Yassno-{self.game}-{datetime.fromtimestamp(self.start).date()}",
             defaultextension=".html",filetypes=[("Страница для команды","*.html"),("Таблица CSV","*.csv")])
        if not path:
            return
        try:
            share_file(path,export_plan(self.plan,self.rows,self.ui.GAMES[self.game],self.live))
            self.note.configure(text="Сохранено   ·   "+Path(path).name)
        except OSError as exc:
            messagebox.showerror("Расписание",str(exc),parent=self)

    def toggle_sync(self):
        p=dict(self.plan,sync=self.sync.get())
        p.pop("bind",None)
        if not self.commit(p,True):
            self.sync.set(self.plan.get("sync",True))

    def connect(self):
        d=live_read(live_file(self.path.parent,self.game))
        if self.now()-d.get("updated",0)>6 or d.get("finished"):
            messagebox.showinfo("Эндуранс","Жду гоночную телеметрию. Запусти оверлей и выйди на трассу.",parent=self)
            return
        p=dict(self.plan,sync=True,bind=d["start"])
        self.sync.set(True)
        self.commit(p,True)

    def show_pits(self):
        if self.bridge.guest or self.bridge.current_id and self.bridge.shared and self.bridge.shared.get("pits"):
            import yassno_team as team
            return team.team_view(self,2)
        d=live_read(live_file(self.path.parent,self.game))
        if not d.get("pits") and not d.get("visit"):
            d=live_read(self.path.parent/f"pits-{self.game}.json")
        if not d.get("pits") and not d.get("visit"):
            messagebox.showinfo("Пит-стопы","Во время синхронизированной гонки здесь появятся данные на въезде, в боксах и на выезде.",parent=self)
            return
        ui=self.ui
        game=self.game
        pitfile=live_file(self.path.parent,game)
        win=tk.Toplevel(self)
        win.title("Эндуранс · Пит-стопы")
        win.geometry("1010x750")
        win.minsize(630,430)
        win.configure(bg=ui.UI_BG,padx=16,pady=14)
        self.label(win,f"{ui.GAMES[self.game]}   /   {d['key'][1]}   ·   {datetime.fromtimestamp(d['start']):%d.%m %H:%M}",14,bold=True).pack(fill="x")
        summary=ttk.Treeview(win,columns=PIT_COLUMNS,show="headings",style="Card.Treeview",height=4)
        for c,w in zip(PIT_COLUMNS,(98,320,145,100,110,85)):
            summary.column(c,width=w,anchor="w")
            summary.heading(c,text=c,anchor="w")
        summary.pack(fill="x",pady=6)
        choice=ttk.Combobox(win,state="readonly")
        def select_pit(event):
            ids=summary.selection()
            if ids and int(ids[0])<len(choice["values"]):
                choice.current(int(ids[0]))
                render()
        summary.bind("<<TreeviewSelect>>",select_pit)
        choice.pack(fill="x",pady=8)
        note=self.label(win,"",10,ui.UI_DIM)
        note.pack(fill="x",pady=(0,8))
        self.label(win,"ПЛ / ПП / ЗЛ / ЗП — остаток до смены.  ≈ расчёт.  — нет данных.  * неполные данные или последний замер iRacing.\nВ iRacing остаток из игры может относиться к снятому комплекту. Расчёт приведён отдельно.",9,ui.UI_DIM).pack(side="bottom",fill="x",pady=6)
        cols=("Показатель","Въезд","В боксах","Выезд")
        table=ttk.Treeview(win,columns=cols,show="headings",style="Card.Treeview")
        for c in cols:
            table.column(c,width=150,anchor="w")
            table.heading(c,text=c,anchor="w")
        sb=ttk.Scrollbar(win,command=table.yview)
        sb.pack(side="right",fill="y")
        table.configure(yscrollcommand=sb.set)
        table.pack(fill="both",expand=True)
        def render(event=None):
            data=live_read(pitfile)
            if data.get("start")==d["start"] and data.get("key")==d["key"]:
                d.update(data)
            visits=d["pits"]+([d["visit"]] if d.get("visit") else [])
            if not visits:
                win.destroy()
                return
            for n,visit in enumerate(visits):
                values=pit_summary(n+1,visit)
                if summary.exists(str(n)):
                    summary.item(str(n),values=values)
                else:
                    summary.insert("","end",iid=str(n),values=values)
                    summary.see(str(n))
            idx=choice.current()
            choice.configure(values=[f"Пит {i+1}     ·     Круг {v['lap']}     ·     {stamp(d['start'],v['entry'],True)}"+
                                    ("     ·     на пит-лейне" if "exit" not in v else "") for i,v in enumerate(visits)])
            choice.current(idx if 0<=idx<len(visits) else len(visits)-1)
            p=visits[choice.current()]
            a=p["before"].get("fuel")
            b=p.get("after",{}).get("fuel")
            diff=f"   ·   Баланс топлива {b-a:+.1f} л" if a is not None and b is not None else ""
            note.configure(text=f"Пит-лейн  {clock(p.get('exit',d['elapsed'])-p['entry'])}   ·   Стоянка  {p['stopped']:.1f} с"+diff)
            y=table.yview()[0]
            table.delete(*table.get_children())
            for row in pit_details(p):
                table.insert("","end",values=row)
            if y:
                table.yview_moveto(y)
        choice.bind("<<ComboboxSelected>>",render)
        def follow_pit():
            render()
            if win.winfo_exists() and d.get("visit"):
                win.after(1500,follow_pit)
        follow_pit()

    def reset(self):
        if self.plan["edits"] and messagebox.askyesno("Стинты","Вернуть автоматическое расписание? Имена и старт сохранятся.",parent=self):
            self.commit(dict(self.plan,edits={}),True)

    def dialog(self,title,fields,accept,clear=None):
        win=tk.Toplevel(self)
        win.title(title)
        win.transient(self.winfo_toplevel())
        win.resizable(False,False)
        win.configure(bg=self.ui.UI_PANEL,padx=22,pady=16)
        self.label(win,title,14,bold=True).grid(row=0,column=0,columnspan=2,sticky="w",pady=(0,12))
        boxes=[]
        for j,(label,value,choices) in enumerate(fields,1):
            self.label(win,label,10,self.ui.UI_DIM).grid(row=j,column=0,sticky="w",padx=(0,14))
            if choices:
                box=ttk.Combobox(win,width=23,values=choices,state="readonly")
                box.current(value)
            else:
                box=ttk.Entry(win,width=25)
                box.insert(0,value)
            box.grid(row=j,column=1,pady=4)
            boxes.append(box)
        def submit(event=None):
            try:
                if accept(boxes):
                    win.destroy()
            except ValueError as exc:
                messagebox.showwarning(title,str(exc),parent=win)
        actions=tk.Frame(win,bg=self.ui.UI_PANEL)
        actions.grid(row=len(fields)+1,column=0,columnspan=2,pady=(15,0),sticky="ew")
        ttk.Button(actions,text="Сохранить",style="Launch.TButton",command=submit).pack(side="right")
        if clear:
            ttk.Button(actions,text="Вернуть авто",command=lambda:clear() and win.destroy()).pack(side="left")
        win.bind("<Return>",submit)
        win.bind("<Escape>",lambda e:win.destroy())
        win.update_idletasks()
        win.geometry(f"+{max(0,self.winfo_rootx()+(self.winfo_width()-win.winfo_reqwidth())//2)}+{max(0,self.winfo_rooty()+(self.winfo_height()-win.winfo_reqheight())//2)}")
        win.grab_set()
        boxes[0].focus_set()

    def rename(self):
        if self.bridge.guest:
            return self.open_guest()
        p=self.plan
        def save(boxes):
            names=[b.get().strip() for b in boxes]
            if any(not s or len(s)>24 for s in names) or len({s.casefold() for s in names})!=len(names):
                raise ValueError("Укажи разные имена длиной от 1 до 24 символов.")
            return self.commit(dict(p,names=names+p["names"][len(names):]),True)
        self.dialog("Состав экипажа",[(f"Пилот {i+1}",p["names"][i],None) for i in range(p["count"])],save)

    def open_guest(self):
        import webbrowser
        import yassno_team as team
        url='https://docs.google.com/spreadsheets/d/'+self.bridge.guest+'/edit'
        team.sheet_id(url)
        webbrowser.open(url)

    def assign(self,target,pilot,source=None):
        import yassno_team as team
        p=self.plan
        bridge=self.bridge
        current=self.rows[target][0]
        if current==pilot:
            return
        pairs=[(target,pilot)]
        if source is not None:
            pairs.append((source,current))
        if self.live and (self.live.get('finished') or any(
                i<=completed_stints(self.live)+self.live.get('missed',0) for i,_ in pairs)):
            return messagebox.showinfo('Эндуранс','Можно менять только будущие стинты.',parent=self)
        if bridge.guest:
            try:
                updates=[]
                for i,k in pairs:
                    base=team.editable_row(bridge.reader.snapshot,bridge.guest,i)
                    if list(base[:3])!=team.settings(p,i) or i in bridge.pending:
                        raise team.Issue('Обновляется расписание. Повтори через несколько секунд.')
                    updates.append((i,base,(p["names"][k],*base[1:3])))
                self.post_changes(*updates[0],updates[1] if source is not None else None)
            except team.Issue as exc:
                messagebox.showwarning('Обмен',str(exc),parent=self)
        else:
            edits=p['edits'].copy()
            for i,k in pairs:
                edits[str(i)]=dict(edits.get(str(i),{}),pilot=k)
            if self.commit(dict(p,edits=edits),True):
                self.choose(target)

    def start_drag(self,event):
        if event.widget is self.team:
            index=int(self.team.canvasy(event.y)//62)
            if index>=self.plan['count']:
                return
            source=None
        else:
            row=self.table.identify_row(event.y)
            if not row:
                return
            source=int(row)
            index=self.rows[source][0]
        self.drag=(source,index,event.x_root,event.y_root,self.plan)

    def end_drag(self,event):
        drag=getattr(self,'drag',None)
        self.drag=None
        if not drag:
            return
        source,index,x,y,p=drag
        if abs(x-event.x_root)+abs(y-event.y_root)<6:
            if source is None and not self.bridge.guest:
                self.rename()
            return
        table=self.table
        if self.plan!=p or not 0<=event.x_root-table.winfo_rootx()<table.winfo_width():
            return
        row=table.identify_row(event.y_root-table.winfo_rooty())
        if row and int(row)!=source:
            self.assign(int(row),index,source)

    def post_changes(self,i,base,changes,other=None):
        bridge=self.bridge
        if bridge.joining:
            messagebox.showinfo('Команда','Дождись завершения входа или сохранения.',parent=self)
            return False
        if not bridge.reader.editor and not messagebox.askokcancel("Редактирование команды",
                "Войди через Google с правами редактора. Разрешение позволяет читать, менять, "
                "создавать и удалять все доступные аккаунту таблицы. Лаунчер обновит расписание "
                "и журнал команды в подключённой таблице.",parent=self.grab_current() or self):
            return False
        sid=bridge.guest
        result=bridge.submit_stint(i,base,changes,other)
        def check():
            if self.bridge is not bridge or bridge.guest!=sid:
                return
            if not result:
                self.after(250,check)
            elif result[0]:
                messagebox.showwarning("Стинт "+str(i+1),result[0],parent=self)
            elif self.winfo_ismapped():
                self.tick()
                self.choose(i)
        self.after(250,check)
        return True



    def edit(self):
        selected=self.table.selection()
        i=int(selected[0]) if selected else self.focus_index()
        p=self.plan
        if self.bridge.guest:
            import yassno_team as team
            bridge=self.bridge
            if i in bridge.pending:
                return messagebox.showinfo("Команда","Правка уже в Google Таблицах. Обновляю расписание.",parent=self)
            if bridge.joining:
                return messagebox.showinfo("Команда","Дождись завершения входа или сохранения.",parent=self)
            try:
                base=team.editable_row(bridge.reader.snapshot,bridge.guest,i)
                names=p["names"][:p["count"]]
                if team.settings(p,i)!=list(base[:3]):
                    raise team.Issue("Расписание изменилось. Открой стинт заново.")
            except team.Issue as exc:
                return messagebox.showinfo("Команда",str(exc),parent=self)
            def submit(boxes):
                changes=(boxes[0].get(),bounded(boxes[1].get(),1,720,"Стинт, мин"),
                         bounded(boxes[2].get(),0,3600,"Пит, сек"))
                if changes==base[:3]:
                    return True
                return self.post_changes(i,base,changes)
            return self.dialog(f"Стинт {i+1} · Команда",[
                ("Пилот",names.index(base[0]),names),("Стинт, мин",base[1],None),
                ("Пит после, сек",base[2],None)],submit)
        if self.live and (self.live.get("finished") or i<=completed_stints(self.live)+self.live.get("missed",0)):
            return messagebox.showinfo("Команда","Можно менять только будущие стинты.",parent=self)
        pilot=self.rows[i][0]
        old=p["edits"].get(str(i),{})
        def change(edit=None):
            edits=dict(p["edits"])
            if edit:
                edits[str(i)]=edit
            else:
                edits.pop(str(i),None)
            result=self.commit(dict(p,edits=edits),True)
            if result:
                self.choose(i)
            return result
        def save(boxes):
            return change(dict(pilot=boxes[0].current(),stint=bounded(boxes[1].get(),1,720,"Стинт, мин"),
                               pit=bounded(boxes[2].get(),0,3600,"Пит, сек")))
        self.dialog(f"Стинт {i+1}   ·   {stamp(self.start,self.rows[i][1])}",[
            ("Пилот",pilot,p["names"][:p["count"]]),("Стинт, мин",old.get("stint",p["stint"]),None),
            ("Пит после, сек",old.get("pit",p["pit"]),None)],save,change if old else None)

    def refresh(self,restore=True,*,run_tick=True):
        p=self.plan
        self.start=self.live.get("start",p["start"])
        self.rows=adjusted(p,self.live)
        dt=datetime.fromtimestamp(p["start"])
        values=dict(p,date=dt.strftime("%d.%m.%Y"),time=dt.strftime("%H:%M:%S" if dt.second else "%H:%M"),
                    minutes=clock(p["minutes"]*60)[:5])
        for k,v in self.fields.items():
            if restore:
                v.set(values[k])
        self.heading.configure(text=f"Расписание   ·   {len(self.rows)}")
        self.note.configure(text=("План сохранён" if self.path.is_file() else "Пример · нажми «Рассчитать», чтобы сохранить")+
                            "     /     Время местное   ·   +1 следующий день   ·   * ручная правка")
        self.table.delete(*self.table.get_children())
        self.totals=[[0,0] for _ in range(p["count"])]
        pits=lost=0
        stats=schedule_stats(self.live)
        missing=("—",)*5
        for i,(driver,start,stop,leave) in enumerate(self.rows):
            self.totals[driver][0]+=stop-start
            self.totals[driver][1]+=1
            if leave>stop:
                pits+=1
                lost+=leave-stop
            mark=" *" if str(i) in p["edits"] else ""
            self.table.insert("","end",iid=str(i),values=(f"{i+1:02}"+mark,p["names"][driver],
                stamp(self.start,start),clock(stop-start),stamp(self.start,stop),
                clock(leave-stop)[3:] if 0<leave-stop<3600 else "1:00:00" if leave>stop else "—",*stats.get(i,missing),""))
            if self.cell_colors:
                self.table.tk.call(self.table,"tag","cell","add",f"pilot{driver}",(str(i),"Пилот"))
        self.total.configure(text=f"Пит-стопов   {pits}       В боксах   {clock(lost)}")
        self.active=None
        self.draw_team()
        if restore and run_tick:
            self.tick()

    def focus_index(self):
        return min(len(self.rows)-1,max(0,self.index))

    def follow(self):
        self.choose(self.focus_index())

    def choose(self,i):
        key=str(min(len(self.rows)-1,i))
        self.table.selection_set(key)
        self.table.focus(key)
        self.table.see(key)

    def locate(self,e):
        t=(e.x-16)/max(1,self.line.winfo_width()-32)*self.rows[-1][3]
        self.choose(next((i for i,row in enumerate(self.rows) if row[3]>t),len(self.rows)-1))

    def timeline(self):
        if not hasattr(self,"elapsed") or not hasattr(self,"line"):
            return
        c=self.line
        w=c.winfo_width()-32
        if w<10:
            return
        ui=self.ui
        c.delete("all")
        p=self.plan
        end=self.rows[-1][3]
        x=lambda t:16+round(w*t/end)
        for i,(driver,start,stop,leave) in enumerate(self.rows):
            a,b=x(start),x(stop)
            color=COLORS[driver]
            if leave<=self.elapsed:
                color=ui.mix(ui.UI_PANEL,color,.52)
            c.create_rectangle(a,27,max(a+1,b-2),51,fill=color,outline="")
            if b-a>35:
                name=p["names"][driver]
                text=name if len(name)*9<b-a-12 else str(i+1)
                c.create_text((a+b)//2,39,text=text,font=("Segoe UI Semibold",9),fill="#0b1821")
        ticks=min(8,max(1,end//3600))
        for i in range(ticks+1):
            t=round(end*i/ticks)
            c.create_text(x(t),63,text=stamp(self.start,t),anchor="w" if not i else "e" if i==ticks else "center",
                          font=("Segoe UI",9),fill=ui.UI_DIM)
        if 0<=self.elapsed<end:
            self.marker()
        else:
            c.create_text(16,12,text="СТИНТЫ   /   ВРЕМЯ СТАРТА И ФИНИША",anchor="w",font=("Segoe UI Semibold",8),fill=ui.UI_DIM)

    def marker(self):
        c,ui=self.line,self.ui
        c.delete("now")
        w=c.winfo_width()-32
        if w>10:
            a=16+round(w*self.elapsed/self.rows[-1][3])
            c.create_line(a,20,a,54,tags="now",width=2,fill=ui.UI_FG)
            c.create_polygon(a-5,20,a+5,20,a,26,tags="now",fill=ui.UI_FG)
            c.create_text(min(16+w-40,max(56,a)),11,tags="now",text="СЕЙЧАС",font=("Segoe UI Semibold",8),fill=ui.UI_FG)

    def draw_team(self):
        if not hasattr(self,"totals"):
            return
        ui=self.ui
        c=self.team
        c.delete("all")
        total=sum(v[0] for v in self.totals)
        for i,(seconds,n) in enumerate(self.totals):
            y=i*62
            color=COLORS[i]
            c.create_oval(1,y+7,10,y+16,fill=color,outline="")
            c.create_text(18,y+11,anchor="w",text=self.plan["names"][i][:19],fill=ui.UI_FG,font=("Segoe UI Semibold",10))
            c.create_text(265,y+11,anchor="e",text=clock(seconds),fill=ui.UI_FG,font=("Segoe UI Semibold",10))
            c.create_rectangle(1,y+28,265,y+33,fill=ui.UI_FIELD,outline="")
            if seconds:
                c.create_rectangle(1,y+28,1+264*seconds/total,y+33,fill=color,outline="")
            c.create_text(1,y+45,anchor="w",text=f"Стинтов   {n}",fill=ui.UI_DIM,font=("Segoe UI",9))
            c.create_text(265,y+45,anchor="e",text=f"{seconds/total:.1%}",fill=ui.UI_DIM,font=("Segoe UI",9))
        c.configure(scrollregion=(0,0,267,len(self.totals)*62))

    def tick(self):
        self.pause()
        if not self.grab_current() and active_plan(self.owner_path)!=self.path:
            self.rebuild()
            return
        if self.bridge.current_id:
            text=self.bridge.status
            self.cloud.configure(text=("Google · Пилот" if self.bridge.guest else "Google Таблицы")+("  ✓" if text.startswith("Синхр") else "  !"))
            if not self.grab_current():
                try:
                    current=read_plan(self.path)
                    if current!=self.plan:
                        self.plan=current
                        self.sync.set(current.get("sync",True))
                        self.refresh(restore=bool(self.bridge.guest),run_tick=False)
                except (OSError,ValueError,TypeError,KeyError):
                    pass
        else:
            self.cloud.configure(text="Google Таблицы")
        p=self.plan
        now=int(self.now())
        folder=self.path.parent
        live=live_read(live_file(folder,self.game))
        shared=self.bridge.shared
        remote=bool(shared and self.bridge.current_id and self.sync.get() and
                    (not live.get("linked") or shared["updated"]>=live.get("updated",0) or live.get("observer")))
        if remote:
            live=shared
        elif shared and live.get("linked") and self.bridge.current_id and not live.get("observer"):
            import yassno_team as team
            live=team.combine_live(live,shared,p)
        fresh=now-(30 if remote else 6)<=live.get("updated",0)<=now+1
        games=active_games(folder,self.ui.GAMES,now)
        if len(games)==1 and games[0]!=self.game and not getattr(self.app,"endurance_manual",False):
            self.app.selected=games[0]
            self.app.show_endurance()
            return
        hold=(not fresh and live.get("linked") and 0<now-live["updated"]<180
              and live.get("start")==self.live.get("start"))
        if remote and not fresh:
            hold=True
        synced=(fresh or hold) and live.get("linked") and self.sync.get() and live.get("length",0)>0
        self.live=live if synced else {}
        token=(self.live.get("start"),self.live.get("length"),len(self.live.get("pits",[])),
               (self.live.get("visit") or {}).get("entry"),self.live.get("missed",0))
        if getattr(self,"result_ready",None)!=bool(synced and live.get("finished")):
            self.result_ready=bool(synced and live.get("finished"))
            self.results.configure(style="Launch.TButton" if self.result_ready else "TButton")
        if token!=self.live_key:
            self.live_key=token
            self.refresh(False)
        pits=len(live.get("pits",[]))
        self.pitbutton.configure(text=f"Пит-стопы · {pits}" if pits else "Пит-стопы")
        pits=completed_stints(live)
        missed=live.get("missed",0) if synced else 0
        if fresh and not synced and not live.get("finished"):
            if not self.link.winfo_manager():
                self.link.pack(side="left",before=self.note,padx=(0,8))
        else:
            self.link.pack_forget()
        if hold and synced:
            info="Нет телеметрии · таймер приостановлен"
        elif synced:
            info="●  "+("Гонка завершена" if live["finished"] else "Данные команды" if remote else "Синхронизация с игрой") + "   ·   "+str(live["key"][1])[:28]
            if not live["timed"]:
                info+="   ·   финиш по плану"
        elif len(games)>1:
            info="Несколько сессий · выбери симулятор слева"
        elif fresh:
            info="Гонка найдена · проверь план"
        elif self.path.exists():
            info="Местное время   ·   "+("нет связи с гонкой" if live and live.get("linked") else "жду игру" if self.sync.get() else "автономный план")
        else:
            info="Пример   ·   нажми «Рассчитать», чтобы сохранить"
        if self.bridge.guest and self.bridge.edit_status:
            info=self.bridge.edit_status
        elif self.bridge.guest and self.bridge.pending:
            info="В Google Таблицах · обновляю план команды"
        elif self.bridge.alert and time.monotonic()<self.bridge.alert_until:
            info=self.bridge.alert
        elif not synced and not fresh:
            info="Перетащи пилота на стинт или строку на строку для обмена"
        self.note.configure(text=info,fg=self.ui.UI_GREEN if synced else self.ui.UI_DIM)
        self.elapsed=live["elapsed"] if synced else now-p["start"]
        if synced and remote and fresh:
            self.elapsed+=max(0,int(now-live["updated"]))
        if synced and live["finished"]:
            self.elapsed=self.rows[-1][3]
        self.index,status,remain=phase(self.rows,self.elapsed)
        if synced and not live["finished"] and self.elapsed<self.rows[-1][3]:
            self.index=min(pits+missed,len(self.rows)-1)
            cur=self.rows[self.index]
            status="На пит-лейне" if live.get("visit") else "На трассе"
            remain=max(0,(cur[3] if live.get("visit") else cur[2])-self.elapsed)
        i=self.focus_index()
        driver,start,stop,leave=self.rows[i]
        end=self.rows[-1][3]
        before=self.elapsed<0
        done=self.elapsed>=end
        pit=not done and self.elapsed>=stop
        if synced:
            pit=bool(live.get("visit")) and not done
        names=p["names"]
        ui=self.ui
        def metric(j,label,value,sub,color=None):
            title,main,foot=self.metrics[j]
            title.configure(text=label)
            main.configure(text=value,fg=color or ui.UI_FG)
            foot.configure(text=sub)
        self.wall.configure(text=datetime.fromtimestamp(now).strftime("Местное время   %H:%M:%S" if self.winfo_width()>1130 else "%H:%M:%S")+
                            "   /   Финиш   "+stamp(self.start,end,True))
        metric(0,"До старта" if before else "Финиш" if done else "До финиша",
               clock(remain if before else end-self.elapsed),"Старт   "+stamp(self.start,0,True) if before else
               "Пройдено   "+clock(min(end,self.elapsed)),ui.UI_FG if before or done else ui.UI_GREEN)
        metric(1,"Стартует" if before else "Финишировал" if done else "Пит-стоп" if pit else "По плану за рулём",
               names[driver],("В игре · "+live["driver"][:24]) if synced and live.get("driver") else f"Стинт {i+1} из {len(self.rows)}",COLORS[driver])
        nxt=next((x for x in self.rows[i+1:] if x[0]!=driver),None)
        if synced and not pit and not done and stop<=self.elapsed:
            metric(2,"Пит по плану",stamp(self.start,stop,True),"Ожидается въезд")
        elif done or (stop==end and not pit):
            metric(2,"Время финиша" if done else "Финиш",stamp(self.start,end,True),
                   "Гонка завершена" if done else "Без остановок")
        elif pit:
            if synced:
                metric(2,"На пит-лейне",clock(self.elapsed-live["visit"]["entry"]),"Стоянка   "+clock(live["visit"]["stopped"]))
            else:
                metric(2,"Выезд через" if leave<end else "До финиша",clock(remain),"В боксах   "+clock(leave-stop))
        else:
            title=("Первый пит" if before else "До пита") if leave>stop else ("Конец стинта" if before else "До конца стинта")
            metric(2,title,stamp(self.start,stop,True) if before else clock(remain),
                   "Пит   "+clock(leave-stop) if leave>stop else "Пит не учтён")
        if nxt:
            metric(3,"Следующая смена",names[nxt[0]],"Выезд   "+stamp(self.start,nxt[1],True),COLORS[nxt[0]])
        else:
            metric(3,"Пит-стопы",str(sum(b>a for _,_,a,b in self.rows)),
                   "Всего в боксах   "+clock(sum(b-a for _,_,a,b in self.rows)))
        pending=self.bridge.pending if self.bridge.guest else {}
        if self.active!=(self.index,status,tuple(pending)):
            self.active=self.index,status,tuple(pending)
            for j,row in enumerate(self.rows):
                tag="past" if j<self.index else "live" if j==self.index else "future"
                tags=[tag]
                if not self.cell_colors and tag=="future":
                    tags.append(f"pilot{row[0]}")
                elif j%2 and tag!="live":
                    tags.append("stripe")
                self.table.item(str(j),tags=tags)
                self.table.set(str(j),"Статус","Отправлен" if j in pending else "Факт" if synced and missed<=j<pits+missed else "Завершён" if tag=="past" else status if tag=="live" else "По плану")
            self.table.see(str(i))
            self.timeline()
        elif not before and not done:
            self.marker()
        if self.winfo_ismapped():
            self.job=self.after(1000-int(self.now()*1000)%1000,self.tick)

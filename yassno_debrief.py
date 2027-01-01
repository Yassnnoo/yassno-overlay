"""Session counters and on-demand race analysis."""
import math
from statistics import median, pstdev


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def sample(frame, me, data, cur, previous):
    """Sample in simulation seconds, discarding pauses, teleports and garage transitions."""
    t = frame.get("elapsed")
    if not number(t) or me.get("garage") or frame.get("teammate_driving"):
        return None
    pit = bool(me.get("in_pits"))
    yellow = (frame.get("yellow") or 0)>0 or frame.get("game_phase")==6 or me.get("local_yellow")
    if yellow:
        cur["yellow"] = True
    if me.get("off_track"):
        cur["off"] = True
    if previous:
        dt = t - previous[0]
        if 0 <= dt < .25 and pit == previous[1]:
            return previous
        if 0 < dt <= 1.5:
            if pit and not previous[1]:
                cur["entry"] = True
            if pit and previous[1]:
                cur["lane"] = cur.get("lane",0.) + dt
                if me.get("speed",99) < .5:
                    cur["stopped"] = cur.get("stopped",0.) + dt
            if not pit and not previous[1] and me.get("speed",0)>5 and not yellow:
                gap = me.get("gap_next")
                if number(gap) and gap>0 and not me.get("laps_next"):
                    cur["observed"] = cur.get("observed",0.) + dt
                    if gap<=1.0:
                        cur["close"] = cur.get("close",0.) + dt
    if (frame.get("game_phase") in (1,2,3,4) and not pit and not me.get("laps")
            and me.get("place",0)>0 and not me.get("finish")):
        data["grid_position"] = me["place"]
    if not pit and frame.get("game_phase") in (None,5) and me.get("place",0)>0 and me.get("speed",0)>5:
        data.setdefault("first_position",me["place"])
    return t,pit


WEEKEND_STAGES = {"PRACTICE":"Практика", "QUALIFYING":"Квалификация", "WARMUP":"Прогрев", "RACE":"Гонка"}


class WeekendTracker:
    """Track a continuous weekend, independently of lap recording and radio settings."""
    def __init__(self):
        self.stage = self.scope = self.meta = None
        self.last = self.ended = None

    def observe(self, frame, now):
        game,kind = frame.get("game"),frame.get("kind")
        if frame.get("test_event"):
            self.__init__()
            return {"mode":"test"}
        if kind not in WEEKEND_STAGES or frame.get("teammate_driving") or frame.get("track")=="DEMO TRACK":
            self.__init__()
            return
        me = next((c for c in frame.get("cars",()) if c.get("player")),None)
        if not me or not me.get("has_tel"):
            return
        stage = (game,frame.get("session_start"),kind,frame.get("session_type"),frame.get("event_id"),
                 frame.get("track"),frame.get("track_config"),me.get("driver"),me.get("model"),me.get("vehicle"),frame.get("startup_event"))
        if stage != self.stage:
            import uuid
            import yassno_intel as intel
            car = intel.car_layout(game,me)
            length = frame.get("track_len")
            if not car or not me.get("driver") or not frame.get("track") or not number(length) or length<=0:
                return
            scope = (game,frame["track"],frame.get("track_config") or "",round(length),car,me["driver"],frame.get("startup_event"))
            item = {"mode":"free" if kind=="PRACTICE" else "single"}
            if game=="iracing":
                event = frame.get("event_id")
                if frame.get("race_program") and event and event>0:
                    item.update(group=f"ir:{event}",mode="weekend",source="program",
                                series=frame.get("series_id"),stage=frame.get("event_stage"))
                elif kind=="PRACTICE" and frame.get("race_program"):
                    item["mode"] = "prep"
            elif game in ("rf2","lmu"):
                order = frame.get("session_type")
                linked = (self.meta and self.scope==scope and self.ended is not None
                          and 0<=now-self.ended<=120 and 0<=now-self.last<=10
                          and self.stage[2]!="RACE" and type(order) is int and type(self.stage[3]) is int
                          and 1<=self.stage[3]<order<=13 and 0<=frame.get("elapsed",999)<=90)
                if linked:
                    item.update(group=self.meta["group"],source="transition",
                                mode="prep" if kind=="PRACTICE" else "weekend",stage=order)
                else:
                    item.update(group=uuid.uuid4().hex,stage=order)
            self.stage,self.scope,self.meta = stage,scope,item
            self.ended = None
        self.last = now
        if self.ended is None and (frame.get("game_phase")==8 or me.get("finish")==1):
            self.ended = now
        return self.meta


def weekend_key(data):
    meta = data.get("weekend")
    if not isinstance(meta,dict) or not meta.get("group") or data.get("kind") not in WEEKEND_STAGES:
        return None
    if not data.get("driver") or not data.get("track") or not number(data.get("track_len")):
        return None
    from yassno_intel import car_layout
    game = data.get("game")
    car = car_layout(game,data)
    if game in ("rf2","lmu","iracing") and car and type(meta.get("group")) is str:
        return (game,str(meta["group"]),data["driver"],car,data["track"],data.get("track_config") or "",round(data["track_len"]))


def weekend_view(records, data):
    if not data or data.get("kind") not in (*WEEKEND_STAGES,"TEST"):
        return "",[]
    if data["kind"]=="TEST" or (isinstance(data.get("weekend"),dict) and data["weekend"].get("mode")=="test"):
        return "Свободный тест",[]
    key = weekend_key(data)
    stages = [(p,d) for p,d in records if weekend_key(d)==key] if key else []
    stages.sort(key=lambda pair:(pair[1]["weekend"].get("stage") if type(pair[1]["weekend"].get("stage")) is int else 0,str(pair[1].get("started",""))))
    modes = {d["weekend"].get("mode") for _,d in stages}
    if "weekend" in modes:
        return "Гоночный уикенд",stages
    if "prep" in modes or (isinstance(data.get("weekend"),dict) and data["weekend"].get("mode")=="prep"):
        return "Подготовка к гонке",stages
    if data["kind"]=="PRACTICE":
        return "Свободная тренировка" if data.get("weekend") else "Практика",[]
    return WEEKEND_STAGES[data["kind"]],[]


def weekend_rows(stages):
    from yassno_intel import lap_clock
    result = []
    for _,data in stages:
        clean = [r for r in data.get("laps") or [] if isinstance(r,dict) and number(r.get("time"))
                 and r["time"]>5 and not any(r.get(k) for k in ("invalid","off","pit","entry","partial","yellow"))]
        detail = [f'{len(clean)} чистых кр.']
        if clean:
            detail.append("лучший " + lap_clock(min(r["time"] for r in clean)))
        burns = [r["fuel_used"] for r in clean if number(r.get("fuel_used")) and r["fuel_used"]>0 and (r.get("lap") or 0)>1]
        if len(burns)>=3:
            detail.append(f'{median(burns):.2f} л/кр.')
        result.append((WEEKEND_STAGES[data["kind"]],"  ·  ".join(detail)))
    return result


def report(d):
    """Return sections of (title, [(label, value)]) for the player's race."""
    rows = {r["lap"]:r for r in d.get("laps",[]) if isinstance(r,dict)
            and type(r.get("lap")) is int and r["lap"]>0}
    if not rows:
        return [("Разбор гонки",[("Запись","Пока нет завершённых кругов.")])]
    nums = sorted(rows)
    def valid(r):
        return number(r.get("time")) and 0<r["time"]<7200
    def clean(n):
        r = rows.get(n,{})
        return n>1 and valid(r) and not any(r.get(k) for k in ("pit","entry","off","yellow","invalid","lane"))
    times = {n:rows[n]["time"] for n in nums if clean(n)}
    pace = median(times.values()) if times else None
    normal = {n:t for n,t in times.items() if .93*pace<=t<=1.07*pace}
    last = rows[nums[-1]]
    me = next((r for r in d.get("results",[]) if r.get("player")),{})
    first, pos = d.get("grid_position") or d.get("first_position"),d.get("finish_position") or me.get("pos")
    summary = [("Круги",f"{len(rows)} в записи  ·  {len(normal)} для сравнения")]
    if pos:
        summary.append(("Позиция",(f"P{first} → " if first else "")+f"P{pos}  ·  по записи"))
    tips = []
    sections = [("Итоги пилота",summary)]
    if len(normal)>=3:
        pace = median(normal.values())
        spread = pstdev(normal.values())
        summary.append(("Темп",f"{int(pace//60)}:{pace%60:06.3f}  ·  разброс σ {spread:.2f} с"))
        summary.append(("Стабильность",f"{sum(abs(t-pace)<=.005*pace for t in normal.values())/len(normal):.0%} кругов в пределах ±0,5% от медианы"))
        if spread>.009*pace:
            tips.append("Сначала стабилизируй темп. Сравни в телеметрии круги %d и %d." %
                        (min(normal,key=normal.get),max(normal,key=normal.get)))
    else:
        summary.append(("Темп","Нужно хотя бы три сопоставимых круга."))
    off = [str(n) for n in nums if rows[n].get("off")]
    slow = [str(n) for n,t in times.items() if t>pace*1.07]
    if off:
        summary.append(("Выезды за пределы трассы","Круги "+", ".join(off)))
    if slow:
        summary.append(("Медленнее темпа >7%","Круги "+", ".join(slow)))
    # Compare identical numbered laps, never fastest laps from different stints.
    rivals = []
    drivers = d.get("drivers") or {}
    for r in d.get("results",[]):
        if r.get("player") or not r.get("pos") or r.get("key")==me.get("key"):
            continue
        drv = drivers.get(str(r.get("key"))) or drivers.get(r.get("key")) or {}
        laps = {x[0]:x[1] for x in drv.get("laps",[]) if isinstance(x,list) and len(x)>=6
                and not x[5] and number(x[1]) and x[0] in normal and .85*pace<x[1]<1.15*pace}
        if len(laps)>=3:
            rivals.append((r,laps))
    compare = []
    if rivals:
        r,laps = min(rivals,key=lambda x:(x[0].get("cls")!=d.get("cls"),abs((pos or 1)-x[0]["pos"]),x[0]["pos"]))
        diff = {n:normal[n]-t for n,t in laps.items()}
        compare.append(("Соперник",f"P{r['pos']}  ·  {r.get('driver','')}  ·  {len(diff)} общих кругов"))
        delta = median(diff.values())
        compare.append(("Разница темпа",f"{delta:+.2f} с/круг  ·  минус в твою пользу"))
        for title,fn,sign in (("Лучший выигрыш",min,-1),("Главная потеря",max,1)):
            n = fn(diff,key=diff.get)
            if sign*diff[n]>.005:
                compare.append((title,f"Круг {n}  ·  {abs(diff[n]):.2f} с"))
        if max(diff.values())>.5:
            tips.append(f"Проверь круг {max(diff,key=diff.get)}. Здесь соперник отыграл {max(diff.values()):.2f} с.")
    sections.append(("Борьба за позицию",compare or [("Сравнение","Нет соперника с тремя общими кругами.")]))
    traffic = []
    observed = sum(rows[n].get("observed",0) for n in nums)
    if observed:
        close = sum(rows[n].get("close",0) for n in nums)
        traffic.append(("В пределах секунды",f"≈ {close:.1f} с  ·  интервал известен {observed:.0f} с"))
        held = [n for n in normal if rows[n].get("close",0)>=5]
        clear = [n for n in normal if rows[n].get("observed",0)>.8*normal[n] and rows[n].get("close",0)<1]
        clear = set(clear)
        loss = 0
        count = 0
        for n in held:
            ref = [normal[k] for k in range(n-5,n+6) if k in clear and not any(rows[j].get("pit") for j in range(min(k,n),max(k,n)) if j in rows)]
            if len(ref)>=2:
                loss += normal[n]-median(ref)
                count += 1
        if count:
            traffic.append(("Разница в трафике",f"≈ {loss:+.1f} с за {count} кр. относительно свободных кругов рядом. Влияние борьбы отдельно не измерено."))
            if loss>2:
                tips.append("В плотной группе темп падал. Перед питом проверь окно выезда в свободное пространство.")
        elif close:
            traffic.append(("Потери","Мало соседних свободных кругов для оценки."))
    sections.append(("Трафик",traffic or [("Интервалы","Нет записанных интервалов до машины впереди.")]))
    pits, runs, run = [], [], []
    for n in nums:
        row = rows[n]
        if row.get("pit") or row.get("entry") or row.get("lane"):
            if not pits or pits[-1][-1]+1!=n or row.get("entry"):
                pits.append([])
            pits[-1].append(n)
        if n not in normal or run and n!=run[-1]+1:
            if run:
                runs.append(run)
            run = []
        if n in normal:
            run.append(n)
    if run:
        runs.append(run)
    strategy = []
    for run in runs:
        if len(run)<6:
            continue
        change = median(normal[n] for n in run[-3:])-median(normal[n] for n in run[:3])
        strategy.append((f"Круги {run[0]}–{run[-1]}",f"Изменение темпа {change:+.2f} с/кр.  ·  последние три против первых трёх"))
        if change>1 and not any("конце отрезка" in t for t in tips):
            tips.append(f"В конце отрезка {run[0]}–{run[-1]} темп упал. Сравни выходы из поворотов и состояние шин.")
    scenarios = []
    for group in pits:
        n,end = group[0],group[-1]
        if not rows[n].get("entry") and (n==1 or d.get("debrief_version")):
            continue
        before = [normal[k] for k in range(n-3,n) if k in normal]
        after = [normal[k] for k in range(end+1,end+4) if k in normal]
        lane = sum(rows[k].get("lane",0) for k in group)
        stop = sum(rows[k].get("stopped",0) for k in group)
        desc = []
        if lane:
            desc.append(f"на пит-лейне ≈ {lane:.1f} с, стоял ≈ {stop:.1f} с")
        if len(before)>=2 and len(after)>=2 and all(valid(rows[k]) for k in group):
            extra = sum(rows[k]["time"] for k in group)-len(group)*median(before+after)
            desc.append(f"относительно обычных кругов ≈ {extra:+.1f} с")
        strategy.append((f"Пит · круг {n}", " · ".join(desc) or "Точное время в боксах неизвестно."))
        if len(before)==len(after)==3:
            delta = median(before)-median(after)
            fuel = rows[n-1].get("fuel_left")
            burn = [rows[k].get("fuel_used") for k in range(n-3,n)]
            text = f"На круг раньше ≈ {-delta:+.2f} с"
            if number(fuel) and all(number(b) and b>0 for b in burn) and fuel>2*median(burn):
                text += f"  ·  позже ≈ {delta:+.2f} с"
            else:
                text += "  ·  позже — запас топлива не подтверждён"
            scenarios.append((f"Пит · круг {n}",text))
    sections.append(("Стратегия и темп",strategy or [("Отрезки","Нет подтверждённых въездов или длинных серий.")]))
    if scenarios:
        scenarios.append(("Условия","Заменяем один круг темпом соседнего отрезка. Медиана трёх кругов с каждой стороны. Та же длительность пита, без прогноза трафика, погоды и правил дозаправки. Минус — быстрее."))
    sections.append(("Сдвиг пит-стопа",scenarios or [("Сценарий","Нужны три сопоставимых круга до и после пита.")]))
    resources = []
    burn = [rows[n]["fuel_used"] for n in normal if number(rows[n].get("fuel_used")) and rows[n]["fuel_used"]>0]
    fuel = last.get("fuel_left")
    if number(fuel):
        text = f"{fuel:.1f} л"
        if len(burn)>=3:
            avg = median(burn)
            text += f"  ·  ≈ {fuel/avg:.1f} кр. при {avg:.2f} л/кр."
            if fuel>2*avg and d.get("race_laps")==nums[-1]:
                tips.append("На финише осталось больше двух кругов топлива. Проверь запас при расчёте следующей заправки.")
        resources.append(("Остаток топлива",text))
    ir = d.get("game")=="iracing"
    tyres = last.get("estimated_pct") if ir else last.get("tyres")
    if tyres and len(tyres)==4 and all(number(t) and 0<=t<=(100 if ir else 1) for t in tyres) and (ir or all(last.get("wear_known") or [True])):
        i = tyres.index(min(tyres))
        resources.append(("Остаток шин",("≈ " if ir else "")+f"{tyres[i]*(1 if ir else 100):.0f}%  ·  "+["передняя левая","передняя правая","задняя левая","задняя правая"][i]))
    else:
        resources.append(("Остаток шин","Нет надёжных данных."))
    sections.append((f"Ресурсы · конец круга {nums[-1]}",resources))
    sections.insert(1,("Инженер",[(f"Фокус {i}",tip) for i,tip in enumerate(tips[:3],1)] or
                       [("Вывод","Явных повторяемых потерь по этой записи не видно.")]))
    ordered = [rows[n] for n in nums]
    details = race_focus(ordered)
    calls = call_review(d,ordered)
    if calls:
        sections.insert(1,("Советы и действия",calls))
    details.extend(plan_review(ordered,d.get("finish_code")==1))
    details.extend(style_rows(control_style(ordered)))
    if details:
        sections.insert(1,("План и пилотирование",details))
    sections.append(("Методика",[("Отбор","Без первого круга, питов, отмеченных вылетов и жёлтых флагов. Для темпа исключены отклонения более 7% от медианы. В старых записях часть отметок отсутствует.")]))
    fights = duel_rows(d)
    if fights:
        sections.insert(2,("Личные поединки",fights))
    forecast = forecast_rows(d)
    if forecast:
        sections.insert(2,("Прогноз → факт",forecast))
    return sections


PROGRESS_GROUPS = {"TEST":"Тренировки", "PRACTICE":"Тренировки", "QUALIFYING":"Квалификации",
                   "RACE":"Гонки", "WARMUP":"Разминки"}


def series_key(d):
    def norm(k):
        return " ".join(str(d.get(k) or "").casefold().split())
    game, group = d.get("game"), PROGRESS_GROUPS.get(d.get("kind"))
    length = d.get("track_len")
    model = norm("model") or (norm("cls"), norm("car"))
    if (game not in ("iracing","rf2","lmu") or not group or not norm("track") or
            not norm("driver") or not (norm("model") or norm("car")) or not number(length) or length<=0):
        return None
    return game,group,norm("driver"),norm("track"),round(length),model


def session_progress(d):
    laps = []
    for r in d.get("laps",[]):
        if not isinstance(r,dict) or not number(r.get("time")) or not 0<r["time"]<7200:
            continue
        if not number(r.get("lap")) or r["lap"]<=1 or any(r.get(k) for k in
                ("pit","entry","lane","off","yellow","invalid","partial","outlap")):
            continue
        laps.append(r)
    if not laps:
        return None
    best = min(laps,key=lambda x:x["time"])
    times = [r["time"] for r in laps]
    sectors = []
    for r in laps:
        parts = [r.get(k) for k in ("s1","s2","s3")]
        if all(number(x) and x>0 for x in parts) and abs(sum(parts)-r["time"])<.1:
            sectors.append(parts)
    return dict(best=best["time"],lap=best["lap"],count=len(times),
                pace=median(times) if len(times)>=3 else None,
                spread=pstdev(times) if len(times)>=3 else None,
                sectors=tuple(map(min,zip(*sectors))))


def progress(sessions,current):
    """History as it stood at the selected session. File modification times are irrelevant."""
    path,selected = current
    key = series_key(selected)
    stamp = selected.get("started")
    if not key or not stamp:
        return []
    matches = [(p,d) for p,d in sessions if series_key(d)==key and
               isinstance(d.get("started"),str) and d["started"] and d["started"]<=stamp]
    # Old recordings only have track name and length. Avoid ambiguous cross-layout matches.
    configs = {d.get("track_config") for _,d in matches if d.get("track_config")}
    config = selected.get("track_config") or ""
    result = []
    for p,d in sorted(matches,key=lambda item:(item[1]["started"],item[0]==path)):
        other = d.get("track_config") or ""
        if config!=other and (len(configs)>1 or config and other):
            continue
        row = session_progress(d)
        if row:
            result.append(dict(row,path=p,date=d["started"]))
    return result


def pilot_key(d):
    key = series_key(d)
    return (key[0],*key[2:]) if key else None


def training_notes(sessions, length):
    """Fold practice notes oldest first. Keep 4.3.0's two-field notes readable."""
    from yassno_coach import ACTIONS
    notes = {}
    for d in reversed(sessions):
        if not (d.get("kind")=="PRACTICE" or d.get("kind")=="TEST" and d.get("game")=="iracing"):
            continue
        for row in d.get("pilot_turns") or []:
            if not isinstance(row,list) or len(row) not in (2,7):
                continue
            dist,cue = row[:2]
            if not number(dist) or not 0<dist<length or not isinstance(cue,str) or cue not in ACTIONS:
                continue
            status,a,b,base,gain = row[2:] if len(row)==7 else ("open",0,0,0,0)
            if status not in ("open","done") or not all(number(v) for v in (a,b,base,gain)):
                continue
            if len(row)==7 and not (0<=a<dist<b<=length and 0<base<180):
                continue
            candidates = [k for k in notes if k[1]==cue and abs(k[0]-dist)<=40]
            old = notes.pop(min(candidates,key=lambda k:abs(k[0]-dist)),{}) if candidates else {}
            count = 0 if old.get("status")=="done" else old.get("count",0)
            notes[dist,cue] = dict(status=status,a=a,b=b,base=base,gain=gain,count=count+(status=="open"))
    return notes


def training_trend(matches, length):
    """One vote per practice, even with multiple losses in the same family."""
    practices = [d for d in matches if d.get("kind")=="PRACTICE" or
                 d.get("kind")=="TEST" and d.get("game")=="iracing"][:5]
    closed = []
    votes = {}
    pace = []
    for i,d in enumerate(practices):
        for (dist,cue),info in training_notes([d],length).items():
            if info["status"]=="done":
                closed.append((dist,cue))
            elif not any(k==cue and abs(dist-x)<=40 for x,k in closed):
                votes.setdefault(cue,set()).add(i)
        laps = [r["time"] for r in d.get("laps") or [] if clean_race_lap(r) and not r.get("out")]
        if len(laps)>=3:
            pace.append(median(laps))
    result = {}
    if len(pace)>=2:
        result["delta"] = round(pace[0]-pace[1],3)
    cue = max((k for k in votes if 0 in votes[k]),key=lambda k:len(votes[k]),default=None)
    if cue and len(votes[cue])>=2:
        word,label = (("traingas","Выход из поворотов") if cue=="gas" else
                      ("trainline","Прохождение поворотов") if cue in ("wide","apex","carry") else
                      ("trainbrake","Торможение"))
        result.update(cue=cue,word=word,label=label,count=len(votes[cue]))
    return result


def trend_rows(trend):
    rows = []
    if trend.get("cue"):
        rows.append(("Фокус",trend["label"]+" · "+str(trend["count"])+" трен."))
    if "delta" in trend:
        rows.append(("Темп к прошлой",f"{trend['delta']:+.2f} с/круг".replace(".",",")))
    return rows


def matching_sessions(sessions, selected):
    key = pilot_key(selected)
    if not key:
        return []
    matches = [d for d in sessions if isinstance(d,dict) and pilot_key(d)==key]
    configs = {d.get("track_config") for d in matches+[selected] if d.get("track_config")}
    config = selected.get("track_config") or ""
    matches = sorted((d for d in matches if len(configs)<2 or (d.get("track_config") or "")==config),
                     key=lambda d:d.get("started") or "",reverse=True)
    return matches


def pilot_memory(sessions, selected, *, include_encounters=False):
    """Build a bounded profile from local player laps, without changing the saved strategy."""
    from collections import Counter
    meetings = []
    def collect():
        for d in sessions:
            if (isinstance(d,dict) and d.get("game")==selected.get("game") and d.get("kind")=="RACE"
                    and d.get("started") and d.get("started")!=selected.get("started")
                    and selected.get("driver") and d.get("driver")==selected.get("driver")
                    and isinstance(d.get("drivers"),dict)):
                drivers = {k:dict(driver=e.get("driver"),driver_id=e.get("driver_id"),cls=e.get("cls"),
                                  player=e.get("player"),shared=e.get("shared"),laps=bool(e.get("laps")))
                           for k,e in d["drivers"].items() if isinstance(e,dict)}
                meetings.append((d["started"],d.get("track"),drivers,d.get("duels")))
                if len(meetings)>40:
                    meetings.sort(key=lambda m:str(m[0]),reverse=True)
                    del meetings[40:]
            yield d
    matches = matching_sessions(collect(),selected)
    known = familiar_rivals(meetings,selected.get("game"))
    if not matches:
        return {"familiar":known} if include_encounters and known else {}
    key = pilot_key(selected)
    training = training_notes([d for d in matches if d.get("pilot_turns")][:12],key[3])
    groups = {"race":[],"practice":[]}
    mistakes = Counter()
    runs, strategies, sectors = [], [], []
    count = 0
    for d in matches:
        race = d.get("kind")=="RACE"
        if not race and d.get("kind") not in ("PRACTICE","TEST"):
            continue
        usable = []
        stops = []
        last_pit = -1
        for r in d.get("laps") or []:
            if not isinstance(r,dict) or not number(r.get("lap")) or r["lap"]<1:
                continue
            n = r["lap"]
            if r.get("entry") or r.get("pit"):
                if r.get("entry") or (not d.get("debrief_version") and n>1 and last_pit!=n-1):
                    stops.append(n)
                last_pit = n
                continue
            if n<=1 or r.get("partial") or r.get("yellow"):
                continue
            if r.get("off") or r.get("invalid"):
                mistakes["off" if r.get("off") else "invalid"] += 1
                continue
            if number(r.get("time")) and 10<r["time"]<3600 and r.get("close",0)<5:
                usable.append(r)
        if not usable:
            continue
        count += 1
        centre = median(r["time"] for r in usable)
        rows = [r for r in usable if abs(r["time"]-centre)<=.07*centre]
        groups["race" if race else "practice"].extend(rows)
        run = []
        for r in rows:
            if run and run[-1]["lap"]+1!=r["lap"]:
                if len(run)>=6:
                    runs.append(run)
                run = []
            run.append(r)
            parts = [r.get(k) for k in ("s1","s2","s3")]
            if all(number(x) and x>0 for x in parts) and abs(sum(parts)-r["time"])<.1:
                sectors.append(parts)
        if len(run)>=6:
            runs.append(run)
        if race and d.get("race_laps") and rows and rows[-1]["lap"]==d["race_laps"]:
            result = next((x for x in d.get("results",[]) if x.get("player")),{})
            if result.get("pos"):
                strategies.append((d["race_laps"],tuple(stops),result["pos"]))
        if count>=12:
            break
    mode = "race" if len(groups["race"])>=3 else "practice"
    rows = groups[mode]
    if not count:
        return {"familiar":known} if include_encounters and known else {}
    profile = dict(sessions=count,source=mode,count=len(rows),errors=sum(mistakes.values()))
    races = [d for d in matches if d.get("kind")=="RACE" and d.get("started")
             and (d.get("track_config") or "")==(selected.get("track_config") or "")
             and d.get("started")!=selected.get("started")][:20]
    profile["calibration"] = calibration(races,selected.get("compound",""))
    profile["rivals"] = rival_history(races)
    profile["familiar"] = known
    if len(rows)>=3:
        times = [r["time"] for r in rows]
        profile.update(pace=median(times),spread=pstdev(times),best=min(times))
    fuel = [r["fuel_used"] for r in rows if number(r.get("fuel_used")) and 0<r["fuel_used"]<100]
    if len(fuel)>=3:
        profile["burn"] = median(fuel)
    if key[0]!="iracing":
        compounds = Counter(r.get("compound","") for r in rows)
        compound = selected.get("compound") or (compounds.most_common(1)[0][0] if compounds else "")
        wear = [r["tyre_used"] for r in rows if r.get("compound","")==compound
                and isinstance(r.get("tyre_used"),list) and len(r["tyre_used"])==4
                and all(r.get("wear_known") or [True]) and all(number(x) and 0<x<.1 for x in r["tyre_used"])]
        if len(wear)>=3:
            profile["wear"] = [100*median(col) for col in zip(*wear)]
            profile["compound"] = compound
    if runs:
        longest = max(runs,key=len)
        profile.update(longest=len(longest),fade=median(r["time"] for r in longest[-3:])-median(r["time"] for r in longest[:3]))
    if len(sectors)>=5:
        losses = [median(col)-min(col) for col in zip(*sectors)]
        profile["sectors"] = losses
    profile["style"] = control_style(rows) or control_style(groups["practice"]) or control_style(groups["race"])
    profile["training"] = training
    profile["trend"] = training_trend(matches,key[3])
    active = [(k,v) for k,v in training.items() if v["status"]=="open"]
    if active:
        (dist,cue),info = max(active,key=lambda item:item[1]["count"])
        profile["turn"] = ((round(dist/50)*50,cue),info["count"])
    prior = previous_pace(matches,selected)
    if prior:
        profile["previous_pace"] = prior
    if strategies:
        profile["race"] = strategies[0]
    return profile


def read_pilot(folder,frame,me,training=False):
    import json
    from pathlib import Path
    selected = dict(frame,driver=me.get("driver"),model=me.get("model"),car=me.get("vehicle"),
                    cls=me.get("cls"),compound=" / ".join(dict.fromkeys(t for t in (me.get("front"),me.get("rear")) if t)))
    def sessions():
        for path in Path(folder).glob("*.json"):
            try:
                data = json.loads(path.read_bytes())
                if training and isinstance(data,dict):
                    data["_tel_folder"] = Path(folder)/"tel"/path.stem
                yield data
            except (OSError,ValueError):
                continue
    if training:
        import yassno_coach as coach
        matches = matching_sessions(sessions(),selected)
        notes = training_notes([d for d in matches if d.get("pilot_turns")][:12],frame["track_len"])
        if not notes:
            notes = coach.archived_cues(((d["_tel_folder"],d) for d in matches[:12]),frame["track_len"])
        return {"training":notes,"trend":training_trend(matches,frame["track_len"]),"race_goal":pending_goal(matches)}
    return pilot_memory(sessions(),selected,include_encounters=True)


WHEEL_NAMES = ("Передняя левая","Передняя правая","Задняя левая","Задняя правая")


def profile_rows(p):
    if not p or not p.get("sessions"):
        return [("Память","Нет подходящих кругов. Проедь тренировку с включённой статистикой.")]
    rows = [("История",f"Сессий {p['sessions']}   ·   подходящих кругов для темпа {p['count']}")]
    model = p.get("calibration",{})
    if model.get("loss"):
        rows.append(("Потери на пите",f"≈ {model['loss']:.1f} с   ·   замеров {model['loss_n']}"))
    if model.get("loss_grade"):
        rows.append(("Уверенность · пит",model["loss_grade"]))
    if model.get("fuel"):
        rows.append(("Поправка расхода",f"{model['fuel']:+.1%}"))
    if model.get("wear"):
        rows.append(("Поправка износа",f"{model['wear']:+.2f} п.п./кр."))
    if p.get("pace"):
        rows.append(("Гоночный темп" if p["source"]=="race" else "Темп тренировок",
                     f"{int(p['pace']//60)}:{p['pace']%60:06.3f}   ·   разброс {p['spread']:.2f} с"))
    else:
        rows.append(("Темп","Нужно три подходящих круга одного типа."))
    if p.get("burn"):
        rows.append(("Расход топлива",f"{p['burn']:.2f} л/кр."))
    if p.get("wear"):
        i = p["wear"].index(max(p["wear"]))
        rows.append(("Быстрее изнашивается",f"{WHEEL_NAMES[i]}   ·   {p['wear'][i]:.2f} %/кр.   {p.get('compound','')}"))
    if p.get("longest"):
        rows.append(("Длинный отрезок",f"{p['longest']} кр.   ·   последние три против первых трёх {p['fade']:+.2f} с/кр."))
    if p.get("sectors"):
        losses = p["sectors"]
        if max(losses)-min(losses)>.01:
            rows.append(("Стабильнее всего",f"S{losses.index(min(losses))+1}   ·   медиана в {min(losses):.2f} с от лучшего сектора"))
            rows.append(("Где отыграть",f"S{losses.index(max(losses))+1}   ·   медиана в {max(losses):.2f} с от лучшего сектора"))
    if p.get("turn"):
        from yassno_coach import ACTIONS
        (dist,cue),count = p["turn"]
        rows.append(("Повторная потеря",f"≈ {dist} м от старта   ·   {ACTIONS.get(cue,cue)}   ·   отметок {count}"))
    if p.get("errors"):
        rows.append(("Отмеченные ошибки",f"Вылеты или аннулирование на {p['errors']} кр."))
    rows.extend(style_rows(p.get("style")))
    rows.extend(trend_rows(p.get("trend",{})))
    solved = [(k,v) for k,v in p.get("training",{}).items() if v["status"]=="done"]
    if solved:
        from yassno_coach import ACTIONS
        for (dist,cue),info in solved[-3:]:
            rows.append(("Улучшено",f"≈ {dist} м  ·  {ACTIONS[cue]}  ·  выигрыш от {info['gain']:.2f} с два круга подряд"))
    if p.get("race"):
        total,stops,pos = p["race"]
        rows.append(("Предыдущая гонка",f"P{pos}   ·   {total} кр.   ·   "+("питы на "+", ".join(map(str,stops)) if stops else "без отмеченных питов")))
    return rows

def clean_race_lap(row):
    return (isinstance(row,dict) and number(row.get("time")) and 10<row["time"]<3600
            and number(row.get("lap")) and row["lap"]>1 and row.get("close",0)<5
            and not any(row.get(k) for k in ("off","invalid","yellow","pit","entry","partial","lane")))


def race_pace(data):
    laps = [r["time"] for r in data.get("laps",[]) if clean_race_lap(r)]
    if len(laps)>=5:
        centre = median(laps)
        good = [t for t in laps if abs(t-centre)<.07*centre]
        if len(good)>=5:
            return median(good)


def previous_pace(sessions,selected):
    for d in matching_sessions(sessions,selected):
        if (d.get("kind")=="RACE" and d.get("finish_code") in (None,1)
                and (not selected.get("started") or (d.get("started") or "")<selected["started"])):
            pace = race_pace(d)
            if pace:
                return pace


def live_comment(data,profile):
    """Use three consecutive free laps; no calls based on a single slow corner."""
    rows = data.get("laps",[])[-3:]
    if len(rows)<3 or not all(clean_race_lap(r) for r in rows) or rows[-1]["lap"]!=rows[0]["lap"]+2:
        return
    burns = [r.get("fuel_used") for r in rows]
    rate = profile.get("burn")
    if rate and all(number(x) and 1.08*rate<x<1.6*rate for x in burns):
        return "burn",f"Расход +{(median(burns)/rate-1)*100:.0f}% к обычному"
    ref = profile.get("pace")
    if not ref:
        return
    times = [r["time"] for r in rows]
    limit = max(.65,ref*.009,min(2.,profile.get("spread",0)*.6))
    delta = median(times)-ref
    if max(times)-min(times)>ref*.035 or abs(delta)>ref*.06:
        return
    if min(times)>ref+limit:
        return "fade",f"Медленнее обычного на {delta:.1f} с/кр."
    if max(times)<ref-limit:
        return "strong",f"Быстрее обычного на {-delta:.1f} с/кр."


def race_verdict(data,previous=None):
    """The same fact and measurement drive radio and the saved race review."""
    laps = data.get("laps",[])
    start,finish = data.get("grid_position"),data.get("finish_position")
    valid = [r for r in laps if clean_race_lap(r)]
    pace = race_pace(data)
    if start and finish and start>finish:
        return "gain",f"Позиции  P{start} → P{finish}"
    off = sum(bool(r.get("off")) for r in laps if isinstance(r,dict) and not r.get("pit"))
    if off>=2:
        return "off",f"Кругов с выездом за трассу — {off}"
    if pace and previous and abs(pace-previous)>=max(.3,.004*previous):
        delta = pace-previous
        return ("improved" if delta<0 else "slower"),f"Темп к прошлой гонке  {delta:+.2f} с/кр."
    if start and finish and start<finish:
        return "lost",f"Позиции  P{start} → P{finish}"
    burn = [r["fuel_used"] for r in valid if number(r.get("fuel_used")) and r["fuel_used"]>0]
    fuel = data.get("finish_fuel")
    if len(burn)>=3 and number(fuel) and fuel>2*median(burn):
        return "reserve",f"На финише {fuel:.1f} л  ·  ≈ {fuel/median(burn):.1f} кр."
    if pace and len(valid)>=5 and not off:
        spread = pstdev(r["time"] for r in valid)
        if spread<pace*.006:
            return "stable",f"Разброс {spread:.2f} с за {len(valid)} кр."
    return "review",f"Записано кругов — {len(laps)}"


COMMENTS = {
    "pro": {
        "burn": "Расход вырос. Чуть раньше отпускай газ.",
        "fade": "Едем медленнее обычного. Проверь выходы.",
        "strong": "Ты быстрее обычного. Продолжай.",
        "gain": "Отыграли позиции. Хорошая работа.",
        "stable": "Гонку провёл ровно.",
        "improved": "В этот раз быстрее, чем в прошлой гонке.",
        "off": "Были вылеты. Разберём эти круги.",
        "reserve": "В баке большой запас.",
        "lost": "Разберём, где потеряли позиции.",
        "slower": "Сравним с прошлой гонкой.",
        "review": "Финиш. Разберём гонку по кругам."
    },
    "katya": {
        "fade": "Стал ехать медленнее. Плавнее на выходах.",
        "burn": "Расход выше обычного. Пораньше отпускай газ.",
        "strong": "Идёшь быстрее обычного. Держи этот ритм.",
        "gain": "Позиции отыграл.",
        "stable": "Как ровно ты проехал! Вот так и надо.",
        "improved": "Ты прибавил.",
        "off": "На вылетах теряем время. Разберём их вместе?",
        "reserve": "Топлива осталось с запасом.",
        "lost": "Позиции потеряли. Посмотрим, где именно.",
        "slower": "В этот раз чуть медленнее. Сравним круги.",
        "review": "Главное, доехали. Давай посмотрим разбор."
    },
    "pizdabol": {
        "fade": "Темп падает.",
        "burn": "Бензин жрём как танк. Чуть раньше бросай газ.",
        "strong": "Ого, быстрее обычного! Вот так и вали.",
        "gain": "Отвоевал позиции. Красиво ты их разделал!",
        "stable": "Ровно проехал, хоть часы сверяй.",
        "improved": "Быстрее прошлой гонки. Растёшь, зараза!",
        "off": "Опять за трассу катались. Там что, мёдом намазано?",
        "reserve": "Бензина ещё вагон. Проверим, сколько залили.",
        "lost": "Позиции раздали. Надо глянуть, где накосячили.",
        "slower": "В прошлый раз ехали бодрее.",
        "review": "Ну всё, приехали. Пойдём разбирать полёты."
    }
}


def review_text(data,previous,pack):
    """Preserve the spoken verdict; older recordings may lack a confirmed finish."""
    code,detail = data.get("review_code"),data.get("review_detail")
    if code in COMMENTS[pack] and detail:
        return COMMENTS[pack][code],detail
    code,detail = race_verdict(data,previous)
    if code!="review" or data.get("finish_code")==1:
        return COMMENTS[pack][code],detail
    pace = race_pace(data)
    if not pace:
        return None
    # Compare against a typical lap of this run, not a fictional ideal lap.
    clean = [r for r in data["laps"] if clean_race_lap(r) and abs(r["time"]-pace)<pace*.07]
    worst = max(clean,key=lambda r:r["time"])
    sector = None
    splits = [[r.get(k) for k in ("s1","s2","s3")] for r in clean]
    if all(all(number(x) and x>0 for x in s) and abs(sum(s)-r["time"])<.1 for s,r in zip(splits,clean)):
        differences = [v-median(col) for v,col in zip(splits[clean.index(worst)],zip(*splits))]
        sector = f" · S{differences.index(max(differences))+1}"
    note = ("Сравни этот круг с обычным. Здесь потеряли больше всего времени." if pack in ("katya","pro")
            else "Вот где секунды оставили. Сравни сектора с соседними кругами.")
    return note,f"Круг {worst['lap']}{sector or ''}  ·  весь круг +{worst['time']-pace:.2f} с к медиане"

def pedal_sample(frame,me,cur):
    """Duration-weighted lap counters only. No raw control trace on disk."""
    t = frame.get("elapsed")
    controls = frame.get("inputs") or {}
    gas,brake = controls.get("thr"),controls.get("brk")
    if frame.get("teammate_driving") or me.get("garage"):
        cur["foreign_controls"] = True
    if (cur.get("foreign_controls") or cur.get("pit") or me.get("in_pits")
            or (me.get("speed") or 0)<8 or not number(t)
            or not number(gas) or not number(brake) or not (0<=gas<=1 and 0<=brake<=1)):
        cur.pop("_pedal",None)
        return
    prev = cur.get("_pedal")
    if prev and t==prev[0]:
        return
    if not prev or not 0<t-prev[0]<=.25:
        cur["_pedal"] = t,gas,brake,None,None
        return
    before,g,b,opened,released = prev
    dt = t-before
    acc = cur.setdefault("_style",dict(seconds=0.,full=0.,coast=0.,braking=0.,
                                       pushes=0,quick=0,releases=0,snap=0))
    acc["seconds"] += dt
    if brake>=.05:
        acc["braking"] += dt
    elif gas>=.95:
        acc["full"] += dt
    elif gas<.05:
        acc["coast"] += dt
    if g<=.2<gas:
        opened = before
    if gas<=.2:
        opened = None
    if opened is not None and gas>=.9:
        acc["pushes"] += 1
        acc["quick"] += int(t-opened<=.35)
        opened = None
    if b>=.6>brake:
        released = before
    if brake>=.6:
        released = None
    if released is not None and brake<.05:
        acc["releases"] += 1
        acc["snap"] += int(t-released<=.2)
        released = None
    cur["_pedal"] = t,gas,brake,opened,released


def finish_style(cur,rec):
    s = cur.get("_style")
    if (s and not cur.get("foreign_controls") and number(rec.get("time"))
            and 0<.8*rec["time"]<=s["seconds"]<=1.1*rec["time"]):
        rec["style"] = {k:round(v,3) for k,v in s.items()}


def control_style(laps):
    samples = []
    fields = ("seconds","full","coast","braking","pushes","quick","releases","snap")
    for row in laps:
        if not clean_race_lap(row):
            continue
        s = row.get("style")
        if (isinstance(s,dict) and all(number(s.get(k)) and s[k]>=0 for k in fields)
                and .8*row["time"]<=s["seconds"]<=1.1*row["time"]
                and s["quick"]<=s["pushes"] and s["snap"]<=s["releases"]
                and s["full"]+s["coast"]+s["braking"]<=s["seconds"]+.01):
            samples.append(s)
            if len(samples)==30:
                break
    if len(samples)<3:
        return {}
    totals = {k:sum(s[k] for s in samples) for k in fields}
    result = dict(laps=len(samples))
    for k in ("full","coast","braking"):
        result[k] = round(100*totals[k]/totals["seconds"],1)
    for k,total in (("quick","pushes"),("snap","releases")):
        if totals[total]>=8:
            result[k] = round(100*totals[k]/totals[total])
    return result


def style_rows(style):
    if not style:
        return []
    rows = [(f"Педали · {style['laps']} кр.",f"Полный газ {style['full']:.1f}%  ·  торможение {style['braking']:.1f}%  ·  накат {style['coast']:.1f}%")]
    if "quick" in style:
        rows.append(("Открытие газа",f"{style['quick']}% переходов с 20 до 90% за 0,35 с или быстрее"))
    if "snap" in style:
        rows.append(("Отпускание тормоза",f"{style['snap']}% сбросов с 60 до 5% за 0,20 с или быстрее"))
    return rows


def plan_sample(cur,plan,me):
    """Keep the last confirmed target before pit entry, never a declined suggestion."""
    if not plan or cur.get("entry") or me.get("in_pits") or me.get("garage") or me.get("finish"):
        return
    i = me.get("pitstops") or 0
    stops = plan.get("stops") or []
    if not isinstance(i,int) or i<0 or (plan.get("auto") and plan.get("visits")!=i):
        return
    if "stops" not in plan or i>len(stops):
        return
    target = stops[i][0] if i<len(stops) else None
    if target is not None and (not number(target) or target<=0):
        return
    if cur.get("pit_plan",{}).get("visit")==i and cur["pit_plan"]["target"]==target:
        return
    cur["pit_plan"] = dict(visit=i,target=target,auto=bool(plan.get("auto")))


def record_call(data, contact, me):
    """Snapshot an actual offer. A timeout is not an explicit rejection."""
    mode = contact.mode
    if mode not in ("offer","auto","estimate","accept","auto_yes","keep","auto_no"):
        return
    calls = data.setdefault("strategy_calls",[])
    if mode in ("accept","auto_yes","keep","auto_no"):
        if calls and mode in ("accept","auto_yes"):
            last = calls[-1]
            if ((mode=="accept" and contact.offered and last["target"]==contact.offered[1])
                    or (mode=="auto_yes" and last["target"]==contact.proposal.get("target"))):
                last["accepted"] = True
        return
    if mode=="offer":
        key,target,_ = contact.offered
        visit,old = key[1:3]
        info = contact.details
    else:
        info = contact.proposal
        visit,target = info["visits"],info["target"]
        old = (contact.auto or {}).get("target")
    lap = int(me.get("laps") or 0)+1
    if visit!=(me.get("pitstops") or 0) or (target and target<lap):
        return
    row = dict(lap=lap,visit=visit,target=target,old=old,reason=info.get("reason"),
               gain=info.get("gain"),estimate=mode=="estimate" or
               (mode=="offer" and getattr(contact,"inform_only",False)))
    if calls and all(calls[-1].get(k)==row[k] for k in ("visit","target","reason","estimate")):
        return
    if len(calls)<100:
        calls.append(row)


def call_review(data,rows):
    result = []
    calls = [c for c in data.get("strategy_calls") or [] if isinstance(c,dict)
             and number(c.get("lap")) and (c.get("target") is None or number(c["target"]))]
    for i,c in enumerate(calls):
        lap,target = c["lap"],c.get("target")
        entry = next((r["lap"] for r in rows if r["lap"]>=lap and r.get("entry")),None)
        revised = any(x.get("visit")==c.get("visit") and (not entry or x["lap"]<=entry)
                      for x in calls[i+1:])
        action = f"пит на {target}-м" if target else "без пита"
        if c.get("old") and c["old"]!=target:
            action += f" вместо {c['old']}-го"
        status = "принято" if c.get("accepted") else "прогноз" if c.get("estimate") else "без подтверждения"
        result.append((f"Круг {lap}",f"{action} · {c.get('reason') or 'стратегия'} · {status}"))
        if number(c.get("gain")) and c["gain"]>0:
            result.append(("Оценка",f"Возможный выигрыш {c['gain']:.1f} с относительно прежнего плана."))
        if revised:
            continue
        if entry:
            fact = f"Въезд на {entry}-м"
            if target:
                fact += f" ({entry-target:+g} кр.)" if target!=entry else " · по рекомендации"
        elif data.get("finish_code")==1 and rows and rows[-1]["lap"]>=lap:
            fact = "До финиша въезд не отмечен."
        else:
            fact = "Недостаточно данных о въезде."
        if entry:
            measured = next((p for p in (data.get("forecast") or {}).get("pits",[])
                             if isinstance(p,dict) and p.get("entry_lap")==entry),None)
            if measured and number(measured.get("actual")):
                fact += f" · потеря на пите {measured['actual']:.1f} с"
                if measured.get("position"):
                    fact += f" · выезд P{measured['position']}"
        result.append(("По записи",fact))
    return result


def race_goal(data):
    """One reproducible target halfway from typical pace to the fastest third."""
    if data.get("kind")!="RACE" or data.get("finish_code") not in (None,1):
        return
    laps = [r for r in data.get("laps",[]) if clean_race_lap(r) and not r.get("outlap")]
    if len(laps)<6:
        return
    pace = median(r["time"] for r in laps)
    laps = sorted((r for r in laps if abs(r["time"]-pace)<.07*pace),key=lambda r:r["time"])
    if len(laps)<6:
        return
    fast = laps[:len(laps)//3]
    def gap(k):
        return median(r[k] for r in laps)-median(r[k] for r in fast)
    key = "time"
    if all(sector_pair(r,r) for r in laps):
        sector = max(("s1","s2","s3"),key=gap)
        if gap(sector)>=.1:
            key = sector
    if gap(key)<.1:
        return
    base = median(r[key] for r in laps)
    return dict(key=key,base=round(base,3),limit=round(base-gap(key)/2,3),
                source=data.get("started"),label="Круг" if key=="time" else key.upper())


def goal_streak(goal,laps,success=None):
    streak = 0
    last = 0
    for row in laps:
        if not clean_race_lap(row) or row.get("outlap") or (goal["key"]!="time" and not sector_pair(row,row)):
            streak = 0
            continue
        if row["lap"]!=last+1:
            streak = 0
        last = row["lap"]
        streak = streak+1 if row[goal["key"]]<=goal["limit"] else 0
        if streak==3:
            if success is not None:
                success.append(last)
            return 3
    return streak


def goal_done(goal,d):
    return ((d.get("started") or "")>(goal.get("source") or "")
            and (d.get("kind")=="PRACTICE" or d.get("game")=="iracing" and d.get("kind")=="TEST")
            and goal_streak(goal,d.get("laps",[]))==3)


def pending_goal(matches):
    race = next((d for d in matches if d.get("kind")=="RACE" and d.get("started")),None)
    goal = race_goal(race) if race else None
    if goal:
        for d in matches:
            if (d.get("started") or "")<=goal["source"]:
                break
            if goal_done(goal,d):
                return
        return goal


def goal_rows(goal):
    return [(goal["label"],f"≤ {goal['limit']:.3f} с"),("Серия","3 чистых круга подряд")]


def plan_review(rows,finished):
    history = {}
    actual = [r["lap"] for r in rows if r.get("entry")]
    for r in rows:
        p = r.get("pit_plan")
        if isinstance(p,dict) and type(p.get("visit")) is int and 0<=p["visit"]<=100:
            target = p.get("target")
            if target is None or number(target):
                seq = history.setdefault(p["visit"],[])
                if not seq or seq[-1]!=target:
                    seq.append(target)
    result = []
    for i,seq in sorted(history.items()):
        def fmt(n):
            return f"кр. {n}" if n else "без пита"
        text = fmt(seq[0]) + (f" → {fmt(seq[-1])}" if len(seq)>1 else "")
        if i<len(actual):
            text += f"  ·  въезд на {actual[i]}-м"
            if seq[-1]:
                delta = actual[i]-seq[-1]
                text += f" ({delta:+g} кр.)" if delta else " (по плану)"
        elif finished:
            text += "  ·  въезд не отмечен"
        else:
            continue
        result.append((f"План · пит {i+1}",text))
    return result


def race_focus(rows):
    clean = [r for r in rows if clean_race_lap(r)]
    if len(clean)<6:
        return []
    pace = median(r["time"] for r in clean)
    clean = [r for r in clean if abs(r["time"]-pace)<.07*pace]
    if len(clean)<6:
        return []
    fast = sorted(clean,key=lambda r:r["time"])[:max(2,len(clean)//3)]
    result = []
    def splits(r):
        values = [r.get(k) for k in ("s1","s2","s3")]
        return all(number(x) and x>0 for x in values) and abs(sum(values)-r["time"])<.1
    if all(splits(r) for r in clean):
        gaps = [median(r[k] for r in clean)-median(r[k] for r in fast) for k in ("s1","s2","s3")]
        if max(gaps)>=.1:
            i = gaps.index(max(gaps))+1
            ref = min(fast,key=lambda r:r[f"s{i}"])
            result.append(("На тренировку",f"S{i} · медиана на {max(gaps):.2f} с медленнее, чем на быстрых кругах. Сравни с кругом {ref['lap']}."))
    if len(fast)>=3:
        typical,quick = control_style(clean),control_style(fast)
        for k,name in (("coast","Накат"),("braking","Торможение"),("full","Полный газ")):
            if k in typical and k in quick and abs(typical[k]-quick[k])>=1:
                result.append((name,f"Все чистые круги {typical[k]:.1f}%  ·  быстрые {quick[k]:.1f}% времени"))
                break
    return result

def next_session(data,pack):
    """Suggest one reproducible experiment, without attributing a loss to a pedal."""
    laps = [r for r in data.get("laps",[]) if clean_race_lap(r)]
    if len(laps)<9:
        return
    pace = median(r["time"] for r in laps)
    laps = [r for r in laps if abs(r["time"]-pace)<.07*pace and r.get("style")]
    if len(laps)<9:
        return
    laps.sort(key=lambda r:r["time"])
    n = len(laps)//3
    fast,other = control_style(laps[:n]),control_style(laps[n:])
    for key,label,tips in (
        ("quick","Резкое открытие газа",("Попробуй плавнее добавлять газ.","Давай мягче с газом на выходе.","Газ не кнопка. Попробуй добавить плавнее.")),
        ("snap","Быстрый сброс тормоза",("Попробуй плавнее отпускать тормоз.","Чуть мягче отпускай тормоз на входе.","Не бросай тормоз, отпусти его плавно.")),
        ("coast","Накат",("Сравни переход с тормоза на газ.","Давай проверим, где ты катишься без газа.","Глянь, где ты слишком долго катишься накатом."))):
        if key in fast and key in other and other[key]-fast[key]>=(2 if key=="coast" else 15):
            tip = tips[{"pro":0,"katya":1,"pizdabol":2}[pack]]
            return ("На следующую сессию",f"{tip} {label} на быстрых кругах {fast[key]}%, на остальных {other[key]}%.")

def overview(data):
    """Choose comparable laps inside one session. Never use a pit lap as a record."""
    rows = sorted((r for r in data.get("laps",[]) if isinstance(r,dict)
                   and type(r.get("lap")) is int and r["lap"]>0),key=lambda r:r["lap"])
    race = data.get("kind")=="RACE"
    clean = [r for r in rows if number(r.get("time")) and 10<r["time"]<3600
             and not any(r.get(k) for k in ("off","invalid","yellow","pit","entry","partial","lane","outlap"))
             and (not race or r["lap"]>1)]
    centre = median(r["time"] for r in clean) if clean else 0
    timed = [r for r in clean if .93*centre<=r["time"]<=1.07*centre] if len(clean)>=3 else clean
    if not timed:
        timed = clean
    pace = median(r["time"] for r in timed) if timed else None
    stable = (sum(abs(r["time"]-pace)<=.005*pace for r in timed)/len(timed) if len(timed)>=3 else None)
    best = min(timed,key=lambda r:r["time"],default=None)
    pits,events,runs = [],{},[]
    prev_pit = False
    for r in rows:
        n = r["lap"]
        pit = bool(r.get("pit") or r.get("lane") or r.get("entry"))
        if r.get("entry") or (pit and not prev_pit and n>1 and not data.get("debrief_version")):
            pits.append(n)
            events[n] = "Пит"
        elif r.get("off") or r.get("invalid"):
            events[n] = "Вылет" if r.get("off") else "Недействительный"
        elif r.get("yellow"):
            events[n] = "Жёлтый флаг"
        prev_pit = pit
        if not pit:
            if not runs or runs[-1][-1]["lap"]!=n-1:
                runs.append([])
            runs[-1].append(r)
    stints = []
    for run in runs:
        fuel = [r["fuel_used"] for r in run if number(r.get("fuel_used")) and 0<r["fuel_used"]<110]
        samples = []
        for r in run:
            ir = data.get("game")=="iracing"
            tyres = r.get("estimated_pct") if ir else r.get("tyres")
            if (isinstance(tyres,(tuple,list)) and len(tyres)==4 and (ir or all(r.get("wear_known") or [True]))
                    and all(number(v) and 0<=v<=(100 if ir else 1) for v in tyres)):
                samples.append((r["lap"],min(tyres)*(1 if ir else 100)))
        wear = "—"
        if len(samples)>=2 and samples[-1][1]<=samples[0][1]:
            wear = ("≈ " if ir else "")+f"{samples[0][1]:.1f} → {samples[-1][1]:.1f}%"
        if fuel or samples:
            stints.append((f"{run[0]['lap']}–{run[-1]['lap']}",median(fuel) if fuel else None,wear))
    return dict(rows=rows,clean=timed,pace=pace,stable=stable,best=best,pits=pits,events=events,stints=stints)


def sector_pair(a,b):
    if not a or not b:
        return []
    def parts(row):
        s = [row.get(k) for k in ("s1","s2","s3")]
        if all(number(x) and x>0 for x in s) and abs(sum(s)-row["time"])<.15:
            return s
        return []
    return [(v,w,v-w) for v,w in zip(parts(a),parts(b))]


def analysis_call(pack,lap,ref,parts,explicit=False):
    if lap==ref:
        return "best"
    if not parts:
        return "missing"
    i,(_,_,loss) = max(enumerate(parts,1),key=lambda item:item[1][2])
    if loss<.05:
        return "close"
    if pack=="pizdabol" and i==3 and not explicit:
        return "s3_clean"
    return f"s{i}"


def engineer_note(pack,lap,ref,parts):
    call = analysis_call(pack,lap,ref,parts)
    if call=="best":
        return "Лучший круг этой сессии. Выбери на графике другой круг для сравнения."
    if call=="missing":
        return "Нет полных отсечек по секторам. Сравни время кругов или записанные каналы."
    i,(_,_,loss) = max(enumerate(parts,1),key=lambda item:item[1][2])
    if call=="close":
        return "По секторам разница в пределах пяти сотых. Проверь стабильность серии."
    return {
        "katya":f"Смотри, на круге {lap} в S{i} оставили {loss:.2f} с. Давай сравним с кругом {ref}.",
        "pizdabol":f"Круг {lap}. В S{i} посеял {loss:.2f} с. Глянь, как ты там проехал на {ref}-м!",
    }.get(pack,f"Круг {lap}. Основная потеря в S{i} — {loss:.2f} с к кругу {ref}. Сравни вход и выход.")

def session_insight(rows,selected,reference):
    """Use a local baseline within the same stint. Never infer controls from splits."""
    if selected==reference:
        return
    nearby = []
    for step in (-1,1):
        for i in range(1,5):
            r = rows.get(selected+step*i)
            if not r or r.get("close",0)>=5 or r.get("compound")!=rows[selected].get("compound"):
                break
            nearby.append(r)
    parts = sector_pair(rows[selected],rows[reference])
    if parts:
        idx = max(range(3),key=lambda j:parts[j][2])
        field = f"s{idx+1}"
        before = rows.get(selected-1)
        after = rows.get(selected+1)
        neighbors = [r for r in nearby if sector_pair(r,rows[reference])]
        if before in neighbors and after in neighbors:
            diff = rows[selected][field]-max(before[field],after[field])
            if diff>=.25:
                return dict(code="single",text=f"S{idx+1} медленнее обоих соседних кругов минимум на {diff:.2f} с. Проверь круги {selected-1} и {selected+1}.")
    end = sorted([r for r in nearby if r["lap"]<selected],key=lambda r:r["lap"])+[rows[selected]]
    if len(end)>=5:
        pace = median(r["time"] for r in end[:3])
        if min(r["time"] for r in end[-2:])>pace*1.006 and max(r["time"] for r in end)<pace*1.04:
            delta = median(r["time"] for r in end[-2:])-pace
            return dict(code="fade",text=f"Последние два круга на {delta:.2f} с медленнее предыдущих трёх по медиане. Проверь шины и трафик.")
    if parts and parts[idx][2]>=.2:
        others = [r for r in neighbors if r["lap"]!=reference]
        hits = sum(r[field]-rows[reference][field]>=.2 for r in others)
        if hits>=2 and hits*2>=len(others):
            return dict(code="repeat",text=f"S{idx+1} уступает эталону от 0,20 с на {hits+1} из {len(others)+1} кругов. Отработай этот сектор.")


def sector_training(rows):
    from yassno_coach import training_summary
    samples = {}
    for n,r in rows.items():
        if sector_pair(r,r):
            times = [r[k] for k in ("s1","s2","s3")]
            samples[n] = times,times
    return training_summary(samples)

def driver_key(value):
    s = str(value or "").strip()
    return s if s.isascii() and s.isdigit() and 0<len(s)<=20 and 0<int(s)<2**64-1 else None


def grouped_duels(data):
    groups = {}
    for e in data.get("duels") or []:
        if (isinstance(e,dict) and isinstance(e.get("uid"),str) and e.get("side") in ("attack","defend")
                and number(e.get("lap"))):
            groups.setdefault(e["uid"],[]).append(e)
    return groups


def duel_rows(data):
    rows = []
    for events in grouped_duels(data).values():
        won = [str(x["lap"]) for x in events if x.get("pass") and x["side"]=="attack"]
        lost = [str(x["lap"]) for x in events if x.get("pass") and x["side"]=="defend"]
        text = f"Сближений {len(events)}"
        if won:
            text += " · ты обогнал на кр. "+", ".join(won)
        if lost:
            text += " · он обогнал на кр. "+", ".join(lost)
        rows.append((events[0].get("driver") or "Соперник",text))
    return rows


def familiar_rivals(meetings, game):
    """Across circuits keep encounters and moves, never compare raw lap times."""
    from yassno_intel import rival_key
    from collections import Counter
    result, seen = {}, set()
    for stamp, track, drivers, duels in sorted(meetings,key=lambda m:str(m[0]),reverse=True):
        if not isinstance(stamp,str) or stamp in seen:
            continue
        seen.add(stamp)
        entries = [e for e in drivers.values() if isinstance(e,dict)]
        counts = Counter(rival_key(e,game) for e in entries)
        fights = grouped_duels({"duels":duels if isinstance(duels,list) else []})
        for e in entries:
            uid = rival_key(e,game)
            if not uid or counts[uid]!=1 or e.get("player") or e.get("shared"):
                continue
            if not fights.get(uid) and not e.get("laps"):
                continue
            h = result.setdefault(uid,dict(name=e.get("driver") or "—",track=track,last=stamp,
                                         races=0,meetings=0,attack=0,defend=0,pressure=0,won=0,lost=0))
            h["races"] += 1
            if fights.get(uid):
                h["meetings"] += 1
                for event in fights[uid]:
                    side = event["side"]
                    h[side] += 1
                    if event.get("pass"):
                        h["won" if side=="attack" else "lost"] += 1
                    if side=="defend" and event.get("tight"):
                        h["pressure"] += 1
    return result


def familiar_rows(profile):
    from yassno_intel import lap_clock
    rivals = profile.get("familiar",{})
    rows = []
    for uid in sorted(rivals,key=lambda k:(rivals[k]["meetings"],rivals[k]["races"],rivals[k]["last"]),reverse=True):
        h = rivals[uid]
        if h["races"]<2 and not h["meetings"]:
            continue
        name = h["name"] + (" · по имени" if uid.startswith("name:") else "")
        info = [f'Гонок вместе {h["races"]}',str(h["track"] or "—")]
        if h["meetings"]:
            info.append(f'Обгоны  ты {h["won"]} / он {h["lost"]}')
        if h["defend"]>=3:
            info.append(f'Плотные атаки {h["pressure"]}/{h["defend"]}')
        local = profile.get("rivals",{}).get(uid)
        if local:
            info.append("Темп здесь " + lap_clock(local["pace"]))
        rows.append((name,"  ·  ".join(info)))
        if len(rows)==5:
            break
    return rows


def rival_history(sessions):
    """The caller has already matched simulator, car and track layout."""
    from yassno_intel import rival_key
    from collections import Counter
    history = {}
    seen = set()
    for data in sessions:
        if data.get("kind")!="RACE" or not isinstance(data.get("drivers"),dict):
            continue
        stamp = data.get("started")
        if not isinstance(stamp,str) or not stamp or stamp in seen:
            continue
        seen.add(stamp)
        entries = [e for e in data["drivers"].values() if isinstance(e,dict)]
        fights = grouped_duels(data)
        counts = Counter(rival_key(e,data.get("game")) for e in entries)
        for e in entries:
            uid = rival_key(e,data.get("game"))
            if not uid or counts[uid]!=1 or e.get("shared") or e.get("player"):
                continue
            laps = [r for r in e.get("laps") or [] if isinstance(r,list) and len(r)>=6
                    and number(r[0]) and r[0]>1 and not r[5] and number(r[1]) and 10<r[1]<3600]
            if len(laps)<3:
                continue
            middle = median(r[1] for r in laps)
            times = [r[1] for r in laps if abs(r[1]-middle)<.05*middle
                     and not (len(r)>10 and r[10] is True)]
            if len(times)<3:
                continue
            h = history.setdefault(uid,dict(races=0,pace=[],spread=[],errors=0,observed=0))
            events = fights.get(uid,[])
            if events:
                for k in ("meetings","attack","defend","pressure","won","lost"):
                    h.setdefault(k,0)
                h["meetings"] += 1
                for event in events:
                    h[event["side"]] += 1
                    if event.get("pass"):
                        h["won" if event["side"]=="attack" else "lost"] += 1
                    if event["side"]=="defend" and event.get("tight"):
                        h["pressure"] += 1
            h["races"] += 1
            h["pace"].append(median(times))
            h["spread"].append(pstdev(times))
            for r in laps:
                if len(r)>10 and type(r[10]) is bool:
                    h["observed"] += 1
                    h["errors"] += int(r[10])
    for h in history.values():
        for key in ("pace","spread"):
            h[key] = median(h[key])
    return history


def calibration(sessions,compound=""):
    """Use original uncorrected baselines, never compound previous adjustments."""
    stops, fuel, tyres = [],[],[]
    seen = set()
    for data in sessions:
        stamp = data.get("started")
        if not stamp or stamp in seen or data.get("kind")!="RACE" or data.get("finish_code")!=1:
            continue
        seen.add(stamp)
        log = data.get("forecast")
        if not isinstance(log,dict):
            continue
        for row in log.get("pits") or []:
            if isinstance(row,dict) and number(row.get("actual")) and 4<=row["actual"]<=120:
                stops.append(row["actual"])
        f = log.get("fuel")
        if isinstance(f,dict) and all(number(f.get(k)) for k in ("actual","base","left","burn")):
            if 1<=f["left"]<=6 and f["burn"]>0:
                bias = (f["base"]-f["actual"])/(f["left"]*f["burn"])
                if abs(bias)<=.15:
                    fuel.append(bias)
        for row in log.get("tyres") or []:
            if isinstance(row,dict) and row.get("compound","")==compound and all(number(row.get(k)) for k in ("pred","actual","distance")) and row["distance"]>=1:
                error = (row["pred"]-row["actual"])/row["distance"]
                if abs(error)<=2:
                    tyres.append(error)
    result = {}
    for key,values,tolerance,cap in (("loss",stops,3,120),("fuel",fuel,.04,.05),("wear",tyres,.35,.3)):
        values = values[:12]
        if len(values)<2:
            continue
        m = median(values)
        clean = [x for x in values if abs(x-m)<=tolerance]
        if len(clean)<max(2,.7*len(values)):
            continue
        result[key] = max(-cap,min(cap,median(clean)))
        if key=="wear":
            result["compound"] = compound
        result[key+"_n"] = len(clean)
        result[key+"_grade"] = "высокая" if len(clean)>=5 and pstdev(clean)<=tolerance/2 else "средняя"
    return result


def apply_calibration(model,frame,me,data,rates):
    if (not model or frame.get("kind")!="RACE" or frame.get("safety_flag") or frame.get("yellow")
            or (frame.get("wet") or 0)>.05 or (frame.get("rain") or 0)>.02):
        return rates
    if data.get("avg") and model.get("fuel") and data.get("n",0)>=3:
        data["raw_avg"] = data["avg"]
        data["avg"] *= 1+model["fuel"]
    compound = " / ".join(dict.fromkeys(str(t) for t in (me.get("front"),me.get("rear")) if t))
    if (rates and len(rates)==4 and model.get("wear") and frame.get("game")!="iracing"
            and model.get("compound")== (compound or frame.get("compound",""))
            and all(number(r) and r>=0 for r in rates)):
        # Keep individual wheel differences. Do not apply a second correction to iRacing.
        rates = [r+max(-.15*r,min(.15*r,model["wear"])) for r in rates]
    return rates


class ForecastAudit:
    """Freeze a pre-entry forecast, then observe an independent green pit crossing."""
    def __init__(self):
        from yassno_radio_events import PitComparison
        self.compare = PitComparison()
        self.pending = self.finish = self.entry = None
        self.last = -1.
        self.last_check = None
        self.completed = False

    def update(self,frame,me,data,values,check=None):
        import yassno_intel as intel
        t = frame.get("elapsed")
        if self.completed or not number(t) or frame.get("kind")!="RACE":
            return False
        if (me.get("garage") or frame.get("teammate_driving") or me.get("finish") in (2,3)
                or t<self.last or frame.get("safety_flag") or me.get("local_yellow")
                or (frame.get("rain") or 0)>.02 or (frame.get("wet") or 0)>.05
                or (intel.caution(frame) and not me.get("finish"))):
            if self.last>=0:
                self.__init__()
            return False
        pit = bool(me.get("in_pits"))
        if t-self.last<.09 and not me.get("finish") and pit==self.compare.inside and check is self.last_check:
            return False
        if self.last>=0 and t-self.last>1:
            self.__init__()
        self.last = t
        dirty = False
        if check and check is not self.last_check and pit:
            self.last_check = check
            data.setdefault("forecast",{}).setdefault("tyres",[]).append(dict(check))
            dirty = True
        if pit:
            self.finish = None
            if not self.compare.inside:
                self.entry = self.pending if self.pending and 0<=t-self.pending["time"]<4 else {}
                self.entry["entry_lap"] = (me.get("laps") or 0)+1
                self.pending = None
        self.compare.update(frame,me,{}, {})
        if self.entry is not None and not pit:
            row,self.entry = self.entry,None
            loss = self.compare.current_loss
            if loss and not me.get("off_track"):
                row["actual"] = round(loss,2)
                if me.get("place") and not me.get("missing_position"):
                    row["position"] = me["place"]
                data.setdefault("forecast",{}).setdefault("pits",[]).append(row)
                dirty = True
        if pit:
            return dirty
        if me.get("finish"):
            self.completed = True
            if me["finish"]==1 and self.finish and number(me.get("fuel")) and me["fuel"]>=0:
                data.setdefault("forecast",{})["fuel"] = dict(self.finish,actual=round(me["fuel"],3))
                self.finish = None
                dirty = True
            return dirty
        if not values or not 0<=t-values.get("audit_time",-100)<4:
            return dirty
        loss = values.get("audit_loss")
        if loss and not me.get("off_track"):
            self.pending = dict(time=values["audit_time"],pred=round(loss,2),
                                rank=values.get("exit_position"),lap=me["laps"]+1)
        else:
            self.pending = None
        left,burn,tank = (values.get(k) for k in ("left","avg","fuel"))
        if (not self.finish and all(number(x) for x in (left,burn,tank))
                and 1<=left<=6 and 0<burn and tank>=burn*left and values.get("n",0)>=3):
            self.finish = dict(left=left,burn=values.get("raw_avg",burn),lap=me["laps"]+1,
                               base=tank-left*values.get("raw_avg",burn),pred=tank-left*burn)
        return dirty


def forecast_rows(data):
    log = data.get("forecast")
    if not isinstance(log,dict):
        return []
    rows = []
    def add(name,row,unit,fmt=".1f"):
        if not isinstance(row,dict):
            return
        a,b = row.get("pred"),row.get("actual")
        if number(a) and number(b):
            rows.append((name,f"{a:{fmt}} → {b:{fmt}} {unit}   ·   {b-a:+{fmt}} {unit}"))
    for i,row in enumerate(log.get("pits") or [],1):
        if not isinstance(row,dict):
            continue
        add(f"Пит {i} · потери",row,"с")
        if row.get("rank") and row.get("position"):
            rows.append((f"Пит {i} · выезд",f"P{row['rank']} → P{row['position']}"))
        if number(row.get("actual")) and not row.get("pred"):
            rows.append((f"Пит {i} · замер",f"{row['actual']:.1f} с   ·   без прогноза"))
    add("Топливо на финише",log.get("fuel"),"л",".2f")
    for i,row in enumerate(log.get("tyres") or [],1):
        if isinstance(row,dict):
            wheel = row.get("wheel")
            label = ("ПЛ","ПП","ЗЛ","ЗП")[wheel] if type(wheel) is int and 0<=wheel<4 else "шины"
            if number(row.get("pred")) and number(row.get("actual")):
                rows.append((f"Шины {label} · замер {i}",f"{row['pred']:.1f}% → {row['actual']:.1f}%   ·   {row['actual']-row['pred']:+.1f} п.п."))
    return rows

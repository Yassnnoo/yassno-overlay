"""Race-only snapshots and on-demand analysis. No disk access."""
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
    sections.append(("Методика",[("Отбор","Без первого круга, питов, отмеченных вылетов и жёлтых флагов. Для темпа исключены отклонения более 7% от медианы. В старых записях часть отметок отсутствует.")]))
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


def pilot_memory(sessions, selected):
    """Build a bounded profile from local player laps, without changing the saved strategy."""
    from collections import Counter
    matches = matching_sessions(sessions,selected)
    if not matches:
        return {}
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
        return {}
    profile = dict(sessions=count,source=mode,count=len(rows),errors=sum(mistakes.values()))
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
        return {"training":notes,"trend":training_trend(matches,frame["track_len"])}
    return pilot_memory(sessions(),selected)


WHEEL_NAMES = ("Передняя левая","Передняя правая","Задняя левая","Задняя правая")


def profile_rows(p):
    if not p:
        return [("Память","Нет подходящих кругов. Проедь тренировку с включённой статистикой.")]
    rows = [("История",f"Сессий {p['sessions']}   ·   подходящих кругов для темпа {p['count']}")]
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

"""Distance-based comparison shared by the telemetry view and practice radio."""
import bisect
import math



def valid(lap, length):
    if not lap or getattr(lap,"invalid",False) or lap.pit or lap.partial or not lap.time or lap.n < 80 or length < 300:
        return False
    c = lap.c
    return (abs(lap.length-length) < max(35, length*.012) and c['d'][0] < 60
            and 5 < lap.time < 3600 and 30 < max(c['spd']) < 550
            and max(c['t']) < lap.time+3 and max(c['t']) > lap.time-3
            and all(0 <= b-a < 80 for a,b in zip(c['d'], c['d'][1:]))
            and all(0 <= b-a < 1 for a,b in zip(c['t'], c['t'][1:])))


def zones(lap):
    """Speed troughs, not official corner numbers. Merge close parts of a complex."""
    candidates = []
    end = int(lap.length)-25
    speed = {d:lap.at('spd',d) for d in range(0,end+1,5)}
    for d in range(60,end-30,5):
        v = speed[d]
        if v != min(speed[x] for x in range(d-25,d+26,5)):
            continue
        drop = max(speed[x] for x in range(max(0,d-225),d,5))-v
        rise = max(speed[x] for x in range(d,min(end,d+145)+1,5))-v
        if drop < 17 or rise < 9:
            continue
        if candidates and d-candidates[-1] < 125:
            if v < speed[candidates[-1]]:
                candidates[-1] = d
        else:
            candidates.append(d)
    return [(max(0,d-220,(candidates[i-1]+d)//2 if i else 0),d,
             min(end,d+140,(d+candidates[i+1])//2 if i+1<len(candidates) else end))
            for i,d in enumerate(candidates)]


def duration(lap, zone):
    a,_,b = zone
    return lap.at('t',b)-lap.at('t',a)


def metrics(lap, zone):
    a,d,b = zone
    low = min(range(d-35,d+36,5),key=lambda x:lap.at('spd',x))
    def onset(key, start, stop, threshold):
        return next((x for x in range(start,stop-4,2)
                     if min(lap.at(key,x),lap.at(key,x+4)) >= threshold),None)
    return (onset('brk',a,low,.1),onset('thr',low,b,.75),lap.at('spd',low))


def line_cue(lap, ref, zone):
    """Signed distance to the reference tangent, positive towards the inside."""
    a,d,b = zone
    if d-a < 85 or b-d < 65:
        return
    for lap_ in (lap,ref):
        if "x" not in getattr(lap_, "c", {}) or "z" not in lap_.c:
            return
    def pos(l,s):
        return complex(l.at("x",s),l.at("z",s))
    before = pos(ref,d-30)-pos(ref,d-65)
    after = pos(ref,d+55)-pos(ref,d+20)
    turn = (before.conjugate()*after).imag
    if not (24 < abs(before) < 46 and 24 < abs(after) < 46 and abs(turn)>400):
        return
    offsets = []
    for s in (d-70,d-55,d-35,d-20,d+10,d+30):
        tangent = pos(ref,s+7)-pos(ref,s-7)
        diff = pos(lap,s)-pos(ref,s)
        if abs(diff)>10 or not 8<abs(tangent)<21 or not 8<abs(pos(lap,s+7)-pos(lap,s-7))<21:
            return
        offsets.append((diff/tangent).imag*abs(tangent)*(1 if turn>0 else -1))
    if min(offsets[:2])>1.3 and max(offsets[4:])<min(offsets[:2])-.8:
        return "wide"
    if min(offsets[2:4])>1 and max(offsets[4:])<-.7:
        return "apex"


def compare(lap, ref, zone, distances=None):
    a,d,b = zone
    loss = duration(lap,zone)-duration(ref,zone)
    brake,gas,v = metrics(lap,zone)
    rb,rg,rv = metrics(ref,zone)
    observations = []
    cue = None
    if distances is None:
        distances = {}
    if brake is not None and rb is not None and abs(brake-rb)>=6:
        observations.append(f"Торможение на {abs(brake-rb)} м " + ("раньше" if brake<rb else "позже"))
        if brake-rb>=8 and rv-v>=4 and loss>.055:
            cue = 'earlier'
            distances[cue] = brake-rb
        if brake<rb:
            cue = 'brake'
            distances['brake'] = rb-brake
    # Initial throttle application can be late even when both traces reach 75% together.
    if not cue and loss>.09 and d+70<=b:
        def half(l):
            return next((x for x in range(d-35,d+55)
                         if min(l.at("thr",x),l.at("thr",x+4))>=.5),None)
        x,y = half(lap),half(ref)
        exit_delta = sum(lap.at("spd",p)-ref.at("spd",p) for p in (d+40,d+55,d+70))/3
        if x is not None and y is not None and x-y>=4 and exit_delta < -1:
            cue = "gas"
            distances["gas"] = x-y
            observations.append(f"Газ 50% на {x-y} м позже, выход {exit_delta:.0f} км/ч")
    if gas is not None and rg is not None and abs(gas-rg)>=6:
        observations.append(f"Газ 75% на {abs(gas-rg)} м " + ("позже" if gas>rg else "раньше"))
        if gas>rg and not cue:
            cue = 'gas'
            distances['gas'] = gas-rg
    if abs(v-rv)>=3:
        observations.append(f"Минимум {v-rv:+.0f} км/ч")
    if loss > .08 and not cue and brake is not None and rb is not None:
        def release(l):
            return max((l.at('brk',x)-l.at('brk',x+8) for x in range(a,d,4)),default=0)
        if release(lap) > release(ref)+.25:
            cue = 'release'
            observations.append("Резче отпускаешь тормоз")
    if loss>.06 and not cue and not getattr(ref,"model",False):
        cue = line_cue(lap,ref,zone)
        if cue:
            observations.append("Уже вход" if cue=="wide" else "Рано смещаешься внутрь")
        elif rv-v>=5 and abs(lap.at("spd",a)-ref.at("spd",a))<9:
            extra = sum(lap.at("brk",x)-ref.at("brk",x) for x in range(d-60,d,5))
            cue = "light" if extra>1.2 else "carry"
    if getattr(ref,"model",False):
        cue = None
        observations = [f"Минимум {v-rv:+.0f} км/ч"]
    if all({"x","z"}.issubset(getattr(item,"c",{})) for item in (lap,ref)):
        def pos(l,x):
            return complex(l.at("x",x),l.at("z",x))
        heading = pos(ref,d+10)-pos(ref,d-10)
        if abs(heading)>8 and abs(pos(lap,d+10)-pos(lap,d-10))>8:
            diff = pos(lap,d)-pos(ref,d)
            if abs(diff)<20:
                dist = abs((diff*heading.conjugate()).imag)/abs(heading)
                observations.append(f"Линии у минимума · {dist:.1f} м")
    return loss,cue,observations


ACTIONS = {"earlier":"Тормози чуть раньше", "light":"Не перетормаживай на входе",
           "carry":"Сохрани скорость в повороте", "wide":"Попробуй зайти шире",
           "apex":"Сместись к апексу чуть позже", "gas":"Открой газ чуть раньше",
           "brake":"Тормози чуть позже", "release":"Плавнее отпускай тормоз"}
TIPS = dict(ACTIONS,brake="Сдвинь торможение на пару метров позже и проверь скорость на выходе.",
            gas="На выходе попробуй плавно открыть газ чуть раньше.",
            release="Попробуй плавнее отпускать тормоз на входе.")


def report(entries, selected, ideal=False, model=None):
    """Entries are (session timestamp, file, lap). All comparisons use common distance gates."""
    ref = model or min(entries,key=lambda e:e[2].time)
    current = next(e for e in entries if e[1]==selected)
    if ref == current and not ideal and len(entries)>1:
        local = [e for e in entries if e[0]==ref[0] and e!=ref]
        if local:
            current = max(local,key=lambda e:e[2].lap)
    rows = []
    for z in zones(ref[2]):
        target = min(entries,key=lambda e:duration(e[2],z)) if ideal else ref
        loss,cue,notes = compare(current[2],target[2],z)
        rows.append((loss,z,target,cue,notes))
    rows.sort(key=lambda r:-r[0])
    history = {}
    for date,fp,lap in entries:
        history[date] = min(history.get(date,math.inf),lap.time)
    return current,ref,rows,sorted(history.items())


def coaching_session(frame):
    return frame.get("kind") == "PRACTICE" or (
        frame.get("game") == "iracing" and frame.get("kind") == "TEST"
    )


def archived_cues(records, length):
    """Cold start for pre-4.3 recordings. A cue never triggers without fresh evidence."""
    import gzip, json, zlib
    from collections import Counter
    laps = []
    attempts = 0
    for folder,data in records:
        if not coaching_session(data) or not folder.is_dir():
            continue
        for row in reversed(data.get("laps",[])):
            if not isinstance(row,dict) or type(row.get("lap"))!=int or row["lap"]<=1:
                continue
            if any(row.get(k) for k in ("off","invalid","yellow","pit","partial")):
                continue
            if attempts>=14 or len(laps)>=6:
                break
            attempts += 1
            try:
                with gzip.open(folder/f"lap{row['lap']:03d}.json.gz","rb") as f:
                    obj = json.loads(f.read(4_000_000))
                cols = obj["cols"]
                samples = list(zip(*(cols[k] for k in ("d","t","spd","thr","brk","x","z"))))
                if len(samples)<80 or any(not math.isfinite(x) for v in samples for x in v):
                    continue
                # LMU and rF2 update distance more slowly than the pedal channels.
                # Match live capture: retain the first sample at each distance.
                samples = [v for i,v in enumerate(samples) if not i or v[0]!=samples[i-1][0]]
                lap = Trace(samples)
                lap.n = len(samples)
                lap.invalid,lap.pit,lap.partial = (obj.get(k) for k in ("invalid","pit","partial"))
                lap.time = obj.get("time")
                if valid(lap,length):
                    laps.append(lap)
            except (OSError,ValueError,TypeError,KeyError,EOFError,AttributeError,zlib.error,ArithmeticError):
                continue
        if attempts>=14 or len(laps)>=6:
            break
    if len(laps)<3:
        return {}
    ref = min(laps,key=lambda x:x.time)
    repeated = Counter()
    for zone in zones(ref):
        for lap in laps:
            if lap is ref or lap.time>ref.time*1.07 or lap.length<zone[2]:
                continue
            loss,cue,_ = compare(lap,ref,zone)
            if cue and .09<loss<1.8:
                repeated[zone[1],cue] += 1
    return {k:dict(status="open",base=0,count=1) for k,n in repeated.items() if n>=2}


class Practice:
    """Match personal history to live evidence, keeping traces within this session."""
    def __init__(self):
        self.number = self.best = self.focus = self.reference = None
        self.resolve_turn = None
        self.loading = False
        self.trend = {}
        self.race_goal = self.completed_goal = None
        self.checked_laps = -1
        self.incoming = None
        self.memory = {}
        self.recalled = set()
        self.returning = False
        self.notes = []
        self.gains = {}
        self.last_tip = None
        self.tip_count = 0
        self.tip_laps = {}
        self.refs = {}
        self.program = {}
        self.dirty = False
        self.reset_run()
        self.last = -math.inf
        self.last_lap = -100
        self.ready = False
        self.samples = []
        self.streak = 0

    def load_memory(self, folder, frame, me):
        """One background read per practice. Only the driving thread mutates the coach."""
        if (self.loading or not folder or not me.get("driver") or not frame.get("track_len")
                or not frame.get("track") or not (me.get("model") or me.get("vehicle"))):
            return
        import threading
        self.loading = True
        frame = {k:frame.get(k) for k in ("kind","game","track","track_len","track_config")}
        me = {k:me.get(k) for k in ("driver","model","vehicle","cls")}
        def read():
            import yassno_debrief as db
            try:
                profile = db.read_pilot(folder,frame,me,training=True)
                self.trend = profile.get("trend",{})
                self.race_goal = profile.get("race_goal")
                self.incoming = profile.get("training",{})
            except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
                self.incoming = {}
        threading.Thread(target=read,daemon=True,name="coach-history").start()

    def attach_memory(self):
        if self.incoming is None:
            return
        for (dist,cue),info in self.incoming.items():
            zone = min(self.zones,key=lambda z:abs(z[1]-dist),default=None)
            if zone and abs(zone[1]-dist)<=40:
                if info["status"]=="open":
                    self.recalled.add((zone,cue))
                self.memory.setdefault((zone,cue),dict(info))
        self.incoming = None

    def remember(self, zone, cue, status, a, b, base, gain=0.):
        old = self.memory.get((zone,cue),{})
        count = old.get("count",0) if old.get("status")=="open" else 0
        self.memory[zone,cue] = dict(status=status,a=a,b=b,base=base,gain=gain,count=count+1)
        self.notes.append([round(zone[1]),cue,status,a,b,round(base,4),round(gain,3)])
        if status=="done":
            self.recalled.discard((zone,cue))
        self.gains.pop((zone,cue),None)

    def check_goal(self,data):
        if not self.race_goal or not coaching_session(data):
            return
        laps = data.get("laps",[])
        if len(laps)==self.checked_laps:
            return
        import yassno_debrief as db
        self.checked_laps = len(laps)
        success = []
        if db.goal_streak(self.race_goal,laps,success)==3:
            from statistics import median
            goal,self.race_goal = self.race_goal,None
            times = [r[goal["key"]] for r in laps if success[0]-2<=r["lap"]<=success[0]]
            self.completed_goal = dict(goal,gain=goal["base"]-median(times))

    def brief(self):
        if self.race_goal:
            import yassno_debrief as db
            return db.goal_rows(self.race_goal)
        # Old advice is only a target for observation until verified on track.
        history = self.incoming or {}
        todo = sorted(((v.get("count",0),dist,cue) for (dist,cue),v in history.items()
                       if v.get("status")=="open"),reverse=True)
        rows = []
        for _,dist,cue in todo:
            if all(abs(dist-other)>40 for other,_ in rows):
                rows.append((dist,cue))
            if len(rows)==3:
                break
        return [(f"{dist:.0f} м",ACTIONS[cue]) for dist,cue in rows]

    def assign(self,current,lap):
        # Lock the exercise until three clean exits. Queue only confirmed corners.
        active = self.focus[0] if self.focus else None
        pool = {key:value for key,value in current.items()
                if key[0]!=active and not any(t["done"] and z==key[0] for z,t in self.program.items())}
        while pool:
            key = self.choose(pool)
            if not key:
                break
            z,cue = key
            if z not in self.program and len(self.program)<3:
                base = duration(lap,z)
                target = min(base-min(.08,pool[key]/2),duration(self.refs[z],z)+.10)
                self.program[z] = dict(distance=z[1],cue=cue,base=base,target=target,
                                       streak=0,gain=0.,done=False,attempts=0)
                self.remember(z,cue,"open",z[0],z[2],base)
                self.dirty = True
            pool = {k:v for k,v in pool.items() if k[0]!=z}
        if not self.focus:
            for z,t in self.program.items():
                if not t["done"]:
                    self.focus = (z,t["cue"],t["base"])
                    self.streak = t["streak"] = 0
                    break

    def grade(self,lap):
        if not self.focus or self.graded:
            return
        z,cue,base = self.focus
        task = self.program.get(z)
        if not task or lap.length<z[2] or self.samples[0][0]>z[0]+5:
            return
        self.graded = True
        elapsed = duration(lap,z)
        gain = base-elapsed
        speed_ok = lap.at("spd",z[2])>=self.refs[z].at("spd",z[2])-8
        good = elapsed<=task["target"] and 0<gain<1.8 and speed_ok
        key = z,cue
        self.streak = self.streak+1 if good else 0
        if good:
            self.gains[key] = min(gain,self.gains.get(key,gain))
        else:
            self.gains.pop(key,None)
        task.update(streak=self.streak,done=self.streak==3,attempts=task["attempts"]+1,
                    gain=self.gains.get(key,0.))
        self.dirty = True
        action = ACTIONS[cue]
        new,loss = None,0.
        if not good:
            loss,new,_ = compare(lap,self.refs[z],z)
            if not speed_ok:
                action = "Сохрани скорость на выходе"
            elif new and .09<loss<1.8:
                action = ACTIONS[new]
        self.adjustment = new if not good and speed_ok and .09<loss<1.8 else None
        if task["done"]:
            self.adjustment = None
            self.remember(z,cue,"done",z[0],z[2],base,task["gain"])
            self.focus = None
        return z,action,gain,self.streak

    def result_rows(self):
        return [dict(t) for t in self.program.values()]

    def extra_tip(self, key, loss, number):
        return (self.last_tip and self.tip_laps.get(self.last_tip[0]) == number-1
                and loss >= .20 and number-self.tip_laps.get(key[0], -100) >= 3)

    def choose(self,current):
        candidates = []
        for key,loss in current.items():
            info = self.memory.get(key,{})
            hits = sum(key in past for past in self.losses)
            if info.get("status")=="done":
                if hits<2:
                    continue
            elif not hits and not info:
                # A clear pedal difference against a clean trace needs no second failure.
                metres = self.deltas.get(key,(0,None))[1]
                if not metres or metres<8 or loss < (.18 if self.refs.get(key[0]) is self.reference and self.reference else .35):
                    continue
            # History breaks close calls. A substantially larger new loss still wins.
            bonus = min(.18,.06*info.get("count",0)) if info.get("status")=="open" else 0
            if bonus and self.trend.get("cue")==key[1]:
                bonus += .03 if self.trend.get("delta",0)<-.05 else .08
            # On the next lap, prefer a different confirmed loss over a repeat.
            extra = (self.number is not None and self.number == self.last_lap
                     and self.extra_tip(key,loss,self.number+1))
            candidates.append((bool(extra),loss+bonus,key))
        return max(candidates)[-1] if candidates else None

    def reset_run(self):
        self.graded = False
        self.progress = self.response = self.adjustment = None
        for task in self.program.values():
            if not task["done"] and task["streak"]:
                task.update(streak=0,gain=0.)
                self.dirty = True
        self.gains.clear()
        self.card = None
        self.deltas = {}
        self.history = []
        self.losses = []
        self.praise = None
        self.focus = None
        self.streak = 0

    def finish(self, length):
        if not self.ready or len(self.samples)<80 or self.samples[0][0]>60 or self.samples[-1][0]<length-60:
            self.reset_run()
            return
        lap = Trace(self.samples)
        self.praise = None
        if not self.best:
            ref = self.reference
            comparable = ref and abs(ref.length-length)<40 and .92*lap.time < ref.time < 1.05*lap.time
            self.best = ref if comparable and ref.time < lap.time else lap
            self.zones = zones(self.best)
            self.refs = {z:self.best for z in self.zones}
        self.attach_memory()
        self.grade(lap)
        self.graded = False
        # Keep the distance gates fixed so moving the speed minimum cannot hide a repeat.
        current = {}
        self.deltas = {}
        for z in self.zones:
            distances = {}
            ref = self.refs[z]
            loss,cue,_ = compare(lap,ref,z,distances)
            if loss < 0 and lap.at("spd",z[2]) >= ref.at("spd",z[2])-8:
                self.refs[z] = lap
            if cue and (.055 if cue=="earlier" else .09) < loss < 1.8:
                current[z,cue] = loss
                self.deltas[z,cue] = (loss, distances.get(cue))
        self.assign(current,lap)
        self.history = self.history[-1:]+[lap]
        if not self.program and not current and not any(self.losses[-1:]) and len(self.history)==2:
            old,prev = self.history
            gain,z = max(((duration(old,z)-duration(prev,z),z) for z in self.zones),
                         default=(0,None))
            if .10 < gain < 1.8:
                self.praise = (z,duration(old,z),gain)
        self.losses = self.losses[-1:]+[current]
        if lap.time < self.best.time:
            self.best = lap

    def room_for_reaction(self, frame, me):
        # Reserve time for the recording, radio cooldown and the next corner call.
        d,length,speed = me.get("lap_dist"),frame.get("track_len"),me.get("speed")
        if d is None or not length or not speed:
            return not self.focus and not self.praise
        if any(z[0]<=d<=z[2] or (z[0]-d)%length < 6*speed for z in getattr(self,"zones",())):
            return False
        return not self.focus or (self.focus[0][0]-d)%length > 30*speed

    def tick(self, frame, me, now, free):
        if not coaching_session(frame):
            self.ready = False
            self.number = None
            self.reset_run()
            return
        number,length = me.get("laps"),frame.get("track_len") or 0
        d = me.get("lap_dist")
        inp = frame.get("inputs") or {}
        if number is None or d is None or length < 300 or me.get("garage") or me.get("in_pits") or not inp:
            self.ready = False
            self.samples.clear()
            self.streak = 0
            self.number = None
            self.reset_run()
            return
        if number != self.number:
            if self.number is not None and number == self.number+1:
                self.finish(length)
                self.ready = d < 60
            else:
                self.ready = False
                self.reset_run()
            self.number = number
            self.samples = []
        if not self.ready:
            return
        if (me.get("off_track") or me.get("lap_invalid") or me.get("local_yellow")
                or (frame.get("yellow") or 0)>0 or frame.get("safety_flag") or frame.get("game_phase")==6):
            self.ready = False
            self.reset_run()
            return
        speed = me.get("speed") or 0
        if speed < 5 or (self.samples and (now-self.samples[-1][1]>1 or d < self.samples[-1][0]-10)):
            self.ready = False
            self.reset_run()
            return
        if not self.samples or d > self.samples[-1][0]:
            x,z = me.get("coach_pos",me.get("pos")) or (0,0)
            self.samples.append((d,now,speed*3.6,inp.get('thr') or 0,inp.get('brk') or 0,x,z))
        if self.focus and not self.graded and self.focus[0] in self.program and d>=self.focus[0][2] and len(self.samples)>2:
            result = self.grade(Trace(self.samples))
            if result:
                zone,action,gain,count = result
                self.progress = (now+4.5,zone,action,gain,count)
                if count in (1,3):
                    self.response = (now+3.5,count,zone,action,gain)
        if self.response:
            expiry,count,z,action,gain = self.response
            if now>expiry:
                self.response = None
            elif (free and number>self.last_lap and now-self.last>=30
                  and abs(inp.get("steer") or 0)<=.12 and (inp.get("brk") or 0)<=.04
                  and not any(0<(other[0]-d)%length<speed*4 or other[0]<d<other[2]
                              for other in self.zones if other!=z)
                  and (count==3 or number>self.last_lap+1)):
                self.response = None
                self.last_lap,self.last = number,now
                self.card = (f"≈{z[1]} м",action,gain,count)
                return "coach.triple" if count==3 else "coach.better"
        if not free or number <= self.last_lap:
            return
        if number == self.last_lap+1:
            if self.praise or not self.focus or now-self.last < 30:
                return
            key = self.focus[:2]
            if not self.extra_tip(key,self.deltas.get(key,(0,None))[0],number):
                return
        if abs(inp.get('steer') or 0)>.12 or (inp.get('brk') or 0)>.04:
            return
        if self.praise:
            z,baseline,previous = self.praise
            if d >= z[2]:
                self.praise = None
                if d-z[2] <= speed*2 and len(self.samples)>2 and self.samples[0][0]<=z[0]:
                    gain = baseline-duration(Trace(self.samples),z)
                    if .10 < gain < 1.8 and .10 < previous < 1.8:
                        marker = self.resolve_turn(frame,z[1],z[1]) if self.resolve_turn else ""
                        self.last_lap,self.last = number,now
                        self.focus = None
                        self.streak = 0
                        self.card = (marker or f"≈{z[1]} м от старта","Два круга с выигрышем",gain,previous)
                        return "coach.done"
            return
        if not self.focus or self.streak or self.graded:
            return
        zone,cue,_ = self.focus
        cue = self.adjustment or cue
        if self.last_tip==(zone,cue) and self.tip_count>=2 and number-self.last_lap<4:
            return
        # Early first turns may have less than four seconds after the timing line.
        lead = (zone[0]-d)%length/max(1,speed)
        if not (3.8 < lead < 5.8 or (zone[0]<330 and d<zone[0] and 2.7<lead<=3.8)):
            return
        # Do not refer to the next turn while a different corner is still ahead.
        if any(0 < (z[1]-d)%length < (zone[1]-d)%length
               for z in getattr(self,"zones",()) if z!=zone):
            return
        marker = self.resolve_turn(frame,d,zone[1]) if self.resolve_turn else ""
        if marker is None:
            return
        loss,metres = self.deltas.get((zone,cue),(None,None))
        action = ACTIONS[cue]
        if metres and cue=="gas":
            action = f"Газ чуть раньше · около {round(metres)} м"
        self.card = (marker or f"≈{zone[1]} м от старта",action,loss,metres if cue=="brake" else -metres if cue=="earlier" and metres else None)
        self.last_lap,self.last = number,now
        self.returning = (zone,cue) in self.recalled
        self.tip_count = self.tip_count+1 if self.last_tip==(zone,cue) else 1
        self.last_tip = (zone,cue)
        self.tip_laps[zone] = number
        return 'coach.'+cue


class Trace:
    def __init__(self,samples):
        self.data = dict(zip(('d','t','spd','thr','brk','x','z'),zip(*samples)))
        self.c = self.data
        self.length = samples[-1][0]
        self.time = samples[-1][1]-samples[0][1]

    def at(self,key,d):
        ds = self.data['d']
        i = min(len(ds)-1,max(1,bisect.bisect_right(ds,d)))
        v = self.data[key]
        return v[i-1]+(v[i]-v[i-1])*max(0,min(1,(d-ds[i-1])/(ds[i]-ds[i-1])))

def driving_detail(lap,ref,zone,straight_end):
    """Measure a corner and the following acceleration zone at equal distances."""
    start,mid,end = zone
    loss = duration(lap,zone)-duration(ref,zone)
    brake,gas,v = metrics(lap,zone)
    rb,rg,rv = metrics(ref,zone)
    # A pedal already pressed at the start has no observed onset.
    braking = brake-rb if brake and rb and min(brake,rb)>start+2 else None
    throttle = gas-rg if gas and rg and max(lap.at("thr",gas-2),ref.at("thr",rg-2))<.75 else None
    def speed_delta(x):
        return sum(lap.at("spd",x+j)-ref.at("spd",x+j) for j in (-8,0,8))/3
    entry = speed_delta(start+10)
    exit_speed = speed_delta(end-10)
    extra = 0.
    stop = min(end+300,straight_end,lap.length-5,ref.length-5)
    for x in range(end,int(stop),10):
        if max(lap.at("brk",x),ref.at("brk",x))>.12:
            stop = x
            break
    if stop-end>=70:
        extra = duration(lap,(end,end,stop))-duration(ref,(end,end,stop))
    def release(l):
        return max((l.at("brk",x)-l.at("brk",x+10) for x in range(start,mid,4)),default=0)
    def corrections(l):
        # Ignore sensor noise and small oscillations around a held steering angle.
        vals = [l.at("str",x) for x in range(mid-70,end,5)]
        threshold = max(.035,.18*max(map(abs,vals)))
        last,direction,turns = vals[0],0,0
        for val in vals[1:]:
            delta = val-last
            if direction*delta>0:
                last = val
            elif abs(delta)>=threshold:
                turns += 1
                last,direction = val,1 if delta>0 else -1
        return max(0,turns-2)
    def gear(l):
        gears = [l.at("gear",mid+j) for j in (-12,-6,0,6,12)]
        g = round(gears[2])
        return g if 1<=g<=10 and all(abs(x-g)<.05 for x in gears) else None
    g,h = gear(lap),gear(ref)
    steer = corrections(lap)-corrections(ref)
    release_diff = release(lap)-release(ref)
    facts = []
    code = None
    if loss>=.09:
        if braking is not None and braking>=9 and abs(entry)<10 and v-rv<=-3:
            code = "late"
            facts = [f"Торможение на {braking} м позже", "Начни чуть раньше"]
        elif throttle is not None and throttle>=7 and v-rv>=3 and exit_speed<=-3:
            code = "rush"
            facts = [f"В середине +{v-rv:.0f} км/ч, на выходе {exit_speed:.0f}", "Сбавь на входе"]
        elif exit_speed<=-4 and extra>.08:
            code = "exit"
            facts = [f"Выход {exit_speed:.0f} км/ч",f"На прямой ещё +{extra:.2f} с"]
        elif throttle is not None and throttle>=7 and exit_speed<=-2:
            code = "gas"
            facts = [f"Газ 75% на {throttle} м позже", "Попробуй открыться раньше"]
        elif braking is not None and braking<=-8 and abs(entry)<7 and v-rv<=3:
            code = "early"
            facts = [f"Торможение на {-braking} м раньше", "Попробуй чуть позже"]
        elif release_diff>.25 and brake and rb:
            code = "release"
            facts = ["Резче отпускаешь тормоз","Попробуй плавный сброс"]
        elif steer>=2:
            code = "steer"
            facts = [f"Лишних коррекций рулём относительно эталона — {steer}","Попробуй плавнее"]
        elif g and h and g!=h and exit_speed<=-2:
            code = "gear"
            facts = [f"Передача {g} вместо {h}",f"На выходе {exit_speed:.0f} км/ч"]
        elif v-rv<=-4 and abs(entry)<10:
            code = "slow"
            facts = [f"Минимум скорости ниже на {rv-v:.0f} км/ч","Сравни линии"]
    return dict(zone=zone,code=code,loss=loss,brake=braking,gas=throttle,
                minimum=v-rv,exit=exit_speed,extra=extra,gear=(g,h),steer=steer,
                release=release_diff,text=". ".join(facts))


def driving_review(lap,ref,areas,peers):
    details = [driving_detail(lap,ref,z,areas[i+1][0] if i+1<len(areas) else ref.length)
               for i,z in enumerate(areas)]
    if not details:
        return details,None
    focus = max(details,key=lambda d:d["loss"])
    if not focus["code"]:
        return details,None
    i = areas.index(focus["zone"])
    end = areas[i+1][0] if i+1<len(areas) else ref.length
    hits = sum(driving_detail(sample,ref,focus["zone"],end)["code"]==focus["code"] for sample in peers)
    if len(peers)>=2:
        if hits>=2 and hits*2>=len(peers):
            focus["trend"] = f"Повтор · {hits+1} из {len(peers)+1} кр."
        elif not hits:
            focus["trend"] = f"Только на этом из {len(peers)+1} кр."
    return details,focus


def training_sample(lap, areas):
    """Split at fixed midpoints between turns. Use the actual finish timestamp."""
    cuts = [(a[1]+b[1])//2 for a,b in zip(areas,areas[1:])]
    times = [0.] + [lap.at("t",d) for d in cuts] + [lap.time]
    return ([b-a for a,b in zip(times,times[1:])],
            [duration(lap,z) for z in areas])


def training_summary(samples):
    """Each numbered lap contributes full splits and separate measured turn times."""
    if not samples:
        return None
    count = len(next(iter(samples.values()))[0])
    rows = {n:(splits,turns) for n,(splits,turns) in samples.items()
            if len(splits)==len(turns)==count and all(math.isfinite(x) and x>0 for x in (*splits,*turns))}
    if len(rows)<2 or not count:
        return None
    ideal = sum(min(col) for col in zip(*(s for s,_ in rows.values())))
    goals = []
    for i in range(count):
        times = {n:t[i] for n,(_,t) in rows.items()}
        seq = sorted(times.values())
        limit = math.ceil((seq[0]+.10)*100)/100
        q = len(seq)//5
        spread = seq[-1-q]-seq[q]
        streak = best = 0
        prev = None
        for n in sorted(times):
            if prev is None or n!=prev+1:
                streak = 0
            streak = streak+1 if times[n]<=limit else 0
            best = max(best,streak)
            prev = n
        goals.append(dict(limit=limit,best=seq[0],source=min(times,key=times.get),
                          streak=min(3,best),spread=spread,unstable=len(seq)>=4 and spread>.25))
    return dict(ideal=ideal,count=len(rows),goals=goals)


def corner_view(a,b,zone):
    """Keep both paths in the same world frame, or plot speed when XY is absent."""
    start,mid,end = zone
    ds = list(range(start,end,2))+[end]
    paths = [[complex(l.at("x",d),l.at("z",d)) for d in ds] for l in (a,b)]
    for path in paths:
        travel = sum(abs(p-q) for p,q in zip(path,path[1:]))
        if not .45*(end-start)<travel<1.6*(end-start):
            return False,[[(d,l.at('spd',d)) for d in ds] for l in (a,b)]
    axis = paths[1][-1]-paths[1][0]
    axis = axis.conjugate()/abs(axis) if abs(axis)>1 else 1.
    return True,[[(z.real,z.imag) for z in (p*axis for p in path)] for path in paths]

def disk_paths(session,folder=None):
    """Match an iRacing recording using layout, car, local start, lap numbers and times."""
    from datetime import datetime
    from pathlib import Path
    from yassno_strategy import ibt_record
    import struct
    if session.get("game")!="iracing" or not session.get("track_len"):
        return {}
    folder = Path(folder) if folder else Path.home()/"Documents"/"iRacing"/"telemetry"
    try:
        start = datetime.fromisoformat(session["started"])
        files = list(folder.glob("*.ibt"))
    except (OSError,ValueError,TypeError,KeyError):
        return {}
    candidates = []
    for path in files:
        try:
            delay = (datetime.strptime(path.stem[-19:],"%Y-%m-%d %H-%M-%S")-start).total_seconds()
        except (ValueError,TypeError):
            continue
        if -900<=delay<=3600:
            candidates.append((abs(delay),path))
    laps = {r["lap"]:r["time"] for r in session["laps"] if r.get("time")}
    length = session["track_len"]
    choice = (None,session.get("model"),f'{session.get("track")} · {round(length)} м')
    for _,path in sorted(candidates)[:6]:
        tracks = {}
        def sample(n,pos,t,get):
            if n in laps and 0<=pos<=1:
                tracks.setdefault(n,[]).append((pos*length,get("Lat"),get("Lon")))
        try:
            data = ibt_record(path,choice,sample=sample)
        except (OSError,ValueError,IndexError,KeyError,struct.error,OverflowError,TypeError):
            continue
        if not data:
            continue
        matching = [r["lap"] for r in data["laps"] if r["lap"] in laps and
                    abs(laps[r["lap"]]-r["time"])<.05]
        if len(matching)<2:
            continue
        out = {}
        for n in matching:
            rows = tracks.get(n,[])
            if len(rows)<80 or rows[0][0]>50 or rows[-1][0]<length-50:
                continue
            if any(not (-90<=a<=90 and -180<=b<=180 and (a or b)) for _,a,b in rows):
                continue
            if any(not 0<=q[0]-p[0]<60 for p,q in zip(rows,rows[1:])):
                continue
            if not out:
                _,lat,lon = rows[0]
            out[n] = ([d for d,_,_ in rows],[(b-lon)*111320*math.cos(math.radians(lat)) for _,a,b in rows],
                      [(a-lat)*110574 for _,a,b in rows])
        if out:
            return out
    return {}


def with_path(lap,coords):
    """Enrich a local view only. Never change cached TLap instances."""
    import copy
    if not coords or any(lap.c["x"]) or any(lap.c["z"]):
        return lap
    view = copy.copy(lap)
    view.c = lap.c.copy()
    ds,xs,zs = coords
    for key,vals in (("x",xs),("z",zs)):
        result = []
        for d in lap.c["d"]:
            j = min(len(ds)-1,max(1,bisect.bisect_right(ds,d)))
            t = min(1,max(0,(d-ds[j-1])/max(.001,ds[j]-ds[j-1])))
            result.append(vals[j-1]+t*(vals[j]-vals[j-1]))
        view.c[key] = result
    return view

def summary_rows(data):
    if not coaching_session(data) or not isinstance(data.get("training_tasks"),list):
        return []
    rows = []
    for task in data["training_tasks"][:3]:
        if not isinstance(task,dict):
            continue
        cue = task.get("cue")
        if not isinstance(cue,str) or cue not in ACTIONS or not all(
                type(task.get(k)) in (int,float) and math.isfinite(task[k])
                for k in ("gain","distance","target","streak")):
            continue
        done = task.get("done") and task["streak"]==3
        name = f'{task["distance"]:.0f} м   ·   {ACTIONS[cue]}'
        if done:
            status = f'Готово   3/3   ·   Выигрыш не менее {task["gain"]:.2f} с за прохождение'
        else:
            status = f'Продолжить   {task["streak"]}/3   ·   Цель на участке {task["target"]:.3f} с'
        rows.append((name,status,done))
    return rows

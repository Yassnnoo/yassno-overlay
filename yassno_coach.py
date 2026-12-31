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

    def evaluate(self, lap, current):
        # Same distance gates on both laps. Never credit an incomplete or slower exit.
        for key,info in list(self.memory.items()):
            z,cue = key
            if info["status"]!="open" or not info["base"]:
                continue
            a,b = info["a"],info["b"]
            gain = info["base"]-duration(lap,(a,z[1],b))
            clean = (key not in current and self.samples[0][0]<=a and lap.length>=b
                     and .08<gain<1.8 and lap.at("spd",b)>=self.refs[z].at("spd",b)-8)
            if not clean:
                self.gains.pop(key,None)
            elif key in self.gains:
                self.remember(z,cue,"done",a,b,info["base"],min(gain,self.gains[key]))
                if self.focus and self.focus[:2]==key:
                    self.focus = None
                    self.streak = 0
            else:
                self.gains[key] = gain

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
        self.evaluate(lap,current)
        if self.focus:
            z,cue,baseline = self.focus
            self.streak = self.streak+1 if (z,cue) not in current and duration(lap,z) < baseline-.08 else 0
            if not self.streak and (z,cue) not in current:
                self.focus = None
        choice = self.choose(current)
        if (choice and self.streak and self.focus and choice[0]!=self.focus[0]
                and current[choice]>=.20):
            self.streak = 0
        if choice and not self.streak:
            z,cue = choice
            if not self.focus or self.focus[:2]!=choice:
                baseline = duration(lap,z)
                self.focus = (z,cue,baseline)
                self.remember(z,cue,"open",z[0],z[2],baseline)
                self.streak = 0
        self.history = self.history[-1:]+[lap]
        # Check the second gain on the actual exit, never announce it a lap later.
        if self.focus and self.streak:
            z,_,baseline = self.focus
            self.praise = (z,baseline,baseline-duration(lap,z))
        elif not self.focus and not current and not any(self.losses[-1:]) and len(self.history)==2:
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
        if not self.focus or self.streak:
            return
        zone,cue,_ = self.focus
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

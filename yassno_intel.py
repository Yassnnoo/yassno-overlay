"""Race Intelligence. Consume normalised scoring snapshots, never poll the simulators."""
from collections import deque
import hashlib
from dataclasses import dataclass, field
import json
from statistics import median
import math
import time

import yassno_settings as profiles


PACE_COLUMNS = profiles.PACE_COLUMNS
WINDOWS = (3, 5, 10)


def valid(t):
    return isinstance(t, (int, float)) and 5 < t < 3600


def loss_seconds(value):
    try:
        seconds = float(str(value).replace(",", "."))
        return seconds if 0 < seconds <= 3600 else None
    except (ValueError, TypeError):
        return None


def car_layout(game, me):
    """Use a stable car identifier, never the driver's name alone."""
    def clean(value):
        return " ".join(str(value or "").split()).casefold()
    model = clean(me.get("car_path") if game=="iracing" else "") or clean(me.get("model"))
    if not model or model=="unknown":
        import re
        vehicle = clean(me.get("vehicle") or me.get("car"))
        model = re.sub(r"(?:^#\d+\s*|\s+#\d+$)", "", vehicle).strip()
        if game=="rf2" and model==clean(me.get("driver")) and me.get("cls"):
            number = re.search(r"#(\d+)",vehicle)
            if number and clean(me["cls"])!="unknown":
                return "car:rf2:" + clean(me["cls"]) + " #" + number.group(1)
        if not model or model in ("unknown", clean(me.get("driver"))):
            return None
        if game=="rf2" and me.get("cls"):
            model = clean(me["cls"]) + " · " + model
    return "car:" + game + ":" + model


def identity(frame, me):
    game = frame.get("game")
    model = me.get("model")
    car = model or me.get("vehicle") or me.get("cls")
    if not model and game == "rf2" and me.get("cls"):
        car = f"{me['cls']} · {car}"
    track = frame.get("track", "")
    length = frame.get("track_len") or 0
    if 100 <= length <= 1e6:
        track += f" · {round(length)} м"
    return game, str(car or ""), track


def plan_file(choice):
    name = hashlib.sha256(json.dumps(choice, ensure_ascii=False).encode()).hexdigest()
    return profiles.settings_dir() / "race-plans" / (name + ".json")


def save_plan(choice, race, plan):
    """The selected plan's individual service costs, never the sum of all stops."""
    data = {"key": list(choice), "fixed": race.pit if race.service == "fixed" else None,
            "stops": [[leg.last, leg.cost] for leg in plan.legs[:-1]]}
    profiles._copy(plan_file(choice), json.dumps(data, ensure_ascii=False, allow_nan=False).encode())
    return data


def next_loss(plan, stops):
    visits = plan.get("stops") or []
    if 0 <= stops < len(visits):
        return loss_seconds(visits[stops][1])
    return loss_seconds(plan.get("fixed"))


def caution(frame):
    return frame.get("yellow", 0) > 0 or frame.get("game_phase") in (6, 7, 8, 9)


def in_lane(car):
    return bool(car.get("in_pits") or car.get("garage") or car.get("pit_state") in (2, 3, 4))


@dataclass
class History:
    laps: int
    stops: int
    last: float
    driver: str
    dirty: bool = True                  # never seed a partial lap when joining
    pending: tuple | None = None
    samples: deque = field(default_factory=lambda: deque(maxlen=18))
    pace: float | None = None
    window: int = 0

    # Keep standings pace across stops, but never mix stints in a radio answer.
    stint_start: int | None = None
    entry: int | None = None
    stints: deque = field(default_factory=lambda: deque(maxlen=6))
    recent: deque = field(default_factory=lambda: deque(maxlen=5))
    tracking: bool = False
    sectors: deque = field(default_factory=lambda: deque(maxlen=5))

    # A visit alone cannot date a set. Require four fresh readings after service.
    tyre_lap: int | None = None
    tread: tuple | None = None
    before_service: tuple | None = None
    service_lap: int | None = None

    def track_tyres(self,car,stops):
        lap = car["laps"]
        if (car.get("garage") or car.get("missing_position") or lap-self.laps>1
                or stops not in (self.stops,self.stops+1)):
            self.tyre_lap = self.tread = self.before_service = self.service_lap = None
            return
        if in_lane(car) or stops!=self.stops:
            if self.service_lap is None:
                self.before_service = self.tread
                self.tyre_lap = self.tread = None
            self.service_lap = lap
            return
        wear = car.get("tyre_wear")
        if (not wear or len(wear)!=4 or not all(isinstance(w,(float,int)) and 0<w<=1 for w in wear)
                or any(not w.get("wear_known",True) for w in car.get("wheels") or [])):
            return
        if self.service_lap is not None:
            if lap-self.service_lap<=1 and self.before_service:
                if min(wear)>=.975 and all(w-b>=.025 for w,b in zip(wear,self.before_service)):
                    self.tyre_lap = self.service_lap
                    self.before_service = self.service_lap = None
            if self.service_lap is not None and lap>self.service_lap:
                self.before_service = self.service_lap = None
        elif lap==0 and not stops and min(wear)>=.99:
            self.tyre_lap = 0
        elif self.tread and any(w-b>.025 for w,b in zip(wear,self.tread)):
            self.tyre_lap = None
        self.tread = tuple(wear)

    def tyre_age(self):
        if self.tyre_lap is not None and self.entry is None:
            return max(0,self.laps-self.tyre_lap)

    def track_stop(self, car, stops):
        lap = car["laps"]
        if not self.tracking:
            self.tracking = True
            if not stops and lap<=1:
                self.stint_start = 0
        if in_lane(car) and not car.get("garage") and self.entry is None:
            self.entry = lap+1
        if stops != self.stops:
            # A counter jump after lost telemetry gives no reliable stop lap.
            if stops == self.stops+1 and lap>0 and not car.get("garage"):
                mark = self.entry if self.entry is not None else lap
                if self.stint_start is not None and mark>self.stint_start:
                    self.stints.append(mark-self.stint_start)
                self.stint_start = mark
            else:
                self.stint_start = None
                self.stints.clear()
            self.recent.clear()
            self.sectors.clear()
        if not in_lane(car) or car.get("garage"):
            self.entry = None

    def stint_pace(self):
        times = list(self.recent if self.tracking else self.samples)[-5:]
        if len(times)<3:
            return None
        centre = median(times)
        clean = [t for t in times if abs(t-centre)<=max(2.,centre*.04)]
        if len(clean)<3:
            return None
        pace = median(clean)
        return pace,len(clean),median(abs(t-pace) for t in clean)

    def exit_pace(self):
        """Short-lived pace evidence after an observed pit, never qualifying history."""
        if (not self.tracking or not self.stops or not self.stint_start or self.entry is not None
                or self.dirty or not 1<=self.laps-self.stint_start<=6):
            return None
        if len(self.recent)==2:
            a,b = self.recent
            if valid(a) and valid(b) and abs(a-b)<=.45:
                return (a+b)/2,2,max(.35,abs(a-b))
        return self.stint_pace()

    def pit_window(self, total):
        if self.stint_start is None or not self.stints or self.entry is not None:
            return None
        lengths = [x for x in self.stints if x>=4][-3:]
        if not lengths or self.stints[-1]<4:
            return None
        typical = median(lengths)
        if max(lengths)-min(lengths)>max(3,typical*.25):
            return None
        centre = self.stint_start+round(typical)
        radius = max(2,round(.15*typical)) if len(lengths)==1 else max(1,round((max(lengths)-min(lengths))/2))
        if total and 0<total<100000 and centre>=total:
            return None
        lo,hi = max(self.laps+1,centre-radius),centre+radius
        if total and 0<total<100000:
            hi = min(hi,int(total)-1)
        return (lo,hi) if lo<=hi else None

    def mean(self, window):
        if self.window != window:
            self.window = window
            self.pace = None
            if len(self.samples) >= window:
                center = median(self.samples)
                clean = [t for t in self.samples if abs(t - center) <= max(2., center * .10)]
                if len(clean) >= window:
                    self.pace = sum(clean[-window:]) / window
        return self.pace

    def observe(self, car, now, neutral, live_wear=True):
        laps, last = car["laps"], car["last"]
        stops = car.get("pitstops", 0)
        if live_wear:
            self.track_tyres(car,stops)
        self.track_stop(car,stops)
        pit = in_lane(car) or stops != self.stops
        bad = (pit or neutral or car.get("lap_invalid") or car.get("off_track")
               or car.get("local_yellow") or car.get("missing_position"))
        if laps != self.laps:
            # Scoring may publish the lap counter before the new lap time.
            complete = laps == self.laps + 1 and not (self.dirty or bad)
            self.pending = (now, self.last) if complete else None
            self.laps = laps
            self.dirty = bool(bad)
        self.stops = stops
        self.dirty |= bool(bad)
        if self.pending:
            start, old = self.pending
            if bad:
                self.pending = None
            elif valid(last) and (last != old or now - start >= 1.0):
                self.pending = None
                best = car.get("best")
                if not valid(best) or .985 * best <= last <= 1.18 * best:
                    self.samples.append(last)
                    self.recent.append(last)
                    a,b = car.get("last_s1"),car.get("last_s2")
                    if all(isinstance(v,(float,int)) for v in (a,b)) and 1<a<b-1<last-2:
                        self.sectors.append((a,b-a,last-b))
                    else:
                        self.sectors.clear()
                    self.window = 0
            elif now - start >= 3:
                self.pending = None
        self.last = last


def progress(car, length):
    distance = car.get("lap_dist")
    if car.get("missing_position") or not length or distance is None or not 0 <= distance <= length:
        return None
    return car["laps"] + distance / length


def interval(me, other, length, lap_time):
    """Positive for a rival ahead. Preserve whole laps, including across the timing line."""
    if (other.get("finish") or other.get("garage") or other.get("missing_position")
            or me.get("missing_position")):
        return None
    a, b = progress(me, length), progress(other, length)
    # Use official gaps for close fights, not the difference of two modulo lap distances.
    same = me.get("laps_leader", 0) == other.get("laps_leader", 0)
    ga, gb = me.get("gap_leader"), other.get("gap_leader")
    dt = ga - gb if same and ga is not None and gb is not None else None
    if a is None or b is None or not lap_time:
        # Without a distance a gap in seconds is usable only on the same lap.
        if not same and lap_time:
            return (other["laps_leader"] - me["laps_leader"]) * lap_time
        return dt if dt and abs(dt) < 3600 else None
    gap = (b - a) * lap_time
    if dt and abs(gap) < lap_time and abs(dt - gap) <= .08 * lap_time:
        return dt
    return gap


def age_edge(own,other):
    a,b = own.tyre_age(),other.tyre_age()
    return b-a if a is not None and b is not None else None


def traffic_ahead(frame,me,rival,pace):
    """Cars close to the rival on the road, including traffic a lap apart."""
    length = frame.get("track_len")
    distance = rival.get("lap_dist")
    count = 0
    for car in frame.get("cars",()):
        if (car.get("key") in (me.get("key"),rival.get("key")) or in_lane(car)
                or any(car.get(k) for k in ("finish","missing_position","off_track","garage"))):
            continue
        d = car.get("lap_dist")
        if length and distance is not None and d is not None and 0<=d<=length and 0<=distance<=length:
            sec = ((d-distance)/length+.5)%1-.5
            sec *= pace
            if -.35<=sec<=1.05:
                count += 1
        elif (car.get("place") and car["place"]<rival["place"]
              and car.get("laps")==rival.get("laps") and car.get("laps_leader")==rival.get("laps_leader")):
            gap = interval(rival,car,None,pace)
            if gap and 0<gap<=1.05:
                count += 1
    return count


def sector_edge(own, other):
    """Report a repeatable advantage on comparable recent completed laps."""
    if len(own.sectors)<3 or len(other.sectors)<3:
        return None
    def stats(col):
        m = median(col)
        return m,median(abs(v-m) for v in col)
    edges = []
    for i,(a,b) in enumerate(zip(zip(*own.sectors),zip(*other.sectors)),1):
        x,u = stats(a)
        y,v = stats(b)
        if x-y>max(.18,2*(u+v)):
            edges.append((x-y,i))
    if edges:
        delta,i = max(edges)
        return f"S{i} · {delta:.2f} с"


def catch_laps(gap, delta):
    # Positive delta: the rival takes longer, the player is gaining.
    if gap is None or delta is None or abs(delta) < .02 or gap * delta <= 0:
        return None
    return abs(gap / delta)


def marker_slot(position, visible, positions):
    """Insert after the last driver who beats the projected player, or at the bottom."""
    for i, car in enumerate(visible):
        if positions[car["key"]] == position:
            return i + 1
    return len(visible)


def session_key(frame):
    return frame.get("game"), frame.get("track"), frame.get("session_start"), frame.get("kind")


def pace_text(key, values):
    """Text and player's advantage: +1 gaining, -1 losing, 0 neutral."""
    pace, delta, catch = values
    if key == "pace":
        if pace is None:
            return "—", 0
        minutes, sec = divmod(round(pace, 3), 60)
        return f"{int(minutes)}:{sec:06.3f}", 0
    if delta is None:
        return "—", 0
    edge = 1 if delta >= .02 else -1 if delta <= -.02 else 0
    if key == "pace_delta":
        return f"{delta:+.2f}" if edge else "0.00", edge
    if catch is None:
        return "—", 0
    laps = "<0.1" if catch < .1 else f"{catch:.1f}" if catch < 100 else "99+"
    return ("↑ " if edge > 0 else "↓ ") + laps, edge


def draw_marker(canvas, x, y, width, height, caption, font, accent, bg):
    """Use a dedicated gap between rows so neither names nor badges are covered."""
    center = y + height / 2
    canvas.create_rectangle(x, y, x + width, y + height, fill=bg, outline="")
    edge = (width - font.measure(caption)) / 2 - 12
    if edge > 10:
        for left in (x + 8, x + width - edge):
            canvas.create_line(left, center, left + edge - 8, center, fill=accent, dash=(5, 4), width=2)
    canvas.create_text(x + width / 2, center, text=caption, font=font, fill=accent)


def pit_caption(position, loss):
    return f"PIT EXIT   ·   P{position}   ·   −{loss:.1f} с"


def finish_lap(frame, car, pace):
    total = frame.get("max_laps") or 0
    if 0 < total < 100000:
        return total
    end, now = frame.get("end_et"),frame.get("elapsed")
    at = progress(car,frame.get("track_len"))
    if end and now is not None and 0<end<1e7 and at is not None and valid(pace):
        import math
        return math.ceil(at+max(0.,end-now)/pace)
    return None


def lap_clock(seconds):
    if not valid(seconds):
        return "—"
    mins,ms = divmod(round(seconds*1000),60000)
    return f"{mins}:{ms/1000:06.3f}"



def rival_key(car, game):
    from yassno_debrief import driver_key
    uid = driver_key(car.get("driver_id"))
    if uid:
        return uid
    # rF2 does not normally expose a permanent account identifier.
    name = " ".join(str(car.get("driver") or "").casefold().split())
    if game=="rf2" and len(name)>=4 and car.get("cls") and not car.get("driver_id"):
        return "name:"+str(car["cls"])+":"+name


def unique_rival(frame, car):
    game = frame.get("game")
    uid = rival_key(car,game)
    if uid and sum(rival_key(c,game)==uid for c in frame.get("cars",()))==1:
        return uid


class DuelTracker:
    """One pressure episode until separation. Confirm swaps after four seconds."""
    def __init__(self):
        self.active = {}
        self.last = None

    def update(self, frame, me, data):
        t = frame.get("elapsed")
        if t is None or frame.get("kind")!="RACE":
            self.active.clear()
            return
        if self.last is not None:
            if not 0<=t-self.last<=1.5:
                self.active.clear()
            elif t-self.last<.25:
                return
        self.last = t
        def ok(c):
            return (c.get("place") and not in_lane(c) and not any(c.get(k) for k in
                    ("finish","missing_position","off_track","local_yellow","lap_invalid","flag")))
        if (not ok(me) or frame.get("game_phase")!=5 or caution(frame) or frame.get("safety_flag")
                or frame.get("teammate_driving") or (me.get("laps") or 0)<2):
            self.active.clear()
            return
        next_states = {}
        for c in frame["cars"]:
            if not ok(c) or abs(c["place"]-me["place"])!=1 or c.get("cls")!=me.get("cls"):
                continue
            uid = unique_rival(frame,c)
            if not uid:
                continue
            pace = me.get("last") or me.get("best")
            gap = interval(me,c,frame.get("track_len"),pace)
            if (gap is None or not math.isfinite(gap) or abs(gap)>3
                    or ((gap>0)!=(c["place"]<me["place"]) and abs(gap)>.2)):
                continue
            if (not frame.get("track_len") or me.get("lap_dist") is None or c.get("lap_dist") is None) and c.get("laps")!=me.get("laps"):
                continue
            side = "attack" if c["place"]<me["place"] else "defend"
            key = (uid,c["key"],me.get("driver"),c.get("driver"),me.get("pitstops"),c.get("pitstops"))
            s = self.active.get(key)
            if not s:
                if abs(gap)<=1.2:
                    next_states[key] = dict(side=side,start=t,close=t)
                continue
            next_states[key] = s
            if side!=s["side"]:
                if "event" not in s:
                    del next_states[key]
                    continue
                if t-s.setdefault("swap",t)>=4 and abs(gap)>.08:
                    s["event"]["pass"] = True
                    del next_states[key]
                continue
            s.pop("swap",None)
            if abs(gap)>1.2:
                if t-s["close"]>=6 or "event" not in s:
                    del next_states[key]
                continue
            s["close"] = t
            if abs(gap)<=.6:
                s["tight"] = True
            if t-s["start"]>=3 and "event" not in s:
                event = dict(uid=uid,driver=c.get("driver",""),lap=me["laps"]+1,side=side)
                s["event"] = event
                data.setdefault("duels",[]).append(event)
            if "event" in s and s.get("tight"):
                s["event"]["tight"] = True
        self.active = next_states


def duel_tip(prior, code):
    if not prior or prior.get("meetings",0)<2:
        return
    if code=="defend" and prior.get("pressure",0)>=3 and prior["pressure"]*3>=prior["defend"]*2:
        return "pressure"
    if code=="attack" and prior.get("won",0)>=2 and prior["won"]*2>=prior["attack"]:
        return "rematch"


class RaceIntel:
    def __init__(self):
        self.session = None
        self.history = {}
        self.elapsed = -1
        self.plan = {}
        self.lookup = None
        self.next_read = 0.
        self.loss = None
        self.pilot = {}

    def update(self, frame, cfg):
        now = frame.get("elapsed", 0.)
        session = session_key(frame)
        if session != self.session or now < self.elapsed - 1:
            self.history.clear()
            self.session = session
            self.elapsed = -1
            self.plan, self.lookup, self.next_read, self.loss = {}, None, 0., None
            self.pilot = {}
        if self.elapsed >= 0 and now - self.elapsed < .10:
            return
        self.elapsed = now
        cars = frame["cars"]
        neutral = caution(frame) or frame.get("safety_flag",False)
        for car in cars:
            key = car["key"]
            h = self.history.get(key)
            driver = car.get("driver", "")
            if not h or h.driver != driver or car["laps"] < h.laps:
                h = self.history[key] = History(car["laps"], car.get("pitstops", 0), car["last"], driver)
            h.observe(car, now, neutral, frame.get("game")!="iracing")
        if len(self.history) != len(cars):
            active = {c["key"] for c in cars}
            self.history = {k: v for k, v in self.history.items() if k in active}
        if (cfg.get("st_pit_exit") or cfg.get("live_engineer") or cfg.get("radio_enabled")) and frame.get("kind") == "RACE":
            me = next((c for c in cars if c["player"]), None)
            if me:
                self.loss = self.pit_loss(frame, me, cfg)

    def rival_rows(self, frame, me, other, plan=None):
        rows = [("Пилот",other.get("driver") or "—")]
        if other.get("finish"):
            return rows+[("Статус","Финишировал")]
        if in_lane(other):
            return rows+[("Статус","В боксах")]
        if self.session != session_key(frame) or frame.get("kind")!="RACE":
            return rows+[("Последний круг",lap_clock(other.get("last")))]
        uid = unique_rival(frame,other)
        prior = self.pilot.get("rivals",{}).get(uid)
        known = self.pilot.get("familiar",{}).get(uid)
        if known and (not prior or known["races"]>prior["races"]):
            rows.append(("На всех трассах",f'{known["races"]} гон. · обгоны {known["won"]}/{known["lost"]}'))
            if not prior and uid.startswith("name:"):
                rows.append(("Совпадение","Имя и класс"))
            if known["defend"]>=3:
                rows.append(("Плотные атаки",f'{known["pressure"]} из {known["defend"]}'))
        if prior:
            if uid.startswith("name:"):
                rows.append(("Совпадение","Имя и класс"))
            if prior.get("meetings"):
                rows.append(("Обгоны · ты / он",f'{prior["won"]} / {prior["lost"]}'))
                if prior["defend"]>=3:
                    fraction = prior["pressure"]/prior["defend"]
                    style = "Напористый" if fraction>=2/3 else "Выжидает" if fraction<=1/3 else "Умеренный"
                    rows.append(("Стиль атак",f'{style} · {prior["pressure"]}/{prior["defend"]}'))
            if prior["races"]>=2:
                ratio = prior["spread"]/prior["pace"]
                rows.append(("Стабильность","Высокая" if ratio<=.004 else "Средняя" if ratio<=.01 else "Низкая"))
            rows.append(("Общих гонок",str(prior["races"])))
            rows.append(("Темп в прошлом",f'{lap_clock(prior["pace"])} ± {prior["spread"]:.2f} с'))
            if prior["observed"]:
                rows.append(("С ошибками",f'{prior["errors"]} из {prior["observed"]} кр.'))
        h = self.history.get(other.get("key"))
        own = self.history.get(me.get("key"))
        if not h or not own or h.driver!=other.get("driver","") or other.get("missing_position"):
            return rows+[("Темп","Сбор данных")]
        mine, theirs = own.stint_pace(),h.stint_pace() or h.exit_pace()
        pace = mine[0] if mine else me.get("last") or me.get("best")
        gap = interval(me,other,frame.get("track_len"),pace if valid(pace) else None)
        rows.append(("Интервал",f"{abs(gap):.2f} с" if gap is not None else "—"))
        if theirs:
            rows.append((f"Темп · {theirs[1]} кр.",("≈ " if theirs[1]==2 else "")+lap_clock(theirs[0])))
        else:
            rows.append(("Темп","Ждём 3 чистых круга"))
        total = finish_lap(frame,me,pace)
        window = h.pit_window(finish_lap(frame,other,theirs[0] if theirs else None))
        blocked = (caution(frame) or frame.get("safety_flag") or in_lane(me)
                   or any(c.get("off_track") or c.get("local_yellow") or c.get("missing_position")
                          for c in (me,other)))
        if h.tyre_age() is not None:
            rows.append(("Шины · оценка",f"≈ {h.tyre_age()} кр."))
            diff = age_edge(own,h)
            if diff:
                rows.append(("Наши шины",("свежее" if diff>0 else "старше")+f" на ≈ {abs(diff)} кр."))
        if mine and theirs and not blocked:
            if gap and 0<gap<=3 and traffic_ahead(frame,me,other,mine[0]):
                rows.append(("Трафик","Впереди плотная группа"))
            delta = theirs[0]-mine[0]
            rows.append(("Наш темп",("быстрее" if delta>0 else "медленнее")+f" на {abs(delta):.2f} с"
                         if abs(delta)>=.01 else "На равных"))
            edge = sector_edge(own,h)
            if edge:
                rows.append(("Сильнее соперник",edge))
            catch = catch_laps(gap,delta)
            ahead = other["place"] < me["place"]
            if gap and (gap>0)==ahead and catch and abs(delta)>=max(.1,mine[2]+theirs[2]):
                horizon = total if total and 0<total<100000 else None
                stops = (plan or {}).get("stops",[])
                i = int(me.get("pitstops") or 0)
                if i<len(stops):
                    horizon = stops[i][0] if not horizon else min(horizon,stops[i][0])
                at = progress(me,frame.get("track_len")) or me["laps"]
                if window:
                    rival_at = progress(other,frame.get("track_len")) or other["laps"]
                    pit = at+(window[0]-rival_at)*theirs[0]/mine[0]
                    horizon = pit if not horizon else min(horizon,pit)
                if catch<=20 and (not horizon or at+catch<horizon):
                    rows.append(("Догоним" if ahead else "Нас догонят",f"≈ {max(.1,catch):.1f} кр."))
        if h.stint_start is not None:
            if h.stint_start:
                rows.append(("Последний пит",f"{h.stint_start}-й круг"))
            rows.append(("Текущий отрезок",f"{max(1,h.laps-h.stint_start+1)}-й круг"))
        if h.stints:
            rows.append(("Прошлые отрезки"," / ".join(map(str,list(h.stints)[-3:]))+" кр."))
        if window and not blocked:
            lo,hi = window
            label = "Пит · 1 отрезок" if sum(x>=4 for x in h.stints)==1 else "Окно пита"
            rows.append((label,f"≈ {lo}–{hi} кр." if hi!=lo else f"≈ {lo}-й круг"))
        return rows

    def pit_loss(self, frame, me, cfg):
        manual = loss_seconds(cfg.get("st_pit_loss"))
        if manual:
            self.next_read = 0.
            return manual
        stamp = time.monotonic()
        if stamp >= self.next_read:
            self.next_read = stamp + 2.
            choice = identity(frame, me)
            try:
                path = plan_file(choice)
                sig = (choice, path.stat().st_mtime_ns)
                if self.lookup != sig:
                    data = json.loads(path.read_bytes())
                    self.plan = data if data.get("key") == list(choice) else {}
                    self.lookup = sig
            except (OSError, ValueError, AttributeError):
                self.plan, self.lookup = {}, None
        try:
            return next_loss(self.plan, me.get("pitstops", 0))
        except (TypeError, IndexError, KeyError, AttributeError):
            return None

    def analyze(self, frame, group, me, window, pit):
        """One pass over the whole selected field, independent of visible rows."""
        n = window if window in WINDOWS else 5
        if session_key(frame) != self.session:
            return {}, None
        averages = {c["key"]: self.history[c["key"]].mean(n) if c["key"] in self.history else None for c in group}
        mine = averages.get(me["key"]) if me else None
        green = bool(me and not in_lane(me) and not me.get("finish") and
                     not me.get("missing_position") and not caution(frame))
        race = green and frame.get("kind") == "RACE"
        loss = self.loss if pit and race else None
        if pit and race and not loss and not frame.get("safety_flag") and (frame.get("rain") or 0)<=.02 and (frame.get("wet") or 0)<=.05:
            loss = self.pilot.get("calibration",{}).get("loss")
        predicted = None
        length = frame.get("track_len")
        rows = {}
        for pos, car in enumerate(group, 1):
            avg = averages[car["key"]]
            active = not (in_lane(car) or car.get("finish") or car.get("missing_position"))
            delta = avg - mine if avg and mine and car is not me else None
            catch = None
            if car is me:
                predicted = pos
            elif race and ((loss and predicted is not None) or delta is not None):
                lap = avg or car.get("best") or car.get("last") or mine or me.get("best") or me.get("last")
                gap = interval(me, car, length, lap if valid(lap) else None)
                if loss and predicted is not None and not car.get("finish") and not car.get("garage"):
                    if gap is None:
                        # Do not silently drop a car whose position is temporarily unknown.
                        loss = None
                    elif gap > -loss:
                        predicted += 1
                if active:
                    catch = catch_laps(gap, delta)
            rows[car["key"]] = (avg, delta, catch)
        return rows, (predicted, loss) if predicted and loss else None


# Live engineer rows are shared by the launcher preview and the overlay.
LIVE_ROWS = {
    "lap": ("Круг", "12", 0), "left": ("До финиша", "23,4 кр.", 1),
    "avg": ("Расход", "2,48 л/кр.", 2), "range": ("Топлива на", "11,8 кр.", 1),
    "balance": ("Баланс на финише", "−3,2 л", 0), "save": ("Экономить", "0,14 л/кр.", 2),
    "wear": ("Шины, %", "83  81  /  77  79", 1),
    "finish": ("На финише, %", "41  38  /  30  33", 2),
    "life": ("До предела шин", "35,2 кр.", 0),
    "plan": ("Стратегия", "План №2", 1), "stops": ("Питов осталось", "1", 2),
    "window": ("Окно пита", "21–23 кр.", 1), "pit": ("В боксы", "через 10 кр.", 0),
    "add": ("Долить на пите", "4,2 л", 1), "mix": ("Следующие шины", "Medium", 2),
    "exit": ("После пита", "P8", 1),
}
LIVE_VIEWS = {"full": 2, "compact": 1, "minimal": 0}


def live_rows(cfg):
    level = LIVE_VIEWS.get(cfg.get("live_view"), 2)
    return [k for k, (_, _, n) in LIVE_ROWS.items() if n <= level and cfg.get("live_" + k, True)]


def activate(choice, race, plan, number):
    # Reuse the simulator's chosen stints, including its validated compound schedule.
    data = save_plan(choice, race, plan)
    from dataclasses import asdict
    data.update(race=asdict(race), compounds=[asdict(leg.compound) for leg in plan.legs],
                number=number, laps=race.laps, burn=race.burn, reserve=race.reserve,
                refuel=race.refuel, capacity=race.capacity, minimum=race.min_rubber,
                changes=[leg.compound.name if leg.new else "Оставить" for leg in plan.legs[1:]])
    profiles._copy(plan_file(choice).with_suffix(".active.json"),
                   json.dumps(data, ensure_ascii=False, allow_nan=False).encode())


def active_plan(frame, me):
    if frame.get("kind") != "RACE":
        return {}
    key = identity(frame, me)
    if not all(key) or not frame.get("track") or not (me.get("model") or me.get("vehicle")):
        return {}
    try:
        data = json.loads(plan_file(key).with_suffix(".active.json").read_bytes())
        laps = frame.get("max_laps") or 0
        if data["key"] != list(key) or (0 < laps < 100000 and data["laps"] != laps):
            return {}
        if not (0 < data["laps"] <= 100000 and 0 < data["burn"] and 0 < data["capacity"]
                and 0 <= data["reserve"] <= data["capacity"] and 0 <= data["minimum"] <= 100
                and len(data["changes"]) == len(data["stops"])
                and all(0 < lap < data["laps"] and cost >= 0 for lap, cost in data["stops"])):
            return {}
        return data
    except (OSError, ValueError, TypeError, KeyError):
        return {}


@dataclass
class PitContext:
    """Snapshot of clean race pace. Positive gaps are ahead of the driver."""
    loss: float | None = None
    pace: float | None = None
    scatter: float = 0.
    cars: tuple = ()
    blocked: bool = False
    measured: bool = False
    windows: dict = field(default_factory=dict)

    exits: dict = field(default_factory=dict)
    pit_offsets: dict = field(default_factory=dict)

    place: int = 0
    complete: bool = False
    noise: dict = field(default_factory=dict)

    def rejoin(self, option, at):
        # Overall position at our exit. Rivals keep circulating, with no assumed pit.
        distance = option.lap-at
        if (self.blocked or not self.complete or not self.place or not self.pace
                or not .15<=distance<=4 or not option.loss or not option.split
                or option.lap not in option.split):
            return None
        elapsed = option.split[option.lap]
        lo = hi = 1
        for place,gap,pace,_ in self.cars:
            margin = gap+elapsed-distance*pace
            error = max(.7,2*(self.scatter+self.noise.get(place,0))*distance**.5)
            if not math.isfinite(margin):
                return None
            lo += int(margin>error)
            hi += int(margin>=-error)
        rank = f"≈ P{lo}" if lo==hi else f"P{lo}–P{hi}"
        return rank+(f" · за P{option.blocker}" if option.blocker else "")

    def traffic(self, distance, loss, out_pace):
        # Project two laps of obstruction. A repeatable stop window reduces exposure.
        if not loss or not self.pace or distance > 4 or self.blocked:
            return 0., None
        delay, blocker = 0., None
        for place, gap, pace, same_class in self.cars:
            ahead = gap + loss + distance*(self.pace-pace)
            # Lapped cars can also cost time on the road.
            ahead %= self.pace
            if 0 < ahead < 4 and pace > out_pace:
                cost = min(3., max(0., 2*(pace-out_pace)-ahead))
                window = self.pit_offsets.get(place)
                if window:
                    lo,hi = window
                    # Keep some risk even after the expected window: a stop can be delayed.
                    share = min(1.,max(0.,(distance-lo+1)/(hi-lo+1)))
                    cost *= 1-.75*share
                if cost > delay:
                    delay, blocker = cost, place
        return delay, blocker


def pit_field(frame, me, loss, history):
    """Same-class stop counts. Model only nearby likely stops, never mandatory ones."""
    if (not me.get("cls") or not me.get("place") or me.get("missing_position")
            or caution(frame) or frame.get("safety_flag") or me.get("local_yellow")):
        return []
    ahead = sorted((c for c in frame.get("cars",()) if c.get("cls")==me["cls"]
                    and 0<(c.get("place") or 0)<me["place"] and not c.get("finish")
                    and not c.get("garage") and c.get("pitstops") is not None),
                   key=lambda c:-c["place"])
    if not ahead:
        return []
    rows = [("Питы впереди", "   ".join(f'P{c["place"]} × {c["pitstops"]}' for c in ahead[:2]))]
    pace = me.get("best") or me.get("last")
    if not loss_seconds(loss) or not valid(pace):
        return rows
    gains = []
    for c in ahead:
        if in_lane(c) or c.get("missing_position") or c.get("off_track"):
            continue
        h = history.get(c.get("key"))
        window = h.pit_window(finish_lap(frame,c,pace)) if h and h.stops==c["pitstops"] else None
        if not window or window[0]>c["laps"]+2 or window[1]>c["laps"]+5:
            continue
        gap = interval(me,c,frame.get("track_len"),pace)
        if gap and 0<gap<loss-2:
            gains.append(c["place"])
    if gains:
        label = " / ".join(f"P{x}" for x in gains[:2])
        rows.append(("Если заедут " + label if len(gains)>1 else "Если заедет " + label,
                     f'≈ P{me["place"]-min(2,len(gains))}'))
    return rows


def pit_context(frame, me, history, override=None, observed=None):
    ctx = PitContext(loss=loss_seconds(override) or loss_seconds(observed),
                     measured=not loss_seconds(override) and bool(loss_seconds(observed)))
    ctx.blocked = bool((frame.get("rain") or 0)>.02 or (frame.get("wet") or 0)>.05
                       or in_lane(me) or me.get("finish") or me.get("off_track")
                       or me.get("local_yellow") or me.get("lap_invalid")
                       or frame.get("safety_flag") or caution(frame)
                       or frame.get("teammate_driving") or me.get("missing_position")
                       or frame.get("kind") != "RACE")
    own = history.get(me.get("key"))
    stats = own.stint_pace() if own and not ctx.blocked else None
    if not stats:
        return ctx
    ctx.pace,_,mad = stats
    ctx.place = me.get("place") or 0
    field = [c.get("place") for c in frame.get("cars",())]
    ctx.scatter = 1.4826*mad
    cars = []
    for car in frame.get("cars",()):
        if (car is me or car.get("player") or not car.get("place") or car.get("finish")
                or in_lane(car) or car.get("off_track") or car.get("local_yellow")):
            continue
        h = history.get(car.get("key"))
        if not h or h.driver!=car.get("driver","") or car.get("lap_invalid") or car.get("missing_position"):
            continue
        fresh = h.exit_pace()
        stats = h.stint_pace() or fresh
        pace = stats[0] if stats else None
        if not valid(pace) or (car.get("place") or 0)<=0:
            continue
        gap = interval(me,car,frame.get("track_len"),ctx.pace)
        if gap is not None:
            ctx.noise[car["place"]] = 1.4826*stats[2]
            cars.append((car["place"],gap,pace,car.get("cls")==me.get("cls")))
            window = h.pit_window(finish_lap(frame,car,pace))
            if window:
                ctx.windows[car["place"]] = window
                at = progress(car,frame.get("track_len"))
                if at is not None and len(h.stints)>=2 and min(list(h.stints)[-2:])>=4:
                    ctx.pit_offsets[car["place"]] = tuple((n-at)*pace/ctx.pace for n in window)
            if (fresh and car.get("place",0)>me.get("place",0)>0 and me.get("cls")
                    and (not window or window[0]>h.laps+5) and h.stops==car.get("pitstops",0)
                    and h.laps==car.get("laps") and not car.get("flag") and not own.dirty):
                ctx.exits[car["place"]] = (car["key"],1.4826*fresh[2])
    ctx.cars = tuple(cars)
    ctx.complete = bool(cars and len(cars)+1==len(field) and ctx.place in field
                        and set(field)==set(range(1,len(field)+1)))
    return ctx


@dataclass
class PitOption:
    lap: int
    cost: float
    loss: float | None
    traffic: float = 0.
    blocker: int | None = None
    # Elapsed time until both strategies have completed their stops.
    split: dict | None = None


def cover_stop(options, base, at, ctx):
    """Compare projected gaps at pit exit, not seconds gained over the entire race."""
    if not ctx.exits or not base.loss or not base.split:
        return {}
    choices = []
    for place,gap,pace,same in ctx.cars:
        if not same or place not in ctx.exits or not -ctx.pace<gap<0 or pace>=ctx.pace:
            continue
        key,noise = ctx.exits[place]
        # The rival already stopped. Compare each rejoin at its own timing line.
        # Positive margin means we are ahead. Avoid moving the stop on a near tie.
        def margin(opt):
            return (opt.lap-at)*pace-gap-opt.split[opt.lap]-opt.traffic
        if base.lap not in base.split:
            continue
        cushion = max(.8,2*ctx.scatter,2*noise)
        late = margin(base)
        if late > -cushion:
            continue
        for opt in options:
            if not (.15<=opt.lap-at and opt.lap<base.lap and opt.loss and opt.split and opt.lap in opt.split):
                continue
            # Only protect a position with an equally fast or faster feasible plan.
            if opt.cost+opt.traffic > base.cost+base.traffic+.0001 or opt.traffic>base.traffic:
                continue
            early = margin(opt)
            if early>=cushion:
                choices.append((early, opt.lap, dict(stop=opt.lap,reason=f"Защита от P{place}",
                    gain=0.,loss=opt.loss,cover=place,opponent=key,margin=early,baseline=late)))
    return max(choices,key=lambda x:x[:2])[2] if choices else {}


def rejoin_rows(options,target,alternative,at,ctx):
    visible = [o for o in options if .15<=o.lap-at<=4]
    base = next((o for o in visible if o.lap==target),None)
    if not base:
        return []
    other = next((o for o in visible if o.lap==alternative),None)
    if not other or other==base:
        other = min((o for o in visible if o!=base),key=lambda o:o.cost+o.traffic,default=None)
    if not other:
        return []
    rows = []
    for opt in (base,other):
        rank = ctx.rejoin(opt,at)
        if not rank:
            return []
        rows.append((f"Пит на {opt.lap}-м",rank))
    return rows


def compare_stops(options, target, at, ctx):
    base = next((o for o in options if o.lap==target),None)
    if not base or ctx.blocked or target-at>4 or target<=at or not ctx.pace:
        return {}
    best = min((o for o in options if .15<=o.lap-at<=4),key=lambda o:o.cost+o.traffic,default=base)
    gain = base.cost+base.traffic-best.cost-best.traffic
    threshold = max(1.5,2*ctx.scatter)
    if gain < threshold or best.lap-at>4 or best.lap==target or min(target,best.lap)-at<.15:
        return cover_stop(options,base,at,ctx)
    # Do not recommend rejoining behind a slower car for a marginal pace gain.
    if best.traffic>base.traffic and gain < threshold+1:
        return {}
    reason = "Темп после пита" if best.lap<target else "Темп до пита"
    if base.traffic-best.traffic>=1:
        reason = f"Обход трафика P{base.blocker}"
    elif best.loss and base.loss and base.loss-best.loss>=1:
        reason = "Короче обслуживание"
    result = dict(stop=best.lap,gain=gain,reason=reason,loss=best.loss)
    # A rival who already stopped needs no hypothetical second service.
    if (best.lap>target and ctx.exits and best.split and base.split
            and best.lap in best.split and best.lap in base.split):
        for place,gap,pace,same in ctx.cars:
            if not same or place not in ctx.exits or not -ctx.pace<gap<0:
                continue
            opponent,noise = ctx.exits[place]
            line = (best.lap-at)*pace-gap
            margin = line-best.split[best.lap]-best.traffic
            baseline = line-base.split[best.lap]-base.traffic
            cushion = max(.8,2*noise,2*ctx.scatter)
            if baseline<=-cushion and margin>=cushion:
                result.update(cut=f"Оверкат P{place}",opponent=opponent,rival_place=place,
                              rival_lap=None,margin=margin,baseline=baseline)
                return result
    # Assume equal pit loss. Fall back to an explicitly conditional same-lap comparison.
    if ctx.pace and base.loss and best.loss and best.split is not None and base.split is not None:
        for place,gap,pace,same in sorted(ctx.cars,key=lambda car:car[1]):
            if not same or not 0<gap<=5:
                continue
            window = ctx.windows.get(place)
            rival_lap = round(sum(window)/2) if window else target
            line = max(target,best.lap,rival_lap)
            if (rival_lap<=at or line-at>4 or line not in best.split or line not in base.split
                    or (window and window[0]<=best.lap<=window[1])):
                break
            rival = (line-at)*pace-gap+base.loss
            if best.split[line]+best.traffic+.5 < rival <= base.split[line]:
                result["cut"] = ("Андеркат" if best.lap<rival_lap else "Оверкат")+f" P{place}"
                result.update(rival_lap=rival_lap,rival_place=place)
            break
    return result


def refine_auto(plan, accepted, frame, me, ctx):
    """Compare equal-stop alternatives, retaining the original resource limits."""
    if not plan or not plan["target"] or not ctx or not ctx.loss:
        return plan
    i = plan["visits"]
    plan["stops"][i][1] = ctx.loss
    plan["loss"] = ctx.loss
    if not ctx.pace or ctx.blocked or plan["reason"] not in ("Топливо","Энергия","Шины"):
        return plan
    at = progress(me,frame.get("track_len"))
    if at is None:
        return plan
    last = plan["target"]
    target = last
    if (accepted and accepted["visits"]==i and accepted["count"]==plan["count"]
            and accepted["target"] and at<accepted["target"]<=last):
        target = accepted["target"]
    end = plan["stops"][i+1][0] if plan["count"]>1 else plan["laps"]
    first = max(me["laps"]+1,last-2,end-plan["full"])
    if first>target or last-at>4:
        return plan
    options = []
    # Assume the same compound after a tyre-limited stop, never infer a
    # fresh set from fuel consumption alone.
    fade = plan.get("fade",0.) if plan["reason"]=="Шины" else 0.
    age = plan.get("age",0.)
    for stop in range(first,last+1):
        before = stop-at
        out = ctx.pace-fade*age
        traffic,blocker = ctx.traffic(before,ctx.loss,out)
        def elapsed(line):
            after = line-stop
            return (ctx.loss+before*(ctx.pace+fade*(before-1)/2)
                    +after*(out+fade*(after-1)/2))
        splits = {n:elapsed(n) for n in range(stop,last+1)}
        options.append(PitOption(stop,elapsed(end),ctx.loss,traffic,blocker,splits))
    benefit = compare_stops(options,target,at,ctx)
    chosen = benefit.get("stop",target)
    rows = rejoin_rows(options,target,chosen,at,ctx)
    if rows:
        plan["rejoins"] = rows
    if benefit:
        plan.pop("save_target",None)
        plan.update(reason=benefit["reason"],gain=benefit["gain"],previous=target)
        if benefit.get("cover"):
            plan.update({k:benefit[k] for k in ("cover","opponent","margin","baseline")})
        if "cut" in benefit:
            plan.update(cut=benefit["cut"],rival_lap=benefit["rival_lap"],rival_place=benefit["rival_place"])
            if benefit.get("rival_lap") is None:
                plan.update({k:benefit[k] for k in ("opponent","baseline","margin")})
    # Keep the live constraint if the target stays the same but its reason changes.
    plan["target"] = plan["stops"][i][0] = chosen
    return plan


def reason_rows(plan):
    """Explain the constraint or comparison behind the current recommendation."""
    if not plan:
        return []
    reason = plan.get("reason")
    if plan.get("save_target"):
        return [("Можно избежать пита",f'≤ {plan["save_target"]:.2f} л/кр.')]
    if plan.get("switch"):
        return [("Покрытие","Устойчиво мокрое" if plan["switch"]=="wettyres" else "Трасса просохла")]
    if plan.get("pace_loss"):
        return [("Потеря темпа",f'≈ {plan["pace_loss"]:.1f} с/кр.')]
    if plan.get("gain"):
        return [("Тактика",reason or "Смена окна"),("Выигрыш",f'≈ {plan["gain"]:.1f} с')]
    if reason in ("Топливо","Энергия","Шины") and plan.get("range_left") is not None:
        return [(reason+" · до резерва",f'≈ {max(0,plan["range_left"]):.1f} кр.')]
    if reason=="До финиша" and plan.get("revision"):
        return [("Причина","Запаса хватает до финиша")]
    if reason:
        return [("Причина",reason)]
    return []


def explain_revision(plan, accepted):
    """Describe the difference without changing the accepted plan or its stops."""
    if not plan or not accepted or accepted.get("visits")!=plan["visits"]:
        return plan
    old,new = accepted.get("target"),plan["target"]
    if old!=new:
        def label(n):
            return f"кр. {n}" if n else "финиш"
        plan["revision"] = f"{label(old)} → {label(new)}"
    before = accepted.get("burn")
    if before and abs(plan["burn"]-before) >= .02*before:
        plan["burn_change"] = f"{before:.2f} → {plan['burn']:.2f} л"
    return plan


def tyre_kind(car):
    import re
    def classify(name):
        words = set(re.findall(r"[a-z]+",str(name).lower()))
        if words & {"wet","wets","rain","fullwet","inter","intermediate","intermediates"}:
            return "wet"
        if words & {"dry","slick","slicks","hard","medium","soft","supersoft","h","m","s"}:
            return "dry"
    ir = car.get("ir_tyre_name")
    if ir:
        return classify(ir)
    kinds = {classify(car.get(axle)) for axle in ("front","rear")}
    return kinds.pop() if len(kinds)==1 else None


class WeatherWindow:
    """Track persistent surface conditions on simulator time, separate from rain onset."""
    def __init__(self):
        self.samples = deque(maxlen=125)
        self.pending = self.since = self.last = self.state = None
        self.was_wet = False
        self.current = {}
        self.spoken = None
        self.next_call = 0.

    def update(self, frame, me):
        t = frame.get("elapsed")
        wet,rain,temp = (frame.get(k) for k in ("wet","rain","track_temp"))
        def valid(v,lo,hi):
            return isinstance(v,(int,float)) and lo<=v<=hi
        if not valid(t,0,1e9):
            self.__init__()
            return
        if self.last is not None:
            if not 0<=t-self.last<=5:
                self.__init__()
            elif t-self.last<.5:
                return
        self.last = t
        self.current = {}
        if not valid(wet,0,1) or not valid(rain,0,1) or frame.get("weather_valid") is False:
            self.samples.clear()
            self.pending = self.state = None
            return
        if not valid(temp,-30,85):
            temp = None
        self.samples.append((t,wet,temp))
        while self.samples and t-self.samples[0][0]>60:
            self.samples.popleft()
        t0,w0,c0 = self.samples[0]
        if t-t0>=30:
            self.current["surface"] = "Мокнет" if wet-w0>=.08 else "Подсыхает" if w0-wet>=.08 else "Без изменений"
            if temp is not None and c0 is not None:
                self.current["temp_delta"] = temp-c0
                self.current["seconds"] = round(t-t0)
        kind = tyre_kind(me)
        ir = frame.get("game")=="iracing"
        soaked = wet>=(.5 if ir else .35) or (rain>=.15 and wet>=(.33 if ir else .18))
        dry = wet<=.05 and rain<=.01
        signal = "wet" if soaked else "dry" if dry else None
        if signal!=self.pending:
            self.pending,self.since = signal,t
        if not signal or t-self.since < (30 if soaked else 60):
            self.state = None
            return
        self.state = signal
        if self.spoken and self.spoken!=signal+"tyres":
            self.spoken = None
        if soaked:
            self.was_wet = True
        if not soaked and not self.was_wet and kind!="wet":
            return
        if kind==signal or (ir and me.get("ir_has_wet") is False):
            return
        self.current["note"] = "Проверь дождевые" if soaked else "Проверь слики"
        if (kind and not in_lane(me) and not me.get("finish") and not me.get("local_yellow")
                and not me.get("off_track") and not caution(frame) and not frame.get("safety_flag")
                and frame.get("game_phase")==5 and not frame.get("teammate_driving")):
            self.current["switch"] = "wettyres" if soaked else "drytyres"
            self.current["strong"] = wet>=.5 if soaked else t-self.since>=100

    def rows(self):
        w = self.current
        rows = []
        if "surface" in w:
            rows.append(("Покрытие",w["surface"]))
        if "temp_delta" in w:
            rows.append((f'Асфальт за {w["seconds"]} с',f'{w["temp_delta"]:+.1f} °C'))
        if w.get("note"):
            rows.append(("Шины",w["note"]))
        return rows


def plan_pair(frame, me, data, plan, candidate=None, advice=None, stable=True):
    """Show comparable options only. Contact owns acceptance and the saved stops."""
    active = plan or candidate
    if not active or frame.get("kind")!="RACE" or in_lane(me) or me.get("finish"):
        return []
    i = int(me.get("pitstops") or 0)
    stops = active.get("stops",[])[i:]
    target = stops[0][0] if stops else None
    def label(n):
        return f"пит · кр. {n}" if n else "без пита"
    a = ("План А", label(target))
    grade = data.get("confidence") or ("средняя" if (data.get("n") or 0)>=3 else "мало данных")
    if caution(frame):
        return [a,("План Б","после рестарта")]
    if advice and advice.get("stop")!=target:
        if not stable:
            return [a,("План Б","проверяем расчёт")]
        gain = advice.get("gain")
        impact = f"≈ −{gain:.1f} с" if gain and gain>0 else "по ресурсу"
        return [a,("План Б",label(advice["stop"])),(advice.get("reason") or "Темп",impact),("Уверенность",grade)]
    if not active.get("auto"):
        alt = data.get("backup")
        if alt and alt[0]!=target:
            return [a,("План Б",label(alt[0])),(alt[2],f"≈ {alt[1]:+.1f} с"),("Уверенность",grade)]
        return [a,("План Б","нет расчёта")]
    p = candidate or {}
    if not p or p.get("visits")!=i:
        return [a,("План Б","ждём данные")]
    if target!=p["target"] or len(stops)!=p["count"]:
        if not stable:
            return [a,("План Б","проверяем расчёт")]
        impact = f'{p["count"]-len(stops):+d} пит.' if p["count"]!=len(stops) else f'{p["target"]-target:+d} кр.'
        if p.get("gain"):
            impact = f'≈ −{p["gain"]:.1f} с'
        return [a,("План Б",label(p["target"])),(p["reason"],impact),("Уверенность",grade)]
    if p.get("save_target"):
        return [a,("План Б","без пита"),("Расход до",f'{p["save_target"]:.2f} л/кр.'),("Уверенность",grade)]
    if p.get("reason")=="Топливо" and target and target>(me.get("laps") or 0)+1:
        end = stops[1][0] if len(stops)>1 else p["laps"]
        if end-target+1<=p["full"]:
            return [a,("План Б",label(target-1)),("При росте расхода","на круг раньше"),("Уверенность",grade)]
    return [a,("План Б","нет расчёта")]


def auto_plan(frame, me, fuel, rates):
    """Estimate reachable stops. No invented service times or compound names."""
    import math
    if (frame.get("kind") != "RACE" or me.get("finish") or in_lane(me)
            or (not fuel.get("history") and (fuel.get("n", 0) < 3 or (me.get("laps") or 0) < 3))):
        return {}
    burn, tank, cap, left = (fuel.get(k) for k in ("avg","fuel","cap","left"))
    if not all(isinstance(x,(int,float)) and math.isfinite(x) and x>0 for x in (burn,tank,cap,left)):
        return {}
    lap = me.get("laps") or 0
    length = frame.get("track_len") or 0
    pos = lap + (min(1.,max(0.,(me.get("lap_dist") or 0)/length)) if length>0 else 0)
    end = round(pos+left)
    if not lap+1 < end < 100000:
        return {}
    reserve = .5*burn
    limits = {"Топливо": (tank-reserve)/burn}
    full = (cap-reserve)/burn
    ve = fuel.get("ve") or {}
    if ve.get("laps") is not None and ve.get("avg"):
        limits["Энергия"] = ve["laps"]
        full = min(full,100/ve["avg"])
    wheels = me.get("wheels") or []
    wear = [w.get("wear") if w.get("wear_known",True) else None for w in wheels] or me.get("tyre_wear") or []
    # The iRacing scoring snapshot can still describe the previous set.
    report = fuel.get("tyre_report") or {}
    if frame.get("game")=="iracing":
        rates = None
        estimate = fuel.get("ir_tread") or {}
        if report.get("grade") in ("средняя","высокая") and estimate.get("count",0)>=3:
            wear = [v/100 for v in estimate["pct"]]
            rates = estimate["rates"]
    threshold = 10
    if report.get("grade") in ("средняя","высокая"):
        threshold += min(7,math.ceil(report.get("error") or 0))
    if (rates and len(rates)==len(wear)==4 and max(rates)>0
            and all(isinstance(w,(float,int)) and 0<=w<=1 for w in wear)):
        limits["Шины"] = min((100*w-threshold)/r for w,r in zip(wear,rates) if r>0)
        full = min(full,(100-threshold)/max(rates))
    reason = min(limits,key=limits.get)
    safe = math.floor(pos+limits[reason]+1e-6)
    if full < 1 or safe < lap+1 and tank/burn < lap+1-pos:
        return {}
    target = max(lap+1,safe)
    weather = fuel.get("weather") or {}
    switch = weather.get("switch")
    fade = report.get("fade") if report.get("grade") in ("средняя","высокая") else None
    move = None
    aero = frame.get("aero") or {}
    if aero.get("puncture") or any(w.get("puncture") for w in wheels):
        reason, target = "Прокол", lap+1
    elif aero.get("damage") or aero.get("wheel_damage"):
        reason, target = "Повреждение", lap+1
    elif target < end and target <= lap+3 and (frame.get("safety_flag") or frame.get("game_phase")==6):
        reason, target = "Нейтрализация", lap+1
    elif (switch and not caution(frame) and not frame.get("safety_flag") and not me.get("off_track") and
          ((target<end and target<=lap+3) or (weather.get("strong") and left>=3))):
        move = switch
        reason = "На дождевые" if switch=="wettyres" else "На слики"
        target = lap+1
    elif (fade and fade>=.6 and not switch and not me.get("local_yellow") and target<end and lap+2<=target<=lap+3 and not caution(frame)
          and not frame.get("safety_flag") and (frame.get("wet") or 0)<=.05 and (frame.get("rain") or 0)<=.02
          and math.ceil((end-target+1)/int(full))==math.ceil((end-target)/int(full))):
        target -= 1
        reason = "Потеря темпа на шинах"
    step = math.floor(full)
    if (end-target)/step > 100:
        return {}
    visits = int(me.get("pitstops") or 0)
    if not 0 <= visits <= 100:
        return {}
    stops = [[n,None] for n in range(target,end,step)]
    # Offer a fuel target only when saving alone can avoid the last stop.
    saving = None
    if (len(stops)==1 and reason=="Топливо" and fuel.get("n",0)>=3 and not caution(frame)
            and all(v>=left for k,v in limits.items() if k!="Топливо")):
        budget = (tank-reserve)/left
        if .95*burn<=budget<burn-.01:
            saving = math.floor(budget*100)/100
    return dict(auto=True, full=step, visits=visits, laps=end, reserve=reserve, capacity=cap,
                save_target=saving, minimum=threshold if "Шины" in limits else 10,
                tyre_estimate=frame.get("game")=="iracing" and "Шины" in limits,
                history=fuel.get("history"), burn=burn,
                fade=fuel.get("fade",0.), age=fuel.get("age",0.),
                range_left=limits.get(reason), switch=move, pace_loss=fade if reason=="Потеря темпа на шинах" else None,
                stops=[[0,None]]*visits+stops,
                changes=["—"]*visits+[(reason if move and not i else "—") for i in range(len(stops))],
                reason=reason if stops else "До финиша", target=target if stops else None,
                count=len(stops), tyres="Шины" in limits)


def live_values(frame, me, fuel, rates, plan, marker, advice=None, context=None, spoken=None):
    import math
    lap = int(me.get("laps") or 0)
    length = frame.get("track_len") or 0
    progress = min(1., max(0., (me.get("lap_dist") or 0) / length)) if length > 0 else 0
    at = lap + progress
    left = fuel.get("left")
    total = frame.get("max_laps") or 0
    if left is None and 0 < total < 100000:
        left = max(0., total - at)
    values = {"lap": str(lap + 1), "plan": "По телеметрии"}
    if left is not None:
        values["left"] = f"{left:.1f} кр."
    burn = fuel.get("avg")
    available = fuel.get("fuel")
    limits = []
    reserve = plan.get("reserve", 0)
    if burn and available is not None:
        values["avg"] = f"{burn:.2f} л/кр."
        values["range"] = f"{available/burn:.1f} кр."
        if plan.get("refuel", True):
            limits.append(max(0., (available-reserve)/burn))
        if left:
            balance = available - left * burn
            values["balance"] = f"{balance:+.1f} л"
            values["save"] = f"{max(0., -balance/left):.2f} л/кр."
    energy = (fuel.get("ve") or {}).get("laps")
    if energy is not None:
        limits.append(energy)
    wheels = me.get("wheels") or []
    wear = [w.get("wear") if w.get("wear_known", True) else None for w in wheels] or me.get("tyre_wear") or []
    estimated = fuel.get("ir_tread") if frame.get("game")=="iracing" else None
    if frame.get("game")=="iracing":
        wear = [v/100 for v in estimated["pct"]] if estimated else []
        rates = estimated["rates"] if estimated else None
    if len(wear) == 4 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in wear):
        def tyres(nums):
            return ("≈ " if estimated else "")+"  ".join(str(round(max(0., v))) for v in nums[:2]) + "  /  " + "  ".join(str(round(max(0., v))) for v in nums[2:])
        pct = [v*100 for v in wear]
        values["wear"] = tyres(pct)
        if rates and len(rates)==4 and max(rates)>0:
            limit = plan.get("minimum", 10.)
            life = max(0., min((w-limit)/r for w,r in zip(pct,rates) if r>0))
            values["life"] = ("≈ " if estimated else "")+f"{life:.1f} кр."
            if not estimated or ((fuel.get("tyre_report") or {}).get("grade") in ("средняя","высокая")
                                 and estimated.get("count",0)>=3):
                limits.append(life)
            if left is not None:
                values["finish"] = tyres([w-left*r for w,r in zip(pct,rates)])
    if frame.get("kind") != "RACE":
        values.pop("plan", None)
        for k in ("left","balance","save","finish"):
            values.pop(k,None)
        return values
    if me.get("finish"):
        return values
    if marker:
        if spoken is not None:
            spoken["exit_position"] = marker[0]
        values["exit"] = f"P{marker[0]}  ·  {marker[1]:.1f} с"
    visits = int(me.get("pitstops") or 0)
    stops = plan.get("stops", [])[visits:]
    if plan:
        values["plan"] = "Автоплан" if plan.get("auto") else "План №" + str(plan.get("number", 1))
        values["stops"] = str(len(stops))
    elif fuel.get("stops") is not None and fuel.get("cap"):
        values["stops"] = str(fuel["stops"]) + " по топливу"
    if stops:
        loss = (context.loss if context and (not context.measured or plan.get("auto")) else None) or next_loss(plan,visits)
        if loss:
            values["loss"] = f"{loss:.1f} с"
    if plan.get("auto") and stops and context and context.pace and not context.blocked:
        loss = context.loss or next_loss(plan,visits)
        delay,blocker = context.traffic(stops[0][0]-at,loss,context.pace)
        if blocker:
            values["traffic"] = f"За P{blocker} · +{delay:.1f} с"
    if plan.get("auto") and not stops:
        values["pit"] = "Без остановок"
        return values
    target = stops[0][0] if stops else None
    safe = None
    if limits and (left is None or min(limits) < left):
        safe = math.floor(at + min(limits))
        if not plan.get("auto"):
            target = min(target, safe) if target is not None else safe
    if target is None or not left:
        return values
    target = max(lap+1, target)
    if target >= round(at+left):
        return values
    if spoken is not None and stops and target<stops[0][0] and not plan.get("auto"):
        spoken["limit_stop"] = target
        spoken["limit_reason"] = ("Энергия" if energy is not None and energy==min(limits)
                                  else "Топливо" if burn and available is not None and
                                  (available-reserve)/burn<=min(limits)+1e-6 else "Шины")
    earliest = max(lap+1, target-2)
    end = stops[1][0] if len(stops)>1 else round(at+left)
    latest = target
    if stops and plan.get("compounds") and burn and available is not None:
        import yassno_strategy as sim
        try:
            race = sim.Race(**dict(plan["race"], burn=burn))
            current, nxt = [sim.Compound(**c) for c in plan["compounds"][visits:visits+2]]
            last_stop = plan["stops"][visits-1][0] if visits else 0
            fresh = plan["changes"][visits] != "Оставить"
            results = []
            ctx = context or PitContext(blocked=caution(frame) or in_lane(me))
            latest_safe = min(end-1,target+2,safe if safe is not None else target+2)
            for stop in range(earliest,latest_safe+1):
                before, after = stop-at, end-stop
                tank = available-before*burn
                fill = max(0.,after*burn+reserve-tank) if race.refuel else 0.
                if (tank < reserve-1e-6 or tank+fill > min(fuel.get("cap") or race.capacity,race.capacity)+1e-6
                        or after<=0 or tank+fill-after*burn < reserve-1e-6):
                    continue
                if race.max_stint and max(stop-last_stop,after)>race.max_stint:
                    continue
                if fresh and after>nxt.life(race.min_rubber,race.laps):
                    continue
                if not fresh and (end-last_stop>current.life(race.min_rubber,race.laps)
                                  or (safe is not None and end>safe and not race.refuel)):
                    continue
                before_cost = sim.stint_time(race,current,at-last_stop,before,available)
                pace = ctx.pace or fuel.get("pace")
                if valid(pace):
                    baseline = sim.stint_time(race,current,at-last_stop,1,available)
                    before_cost += max(-3.,min(3.,pace-baseline))*before
                service = race.service_time(fill,fresh)
                if ctx.loss and not ctx.measured:
                    service = ctx.loss
                age = 0 if fresh else stop-last_stop
                after_cost = sim.stint_time(race,nxt,age,after,tank+fill)
                out = sim.stint_time(race,nxt,age,1,tank+fill)
                delay,blocker = ctx.traffic(before,service,out)
                elapsed = before_cost+service
                split = {n:elapsed+sim.stint_time(race,nxt,age,n-stop,tank+fill)
                         for n in range(stop,latest_safe+1)}
                results.append(PitOption(stop,elapsed+after_cost,service,delay,blocker,split))
            if results:
                best = min(r.cost+r.traffic for r in results)
                if (advice is not None and spoken and spoken.get("limit_stop")==target
                        and not ctx.blocked and .15<=target-at<=4 and target<stops[0][0]):
                    feasible = next((r for r in results if r.lap==target),None)
                    if feasible:
                        advice.update(stop=target,gain=0.,reason=spoken["limit_reason"],
                                      loss=feasible.loss,resource=True)
                if advice is not None and target==stops[0][0]:
                    advice.update(compare_stops(results,target,at,ctx))
                    rows = rejoin_rows(results,target,advice.get("stop"),at,ctx)
                    if rows:
                        if spoken is not None:
                            spoken["rejoins"] = rows
                        if advice.get("stop"):
                            advice["rejoins"] = rows
                options = [r.lap for r in results if r.cost+r.traffic<=best+.5]
                earliest,latest = min(options+[target]),max(options+[target])
                base = next((r for r in results if r.lap==target),None)
                if base:
                    if spoken is not None and not ctx.blocked and target==stops[0][0]:
                        alt = min((r for r in results if r.lap!=target),
                                  key=lambda r:r.cost+r.traffic,default=None)
                        if alt:
                            spoken["backup"] = (alt.lap,alt.cost+alt.traffic-base.cost-base.traffic,
                                                "Трафик" if alt.traffic<base.traffic else "К плану А")
                    values["loss"] = f"{base.loss:.1f} с"
                    if base.blocker:
                        values["traffic"] = f"За P{base.blocker} · +{base.traffic:.1f} с"
        except (ValueError, KeyError, TypeError, ZeroDivisionError, IndexError):
            pass
    if not stops and plan:
        values["stops"] = "Нужен пит"
    if stops:
        values["mix"] = plan["changes"][visits]
    if not plan.get("refuel", True):
        values["add"] = "Без дозаправки"
    elif burn and available is not None:
        capacity = fuel.get("cap") or plan.get("capacity")
        if capacity:
            earliest = max(earliest, math.ceil(end-(capacity-reserve)/burn))
            tank = max(0., available - (target-at)*burn)
            need = max(0., (end-target)*burn+reserve-tank)
            amount = min(need,max(0.,capacity-tank))
            values["add"] = f"{amount:.1f} л"
            if spoken is not None and amount>=.05 and need<=capacity-tank+.001:
                spoken["add_litres"] = amount
                spoken["add_lap"] = target
                spoken["add_visit"] = visits
            if end-target > (capacity-reserve)/burn+1e-6:
                values["stops"] = "Нужен ещё пит"
    delta = target-lap-1
    values["pit"] = f"через {delta} кр." if delta else "этот круг"
    values["window"] = f"{earliest}–{latest} кр." if earliest < latest else f"{target} кр."
    return values

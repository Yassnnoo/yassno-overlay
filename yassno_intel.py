"""Race Intelligence. Consume normalised scoring snapshots, never poll the simulators."""
from collections import deque
import hashlib
from dataclasses import dataclass, field
import json
from statistics import median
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

    def observe(self, car, now, neutral):
        laps, last = car["laps"], car["last"]
        stops = car.get("pitstops", 0)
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


class RaceIntel:
    def __init__(self):
        self.session = None
        self.history = {}
        self.elapsed = -1
        self.plan = {}
        self.lookup = None
        self.next_read = 0.
        self.loss = None

    def update(self, frame, cfg):
        now = frame.get("elapsed", 0.)
        session = session_key(frame)
        if session != self.session or now < self.elapsed - 1:
            self.history.clear()
            self.session = session
            self.elapsed = -1
            self.plan, self.lookup, self.next_read, self.loss = {}, None, 0., None
        if self.elapsed >= 0 and now - self.elapsed < .10:
            return
        self.elapsed = now
        cars = frame["cars"]
        neutral = caution(frame)
        for car in cars:
            key = car["key"]
            h = self.history.get(key)
            driver = car.get("driver", "")
            if not h or h.driver != driver or car["laps"] < h.laps:
                h = self.history[key] = History(car["laps"], car.get("pitstops", 0), car["last"], driver)
            h.observe(car, now, neutral)
        if len(self.history) != len(cars):
            active = {c["key"] for c in cars}
            self.history = {k: v for k, v in self.history.items() if k in active}
        if (cfg.get("st_pit_exit") or cfg.get("live_engineer")) and frame.get("kind") == "RACE":
            me = next((c for c in cars if c["player"]), None)
            if me:
                self.loss = self.pit_loss(frame, me, cfg)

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
    if (rates and len(rates)==len(wear)==4 and max(rates)>0
            and all(isinstance(w,(float,int)) and 0<=w<=1 for w in wear)):
        limits["Шины"] = min((100*w-10)/r for w,r in zip(wear,rates) if r>0)
        full = min(full,90/max(rates))
    reason = min(limits,key=limits.get)
    safe = math.floor(pos+limits[reason]+1e-6)
    if full < 1 or safe < lap+1 and tank/burn < lap+1-pos:
        return {}
    target = max(lap+1,safe)
    aero = frame.get("aero") or {}
    if aero.get("puncture") or any(w.get("puncture") for w in wheels):
        reason, target = "Прокол", lap+1
    elif aero.get("damage") or aero.get("wheel_damage"):
        reason, target = "Повреждение", lap+1
    elif target < end and target <= lap+3 and (frame.get("safety_flag") or frame.get("game_phase")==6):
        reason, target = "Нейтрализация", lap+1
    elif target < end and target <= lap+3 and (frame.get("rain") or 0)>=.15 and (frame.get("wet") or 0)>=.1:
        reason, target = "Мокрая трасса", lap+1
    step = math.floor(full)
    if (end-target)/step > 100:
        return {}
    visits = int(me.get("pitstops") or 0)
    if not 0 <= visits <= 100:
        return {}
    stops = [[n,None] for n in range(target,end,step)]
    return dict(auto=True, visits=visits, laps=end, reserve=reserve, capacity=cap,
                history=fuel.get("history"), burn=burn,
                stops=[[0,None]]*visits+stops, changes=["—"]*(visits+len(stops)),
                reason=reason if stops else "До финиша", target=target if stops else None,
                count=len(stops), tyres="Шины" in limits)


def live_values(frame, me, fuel, rates, plan, marker, advice=None):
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
    if len(wear) == 4 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in wear):
        def tyres(nums):
            return "  ".join(str(round(max(0., v))) for v in nums[:2]) + "  /  " + "  ".join(str(round(max(0., v))) for v in nums[2:])
        pct = [v*100 for v in wear]
        values["wear"] = tyres(pct)
        if rates and len(rates)==4 and max(rates)>0:
            limit = plan.get("minimum", 10.)
            life = max(0., min((w-limit)/r for w,r in zip(pct,rates) if r>0))
            values["life"] = f"{life:.1f} кр."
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
        values["exit"] = f"P{marker[0]}  ·  {marker[1]:.1f} с"
    visits = int(me.get("pitstops") or 0)
    stops = plan.get("stops", [])[visits:]
    if plan:
        values["plan"] = "Автоплан" if plan.get("auto") else "План №" + str(plan.get("number", 1))
        values["stops"] = str(len(stops))
    elif fuel.get("stops") is not None and fuel.get("cap"):
        values["stops"] = str(fuel["stops"]) + " по топливу"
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
            latest_safe = min(end-1, target+2, safe if safe is not None else target)
            for stop in range(earliest, latest_safe+1):
                before, after = stop-at, end-stop
                tank = available-before*burn
                fill = max(0., after*burn+reserve-tank) if race.refuel else 0.
                if tank < reserve or tank+fill > race.capacity or after <= 0:
                    continue
                if fresh and after > nxt.life(race.min_rubber, race.laps):
                    continue
                cost = sim.stint_time(race,current,at-last_stop,before,available)
                if valid(fuel.get("pace")):
                    baseline = sim.stint_time(race,current,at-last_stop,1,available)
                    cost += (fuel["pace"]-baseline)*before
                cost += sim.stint_time(race,nxt,0 if fresh else stop-last_stop,after,tank+fill)
                results.append((cost+race.service_time(fill,fresh),stop))
            if results:
                best,optimal = min(results)
                if advice is None:
                    target = optimal
                elif target == stops[0][0]:
                    cost = next((v for v,n in results if n == target), None)
                    if cost is not None and optimal < target and cost-best >= .5:
                        advice.update(stop=optimal, gain=cost-best)
                options = [n for cost,n in results if cost <= best+0.5]
                earliest, latest = min(options + [target]), max(options + [target])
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
            values["add"] = f"{min(need,max(0.,capacity-tank)):.1f} л"
            if earliest > target:
                values["stops"] = "Нужен ещё пит"
    delta = target-lap-1
    values["pit"] = f"через {delta} кр." if delta else "этот круг"
    values["window"] = f"{earliest}–{latest} кр." if earliest < latest else f"{target} кр."
    return values

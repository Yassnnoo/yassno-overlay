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
        if cfg.get("st_pit_exit") and frame.get("kind") == "RACE":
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

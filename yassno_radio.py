"""Team Radio. Simulation time drives detection, monotonic time drives playback."""
import queue
import threading
import time

import yassno_intel as intel
import yassno_radio_audio as audio
from yassno_radio_events import CATEGORIES, EVENTS, MODES, Detector
from yassno_radio_packs import Library

DEFAULTS = {
    "radio_enabled": False, "radio_pack": "pizdabol", "radio_mode": 1,
    "radio_volume": 80, "radio_device": "", "radio_fx": False, "radio_strength": 65,
    "radio_frequency": 50, "radio_explicit": False, "radio_captions": True,
    "radio_text": False, "radio_mute": "", "radio_repeat": "",
    **{"radio_cat_" + group: True for group in CATEGORIES}
}


def button(value):
    try:
        device, index = map(int, value.split(":"))
        if 0 <= device < 16 and 0 <= index < 32:
            return device, index
    except (AttributeError, ValueError):
        pass
    return None


class Player:
    """One serial playback worker. Cancellation never blocks the Tk thread."""
    def __init__(self):
        self.jobs = queue.Queue(maxsize=1)
        self.thread = None
        self.busy = False
        self.speaking = False
        self.cancel = threading.Event()
        self.status = ""
        self.last = None

    def stop(self):
        self.cancel.set()

    def play(self, cfg, key, preview=False, repeat=False):
        if self.busy:
            return
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=self.worker, daemon=True, name="TeamRadio")
            self.thread.start()
        self.busy = True
        self.status = ""
        self.cancel = threading.Event()
        self.jobs.put_nowait((cfg.copy(), key, preview, repeat, self.cancel))

    def worker(self):
        library = Library()
        while True:
            cfg, key, preview, repeat, cancel = self.jobs.get()
            try:
                clip = self.last if repeat else library.choose(cfg, key, preview, defer=True)
                if clip is None and key == "lap.session_best" and not repeat:
                    clip = library.choose(cfg, "lap.personal_best", defer=True)
                if clip is None or (clip.explicit and not cfg.get("radio_explicit")):
                    self.status = "Нет доступной записи. Проверь файлы и разрешение лексики."
                    continue
                def started():
                    if not cancel.is_set():
                        self.speaking = True
                        self.last = clip
                        if not preview and not repeat:
                            library.played()
                audio.listen(clip.path, cfg, cancel, clip.processed, started)
            except Exception as exc:
                self.status = str(exc)
            finally:
                self.speaking = False
                self.busy = False


class PlanSource:
    """Reuse the engineer's selected stop plan without filesystem access on a render tick."""
    def __init__(self):
        self.plan = {}
        self.reader = intel.RaceIntel()
        self.thread = None
        self.next_read = 0.

    def refresh(self, frame, me, now):
        if now < self.next_read or (self.thread and self.thread.is_alive()):
            return
        self.next_read = now + 5
        # The reader needs identity and pit count only.
        snapshot = {k:frame.get(k) for k in ("game", "track", "track_len")}
        driver = {k:me.get(k) for k in ("model", "vehicle", "cls", "pitstops")}

        def read():
            self.reader.pit_loss(snapshot, driver, {})
            self.plan = self.reader.plan
        self.thread = threading.Thread(target=read, daemon=True, name="RadioPlan")
        self.thread.start()


SHORT_EVENTS = frozenset(("damage.spin","damage.collision","damage.gravel","damage.cut",
                          "tyres.lock","tyres.spin"))


PRACTICE = {"PRACTICE", "TEST", "WARMUP"}
INCIDENTS = ("damage.collision", "damage.spin", "damage.gravel", "damage.off",
             "damage.cut", "tyres.lock", "tyres.spin")


class SessionCalls:
    """Keep driving-session state across garage visits and brief telemetry gaps."""
    def __init__(self):
        self.identity = None
        self.elapsed = -1
        self.started = self.ended = self.saw_pits = False
        self.counts = {}

    def update(self, frame, me):
        identity = intel.session_key(frame)
        elapsed = frame.get("elapsed")
        if identity != self.identity or (elapsed is not None and elapsed < self.elapsed - 2):
            self.__init__()
            self.identity = identity
        if elapsed is not None:
            self.elapsed = elapsed
        self.saw_pits |= intel.in_lane(me)
        finished = bool(me.get("finish") or frame.get("game_phase") == 8)
        if finished and not self.ended:
            self.ended = True
            return "end" if self.started else None
        # Qualifying begins in the monitor. Practice begins on taking control, even in the pit box.
        ready = (frame.get("kind") == "QUALIFYING" or frame.get("in_realtime") is True
                 or (me.get("speed") or 0) > 1)
        if not self.ended and not self.started and ready:
            self.started = True
            if frame.get("kind") in PRACTICE and not self.saw_pits and (me.get("laps") or 0) > 0:
                return None  # Attached midway through a stint.
            return "start"
        return None

    def practice(self, events, cue):
        if not self.started or self.ended:
            return []
        result = ["practice.hello"] if cue == "start" else []
        # One excursion can trigger gravel, spin and off-track in the same frame.
        incident = next((k for k in INCIDENTS if k in events), None)
        if incident:
            self.counts[incident] = self.counts.get(incident, 0) + 1
            if self.counts[incident] % 3 == 0:
                result.append(incident)
        for key in events:
            if key in INCIDENTS or key.startswith(("reactions.", "jokes.", "lap.", "rivals.", "race.")):
                continue
            if key in ("pit.entry", "pit.exit", "damage.mistakes"):
                continue
            result.append(key)
        return result


class TeamRadio:
    def __init__(self):
        self.player = Player()
        self.muted = False
        self.session = None
        self.calls = SessionCalls()
        self.next_poll = 0.
        self.reset()

    def reset(self):
        self.player.stop()
        self.player.last = None
        self.detector = Detector()
        self.pending = {}
        self.last_event = -1.
        self.cooldown = {}
        self.caption = None
        self.last = None
        self.current = None
        self.until = self.gate = 0.
        self.session = None
        self.elapsed = -1
        self.plan = PlanSource()

    def control(self, action):
        if action == "mute":
            self.muted = not self.muted
            self.player.stop()
            self.pending.pop("repeat", None)
        elif self.last and not self.muted and self.player.last:
            self.pending["repeat"] = time.monotonic() + 8

    def enqueue(self, events, cfg, now):
        for key in events:
            event = EVENTS.get(key)
            if not event or not event.supported:
                continue
            group = "reactions" if key.startswith(("practice.", "qual.")) else key.split(".")[0]
            if (not cfg.get("radio_cat_" + group, True)
                    or cfg.get("radio_mode", 1) < event.mode or now < self.cooldown.get(key, 0)):
                continue
            self.pending.setdefault(key, now + (6 if event.priority >= 4 else 10))
        # A brief slide can end while the previous line is still playing.
        for key in SHORT_EVENTS:
            if key in self.pending:
                self.pending[key]=min(self.pending[key],now+3.5)
        for primary, other in (("damage.spin","damage.off"),("damage.gravel","damage.off"),
                               ("damage.spin","damage.gravel"),("flags.safety","flags.fcy"),
                               ("pit.good","pit.exit"),("pit.bad","pit.exit"),
                               ("race.good_start","rivals.pass")):
            if primary in self.pending:
                self.pending.pop(other,None)
        # A session record is also a PB. A partial pack may contain only the PB.
        if "lap.session_best" in self.pending:
            self.pending.pop("lap.personal_best", None)
        if "pit.box" in self.pending:
            self.pending.pop("strategy.pit_lap", None)

    def dispatch(self, cfg, now):
        def priority(key):
            return EVENTS[key].priority if key != "repeat" else 2
        for key, expiry in list(self.pending.items()):
            if (now >= expiry or (priority(key) == 6 and not self.detector.quiet)
                    or (key == "reactions.random" and not self.detector.quiet)
                    or (key in self.detector.edges and key not in self.detector.conditions)):
                del self.pending[key]
        if not self.pending:
            return
        key = min(self.pending, key=lambda k: (priority(k), k not in SHORT_EVENTS))
        level = priority(key)
        urgent = level == 1 and (not self.current or priority(self.current) > 1)
        if self.player.busy:
            if urgent:
                self.player.stop()
            return
        if (level > 2 and now < self.gate and key not in SHORT_EVENTS) or (level == 2 and now < self.last_event + 1.3):
            return
        del self.pending[key]
        repeat = key == "repeat"
        if repeat:
            key = self.last
            if not key:
                return
        self.last_event = now
        self.current = key
        self.caption = (7-level, key, self.detector.captions.get(key, EVENTS[key].title))
        self.until = now + 4
        gap = 1 - min(100,max(0,cfg.get("radio_frequency",50))) / 100
        mode = cfg.get("radio_mode", 1)
        self.gate = max(self.gate, now + (1.3 if level <= 2 else 6 + gap * (18 if mode < 3 else 12)))
        self.cooldown[key] = now + (15 if level <= 2 else 75 + gap * 150)
        if key.startswith("strategy."):
            self.cooldown[key] = now + 12
        if key == "weather.rain_heavy":
            self.pending.pop("weather.rain_start", None)
        if level <= 2:
            self.pending = {k:v for k,v in self.pending.items() if priority(k) < 5}
        if not (self.muted or cfg.get("radio_text")):
            self.player.play(cfg, key, repeat=repeat)

    def tick(self, cfg, frame, fuel_calc, now):
        enabled = cfg.get("radio_enabled")
        if not enabled or not frame or (frame.get("in_realtime") is False
                                       and frame.get("kind") != "QUALIFYING"):
            if self.session is not None:
                self.reset()
            return
        if now < self.next_poll:
            return
        self.next_poll = now + .125
        me = next((c for c in frame.get("cars", ()) if c.get("player")), None)
        if not me or frame.get("teammate_driving") or frame.get("game") not in ("lmu","rf2","iracing"):
            if self.session is not None:
                self.reset()
            return
        session = intel.session_key(frame) + (me.get("key"),me.get("driver"))
        elapsed = frame.get("elapsed") or 0
        if session != self.session or elapsed < self.elapsed - 2:
            self.reset()
            self.session = session
        self.elapsed = elapsed
        kind = frame.get("kind")
        cue = self.calls.update(frame, me)
        if kind == "QUALIFYING":
            if cue:
                self.pending.clear()
                self.enqueue(["qual." + cue], cfg, now)
            if now >= self.until:
                self.caption = self.current = None
            self.dispatch(cfg, now)
            return
        if kind == "RACE" and (cfg.get("radio_cat_strategy", True) or cfg.get("radio_cat_pit", True)):
            self.plan.refresh(frame, me, now)
        if self.player.last and not self.player.busy and self.current and self.player.status == "":
            self.last = self.current
        if not self.player.busy and now >= self.until:
            self.caption = self.current = None
        fuel = fuel_calc.compute(frame, 0., cfg.get("fuel_avg", 5)) if cfg.get("radio_cat_fuel",True) else None
        events = self.detector.detect(frame, me, cfg, now, fuel, self.plan)
        if kind in PRACTICE:
            events = self.calls.practice(events, cue)
            if intel.in_lane(me) or self.calls.ended:
                allowed = {"practice.hello", "pit.speed"}
                self.pending = {k:v for k,v in self.pending.items() if k in allowed}
                events = [key for key in events if key in allowed]
        self.enqueue(events, cfg, now)
        self.dispatch(cfg, now)

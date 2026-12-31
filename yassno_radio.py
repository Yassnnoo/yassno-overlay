"""Team Radio. Simulation time drives detection, monotonic time drives playback."""
import queue
import math
import threading
import time

from yassno_settings import valid_button
import yassno_intel as intel
import yassno_coach as coach
import yassno_radio_audio as audio
from yassno_radio_events import CATEGORIES, EVENTS, MODES, Detector, PitCycle
from yassno_radio_packs import Library, voices_dir

DEFAULTS = {
    "radio_enabled": False, "radio_pack": "pizdabol", "radio_mode": 1,
    "radio_volume": 80, "radio_device": "", "radio_fx": False, "radio_strength": 65,
    "radio_frequency": 50, "radio_explicit": False, "radio_captions": True,
    "radio_text": False, "radio_mute": "", "radio_repeat": "", "radio_contact": "",
    **{"radio_cat_" + group: True for group in CATEGORIES}
}


def button(value):
    try:
        device, index = map(int, value.split(":"))
        if valid_button(device, index):
            return device, index
    except (AttributeError, ValueError):
        pass
    return None


def spoken_count(value, forms=None, *, seconds=False):
    """Integer race radio. Match Russian gender and the 11–14 exception."""
    if not isinstance(value,(int,float)) or not 0<=value<999.5:
        return []
    if seconds and value<1:
        return ["under"]
    n = int(round(value,8)+.5)
    if n>999:
        return []
    tail = n%100
    parts = [str(n-tail)] if n>=100 else []
    if tail>=20:
        parts.append(str(tail-tail%10))
        tail %= 10
    if tail or not parts:
        parts.append({1:"one",2:"two"}.get(tail,str(tail)) if seconds else str(tail))
    if seconds:
        forms = ("sec1","sec2","sec5")
    if forms:
        index = 2 if 11<=n%100<=14 else 0 if n%10==1 else 1 if n%10 in (2,3,4) else 2
        parts.append(forms[index])
    return parts


LITRES = ("liter","liters2","liters5")
LAPS = ("lap","laps2","laps5")
PERCENT = ("percent","percent2","percent5")


BATTLE_LINES = {
    "pro": ["Ты быстрее. Готовь атаку на выходе.", "Машина сзади близко. Защищай позицию.", "До остановки побереги шины.", "Если заедем сейчас, можем выйти впереди.", "На выезде трафик. Можем проехать ещё круг.", "Бензина хватит. Можно прибавить."],
    "katya": ["Ты быстрее. Подбирайся к нему на выходе.","Сзади догоняют. Прикрой внутреннюю.","Не спеши. Побереги шины за ним.","Если заедем сейчас, можем выйти впереди.","После пита попадём в трафик. Есть запас на круг.","До финиша топлива хватает. Можешь атаковать."],
    "pizdabol": ["Достаёшь его. Подожми на выходе!","Он уже на хвосте.","Не жги резину. Он никуда не денется.","Нырнём в боксы сейчас, можем его обойти.","На выезде толпа. Можем ещё круг проехать.","Бензина хватит. Давай, жми!"],
}
BATTLE_KEYS = ("attack", "defend", "save", "cut", "traffic", "push")


def pit_call(proposal, stop, me, data):
    """Explain a validated stop change only when it applies to this lap."""
    lap = (me.get("laps") or 0) + 1
    if not proposal.get("gain"):
        return
    if stop == lap and (proposal.get("cut") or "").startswith("Андеркат"):
        return "battlecut"
    if (stop == lap + 1 and proposal.get("previous") == lap
            and proposal.get("reason", "").startswith("Обход трафика")
            and data.get("avg") and (data.get("fuel") or 0) >= 2.1 * data["avg"]):
        return "battletraffic"


def battle_advice(frame, me, history, fuel, plan):
    lap = me.get("laps") or 0
    place = me.get("place")
    if (frame.get("kind") != "RACE" or frame.get("game_phase") != 5 or not place or lap < 3
            or frame.get("teammate_driving") or intel.caution(frame) or frame.get("safety_flag")
            or (frame.get("rain") or 0) > .02 or (frame.get("wet") or 0) > .05):
        return
    def pace(car):
        h = history.get(car.get("key"))
        if (h and h.driver == car.get("driver", "") and not intel.in_lane(car)
                and not any(car.get(f) for f in ("finish","missing_position","lap_invalid","off_track","local_yellow","flag"))):
            return h.stint_pace()
    own = pace(me)
    if not own:
        return
    visits = int(me.get("pitstops") or 0)
    stops = plan.get("stops") or []
    target = stops[visits][0] if visits < len(stops) else None
    if target and target <= lap + 1:
        return
    total = intel.finish_lap(frame, me, own[0])
    at = intel.progress(me, frame.get("track_len")) or lap
    horizon = min(target or math.inf, total or math.inf) - at
    ahead = None
    for car in frame.get("cars", ()):
        pos = car.get("place")
        if not pos or abs(pos-place)!=1 or car.get("cls")!=me.get("cls"):
            continue
        other = pace(car)
        if not other:
            continue
        gap = intel.interval(me, car, frame.get("track_len"), own[0])
        if not gap or (gap>0)!=(pos<place) or not .55 <= abs(gap) <= 5:
            continue
        delta = other[0]-own[0]
        catch = intel.catch_laps(gap, delta)
        if not catch or abs(delta)<max(.25, own[2]+other[2]) or catch>min(4,horizon):
            continue
        label = "Догоним" if gap>0 else "Догонит"
        detail = f"{label} P{pos} ≈ за {math.ceil(catch)} кр. · {abs(delta):.1f} с/кр."
        if -2<=gap<=-.55:
            return "defend",car["key"],detail
        if gap>0:
            ahead = ("attack",car["key"],detail)
            if gap<1.6 and target and 2<=target-lap<=3 and catch+1>=target-at:
                ahead = ("save",car["key"],f"P{pos} · {gap:.1f} с · пит на {target}-м")
    burn = fuel.get("avg")
    left = fuel.get("left")
    if left is None and total:
        left = total-at
    energy = (fuel.get("ve") or {}).get("laps")
    if (not target and left and 0<left<=3 and burn and burn>0
            and fuel.get("n",3)>=3 and (not fuel.get("ve") or (energy is not None and energy>=left+.5))
            and (fuel.get("fuel") or 0)>=burn*(left+.5)+(plan.get("reserve") or 0)):
        return "push",None,f"До финиша ≈ {math.ceil(left)} кр. · запас топлива ≥ ½ круга"
    return ahead


def spoken_answer(q, frame, me):
    """Build the response from this scoring snapshot, never reuse a stale gap."""
    parts = []
    variant = getattr(q,"variant",False)
    def phrase(*items):
        if parts:
            parts.append("|")
        parts.extend(items)

    def number(label,value,forms=None,seconds=False):
        tokens = spoken_count(value,forms,seconds=seconds)
        if tokens:
            phrase(label,*tokens)

    def pit(lap,offer=False):
        if lap is None:
            return
        left = lap-(me.get("laps") or 0)-1
        if left==0:
            phrase("now")
        elif left>0:
            if offer:
                number("offer2" if variant else "offer",lap)
            elif left==1:
                phrase("next")
            else:
                number("box" if variant else "until",left,LAPS)

    plan = q.plan or {}
    visits = int(me.get("pitstops") or 0)
    stops = plan.get("stops") or []
    target = stops[visits][0] if 0<=visits<len(stops) else None
    data = getattr(q,"fuel",{})
    if q.mode in ("auto","estimate","offer"):
        proposal = getattr(q,"details",{}) if q.mode=="offer" else q.proposal
        stop = q.offered[1] if q.mode=="offer" else proposal.get("target")
        tactical = pit_call(proposal,stop,me,data)
        if (tactical and not intel.caution(frame) and not frame.get("safety_flag")
                and not me.get("local_yellow") and not me.get("off_track") and not intel.in_lane(me)):
            return (tactical,)
        if stop:
            pit(stop,True)
        elif proposal.get("count")==0:
            phrase("finish")
        if proposal.get("gain"):
            number("gain",proposal["gain"])
    elif q.mode=="brief":
        if me.get("place"):
            number("pos2" if variant else "position",me["place"])
        if target:
            pit(target)
        elif data.get("left"):
            number("left2" if variant else "left",math.ceil(data["left"]))
    elif q.mode=="answer":
        if q.index==0:
            if target:
                pit(target)
                if data.get("add_litres",0)>0:
                    number("fill",math.ceil(data["add_litres"]-1e-6),LITRES)
                elif data.get("exit_position"):
                    number("exit",data["exit_position"])
            elif plan.get("auto") and plan.get("count")==0:
                phrase("end" if variant else "finish")
            elif data.get("left"):
                number("left2" if variant else "left",math.ceil(data["left"]))
        elif q.index==1:
            fuel = data.get("fuel")
            if fuel is not None and 0<fuel<1:
                phrase("less")
            elif fuel is not None:
                number("lit" if variant else "tank",fuel,LITRES)
            if data.get("avg") and fuel and fuel>=data["avg"]:
                number("fuel",int(fuel/data["avg"]),LAPS)
        elif q.index==2:
            wheels = me.get("wheels") or []
            wear = [w.get("wear") if w.get("wear_known",True) else None for w in wheels] or me.get("tyre_wear") or []
            if frame.get("game")=="iracing":
                estimate = data.get("ir_tread")
                if estimate:
                    number("wearEstimate",min(estimate["pct"]),PERCENT)
            elif len(wear)==4 and all(isinstance(x,(int,float)) and 0<=x<=1 for x in wear):
                number("tyre2" if variant else "wear",min(wear)*100,PERCENT)
        elif q.index in (3,4):
            ahead = q.index==3
            place = (me.get("place") or 0)+(-1 if ahead else 1)
            other = next((c for c in frame.get("cars",()) if c.get("place")==place and place>0),None)
            if other and me.get("place") and not other.get("finish"):
                if intel.in_lane(other):
                    phrase("boxed")
                else:
                    pace = me.get("last") or me.get("best")
                    gap = intel.interval(me,other,frame.get("track_len"),pace if intel.valid(pace) else None)
                    if gap is not None and (gap>0)==ahead and gap:
                        if abs(gap)<1:
                            phrase("frontClose" if ahead else "rearClose")
                        else:
                            label = ("ahead" if variant else "front") if ahead else ("rear2" if variant else "rear")
                            number(label,abs(gap),seconds=True)
        elif q.index==5:
            rain = frame.get("rain")
            if rain is not None and 0<=rain<=1:
                phrase("rain" if rain>=.04 else "cold")
            temp = frame.get("track_temp")
            if temp is not None and -50<=temp<=90:
                phrase("track" if not variant else "track2",*(["minus"] if temp<0 else []),*spoken_count(abs(temp)))
        if not parts:
            phrase("none")
    if parts:
        q.variant = not variant
    return tuple(parts)


GAP_CLIPS = {tuple(spoken_count(n,seconds=True)):f"gap{n}s" for n in range(1,31)}


def recorded_answer(folder, words):
    # Pro announces units before the value, avoiding spliced number endings.
    if folder.parent.name == "pro":
        aliases = {"one":"1","two":"2","tank":"litreLabel","lit":"litreLabel",
                   "pos2":"position","offer2":"offer","tyre2":"wear","left2":"left",
                   "ahead":"front","rear2":"rear","box":"until","end":"finish","track2":"track"}
        units = LITRES + LAPS + PERCENT + ("sec1","sec2","sec5")
        return tuple(aliases.get(word,word) for word in words if word not in units)
    # Older packs still understand the original list of numeric fragments.
    if words and words[0] in ("front","ahead","rear","rear2"):
        clip = GAP_CLIPS.get(tuple(words[1:]))
        if clip and (folder/(clip+".mp3")).is_file():
            return (words[0],clip)
    if words and words[0] in ("tank","lit") and (folder/"litreLabel.mp3").is_file():
        for j,word in enumerate(words):
            if word in LITRES:
                words = ("litreLabel",*words[1:j],*words[j+1:])
                break
    # Keep whole spoken numbers together when the pack has a complete take.
    result = []
    for word in words:
        if result and result[-1] in ("20","30","40","50") and word in ("1","2","3","4","5","6","7","8","9"):
            number = result[-1][0]+word
            if (folder/(number+".mp3")).is_file():
                result[-1] = number
                continue
        result.append(word)
    return tuple(result)


def grid_open(frame,me):
    return (frame.get("kind")=="RACE" and frame.get("game_phase") in (1,2,3)
            and not frame.get("start_light") and not frame.get("teammate_driving")
            and not intel.in_lane(me) and not me.get("finish") and not (me.get("laps") or 0)
            and (me.get("speed") or 0)<1)


def briefing(profile,me,plan,estimate=None):
    """Voice and card refer to the same personal sample. Only accepted plans have pit calls."""
    from yassno_debrief import WHEEL_NAMES
    pace = profile.get("pace")
    if not pace:
        return [],()
    minute,second = divmod(int(pace+.5),60)
    words = [f"pace{minute}"] if 1<=minute<=3 else ["pace0"]
    if minute not in (1,2,3):
        words.extend(spoken_count(pace,seconds=True))
    elif second:
        if second<10:
            words.append("0")
        words.extend(spoken_count(second))
    label = "Темп гонок" if profile["source"]=="race" else "Темп тренировок"
    mins,tenths = divmod(round(pace*10),600)
    rows = [(label,f"≈ {mins}:{tenths/10:04.1f}  ·  {profile['count']} кр.")]
    fuel,burn = me.get("fuel"),profile.get("burn")
    if burn:
        rows.append(("Расход",f"≈ {burn:.2f} л/кр."))
    wear = profile.get("wear") or (estimate or {}).get("rates")
    if wear and max(wear)-min(wear)>.01:
        i = wear.index(max(wear))
        rows.append((WHEEL_NAMES[i],f"≈ {wear[i]:.2f} %/кр."))
    stops = (plan or {}).get("stops") or []
    if stops and stops[0] and isinstance(stops[0][0],int) and 1<stops[0][0]<1000:
        lap = stops[0][0]
        rows.append(("План · первый пит",f"{lap}-й круг"))
        words.extend(["|","offer",*spoken_count(lap)])
    elif burn and fuel and 1<=fuel/burn<999:
        laps = int(fuel/burn)
        rows.append(("По топливу",f"≈ {laps} кр."))
        words.extend(["|","fuel",*spoken_count(laps,LAPS)])
    return rows,tuple(words)


def clear_to_speak(frame):
    inputs = frame.get("inputs") or {}
    return abs(inputs.get("steer") or 0)<.24 and (inputs.get("brk") or 0)<.2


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

    def play(self, cfg, key, preview=False, repeat=False, words=()):
        if self.busy:
            return
        if cfg.get("radio_pack") != getattr(self,"last_pack",None):
            self.last_pack = cfg.get("radio_pack")
            self.last = None
            if repeat:
                return
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=self.worker, daemon=True, name="TeamRadio")
            self.thread.start()
        self.busy = True
        self.status = ""
        self.cancel = threading.Event()
        self.jobs.put_nowait((cfg.copy(), key, preview, repeat, self.cancel, words))

    def worker(self):
        library = Library()
        while True:
            cfg, key, preview, repeat, cancel, words = self.jobs.get()
            try:
                pack = cfg.get("radio_pack")
                if repeat and isinstance(self.last,tuple):
                    words = self.last
                if words and pack in BATTLE_LINES:
                    try:
                        folder = voices_dir()/pack/"numbers415"
                        if not repeat:
                            words = library.variation(pack,words)
                        pcm = audio.compose(folder,recorded_answer(folder,words),cancel)
                    except (OSError,ValueError):
                        pcm = None
                    if cancel.is_set():
                        continue
                    if pcm:
                        def on_air():
                            self.speaking = True
                            self.last = words
                            self.last_key = key
                            if not repeat:
                                library.played()
                        pcm = audio.prepare(pcm,24000,cfg.get("radio_volume",80),False,cancel)
                        if pcm and not cancel.is_set():
                            audio.play_pcm(pcm,24000,1,cfg.get("radio_device",""),cancel,on_air)
                        continue
                    if repeat or words[0].startswith(("battle","pitwin","pitmiss")):
                        continue
                clip = self.last if repeat else library.choose(cfg, key, preview, defer=True)
                if clip is None and key == "practice.slump" and not repeat:
                    clip = library.choose(cfg, "reactions.bad_run", defer=True)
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
        self.briefed = False
        self.finish_at = self.checked_lap = self.comment = None
        self.next_comment = self.comment_lap = 0
        self.reviewed = False
        self.said = set()
        self.battles = set()
        self.trial = None
        self.next_battle = 0
        self.elapsed = -1
        self.started = self.ended = self.saw_pits = False
        self.counts = {}
        self.test_drive = False

    def update(self, frame, me):
        identity = intel.session_key(frame)
        elapsed = frame.get("elapsed")
        if identity != self.identity or (elapsed is not None and elapsed < self.elapsed - 2):
            self.__init__()
            self.identity = identity
        if elapsed is not None:
            self.elapsed = elapsed
        self.test_drive = frame.get("game") == "iracing" and frame.get("kind") == "TEST"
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
            first_spin = self.test_drive and incident == "damage.spin"
            if (self.counts[incident] - int(first_spin)) % 3 == 0:
                result.append(incident)
        for key in events:
            if key in INCIDENTS or key.startswith(("reactions.", "jokes.", "lap.", "rivals.", "race.")):
                continue
            if key in ("pit.entry", "pit.exit", "damage.mistakes"):
                continue
            result.append(key)
        return result


TOPICS = ("Стратегия", "Топливо", "Шины", "Соперник впереди", "Соперник сзади", "Погода")


class Contact:
    """One wheel button. A hold always starts after the prompt appears."""
    def __init__(self):
        self.mode = self.voice = ""
        self.index = self.deadline = self.tap = 0
        self.held = self.accepted = self.offered = None
        self.ready = False
        self.auto = self.proposal = self.declined = None
        self.trial = None
        self.trial_since = 0.
        self.plan = None

    def show(self, mode, now, duration, voice=""):
        self.mode, self.deadline = mode, now + duration
        if voice:
            self.refresh = 0
        self.tap, self.held, self.voice = 0, None, voice

    def stable_change(self, key, now):
        """Require two independent snapshots before a discretionary call."""
        if key != self.trial:
            self.trial, self.trial_since = key, now
            return False
        return key is not None and now-self.trial_since>=1.5

    def consider_auto(self, candidate, now, available, bound):
        if self.mode == "auto":
            if not candidate or self.signature(candidate) != self.signature(self.proposal):
                self.show("", now, 0)
            elif candidate.get("cover"):
                self.proposal = candidate
            return
        if not candidate or self.mode or self.tap or self.held is not None or not available:
            return
        for old in (self.auto, self.declined):
            if not old:
                continue
            if (self.signature(candidate) == self.signature(old) or
                    ((old.get("gain") or old.get("cover")) and candidate["target"]==old["target"]
                     and candidate["count"]==old["count"]
                     and candidate["reason"] in ("Топливо","Энергия","Шины"))):
                return
            if (candidate["target"] and old["target"] and candidate["count"] == old["count"]
                    and candidate["reason"] == old["reason"]
                    and 0 < candidate["target"]-old["target"] < 2):
                return
        if now < getattr(self, "auto_after", 0) and candidate["reason"] not in ("Прокол","Повреждение"):
            return
        self.auto_after = now+45
        self.proposal = candidate
        self.refresh = now+.5
        if bound:
            self.show("auto",now,9,"status")
        else:
            self.declined = candidate
            self.show("estimate",now,9,"status")

    @staticmethod
    def signature(plan):
        return plan["visits"], plan["target"], plan["count"], plan["reason"], plan.get("opponent")

    def auto_decision(self, now, accept):
        if accept:
            self.plan = self.auto = self.proposal
            self.refresh = 0
        else:
            self.declined = self.proposal
        self.show("auto_yes" if accept else "auto_no", now, 3,
                  "accept" if accept else "keep" if self.auto else "")

    def poll(self, now, down):
        if self.mode and now >= self.deadline:
            if self.mode == "auto":
                self.auto_decision(now, False)
            elif self.mode == "offer":
                self.show("keep", now, 3, "keep")
            else:
                self.show("", now, 0)
        if self.tap and now >= self.tap and self.held is None:
            self.show("brief", now, 4.5, "brief")
        if down:
            if self.ready:
                self.ready, self.held = False, now
            if self.held is not None:
                if self.mode == "auto" and now-self.held >= 1.2:
                    self.auto_decision(now, True)
                elif self.mode == "offer" and now-self.held >= 1.2:
                    self.accepted = self.offered
                    self.refresh = 0
                    self.show("accept", now, 3, "accept")
                elif self.mode == "menu" and now-self.held >= .65:
                    self.show("answer", now, 4.5, "status" if self.index == 0 else "brief")
            return
        self.ready = True
        if self.held is None:
            return
        self.held = None
        if self.mode == "menu":
            self.index = (self.index+1) % len(TOPICS)
            self.deadline = now+6
        elif self.mode == "auto":
            self.auto_decision(now, False)
        elif self.mode == "offer":
            self.show("keep", now, 3, "keep")
        elif self.tap:
            self.index = 0
            self.show("menu", now, 6)
        else:
            self.tap = now+.31

    @staticmethod
    def key(plan, me):
        i = int(me.get("pitstops") or 0)
        stops = plan.get("stops") or []
        if 0 <= i < len(stops):
            return plan.get("number", 1), i, stops[i][0]

    def apply(self, plan, me):
        if self.accepted and self.accepted[0] == self.key(plan, me):
            stops = list(plan["stops"])
            i = self.accepted[0][1]
            loss = getattr(self,"details",{}).get("loss")
            stops[i] = [self.accepted[1],loss or stops[i][1]]
            return dict(plan, stops=stops)
        return plan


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
        self.coach = coach.Practice()
        self.pits = PitCycle()
        self.pit_card = None
        self.training_card = None
        self.hello_until = 0
        self.slump_until = 0
        self.practice_record = None
        self.feedback_card = None
        self.coach_card = None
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
        self.contact = Contact()

    def control(self, action):
        if action == "mute":
            self.muted = not self.muted
            self.player.stop()
            self.pending.pop("repeat", None)
        elif not self.muted and self.player.last:
            if isinstance(self.player.last, tuple):
                self.last = getattr(self.player, "last_key", self.last)
            if self.last not in EVENTS:
                return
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
        if key=="practice.hello" and now<self.hello_until and self.coach.incoming is None:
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
        if key == "damage.spin" and self.calls.test_drive:
            self.cooldown[key] = now + 45
        if key.startswith("coach."):
            # The coach controls spacing by lap, corner and measured loss.
            self.cooldown[key] = now
            self.coach_card = self.coach.card if key!="coach.better" else None
            self.coach_returning = self.coach.returning
            if self.coach_card:
                title = "Этот поворот" if key=="coach.done" else "Следующий поворот"
                self.caption = (7-level,key,title+" · "+self.coach_card[1])
                self.until = now+4.5
        if key=="practice.hello" and not repeat and self.coach.trend.get("word"):
            from yassno_debrief import trend_rows
            self.caption = (7-level,key,"Цель тренировки")
            self.training_card = (self.caption,trend_rows(self.coach.trend))
            self.until = now+6
            if not (self.muted or cfg.get("radio_text")):
                self.player.play(cfg,key,words=(self.coach.trend["word"],))
            return
        report = self.pits.report
        if not repeat and key in ("pit.exit","pit.good","pit.bad") and report and self.elapsed<=report[0]:
            _,word,title,rows = report
            self.pits.report = None
            if not word and key!="pit.exit":
                title = EVENTS[key].title
            self.caption = (7-level,key,title)
            self.pit_card = (self.caption,rows)
            self.until = now+7
            if word and not (self.muted or cfg.get("radio_text")):
                self.player.play(cfg,key,words=(word,))
                return
        if not (self.muted or cfg.get("radio_text")):
            self.player.play(cfg, key, repeat=repeat)

    def pit_result(self, cfg, frame, me, now, events):
        result = self.pits.result
        if not result:
            return False
        if self.elapsed>result[0] or intel.in_lane(me) or me.get("local_yellow"):
            self.pits.result = None
            return False
        inputs = frame.get("inputs") or {}
        if (events or self.pending or self.caption or self.player.busy or self.contact.mode
                or self.contact.tap or self.contact.held is not None or now<self.gate
                or (me.get("speed") or 0)<25 or abs(inputs.get("steer") or 0)>.12
                or (inputs.get("brk") or 0)>.05 or not cfg.get("radio_cat_rivals",True)):
            return False
        self.pits.result = None
        _,word,title,rows = result
        self.last_event,self.gate,self.until = now,now+9,now+6
        self.current = "strategy.brief"
        self.caption = (3,self.current,title)
        self.pit_card = (self.caption,rows)
        if not (self.muted or cfg.get("radio_text")):
            self.player.play(cfg,self.current,words=(word,))
        return True

    def battle(self, cfg, frame, me, fuel, plan, now, events):
        state = self.calls
        pack = cfg.get("radio_pack")
        race = getattr(self, "race_intel", None)
        inputs = frame.get("inputs") or {}
        old = ("rivals.catching","rivals.closing")
        if (not race or race.session != intel.session_key(frame) or pack not in BATTLE_LINES
                or cfg.get("radio_mode",1)<1 or not cfg.get("radio_cat_rivals",True)
                or self.contact.mode or self.contact.tap or self.contact.held is not None
                or self.player.busy or self.caption or now < max(self.gate,state.next_battle)
                or (me.get("speed") or 0)<34 or inputs.get("steer") is None
                or abs(inputs["steer"])>.09 or (inputs.get("brk") or 0)>.05
                or self.pending or any(e not in old for e in events)):
            state.trial = None
            return False
        idea = battle_advice(frame,me,race.history,fuel or {},plan or {})
        if not idea:
            state.trial = None
            return False
        code, opponent, detail = idea
        token = code,opponent
        if token in state.battles or (code=="push" and not cfg.get("radio_cat_fuel",True)):
            return False
        # The old one-lap triggers describe the same fight. Never queue both.
        events[:] = [e for e in events if e not in old]
        if not state.trial or state.trial[:2]!=token or now-state.trial[3]>.6:
            state.trial = (*token,now,now)
            return False
        state.trial = (*token,state.trial[2],now)
        if now-state.trial[2]<1.25:
            return False
        state.battles.add(token)
        state.next_battle = now+max(60,160-cfg.get("radio_frequency",50))
        state.next_comment = max(state.next_comment,now+45)
        for key in old:
            self.cooldown[key] = state.next_battle
        self.last_event,self.gate,self.until = now,now+10,now+5
        self.current = "rivals.closing" if code=="defend" else "rivals.catching"
        self.caption = (3,self.current,BATTLE_LINES[pack][BATTLE_KEYS.index(code)])
        self.feedback_card = (self.caption,False,detail,me.get("place"))
        if not (self.muted or cfg.get("radio_text")):
            self.player.play(cfg,self.current,words=("battle"+code,))
        return True

    def race_feedback(self,cfg,frame,me,now,events):
        """One short radio call, only in a gap between higher priority events."""
        import yassno_debrief as db
        data = getattr(self,"recording",None)
        pack = cfg.get("radio_pack","pizdabol")
        if (not data or pack not in db.COMMENTS or cfg.get("radio_mode",1)<1
                or frame.get("kind")!="RACE" or frame.get("teammate_driving")):
            return False
        profile = getattr(self,"pilot",None) or {}
        state = self.calls
        finished = me.get("finish")==1
        if finished:
            if not cfg.get("radio_cat_race",True):
                return False
            if any(k in events for k in ("race.win","race.podium","race.finish")):
                if state.finish_at is None:
                    state.finish_at = now
            if state.finish_at is None:
                return False
            if now-state.finish_at>22:
                return False
            # Keep victory/podium and safety messages. Replace generic farewells.
            keep = lambda k:k in ("race.win","race.podium","repeat") or EVENTS[k].priority<=2
            events[:] = [k for k in events if keep(k)]
            self.pending = {k:v for k,v in self.pending.items() if keep(k)}
            if state.reviewed or now-state.finish_at<2.8:
                return False
        else:
            if (me.get("finish") or not self.detector.quiet or frame.get("game_phase")!=5
                    or (frame.get("rain") or 0)>.02 or (frame.get("wet") or 0)>.05
                    or me.get("lap_invalid") or me.get("local_yellow") or intel.in_lane(me)
                    or now<self.gate or now<state.next_comment or not profile):
                return False
        if events or self.pending or self.caption or self.player.busy or self.contact.mode or self.contact.held is not None or self.contact.tap:
            return False
        words = []
        if finished:
            if data.get("review_code"):
                return False
            state.reviewed = True
            place = data.get("finish_position") or me.get("place")
            if place and place>3:
                words = ["position",*spoken_count(place),"|"]
            code,detail = db.race_verdict(data,profile.get("previous_pace"))
            data.update(finish_pack=pack,review_code=code,review_detail=detail,_save_feedback=True)
            event = "race.finish"
        else:
            laps = data.get("laps") or []
            if not laps or laps[-1].get("lap")!=me.get("laps") or me["laps"]<state.comment_lap+3:
                return False
            if state.checked_lap!=me["laps"]:
                state.checked_lap = me["laps"]
                state.comment = db.live_comment(data,profile)
            if not state.comment:
                return False
            code,detail = state.comment
            category = "fuel" if code=="burn" else "lap"
            if code in state.said or not cfg.get("radio_cat_"+category,True):
                return False
            state.said.add(code)
            state.comment_lap = me["laps"]
            state.next_comment = now+max(90,240-1.5*cfg.get("radio_frequency",50))
            event = "strategy.brief"
        words.append("race"+code)
        self.current = event
        self.last_event = now
        self.gate = now+8
        self.until = now+(8 if finished else 5)
        self.caption = (3,event,db.COMMENTS[pack][code])
        self.feedback_card = (self.caption,finished,detail,me.get("place"))
        if not (self.muted or cfg.get("radio_text")):
            self.player.play(cfg,event,words=tuple(words))
        return True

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
        if not coach.coaching_session(frame) or intel.in_lane(me) or not cfg.get("radio_cat_coach", True):
            self.pending = {k:v for k,v in self.pending.items() if not k.startswith("coach.")}
            if self.last and isinstance(self.last, str) and self.last.startswith("coach."):
                self.last = None
        cue = self.calls.update(frame, me)
        if kind=="RACE" and (frame.get("game_phase") in (4,5,6,7,8,9) or (me.get("laps") or 0)>0):
            self.calls.briefed = True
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
        if self.player.last and not isinstance(self.player.last,tuple) and not self.player.busy and self.current and self.player.status == "":
            self.last = self.current
        if not self.player.busy and now >= self.until:
            self.caption = self.current = None
        fuel = fuel_calc.compute(frame, 0., cfg.get("fuel_avg", 5)) if cfg.get("radio_cat_fuel",True) else None
        source = self.plan
        if self.contact.plan is not None or self.contact.accepted:
            from types import SimpleNamespace
            source = SimpleNamespace(plan=self.contact.apply(self.contact.plan if self.contact.plan is not None else source.plan, me))
        previous_best = getattr(self.detector,"best",None)
        events = self.detector.detect(frame, me, cfg, now, fuel, source)
        if kind=="RACE" and cfg.get("radio_cat_pit",True) and cfg.get("radio_mode",1)>=1:
            compare = self.detector.pit_compare
            self.pits.update(frame,me,self.contact,compare.current_loss)
            if self.pits.report and "pit.exit" in events and cfg.get("radio_cat_rivals",True):
                loss = (intel.loss_seconds(cfg.get("st_pit_loss")) or compare.observed_loss
                        or intel.loss_seconds((source.plan or {}).get("fixed")))
                history = getattr(getattr(self,"race_intel",None),"history",{})
                self.pits.report[3].extend(intel.pit_field(frame,me,loss,history))
            if self.pit_result(cfg,frame,me,now,events):
                return
        elif self.pits.time is not None:
            self.pits = PitCycle()
        if kind=="RACE" and self.battle(cfg,frame,me,fuel,source.plan,now,events):
            return
        if kind=="RACE" and self.race_feedback(cfg,frame,me,now,events):
            return
        if kind in PRACTICE:
            if (coach.coaching_session(frame) and "lap.personal_best" in events and previous_best
                    and previous_best-me["best"]>=.15 and cfg.get("radio_cat_lap",True)):
                self.practice_record = (now+28,self.detector.captions["lap.personal_best"])
            events = self.calls.practice(events, cue)
            if "practice.slump" in events:
                events.remove("practice.slump")
                self.slump_until = now+10
            if coach.coaching_session(frame) and cfg.get("radio_cat_coach", True):
                self.coach.load_memory(getattr(self,"stats_dir",None),frame,me)
                if "practice.hello" in events and self.coach.loading:
                    self.hello_until = now+.9
                self.coach.resolve_turn = getattr(self,"resolve_turn",None)
                self.coach.reference = (getattr(self,"practice_reference",None) if frame.get("game")=="iracing"
                                        and not frame.get("wet") and not frame.get("rain") else None)
                free = (not self.contact.mode and not events and not self.pending and not self.player.busy and not self.calls.ended
                        and not intel.in_lane(me) and now >= max(self.gate, self.until)
                        and cfg.get("radio_mode", 1) >= 1 and not self.muted)
                tip = self.coach.tick(frame, dict(me, in_pits=True) if intel.in_lane(me) else me, now, free)
                if tip:
                    events.append(tip)
                    self.practice_record = None
                    self.slump_until = 0
                elif self.detector.bad_lap or self.calls.ended:
                    self.practice_record = None
                    self.slump_until = 0
                elif self.practice_record and free and self.detector.quiet and self.coach.room_for_reaction(frame,me):
                    expiry,caption = self.practice_record
                    self.practice_record = None
                    if now<expiry:
                        self.detector.captions["lap.personal_best"] = caption
                        self.coach.praise = None
                        events.append("lap.personal_best")
                elif (free and now < self.slump_until and self.detector.quiet
                      and self.coach.room_for_reaction(frame,me)):
                    self.slump_until = 0
                    events.append("practice.slump")
            else:
                self.coach = coach.Practice()
                self.practice_record = None
                self.slump_until = 0
            if intel.in_lane(me) or self.calls.ended:
                allowed = {"practice.hello", "pit.speed"}
                self.pending = {k:v for k,v in self.pending.items() if k in allowed}
                events = [key for key in events if key in allowed]
        self.enqueue(events, cfg, now)
        self.dispatch(cfg, now)

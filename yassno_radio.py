"""Team Radio. Simulation time drives detection, monotonic time drives playback."""
import queue
import math
import threading
import time

from yassno_settings import valid_button
import yassno_intel as intel
import yassno_coach as coach
import yassno_radio_audio as audio
from yassno_radio_events import CATEGORIES, EVENTS, MODES, Detector, PitCycle, STORY_EVENTS, POSITION_EVENTS
from yassno_radio_packs import Library, voices_dir

DRIVER_NAMES = ("Вован", "Леха", "Пахан", "Миха", "Игорёк")
ADDRESS_EVENTS = {
    "practice.hello", "practice.slump", "qual.start", "qual.end",
    "race.half", "race.win", "race.podium", "race.finish",
    "lap.personal_best", "lap.session_best",
}


def driver_name(cfg):
    name = cfg.get("radio_driver_name")
    return name if name in DRIVER_NAMES and cfg.get("radio_pack") in ("katya", "pro", "pizdabol") else ""


DEFAULTS = {
    "radio_enabled": False, "radio_pack": "pizdabol", "radio_mode": 1,
    "radio_driver_name": "", "radio_volume": 80, "radio_device": "", "radio_fx": False, "radio_strength": 65,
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


WEATHER_LINES = {"pro":["Трасса мокрая. Проверь дождевые шины.","Трасса подсохла. Проверь слики."],"katya":["Уже мокро. Подумай о дождевых.","Подсыхает. Может, пора на слики?"],"pizdabol":["Как насчёт дождевых?","Подсохло! Ну что, на слики?"]}
DUEL_LINES = {"pro":["Он часто атакует.","Ты его уже обгонял."],"katya":["Он любит атаковать. Прикрой внутреннюю.","Ты его уже проходил. Давай ещё раз!"],"pizdabol":["Этот любит нырять. Калитку прикрой!","Ты его уже делал. Давай, дожимай!"]}
STORY_LINES = {"pro":["Боремся за победу. Держи ритм.","Потеряли лидерство. Без паники.","Позицию вернули. Отлично.","Минус позиция."],"katya":["Победа совсем рядом. Давай!","Ушли на второе. Спокойно, я с тобой.","Вот так! Вернули позицию.","Ничего, выдохни. Едем дальше."],"pizdabol":["За победу бьёмся! Давай, родной!","Эх, отдали первое! Не кипятись.","Вот так, чёрт возьми!","Ну ёлки-палки! Соберись давай!"]}
SHORT_CALLS = {"pro":["Готовь атаку.","Защищай позицию.","Выжди момент.","Береги шины."],"katya":["Можешь атаковать.","Прикрой внутри.","Чуть подожди.","Побереги шины."],"pizdabol":["Давай, дожимай!","Калитку прикрой!","Не лезь пока!","Не жги резину!"]}
SHORT_KEYS = ("quickattack","quickdefend","quickwait","quicksave")
SHORT_INDEX = {"attack":0,"defend":1,"packwait":2,"evenpace":3,"save":3,"conserve":3}
TRAFFIC_LINES = {"pro":["Впереди плотная группа. Выжди момент.","Темп почти одинаковый. Береги шины."],"katya":["Впереди тесно. Давай чуть подождём.","Вы едете в одном темпе. Побереги шины."],"pizdabol":["Там впереди толкучка. Дай им разобраться!","Да вы одинаково едете! Не жги резину."]}
BATTLE_LINES = {
    "pro": ["Ты быстрее. Готовь атаку на выходе.", "Машина сзади близко. Защищай позицию.", "До остановки побереги шины.", "Если заедем сейчас, можем выйти впереди.", "На выезде трафик. Можем проехать ещё круг.", "Бензина хватит. Можно прибавить."],
    "katya": ["Ты быстрее. Подбирайся к нему на выходе.","Сзади догоняют. Прикрой внутреннюю.","Не спеши. Побереги шины за ним.","Если заедем сейчас, можем выйти впереди.","После пита попадём в трафик. Есть запас на круг.","До финиша топлива хватает. Можешь атаковать."],
    "pizdabol": ["Достаёшь его. Подожми на выходе!","Он уже на хвосте.","Не жги резину. Он никуда не денется.","Нырнём в боксы сейчас, можем его обойти.","На выезде толпа. Можем ещё круг проехать.","Бензина хватит. Давай, жми!"],
}
BATTLE_KEYS = ("attack", "defend", "save", "cut", "traffic", "push")
CONSERVE = {"pro":"Он заметно быстрее.", "katya":"Давай побережём шины.",
            "pizdabol":"Не трать на него резину."}


def overcut_call(proposal,stop,frame,me):
    previous = proposal.get("previous")
    return bool(frame.get("kind")=="RACE" and not intel.caution(frame)
                and not frame.get("safety_flag") and not intel.in_lane(me)
                and not me.get("local_yellow") and not me.get("off_track")
                and (frame.get("rain") or 0)<=.02 and (frame.get("wet") or 0)<=.05
                and previous and stop and previous==(me.get("laps") or 0)+1 and stop>previous
                and proposal.get("gain",0)>=1.5 and (proposal.get("cut") or "").startswith("Оверкат"))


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
    blocked = False
    # In a mixed field, overall place +/- 1 can belong to another class.
    neighbours = {}
    for car in frame.get("cars", ()):
        pos = car.get("place")
        if not pos or pos==place or car.get("cls")!=me.get("cls"):
            continue
        side = pos<place
        if side not in neighbours or abs(pos-place)<abs(neighbours[side]["place"]-place):
            neighbours[side] = car
    for car in neighbours.values():
        pos = car["place"]
        other = pace(car)
        if not other:
            continue
        gap = intel.interval(me, car, frame.get("track_len"), own[0])
        if gap is not None and abs(gap)<.3:
            blocked = True
            continue
        if not gap or (gap>0)!=(pos<place) or not (.3 if gap>0 else .55) <= abs(gap) <= 5:
            continue
        delta = other[0]-own[0]
        catch = intel.catch_laps(gap, delta)
        noise = own[2]+other[2]
        threshold = max(.25,noise)
        if gap>0:
            age = intel.age_edge(history[me["key"]],history[car["key"]])
            # Only adjust borderline calls when a full change was actually observed.
            if age is not None and abs(age)>=4 and min(own[1],other[1])>=4:
                threshold = max(noise,.20 if age>0 else .4)
            if gap<=3 and intel.traffic_ahead(frame,me,car,own[0]):
                blocked = True
                if gap<=1.65:
                    ahead = ("packwait",car["key"],f'Трафик впереди · до P{pos} {gap:.1f} с')
                continue
            if (gap<=1.35 and min(own[1],other[1])>=4 and noise<=.35
                    and abs(delta)<min(.25,threshold) and horizon>2):
                ahead = ("evenpace",car["key"],f'P{pos} · разница {abs(delta):.2f} с/кр.')
                continue
            if gap<=1.65 and (delta<threshold or not catch or catch>horizon):
                blocked = True
        if not catch or abs(delta)<threshold or catch>min(4,horizon):
            continue
        label = "Догоним" if gap>0 else "Догонит"
        detail = f"{label} P{pos} ≈ за {math.ceil(catch)} кр. · {abs(delta):.1f} с/кр."
        if -2<=gap<=-.55:
            # Do not concede late in the race, near a pit window or on noisy pace.
            if (total and horizon>5 and own[1]>=4 and other[1]>=4
                    and delta<=-max(1.5,.018*own[0],3*(own[2]+other[2]))
                    and me.get("cls") and not history[car["key"]].pit_window(total)
                    and car.get("pitstops",0)==me.get("pitstops",0)):
                return "conserve",car["key"],detail
            return "defend",car["key"],detail
        if gap>0:
            ahead = ("attack",car["key"],detail)
            if gap<1.6 and target and 2<=target-lap<=3 and catch+1>=target-at:
                ahead = ("save",car["key"],f"P{pos} · {gap:.1f} с · пит на {target}-м")
    if ahead and ahead[0] in ("packwait","evenpace","save"):
        return ahead
    if blocked:
        return None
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
    if target and data.get("limit_stop"):
        target = min(target,data["limit_stop"])
    if q.mode in ("auto","estimate","offer"):
        proposal = getattr(q,"details",{}) if q.mode=="offer" else q.proposal
        stop = q.offered[1] if q.mode=="offer" else proposal.get("target")
        tactical = pit_call(proposal,stop,me,data)
        if (tactical and not intel.caution(frame) and not frame.get("safety_flag")
                and not me.get("local_yellow") and not me.get("off_track") and not intel.in_lane(me)):
            return (tactical,)
        if proposal.get("revision") and stop and not proposal.get("gain"):
            if proposal.get("reason")=="Топливо" and data.get("avg") and data.get("fuel"):
                available = int(data["fuel"]/data["avg"])
                if 1<=available<100:
                    number("fuel",available,LAPS)
            elif proposal.get("reason")=="Шины":
                estimate = data.get("ir_tread") if frame.get("game")=="iracing" else None
                if estimate and estimate.get("pct"):
                    number("wearEstimate",min(estimate["pct"]),PERCENT)
                elif frame.get("game")!="iracing":
                    wear = me.get("tyre_wear") or []
                    if len(wear)==4 and all(isinstance(x,(int,float)) and 0<=x<=1 for x in wear):
                        number("wear",min(wear)*100,PERCENT)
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
            if frame.get("weather_valid") is not False and rain is not None and 0<=rain<=1:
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
    model = profile.get("calibration",{})
    if model.get("loss"):
        rows.append(("История питов",f"≈ {model['loss']:.1f} с  ·  {model['loss_n']} зам."))
    if model:
        words = ["calibrated","|"]+words
    fuel,burn = me.get("fuel"),profile.get("burn")
    if burn:
        burn *= 1+model.get("fuel",0.)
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


journal = None  # Attached by the overlay only, never by launcher previews.


def skipped(key, reason):
    if journal:
        journal.rare("Пропуск " + str(key), reason)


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
            skipped(key,"канал занят")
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
            job = self.jobs.get()
            if job is None:
                return
            cfg, key, preview, repeat, cancel, words = job
            try:
                pack = cfg.get("radio_pack")
                if key in ("endurance.300","endurance.60") and pack in ("pro","katya","pizdabol"):
                    from pathlib import Path
                    import base64, json, tempfile
                    clips=json.loads(Path(__file__).with_name("endurance_audio.txt").read_bytes())
                    name=pack+"-"+key.split(".")[1]+".mp3"
                    with tempfile.TemporaryDirectory(prefix="yassno-radio-") as tmp:
                        path=Path(tmp)/name
                        path.write_bytes(base64.b64decode(clips[name],validate=True))
                        audio.listen(path,cfg,cancel,False)
                    continue
                if repeat and isinstance(self.last,tuple):
                    words = self.last
                if words and pack in BATTLE_LINES:
                    try:
                        folder = voices_dir()/pack/"numbers415"
                        if words[:2]==("calibrated","|") and not (folder/"calibrated.mp3").is_file():
                            words = words[2:]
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
                            if journal:
                                journal.emit("В эфире",pack,key)
                            self.last = words
                            self.last_key = key
                            if not repeat and not cfg.get("_replay"):
                                library.played()
                        pcm = audio.with_address(pcm, cfg, 24000, 1)
                        pcm = audio.prepare(pcm,24000,cfg.get("radio_volume",80),False,cancel)
                        if pcm and not cancel.is_set():
                            audio.play_pcm(pcm,24000,1,cfg.get("radio_device",""),cancel,on_air)
                        continue
                    if repeat or words[0].startswith(("battle","pitwin","pitmiss")):
                        skipped(key,"не удалось собрать фразу")
                        continue
                clip = self.last if repeat else library.choose(cfg, key, preview, defer=True)
                if preview and cfg.get("_address") and not clip:
                    pcm = audio.with_address(b"", cfg, 24000, 1)
                    if pcm:
                        pcm = audio.prepare(pcm,24000,cfg.get("radio_volume",80),False,cancel)
                        audio.play_pcm(pcm,24000,1,cfg.get("radio_device",""),cancel)
                        continue
                if clip is None and key == "practice.slump" and not repeat:
                    clip = library.choose(cfg, "reactions.bad_run", defer=True)
                if clip is None and key == "lap.session_best" and not repeat:
                    clip = library.choose(cfg, "lap.personal_best", defer=True)
                if clip is None or (clip.explicit and not cfg.get("radio_explicit")):
                    skipped(key,"нет доступной записи или запрещена лексика")
                    self.status = "Нет доступной записи. Проверь файлы и разрешение лексики."
                    continue
                def started():
                    if not cancel.is_set():
                        self.speaking = True
                        if journal:
                            journal.emit("В эфире",pack,key)
                        self.last = clip
                        if not preview and not repeat and not cfg.get("_replay"):
                            library.played()
                audio.listen(clip.path, cfg, cancel, clip.processed, started)
            except Exception as exc:
                self.status = str(exc)
                if journal:
                    journal.error("звука " + str(key),exc)
            finally:
                if journal and cancel.is_set():
                    journal.emit("Прервано",key)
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
            else:
                self.proposal = candidate
            return
        if not candidate or self.mode or self.tap or self.held is not None or not available:
            return
        for old in (self.auto, self.declined):
            if not old:
                continue
            if (candidate.get("switch") and candidate["switch"]==old.get("switch")
                    and candidate["visits"]==old["visits"]):
                return
            if (self.signature(candidate) == self.signature(old) or
                    ((old.get("gain") or old.get("cover")) and candidate["target"]==old["target"]
                     and candidate["count"]==old["count"]
                     and candidate["reason"] in ("Топливо","Энергия","Шины"))):
                return
            if (candidate["target"] and old["target"] and candidate["count"] == old["count"]
                    and candidate["reason"] == old["reason"]
                    and 0 < candidate["target"]-old["target"] < 2):
                return
        earlier = (self.auto and self.auto["visits"]==candidate["visits"] and candidate["target"]
                   and candidate["target"] < (self.auto["target"] or self.auto["laps"])
                   and candidate["reason"] in ("Топливо","Энергия","Шины"))
        if not earlier and not candidate.get("switch") and now < getattr(self, "auto_after", 0) and candidate["reason"] not in ("Прокол","Повреждение"):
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
            elif self.mode == "offer" and not getattr(self,"inform_only",False):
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
                elif self.mode == "offer" and not getattr(self,"inform_only",False) and now-self.held >= 1.2:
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


class TeamDecision:
    """Shared constraints for automatic speech, coaching and strategy cards."""
    def __init__(self):
        self.until = 0.
        self.busy = self.box = self.save = self.tyres = self.switch = False
        self.weather_managed = False
        self.focus = None
        self.covered = False

    def update(self, frame, me, plan, fuel, report, weather, events, conditions, now):
        active = set(conditions).union(events)
        if any(k in EVENTS and EVENTS[k].priority==1 for k in events):
            self.until = now+5
        self.busy = (now<self.until or intel.caution(frame) or bool(frame.get("safety_flag"))
                     or bool(me.get("local_yellow") or me.get("off_track"))
                     or bool(active & {"tyres.puncture","tyres.critical","fuel.critical","flags.red","flags.yellow","flags.safety"}))
        stop = Contact.key(plan or {},me)
        lap = me.get("laps") or 0
        target = stop[2] if stop else None
        self.box = bool(intel.in_lane(me) or target==lap+1 or active & {"pit.box","strategy.pit_lap"})
        self.switch = bool(weather.get("switch"))
        self.weather_managed = frame.get("weather_valid") is True and intel.tyre_kind(me)=="dry"
        self.tyres = bool(self.switch or (report or {}).get("cue") in ("change","fade")
                          or active & {"tyres.worn","tyres.critical","tyres.puncture","tyres.hot"})
        self.covered = False
        remaining = (fuel or {}).get("laps_fuel")
        if (target and target>lap and remaining is not None and (fuel or {}).get("n",0)>=2
                and (plan or {}).get("refuel",True) and not plan.get("save_target")):
            at = intel.progress(me,frame.get("track_len")) if "laps" in me else None
            self.covered = remaining >= target-(at if at is not None else lap)+.5
        self.save = bool((plan or {}).get("save_target") or
                         (not self.covered and active & {"fuel.short","fuel.save","fuel.critical"}))

        self.focus = None
        if "tyres.puncture" in active:
            self.focus = "Прокол"
        elif "fuel.critical" in active:
            self.focus = "Топлива меньше круга"
        elif "tyres.critical" in active:
            self.focus = "Критический износ"
        elif self.busy:
            self.focus = "Осторожно на трассе"
        elif self.switch:
            self.focus = weather.get("note")
        elif self.box and not intel.in_lane(me):
            self.focus = "Пит на этом круге"
        elif self.save:
            self.focus = (f'Цель ≤ {plan["save_target"]:.2f} л/кр.' if (plan or {}).get("save_target")
                          else "Контролируй расход")
        elif self.tyres:
            self.focus = "Береги шины"

    def allow(self,key):
        if key=="repeat" or key not in EVENTS or EVENTS[key].priority<=1:
            return True
        if key in POSITION_EVENTS:
            return not (self.busy or self.box or self.switch or (key=="race.winbattle" and (self.save or self.tyres)))
        if key in ("fuel.short","fuel.save") and self.covered:
            return False
        if key=="fuel.enough" and self.save:
            return False
        if key=="tyres.keep" and (self.tyres or self.box):
            return False
        if key=="weather.compound" and self.weather_managed:
            return False
        if self.switch and key in ("tyres.change","tyres.fade","weather.compound","weather.drying"):
            return False
        if key.startswith(("coach.","jokes.","reactions.")) or key=="practice.slump":
            return not (self.busy or self.box or self.switch or self.save or self.tyres)
        if key.startswith("rivals."):
            return not (self.busy or self.box or self.switch or
                        (key in ("rivals.catching","rivals.quickattack","rivals.rematch") and (self.save or self.tyres)))
        if key in ("lap.personal_best","lap.session_best","lap.sector","race.half","race.first_lap"):
            return not (self.busy or self.box or self.switch)
        return True

    def strategy(self,offer):
        if not offer:
            return False
        if offer.get("resource") or offer.get("reason") in ("Прокол","Повреждение","Нейтрализация"):
            return True
        if offer.get("reason") in ("Топливо","Энергия","Шины") and offer.get("target") and not offer.get("gain"):
            return True
        if self.busy:
            return False
        if self.switch and not offer.get("switch"):
            return False
        return not ((self.save or self.tyres) and (offer.get("cut") or offer.get("cover")))


def personal_plan(profile,frame,me,plan,cfg):
    """One historical focus and a first-stint budget. Never accept a pit proposal."""
    rows = []
    word = None
    if not profile:
        return rows,word
    if (frame.get("rain") or 0)>.02 or (frame.get("wet") or 0)>.05:
        return [("Условия","Уточним темп по ходу гонки")],word
    turn = profile.get("turn")
    spread = profile.get("spread")
    sectors = profile.get("sectors")
    if turn and turn[1]>=2 and cfg.get("radio_cat_coach",True):
        (distance,cue),count = turn
        if cue in coach.ACTIONS:
            rows.append((f"≈ {distance} м",coach.ACTIONS[cue]))
            word = "traingas" if cue=="gas" else "trainline" if cue in ("wide","apex","carry") else "trainbrake"
    if not rows and cfg.get("radio_cat_tyres",True) and profile.get("longest",0)>=6 and profile.get("fade",0)>=.6:
        rows.append(("Береги шины",f'Потеря к концу ≈ {profile["fade"]:.1f} с/кр.'))
    if not rows and cfg.get("radio_cat_coach",True) and sectors and max(sectors)-min(sectors)>=.2:
        rows.append(("Где отыграть",f'S{sectors.index(max(sectors))+1} · ≈ {max(sectors):.1f} с'))
    if not rows and spread and profile.get("pace") and spread>.01*profile["pace"]:
        rows.append(("Первый отрезок","Держи ровный темп"))
    burn = (profile.get("burn") or 0)*(1+profile.get("calibration",{}).get("fuel",0))
    fuel = me.get("fuel")
    total = frame.get("max_laps") or 0
    stops = (plan or {}).get("stops") or []
    target = stops[0][0] if stops and stops[0] else total if 0<total<100000 else None
    if target and target>1 and burn>0 and fuel and fuel>0 and cfg.get("radio_cat_fuel",True):
        safe = max(0,fuel-max(.5*burn,(plan or {}).get("reserve") or 0))
        if safe>=target*burn:
            rows.insert(0,("Запас до пита" if stops else "Запас на финише",f"≈ {safe-target*burn:.1f} л сверх резерва"))
        elif safe/target>=burn*.95:
            rows.insert(0,("Цель до пита" if stops else "Чтобы доехать",f"≤ {math.floor(safe/target*100)/100:.2f} л/кр."))
        elif safe>=burn:
            rows.insert(0,("По расходу",f"Пит не позже {int(safe/burn)}-го кр."))
        else:
            rows.insert(0,("Топливо","Проверь запас на старте"))
    return rows,word


def team_briefing(profile,frame,me,plan,estimate,cfg):
    extra,word = personal_plan(profile,frame,me,plan,cfg)
    if extra and extra[0][0]=="Условия":
        return extra,()
    # Do not announce a planned fuel stop that conflicts with the personal budget.
    warning = extra and extra[0][0] in ("По расходу","Топливо")
    base = dict(profile)
    if warning or not cfg.get("radio_cat_fuel",True):
        base.pop("burn",None)
    rows,words = briefing(base,me,{} if warning else plan,estimate)
    if word:
        if words[:2]==("calibrated","|"):
            words = words[2:]
        words = (word,"|",*words) if words else (word,)
    return extra+rows,words


class RadioTiming:
    """Track workload independently of event detection so warnings never wait."""
    immediate = frozenset(("weather.rain_start","weather.rain_heavy","flags.blue","flags.green",
                           "flags.fcy","fuel.low","tyres.worn","race.finish","race.retired",
                           "race.win","race.podium","reactions.bye","race.last_lap"))
    # Groups are claims, not categories. A change of direction is new information.
    topics = {"lap.personal_best":"record","lap.session_best":"record","lap.sector":"record",
              "rivals.catching":"ahead","rivals.rematch":"ahead","rivals.packwait":"ahead",
              "rivals.evenpace":"ahead","rivals.closing":"behind","rivals.pressure":"behind",
              "rivals.conserve":"behind","tyres.hot":"hot","tyres.front_hot":"hot","tyres.rear_hot":"hot",
              "weather.rain_start":"rain","weather.rain_heavy":"rain","weather.rain_end":"drying",
              "weather.drying":"drying","weather.drytyres":"drying","weather.wettyres":"wet",
              "reactions.random":"fun","jokes.straight":"fun"}

    def __init__(self):
        self.corner_until = self.fight_until = 0.
        self.fight = self.corner = False
        self.lap = self.position = None
        self.near = {}
        self.recent = {}
        self.context = {}

    def update(self,frame,me,now):
        inputs = frame.get("inputs") or {}
        speed = me.get("speed") or 0
        self.lap = me.get("laps")
        self.near = {}
        if intel.in_lane(me) or me.get("finish") or speed<8:
            self.corner_until = self.fight_until = 0.
        else:
            if abs(inputs.get("steer") or 0)>.12 or (inputs.get("brk") or 0)>.09:
                self.corner_until = now+.65
            length = frame.get("track_len")
            d = me.get("lap_dist")
            pos = me.get("place")
            for c in frame.get("cars",()):
                if (c is me or c.get("player") or intel.in_lane(c) or c.get("finish")
                        or c.get("missing_position") or c.get("off_track")):
                    continue
                place = c.get("place")
                if pos and place and abs(pos-place)==1:
                    self.near["ahead" if place<pos else "behind"] = c.get("key")
                if speed<20 or me.get("missing_position"):
                    continue
                other = c.get("lap_dist")
                if length and length>0 and d is not None and other is not None and 0<=d<=length and 0<=other<=length:
                    distance = abs(d-other)
                    close = min(distance,length-distance)<=max(14.,speed*.95)
                elif pos and place and abs(pos-place)==1 and me.get("laps")==c.get("laps"):
                    gap = intel.interval(me,c,None,None)
                    close = gap is not None and abs(gap)<=.95
                else:
                    close = False
                if close:
                    self.fight_until = now+1.25
        self.corner = now<self.corner_until
        self.fight = now<self.fight_until

    @property
    def free(self):
        return not (self.corner or self.fight)

    def deferred(self,key):
        if (key=="repeat" or key in self.immediate or key in SHORT_EVENTS
                or EVENTS[key].priority<=2 or key.startswith("coach.")):
            return False
        if key in POSITION_EVENTS:
            return not self.free
        if key.startswith("rivals.") or key in ("fuel.short","fuel.save","weather.wettyres","weather.drytyres"):
            return self.corner
        return not self.free

    def subject(self,key):
        topic = self.topics.get(key)
        if key in POSITION_EVENTS:
            return self.position
        if topic=="record" or key in ("race.five_left","race.first_lap","race.half"):
            return self.lap
        return self.near.get(topic)

    def duplicate(self,key,now):
        topic = self.topics.get(key)
        prev = self.recent.get(topic)
        if not prev or prev[0]<=now or prev[1]!=self.subject(key):
            return False
        if topic=="record" and prev[2]=="lap.sector" and key!="lap.sector":
            return False
        if topic in ("rain","drying") and key in ("weather.rain_heavy","weather.drytyres"):
            return False
        return True

    def remember(self,key,now):
        topic = self.topics.get(key)
        if topic:
            if topic in ("wet","rain"):
                self.recent.pop("drying",None)
            elif topic=="drying":
                self.recent.pop("rain",None)
            self.recent[topic] = (now+(90 if topic=="fun" else 25),self.subject(key),key)


def replay_sample(frame, me, aliases):
    """Keep only signals used by the engineer. Never copy a driver profile."""
    def fields(src, names):
        return {k: src[k] for k in names.split() if isinstance(src.get(k), (int,float,bool,str))}
    sample = fields(frame, "elapsed game_phase session_type max_laps end_et in_realtime rain wet yellow safety_flag red_flag air track_temp track_len")
    sample["inputs"] = fields(frame.get("inputs") or {}, "thr brk steer gear limiter abs oil water")
    car = fields(me, "laps last best speed lap_dist in_pits garage pit_state pitstops finish place cls penalties fuel fuel_cap ve lap_invalid off_track local_yellow gap_leader laps_leader front rear sector")
    car.update(player=True, key=0, driver="Pilot", has_tel=True)
    car["wheels"] = [fields(w, "temp press wear wear_known brake puncture locked wheelspin live_surface")
                     for w in (me.get("wheels") or [])[:4] if isinstance(w,dict)]
    sample["aero"] = fields(frame.get("aero") or {}, "damage puncture wheel_damage")
    sample["cars"] = [car]
    for c in frame.get("cars", ()):
        if c.get("player") or not c.get("place") or abs(c["place"]-(me.get("place") or 0))>2:
            continue
        other = fields(c, "place cls laps last best speed lap_dist in_pits garage finish gap_leader laps_leader pitstops")
        alias = aliases.setdefault(str(c.get("key")),len(aliases)+1)
        other.update(player=False, key=alias, driver="R"+str(alias))
        sample["cars"].append(other)
        if len(sample["cars"])>=5:
            break
    return sample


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
        self.weather = intel.WeatherWindow()
        self.team = TeamDecision()
        self.timing = RadioTiming()
        self.pit_card = None
        self.training_card = None
        self.next_address = 0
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
            if key in STORY_EVENTS and not cfg.get("radio_text"):
                pack = cfg.get("radio_pack")
                if pack not in STORY_LINES or not (voices_dir()/pack/"emotions463"/(key.split(".")[1]+".mp3")).is_file():
                    key = {"rivals.retake":"rivals.pass","rivals.setback":"rivals.lost","rivals.leadlost":"rivals.lost"}.get(key)
                    if not key:
                        continue
                    event = EVENTS[key]
            if not event or not event.supported or not self.team.allow(key):
                skipped(key,"приоритет команды" if event and event.supported else "нет поддержки")
                continue
            group = "reactions" if key.startswith(("practice.", "qual.")) else key.split(".")[0]
            reason = ("категория выключена" if not cfg.get("radio_cat_" + group, True) else
                      "разговорчивость" if cfg.get("radio_mode", 1) < event.mode else
                      "интервал" if now < self.cooldown.get(key, 0) else
                      "повтор" if self.timing.duplicate(key,now) else None)
            if reason:
                skipped(key, reason)
                continue
            if key not in self.pending:
                self.timing.context[key] = (self.timing.subject(key),self.detector.captions.get(key))
                ttl = 14 if key.startswith("lap.") or key in ("race.half","race.five_left") else 6 if event.priority>=4 else 10
                self.pending[key] = now+ttl
        queued = tuple(self.pending) if journal else ()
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
        if "lap.session_best" in self.pending or "lap.personal_best" in self.pending:
            self.pending.pop("lap.sector",None)
        if "weather.rain_start" in self.pending or "weather.rain_heavy" in self.pending:
            self.pending.pop("weather.rain_end",None)
            self.pending.pop("weather.drying",None)
        if "weather.wettyres" in self.pending:
            self.pending.pop("weather.compound",None)
        if "pit.box" in self.pending:
            self.pending.pop("strategy.pit_lap", None)

        for key in queued:
            if key not in self.pending:
                skipped(key,"объединена с другой репликой")

    def dispatch(self, cfg, now):
        def priority(key):
            return EVENTS[key].priority if key != "repeat" else 2
        for key, expiry in list(self.pending.items()):
            context = self.timing.context.get(key)
            reason = ("истёк срок" if now>=expiry else
                      "приоритет команды" if not self.team.allow(key) else
                      "повтор" if self.timing.duplicate(key,now) else
                      "смена цели" if context and context[0]!=self.timing.subject(key) else
                      "плотная борьба" if (priority(key)==6 or key=="reactions.random") and not self.detector.quiet else
                      "событие закончилось" if key in self.detector.edges and key not in self.detector.conditions else None)
            if reason:
                skipped(key, reason)
                del self.pending[key]
        ready = [key for key in self.pending if not self.timing.deferred(key)]
        if not ready:
            return
        key = min(ready, key=lambda k: (priority(k), k not in SHORT_EVENTS))
        level = priority(key)
        urgent = level == 1 and (not self.current or priority(self.current) > 1)
        if self.player.busy:
            if urgent:
                self.player.stop()
            return
        if (level > 2 and now < self.gate and key not in SHORT_EVENTS) or (level == 2 and now < self.last_event + 1.3):
            if journal:
                journal.rare("Отложено " + key,"пауза между фразами")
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
        if journal:
            journal.emit("Реплика",key,"приглушена" if self.muted else "текст" if cfg.get("radio_text") else "запрошен звук")
        if not repeat:
            self.timing.remember(key,now)
            self.detector.story.spoken(key,cfg.get("radio_pack"),now)
        saved = self.timing.context.pop(key,(None,None))[1]
        if key in STORY_EVENTS and cfg.get("radio_pack") in STORY_LINES:
            saved = STORY_LINES[cfg["radio_pack"]][STORY_EVENTS.index(key)]
        name = driver_name(cfg) if not repeat and key in ADDRESS_EVENTS and now >= self.next_address else ""
        if name:
            cfg = dict(cfg, _address=name)
            self.next_address = now + 180
        prefix = name + ", " if name else ""
        self.caption = (7-level,key,prefix + (self.detector.captions.get(key) or saved or EVENTS[key].title))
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
            self.coach_card = self.coach.card
            self.coach_returning = self.coach.returning
            if self.coach_card:
                title = "Этот поворот" if key in ("coach.done","coach.better","coach.triple") else "Следующий поворот"
                self.caption = (7-level,key,title+" · "+self.coach_card[1])
                self.until = now+4.5
        if key=="practice.hello" and not repeat and cfg.get("radio_cat_coach",True) and self.coach.brief():
            self.caption = (7-level,key,prefix + "План тренировки")
            self.training_card = (self.caption,self.coach.brief())
            self.until = now+6
            word = None if self.coach.race_goal else self.coach.trend.get("word")
            if word and not (self.muted or cfg.get("radio_text")):
                self.player.play(cfg,key,words=(word,))
                return
        elif key=="practice.hello" and not repeat and self.coach.trend.get("word"):
            from yassno_debrief import trend_rows
            self.caption = (7-level,key,prefix + "Цель тренировки")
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
                or any(not self.timing.deferred(k) for k in self.pending)
                or any(e not in old for e in events)):
            state.trial = None
            return False
        idea = battle_advice(frame,me,race.history,fuel or {},plan or {})
        if not idea:
            state.trial = None
            return False
        code, opponent, detail = idea
        waiting = code in ("packwait","evenpace")
        if waiting and not cfg.get("radio_text") and not (voices_dir()/pack/"traffic461"/(code+".mp3")).is_file():
            state.trial = None
            return False
        if code in ("push","attack") and not self.team.allow("rivals.catching"):
            state.trial = None
            return False
        token = code,opponent
        topic = "rivals.closing" if code in ("defend","conserve") else "rivals.catching"
        if opponent is not None and self.timing.duplicate(topic,now):
            state.trial = None
            return False
        if token in state.battles or (code=="push" and not cfg.get("radio_cat_fuel",True)):
            return False
        # The old one-lap triggers describe the same fight. Never queue both.
        events[:] = [e for e in events if e not in old]
        if not state.trial or state.trial[:2]!=token or now-state.trial[3]>.6:
            state.trial = (*token,now,now)
            return False
        state.trial = (*token,state.trial[2],now)
        if now-state.trial[2]<(2.5 if waiting else 1.25):
            return False
        state.battles.add(token)
        state.next_battle = now+max(60,160-cfg.get("radio_frequency",50))
        state.next_comment = max(state.next_comment,now+45)
        for key in old:
            self.cooldown[key] = state.next_battle
        self.last_event,self.gate,self.until = now,now+10,now+5
        self.current = {"defend":"rivals.closing","conserve":"rivals.conserve"}.get(code,"rivals.catching")
        if waiting:
            self.current = "rivals."+code
            phrase = TRAFFIC_LINES[pack][int(code=="evenpace")]
        else:
            phrase = CONSERVE[pack] if code=="conserve" else BATTLE_LINES[pack][BATTLE_KEYS.index(code)]
        tip = None
        if code in ("attack","defend") and isinstance(getattr(race,"pilot",None),dict):
            other = next((c for c in frame["cars"] if c.get("key")==opponent),None)
            uid = intel.unique_rival(frame,other) if other else None
            prior = race.pilot.get("rivals",{}).get(uid)
            if not intel.duel_tip(prior,code):
                prior = race.pilot.get("familiar",{}).get(uid) or prior
            tip = intel.duel_tip(prior,code)
            if tip and (voices_dir()/pack/"duels456"/(tip+".mp3")).is_file():
                self.current = "rivals."+tip
                phrase = DUEL_LINES[pack][int(tip=="rematch")]
            else:
                tip = None
        # Remember the underlying situation even when a short recording replaces it.
        self.timing.remember(self.current,now)
        if self.timing.fight and code in SHORT_INDEX:
            index = SHORT_INDEX[code]
            short = SHORT_KEYS[index]
            if cfg.get("radio_text") or (voices_dir()/pack/"adaptive462"/(short+".mp3")).is_file():
                self.current = "rivals."+short
                phrase = SHORT_CALLS[pack][index]
                self.gate,self.until = now+6,now+3
        self.caption = (3,self.current,phrase)
        self.feedback_card = (self.caption,False,detail,me.get("place"))
        if opponent is not None:
            ours,theirs = race.history[me["key"]],race.history[opponent]
            edge = intel.age_edge(ours,theirs)
            rows = []
            if waiting:
                rows.append(("Тактика","Выжди момент" if code=="packwait" else "Береги шины"))
            if edge:
                rows.append(("Наши шины",("свежее" if edge>0 else "старше")+f" на ≈ {abs(edge)} кр."))
            if rows:
                self.traffic_card = (self.caption,rows)
        if tip:
            reason = (f'Плотных атак {prior["pressure"]} из {prior["defend"]}' if code=="defend"
                      else f'Твоих обгонов · {prior["won"]}')
            if uid.startswith("name:"):
                reason += " · по имени"
            self.scout_card = (self.caption,"Прикрой внутри" if code=="defend" else "Атакуй на выходе",reason)
        if code in ("defend","conserve"):
            edge = intel.sector_edge(race.history[me["key"]],race.history[opponent])
            self.battle_card = (self.caption,edge,code)
        if not (self.muted or cfg.get("radio_text")):
            self.player.play(cfg,self.current,words=() if tip or waiting or code=="conserve" or self.current.startswith("rivals.quick") else ("battle"+code,))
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

    def weather_event(self,cfg,frame,me,now):
        w = self.weather
        switch = w.current.get("switch")
        pack = cfg.get("radio_pack")
        if (intel.in_lane(me) or me.get("finish") or me.get("off_track") or me.get("local_yellow")
                or intel.caution(frame) or frame.get("safety_flag")):
            return
        if (self.timing.corner or self.team.busy or not switch or pack not in WEATHER_LINES or w.spoken==switch or now<w.next_call
                or self.caption or self.pending or self.player.busy or now<self.gate or self.contact.mode
                or self.contact.tap or self.contact.held is not None or not clear_to_speak(frame)
                or (me.get("speed") or 0)<12 or not cfg.get("radio_cat_weather",True)
                or not cfg.get("radio_mode",1)):
            return
        if not cfg.get("radio_text") and not (voices_dir()/pack/"weather457"/(switch+".mp3")).is_file():
            return
        key = "weather."+switch
        self.detector.captions[key] = WEATHER_LINES[pack][int(switch=="drytyres")]
        return key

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
        self.timing.update(frame,me,now)
        if intel.in_lane(me) or me.get("finish"):
            self.pending = {k:v for k,v in self.pending.items()
                            if not k.startswith(("lap.","rivals.","jokes.","coach."))}
        kind = frame.get("kind")
        if kind=="RACE" or kind in PRACTICE:
            self.weather.update(frame,me)
        if not coach.coaching_session(frame) or intel.in_lane(me) or not cfg.get("radio_cat_coach", True):
            self.pending = {k:v for k,v in self.pending.items() if not k.startswith("coach.")}
            if self.caption and str(self.caption[1]).startswith("coach."):
                self.caption = self.current = None
                self.until = now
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
        detected = tuple(events) if journal else ()
        changed = self.timing.position!=self.detector.story.position
        self.timing.position = self.detector.story.position
        if changed and self.current in POSITION_EVENTS and not self.contact.mode:
            if self.player.busy:
                self.player.stop()
            self.current = self.caption = None
            self.until = now
        if not self.detector.story.chasing:
            self.pending.pop("race.winbattle",None)
        if changed:
            for key in POSITION_EVENTS:
                self.pending.pop(key,None)
        if any(k in POSITION_EVENTS for k in events):
            for key in POSITION_EVENTS:
                self.pending.pop(key,None)
            events = [k for k in events if k not in ("rivals.catching","rivals.closing","reactions.random","jokes.straight")]
        report = getattr(getattr(self,"tyre_advisor",None),"report",None)
        self.team.update(frame,me,source.plan,fuel,report,self.weather.current,events,self.detector.conditions,now)
        if self.current and not self.contact.mode and not self.team.allow(self.current):
            if self.player.busy:
                self.player.stop()
            self.current = self.caption = None
            self.until = now
        events = [key for key in events if self.team.allow(key)]
        if journal:
            for event_key in detected:
                if event_key not in events:
                    skipped(event_key, "приоритет команды или смена позиции")
            detected = tuple(events)
        if self.team.busy or self.team.switch or self.team.box:
            self.practice_record = None
            self.slump_until = 0
            self.coach.progress = None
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
        weather_key = self.weather_event(cfg,frame,me,now) if not events and (kind=="RACE" or kind in PRACTICE) else None
        if weather_key:
            self.enqueue([weather_key],cfg,now)
            self.dispatch(cfg,now)
            if self.current==weather_key:
                self.weather.spoken = self.weather.current["switch"]
                self.weather.next_call = now+90
                self.pit_card = (self.caption,self.weather.rows())
                return
        if kind=="RACE" and not self.timing.corner and self.team.allow("rivals.closing") and self.battle(cfg,frame,me,fuel,source.plan,now,events):
            return
        if (kind=="RACE" and (me.get("finish") or (self.timing.free and self.team.allow("rivals.catching")))
                and self.race_feedback(cfg,frame,me,now,events)):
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
                free = (self.timing.free and self.team.allow("coach.earlier") and not self.contact.mode and not events and not self.pending and not self.player.busy and not self.calls.ended
                        and not intel.in_lane(me) and now >= max(self.gate, self.until)
                        and cfg.get("radio_mode", 1) >= 1 and not self.muted)
                tip = self.coach.tick(frame, dict(me, in_pits=True) if intel.in_lane(me) else me, now, free)
                if self.coach.race_goal and getattr(self,"recording",None):
                    self.coach.check_goal(self.recording)
                if (self.coach.completed_goal and not tip and free and not self.caption and self.detector.quiet
                        and not self.detector.bad_lap and self.coach.room_for_reaction(frame,me)):
                    goal = self.coach.completed_goal
                    self.coach.completed_goal = None
                    self.coach.card = ("3/3",f"{goal['label']} ≤ {goal['limit']:.3f} с",goal["gain"],3)
                    tip = "coach.triple"
                progress = self.coach.progress
                if (progress and self.timing.free and self.team.allow("coach.earlier") and not tip and now<progress[0] and not events and not self.caption
                        and not self.pending and not self.contact.mode and not self.muted
                        and cfg.get("radio_mode",1)>=1 and not self.calls.ended):
                    _,zone,action,gain,count = progress
                    self.coach.progress = None
                    self.caption = (3,"coach.progress",f"Участок {zone[1]} м   ·   {count}/3")
                    self.coach_card = None
                    self.training_card = (self.caption,[("",action),("К исходному",f"{-gain:+.2f} с")])
                    self.until = progress[0]
                if tip:
                    self.coach.progress = None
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
        advisor = getattr(self,"tyre_advisor",None)
        cue = None
        if (advisor and self.timing.free and (kind=="RACE" or kind in PRACTICE) and self.detector.quiet
                and not self.calls.ended and not self.contact.mode and not events and not self.pending and not self.player.busy
                and not self.muted and now>=self.gate and now>=self.until and not intel.in_lane(me)):
            cue = advisor.next_call()
            if cue and self.team.allow(cue):
                events.append(cue)
        if journal:
            for event_key in detected:
                if event_key not in events:
                    skipped(event_key, "правила сессии")
        self.enqueue(events, cfg, now)
        if journal:
            for event_key in self.pending:
                if self.player.busy or self.timing.deferred(event_key):
                    journal.rare("Отложено " + event_key, "канал занят" if self.player.busy else "неподходящий момент")
        self.dispatch(cfg, now)
        if cue and self.current==cue:
            advisor.spoken()


def replay_frames(folder, lap, start, previous):
    """Read one bounded lap, falling back to the channels of an older recording."""
    import os
    import gzip
    import json
    import zlib
    def load(prefix):
        try:
            path = os.path.join(folder, f"{prefix}{lap['lap']:03d}.json.gz")
            with gzip.open(path) as src:
                return json.loads(src.read(16*1024*1024))
        except (OSError, EOFError, ValueError, zlib.error):
            return None
    samples = load("radio")
    if isinstance(samples,list) and samples:
        return "сигналы", samples
    raw = load("lap")
    if not isinstance(raw,dict) or not isinstance(raw.get("cols"),dict):
        return "итог", []
    cols = raw["cols"]
    frames = []
    for i,t in enumerate(cols.get("t",())):
        if frames and start+t < frames[-1]["elapsed"]+.49:
            continue
        def value(k):
            a = cols.get(k) or []
            return (a[i] or 0) if i<len(a) else 0
        if not all(i<len(cols.get(k,())) for k in ("d","spd","thr","brk")):
            break
        me = dict(key=0,player=True,driver="Pilot",laps=lap["lap"]-1,last=previous,
                  lap_dist=value("d"),speed=value("spd")/3.6,fuel=value("fuel"),has_tel=True,
                  lap_invalid=bool(lap.get("invalid")),wheels=[])
        frames.append(dict(elapsed=start+t, cars=[me],inputs=dict(thr=value("thr"),brk=value("brk"),
                           steer=value("str"),gear=value("gear"))))
    return ("телеметрия" if frames else "итог"),frames


class ReplayRadio(TeamRadio):
    def reset(self):
        super().reset()
        self.plan.refresh = lambda *args: None

class ReplaySink:
    def __init__(self):
        self.played = []
        self.last = None

    def play(self,cfg,key,preview=False,repeat=False,words=()):
        self.played.append((key,tuple(words)))

    busy = False
    status = ""
    def stop(self):
        pass


def replay_session(data, folder, settings, cancelled=lambda:False):
    """Offline simulation. No live plan, audio queue, recorder or learning state."""
    from yassno_overlay import FuelCalc
    cfg = dict(DEFAULTS, **{k:v for k,v in settings.items() if k in DEFAULTS})
    cfg.update(radio_enabled=True,radio_text=False,radio_contact="",radio_repeat="",radio_mute="")
    rows = []
    start = previous = 0
    last_t = last_lap = source = None
    for lap in data.get("laps",()):
        if cancelled():
            return []
        n = lap["lap"]
        mode,frames = replay_frames(folder,lap,start,previous)
        duration = lap.get("time") or 0
        label = f"{duration//60:.0f}:{duration%60:06.3f}" if duration else "без времени"
        if lap.get("fuel_left") is not None:
            label += f"  ·  {lap['fuel_left']:.1f} л"
        if lap.get("pit"):
            label += "  ·  пит"
        rows.append((start,n,mode,label,"",()))
        first = frames[0]["elapsed"] if frames else 0
        for frame in frames:
            if cancelled():
                return []
            t = frame["elapsed"]
            offset = start + max(0,t-first)
            if source!=mode or last_t is None or t-last_t>3 or t<last_t or n>last_lap+1:
                if last_t is not None:
                    rows.append((offset,n,"пауза","Разрыв записи · расчёт начат заново","",()))
                r = ReplayRadio()
                r.player = ReplaySink()
                fuel, race = FuelCalc(), intel.RaceIntel()
                prior = None
            elif t==last_t:
                continue
            source,last_t,last_lap = mode,t,n
            frame.update(game=data["game"],track=data.get("track",""),kind=data.get("kind",""))
            for k,v in dict(track_len=data.get("track_len") or 0,max_laps=data.get("race_laps") or 0,
                            end_et=0,game_phase=5,session_type=0).items():
                frame.setdefault(k,v)
            me = frame["cars"][0]
            for k,v in dict(garage=False,in_pits=False,finish=0,pitstops=0,best=0,last=0,
                            ve=0,fuel=0,fuel_cap=data.get("tank_l") or 0,place=0,cls=data.get("cls","")).items():
                me.setdefault(k,v)
            if mode=="телеметрия" and lap.get("pit"):
                source = None
                break
            fuel.update(frame)
            r.race_intel = race.update(frame,{})
            r.player.played.clear()
            r.tick(cfg,frame,fuel,100+t)
            for key,words in r.player.played:
                event = EVENTS.get(key)
                title = r.caption[2] if r.caption and r.caption[1]==key else event.title if event else key
                rows.append((offset,n,f"приоритет {event.priority}" if event else "рация",title,key,words))
            if frame["kind"]=="RACE" and cfg["radio_cat_strategy"] and not intel.in_lane(me):
                values = fuel.compute(frame,0,5,clean=True) or {}
                plan = intel.auto_plan(frame,me,values,None)
                if plan and prior != (plan["target"],plan["visits"]):
                    prior = plan["target"],plan["visits"]
                    text = f"Пит на круге {prior[0]}" if prior[0] else "До финиша без пита"
                    pair = intel.plan_pair(frame,me,values,plan,plan)
                    if len(pair)>=4:
                        text = " · ".join(f"{k} {v}" for k,v in pair)
                    rows.append((offset,n,"расчёт",text,"",()))
        if not frames:
            source = None
        start += max(duration,frames[-1]["elapsed"]-first if frames else 0)
        previous = duration
    return rows

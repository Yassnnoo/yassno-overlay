"""Lap-based race strategy. Fuel in litres, time in seconds, wear in percentage points."""
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import json
import math
from pathlib import Path
import statistics as stat
import re

WHEELS = ("ПЛ", "ПП", "ЗЛ", "ЗП")
GAMES = {"rf2": "rFactor 2", "lmu": "Le Mans Ultimate", "iracing": "iRacing"}
EPS = 1e-7


def real(v, lo=0., hi=1e6):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi


def median(seq):
    numbers = [x for x in seq if x is not None]
    return stat.median(numbers) if numbers else None


def seconds(t, *, forecast=False):
    if t is None:
        return "—"
    units = 10 if forecast else 1000
    mins, rest = divmod(round(t * units), 60 * units)
    hrs, mins = divmod(mins, 60)
    suffix = f"{rest / units:04.1f}" if forecast else f"{rest / units:06.3f}"
    return (f"{hrs}:{mins:02d}" if hrs else str(mins)) + ":" + suffix


def stint_label(game, car, track):
    return f"{GAMES[game]}  ·  {car}  ·  {track}"


@dataclass(frozen=True)
class Sample:
    lap: int
    pace: float
    fuel: float | None
    burn: float | None
    wear: tuple
    compound: str
    left: tuple = ()


@dataclass
class Session:
    title: str
    laps: list
    tank: float | None = None
    race_laps: int | None = None


def stats_session(data):
    """Use completed non-pit laps. The session logger stores tyre fractions, not percent."""
    samples = []
    previous = None
    for row in data.get("laps") or []:
        if not isinstance(row, dict) or not real(row.get("time"), 5, 3600):
            continue
        if any(row.get(k) for k in ("pit", "partial", "invalid", "outlap", "inlap")) or row.get("valid") is False:
            continue
        if not real(row.get("lap"), 0, 100000) or row.get("fuel_added") or row.get("refuel"):
            continue
        if row.get("clean") is False:
            continue
        # A partial lap may have a plausible time. Reject inconsistent sector sums.
        parts = [row.get(k) for k in ("s1", "s2", "s3")]
        if all(real(x, .01) for x in parts) and abs(sum(parts) - row["time"]) > .8:
            continue
        left = row["tyres"] if isinstance(row.get("tyres"), (list, tuple)) else []
        used = row.get("tyre_used") or []
        burn = row.get("fuel_used")
        fuel = row.get("fuel_left")
        known = row["wear_known"] if isinstance(row.get("wear_known"), (list, tuple)) else []
        # Imported records sometimes have endpoint samples but no explicit deltas.
        # A missing lap, tyre change or a refuel must never generate a negative burn.
        name = str(row.get("compound") or "Текущий").strip()
        neighbour = previous if previous and previous.lap + 1 == row["lap"] and previous.compound == name else None
        if burn is None and neighbour and real(neighbour.fuel) and real(fuel):
            burn = neighbour.fuel - fuel
        wear = []
        for i in range(4):
            loss = used[i] if isinstance(used, (tuple, list)) and i < len(used) else None
            if (loss is None and neighbour and i < len(left) and i < len(neighbour.left)
                    and real(neighbour.left[i], .001, 1) and real(left[i], .001, 1)):
                loss = neighbour.left[i] - left[i]
            # Old profiles rounded negative tyre changes up to an absolute loss.
            if ((i < len(known) and not known[i]) or not real(loss, .000001, .5) or
                    (i < len(left) and real(left[i], 0, 1) and left[i] + loss > 1.002)):
                wear.append(None)
            else:
                wear.append(100 * loss)
        samples.append(Sample(int(row["lap"]), row["time"], fuel if real(fuel, .001, 1500) else None,
                              burn if real(burn, .005, 110) else None, tuple(wear),
                              name, tuple(left[:4])))
        previous = samples[-1]
    title = f"{str(data.get('started') or '')[:16]}  ·  {data.get('label') or data.get('kind') or 'Выезд'}"
    tank = data.get("tank_l") or data.get("fuel_cap")
    race = data.get("race_laps") or (data.get("max_laps") if data.get("kind") == "RACE" else None)
    return Session(title, samples, tank, race)


def lts_session(run):
    """Use the per-lap LTS samples, never the projected times of generated setups."""
    settings = run.get("settings") or {}
    front, rear = (settings.get("[GENERAL]" + k + "TireCompoundSetting") for k in ("Front", "Rear"))
    compound = "Текущий"
    if front is not None and rear is not None:
        compound = f"Состав {front}" if front == rear else f"{front} / {rear}"
    samples = []
    for row in run.get("laps") or []:
        if not isinstance(row, dict) or not real(row.get("time"), 5, 3600) or not real(row.get("lap")):
            continue
        if row.get("pit") or row.get("partial") or row.get("invalid") or row.get("valid") is False:
            continue
        fuel, burn = row.get("fuel"), row.get("burn")
        use = row.get("loss") or []
        loss = tuple(use[i] if i < len(use) and real(use[i], .0001, 50) else None for i in range(4))
        start = row.get("startWear") or []
        left = tuple(1 - (x+y)/100 if real(x, 0, 100) and y is not None else None
                     for x,y in zip(start, loss))
        # DAM fuel is measured at lap start. Convert to the same basis as stats.
        burn = burn if real(burn, .005, 110) else None
        samples.append(Sample(int(row["lap"]), row["time"], fuel - burn if real(fuel) and burn else None,
                              burn, loss, compound, left))
    stamp = run.get("stamp")
    when = datetime.fromtimestamp(stamp/1000).strftime("%d.%m.%Y %H:%M") if real(stamp, 1e11, 4e12) else ""
    return Session(f"{when}  ·  DAM  ·  {Path(str(run.get('file') or '')).stem}", samples)


def ibt_record(path, choice=None, *, sample=None, tread_key=None, practice_key=None):
    """Read completed line-to-line laps from the disk SDK buffer, never the live map."""
    import mmap
    import struct
    import yassno_readers as sdk
    path = Path(path)
    st = path.stat()
    if st.st_size < 144:
        return None
    with path.open("rb") as f, mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as buf:
        _,_,hz,_,size,start,n,table,_,stride = struct.unpack_from("<10i",buf)
        base = struct.unpack_from("<i",buf,52)[0]
        count = struct.unpack_from("<i",buf,140)[0]
        if not (1<=hz<=1000 and 1<=n<=4000 and 144<=table<=base-n*144
                and 0<size<=8_000_000 and 144<=start<=base-size and 32<=stride<=1000000
                and 1<=count<=(len(buf)-base)//stride):
            return None
        info = sdk.parse_ir_session(buf[start:start+size].split(b"\0")[0].decode("cp1252","replace"))
        driver = info["drivers"][info["me"]]
        if choice and (choice[1] != (driver["short"] or driver["car"]) or
                       choice[2] != f'{info["track"]} · {round(info["track_len"])} м'):
            return None
        if practice_key:
            identity, name = practice_key
            if ((driver["short"] or driver["car"],info["track_id"],info["track_config"],round(info["track_len"])) != identity[:4]
                    or not name or driver["name"].strip().casefold()!=name.strip().casefold()):
                return
        if tread_key and (driver["short"] or driver["car"],info["track_id"],info["track_config"],round(info["track_len"])) != tread_key[:4]:
            return
        fields = {}
        for i in range(table,table+144*n,144):
            t,offset,num = struct.unpack_from("<iii",buf,i)
            if t not in sdk.IR_TYPES or num!=1:
                continue
            code,width = sdk.IR_TYPES[t]
            if 0<=offset<=stride-width:
                fields[buf[i+16:i+48].split(b"\0")[0].decode("ascii","replace")] = (struct.Struct("<"+code).unpack_from,offset)
        if not {"SessionTime","Lap","LapDistPct","FuelLevel","OnPitRoad"} <= fields.keys():
            return None
        def get(name,default=0):
            if name not in fields:
                return default
            read, offset = fields[name]
            return read(buf,i+offset)[0]
        if tread_key:
            points = []
            channels = [k+"wear"+s for k in IR_CORNERS for s in "LMR"]
            if not set(channels)<=fields.keys():
                return
            for i in range(base,base+count*stride,stride*hz):
                if get("PlayerTireCompound",-1)!=tread_key[-1]:
                    return
                if points and not get("OnPitRoad"):
                    continue
                wear = tuple(sum(get(k+"wear"+s) for s in "LMR")/3 for k in IR_CORNERS)
                sets = tuple(get(k+"TiresUsed",-1) for k in IR_CORNERS)
                if points and points[-1][2:4]==(wear,sets):
                    continue
                points.append((get("SessionTime"),get("Lap")+get("LapDistPct"),wear,sets,
                               (get("SessionNum"),get("SessionUniqueID")),get("PlayerCarMyIncidentCount"),get("OnPitRoad")))
            return points
        laps = []
        prev = first = None
        dirty = True
        # Sample at 10 Hz. Interpolate time and fuel at the timing line.
        for i in range(base,base+count*stride,stride*max(1,hz//10)):
            lap, pos, tm, fuel = get("Lap"),get("LapDistPct"),get("SessionTime"),get("FuelLevel")
            if sample and all(k in fields for k in ("Throttle","Brake","Speed")):
                sample(lap,pos,tm,get)
            incident = get("PlayerCarMyIncidentCount")
            bad = bool(get("OnPitRoad") or get("PlayerTrackSurface",3)!=3 or get("IsInGarage")
                       or not real(pos,0,1) or not real(fuel,.001,1500) or not real(tm,0,1e8))
            if prev:
                old,p,t,l = prev
                broken = not 0<tm-t<.5 or fuel>l+.05
                if lap==old+1 and p>.9 and pos<.1 and not broken and pos+1>p:
                    fraction = (1-p)/(1+pos-p)
                    line, level = t+(tm-t)*fraction, l+(fuel-l)*fraction
                    if first:
                        pace, used = line-first[0], first[1]-level
                        if real(pace,5,3600) and real(used,.005,110):
                            laps.append(dict(lap=old,time=pace,fuel_left=level,fuel_used=used,
                                             invalid=bool(dirty or bad or incident!=first[2])))
                    first,dirty = (line,level,incident),bad
                elif broken or lap!=old or abs(pos-p)>.1:
                    first,dirty = None,True
            dirty |= bad
            prev = lap,pos,tm,fuel
        if not laps:
            return None
        stamp = re.search(r"(\d{4}-\d\d-\d\d) (\d\d)-(\d\d)-(\d\d)$",path.stem)
        date = stamp[1]+" "+":".join(stamp.groups()[1:]) if stamp else datetime.fromtimestamp(st.st_mtime).isoformat(" ")
        return dict(game="iracing",track=info["track"],track_len=info["track_len"],
                    model=driver["short"] or driver["car"],started=date,label="iRacing · IBT",laps=laps)


@lru_cache(maxsize=256)
def _ibt_cached(path, size, modified, choice):
    return ibt_record(path,choice)


def with_ibt(records, folder=None, choice=None):
    """Merge matching laps without changing the saved statistics."""
    records = list(records)
    folder = Path(folder) if folder else Path.home()/"Documents"/"iRacing"/"telemetry"
    def key(data,lap):
        return (data.get("model"),data.get("track"),round(data.get("track_len") or 0),
                str(data.get("started"))[:10],lap.get("lap"))
    seen = {}
    for j,(path,data) in enumerate(records):
        if not isinstance(data,dict) or data.get("game")!="iracing" or not real(data.get("track_len")):
            continue
        for k,row in enumerate(data.get("laps") or []):
            if isinstance(row,dict) and real(row.get("time"),5,3600):
                seen.setdefault(key(data,row),[]).append((j,k,row))
    try:
        paths = sorted(folder.glob("*.ibt"),reverse=True)
    except OSError:
        paths = []
    for path in paths:
        try:
            st = path.stat()
            data = _ibt_cached(path,st.st_size,st.st_mtime_ns,choice)
        except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError):
            continue
        if not data:
            continue
        fresh = []
        for row in data["laps"]:
            group = seen.setdefault(key(data,row),[])
            match = next(((j,k) for j,k,r in group if abs(r["time"]-row["time"])<.02
                          and (not real(r.get("fuel_left")) or abs(r["fuel_left"]-row["fuel_left"])<.25)),None)
            if match:
                j,k = match
                origin,record = records[j]
                laps = list(record["laps"])
                if row["invalid"]:
                    laps[k] = dict(laps[k],invalid=True)
                elif not laps[k].get("fuel_used"):
                    laps[k] = dict(laps[k],fuel_used=row["fuel_used"])
                records[j] = origin,dict(record,laps=laps)
            elif not row["invalid"]:
                group.append((len(records),len(fresh),row))
                fresh.append(row)
        if fresh:
            records.append((path,dict(data,laps=fresh)))
    return records


def seed_history(frame, me, data, rates, history):
    """Use prior laps only as a starting estimate. Never mix them into live counters."""
    if not history or not data or frame.get("kind") != "RACE":
        return rates
    name = " / ".join(dict.fromkeys(str(t) for t in (me.get("front"),me.get("rear")) if t))
    tyre = next((t for t in history["tyres"] if t.name==name),history["tyres"][0])
    if (tyre.name==(name or "Текущий") and real(tyre.fade,.001,1)
            and not me.get("pitstops") and (me.get("laps") or 0)<=tyre.longest):
        data.update(fade=tyre.fade,age=me.get("laps") or 0)
    n = data.get("n",0)
    if n < 3 and history["rate"]:
        live = data.get("avg")
        data["avg"] = (history["rate"]*(3-n)+live*n)/3 if live and n else history["rate"]
        data["history"] = history["burns"]
        if not data.get("pace"):
            data["pace"] = tyre.pace
        if data.get("left") is None:
            laps = frame.get("max_laps") or 0
            length = frame.get("track_len") or 0
            progress = min(1.,max(0.,(me.get("lap_dist") or 0)/length)) if length else 0
            if 0 < laps < 100000:
                data["left"] = max(0,laps-(me.get("laps") or 0)-progress)
            elif 0 < (frame.get("end_et") or 0) < 1e7 and frame.get("elapsed") is not None:
                remaining = frame["end_et"]-frame["elapsed"]
                if remaining > 0:
                    data["left"] = math.ceil(remaining/data["pace"]+progress)-progress
        if data.get("left") and data.get("cap"):
            data["stops"] = max(0,math.ceil((data["left"]*data["avg"]-data["fuel"])/data["cap"]))
    if (not rates and tyre.name==(name or "Текущий") and tyre.count>=3
            and all(real(x,.001,8) for x in tyre.wear)):
        return list(tyre.wear)
    return rates


def race_history(stats_dir, choice, ibt_dir=None, *, current=None):
    """One background lookup per race, scoped to the same sim, car and layout."""
    records = []
    for path in Path(stats_dir).glob("*.json"):
        try:
            data = json.loads(path.read_bytes())
            if isinstance(data,dict) and data.get("game")==choice[0] and isinstance(data.get("laps"),list):
                records.append((path,data))
        except (ValueError,OSError):
            continue
    if current and current.get("weekend"):
        from yassno_debrief import weekend_key
        key = weekend_key(current)
        if key:
            practice = [(p,d) for p,d in records if d.get("kind")=="PRACTICE" and weekend_key(d)==key]
            if practice:
                from yassno_debrief import clean_race_lap
                grouped = catalog([(p,dict(d,laps=[lap for lap in d["laps"] if clean_race_lap(lap)]))
                                   for p,d in practice])
                estimate_now = estimate([s for s in grouped.get(choice,[]) if s.laps])
                if estimate_now["burns"]>=3 and estimate_now["tyres"]:
                    estimate_now["weekend"] = True
                    return estimate_now
    if choice[0]=="iracing":
        records = with_ibt(records,ibt_dir,choice)
    sessions = [s for s in catalog(records).get(choice,[]) if s.laps]
    result = estimate(sorted(sessions,key=lambda s:s.title,reverse=True)[:12])
    return result if result["burns"]>=3 and result["tyres"] else {}


def catalog(records, engine_dir=None, live=None):
    """No cross-game matching. Distinguish layouts that share a venue name."""
    groups = {}
    seen = set()
    for path, data in records:
        if not isinstance(data, dict) or not isinstance(data.get("laps"), list):
            continue
        game = data.get("game")
        if game not in GAMES:
            continue
        name = data.get("model") or data.get("car") or data.get("cls")
        track = data.get("track")
        if not name or not isinstance(track, str) or not track.strip():
            continue
        # In older rF2 results "car" is often only a driver's entry number.
        if not data.get("model") and game == "rf2" and data.get("cls"):
            name = data["cls"] + " · " + str(name)
        length = data.get("track_len")
        if real(length, 100, 1.e6):
            track = f"{track} · {round(length)} м"
        key = (game, str(name), track)
        if str(path) in seen:
            continue
        seen.add(str(path))
        try:
            session = stats_session(data)
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
        groups.setdefault(key, []).append(session)

    # Identity from the rF2 results may be a class and number instead of a
    # vehicle model. Merge only AOS entries with one unambiguous exact match.
    def match(car, track, length):
        found = re.fullmatch(r"(.+)_RP94_(\d+)", car, re.I)
        if not found or not real(length, 100, 1.e6):
            return None
        name, num = found.groups()
        candidates = []
        for game, model, route in groups:
            layout, _, meters = route.rpartition(" · ")
            if (game == "rf2" and layout.split(", ")[-1].casefold() == track.casefold()
                    and meters.split()[0:1] and meters.split()[0].isdigit() and abs(int(meters.split()[0])-length)<3
                    and model.split(" · ")[0].casefold() == name.casefold()
                    and re.search(r"[#№]" + re.escape(num) + r"\b", model)):
                candidates.append((game, model, route))
        return candidates[0] if len(candidates) == 1 else None

    def add_lts(d):
        if not d or not isinstance(d, dict) or not d.get("track") or not d.get("car"):
            return
        label = f"{d['track']} · {d.get('id') or 'LTS'}"
        for run in d.get("sessions") or []:
            if not isinstance(run, dict) or run.get("source") != "dam" or not run.get("laps"):
                continue
            car = str(run.get("car") or d["car"])
            identity = ("dam", run.get("file") or run.get("id"), car, label)
            if identity in seen:
                continue
            seen.add(identity)
            model = d.get("carName") if car == d.get("car") else None
            key = match(car, d["track"], d.get("length")) or ("rf2", f"{model} · {car}" if model else car, label)
            try:
                session = lts_session(run)
            except (TypeError, ValueError, KeyError, OverflowError, OSError):
                continue
            if session.laps:
                groups.setdefault(key, []).append(session)

    add_lts(live)
    if engine_dir:
        # Many setup profiles store a copy of the same session.
        for file in Path(engine_dir).glob("result-*.json"):
            try:
                add_lts(json.loads(file.read_bytes()))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
    return groups


def runs(laps):
    """Refuelling, fresh tyres, invalid or missing laps break continuity."""
    block = []
    for lap in laps:
        if block:
            last = block[-1]
            reset = lap.lap != last.lap + 1 or lap.compound != last.compound
            reset |= (lap.fuel is not None and last.fuel is not None and lap.fuel > last.fuel + .1)
            reset |= any(a-b > .01 for a, b in zip(lap.left, last.left) if real(a) and real(b))
            if reset:
                yield block
                block = []
        block.append(lap)
    if block:
        yield block


@dataclass
class Estimate:
    # Each row has an independent baseline, rates and length of observed run.
    name: str
    pace: float
    wear: tuple
    fade: float | None
    count: int
    longest: int
    scatter: float | None
    ref_fuel: float | None
    ref_age: float
    slopes: tuple


def fuel_sensitivity(blocks):
    """Match runs on the same compound and similar tyre condition.

    Comparing averages between the beginning and the end of one stint would
    confuse the falling mass of the fuel with the rising age of the tyres.
    """
    estimates = []
    for group in blocks:
        pairs = []
        covered = set()
        # Only the longest runs are informative here. Bound work for large archives.
        group = sorted((block for block in group if len(block)>=3), key=len, reverse=True)[:48]
        for i, a in enumerate(group):
            for j in range(i):
                values = []
                for x, y in zip(a, group[j]):
                    if x.fuel is None or y.fuel is None or abs(x.fuel-y.fuel) < 15:
                        continue
                    if len(x.left)!=4 or len(y.left)!=4 or not all(
                            real(m,0,1) and real(n,0,1) and abs(m-n) <= .025 for m,n in zip(x.left, y.left)):
                        continue
                    values.append(10*(x.pace-y.pace)/(x.fuel-y.fuel))
                if len(values) >= 3:
                    pairs.append(median(values))
                    covered.update((i,j))
        if len(covered) >= 4 and len(pairs) >= 4:
            centre = median(pairs)
            error = 1.4826 * median(abs(x-centre) for x in pairs)
            if 0 < centre < 3 and centre > 1.5 * error:
                estimates.append(centre)
    return median(estimates)


def estimate(sessions):
    all_laps = [lap for s in sessions for lap in s.laps]
    # A separate robust window per compound avoids rejecting a slower tyre.
    centres = {}
    for name in dict.fromkeys(l.compound for l in all_laps):
        values = [l.pace for l in all_laps if l.compound == name]
        centres[name] = median(values)
    used, series, burn, tanks, distances = [], {}, [], [], []
    for s in sessions:
        clean = [l for l in s.laps if .88 * centres[l.compound] <= l.pace <= 1.08 * centres[l.compound]]
        if not clean:
            continue
        used.append((s.title, len(clean)))
        tanks.append(s.tank if real(s.tank, 1, 1500) else None)
        distances.append(s.race_laps if real(s.race_laps, 1, 500) else None)
        for part in runs(clean):
            series.setdefault(part[0].compound, []).append(part)
            burn.extend(l.burn for l in part if l.burn is not None)
    rate = median(burn)
    estimates = []
    for label, blocks in series.items():
        laps = [l for block in blocks for l in block]
        wear = tuple(median(l.wear[i] for l in laps) for i in range(4))
        slopes, ages, fuel, pace = [], [], [], []
        for block in blocks:
            for age, lap in enumerate(block):
                ages.append(age)
                pace.append(lap.pace)
                if lap.fuel is not None and lap.burn:
                    fuel.append(lap.fuel + .5 * lap.burn)
            # Compare medians of both ends within one run. A single short run
            # cannot separate changes in driver pace from tyre deterioration.
            if len(block) >= 8:
                n = len(block) // 3
                delta = median(l.pace for l in block[-n:]) - median(l.pace for l in block[:n])
                slopes.append(delta / (len(block) - n))
        fade = max(0, median(slopes)) if len(slopes) >= 2 else None
        centre = median(pace)
        scatter = 1.4826 * median(abs(t - centre) for t in pace) if len(laps) >= 5 else None
        estimates.append(Estimate(label, centre, wear, fade, len(laps), max(map(len, blocks)),
                                  scatter, median(fuel), median(ages), tuple(slopes)))
    estimates.sort(key=lambda t: -t.count)
    return dict(samples=used, clean=sum(n for _, n in used), rate=rate, burns=len(burn),
                tank=median(tanks), distance=next((x for x in distances if x is not None), None),
                weight=fuel_sensitivity(series.values()), tyres=estimates)

@dataclass(frozen=True)
class Compound:
    name: str
    pace: float
    wear: tuple
    fade: float
    observed: int = 0
    ref_fuel: float = 0.
    ref_age: float = 0.
    spread: float | None = None

    def life(self, minimum, limit):
        by_wear = int((100 - minimum + EPS) / max(self.wear)) if max(self.wear) else limit
        return min(limit, by_wear)


@dataclass(frozen=True)
class Race:
    laps: int
    burn: float
    capacity: float
    reserve: float
    pit: float
    warmup: float = 0.
    start: float | None = None
    minimum: int = 0
    maximum: int = 5
    must_use: int = 1
    min_rubber: float = 15.
    refuel: bool = True
    change: str = "optional"    # optional, always, never
    service: str = "fixed"     # entire visit, parallel or serial
    rate: float = 0.
    tyre_time: float = 0.
    weight: float = 0.         # seconds per 10 L
    max_stint: int | None = None

    def service_time(self, add, new):
        if self.service == "fixed":
            return self.pit
        refuel = add / self.rate if add > EPS else 0
        wheels = self.tyre_time if new else 0
        return self.pit + (max(refuel, wheels) if self.service == "parallel" else refuel + wheels)

    def validate(self, compounds):
        if not isinstance(self.laps, int) or not 1 <= self.laps <= 500:
            raise ValueError("Дистанция — от 1 до 500 целых кругов.")
        if not real(self.burn, .001, 110) or not real(self.capacity, .1, 1500):
            raise ValueError("Укажи расход на круг и вместимость бака в литрах.")
        if not real(self.reserve, 0, self.capacity) or not real(self.warmup, 0, 1500):
            raise ValueError("Проверь резерв и расход на прогревочный круг.")
        if self.start is not None and not real(self.start, 0, self.capacity):
            raise ValueError("Стартовая заправка превышает вместимость бака.")
        if not real(self.pit, 0, 3600) or not real(self.weight, 0, 30):
            raise ValueError("Проверь потери на пит-лейне и влияние топлива на темп.")
        if not 0 <= self.minimum <= self.maximum <= 20 or self.minimum >= self.laps:
            raise ValueError("Проверь минимум и максимум питов. Нужен хотя бы один круг на каждом отрезке.")
        if self.max_stint is not None and not 1 <= self.max_stint <= 500:
            raise ValueError("Ограничение длины отрезка должно быть положительным.")
        if not real(self.min_rubber, 0, 100) or self.change not in ("always", "never", "optional"):
            raise ValueError("Проверь остаток шин и правила смены.")
        if self.service not in ("parallel", "serial", "fixed"):
            raise ValueError("Выбери порядок обслуживания.")
        if self.service != "fixed" and self.maximum:
            if self.refuel and not real(self.rate, .001, 1000):
                raise ValueError("Нужна скорость заправки, л/с.")
            if self.change != "never" and not real(self.tyre_time, 0, 3600):
                raise ValueError("Нужно время смены шин.")
        if not compounds:
            raise ValueError("Укажи хотя бы один доступный состав.")
        if len(compounds) > 4 or len({c.name.casefold() for c in compounds}) != len(compounds):
            raise ValueError("Укажи до четырёх разных составов.")
        if any(c.fade * c.ref_age + self.weight * c.ref_fuel / 10 >= c.pace for c in compounds):
            raise ValueError("Штраф топлива и потеря темпа дают неположительное время на свежих шинах. Проверь единицы.")
        for c in compounds:
            if not c.name.strip() or not real(c.pace, 5, 3600) or not real(c.fade, 0, 60):
                raise ValueError(f"{c.name}: нужны название, темп и потеря темпа на круге.")
            if len(c.wear) != 4 or not all(real(v, 0, 100) for v in c.wear):
                raise ValueError(f"{c.name}: укажи износ каждой из четырёх шин в п.п./круг.")
        if not 1 <= self.must_use <= min(len(compounds), self.maximum + 1):
            raise ValueError("Обязательных составов больше, чем доступных составов или отрезков.")
        if self.change == "never" and self.must_use > 1:
            raise ValueError("Обязательные составы требуют разрешить смену шин.")


@dataclass(frozen=True)
class Leg:
    first: int
    last: int
    start: float
    left: float
    add: float
    compound: Compound
    age: int
    new: bool
    rubber: tuple
    cost: float  # loss at the stop AFTER this stint
    running: float

    @property
    def length(self):
        return self.last - self.first + 1


@dataclass(frozen=True)
class Plan:
    total: float
    legs: tuple

    @property
    def stops(self):
        return tuple(leg.last for leg in self.legs[:-1])

    @property
    def worst(self):
        return min(min(leg.rubber) for leg in self.legs)

    @property
    def minimum_fuel(self):
        return min(leg.left for leg in self.legs)

    @property
    def service(self):
        return sum(leg.cost for leg in self.legs)


def stint_time(r, c, age, length, start):
    # Sum a linear per-lap model using mid-lap fuel. No double-counting of fuel burn.
    fuel_mid = start - length * r.burn / 2
    tyre_age = age + (length - 1) / 2
    return length * (c.pace + c.fade * (tyre_age - c.ref_age)
                     + r.weight * (fuel_mid - c.ref_fuel) / 10)


def simulate(r, compounds, schedule, start=None, reserve=None):
    """Expand a list (laps, compound index, fresh set) into a lap-by-lap ledger."""
    reserve = r.reserve if reserve is None else reserve
    if reserve < r.reserve or reserve > r.capacity:
        return None
    if not schedule or sum(n for n, _, _ in schedule) != r.laps:
        return None
    nstops = len(schedule)-1
    if not r.minimum <= nstops <= r.maximum or len({i for _, i, _ in schedule}) < r.must_use:
        return None
    if start is None:
        start = r.start if r.start is not None else r.warmup + reserve + r.burn * (schedule[0][0] if r.refuel else r.laps)
    if (r.start is not None and abs(start - r.start) > EPS) or start > r.capacity + EPS:
        return None
    fuel = start - r.warmup
    legs, elapsed, lap, age = [], 0., 0, 0
    for j, (length, idx, change) in enumerate(schedule):
        if length < 1 or length > (r.max_stint or r.laps) or not 0 <= idx < len(compounds):
            return None
        if not j and not change:
            return None
        if j and ((change and r.change == "never") or (not change and r.change == "always")):
            return None
        if change:
            age = 0
            tyres = [100.] * 4
        elif idx != schedule[j-1][1]:
            return None
        c = compounds[idx]
        initial, age0, running = fuel, age, 0.
        for _ in range(length):
            running += c.pace + c.fade * (age - c.ref_age) + r.weight * (fuel - r.burn/2 - c.ref_fuel) / 10
            fuel -= r.burn
            for i, wear in enumerate(c.wear):
                tyres[i] -= wear
            if fuel < r.reserve-EPS or min(tyres) < r.min_rubber-EPS:
                return None
            age += 1
            lap += 1
        left = max(0., fuel)
        add = cost = 0.
        if lap < r.laps:
            next_len, _, change_next = schedule[j+1]
            if r.refuel:
                add = max(0., next_len*r.burn + reserve - left)
            if left + add > r.capacity + EPS:
                return None
            cost = r.service_time(add, change_next)
            fuel = left + add
        legs.append(Leg(lap-length+1, lap, initial, left, add, c, age0, change,
                        tuple(max(0., x) for x in tyres), cost, running))
        elapsed += running + cost
    return Plan(elapsed, tuple(legs))


def strategies(r, compounds, cancelled=None):
    """Dynamic programming over pit laps, tyre histories and subsets of compounds.

    Only comparable states are merged. Try minimum fuel, a heavier start that
    saves pit time, and an extra lap of fuel as an alternative safety margin.
    Replay each finalist with the independent per-lap validator before display.
    """
    r.validate(compounds)
    limit = min(r.laps, r.max_stint or r.laps)
    life = [c.life(r.min_rubber, limit if r.change == "always" else r.laps) for c in compounds]
    longest = int((r.capacity-r.reserve + EPS)/r.burn)
    first = int(((r.capacity if r.start is None else r.start) - r.warmup - r.reserve + EPS) / r.burn)
    if first < 1:
        raise ValueError("На первый круг с учётом прогрева и резерва не хватает стартового топлива.")
    if not r.refuel and first < r.laps:
        raise ValueError("Дозаправка запрещена. Для всей гонки нужно %.1f л с прогревом и резервом." %
                         (r.laps*r.burn + r.warmup + r.reserve))
    if first + longest*r.maximum < r.laps:
        raise ValueError(f"Мало топлива. При объёме бака {r.capacity:g} л можно проехать до {longest} кр. после пита. "
                         f"При {r.maximum} питах не хватает на {r.laps-first-r.maximum*longest} кр.")
    if not max(life) or (r.change == "never" and max(life) < r.laps):
        raise ValueError("Шины не выдержат дистанцию при заданном минимальном остатке и правилах смены.")
    max_stops = min(r.maximum, r.laps-1)
    if (max_stops+1)*limit < r.laps:
        raise ValueError(f"Лимит {limit} кр. требует не менее {math.ceil(r.laps/limit)-1} питов.")
    # With a fixed price per visit and unlimited sets, fresh tyres dominate
    # keeping old ones. If changes are allowed, exclude equivalent histories.
    fresh_only = r.change == "always" or (r.change == "optional" and
                                          (r.service == "fixed" or not r.tyre_time))
    max_leg = min(longest, limit, max(life))
    # Superseded UI requests can be interrupted between frontiers.

    results = {}
    policies = [(r.start, r.reserve)]
    if r.refuel:
        if r.start is None:
            policies.append((r.capacity, r.reserve))
        if longest > 1:
            policies.append((r.start, r.reserve+r.burn))
    for fixed, reserve in policies:
        if reserve > r.capacity+EPS:
            continue
        # Frontier: completed laps, last compound, age since change, used mask.
        # From that point, residual fuel follows from fixed start and completed laps.
        frontier = {(0, -1, 0, 0): (0., 0, ())}
        for stops in range(max_stops+1):
            if cancelled and cancelled():
                return []
            next_states = {}
            best = None
            for (lap, prev, age, mask), (total, balance, history) in frontier.items():
                if cancelled and cancelled():
                    return []
                remaining = r.laps-lap
                if lap and not r.refuel:
                    left = (fixed if fixed is not None else r.warmup + r.laps*r.burn + reserve) - r.warmup - lap*r.burn
                else:
                    left = max(reserve, fixed - r.warmup - lap*r.burn) if fixed is not None else reserve
                choices = []
                if not lap or r.change != "never":
                    choices.extend((i, 0, True) for i in range(len(compounds)))
                if lap and not fresh_only and (r.refuel or r.minimum > stops-1):
                    choices.append((prev, age, False))
                for i, old, fresh in choices:
                    tyre = compounds[i]
                    newmask = (mask | (1 << i)) if r.must_use > 1 else 1
                    first_load = fixed - r.warmup if not lap and fixed is not None else None
                    capacity = first_load if first_load is not None else r.capacity - (0 if lap else r.warmup)
                    cap = int((capacity - reserve + EPS) / r.burn)
                    hi = min(cap, life[i] - old, limit, remaining)
                    lo = max(1, remaining - (max_stops - stops)*max_leg)
                    if newmask.bit_count() + max_stops - stops < r.must_use:
                        continue
                    for length in range(lo, hi+1):
                        end = lap + length
                        if end == r.laps and (stops < r.minimum or newmask.bit_count() < r.must_use):
                            continue
                        target = length*r.burn + reserve
                        if not lap:
                            start_l = first_load if first_load is not None else (target if r.refuel else r.laps*r.burn + reserve)
                            service = 0.
                        else:
                            start_l = max(left, target) if r.refuel else left
                            add = start_l-left
                            if not fresh and add <= EPS and stops > r.minimum:
                                continue
                            service = r.service_time(add, fresh)
                        if start_l > capacity + EPS:
                            continue
                        cost = total + service + stint_time(r, tyre, old, length, start_l)
                        score = (cost, balance + length**2)
                        if end == r.laps:
                            if best is None or score < best[:2]:
                                best = (*score, history+((length, i, fresh),))
                        else:
                            state = (end, i, old+length, newmask)
                            if fresh_only:
                                state = (end, -1, 0, newmask)
                            if state not in next_states or score < next_states[state][:2]:
                                next_states[state] = (*score, history+((length, i, fresh),))
            if best:
                plan = simulate(r, compounds, best[2], fixed, reserve)
                if plan:
                    key = (plan.stops, tuple((s.compound.name, s.new, round(s.start, 3)) for s in plan.legs))
                    results[key] = plan
            if not next_states:
                break
            frontier = next_states
    if not results:
        raise ValueError("Нет выполнимых планов. Проверь длину отрезка, лимит питов, остаток шин и обязательные составы.")
    # For a fixed pit count and start volume, also compare plausible one-lap
    # undercuts/overcuts. They are revalidated against every race rule.
    ordered = lambda p: (round(p.total, 6), -p.minimum_fuel, -p.worst, len(p.stops))
    best = min(results.values(), key=ordered)
    if best.stops and (len(results) == 1 or r.minimum == r.maximum):
        for i in range(len(best.stops)):
            for change in (-1, 1):
                legs = [(leg.length, compounds.index(leg.compound), leg.new) for leg in best.legs]
                for n, delta in ((i, change), (i+1, -change)):
                    length, idx, new = legs[n]
                    legs[n] = (length+delta, idx, new)
                trial = simulate(r, compounds, legs)
                if trial:
                    key = (trial.stops, tuple((s.compound.name, s.new, round(s.start, 3)) for s in trial.legs))
                    results[key] = trial
    return sorted(results.values(), key=ordered)


def advice(plans, tolerance):
    first = plans[0]
    nearby = [p for p in plans if p.total-first.total <= tolerance + EPS]
    safe = max(nearby, key=lambda p: (p.worst, p.minimum_fuel, -p.total))
    rival = next((p for p in plans if len(p.stops) != len(first.stops)), None)
    if rival is None and len(plans)>1:
        rival = plans[1]
    sentences = []
    if not rival:
        sentences.append("В выбранных ограничениях найден один вариант. Проверь запас на финише.")
    else:
        gap = rival.total - first.total
        running = first.total-first.service - (rival.total-rival.service)
        pit_gain = rival.service - first.service
        if gap <= EPS:
            sentences.append("По времени паритет. Сравни остаток шин и топлива.")
        elif pit_gain > EPS:
            sentences.append(f"№1 экономит в боксах {pit_gain:.1f} с. "
                             + (f"На трассе уступает {running:.1f} с." if running > EPS else
                                f"На трассе выигрывает ещё {-running:.1f} с." if running < -EPS else
                                "Темп на трассе одинаковый."))
        else:
            sentences.append(f"№1 быстрее на трассе на {-running:.1f} с. "
                             + (f"В боксах теряет дополнительно {-pit_gain:.1f} с." if pit_gain < -EPS else
                                "Время в боксах одинаковое."))
        long, short = sorted((first, rival), key=lambda p: len(p.stops), reverse=True)
        if len(long.stops) != len(short.stops):
            extra = long.service-short.service
            distance = long.legs[-1].last
            if extra > EPS:
                sentences.append(f"№{plans.index(long)+1} против №{plans.index(short)+1}: "
                                 f"дополнительные потери {extra:.1f} с окупятся при выигрыше {extra/distance:.3f} с/кр. "
                                 f"в среднем за гонку или {extra/long.legs[-1].length:.2f} с/кр. только на последнем отрезке.")
            elif extra < -EPS:
                sentences.append("Дополнительные остановки компенсируются более коротким обслуживанием.")
        if gap > EPS:
            sentences.append(f"Переходи на №{plans.index(rival)+1}, если трафик или деградация добавят №1 более {gap:.1f} с по сравнению с запасным.")
    if tolerance > 0 and len(nearby) > 1:
        sentences.append(f"В пределах ±{tolerance:.1f} с от лидера — {len(nearby)}.")
        if safe is first and all(abs(p.worst-safe.worst) < .05 and abs(p.minimum_fuel-safe.minimum_fuel) < .01
                                 for p in nearby):
            sentences.append("По минимальному остатку шин и топлива эти планы равны.")
        else:
            sentences.append(f"По запасу шин, затем топлива предпочтителен №{plans.index(safe)+1}: "
                             f"шины ≥ {safe.worst:.1f}%, топливо ≥ {safe.minimum_fuel:.2f} л.")
    return " ".join(sentences), safe





def numeric(value, title):
    value = str(value).strip().replace(",", ".")
    if not value:
        raise ValueError(f"Нужно заполнить поле «{title}».")
    try:
        sections = value.split(":")
        if len(sections) == 2 and title.startswith("Темп"):
            minutes, seconds_part = int(sections[0]), float(sections[1])
            if minutes < 0 or not 0 <= seconds_part < 60:
                raise ValueError
            result = 60 * minutes + seconds_part
        else:
            result = float(value)
        if not math.isfinite(result):
            raise ValueError
        return result
    except (ValueError, OverflowError):
        raise ValueError(f"«{title}»: укажи число.") from None


def read_race(inputs, rows):
    """No implicit guesses for mandatory data. Zero means an explicit assumption."""
    def value(key, label, *, optional=None, integer=False):
        if not str(inputs.get(key, "")).strip() and optional is not None:
            return optional
        x = numeric(inputs.get(key, ""), label)
        if integer and not x.is_integer():
            raise ValueError(f"«{label}»: нужно целое число.")
        return int(x) if integer else x

    mode = inputs.get("service", "fixed")
    change = inputs.get("change", "optional")
    refuel = inputs.get("refuel", True)
    low = value("minimum", "Минимум питов", integer=True)
    high = value("maximum", "Максимум питов", integer=True)
    race = Race(laps=value("laps", "Круги гонки", integer=True),
                burn=value("burn", "Расход, л/кр."), capacity=value("capacity", "Бак, л"),
                reserve=value("reserve", "Резерв, л"),
                pit=value("pit", "Потеря на пит-стопе, с", optional=0 if high == 0 else None),
                start=value("start", "Старт, л") if str(inputs.get("start", "")).strip() else None,
                warmup=value("warmup", "Прогрев, л"),
                minimum=low, maximum=high, must_use=value("must_use", "Минимум составов", integer=True),
                min_rubber=value("min_rubber", "Минимальный остаток шин, %"),
                refuel=refuel, change=change, service=mode,
                rate=value("rate", "Скорость заправки, л/с") if high and mode != "fixed" and refuel else 0,
                tyre_time=value("tyre_time", "Смена шин, с") if high and mode != "fixed" and change != "never" else 0,
                weight=value("weight", "Масса топлива, с/10 л", optional=0),
                max_stint=value("max_stint", "Максимум кругов подряд", integer=True)
                          if str(inputs.get("max_stint", "")).strip() else None)
    compounds = []
    for name, pace, fade, *wear in rows:
        if not name.strip():
            raise ValueError("Укажи название состава.")
        compounds.append(Compound(name.strip(), numeric(pace, f"Темп · {name}"),
                         tuple(numeric(x, f"Износ {k} · {name}") for k, x in zip(WHEELS, wear)),
                         numeric(fade, f"Потеря темпа на круге · {name}")))
    tolerance = value("tolerance", "Погрешность гонки, с", optional=0)
    if not 0 <= tolerance <= 3600:
        raise ValueError("Укажи погрешность в секундах от 0 до 3600.")
    race.validate(compounds)
    return race, tuple(compounds), tolerance


# iRacing exposes the last inspected tread, not a live wear reading.
IR_CORNERS = ("LF","RF","LR","RR")


def ir_stint_rate(distance, start, end):
    """Fraction of tread consumed per lap. Never train on an unchanged pit snapshot."""
    if not real(distance, 3, 250) or len(start)!=4 or len(end)!=4:
        return
    if not all(real(v,.01,1) for v in (*start,*end)):
        return
    rates = tuple((a-b)/distance for a,b in zip(start,end))
    if min(rates)>0 and max(rates)<.08:
        return rates


def ir_wear_identity(frame, car):
    return (car.get("model"),frame.get("track_id"),frame.get("track_config",""),
            round(frame.get("track_len") or 0),car.get("ir_compound") if car.get("ir_compound") is not None else -1)


@lru_cache(maxsize=256)
def _tread_points(path, size, modified, key):
    # File size and nanosecond mtime invalidate recordings still being written.
    return ibt_record(path,tread_key=key)


def ir_ibt_rates(folder, key):
    """Read pit snapshots within a file and across contiguous SDK recordings."""
    out = []
    last = None
    for p in sorted(folder.glob("*.ibt"),key=lambda x:x.stem[-19:])[-200:]:
        stamp = re.search(r"(\d{4}-\d\d-\d\d \d\d-\d\d-\d\d)$",p.stem)
        if not stamp:
            continue
        try:
            wall = datetime.strptime(stamp[1],"%Y-%m-%d %H-%M-%S").timestamp()
            st = p.stat()
            points = _tread_points(p,st.st_size,st.st_mtime_ns,key)
            if not points:
                continue
            for point in points:
                t,d,wear,sets,session,incidents,pit = point
                if last:
                    clock,old = last
                    t0,d0,w0,s0,sid0,i0,_ = old
                    # Offline sessions can all have ID 0. Require both clocks to agree.
                    if (pit and session==sid0 and sets==s0 and 0<=incidents-i0<=4
                            and t>t0 and abs((wall+t-points[0][0]-clock)-(t-t0))<8):
                        rate = ir_stint_rate(d-d0,w0,wear)
                        if rate:
                            out.append(rate)
                last = wall+t-points[0][0],point
        except (ValueError,TypeError,OSError,IndexError,KeyError,OverflowError,ArithmeticError):
            last = None
    return out


def ir_rate_summary(rates):
    # Avoid double-counting a stint seen in both live logging and IBT.
    unique = {}
    for rate in rates:
        if len(rate)==4 and all(real(x,.00001,.08) for x in rate):
            unique[tuple(round(x,5) for x in rate)] = rate
    sample = list(unique.values())[-24:]
    if not sample:
        return None,0
    return tuple(stat.median(col) for col in zip(*sample)),len(sample)


def ir_practice_history(folder, key, driver):
    """Recent completed IBT only. Never read a live simulator buffer on the UI thread."""
    from yassno_coach import Trace
    reference = None
    for path in sorted(folder.glob("*.ibt"),key=lambda p:p.stem[-19:],reverse=True)[:12]:
        rows = {}
        def sample(lap,pos,tm,get):
            if get("PlayerTireCompound",-1)!=key[-1] or not real(pos,0,1):
                return
            speed = get("Speed")
            if reference is None and not get("OnPitRoad") and 5<speed<155:
                trace = rows.setdefault(lap,[])
                if not trace or pos*key[3]>trace[-1][0]:
                    trace.append((pos*key[3],tm,speed*3.6,get("Throttle"),get("Brake"),0,0))
        try:
            record = ibt_record(path,sample=sample,practice_key=(key,driver))
            if record and reference is None:
                for lap in sorted(record["laps"],key=lambda l:l["time"]):
                    trace = rows.get(lap["lap"],[])
                    if (not lap["invalid"] and len(trace)>80 and trace[0][0]<35 and trace[-1][0]>key[3]-35
                            and abs(trace[-1][1]-trace[0][1]-lap["time"])<.5
                            and all(b[1]-a[1]<.35 for a,b in zip(trace,trace[1:]))):
                        reference = Trace(trace)
                        break
        except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError):
            continue
        if reference:
            break
    return reference


class IrTyreLoad:
    """Extra equivalent laps per wheel. Heuristic severity, not measured slip."""
    def __init__(self):
        self.extra = [0.]*4
        self.ratios = {}
        self.pause()

    def pause(self):
        self.clock = self.gear = None
        self.held = {}
        self.spinning = False

    def sustained(self,key,value,dt,delay):
        if value<=0:
            self.held.pop(key,None)
            return 0.
        elapsed = self.held.get(key,0.)+dt
        self.held[key] = elapsed
        return value*min(1.,max(0.,elapsed-delay)/dt)

    def drivetrain(self,inp,v,dt):
        # Learn RPM per m/s separately in each gear, only while coupled.
        gear,rpm = inp.get("gear"),inp.get("rpm")
        if (not real(gear,1,12) or not real(rpm,600,25000) or v<10
                or not real(inp.get("clu"),0,.03) or inp.get("limiter")):
            self.gear = None
            return 0.
        if gear!=self.gear:
            self.gear,self.engaged = gear,0.
        self.engaged += dt
        if self.engaged<.4:
            return 0.
        ratio = rpm/v
        samples = self.ratios.setdefault(gear,[])
        if inp.get("brk",0)<.03 and not inp.get("abs"):
            if len(samples)<9 and samples and abs(ratio/samples[-1]-1)>=.05:
                samples.clear()
            if len(samples)<9:
                samples.append(ratio)
            elif abs(ratio/stat.median(samples)-1)<.04:
                samples.pop(0)
                samples.append(ratio)
        if len(samples)<9:
            return 0.
        return ratio/stat.median(samples)-1

    def update(self,frame,me,length):
        motion = frame.get("motion") or {}
        inp = frame.get("inputs") or {}
        now = frame.get("elapsed")
        v = me.get("speed")
        if (not real(now) or not real(v,4,150) or not inp or me.get("garage") or me.get("in_pits")
                or frame.get("in_realtime") is False or frame.get("teammate_driving")):
            self.pause()
            return
        if now==self.clock:
            return
        if self.clock is None or not 0<now-self.clock<=.5:
            self.pause()
            self.clock = now
            return
        dt,self.clock = now-self.clock,now
        accel = frame.get("bobble_accel") or ()
        lat,long = (a if real(a,-60,60) else 0. for a in (tuple(accel)+(0.,0.))[:2])
        brk,thr = inp.get("brk") or 0.,inp.get("thr") or 0.
        front = rear = spin = 0.
        forward,side,yaw = (motion.get(k) for k in ("forward","side","yaw"))
        if all(real(a,-160,160) for a in (forward,side,yaw)):
            angle = abs(math.atan2(side,forward))
            if angle>.55 and abs(yaw)>.6 and forward>0:
                self.spinning = True
            if angle<.22:
                self.spinning = False
            if self.spinning or (angle>.55 and abs(yaw)>.6 and inp.get("gear",0)>0):
                spin = min(1.,abs(side)/v+.3*abs(yaw))
            elif forward>10 and angle<.55:
                # Rear slip at the axle. Understeer requires a large steering
                # demand with little yaw response under lateral load.
                rear = min(1.,max(0.,(abs(side-1.3*yaw)/forward-.095)*5))
                steer = inp.get("steer") or 0.
                if real(inp.get("range"),60,1800) and abs(lat)>5 and abs(yaw)>.05 and steer*yaw<0:
                    demand = abs(steer)*math.radians(inp["range"]*.5)
                    front = min(1.,max(0.,(demand-42*abs(yaw)/forward-.65)*.85))
        else:
            self.spinning = False
        front = self.sustained("front",front,dt,.25)
        rear = self.sustained("rear",rear,dt,.16)
        spin = self.sustained("spin",spin,dt,.10)
        hard = min(1.,max(0.,(math.hypot(lat,long)-15.)/10))
        hard = self.sustained("hard",hard,dt,.2)
        speeds = me.get("ir_wheel_speed") or ()
        coupled = self.drivetrain(inp,v,dt) if not spin and not speeds else 0.
        if spin:
            self.gear = None
        # Only attribute driveline slip to a known driven axle.
        rear_drive = "ferrari 296 gt3" in (me.get("model") or "").lower()
        for i in range(4):
            slip = 0.
            direct = len(speeds)==4 and real(speeds[i],0,200)
            if not spin and v>8:
                if direct:
                    slip = speeds[i]/v-1
                elif rear_drive and i>=2:
                    slip = coupled
            skid = self.sustained(i, min(1.,max(0.,(-slip-.32)*2)) if brk>.2 else 0.,dt,.11 if direct else .25)
            drive = self.sustained(i+4,min(1.,max(0.,(slip-.13)*3)) if thr>.55 and brk<.05 else 0.,dt,.18 if direct else .38)
            corner = front if i<2 else rear
            load = 1+max(-.25,min(.25,lat/65))*(1 if i%2 else -1)
            severity = max(12*spin, 7*skid, 4*drive, 3*corner*load,
                           .28*hard*load*(1.3 if (long<0)==(i<2) else .7))
            self.extra[i] += severity*v*dt/length


class IrTread:
    """One session at a time. Disk I/O is outside the overlay render loop."""
    def __init__(self,stats,folder=None):
        self.stats = Path(stats)/"tyre-history"
        self.folder = Path(folder) if folder else Path.home()/"Documents"/"iRacing"/"telemetry"
        self.session = None
        self.progress = None
        self.reader = None
        self.reference = None

    def begin(self,key,session,driver=None):
        self.reference = None
        import hashlib,threading
        self.session = session
        self.progress = self.snapshot = self.sets = self.anchor = None
        self.base = [None]*4
        self.at = [0.]*4
        self.load = IrTyreLoad()
        self.changed = set()
        self.fresh = set()
        self.odometer = [None]*4
        self.was_pit = False
        self.distance = 0.
        self.local = []
        self.calibrated = ()
        self.table = ()
        self.filename = self.stats/(hashlib.sha256(json.dumps(key).encode()).hexdigest()+".json")
        filename = self.filename
        def read():
            try:
                saved = json.loads(filename.read_text("utf8"))
                if not isinstance(saved,list):
                    saved = []
            except (OSError,ValueError):
                saved = []
            if driver:
                try:
                    ref = ir_practice_history(self.folder,key,driver)
                    if session==self.session:
                        self.reference = ref
                except (OSError,ValueError,TypeError):
                    pass
            try:
                table = ir_ibt_rates(self.folder,key)
            except OSError:
                table = []
            if session==self.session:
                self.calibrated = tuple(row["adjusted"] for row in saved if isinstance(row,dict)
                                        and isinstance(row.get("adjusted"),list) and len(row["adjusted"])==4
                                        and all(real(x,.00001,.08) for x in row["adjusted"]))
                # A completed IBT may contain the same stint. Prefer its normalized live sample.
                measured = {tuple(round(x,5) for x in row["raw"]) for row in saved
                            if isinstance(row,dict) and isinstance(row.get("raw"),list)
                            and len(row["raw"])==4 and all(real(x,0,.08) for x in row["raw"])}
                self.table = tuple(row for row in saved+table if isinstance(row,(tuple,list))
                                   and len(row)==4 and all(real(x,0,.08) for x in row)
                                   and tuple(round(x,5) for x in row) not in measured)
        self.reader = threading.Thread(target=read,daemon=True,name="iRacing-tyre-history")
        self.reader.start()

    def remember(self,rate):
        import threading
        # The pit reports actual tread consumption including all sliding. Divide
        # by weighted distance so the same sliding is not charged a second time.
        laps = self.distance-self.anchor[0]
        adjusted = tuple(r*laps/(laps+extra) for r,extra in zip(rate,self.load.extra))
        self.local.append(adjusted)
        filename,reader = self.filename,self.reader
        def write():
            if reader:
                reader.join()
            try:
                filename.parent.mkdir(parents=True,exist_ok=True)
                try:
                    rows = json.loads(filename.read_text("utf8"))
                except (OSError,ValueError):
                    rows = []
                if not isinstance(rows,list):
                    rows = []
                tmp = filename.with_suffix(".tmp")
                tmp.write_text(json.dumps(rows[-39:]+[dict(raw=rate,adjusted=adjusted)]),"utf8")
                tmp.replace(filename)
            except OSError:
                pass
        self.writer = threading.Thread(target=write,daemon=True,name="iRacing-tyre-log")
        self.writer.start()

    def update(self,frame,me):
        self.available = False
        key = ir_wear_identity(frame,me)
        sets = me.get("ir_sets")
        if not key[0] or not key[1] or key[3]<300:
            return
        session = (key,frame.get("session_start"),frame.get("kind"),me.get("key"))
        if self.session!=session:
            self.begin(key,session,me.get("driver"))
        incidents = me.get("ir_incidents",0)
        if any(not wheel.get("wear_known",True) for wheel in me.get("wheels") or () if wheel):
            return
        raw = me.get("tyre_wear") or ()
        if len(raw)!=4 or not all(real(v,.01,1) for v in raw):
            return
        raw = tuple(raw)
        pit = me.get("garage") or me.get("in_pits")
        progress = (me.get("laps") or 0)+min(1,max(0,(me.get("lap_dist") or 0)/key[3]))
        # iRacing TEST can keep TiresUsed fixed and report wear of the removed tyres.
        # Wheel odometers are in metres, quantized in 100 m steps in the Ferrari.
        metres = me.get("ir_tyre_m") or ()
        reset = [False]*4
        for i,m in enumerate(metres[:4]):
            if not real(m,0,2e6):
                continue
            old = self.odometer[i]
            reset[i] = old is not None and old>m and (m==0 or ((pit or self.was_pit) and m<=500 and old-m>=500))
            self.odometer[i] = m
        if self.progress is None:
            # Mid-stint attachment without a known tyre age must not invent fresh tyres.
            first = frame.get("kind")=="RACE" and not me.get("pitstops") and sets and max(sets)<=1
            if first or pit or progress<.15:
                self.base = list(raw)
                if first and not pit and (me.get("laps") or 0)>0:
                    self.distance = progress
            # Reconnect after a stop: tyre age is available even when the change was missed.
            for i,m in enumerate(self.odometer):
                if m is not None and (not pit or m==0):
                    self.base[i] = 1.
                    self.at[i] = self.distance-m/key[3]
                    self.fresh.add(i)
            self.snapshot,self.sets = raw,sets
            if pit or (all(self.base) and progress<.15 and not any(self.odometer)):
                self.anchor = (self.distance,tuple(self.base),incidents)
            elif (all(real(m,0,1000) for m in self.odometer)
                  and max(self.odometer)-min(self.odometer)<=100 and min(raw)>.999):
                # Logging can begin just after leaving the pit lane on a new set.
                self.anchor = (self.distance-stat.mean(self.odometer)/key[3],tuple(self.base),incidents)
        else:
            change = progress-self.progress
            if .95<abs(change)<1.05 and (progress%1<.1 or progress%1>.9):
                change -= round(change)
            if 0<change<.15:
                if not pit or change*key[3]>.001:
                    self.distance += change
            elif change<-.1 or change>=.15:
                self.anchor = None
                self.load = IrTyreLoad()
                if not pit:
                    self.base = [None]*4
                    for i,m in enumerate(metres[:4]):
                        if real(m,0,2e6):
                            self.base[i] = 1.
                            self.at[i] = self.distance-m/key[3]
                            self.fresh.add(i)
            self.load.update(frame,me,key[3])
            replaced = [reset[i] or bool(sets and self.sets and sets[i]>self.sets[i]) for i in range(4)]
            if raw!=self.snapshot or any(replaced):
                if self.anchor and not any(replaced) and pit and 0<=incidents-self.anchor[2]<=4:
                    rate = ir_stint_rate(self.distance-self.anchor[0],self.anchor[1],raw)
                    if rate:
                        self.remember(rate)
                for i in range(4):
                    if replaced[i]:
                        self.changed.add(i)
                        self.fresh.add(i)
                    elif i not in self.changed and raw[i]!=self.snapshot[i] and (pit or i not in self.fresh):
                        self.fresh.discard(i)
                    else:
                        continue
                    self.base[i] = 1. if replaced[i] else raw[i]
                    self.at[i] = self.distance
                    self.load.extra[i] = 0.
                self.anchor = (self.distance,tuple(self.base),incidents) if pit and all(self.base) else None
                self.snapshot = raw
            if sets:
                self.sets = sets
        if not pit:
            self.changed.clear()
        self.was_pit = pit
        self.progress = progress
        self.available = True

    def panel_data(self,frame,me):
        """Project wear only on display copies. A pit-lane flag alone is not a measurement."""
        wheels = me.get("wheels") or ()
        session = (ir_wear_identity(frame,me),frame.get("session_start"),frame.get("kind"),me.get("key"))
        if (len(wheels)!=4 or frame.get("teammate_driving") or session!=self.session
                or not getattr(self,"available",False) or self.snapshot!=tuple(me.get("tyre_wear") or ())
                or self.sets!=me.get("ir_sets")):
            return wheels,None
        estimate = self.estimate()
        if not estimate:
            if self.fresh:
                # Display the starting value separately, never promote it to a live reading.
                wheels = list(wheels)
                for i in self.fresh:
                    if not self.base[i]:
                        continue
                    wheels[i] = dict(wheels[i],wear=1.,wear_known=self.distance==self.at[i])
                    if not wheels[i]["wear_known"]:
                        age = self.odometer[i] or (self.distance-self.at[i])*session[0][3]
                        wheels[i]["wear_start_km"] = round(age/1000,1)
            return wheels,None
        shown = [dict(w,wear=pct/100,wear_estimated=self.distance>self.at[i])
                 for i,(w,pct) in enumerate(zip(wheels,estimate["pct"]))]
        return shown,estimate["rates"]

    def estimate(self):
        if not getattr(self,"available",False) or not all(self.base):
            return
        learned = list(self.calibrated)+self.local
        rates,count = ir_rate_summary(list(self.table)+learned)
        if not count:
            return
        # Blend recent measured stints with the historical median. Bound the
        # influence of any one stint, including outliers after incidents.
        for row in learned[-6:]:
            rates = tuple(.7*r+.3*max(.5*r,min(1.5*r,x)) for r,x in zip(rates,row))
        pct = [100*max(0.,w-(self.distance-at+extra)*r)
               for w,at,r,extra in zip(self.base,self.at,rates,self.load.extra)]
        return dict(pct=pct,rates=[100*r for r in rates],count=count)

class TyreAdvisor:
    """Compare a frozen prediction with the next pit reading, per wheel."""
    def __init__(self, folder):
        self.folder = Path(folder)/"tyre-accuracy"
        self.session = self.report = None
        self.cache = {}

    def begin(self, profile, session):
        import hashlib
        self.session = session
        self.path = self.folder/(hashlib.sha256(json.dumps(profile).encode()).hexdigest()+".json")
        if self.path not in self.cache:
            try:
                rows = json.loads(self.path.read_text("utf8"))
                self.cache[self.path] = [r for r in rows[-12:] if isinstance(r,list) and len(r)==4
                    and all(x is None or real(x,-100,100) for x in r) and any(x is not None for x in r)]
            except (OSError,ValueError,TypeError):
                self.cache[self.path] = []
        self.errors = self.cache[self.path]
        self.anchor = self.raw = self.lap = self.weather = self.predicted = None
        self.pit = self.dirty = True
        self.outlap = None
        self.checked = set()
        self.times = []
        self.called = set()
        self.next_lap = 0

    def record(self, row):
        import threading
        self.errors[:] = (self.errors+[row])[-12:]
        path, data = self.path, json.dumps(self.errors)
        previous = getattr(self,"writer",None)
        def save():
            if previous:
                previous.join()
            try:
                path.parent.mkdir(parents=True,exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(data,"utf8")
                tmp.replace(path)
            except OSError:
                pass
        self.writer = threading.Thread(target=save,daemon=True)
        self.writer.start()

    def update(self, frame, me, rates, count, estimate=None, changed=(), minimum=10, extra=False):
        import yassno_intel as intel
        self.report = self.validation = None
        game = frame.get("game")
        ir = game=="iracing"
        if game not in GAMES or not me or frame.get("teammate_driving") or me.get("garage"):
            self.session = None
            return
        profile = (game,frame.get("track"),*ir_wear_identity(frame,me),me.get("front"),me.get("rear"),
                   me.get("model") or me.get("vehicle") or me.get("class"))
        session = (profile,intel.session_key(frame),me.get("key"))
        lap = me.get("laps")
        if not real(lap):
            return
        if session!=self.session or (self.lap is not None and lap<self.lap):
            self.begin(profile,session)
        wheels = me.get("wheels") or ()
        raw = me.get("tyre_wear") if ir or not wheels else [w.get("wear") for w in wheels]
        if (len(raw or ())!=4 or not all(real(x,0,1) for x in raw)
                or any(not w.get("wear_known",True) for w in wheels)):
            self.dirty = True
            return
        raw = tuple(raw)
        pit = intel.in_lane(me)
        at = intel.progress(me,frame.get("track_len"))
        if not pit:
            self.checked.clear()
        if pit and self.anchor and at is not None and self.raw:
            start, base, trend = self.anchor
            if at-start>=.8:
                forecast = [b-(at-start)*r for b,r in zip(base,trend)]
                if ir and self.predicted and 0<=at-self.predicted[0]<.15:
                    prev,values,slope = self.predicted
                    forecast = [v-(at-prev)*r for v,r in zip(values,slope)]
                row = [round(100*x-forecast[i],2) if i not in self.checked and i not in changed
                       and x<=self.raw[i] and (not ir or x!=self.raw[i]) else None
                       for i,x in enumerate(raw)]
                valid = {i for i,x in enumerate(row) if x is not None}
                if valid:
                    self.checked.update(valid)
                    i = min(valid,key=lambda j:forecast[j])
                    compound = " / ".join(dict.fromkeys(t for t in (me.get("front"),me.get("rear")) if t))
                    self.validation = dict(wheel=i,pred=round(forecast[i],2),actual=round(raw[i]*100,2),
                                           distance=at-start,compound=compound,session=intel.session_key(frame))
                    self.record(row)
        fresh = bool(changed) or (self.raw and any(x>y+.001 for x,y in zip(raw,self.raw)))
        self.raw = raw
        if fresh or (self.pit and not pit):
            self.anchor = None
            self.times.clear()
            if fresh:
                self.called.clear()
            self.outlap = lap
            self.next_lap = max(self.next_lap,lap+1)
        self.pit = pit
        if ir:
            if not estimate:
                self.dirty = True
                return
            rates,count,pct = estimate["rates"],estimate["count"],estimate["pct"]
        else:
            pct = [x*100 for x in raw]
        low = min(pct)
        wet = (frame.get("rain") or 0)>.04
        bad = (pit or intel.caution(frame) or me.get("lap_invalid") or me.get("off_track")
               or me.get("local_yellow") or fresh or wet!=self.weather)
        self.weather = wet
        if not bad and not self.dirty and at is not None:
            length = frame["track_len"]
            for other in frame.get("cars",()):
                if other is me or other.get("player") or intel.in_lane(other):
                    continue
                pos = other.get("lap_dist")
                if real(pos,0,length) and min(abs(pos-me["lap_dist"]),length-abs(pos-me["lap_dist"]))<65:
                    bad = True
                    break
        if lap!=self.lap:
            last = me.get("last")
            if not bad and not self.dirty and self.lap==lap-1 and real(last,15,1800):
                self.times = (self.times+[(last,low)])[-6:]
            else:
                self.times.clear()
            self.lap,self.dirty = lap,False
        self.dirty |= bool(bad or lap==self.outlap)
        if not count or not rates or len(rates)!=4 or not all(real(r,0,8) for r in rates) or max(rates)<=0:
            return
        if not pit and at is not None and self.anchor is None:
            self.anchor = at,tuple(pct),tuple(rates)
        if ir and at is not None and not self.checked:
            self.predicted = at,tuple(pct),tuple(rates)
        if count<2:
            return
        errors = [max(abs(x) for x in row if x is not None) for row in self.errors]
        err = stat.mean(errors) if errors else None
        grade = "низкая" if count<3 or (err is not None and err>7) else (
            "высокая" if count>=5 and len(errors)>=3 and err<=3 else "средняя")
        limit = minimum if real(minimum,0,100) else 10
        finish = cue = fade = None
        note = "Собираю данные" if grade=="низкая" else "Слежу за износом"
        if frame.get("kind")=="RACE" and at is not None:
            total = intel.finish_lap(frame,me,median([t for t,w in self.times]) or me.get("last"))
            if total and total>at:
                left = total-at+int(extra and not 0<(frame.get("max_laps") or 0)<100000)
                finish = max(0,min(w-left*r for w,r in zip(pct,rates)))
                margin = max(3,err or 5)
                if grade!="низкая":
                    if finish<limit-margin or (finish==0 and limit>0):
                        cue,note = "change","Планируй замену"
                    elif finish>limit+margin and low>25:
                        note = "Доедем с запасом"
                        if left<=6:
                            cue = "keep"
                    else:
                        note = "Запас под вопросом"
        if len(self.times)==6 and not self.dirty:
            times = [t for t,w in self.times]
            base = stat.median(times[:3])
            if (self.times[0][1]-low>=3 and max(times)<1.04*min(times)
                    and min(times[-2:])>base*1.006 and max(times[:3])-min(times[:3])<base*.01):
                fade = stat.mean(times[-2:])-base
        if not cue and grade!="низкая" and not self.dirty and lap>=3 and low>10:
            front,rear = stat.mean(rates[:2]),stat.mean(rates[2:])
            if fade:
                cue,note = "fade",f"Потеря ≈{fade:.1f} с/кр."
            elif max(front,rear)>1.35*min(front,rear)+.12:
                cue = "front_loss" if front>rear else "rear_loss"
                note = "Береги передние" if front>rear else "Береги задние"
        self.report = dict(pct=pct,finish=finish,grade=grade,error=err,note=note,fade=fade,
                           cue=None if pit or bad or me.get("finish") or frame.get("kind")=="QUALIFYING" else cue,lap=lap)
        return self.report

    def next_call(self):
        r = self.report
        if r and r["cue"] and r["cue"] not in self.called and r["lap"]>=self.next_lap:
            return "tyres."+r["cue"]

    def spoken(self):
        self.called.add(self.report["cue"])
        self.next_lap = self.report["lap"]+3

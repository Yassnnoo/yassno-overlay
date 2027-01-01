#!/usr/bin/env python3
"""
Standings Overlay (v5) — таблица результатов поверх Le Mans Ultimate и rFactor 2.

Игра определяется сама. Данные читаются напрямую из разделяемой памяти:
  • Le Mans Ultimate — раздел LMU_Data, ничего ставить не нужно;
  • rFactor 2 — нужен плагин rF2SharedMemoryMapPlugin (rFactor2SharedMemoryMapPlugin64.dll),
    в rF2 колонка «Энергия» (VE) скрыта — её там нет.
Ничего больше устанавливать не нужно — только Python (Pillow по желанию, для логотипов).

Показывает: позицию и сколько отыграно, логотип марки, номер, шины, пилота,
отставание от машины впереди и от лидера (в классе или в общем зачёте), лучший
и последний круг, топливо (л), виртуальную энергию (VE), штрафы и статус пита.
В практике и квалификации таблица сама сортируется по лучшему кругу.

Запуск:     python yassno_overlay.py
Параметры:  --rows 12     сколько строк показывать
            --font 13     размер шрифта
            --alpha 0.94  прозрачность (0.3 ... 1.0)
            --hz 60       как часто читать память игры
            --game auto   auto / lmu / rf2 / iracing — какую игру читать (по умолчанию определяется сама)
            --logos DIR   папка с логотипами марок (png)
            --unlock      запустить в режиме перемещения
            --demo        показать тестовую гонку без игры (вместе с --game rf2 — вид для rFactor 2)
            --diagnose    напечатать, что видно в памяти игры, и выйти

Оверлей по умолчанию ЗАКРЕПЛЁН: мышь проходит сквозь него прямо в игру.
В гараже (машина стоит в боксе) он полностью прозрачный.

Горячие клавиши (работают поверх игры):
    Ctrl+Shift+L  — режим перемещения вкл/выкл (тяните мышью)
    Ctrl+Shift+R  — вернуть все окна на экран (если какое-то оказалось за краем)
    Ctrl+Shift+Q  — выйти из оверлея
    Ctrl+Shift+H  — спрятать / показать весь оверлей
    Ctrl+Shift+T  — следующий вид тайминга (таблица / компактная / бегущая строка)
    Ctrl+Shift+M  — следующий вид карты (полная / линейная / местная)
    Ctrl+Shift+D  — вид дельты (полная / полоска)
    Ctrl+Shift+Y  — вид шин (подробная / компактная / износ)
Нужен режим игры «Окно без рамки» (Borderless) или «В окне».
"""
APP_VERSION = "5.1.0"
import argparse
import bisect
import collections
from functools import lru_cache
import ctypes
import gzip
import json
import math
import os
import re
import struct
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import yassno_bobble as bobble
import yassno_settings as settings
import yassno_intel as intel
import yassno_radio as radio
from yassno_ets2 import joy_state
from yassno_driver_tags import driver_identity, tag_badge, tag_kind
from yassno_tyre_panel import DEMO_WEAR, brake_color, draw_tyre_wear, draw_tyre_zones, tread_label, draw_ir_tread
from yassno_native_map import NativeMap, RENDERER_FILE, install_renderer
from yassno_move import MOVE_BLUE, MOVE_ACTIVE, MOVE_DONE, draw_move_cover
try:
    from PIL import Image, ImageChops, ImageDraw, ImageTk
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE_GAME = "overlay"
PROFILE = False                                         # --profile: замер времени кадра по окнам (PerfProbe)
CFG_PATH = os.path.join(HERE, "yassno_overlay.json")
CFG_VERSION = 4
CLOCK_GAIN = 0.05          # насколько мягко часы подстраиваются под игру

# Чтение игр вынесено в yassno_readers.py; подтягиваем все его имена (включая служебные с «_»)
import yassno_readers as _readers
globals().update({k: v for k, v in vars(_readers).items() if not (k.startswith("__") and k.endswith("__"))})


# =========================================================================
# 2. Общие данные и ровные часы
# =========================================================================
state = {"frame": None, "frame_ts": 0.0, "ok": False, "err": "", "ver": 0, "changes": [], "history": collections.deque(maxlen=4000),
         "clock": {"off": None, "last_et": None, "last_change": 0.0, "session": None}}
lock = threading.Lock()


def next_frame_delay(previous, started, ended):
    """Целимся в 60 Гц по одному расписанию, без накопления округлений таймера."""
    deadline = (previous if previous is not None else started) + 1 / 60
    if deadline <= ended:
        deadline = ended + 0.001
    return deadline, max(1, round((deadline - ended) * 1000))


def sync_clock(et, session_id):
    """Ровные локальные часы игрового времени: не прыгаем за каждым значением игры,
    а мягко подтягиваем свои часы к нему (вызывать под lock)."""
    if not isinstance(et, (int, float)):
        return
    c, m = state["clock"], time.monotonic()
    if c["session"] != session_id:
        c["off"], c["last_et"], c["session"] = None, None, session_id
    meas = et - m
    if c["off"] is None or abs(meas - c["off"]) > 3.0:      # старт или скачок
        c["off"] = meas
    else:
        c["off"] += CLOCK_GAIN * (meas - c["off"])
    if et != c["last_et"]:
        c["last_et"], c["last_change"] = et, m


def game_now():
    """Текущее игровое время; если оно перестало идти (пауза) — стоим."""
    with lock:
        c = state["clock"]
        if c["off"] is None:
            return None
        m = time.monotonic()
        if m - c["last_change"] > 2.5:
            return c["last_et"]
        return m + c["off"]


def poller(stop, hz, source=None, game="auto"):
    import yassno_debrief as db
    weekend = db.WeekendTracker()
    reader = None if source else AutoReader(game)
    interval = 1.0 / max(1.0, min(60.0, hz))
    last_seq, last_err, was_ok = None, "", False
    rf2_yellows = Rf2YellowLocations()
    pit_exit = PitExitProgress(os.path.join(MAP_DIR, "pit", "exits.json"))
    lap_records = LapRecordBook(os.path.join(HERE, "lap-records.json"), STATS_DIR)
    while not stop.is_set():
        wait = interval
        try:
            frame = source() if source else reader.read()
            seq = (frame.get("game"), frame.get("_seq", state["ver"]))
            if seq != last_seq:
                try:
                    frame["weekend"] = weekend.observe(frame,time.monotonic())
                except (KeyError,TypeError,ValueError,AttributeError,OverflowError) as exc:
                    weekend = db.WeekendTracker()
                    if race_log:
                        race_log.error("этапов",exc)
                frame["pit_exit_progress"] = pit_exit.update(frame)
                frame["lap_record"] = lap_records.update(frame)
            now = time.time()
            if not was_ok:
                print("Подключено к", GAME_NAMES.get(frame.get("game"), "Le Mans Ultimate"), ":",
                      frame["track"] or "—", "|", frame["label"], "|", len(frame["cars"]), "машин")
                was_ok = True
            with lock:
                if seq != last_seq:                       # данные реально изменились
                    last_seq = seq
                    state["changes"].append(now)
                    frame["yellow_incidents"] = yellow_incidents(frame)
                    if frame.get("game") == "rf2":
                        frame["yellow_locations"] = rf2_yellows.update(frame)
                    else:
                        rf2_yellows.reset()
                    try:
                        ir_svg_apply(frame)
                        mapper.update(frame)
                    except Exception:
                        pass                                      # карта не должна ронять чтение данных
                    inp = frame.get("inputs")
                    if inp:
                        state["history"].append((time.monotonic(), inp["thr"], inp["brk"], inp["clu"], inp["abs"], inp["steer"]))
                    while state["changes"] and now - state["changes"][0] > 2.0:
                        state["changes"].pop(0)
                else:
                    frame["yellow_incidents"] = state["frame"]["yellow_incidents"]
                    frame["pit_exit_progress"] = state["frame"]["pit_exit_progress"]
                    frame["lap_record"] = state["frame"]["lap_record"]
                    if frame.get("game") == "rf2":
                        frame["yellow_locations"] = state["frame"]["yellow_locations"]
                state.update(frame=frame, frame_ts=now, ok=True, err="")
                et, pe = frame["elapsed"], frame.get("player_elapsed")
                if pe and abs(pe - et) < 2.0:       # телеметрия обновляется чаще; берём её, если она в ногу
                    et = max(et, pe)
                sync_clock(et, frame["session_start"])
                state["ver"] += 1
        except Exception as e:                      # игра закрыта / сессия не загружена
            if reader:
                reader.close()
            msg = f"{type(e).__name__}: {e}"[:140]
            if msg != last_err:
                print("Нет данных от игры:", msg)
                last_err = msg
            weekend = db.WeekendTracker()
            was_ok = False
            last_seq = None
            rf2_yellows.reset()
            pit_exit.reset_pass()
            with lock:
                state.update(ok=False, err=str(e)[:90])
                state["ver"] += 1
            wait = 1.0
        stop.wait(wait)


# =========================================================================
# 3. Расчёт таблицы: порядок, классы, отставания
# =========================================================================
def order_cars(cars, timed):
    if timed:      # практика/квалификация: по лучшему кругу, без времени — в конец
        return sorted(cars, key=lambda c: (c["best"] <= 0, c["best"] if c["best"] > 0 else 0.0,
                                           c["place"] or 999, c["key"]))
    return sorted(cars, key=lambda c: (c["place"] <= 0, c["place"], -c["laps"], c["key"]))


def taggable_drivers(cars):
    """Сопоставляем пилота по аккаунту или, если игра его не передала, по имени без дублей."""
    entries = {}
    duplicates = set()
    for car in cars:
        key, name = driver_identity(car["driver"], car.get("driver_id"))
        if not key or car["cls"] == "PACE":
            continue
        if key in entries:
            duplicates.add(key)
        else:
            entries[key] = (car, name)
    for key in duplicates:
        del entries[key]
    return entries


def standings_tags(frame, cfg):
    saved = cfg.get("driver_tags")
    if not frame or not isinstance(saved, dict) or not saved:
        return {}
    result = {}
    names = collections.Counter(driver_identity(car["driver"])[0] for car in frame["cars"])
    for key, (car, name) in taggable_drivers(frame["cars"]).items():
        entry = saved.get(key)
        name_key, _ = driver_identity(name)
        if entry is None and names[name_key] == 1:
            entry = saved.get(name_key)
        if isinstance(entry, dict) and isinstance(entry.get("tag"), str) and entry["tag"].strip():
            result[car["key"]] = tag_badge(entry["tag"][:12].strip(), tag_kind(entry))
    return result


INCIDENT_YELLOW = "#ffca3a"
MAP_PLAYER = "#22c55e"


def yellow_incidents(frame):
    """Медленные машины за пределами трассы в зоне действующего локального флага."""
    if frame.get("game_phase") not in (5, 6):
        return {}
    sectors = frame.get("yellow_sectors", ())
    length = frame.get("track_len", 0.0)
    if length < 500:
        return {}
    cars = frame["cars"]
    flagged = [c["lap_dist"] for c in cars if c.get("local_yellow") and not c["in_pits"]
               and not c["garage"] and not c["finish"] and 0 <= c["lap_dist"] <= length]
    if not sectors and not flagged:
        return {}
    incidents = {}
    for car in cars:
        speed, distance = car.get("incident_speed"), car["lap_dist"]
        if (not car.get("off_track") or speed is None or not 0 <= speed <= 15
                or not 0 <= distance <= length or car["in_pits"] or car["garage"]
                or car["finish"] or car["cls"] == "PACE"):
            continue
        if car["sector"] in sectors or any(abs((distance - d + length / 2) % length - length / 2) <= 350 for d in flagged):
            incidents[car["key"]] = (distance / length, car["sector"])
    return incidents


class Rf2YellowLocations:
    """Храним последнее известное место вылета, пока его сектор под жёлтым."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.session = None
        self.locations = {}
        self.estimated = {}

    def update(self, frame):
        session = (frame["track"], frame["session_start"])
        if session != self.session:
            self.reset()
            self.session = session
        active = frame.get("yellow_sectors", ()) if frame["game_phase"] in (5, 6) else ()
        locations = {key: data for key, data in self.locations.items() if data[1] in active}
        locations.update(frame["yellow_incidents"])
        length = frame.get("track_len", 0.0)
        located = {sector for _, sector in locations.values()}
        estimated = {key: data for key, data in self.estimated.items()
                     if data[1] in active and data[1] not in located}
        if active and length >= 500:
            located.update(sector for _, sector in estimated.values())
            for sector in active:
                if sector in located:
                    continue
                stopped = [
                    car for car in frame["cars"]
                    if car["sector"] == sector and not car["in_pits"] and not car["garage"]
                    and not car["finish"] and car["cls"] != "PACE"
                    and car["pos"] != (0.0, 0.0) and 0 <= car["lap_dist"] <= length
                    and car.get("incident_speed") is not None and 0 <= car["incident_speed"] <= 2.5
                ]
                if len(stopped) == 1:
                    car = stopped[0]
                    estimated[car["key"]] = (car["lap_dist"] / length, sector)
        self.locations = locations
        self.estimated = estimated
        return {**estimated, **locations}


def rf2_unlocated_yellows(frame):
    if not frame or frame.get("game") != "rf2" or frame.get("game_phase") not in (5, 6):
        return ()
    locations = frame.get("yellow_locations", frame.get("yellow_incidents", {}))
    located = {sector for _, sector in locations.values()}
    return tuple(sector for sector in frame.get("yellow_sectors", ()) if sector not in located)


def rf2_yellow_caption(frame):
    unknown = [f"S{sector or 3}" for sector in rf2_unlocated_yellows(frame)]
    return "Жёлтый флаг · " + " / ".join(unknown) if unknown else ""


def yellow_map_ranges(frame, sec):
    """Доли круга для участков под жёлтым флагом."""
    if not frame or frame.get("game_phase") not in (5, 6):
        return []
    incidents = frame.get("yellow_incidents", {})
    ranges = []
    if frame.get("game") == "rf2":
        incidents = frame.get("yellow_locations", incidents)
    elif sec:
        cuts = (0.0, *sec, 1.0)
        located = {sector for _, sector in incidents.values()}
        for i, sector in enumerate((1, 2, 0)):
            if sector in frame.get("yellow_sectors", ()) and sector not in located:
                ranges.append((cuts[i], cuts[i + 1], "#b19851"))
    if incidents:
        half = 75 / frame["track_len"]
        for fraction, _ in incidents.values():
            lo, hi = fraction - half, fraction + half
            ranges.append((max(0, lo), min(1, hi), INCIDENT_YELLOW))
            if lo < 0:
                ranges.append((1 + lo, 1, INCIDENT_YELLOW))
            if hi > 1:
                ranges.append((0, hi - 1, INCIDENT_YELLOW))
    return ranges


def gap_behind(car, ref):
    """Отставание car от ref: (секунды | None, круги)."""
    if car is ref:
        return 0.0, 0
    laps = car["laps_leader"] - ref["laps_leader"]
    if laps > 0:
        return None, laps
    return max(0.0, car["gap_leader"] - ref["gap_leader"]), 0


def fmt_gap(sec, laps):
    if laps and laps > 0:
        return f"+{int(laps)}L"
    if sec is None or sec <= 0:
        return "-"
    if sec >= 60:
        m = int(sec // 60)
        return f"+{m}:{sec - m * 60:04.1f}"
    return f"+{sec:.1f}" if sec >= 10 else f"+{sec:.2f}"


def laps_word(n):
    """КРУГ / КРУГА / КРУГОВ по числу: 1 круг, 2–4 круга, 5–20 кругов, 21 круг, 22 круга, 111 кругов."""
    n = abs(int(n))
    if 10 < n % 100 < 15:
        return "КРУГОВ"
    return "КРУГ" if n % 10 == 1 else "КРУГА" if 1 < n % 10 < 5 else "КРУГОВ"


def group_gaps(group, timed):
    """key -> (до передней: текст, секунды; до лидера: текст).
    У лидера: в гонке — число пройденных им кругов, в практике и квалификации — слово «ЛИДЕР»."""
    out, prev = {}, None
    for i, c in enumerate(group):
        if i == 0:
            out[c["key"]] = ("", None, "ЛИДЕР" if timed else f"{c.get('laps', 0)} кр.")
        elif timed:
            lead = group[0]["best"]
            lead_txt = fmt_gap(c["best"] - lead, 0) if c["best"] > 0 and lead > 0 else "-"
            ahead = c["best"] - prev["best"] if c["best"] > 0 and prev["best"] > 0 else None
            out[c["key"]] = (fmt_gap(ahead, 0), ahead, lead_txt)
        else:
            lg, ll = gap_behind(c, group[0])
            pg, pl = gap_behind(c, prev)
            out[c["key"]] = (fmt_gap(pg, pl), pg if not pl else None, fmt_gap(lg, ll))
        prev = c
    return out


def fuel_known(car):
    """Топливо показываем только если оно правдоподобно. Игра иногда отдаёт у чужих машин
    «полный бак» без реального расхода: после круга без пит-стопа так быть не может."""
    if car["fuel"] <= 0:
        return False
    if (not car["player"] and car["fuel_cap"] > 0 and abs(car["fuel"] - car["fuel_cap"]) < 0.05
            and car["laps"] >= 1 and car["pitstops"] == 0):
        return False
    return True


def relative_cars(frame, ahead_n=3, behind_n=3):
    """Соседи игрока по трассе: (я, [впереди: дальняя -> ближняя], [позади: ближняя -> дальняя]).
    Каждый сосед — (машина, разрыв в секундах со знаком, на сколько кругов он впереди/позади в зачёте)."""
    cars = frame["cars"] if frame else []
    me = next((c for c in cars if c["player"]), None)
    length = frame.get("track_len", 0.0) if frame else 0.0
    if me is None or length < 500.0:
        return None
    ref = next((v for v in (me["est_lap"], me["best"], me["last"]) if 20.0 < v < 1200.0), length / 50.0)
    mine_total = me["laps"] + me["lap_dist"] / length
    ahead, behind = [], []
    for c in cars:
        if c is me or c["garage"] or c["finish"] in (2, 3, 4):
            continue
        d = (c["lap_dist"] - me["lap_dist"]) % length
        if d > length / 2:
            d -= length                                  # ближайшее направление: впереди или позади
        gap = d / length * ref
        # на сколько целых кругов он впереди (+) или позади (-) в зачёте, с учётом положения на трассе
        lap_delta = round((c["laps"] + c["lap_dist"] / length) - mine_total - d / length)
        item = (abs(d), gap, c, max(-1, min(1, lap_delta)))
        (ahead if d > 0 else behind).append(item)
    ahead.sort(key=lambda t: t[0])
    behind.sort(key=lambda t: t[0])
    return (me, [(c, g, f) for _, g, c, f in ahead[:ahead_n]][::-1],
            [(c, g, f) for _, g, c, f in behind[:behind_n]])


def compound_letter(value):
    v = value.lower()
    for word, letter in (("soft", "S"), ("medium", "M"), ("hard", "H"), ("inter", "I"), ("wet", "W")):
        if word in v:
            return letter
    return ""


def tyre_text(car):
    f, r = compound_letter(car["front"]), compound_letter(car["rear"])
    if f and r and f != r:
        return f"{f}/{r}"
    return f or r


# бейдж пит-стопа у фамилии: (фон круга, фон времени, текст круга, текст времени); [True] — стоит в боксах сейчас
PIT_CHIP = {False: ("#b9952b", "#4d4520", "#15130a", "#f0d060"), True: ("#f2c230", "#8c7a26", "#15130a", "#ffffff")}


def pit_chip_text(lap, sec):
    """('L8', '7.4s'): круг заезда и время в боксах; от 10 секунд — без десятых."""
    return f"L{int(lap)}", (f"{sec:.1f}s" if sec < 9.95 else f"{sec:.0f}s")


def status_of(car, out_lap=False):
    """(текст статуса, ключ цвета). PIT — пит-лейн и гараж; OUT LAP — только первый круг после выезда."""
    if car["finish"] in FINISH_STATES:
        return FINISH_STATES[car["finish"]], "out"
    if car["in_pits"] or car["garage"] or car["pit_state"] in (2, 3, 4):
        return "PIT", "pit"
    if car["pit_state"] == 1:
        return "PIT REQ", "pit"                     # заказал пит-стоп, ещё на трассе
    if car["penalties"] > 0:
        return car.get("penalty_label") or "PEN", "pen"
    if out_lap:
        return "OUT LAP", "pit"
    return "", ""


# =========================================================================
# 3b. Карта трассы: рисуем по тому, как вы едете
# =========================================================================
MAP_DIR = os.path.join(HERE, "maps")
try:
    import yassno_svgmap as svgmap
    IR_SVG = svgmap.IrSvgMaps(os.path.join(MAP_DIR, "svg"))
except Exception:                                    # нет файла или сломан — работаем по траектории игрока
    svgmap, IR_SVG = None, None
WHEEL_WHY = ""
try:
    import yassno_wheels as wheels                   # рисованные руля (нужен PIL); нет файла или PIL — рисуем плоскими фигурами
    if not wheels.OK:
        WHEEL_WHY, wheels = "PIL не импортируется (Image/ImageDraw/ImageFilter)", None
except Exception as _e:
    WHEEL_WHY, wheels = f"yassno_wheels: {type(_e).__name__}: {_e}", None
RUNTIME = {"ir_svg": True}                           # переключатель «схема трассы iRacing» (ставится из настроек карты)


def ir_svg_apply(frame):
    """iRacing: если для трассы скачана схема с сайта iRacing, ставим машины на её линию и отдаём её карте."""
    if frame.get("game") == "iracing" and svgmap is not None and not RUNTIME.get("logos_started"):
        RUNTIME["logos_started"] = True                  # один раз за запуск: скачать логотипы всех марок iRacing в фоне
        threading.Thread(target=svgmap.prefetch_logos, args=(os.path.join(find_logo_dir() or os.path.join(HERE, "logos"), "ir"),),
                         daemon=True).start()
    if not (IR_SVG and RUNTIME.get("ir_svg", True)) or frame.get("game") != "iracing":
        return
    loop = IR_SVG.get(frame.get("track_id"), frame.get("track_slug"))
    L = frame.get("track_len") or 0.0
    if not loop or L < 500:
        return
    cache = IR_SVG.world.get(frame["track_id"])
    if cache is None or abs(cache[0] - L) > 1.0:
        cache = (L, svgmap.to_world(loop, L))
        IR_SVG.world[frame["track_id"]] = cache
    pts = cache[1]
    n = len(pts)
    frame["svg_pts"] = pts
    for car in frame["cars"]:
        i = int(max(0.0, min(0.99999, car["lap_dist"] / L)) * n)
        a, b = pts[i], pts[(i + 6) % n]
        if car.get("player"):
            car.setdefault("coach_pos",car.get("pos"))
        car["pos"] = a
        d = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        fx, fz = (b[0] - a[0]) / d, (b[1] - a[1]) / d
        car["ori"] = (fz, -fx, fx, fz)
        if car.get("player"):
            frame["player_pos"] = a


def polyline_length(pts, closed=False):
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
    if closed and len(pts) > 1:
        total += math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1])
    return total


def resample_closed(pts, n):
    """Замкнутая ломаная -> n точек, равномерно по длине."""
    p = list(pts) + [pts[0]]
    cum = [0.0]
    for a, b in zip(p, p[1:]):
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = cum[-1] or 1.0
    out, j = [], 0
    for k in range(n):
        target = total * k / n
        while j < len(p) - 2 and cum[j + 1] < target:
            j += 1
        seg = (cum[j + 1] - cum[j]) or 1.0
        t = (target - cum[j]) / seg
        out.append((p[j][0] + (p[j + 1][0] - p[j][0]) * t, p[j][1] + (p[j + 1][1] - p[j][1]) * t))
    return out


def best_shift(ref, new, window):
    """Циклический сдвиг new, при котором он лучше всего ложится на ref (метки старта круга чуть плавают)."""
    n, best, best_s = len(ref), None, 0
    for s in range(-window, window + 1):
        err = 0.0
        for i in range(0, n, 4):
            a, b = ref[i], new[(i + s) % n]
            err += (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
        if best is None or err < best:
            best, best_s = err, s
    return best_s


def detect_corners(loop, window_m=24.0, min_turn_deg=28.0):
    """Повороты по форме петли трассы: [(индекс_вершины, номер, знак)] от линии старта/финиша.
    Нумерация автоматическая (поворот = заметный набор курса в одну сторону), с официальной может не совпадать."""
    n = len(loop)
    if n < 60:
        return []
    seg = [math.hypot(loop[(i + 1) % n][0] - loop[i][0], loop[(i + 1) % n][1] - loop[i][1]) for i in range(n)]
    step = max(1e-6, sum(seg) / n)
    k = max(2, int(round(window_m / step)))
    head = [math.atan2(loop[(i + 1) % n][1] - loop[i][1], loop[(i + 1) % n][0] - loop[i][0]) for i in range(n)]

    def wrap(a):
        return (a + math.pi) % (2 * math.pi) - math.pi
    rate = [wrap(head[(i + k) % n] - head[i]) for i in range(n)]         # поворот на окне в k шагов
    thr = math.radians(9.0)                                               # >9° на ~24 м — это уже поворот, а не плавный изгиб
    marks, i = [], 0
    while i < n:
        if abs(rate[i]) > thr:
            sgn = 1 if rate[i] > 0 else -1
            j, tot, best, bi = i, 0.0, 0.0, i
            while j < n + i and abs(rate[j % n]) > thr and (1 if rate[j % n] > 0 else -1) == sgn:
                tot += rate[j % n] / k
                if abs(rate[j % n]) > best:
                    best, bi = abs(rate[j % n]), j % n
                j += 1
            if abs(tot) >= math.radians(min_turn_deg):
                marks.append([(bi + k // 2) % n, sgn, abs(tot)])
            i = j + 1
        else:
            i += 1
    merged = []                                                           # один поворот, разорванный короткой прямой, склеиваем
    for m in sorted(marks, key=lambda m: m[0]):
        if merged and m[1] == merged[-1][1] and (m[0] - merged[-1][0]) * step < 35.0:
            if m[2] > merged[-1][2]:
                merged[-1][0] = m[0]
            merged[-1][2] += m[2]
        else:
            merged.append(m)
    if len(merged) > 1 and merged[0][1] == merged[-1][1] and ((merged[0][0] + n - merged[-1][0]) * step) < 35.0:
        merged.pop()                                                      # поворот через линию старта посчитан дважды
    return [(m[0], num + 1, m[1]) for num, m in enumerate(merged)]


def lmu_foreground():
    """True, если сверху окно Le Mans Ultimate (нужно, чтобы Esc в других программах не прятал оверлей)."""
    try:
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        t = buf.value.lower()
        return "le mans" in t or "lmu" in t
    except Exception:
        return False


def fg_title():
    try:
        u = ctypes.windll.user32
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(u.GetForegroundWindow(), buf, 256)
        return buf.value
    except Exception:
        return "?"


def state_log(text):
    try:
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "lmu-state.log"), "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {text}\n")
    except OSError:
        pass


def esc_down():
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
    except Exception:
        return False


class TrackMapper:
    """Собирает карту трассы по траектории игрока. Карта принимается по чистому кругу
    (без боксов, без телепортов, длина около длины трассы) и уточняется следующими кругами."""
    MAX_LAPS = 4          # сколько кругов усредняем
    STEP = 3.0            # метров между записанными точками

    def __init__(self, folder=MAP_DIR):
        self.folder = folder
        self.lock = threading.Lock()
        self.key = None
        self.reset_state()

    def reset_state(self):
        self.loop, self.laps, self.sources = None, 0, ""
        self.sec, self.sec_obs, self.prev_sec = None, {1: [], 2: []}, None
        self.cur, self.cur_clean, self.cur_started = [], False, False
        self.cur_lap, self.last_pt, self.length = None, None, 0.0
        self.status = "wait"

    def path(self, key):
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{key[0]}_{key[1]}").strip("_") or "track"
        return os.path.join(self.folder, name + ".json")

    def load(self, key):
        if key[0].startswith("DEMO"):
            return
        try:
            with open(self.path(key), encoding="utf-8") as f:
                d = json.load(f)
            pts = [tuple(p) for p in d["points"]]
            if len(pts) >= 50:
                self.loop, self.laps, self.sources, self.status = pts, int(d.get("laps", 1)), "файл", "ready"
            sc = d.get("sectors")
            if isinstance(sc, list) and len(sc) == 2 and 0.0 < sc[0] < sc[1] < 1.0:
                self.sec = [float(sc[0]), float(sc[1])]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self):
        if self.key[0].startswith("DEMO"):
            return
        try:
            os.makedirs(self.folder, exist_ok=True)
            with open(self.path(self.key), "w", encoding="utf-8") as f:
                json.dump({"track": self.key[0], "length": self.key[1], "laps": self.laps, "sectors": self.sec,
                           "points": [[round(x, 2), round(z, 2)] for x, z in self.loop]}, f)
        except OSError:
            pass

    def clear(self):
        """Стереть карту этой трассы и записать заново."""
        with self.lock:
            if self.key:
                try:
                    os.remove(self.path(self.key))
                except OSError:
                    pass
            key = self.key
            self.reset_state()
            self.key = key

    def update(self, frame):
        pos, lap, length = frame.get("player_pos"), frame.get("player_lap"), frame.get("track_len", 0.0)
        if not frame.get("track") or not pos or length < 500.0:
            return
        key = (frame["track"], int(round(length / 10.0) * 10))
        with self.lock:
            if key != self.key:
                self.key = key
                self.reset_state()
                self.load(key)
            self.length = length
            me = next((c for c in frame["cars"] if c["player"]), None)
            if me is None:
                return
            self._learn_sectors(me, length)
            ext = frame.get("svg_pts")
            if ext:                                      # готовая схема трассы iRacing: свою не записываем
                if self.sources != "схема iRacing":
                    self.loop, self.laps, self.sources, self.status = list(ext), self.MAX_LAPS, "схема iRacing", "ready"
                return
            if self.sources == "схема iRacing":          # схему выключили или не получили — возвращаемся к записи
                sec = self.sec
                self.reset_state()
                self.load(key)
                self.sec = self.sec or sec
            if self.laps >= self.MAX_LAPS:
                return                                   # карта готова, больше не пишем
            if lap is not None and self.cur_lap is not None and lap == self.cur_lap + 1:
                self._finish_lap(length)                 # пересекли линию: круг закончен
                self.cur, self.cur_clean, self.cur_started, self.last_pt = [], True, True, None
            elif lap is not None and self.cur_lap is not None and lap != self.cur_lap:
                self.cur, self.cur_clean, self.cur_started, self.last_pt = [], False, False, None   # сброс круга/сессии
            if lap is not None:
                self.cur_lap = lap
            if me["in_pits"] or me["garage"]:
                self.cur_clean = False                   # круг с боксами карту не строит
                return
            if self.last_pt is not None:
                d = math.hypot(pos[0] - self.last_pt[0], pos[1] - self.last_pt[1])
                if d > 200.0:                            # телепорт (сброс на пит-лейн, перезапуск)
                    self.cur_clean = False
                    self.last_pt = pos
                    return
                if d < self.STEP:
                    return
            self.cur.append((float(pos[0]), float(pos[1])))
            self.last_pt = pos
            if self.status != "ready":
                self.status = "recording"

    def _learn_sectors(self, me, length):
        """Границы секторов: доля круга в момент, когда игра переключает сектор 1->2 и 2->3."""
        raw = me.get("sector")
        s = {1: 1, 2: 2, 0: 3}.get(raw)
        if s is None or me["in_pits"] or me["garage"]:
            self.prev_sec = None
            return
        prev, self.prev_sec = self.prev_sec, s
        if prev is None or prev == s or (prev, s) not in ((1, 2), (2, 3)):
            return
        f = me["lap_dist"] / length if length > 0 else 0.0
        if not 0.02 < f < 0.98:
            return
        obs = self.sec_obs[prev]
        obs.append(f)
        del obs[:-5]
        if self.sec_obs[1] and self.sec_obs[2]:
            a, b = (sorted(v)[len(v) // 2] for v in (self.sec_obs[1], self.sec_obs[2]))
            if 0.0 < a < b < 1.0 and (self.sec is None or abs(a - self.sec[0]) > 0.002 or abs(b - self.sec[1]) > 0.002):
                self.sec = [a, b]
                if self.loop:
                    self.save()

    def _finish_lap(self, length):
        pts = self.cur
        if not (self.cur_clean and self.cur_started) or len(pts) < 40:
            return
        total = polyline_length(pts, closed=True)
        if not (0.95 * length <= total <= 1.05 * length):
            return                                       # круг не похож на круг (вылет, срезка)
        n = max(400, min(3000, int(length / 4)))
        new = resample_closed(pts, n)
        if self.loop is None or len(self.loop) != n:
            self.loop, self.laps = new, 1
        else:
            shift = best_shift(self.loop, new, max(4, n // 12))
            new = [new[(i + shift) % n] for i in range(n)]
            k = self.laps
            self.loop = [((a[0] * k + b[0]) / (k + 1), (a[1] * k + b[1]) / (k + 1)) for a, b in zip(self.loop, new)]
            self.laps = k + 1
        self.sources, self.status = "записана", "ready"
        self.save()

    def snapshot(self):
        """Копия для рисования: (карта | None, текущий неполный круг, статус, число кругов)."""
        with self.lock:
            # Готовая траектория заменяется целиком. Старая остаётся доступна отрисовке.
            return (self.loop, [] if self.loop else self.cur[-2500:], self.status, self.laps,
                    self.key[0] if self.key else "", list(self.sec) if self.sec else None)


mapper = TrackMapper()


class PitExitProgress:
    """Запоминает точку, где флаг пит-лейна снимается при выезде на трассу."""

    def __init__(self, path):
        self.path = path
        self.exits = None
        self.session = None
        self.reset_pass()

    def reset_pass(self):
        self.last = None
        self.travelled = self.progress = 0.0
        self.total = None

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
            self.exits = saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            self.exits = {}

    def remember(self, key, distance, length):
        self.exits[key] = distance / length
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.exits, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def update(self, frame):
        track, length = frame.get("track"), frame.get("track_len", 0.0)
        me = next((car for car in frame["cars"] if car["player"]), None)
        if (not track or track == "DEMO TRACK" or length < 500 or not me
                or frame.get("in_realtime") is False or me["garage"]):
            self.reset_pass()
            return None
        distance = me.get("lap_dist")
        if distance is None or not 0 <= distance <= length:
            self.reset_pass()
            return None
        key = f"{frame.get('game', 'lmu')}:{track.casefold()}:{round(length / 10)}"
        session = (key, frame.get("session_start"))
        if session != self.session:
            self.session = session
            self.reset_pass()
        if not me["in_pits"] and self.last is None:
            return None
        if self.exits is None:
            self.load()
        if self.last is None:
            self.last = distance
            mark = self.exits.get(key)
            if isinstance(mark, (int, float)) and 0 <= mark <= 1:
                remaining = (mark * length - distance) % length
                if 2 <= remaining <= min(2500, length * 0.7):
                    self.total = remaining
        else:
            step = (distance - self.last + length / 2) % length - length / 2
            if abs(step) > 90:
                self.reset_pass()
                return None
            self.travelled += step
            self.last = distance
            if not me["in_pits"]:
                if self.travelled >= 12 and me["speed"] >= 2:
                    old = self.exits.get(key)
                    if (not isinstance(old, (int, float)) or not 0 <= old <= 1
                            or abs((distance - old * length + length / 2) % length - length / 2) >= 3):
                        self.remember(key, distance, length)
                self.reset_pass()
                return None
        if self.total:
            self.progress = min(1.0, max(self.progress, self.travelled / self.total))
            return self.progress
        return None


class FuelCalc:
    """Расход топлива игрока: по кругам, среднее за 5 чистых кругов, остаток до конца гонки."""
    KEEP = 5

    def __init__(self):
        self.reset(None)

    def reset(self, key):
        self.key = key
        self.laps = collections.deque(maxlen=20)          # (расход л, время круга с) чистых кругов
        self.cur_lap = None
        self.start_fuel = 0.0
        self.prev_fuel = None
        self.dirty = True
        self.ve_laps = collections.deque(maxlen=20)       # расход виртуальной энергии за круг (доля 0..1)
        self.start_ve = 0.0
        self.prev_ve = None

    def update(self, frame):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        if not me:
            return
        key = (intel.session_key(frame), me.get("key"), me.get("model"), me.get("vehicle"))
        if not me.get("has_tel") or not me.get("fuel") or me["fuel"] < 0:
            self.dirty = True
            return
        if key != self.key or (self.cur_lap is not None and me["laps"] < self.cur_lap):
            self.reset(key)
        fuel, lap = me["fuel"], me["laps"]
        ve = me.get("ve", 0.0)
        in_pit = bool(me["in_pits"] or me["garage"])
        if self.prev_fuel is not None and fuel > self.prev_fuel + 0.05:
            self.dirty = True                              # дозаправка — круг не считаем
        if self.prev_ve is not None and ve > self.prev_ve + 0.003:
            self.dirty = True                              # энергию восполнили в боксах
        self.prev_ve = ve
        self.prev_fuel = fuel
        if in_pit or me.get("lap_invalid") or intel.caution(frame):
            self.dirty = True
        if self.cur_lap is None:
            self.cur_lap, self.start_fuel, self.start_ve, self.dirty = lap, fuel, ve, True      # вошли посреди круга
            return
        if lap > self.cur_lap:
            used = self.start_fuel - fuel
            if lap == self.cur_lap + 1 and not self.dirty and 0.05 < used < 500:
                self.laps.append((used, me["last"] if me["last"] > 0 else 0.0))
                vused = self.start_ve - ve
                if ve > 0 and self.start_ve > 0 and 0.0005 < vused < 1.0:
                    self.ve_laps.append(vused)
            self.cur_lap, self.start_fuel, self.start_ve, self.dirty = lap, fuel, ve, in_pit

    def compute(self, frame, reserve=0.0, keep=None, ve_reserve=None, *, clean=False):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        if not me or not me["fuel"] > 0:
            return None
        recent = list(self.laps)[-max(1, int(keep or self.KEEP)):]
        if clean and len(recent) >= 3:
            typical = intel.median(u for u, _ in recent)
            pace = intel.median(t for _, t in recent if t > 0) if any(t > 0 for _, t in recent) else 0
            recent = [(u,t) for u,t in recent if .6*typical <= u <= 1.4*typical
                      and (not t or not pace or .8*pace <= t <= 1.25*pace)]
        avg = sum(u for u, _ in recent) / len(recent) if recent else None
        times = [t for _, t in recent if t > 0]
        tlap = sum(times) / len(times) if times else (me["last"] or me["best"] or None)
        out = {"fuel": me["fuel"], "cap": me["fuel_cap"], "last": self.laps[-1][0] if self.laps else None,
               "avg": avg, "n": len(recent), "laps_fuel": (me["fuel"] / avg) if avg else None,
               "left": None, "need": None, "add": None, "stops": None, "reserve": reserve}
        tl = frame.get("track_len") or 0
        p = max(0.0, min(1.0, me["lap_dist"] / tl)) if tl > 0 else 0.0
        left = None
        if 0 < frame["max_laps"] < 100_000:
            left = max(0.0, frame["max_laps"] - (me["laps"] + p))
        elif 0 < frame["end_et"] < 1e7 and tlap:
            gn = game_now()
            rem = frame["end_et"] - (gn if gn is not None else frame["elapsed"])
            rest = (1.0 - p) * tlap                         # до конца текущего круга
            if rem <= 0:
                left = 1.0 - p
            elif rem <= rest:
                left = 1.0 - p
            else:
                left = (1.0 - p) + math.ceil((rem - rest) / tlap)
        if clean:
            out["pace"] = tlap if len(times)>=2 else None
        out["left"] = left
        out["ve"] = None
        if me.get("ve", 0.0) > 0 and frame.get("game", "lmu") not in ("rf2", "iracing"):
            rv = list(self.ve_laps)[-max(1, int(keep or self.KEEP)):]
            vavg = sum(rv) / len(rv) if rv else None
            ve = {"level": me["ve"] * 100.0, "last": self.ve_laps[-1] * 100.0 if self.ve_laps else None,
                  "avg": vavg * 100.0 if vavg else None, "n": len(rv), "laps": (me["ve"] / vavg) if vavg else None,
                  "need": None, "add": None}
            if left is not None and vavg:
                vr = reserve if ve_reserve is None else ve_reserve
                ve["reserve"] = vr
                ve["need"] = (left + vr) * vavg * 100.0
                ve["add"] = ve["need"] - me["ve"] * 100.0
            out["ve"] = ve
        if left is not None and avg:
            out["need"] = (left + reserve) * avg
            out["add"] = out["need"] - me["fuel"]
            out["stops"] = math.ceil(out["add"] / me["fuel_cap"]) if out["add"] > 0 and me["fuel_cap"] > 0 else 0
        return out


fuel_calc = FuelCalc()


STATS_DIR = os.path.join(HERE, "stats")


class LapRecordBook:
    """Лучшее время по игре, конфигурации трассы и модели машины."""

    def __init__(self, path, stats_dir):
        self.path, self.stats_dir = path, stats_dir
        self.records = None
        self.archive = None
        self.dirty = False
        self.retry_save = 0.0

    @staticmethod
    def key(game, track, length, model, vehicle, cls):
        def norm(value):
            return " ".join(value.split()).casefold() if isinstance(value, str) else ""
        track, model, vehicle = norm(track), norm(model), norm(vehicle)
        if game not in GAME_NAMES or not track or track == "demo track" or not (model or vehicle):
            return None
        layout = round(length / 10) if isinstance(length, (int, float)) and 0 < length < 100_000 else 0
        # LMU/iRacing отдают модель отдельно от номера и ливреи. В rF2 имя машины нередко единственный идентификатор.
        return json.dumps([game, track, layout, model or vehicle, "" if model else norm(cls)], ensure_ascii=False)

    @staticmethod
    def valid(value):
        return type(value) in (float, int) and 0 < value < 3600

    def archive_records(self):
        best = {}
        try:
            files = os.listdir(self.stats_dir)
        except OSError:
            files = []
        for name in files:
            if not name.lower().endswith(".json"):
                continue
            try:
                with open(os.path.join(self.stats_dir, name), encoding="utf-8") as f:
                    session = json.load(f)
            except (OSError, ValueError):
                continue
            if not isinstance(session, dict):
                continue
            key = self.key(session.get("game"), session.get("track"), session.get("track_len"),
                           session.get("model"), session.get("car"), session.get("cls"))
            if not key:
                continue
            results, laps = session.get("results"), session.get("laps")
            official = [row["best"] for row in results if isinstance(row, dict) and row.get("player")
                        and self.valid(row.get("best"))] if isinstance(results, list) else []
            times = official or ([row["time"] for row in laps if isinstance(row, dict) and not row.get("pit")
                                  and row.get("valid") is not False and self.valid(row.get("time")) and row["time"] > 20]
                                 if isinstance(laps, list) else [])
            if times:
                best[key] = min(best.get(key, 3600), min(times))
        return best

    def load_archive(self):
        self.archive = self.archive_records()

    def update(self, frame):
        me = next((car for car in frame["cars"] if car["player"]), None)
        if not me:
            return None
        key = self.key(frame.get("game"), frame.get("track"), frame.get("track_len"),
                       me.get("model"), me.get("vehicle"), me.get("cls"))
        if not key:
            return None
        if self.records is None:
            try:
                with open(self.path, encoding="utf-8") as f:
                    saved = json.load(f)
                self.records = {k: v for k, v in saved.items() if self.valid(v)} if isinstance(saved, dict) else {}
            except (OSError, ValueError):
                self.records = {}
            threading.Thread(target=self.load_archive, daemon=True).start()
        changed = False
        if self.archive is not None:
            for identity, value in self.archive.items():
                if value < self.records.get(identity, 3600):
                    self.records[identity] = value
                    changed = True
            self.archive = None
        best = me.get("best")
        if self.valid(best) and best < self.records.get(key, 3600):
            self.records[key] = best
            changed = True
        self.dirty |= changed
        if self.dirty and time.monotonic() >= self.retry_save:
            self.dirty = not self.save()
            self.retry_save = time.monotonic() + 10 if self.dirty else 0
        return self.records.get(key)

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.records, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            return False
        return True
STATS_DEMO = False                                      # в демо статистику не пишем (включается только для проверки)


TEL_DIR = os.path.join(STATS_DIR, "tel")
TEL_HZ = 20.0
TEL_COLS = ("t", "d", "spd", "thr", "brk", "clu", "str", "gear", "rpm", "x", "z", "fuel", "wat", "oil",
            "tt0", "tt1", "tt2", "tt3", "tp0", "tp1", "tp2", "tp3", "bt0", "bt1", "bt2", "bt3")
_tel_flag = {"t": 0.0, "on": True}


def telemetry_enabled():
    """Включена ли запись телеметрии: переключатель в настройках лаунчера (launcher.json), проверяем раз в 3 секунды."""
    now = time.monotonic()
    if now - _tel_flag["t"] > 3.0:
        _tel_flag["t"] = now
        try:
            with open(os.path.join(HERE, "launcher.json"), encoding="utf-8") as f:
                _tel_flag["on"] = bool(json.load(f).get("telemetry", True))
        except (OSError, ValueError, AttributeError):
            _tel_flag["on"] = True
    return _tel_flag["on"]


def recording_key(frame):
    return (frame.get("game"),frame.get("track"),frame.get("track_config"),frame.get("kind"),
            frame.get("session_start"),frame.get("session_type"),frame.get("event_id"))


class SessionRecorder:
    """Пишет результаты сессии: круги, сектора, расход топлива, износ шин, максимальная и минимальная скорость.
    Каждая сессия — отдельный json в папке stats; файл обновляется после каждого круга."""
    MIN_KMH = 15.0                                       # ниже — стоим/в боксах, в минимальную скорость не берём

    def __init__(self):
        self.reset()
        self.error_shown = False

    def reset(self):
        self.sid = None
        self.data = None
        self.path = None
        self.cur = None
        self.pending = None
        self.prev_laps = None
        self.prev_pits = 0
        self.previous_time = None
        self.last_before = 0.0
        self.res = {}
        self.res_t = 0.0
        self.tbuf, self.tpend, self.tlast = None, None, 0.0
        self.dstate = {}

    # ---- телеметрия: по файлу на круг в stats/tel/<сессия>/, 20 раз в секунду
    def _tel_new(self, me, track_len):
        first = {c: [] for c in TEL_COLS}
        part = bool(track_len and me["lap_dist"] > 0.03 * track_len and not me["in_pits"])
        return {"cols": first, "t0": time.monotonic(), "partial": part, "pit": False}

    def _tel_sample(self, frame, me):
        now = time.monotonic()
        if now - self.tlast < 1.0 / TEL_HZ:
            return
        self.tlast = now
        if me["garage"]:
            return
        if self.tbuf is None:
            self.tbuf = self._tel_new(me, frame.get("track_len") or 0.0)
        tb = self.tbuf
        inp = frame.get("inputs") or {}
        wh = me.get("wheels") or []
        row = {"t": round(now - tb["t0"], 2), "d": round(me["lap_dist"], 1), "spd": round(me["speed"] * 3.6, 1),
               "thr": round(inp.get("thr", 0.0), 3), "brk": round(inp.get("brk", 0.0), 3), "clu": round(inp.get("clu", 0.0), 3),
               "str": round(inp.get("steer", 0.0), 3), "gear": int(inp.get("gear", 0)), "rpm": int(inp.get("rpm", 0)),
               "x": round(me["pos"][0], 1) if me.get("pos") else 0.0, "z": round(me["pos"][1], 1) if me.get("pos") else 0.0,
               "fuel": round(me["fuel"], 2), "wat": round(inp.get("water", 0.0), 1), "oil": round(inp.get("oil", 0.0), 1)}
        for i in range(4):
            w = wh[i] if i < len(wh) and isinstance(wh[i], dict) else {}
            row[f"tt{i}"], row[f"tp{i}"], row[f"bt{i}"] = round(w.get("temp", 0.0), 1), round(w.get("press", 0.0), 1), int(w.get("brake", 0.0))
        for k in TEL_COLS:
            tb["cols"][k].append(row[k])
        if me["in_pits"]:
            tb["pit"] = True

    def _tel_write(self, lapno, tb, rec):
        if not tb or len(tb["cols"]["t"]) < 40 or not self.path:
            return
        folder = os.path.join(TEL_DIR, os.path.splitext(os.path.basename(self.path))[0])
        try:
            os.makedirs(folder, exist_ok=True)
            fp = os.path.join(folder, f"lap{lapno:03d}.json.gz")
            with gzip.open(fp + ".tmp", "wt", encoding="utf-8") as f:
                f.write(json.dumps({"v": 1, "lap": lapno, "time": rec.get("time"), "pit": bool(rec.get("pit") or tb["pit"]),
                           "partial": tb["partial"], "hz": TEL_HZ, "cols": tb["cols"]}, separators=(",", ":")))
            os.replace(fp + ".tmp", fp)
        except OSError as e:
            if race_log:
                race_log.error("Телеметрия",e)
            if not self.error_shown:
                self.error_shown = True
                print("Телеметрия: не удалось записать файл:", e)

    # ---- вспомогательное
    @staticmethod
    def _slug(text):
        return "".join(ch if ch.isalnum() else "_" for ch in (text or "track"))[:40].strip("_") or "track"

    def _new_session(self, frame, me):
        self.flush()
        self.reset_laps()
        self._dtick = self._rsave = self.res_t = -100.
        now = time.localtime()
        self.data = {"version": 1, "game": frame.get("game", "lmu"), "track": frame.get("track", ""),
                     "kind": frame.get("kind", ""), "label": frame.get("label", ""), "car": me.get("vehicle", ""),
                     "model": me.get("model", ""), "cls": me.get("cls", ""), "driver": me.get("driver", ""),
                     "track_len": frame.get("track_len") or 0.0, "started": time.strftime("%Y-%m-%d %H:%M:%S", now),
                     "tank_l": me.get("fuel_cap") or None,
                     "race_laps": (frame.get("max_laps") if frame.get("kind") == "RACE" and
                                0 < (frame.get("max_laps") or 0) <= 500 else None),
                     "laps": [], "results": [], "drivers": {}}
        self.dstate = {}
        if frame.get("track_config"):
            self.data["track_config"] = frame["track_config"]
        if me.get("car_path"):
            self.data["car_path"] = me["car_path"]
        if frame.get("weekend"):
            event = self.data["weekend"] = dict(frame["weekend"])
            if event["mode"]=="free" and intel.active_plan(dict(frame,kind="RACE",max_laps=0),me):
                event.update(mode="prep",source="plan")
            if frame.get("game")=="lmu" and frame.get("kind")=="PRACTICE":
                # A public start on the same circuit is context only, never proof of entry.
                try:
                    import yassno_lmu_schedule as schedule
                    with open(os.path.join(HERE,"logs","lmu-race-schedule.json"),encoding="utf-8") as f:
                        stamp = time.time()
                        starts = schedule.upcoming(json.load(f),stamp)
                    nearby = [(start,row) for start,row in starts if 0<start-stamp<=3600
                              and row["track"].strip().casefold()==frame["track"].strip().casefold()]
                    if len(nearby)==1:
                        start,row = nearby[0]
                        event["scheduled"] = str(row["name"])+" · "+time.strftime("%H:%M",time.localtime(start))
                except (ImportError,OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
                    pass
            if race_log:
                race_log.emit("Этап",frame.get("kind"),event["mode"],event.get("source","—"))
        if frame.get("kind")=="RACE":
            import yassno_debrief
            self.audit = yassno_debrief.ForecastAudit()
            self.duels = intel.DuelTracker()
            self.data["debrief_version"] = 2
        name = f"{self.data['game']}_{time.strftime('%Y%m%d-%H%M%S', now)}_{self._slug(self.data['track'])}_{self.data['kind']}.json"
        self.path = os.path.join(STATS_DIR, name)
        if os.path.exists(self.path):
            import uuid
            self.path = self.path[:-5]+"_"+uuid.uuid4().hex[:8]+".json"

    def reset_laps(self):
        self._race_sample = self.previous_time = None
        self.cur, self.pending, self.prev_laps, self.prev_pits = None, None, None, 0

    def _start_lap(self, me):
        return {"vmax": 0.0, "vmin": None, "pit": bool(me["in_pits"]), "fuel0": me["fuel"] if me["fuel"] > 0 else None,
                "fuel1": me["fuel"] if me["fuel"] > 0 else None, "refuel": False,
                "w0": me.get("tyre_wear"), "w1": me.get("tyre_wear")}

    def _sample(self, me):
        c = self.cur
        kmh = me["speed"] * 3.6
        if not me["garage"]:
            if kmh > c["vmax"]:
                c["vmax"] = kmh
            if kmh >= self.MIN_KMH and not me["in_pits"] and (c["vmin"] is None or kmh < c["vmin"]):
                c["vmin"] = kmh
        if me["in_pits"]:
            c["pit"] = True
        f = me["fuel"]
        if f > 0:
            if c["fuel1"] is not None and f > c["fuel1"] + 0.3:
                c["refuel"] = True                       # дозаправка — расход за этот круг не считаем
            c["fuel1"] = f
            if c["fuel0"] is None:
                c["fuel0"] = f
        w = me.get("tyre_wear")
        if w:
            if c["w1"] and max(abs(a - b) for a, b in zip(w, c["w1"])) > 0.15:
                c["w0"] = None                           # резкий скачок — сменили шины
            c["w1"] = w
            if c["w0"] is None:
                c["w0"] = w

    def _finish(self, lapno, cur, me):
        """Собирает запись круга по накопленным данным и текущим значениям игры."""
        t = me["last"] or None
        s1 = me.get("last_s1") or None
        split = me.get("last_s2")
        s2 = split - s1 if split and s1 and split > s1 else None
        s3 = t - split if t and split and t > split else None
        fuel_used = None
        if cur["fuel0"] is not None and cur["fuel1"] is not None and not cur["refuel"] and not cur["pit"]:
            fuel_used = max(0.0, cur["fuel0"] - cur["fuel1"])
        wear_used = None
        if cur["w0"] and cur["w1"] and not cur["pit"]:
            wear_used = [abs(a - b) for a, b in zip(cur["w0"], cur["w1"])]
        return {"lap": lapno, "time": t, "s1": s1, "s2": s2, "s3": s3, "fuel_used": fuel_used, "fuel_left": cur["fuel1"],
                "tyres": list(cur["w1"]) if cur["w1"] else None, "tyre_used": wear_used,
                "compound": " / ".join(dict.fromkeys(str(t) for t in (me.get("front"), me.get("rear")) if t)),
                "wear_known": [w.get("wear_known", True) for w in (me.get("wheels") or [])[:4]],
                "vmax": cur["vmax"] or None, "vmin": cur["vmin"], "pit": cur["pit"],
                "at": time.strftime("%H:%M:%S")}

    def _results(self, frame):
        """Итоги сессии по всем машинам: помним и тех, кто уже уехал; обновляем раз в пару секунд."""
        now = time.monotonic()
        if now - self.res_t < 2.0:
            return
        self.res_t = now
        cars = order_cars(frame["cars"], frame["kind"] in TIMED_KINDS)
        for i, c in enumerate(cars):
            r = self.res.setdefault(c["key"], {})
            r.update({"key": c["key"], "driver": c.get("driver", ""), "driver_id": c.get("driver_id", ""),
                      "number": c.get("number", ""), "cls": c.get("cls", ""),
                      "car": c.get("vehicle", ""), "pos": i + 1, "laps": c.get("laps", 0),
                      "best": c.get("best") or None, "last": c.get("last") or None, "present": True,
                      "player": bool(c.get("player")), "pit": bool(c.get("in_pits") or c.get("garage"))})
        seen = {c["key"] for c in cars}
        for k, r in self.res.items():
            if k not in seen:
                r["present"] = False
        rows = sorted(self.res.values(), key=lambda r: (not r["present"], r["pos"]))
        # место в классе
        cnt = {}
        for r in rows:
            cnt[r["cls"]] = cnt.get(r["cls"], 0) + 1
            r["cpos"] = cnt[r["cls"]]
        if self.data is not None:
            self.data["results"] = [dict(r) for r in rows]
            self.data["res_at"] = time.strftime("%H:%M:%S")
            if now - getattr(self, "_rsave", 0.0) > 10.0:
                self._rsave = now
                self.save()

    def _drivers(self, frame):
        """Круги всех машин: время, сектора, пит, топливо и износ шин на конец круга. Строка: [круг, время, s1, s2, s3, пит, топливо, износ, перед, зад]."""
        now = time.monotonic()
        if now - getattr(self, "_dtick", 0.0) < 0.5 or self.data is None:
            return
        self._dtick = now
        if frame.get("kind")=="RACE" and getattr(self,"duels",None):
            me = next((c for c in frame["cars"] if c.get("player")),None)
            if me:
                self.duels.update(frame,me,self.data)
        drv = self.data.setdefault("drivers", {})
        for c in frame["cars"]:
            k, laps = c["key"], c.get("laps", 0)
            st = self.dstate.get(k)
            if st is None or laps < st["laps"] or laps > st["laps"] + 1:
                st = self.dstate[k] = {"laps": laps, "last": c.get("last", 0.0), "pit": False, "pend": None}
            ent = drv.setdefault(k, {"laps": []})
            if "driver_id" in ent and (ent["driver_id"]!=c.get("driver_id","") or ent.get("driver")!=c.get("driver","")):
                ent["shared"] = True
            ent["player"] = bool(c.get("player"))
            if c.get("off_track") or c.get("lap_invalid"):
                st["error"] = True
            if "off_track" in c or "lap_invalid" in c:
                st["observed"] = True
            ent.update(driver=c.get("driver", ""), driver_id=c.get("driver_id", ""), number=c.get("number", ""),
                       cls=c.get("cls", ""), car=c.get("vehicle", ""))
            if c.get("in_pits"):
                st["pit"] = True
            if st["pend"] is not None:
                t0 = st["pend"][1]
                last = c.get("last", 0.0)
                if last != st["last"] or now - t0 > 2.5:
                    self._commit_driver(st, ent, c)
            if laps == st["laps"] + 1:
                st["pend"] = (laps, now, st["pit"],bool(st.get("error")) if st.get("observed") else None)
                st["snapshot"] = c.copy()
                st["error"] = st["observed"] = False
                st["laps"], st["pit"] = laps, bool(c.get("in_pits"))

    @staticmethod
    def _commit_driver(st, ent, c):
        lapno, _, pit, error = st["pend"]
        last = c.get("last") or 0.
        st.pop("snapshot", None)
        ok = last != st["last"] and last > 0
        s1, ls2 = c.get("last_s1", 0.0), c.get("last_s2", 0.0)
        s2 = (ls2 - s1) if ls2 and s1 and ls2 > s1 else None
        s3 = (last - ls2) if ok and ls2 and last > ls2 else None
        w = c.get("tyre_wear")
        ent["laps"].append([lapno, round(last, 3) if ok else None, round(s1, 3) if s1 else None,
                            round(s2, 3) if s2 else None, round(s3, 3) if s3 else None, 1 if pit else 0,
                            round(c["fuel"], 2) if c.get("fuel") else None,
                            [round(x, 3) for x in w] if w else None, c.get("front", ""), c.get("rear", ""), error])
        st["last"], st["pend"] = last, None

    def _commit_lap(self, me):
        lapno, cur, _ = self.pending
        rec = self._finish(lapno, cur, me)
        if cur.get("_style"):
            import yassno_debrief
            yassno_debrief.finish_style(cur,rec)
        for flag in ("off","invalid","yellow"):
            if cur.get(flag):
                rec[flag] = True
        if self.data.get("debrief_version"):
            for k in ("lane","stopped","close","observed","entry","off","yellow","estimated_pct","pit_plan"):
                if k in cur:
                    rec[k] = round(cur[k],2) if isinstance(cur[k],float) else cur[k]
        if self.tpend is not None and self.tpend[0] == lapno:
            if self.tpend[1]:
                rec["partial"] = bool(self.tpend[1]["partial"])
            if rec["time"] is not None and telemetry_enabled():
                self._tel_write(lapno, self.tpend[1], rec)
            self.tpend = None
        if rec["time"] is not None or rec["vmax"]:
            self.data["laps"].append(rec)
            if cur.get("_radio") and self.path and not cur.get("foreign_controls"):
                folder = os.path.join(os.path.dirname(self.path), "tel", os.path.splitext(os.path.basename(self.path))[0])
                fp = os.path.join(folder, f"radio{lapno:03d}.json.gz")
                try:
                    os.makedirs(folder, exist_ok=True)
                    with gzip.open(fp+".tmp","wt",encoding="utf-8",compresslevel=1) as out:
                        out.write(json.dumps(cur["_radio"],separators=(",",":"),allow_nan=False))
                    os.replace(fp+".tmp",fp)
                except (OSError,ValueError,TypeError) as exc:
                    if race_log:
                        race_log.error("Запись повтора",exc)
        self.pending = None
        self.save()

    # ---- основной вызов (каждый тик оверлея)
    def update(self, frame, enabled=True):
        if not enabled or not frame or (frame.get("track") == "DEMO TRACK" and not STATS_DEMO):
            return
        me = next((c for c in frame["cars"] if c["player"]), None)
        if me is None or not me["has_tel"]:
            return
        sid = recording_key(frame)
        if sid != self.sid or self.data is None:
            self.sid = sid
            self._new_session(frame, me)
            self._aliases = {}
        if sid != getattr(self, "_rsid", None):
            self._rsid = sid
            self.res = {}
        if (frame.get("kind")=="RACE" and me.get("finish") in (1,2,3)
                and not self.data.get("finish_code") and not frame.get("teammate_driving")):
            self.data["finish_code"] = me["finish"]
            self.data["finish_pack"] = getattr(self,"voice_pack","")
            if me["finish"]==1:
                self.data["finish_position"] = me.get("place")
                self.data["finish_fuel"] = me.get("fuel")
            self._dtick = self._rsave = self.res_t = -100.
        self._results(frame)
        self._drivers(frame)
        if frame.get("kind")=="RACE" and getattr(self,"audit",None):
            if self.audit.update(frame,me,self.data,getattr(self,"forecast_values",None),getattr(self,"tyre_check",None)):
                if race_log:
                    try:
                        race_log.forecast(self.data)
                    except Exception as exc:
                        race_log.error("журнала прогнозов",exc)
                self.save()
        laps = me["laps"]
        if self.prev_laps is None or laps < self.prev_laps or laps > self.prev_laps + 1:
            self._race_sample = None
            self.prev_laps, self.cur, self.pending = laps, self._start_lap(me), None   # старт, телепорт в боксы, сброс
            self.tbuf, self.tpend = None, None
        if self.pending is not None:                       # ждём, пока игра обновит время прошлого круга
            lapno, cur, t0 = self.pending
            if me["last"] != self.last_before or time.monotonic() - t0 > 2.5:
                self._commit_lap(me)
        if laps == self.prev_laps + 1:
            if self.pending is not None:                   # предыдущий круг так и не получил время
                self.pending = None
            tracker = getattr(self,"tread",None)
            if frame.get("game")=="iracing" and frame.get("kind")=="RACE" and tracker and not frame.get("teammate_driving"):
                estimate = tracker.estimate()
                if estimate:
                    self.cur["estimated_pct"] = [round(x,2) for x in estimate["pct"]]
            self.pending = (laps, self.cur, time.monotonic())
            self.tpend, self.tbuf = ((laps, self.tbuf) if self.tbuf is not None else None), None
            self.last_before = me["last"]
            self.crossing = me.copy()
            self.prev_laps = laps
            self.cur = self._start_lap(me)
        if self.pending is None:
            self.previous_time = me["last"]
        self._sample(me)
        if not frame.get("teammate_driving") and frame.get("elapsed") is not None:
            samples = self.cur.setdefault("_radio", [])
            if len(samples)<3600 and (not samples or frame["elapsed"]-samples[-1]["elapsed"]>=.5):
                samples.append(radio.replay_sample(frame,me,self._aliases))
            if self.pending and self.pending[1].get("_radio"):
                buf = self.pending[1]["_radio"]
                if buf[-1]["cars"][0]["laps"] != laps:
                    buf.append(radio.replay_sample(frame,me,self._aliases))
        if frame.get("kind") in ("PRACTICE","TEST","RACE"):
            import yassno_debrief
            yassno_debrief.pedal_sample(frame,me,self.cur)
            if me.get("lap_invalid"):
                self.cur["invalid"] = True
        if frame.get("kind") in ("PRACTICE","TEST"):
            if me.get("off_track"):
                self.cur["off"] = True
            if intel.caution(frame) or me.get("local_yellow"):
                self.cur["yellow"] = True
        if self.data.get("debrief_version"):
            import yassno_debrief
            self._race_sample = yassno_debrief.sample(frame,me,self.data,self.cur,self._race_sample)
            if not frame.get("teammate_driving") and not self.cur.get("foreign_controls"):
                yassno_debrief.plan_sample(self.cur,getattr(self,"confirmed_plan",None),me)
                if getattr(self,"contact",None) and self.contact.mode and not intel.in_lane(me):
                    yassno_debrief.record_call(self.data,self.contact,me)
        if telemetry_enabled():
            self._tel_sample(frame, me)
        else:
            self.tbuf = None

    def save(self):
        if not self.data or not (self.data["laps"] or any(r.get("laps") for r in self.data.get("results", []))):
            return
        try:
            os.makedirs(STATS_DIR, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps(self.data, ensure_ascii=False, separators=(",", ":")))
            os.replace(tmp, self.path)
        except OSError as e:
            if race_log:
                race_log.error("Статистика",e)
            if not self.error_shown:
                self.error_shown = True
                print("Статистика: не удалось записать файл:", e)

    def flush(self):
        # The last scoring packet may be followed immediately by shutdown or a new session.
        for key, state in self.dstate.items():
            if state["pend"] is not None:
                self._commit_driver(state, self.data["drivers"][key], state["snapshot"])
        if self.pending is not None:
            me = self.crossing
            if me["last"] == self.previous_time:
                me = dict(me, last=None, last_s1=None, last_s2=None)
            self._commit_lap(me)
        else:
            self.save()


recorder = SessionRecorder()


# =========================================================================
# 4. Оформление
# =========================================================================
KEY = "#010203"            # служебный цвет: везде, где он, окно прозрачное
BG, HDR_BG = "#0b0e13", "#161b24"
ROW_A, ROW_B = "#11151c", "#0e1218"
ME_BG, ME_EDGE = "#1b3a63", "#4da3ff"
BORDER, TRACK, BADGE = "#2a3140", "#262d38", "#1a2029"
FG, DIM = "#eef1f5", "#8791a0"
ACCENT, GREEN, YELLOW, RED, PURPLE = "#f2b705", "#3ddc84", "#ffc933", "#ff5252", "#c77dff"
CLASS_COLORS = {"HYPERCAR": "#ff4d4d", "LMP2": "#3a8dff", "LMGT3": "#2fd27e", "LMP3": "#b04dff",
                "GTE": "#ff9f1c", "PACE": "#f2c94c", "UNKNOWN": "#8791a0"}
COMPOUND_COLORS = {"S": "#ff4d5e", "M": "#f6c85f", "H": "#e8eef8", "I": "#38d97b", "W": "#4a90ff"}

BRANDS = [(("ferrari",), "F", "#cd101a", "ferrari"), (("porsche",), "P", "#c41e3a", "porsche"),
          (("bmw",), "B", "#0066b1", "bmw"), (("mclaren",), "M", "#ff7a00", "mclaren"),
          (("aston",), "AM", "#00a080", "astonmartin"), (("corvette", "chevrolet"), "C", "#ebc300", "chevrolet"),
          (("lamborghini",), "L", "#cdaa46", "lamborghini"), (("ford", "mustang"), "F", "#2a62c8", "ford"),
          (("lexus",), "L", "#aab0ba", "lexus"), (("mercedes",), "M", "#96a0aa", "mercedes"),
          (("toyota",), "T", "#d71428", "toyota"), (("peugeot",), "P", "#0055a5", "peugeot"),
          (("cadillac",), "C", "#af9155", "cadillac"), (("alpine",), "A", "#005ac8", "alpine"),
          (("ligier",), "L", "#2d6cdf", "ligier"), (("genesis",), "G", "#b08d57", "genesis"),
          (("ginetta",), "G", "#f59c0d", "ginetta"), (("oreca",), "O", "#2f6fc4", "oreca"), (("isotta",), "IF", "#5c0409", "isottafraschini")]

# ключ, заголовок, ширина (в «нулях» шрифта), выравнивание
COLS = [("pos", "ПОЗ", 3.6, "e"), ("delta", "", 2.8, "w"), ("logo", "", 2.8, "w"),
        ("num", "№", 3.8, "e"), ("tyre", "ШИНЫ", 3.8, "w"), ("name", "ПИЛОТ", 17, "w"), ("irat", "ЛИЦЕНЗИЯ / iR / ПРОГНОЗ", 17.5, "e"),
        ("ahead", "ВПЕРЕДИ", 7.5, "e"), ("lead", "ЛИДЕР", 7.5, "e"),
        ("best", "ЛУЧШИЙ", 8.6, "e"), ("last", "ПОСЛЕД.", 8.6, "e"),
        ("pace", "ТЕМП", 9.0, "e"), ("pace_delta", "Δ ТЕМП", 7.2, "e"), ("catch", "ДОГОН", 7.4, "e"),
        ("fuel", "ТОПЛ.", 5.6, "e"), ("ve", "ЭНЕРГИЯ", 14.0, "w"), ("status", "СТАТУС", 7.8, "e")]
TOGGLE_COLS = [("logo", "Логотип марки"), ("num", "Номера пилотов"), ("tyre", "Шины"), ("ahead", "Отставание от передней"),
               ("lead", "Отставание от лидера"), ("best", "Лучший круг"), ("last", "Последний круг"),
               ("pace", "Средний темп"), ("pace_delta", "Разница со мной"), ("catch", "До сближения"),
               ("fuel", "Топливо"), ("ve", "Энергия"), ("delta", "Позиции ▲▼"), ("status", "Статус"), ("irat", "iRating и лицензия")]


def class_color(name):
    if name in CLASS_COLORS:
        return CLASS_COLORS[name]
    known = class_from_name(name)                 # «Hypercar», «GT3 Pro» и т.п. красим как в LMU
    if known != "UNKNOWN":
        return CLASS_COLORS[known]
    palette = ["#3a8dff", "#ff9f1c", "#b04dff", "#2fd27e", "#ff4d4d", "#22c4d6", "#e056a0"]
    return palette[sum(map(ord, name)) % len(palette)]


def fmt_lap(t):
    if not isinstance(t, (int, float)) or t <= 0:
        return "-:--.---"
    m = int(t // 60)
    return f"{m}:{t - m * 60:06.3f}"


def cars_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} МАШИНА"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} МАШИНЫ"
    return f"{n} МАШИН"


def fmt_hms(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def ve_color(v):
    return GREEN if v >= 0.5 else YELLOW if v >= 0.2 else RED


IR_BRAND_ALIAS = {"vw": "volkswagen", "skip": "skipbarber", "formula": "formulavee", "super": "superformula", "mercedesamg": "mercedes",
                  "nascar": "nascar", "dirt": "dirtcarracing", "late": "dirtcarracing", "pro": "pro2truck", "cross": "crosscartn11"}


def brand_of(car):
    text = f"{car['model']} {car['vehicle']}".lower()
    for keys, mono, colour, slug in BRANDS:
        if any(k in text for k in keys):
            return mono, colour, slug
    letter = "".join(ch for ch in (car["model"] or car["vehicle"] or "") if ch.isalpha())[:1].upper() or "•"   # цифры в названии мода — не марка
    if "irating" in car:                                          # iRacing: логотип марки скачаем с сайта iRacing
        first = (re.split(r"[^a-z0-9]+", (car["model"] or car["vehicle"] or "").lower().strip()) or [""])[0]
        first = IR_BRAND_ALIAS.get(first, first)
        if first and not first.isdigit():
            return letter, "#6e7887", "ir:" + first
    return letter, "#6e7887", ""


THEME_MODE = "dark"
DEFAULT_THEME = {"accent": "#f2b705", "text": "#eef1f5", "dim": "#8791a0", "panel": "#161b24",
                 "background": "#0b0e13", "border": "#2a3140", "me": "#4da3ff",
                 "throttle": "#2ee26d", "brake": "#ff3b30", "clutch": "#4a90ff"}
ELEMENTS = ("standings", "relative", "pedals", "shiftlight", "trackmap", "radar", "weather", "lights", "limiter", "fuel",
            "delta", "alerts", "tyres", "pitplan", "gaps", "engine", "sesstime", "clock", "speedo", "live_engineer", "radio_enabled", "bobble", "laplog", "micro", "bestlap", "aero")
LAYOUT_POS = ("x", "y", "rel_x", "rel_y", "ped_x", "ped_y", "map_x", "map_y", "radar_x", "radar_y", "wx_x", "wx_y",
              "lights_x", "lights_y", "lim_x", "lim_y", "fuel_x", "fuel_y", "delta_x", "delta_y", "alerts_x", "alerts_y",
              "tyres_x", "tyres_y", "pitplan_x", "pitplan_y", "gaps_x", "gaps_y", "engine_x", "engine_y", "sesstime_x", "sesstime_y", "clock_x", "clock_y", "speedo_x", "speedo_y", "live_x", "live_y", "radio_x", "radio_y", "bobble_x", "bobble_y", "laplog_x", "laplog_y", "micro_x", "micro_y", "bestlap_x", "bestlap_y", "aero_x", "aero_y")
LAYOUT_SCALE = tuple("scale_" + e for e in ELEMENTS) + ("map_scale", "fuel_scale") + tuple("sx_" + e for e in ELEMENTS) + tuple("sy_" + e for e in ELEMENTS)
LAYOUT_KEYS = ELEMENTS + ("stand_mode", "map_mode", "delta_view", "delta_theme", "tyres_view", "engine_view", "speedo_view", "bobble_model", "bobble_messages", "speedo_max", "laplog_count", "laplog_best", "laplog_delta", "laplog_temp", "laplog_ref", "laplog_newest") + LAYOUT_POS + LAYOUT_SCALE
SCREEN_KEYS = LAYOUT_POS + tuple("sx_" + e for e in ELEMENTS) + tuple("sy_" + e for e in ELEMENTS)


def screen_bounds(w):
    """Весь рабочий стол со всеми мониторами: (x0, y0, ширина, высота)."""
    if os.name == "nt":
        try:
            import ctypes
            u = ctypes.windll.user32
            x0, y0, cw, ch = (int(u.GetSystemMetrics(i)) for i in (76, 77, 78, 79))
            if cw > 0 and ch > 0:
                return x0, y0, cw, ch
        except Exception:
            pass
    return 0, 0, int(w.winfo_screenwidth()), int(w.winfo_screenheight())


_MUTEX = []


def single_instance(wait=4.0):
    """Один оверлей на пользователя. Старый экземпляр после перезапуска из лаунчера даём до <wait> секунд, чтобы закрыться."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        end = time.monotonic() + wait
        while True:
            h = k.CreateMutexW(None, False, "Local\\YassnoOverlayMain")
            if h and ctypes.get_last_error() != 183:
                _MUTEX.append(h)                                # держим до конца процесса
                return True
            if h:
                k.CloseHandle(h)
            if time.monotonic() > end:
                return False
            time.sleep(0.3)
    except Exception:
        return True


def monitor_rects(w):
    """Прямоугольники всех мониторов (x0, y0, x1, y1); если определить нельзя — один экран."""
    rects = []
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            proto = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

            def cb(hm, hdc, rc, lp):
                r = rc.contents
                rects.append((int(r.left), int(r.top), int(r.right), int(r.bottom)))
                return 1
            u.EnumDisplayMonitors(None, None, proto(cb), 0)
        except Exception:
            rects = []
    if not rects:
        x0, y0, cw, ch = screen_bounds(w)
        rects = [(x0, y0, x0 + cw, y0 + ch)]
    return rects


def screen_signature(w):
    pw, ph = int(w.winfo_screenwidth()), int(w.winfo_screenheight())
    x0, y0, cw, ch = screen_bounds(w)
    return f"{pw}x{ph}@{x0},{y0},{cw}x{ch}"


def load_screen_layout(cfg, sig, bounds):
    """У каждого набора мониторов своя раскладка окон. Если такого набора ещё не было —
    берём раскладку прошлого и пересчитываем пропорционально."""
    sl = cfg.get("screen_layouts")
    if not isinstance(sl, dict):
        sl = cfg["screen_layouts"] = {}
    cur = sl.get(sig)
    plan = None
    if not (isinstance(cur, dict) and isinstance(cur.get("v"), dict)):
        # 3.1: раскладка, заранее подготовленная в лаунчере для такого же размера рабочего стола (например, трипл-скрин)
        for k, ent in sl.items():
            if str(k).startswith("plan:") and isinstance(ent, dict) and isinstance(ent.get("b"), list) and len(ent["b"]) == 4 \
                    and isinstance(ent.get("v"), dict) and int(ent["b"][2]) == int(bounds[2]) and int(ent["b"][3]) == int(bounds[3]):
                plan = ent
                break
    if plan is not None:
        dx, dy = int(bounds[0]) - int(plan["b"][0]), int(bounds[1]) - int(plan["b"][1])
        vals = {}
        for k, v in plan["v"].items():
            if k not in SCREEN_KEYS:
                continue
            if isinstance(v, (int, float)) and (k == "x" or k.endswith("_x")):
                v = int(v + dx)
            elif isinstance(v, (int, float)) and (k == "y" or k.endswith("_y")):
                v = int(v + dy)
            vals[k] = v
        cfg.update(vals)
        sl[sig] = {"b": list(bounds), "v": vals}
    elif isinstance(cur, dict) and isinstance(cur.get("v"), dict):
        cfg.update({k: v for k, v in cur["v"].items() if k in SCREEN_KEYS})
    else:
        prev = sl.get(cfg.get("screen_last"))
        if isinstance(prev, dict) and isinstance(prev.get("b"), list) and len(prev["b"]) == 4 and cfg.get("screen_last") != sig:
            ox, oy, ow, oh = prev["b"]
            nx, ny, nw, nh = bounds
            if ow > 0 and oh > 0:
                for k in SCREEN_KEYS:
                    if k.endswith("_x") or k == "x":
                        if isinstance(cfg.get(k), (int, float)):
                            cfg[k] = int(nx + (cfg[k] - ox) * nw / ow)
                    elif k.endswith("_y") or k == "y":
                        if isinstance(cfg.get(k), (int, float)):
                            cfg[k] = int(ny + (cfg[k] - oy) * nh / oh)
    cfg["screen_last"] = sig


LAYOUT_CAT = {"TEST": "practice", "PRACTICE": "practice", "WARMUP": "practice", "QUALIFYING": "qualify", "RACE": "race"}


WIN_STYLES = {"classic": (1.0, "red"), "square": (0.0, "red"), "soft": (1.9, "red"),
              "minimal": (0.6, "none"), "accent": (1.0, "accent")}
MARK, STYLE_R = "#e5322d", 1.0                       # цвет метки у заголовка окна ("" — без метки) и множитель скругления


def apply_theme(theme, style="classic", mode="dark"):
    """Цвета и стиль окон из профиля (запуск через приложение-лаунчер). Вызывается один раз до создания окон."""
    global MARK, STYLE_R, THEME_MODE, BG, HDR_BG, ROW_A, ROW_B, ME_BG, ME_EDGE, BORDER, TRACK, FG, DIM, ACCENT
    t = dict(DEFAULT_THEME)
    t.update({k: v for k, v in (theme or {}).items() if isinstance(v, str) and len(v) == 7 and v.startswith("#")})
    ACCENT, FG, DIM, HDR_BG, BG, BORDER, ME_EDGE = (t["accent"], t["text"], t["dim"], t["panel"],
                                                    t["background"], t["border"], t["me"])
    THEME_MODE = "light" if mode == "light" else "dark"
    tint = "#000000" if THEME_MODE == "light" else "#ffffff"
    ROW_A, ROW_B = _mix(BG, tint, 0.045), _mix(BG, tint, 0.02)
    ME_BG = _mix(BG, ME_EDGE, 0.30)
    TRACK = _mix(BORDER, BG, 0.2)
    STYLE_R, kind = WIN_STYLES.get(style, WIN_STYLES["classic"])
    MARK = {"red": "#e5322d", "none": "", "accent": ACCENT}[kind]
    if kind == "accent":
        BORDER = _mix(BG, ACCENT, 0.65)
    PedalsWindow.THR, PedalsWindow.BRK, PedalsWindow.CLU = t["throttle"], t["brake"], t["clutch"]
    WeatherWindow.CARD = _mix(HDR_BG, "#000000", 0.06 if THEME_MODE == "light" else 0.12)
    SpeedoWindow.set_palette(THEME_MODE)
    FuelWindow.CARD = WeatherWindow.CARD


def pick_family(root, wanted=None):
    avail = set(tkfont.families(root))
    if wanted and wanted in avail:
        return wanted
    for name in ("Bahnschrift", "Segoe UI Semibold", "Segoe UI", "Arial"):
        if name in avail:
            return name
    return "TkDefaultFont"


def find_logo_dir(explicit=None):
    for d in ([explicit] if explicit else []) + [os.path.join(HERE, "logos"), os.path.join(HERE, "web", "logos"),
                                                 os.path.join(HERE, "..", "web", "logos")]:
        if d and os.path.isdir(d):
            return d
    return None


# ---------- Windows: сквозные клики и горячие клавиши ----------
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT, WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x20, 0x80000, 0x80, 0x08000000


def set_click_through(root, enable):
    if os.name != "nt":
        return False
    try:
        u = ctypes.windll.user32
        u.GetAncestor.restype = ctypes.c_void_p
        u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.SetWindowLongW.restype = ctypes.c_long
        u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        hwnd = u.GetAncestor(root.winfo_id(), 2)
        style = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
        flags = WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        style = (style | flags | WS_EX_LAYERED | WS_EX_TOOLWINDOW) if enable else (style & ~flags)
        u.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        return True
    except Exception:
        return False


def keys_down(*vks):
    if os.name != "nt":
        return False
    try:
        return all(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks)
    except Exception:
        return False


VK_CTRL, VK_SHIFT, VK_L, VK_Q, VK_R = 0x11, 0x10, 0x4C, 0x51, 0x52
VK_H, VK_T, VK_M, VK_D, VK_Y = 0x48, 0x54, 0x4D, 0x44, 0x59
HOTKEY_DEFAULTS = {"lock": "Ctrl+Shift+L", "reset": "Ctrl+Shift+R", "quit": "Ctrl+Shift+Q", "hide": "Ctrl+Shift+H",
                   "tim": "Ctrl+Shift+T", "map": "Ctrl+Shift+M", "delta": "Ctrl+Shift+D", "tyres": "Ctrl+Shift+Y",
                   "stand_details": settings.STAND_HOTKEY}


def parse_hotkey(text, *, allow_single=False):
    """'Ctrl+Shift+H' -> список кодов клавиш; None, если строка не разобралась."""
    mods = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12}
    vks, key = [], None
    for part in str(text).replace(" ", "").split("+"):
        low = part.lower()
        if low in mods:
            vks.append(mods[low])
        elif len(part) == 1 and part.isalnum():
            key = ord(part.upper())
        elif low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 12:
            key = 0x70 + int(low[1:]) - 1
        else:
            return None
    return vks + [key] if key and (vks or allow_single) else None


RADAR_BG = "#0b1119"


class BgCanvas(tk.Canvas):
    """Холст с переиспользованием элементов и отдельным полупрозрачным фоном."""

    def _surface(self, fill):
        return fill in (BG, HDR_BG, ROW_A, ROW_B, ME_BG, WeatherWindow.CARD, RADAR_BG)

    back = None                                                 # холст окна-подложки (режим «настоящей» прозрачности) или None
    back_top = None
    back_want = True                                            # False — окно сейчас скрыто, подложку показывать нельзя

    _rec = ()                                                   # что нарисовано в этом кадре для подложки
    _rec_applied = None                                         # что сейчас реально нарисовано в окне-подложке

    def _rec_add(self, item):
        if not isinstance(self._rec, list):
            self._rec = []
        self._rec.append(item)
        self._rec_queue()

    def _rec_queue(self):
        if not getattr(self, "_sync_q", False):                 # после перерисовки подгоняем окно-подложку под размер и позицию окна
            self._sync_q = True
            self.after_idle(self._sync_now)

    def _mirror(self, kind, a, kw):
        """Подложку рисуем в нижнем окне с настоящей полупрозрачностью, а в этом окне она становится «прозрачным» цветом KEY.
        Фигуры только запоминаем: окно-подложка перерисовывается лишь когда они реально изменились (иначе лишние перерисовки и лаги)."""
        if self.back is not None and getattr(self, "_back_alpha", None) == 0:
            if kw.get("outline") == BORDER:
                kw = dict(kw, outline="")
            if kw.get("fill") == BORDER:
                return dict(kw, fill=KEY)
        if self.back is not None and self._surface(kw.get("fill")):
            kw2 = dict(kw)
            kw2["outline"] = ""
            self._rec_add((kind, tuple(a), kw2))
            kw = dict(kw, fill=KEY)
        return kw

    def _flush_back(self):
        cv = self.back
        if cv is None:
            return
        rec = list(self._rec) if isinstance(self._rec, list) else []
        if rec == self._rec_applied:
            return
        try:
            cv.delete("all")
            for kind, a, kw in rec:
                if kind in ("scale", "move"):
                    getattr(cv, kind)(*a)
                else:
                    getattr(cv, kind)(*a, **kw)
            self._rec_applied = rec
        except tk.TclError:
            self._rec_applied = None

    def create_rectangle(self, *a, **kw):
        return super().create_rectangle(*a, **self._mirror("create_rectangle", a, kw))

    def create_polygon(self, *a, **kw):
        return super().create_polygon(*a, **self._mirror("create_polygon", a, kw))

    def create_oval(self, *a, **kw):
        return super().create_oval(*a, **self._mirror("create_oval", a, kw))

    # ---------- «удерживаемый» режим ----------
    # Окно каждый кадр делает delete("all") и создаёт сотни элементов заново — это главная статья расхода. Здесь delete("all")
    # ничего не удаляет: элементы кадра запоминаются, и в следующем кадре i-й create получает прежний i-й элемент. Если у него то же
    # самое — Tk не трогаем вообще; изменилось — меняем только изменившееся. Расхождение типа: хвост старых элементов удаляем и дальше
    # создаём заново (порядок наложения сохраняется). Любое постороннее вмешательство (coords, itemconfig, delete по тегу, scale,
    # move, tag_raise) помечает холст «грязным», и следующий кадр честно перестраивается с нуля.
    retain = True
    _r_prev = _r_cur = ()
    _r_i = 0
    _r_dirty = False
    _r_fl = False

    def _create(self, itemType, args, kw):
        if not self.retain or (args and isinstance(args[-1], dict)):
            self._r_dirty = True
            return super()._create(itemType, args, kw)
        if not isinstance(self._r_cur, list):
            self._r_prev, self._r_cur = [], []
        flat = tuple(tk._flatten(args))
        i, prev = self._r_i, self._r_prev
        if i < len(prev):
            pid, ptype, pargs, pkw = prev[i]
            if ptype == itemType and all(k in kw for k in pkw):
                if pargs != flat:
                    tk.Canvas.coords(self, pid, *flat)
                diff = {k: v for k, v in kw.items() if k not in pkw or pkw[k] != v}
                if diff:
                    tk.Canvas.itemconfigure(self, pid, **diff)
                self._r_cur.append((pid, itemType, flat, dict(kw)))
                self._r_i = i + 1
                return pid
            tk.Canvas.delete(self, *[p[0] for p in prev[i:]])    # дальше всё создаём заново — порядок наложения не нарушится
            del prev[i:]
        new = super()._create(itemType, args, kw)
        self._r_cur.append((new, itemType, flat, dict(kw)))
        self._r_i = i + 1
        return new

    def _r_begin(self):
        """Начало кадра (delete("all")): True — удерживаем элементы, False — удалили всё по-настоящему."""
        if not self.retain or self._r_dirty or not isinstance(self._r_cur, list):
            tk.Canvas.delete(self, "all")
            self._r_prev, self._r_cur, self._r_i, self._r_dirty = [], [], 0, False
            return False
        left = self._r_prev[self._r_i:]
        if left:
            tk.Canvas.delete(self, *[p[0] for p in left])
        self._r_prev, self._r_cur, self._r_i = self._r_cur, [], 0
        if not self._r_fl:
            self._r_fl = True
            self.after_idle(self._r_flush)                      # то, что в этом кадре не воссоздали, убираем сразу после кадра
        return True

    def _r_flush(self):
        self._r_fl = False
        try:
            left = self._r_prev[self._r_i:]
            if left:
                tk.Canvas.delete(self, *[p[0] for p in left])
            self._r_prev = []
        except tk.TclError:
            self._r_dirty = True

    def _r_touch(self):
        self._r_dirty = True

    def coords(self, *a, **kw):
        if a and len(a) > 1:
            self._r_dirty = True
        return super().coords(*a, **kw)

    def itemconfigure(self, *a, **kw):
        if kw or len(a) > 1:
            self._r_dirty = True
        return super().itemconfigure(*a, **kw)

    itemconfig = itemconfigure

    def tag_raise(self, *a):
        self._r_dirty = True
        return super().tag_raise(*a)

    tkraise = lift = tag_raise

    def tag_lower(self, *a):
        self._r_dirty = True
        return super().tag_lower(*a)

    lower = tag_lower

    def configure(self, *a, **kw):
        r = super().configure(*a, **kw)
        if self.back is not None and ("width" in kw or "height" in kw):
            self.back_sync()                                    # окно сменило размер — подложка сразу следом
        return r

    config = configure

    def scale(self, *a):
        self._r_dirty = True
        if self.back is not None:                               # растяжение окна: подложка должна растянуться так же
            self._rec_add(("scale", tuple(a), None))
        return super().scale(*a)

    def move(self, *a):
        self._r_dirty = True
        if self.back is not None and a and a[0] == "all":
            self._rec_add(("move", tuple(a), None))
        return super().move(*a)

    def delete(self, *a):
        allitems = bool(a) and a[0] == "all"
        if self.back is not None and allitems:
            self._rec = []
            self._rec_queue()
        if allitems and len(a) == 1:
            self._r_begin()
            return None
        self._r_dirty = True
        return super().delete(*a)

    def back_on(self, alpha):
        """Включает окно-подложку с прозрачностью alpha (создаёт при первом разе). True — если режим только что включился."""
        top = self.winfo_toplevel()
        fresh = self.back is None
        if self.back_top is None:
            bt = tk.Toplevel(top)
            bt.overrideredirect(True)
            bt.configure(bg=KEY)
            bt.attributes("-topmost", True)
            try:
                bt.attributes("-transparentcolor", KEY)
            except tk.TclError:
                pass
            self._back_cv = tk.Canvas(bt, bg=KEY, highlightthickness=0)
            self._back_cv.pack(fill="both", expand=True)
            self.back_top = bt
            top.bind("<Configure>", lambda e, t=top: self.back_sync() if e.widget is t else None, add="+")
            top.bind("<Map>", lambda e, t=top: self.back_vis(True) if e.widget is t else None, add="+")
            top.bind("<Unmap>", lambda e, t=top: self.back_vis(False) if e.widget is t else None, add="+")
            try:
                bt.update_idletasks()
                set_click_through(bt, True)
            except tk.TclError:
                pass
        self.back = self._back_cv
        if fresh:
            self._rec_applied = None
        changed_zero = (alpha == 0) != (getattr(self, "_back_alpha", None) == 0)
        if alpha != getattr(self, "_back_alpha", None):
            try:
                self.back_top.attributes("-alpha", alpha)
                self._back_alpha = alpha
            except tk.TclError:
                pass
        self.back_sync()
        self.back_vis(alpha > 0)
        return fresh or changed_zero

    def back_off(self):
        if self.back is not None:
            self.back = None
            self._rec, self._rec_applied = [], None
            try:
                self._back_cv.delete("all")
            except tk.TclError:
                pass
        self.back_vis(False)

    def back_vis(self, show):
        bt = self.back_top
        if bt is None:
            return
        try:
            if show and self.back_want and self.back is not None and getattr(self, "_back_alpha", None) != 0 and self.winfo_toplevel().state() != "withdrawn":
                bt.deiconify()
                self.back_restack()
            else:
                bt.withdraw()
        except tk.TclError:
            pass

    def _sync_now(self):
        self._sync_q = False
        self._flush_back()

    def back_sync(self):
        bt = self.back_top
        if bt is None or self.back is None:
            return
        try:
            top = self.winfo_toplevel()
            try:                                                # размер берём из размера холста: он известен сразу, а размер окна обновляется с задержкой
                w, h = int(float(self.cget("width"))), int(float(self.cget("height")))
            except (tk.TclError, ValueError):
                top.update_idletasks()
                w, h = top.winfo_width(), top.winfo_height()
            g = f"{max(1, w)}x{max(1, h)}+{top.winfo_x()}+{top.winfo_y()}"
            if g != getattr(self, "_back_g", ""):
                self._back_g = g
                bt.geometry(g)
        except tk.TclError:
            pass

    def back_restack(self):
        """Подложка — сразу под окном с текстом (обе поверх игры)."""
        try:
            self.back_top.attributes("-topmost", True)
            self.back_top.lower(self.winfo_toplevel())
        except tk.TclError:
            pass


def draw_rrect(canvas, x1, y1, x2, y2, r, fill="", outline=""):
    if isinstance(canvas, _PanelRec) and r > 0:
        points = []
        for cx, cy, start in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0),
                              (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
            for step in (0, 15, 30, 45, 60, 75, 90):
                angle = math.radians(start + step)
                points.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))
        return canvas.create_polygon(*points, fill=fill, outline=outline)
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, fill=fill, outline=outline)


GRIP = 26                                                       # размер уголка растягивания, пикселей
SCALE_SPEC = {"trackmap": ("map_scale", 0.5, 3.0, 1.0), "radar": ("radar_scale", 0.3, 3.0, 1.0),
              "fuel": ("fuel_scale", 0.5, 2.0, 0.8), "standings": ("scale_standings", 0.5, 3.0, 1.0)}
OVERLAY_NAMES = {"standings": "Таблица", "relative": "Релатив", "pedals": "Ввод", "trackmap": "Карта", "radar": "Радар",
                 "weather": "Погода", "lights": "Огни", "limiter": "Лимитер", "fuel": "Топливо", "delta": "Дельта",
                 "alerts": "Предупреждения", "tyres": "Шины", "pitplan": "План пит-стопа", "gaps": "Отрывы",
                 "engine": "Двигатель", "sesstime": "Время сессии", "clock": "Часы", "live_engineer": "Постоянная телеметрия", "radio_enabled": "Гоночный инженер", "bobble": "Болванчик на приборке", "speedo": "Спидометр", "laplog": "Журнал кругов", "micro": "Микро-сектора", "bestlap": "Лучший круг", "aero": "Прижим"}


EDGE = 9                                                        # ширина полосы у края окна, за которую его растягивают
CURSORS = {(1, 0): "size_we", (-1, 0): "size_we", (0, 1): "size_ns", (0, -1): "size_ns",
           (1, 1): "size_nw_se", (-1, -1): "size_nw_se", (1, -1): "size_ne_sw", (-1, 1): "size_ne_sw"}


def grip_zone(canvas, e):
    """За какой край/угол схвачено окно: (sx, sy), где -1 — левый/верхний, 1 — правый/нижний, 0 — не затронут. None — не у края."""
    try:
        W, H = int(float(canvas.cget("width"))), int(float(canvas.cget("height")))
    except (tk.TclError, ValueError):
        return None
    if e.x >= W - 32 and e.y <= 32:                             # там крестик закрытия
        return None
    c = GRIP - 8                                                # в углах зона шире, чем вдоль сторон
    sx = -1 if e.x < (c if e.y < c or e.y >= H - c else EDGE) else 1 if e.x >= W - (c if e.y < c or e.y >= H - c else EDGE) else 0
    sy = -1 if e.y < (c if e.x < c or e.x >= W - c else EDGE) else 1 if e.y >= H - (c if e.x < c or e.x >= W - c else EDGE) else 0
    return (sx, sy) if (sx or sy) else None


def in_grip(canvas, e):
    return grip_zone(canvas, e) is not None


ASPECT_LOCKED = ("trackmap", "radar", "speedo", "bobble")                  # круглое содержимое: тянется только пропорционально


def stretch_get(cfg, on):
    """Растяжение окна по ширине и высоте независимо (1.0 — как есть)."""
    try:
        fx, fy = float(cfg.get("sx_" + on, 1.0)), float(cfg.get("sy_" + on, 1.0))
    except (TypeError, ValueError):
        return 1.0, 1.0
    return max(0.4, min(6.0, fx)), max(0.4, min(6.0, fy))


def stretch_apply(canvas, cfg, on, bw, bh, scale_items):
    """Растянуть уже нарисованное и подогнать размер окна; bw, bh — размер без растяжения."""
    fx, fy = stretch_get(cfg, on)
    try:
        if scale_items and (fx != 1.0 or fy != 1.0):
            canvas.delete("mv")
            canvas.scale("all", 0, 0, fx, fy)
        if bw > 0 and bh > 0 and (fx != 1.0 or fy != 1.0):
            w, h = max(40, round(bw * fx)), max(30, round(bh * fy))
            if int(float(canvas.cget("width"))) != w:
                canvas.config(width=w)
            if int(float(canvas.cget("height"))) != h:
                canvas.config(height=h)
    except (tk.TclError, ValueError):
        pass


def set_edge_cursor(canvas, locked, e):
    """Курсор-стрелка у края окна в режиме перемещения."""
    z = None if locked else grip_zone(canvas, e)
    want = CURSORS.get(z, "") if z else ""
    if getattr(canvas, "_cur", None) != want:
        canvas._cur = want
        try:
            canvas.config(cursor=want)
        except tk.TclError:
            pass


def move_decor(canvas, locked, R, on_close):
    """Подсветка окна при перемещении и сохранение доступных зон изменения размера."""
    try:
        width, height = int(float(canvas.cget("width"))), int(float(canvas.cget("height")))
    except (tk.TclError, ValueError):
        return
    draw_move_cover(canvas, locked, width, height, R, GRIP - 8, on_close)


def draw_irat(c, car, right, cy, font, rh, delta=None):
    """Как в iRacing: плашка лицензии в её цвете («A 4.12») и светлая плашка с iRating («3.2k») одного размера;
    right — правая граница колонки. delta — прогноз изменения iRating (число), рисуется справа."""
    ir, lic = car.get("irating", 0), (car.get("lic", "") or "").strip()
    if not (ir > 0 or lic):
        return
    try:
        v = int(str(car.get("lic_col", "")), 16)
        lcol = "#%06x" % v
        lum = (0.299 * (v >> 16 & 255) + 0.587 * (v >> 8 & 255) + 0.114 * (v & 255)) / 255
    except ValueError:
        lcol, lum = "#3a4250", 0.0
    h = int(rh * 0.30)
    pw = font.measure("A 4.99") + 12                      # обе плашки одной ширины и высоты
    x = right
    if delta is not None and ir > 0:
        d = int(round(delta))
        txt = ("+%d" % d) if d > 0 else ("\u2212%d" % -d) if d < 0 else "0"
        col = "#2ee26d" if d > 0 else "#ff5a4f" if d < 0 else "#8791a0"
        c.create_text(x, cy, text=txt, fill=col, font=font, anchor="e")
        x -= font.measure("+999") + 6
    if ir > 0:
        t = f"{ir / 1000:.1f}k" if ir >= 1000 else str(ir)
        draw_rrect(c, x - pw, cy - h, x, cy + h, 5, fill="#e9edf2", outline="")
        c.create_text(x - pw / 2, cy, text=t, fill="#10151c", font=font)
        x -= pw + 4
    if lic:
        draw_rrect(c, x - pw, cy - h, x, cy + h, 5, fill=lcol, outline="")
        c.create_text(x - pw / 2, cy, text=lic, fill="#10151c" if lum > 0.55 else "#ffffff", font=font)


def ir_forecast(cars):
    """Прогноз изменения iRating по текущим позициям (по классам): по формуле, близкой к iRacing. Это оценка, а не точное число."""
    out = {}
    B = 1600.0 / math.log(2.0)
    by_cls = {}
    for car in cars:
        if car.get("irating", 0) > 0 and not car.get("garage"):
            by_cls.setdefault(car.get("cls", ""), []).append(car)
    for grp in by_cls.values():
        n = len(grp)
        if n < 2:
            continue
        grp.sort(key=lambda x: x.get("place", 999))
        a = [math.exp(-x["irating"] / B) for x in grp]
        for i, car in enumerate(grp):
            exp_beaten = 0.0
            for j in range(n):
                if j != i:
                    pij = (1 - a[i]) * a[j] / ((1 - a[j]) * a[i] + (1 - a[i]) * a[j])     # шанс обойти j
                    exp_beaten += pij
            rank = i + 1
            fudge = (n / 2.0 - rank) / n
            out[car["key"]] = (n - rank - exp_beaten - fudge) * 200.0 / n
    return out


def fmt_rel_gap(g):
    """Разрыв до соседа: впереди «-1.8», позади «+2.4»."""
    a = abs(g)
    sign = "-" if g > 0 else "+"
    if a >= 60:
        return f"{sign}{int(a // 60)}:{a % 60:04.1f}"
    return f"{sign}{a:.1f}"


class CfgView:
    """Вид на конфигурацию, где размер шрифта умножен на масштаб окна; запись идёт в настоящий конфиг."""

    def __init__(self, cfg, scale):
        self._c, self._s = cfg, scale

    def __getitem__(self, k):
        v = self._c[k]
        return max(7, int(round(v * self._s))) if (k == "font" and self._s != 1.0) else v

    def get(self, k, d=None):
        try:
            return self[k]
        except KeyError:
            return d

    def __setitem__(self, k, v):
        self._c[k] = v

    def __contains__(self, k):
        return k in self._c

    def setdefault(self, k, d=None):
        return self._c.setdefault(k, d)


class ScaledMain:
    """Подменяет главное окно для вспомогательного окна: шрифты и размеры строк умножены на scale_<окно>."""
    _cache = {}

    def __init__(self, main, win):
        self._m, self._w = main, win

    @property
    def scale(self):
        try:
            return max(0.5, min(3.0, float(self._m.cfg.get("scale_" + self._w.ON, 1.0))))
        except (TypeError, ValueError):
            return 1.0

    def _calc(self):
        m, sc = self._m, self.scale
        key = (m.family, m.cfg["font"], sc)
        got = ScaledMain._cache.get(key)
        if got is None:
            sz = max(7, int(round(m.cfg["font"] * sc)))
            fam = m.family
            font = tkfont.Font(family=fam, size=sz)
            rh = font.metrics("linespace") + 14
            got = {"font": font, "bold": tkfont.Font(family=fam, size=sz, weight="bold"),
                   "small": tkfont.Font(family=fam, size=max(7, sz - 3)),
                   "big": tkfont.Font(family=fam, size=sz + 5, weight="bold"),
                   "cw": font.measure("0"), "rh": rh, "R": int(rh * 0.42)}
            ScaledMain._cache[key] = got
        return got

    @property
    def cfg(self):
        return CfgView(self._m.cfg, self.scale)

    def __getattr__(self, n):
        if n in ("font", "bold", "small", "big", "cw", "rh", "R"):      # у вспомогательных окон шрифт свой, не зависит от размера таблицы
            return self._calc()[n]
        return getattr(self._m, n)


class RaceLog:
    """Bounded local event journal. Only the worker touches the filesystem."""
    LIMIT = 512 * 1024

    def __init__(self, game, folder):
        import queue
        self.path = os.path.join(folder, "race-" + game + ".log")
        self.queue = queue.Queue(256)
        self.stop = threading.Event()
        self.lost = 0
        self.seen = {}
        self.last = {}
        self.sid = None
        self.lap = "-"
        self.beat = self.sample_at = self.moved = time.monotonic()
        self.elapsed = None
        self.peak = 0.
        self.probe = PerfProbe(game)
        self.worker = threading.Thread(target=self.run, name="RaceLog", daemon=True)
        self.emit("Старт", APP_VERSION, game)
        self.worker.start()

    def emit(self, *fields):
        try:
            self.queue.put_nowait((time.time(), self.lap, fields))
        except Exception:
            self.lost += 1

    def change(self, name, value):
        if self.seen.get(name) != value:
            self.seen[name] = value
            self.emit(name, value)

    def rare(self, name, detail):
        now = time.monotonic()
        key = (name, detail)
        if now >= self.last.get(key, 0):
            if len(self.last) >= 512:
                self.last.clear()
            self.last[key] = now + 15
            self.emit(name, detail)

    def error(self, area, exc):
        tb = exc.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        self.rare("Ошибка " + area, f"{type(exc).__name__} {getattr(exc,'errno',None) or ''} строка {tb.tb_lineno if tb else '?'}")

    def tick(self, frame, ok, age, radio, cfg):
        now = time.monotonic()
        if now-self.beat > 1:
            self.emit("Пауза цикла, с", round(now-self.beat,2))
        self.peak = max(self.peak, now - self.beat)
        self.beat = now
        if now < self.sample_at:
            return
        self.sample_at = now + .5
        try:
            if not frame or not ok or age >= 1.5:
                self.change("Телеметрия", "нет свежих данных" if self.sid else "ожидание игры")
                self.moved = now
                return
            sid = (frame.get("session_start"), frame.get("track"), frame.get("kind"))
            me = next((c for c in frame.get("cars", ()) if c.get("player")), {})
            self.lap = me.get("laps", "-")
            if self.sid != sid:
                self.sid = sid
                self.seen.clear()
                self.last.clear()
                self.moved = now
                self.emit("Сессия", frame.get("game"), sid[2], sid[1], "статистика",cfg.get("stats",True))
            elapsed = frame.get("elapsed")
            if elapsed != self.elapsed or not frame.get("in_realtime", True) or me.get("garage"):
                self.elapsed, self.moved = elapsed, now
            invalid = [k for k in ("speed","fuel") if not isinstance(me.get(k), (int,float))
                       or not math.isfinite(me[k]) or me[k] < 0]
            state = ("нет данных пилота" if not me.get("has_tel") else
                     "проверить " + ",".join(invalid) if invalid else
                     "время стоит более 5 с, возможна пауза" if now-self.moved > 5 else "поток активен")
            self.change("Телеметрия", state)
            mode = ("выключена" if not cfg.get("radio_enabled") else "смена пилота" if frame.get("teammate_driving")
                    else "вне заезда" if frame.get("in_realtime") is False and sid[2]!="QUALIFYING"
                    else "приглушена" if radio.muted else "только текст" if cfg.get("radio_text") else "звук")
            self.change("Рация", (cfg.get("radio_pack"), mode, cfg.get("radio_volume"), cfg.get("radio_mode")))
            if cfg.get("radio_enabled"):
                for label, plan in (("Предложение",radio.contact.proposal),("План",radio.contact.plan)):
                    if plan:
                        self.change(label, (plan.get("reason"),plan.get("target"),plan.get("count")))
                    else:
                        self.seen.pop(label,None)
        except Exception as exc:
            self.error("диагностики", exc)

    def forecast(self, data):
        log = data.get("forecast", {})
        for key, label in (("pits","Пит, с"),("tyres","Шины, %"),("fuel","Финиш, л")):
            rows = log.get(key)
            if not rows:
                continue
            row = rows[-1] if isinstance(rows,list) else rows
            pred, actual = row.get("pred"), row.get("actual")
            if isinstance(pred,(float,int)) and isinstance(actual,(float,int)):
                wheel = row.get("wheel")
                side = ("ПЛ","ПП","ЗЛ","ЗП")[wheel] if type(wheel)==int and 0<=wheel<4 else ""
                index = len(rows) if isinstance(rows,list) else 1
                self.change(label, f"№{index} {side} прогноз {pred} факт {actual} разница {actual-pred:+.2f}")

    def write(self):
        lines = []
        while len(lines)<256 and not self.queue.empty():
            stamp, lap, fields = self.queue.get_nowait()
            msg = " | ".join(str(x) for x in fields).replace("\n"," ").replace("\r"," ")
            lines.append(time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(stamp))+f" кр.{lap} | {msg[:400]}\n")
        if not lines:
            return
        if self.lost:
            lines.append(f"Пропущено записей: {self.lost}\n")
            self.lost = 0
        os.makedirs(os.path.dirname(self.path),exist_ok=True)
        raw = "".join(lines).encode("utf8","replace")
        if os.path.exists(self.path) and os.path.getsize(self.path)+len(raw)>self.LIMIT:
            os.replace(self.path,self.path+".1")
        with open(self.path,"ab") as f:
            f.write(raw)

    def run(self):
        start, cpu = time.monotonic(), time.process_time()
        stalled = False
        while True:
            done = self.stop.wait(2)
            try:
                now = time.monotonic()
                if now-self.beat > 3 and not stalled and not done:
                    self.emit("Цикл оверлея не отвечает более 3 с")
                    stalled = True
                if now-self.beat < 3 and stalled:
                    self.emit("Цикл возобновился")
                    stalled = False
                if now-start >= 30 or done:
                    used = time.process_time()
                    self.emit("Нагрузка",f"CPU {(used-cpu)*100/max(.1,now-start):.1f}% одного ядра",
                              f"пауза до {self.peak*1000:.0f} мс",self.probe.resources(light=True))
                    self.peak = 0.
                    start, cpu = now, used
                self.write()
            except Exception:
                self.lost += 1
            if done:
                return

    def close(self):
        self.emit("Завершение")
        self.stop.set()
        self.worker.join(.4)


race_log = None


class PerfProbe:
    """Замер времени кадра по окнам (флаг --profile или «Замер скорости» в лаунчере). Раз в 10 с пишет logs/perf-<игра>.log:
    сколько раз в секунду окно перерисовывается, сколько миллисекунд в среднем/максимум это занимает и какую долю секунды съедает.
    Основа для оптимизации: видно, какое окно тормозит оверлей на конкретном ПК."""
    PERIOD = 10.0

    def __init__(self, game):
        self.stats = {}                                  # имя -> [число, сумма, максимум]
        self.t0 = time.perf_counter()
        self.ticks = [0, 0.0, 0.0]                       # главный цикл: число, суммарное время, максимум паузы между тиками
        self.last_tick = None
        self.path = os.path.join(HERE, "logs", f"perf-{game}.log")
        self.cpu_start = time.process_time()
        self.render_cpu = {}
        self.overlay = None

    def wrap(self, name, fn):
        def timed(*a, **k):
            t = time.perf_counter()
            try:
                return fn(*a, **k)
            finally:
                dt = time.perf_counter() - t
                st = self.stats.setdefault(name, [0, 0.0, 0.0])
                st[0] += 1
                st[1] += dt
                st[2] = max(st[2], dt)
        return timed

    def tick(self, busy):
        now = time.perf_counter()
        if self.last_tick is not None:
            self.ticks[2] = max(self.ticks[2], now - self.last_tick)
        self.last_tick = now
        self.ticks[0] += 1
        self.ticks[1] += busy
        if now - self.t0 >= self.PERIOD:
            self.flush(now)

    root = None

    def resources(self, light=False):
        """Расход ресурсов процесса: если за долгую сессию что-то растёт, это видно по строке (память, GDI/USER-объекты, потоки, картинки и команды Tk)."""
        parts = []
        try:
            if os.name == "nt":
                class PMC(ctypes.Structure):
                    _fields_ = [("cb", ctypes.c_ulong), ("pf", ctypes.c_ulong), ("peak", ctypes.c_size_t), ("ws", ctypes.c_size_t),
                                ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                                ("pagefile", ctypes.c_size_t), ("peakpf", ctypes.c_size_t), ("private", ctypes.c_size_t)]
                k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                k32.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
                u32.GetGuiResources.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                h = k32.GetCurrentProcess()
                pmc = PMC()
                pmc.cb = ctypes.sizeof(PMC)
                if k32.K32GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    parts.append(f"память {pmc.ws / 1048576:.0f} МБ, выделено процессу {pmc.private / 1048576:.0f} МБ")
                parts.append(f"GDI {u32.GetGuiResources(h, 0)} USER {u32.GetGuiResources(h, 1)}")
        except Exception:                                # noqa: BLE001
            pass
        if light:
            return "; ".join(parts)
        try:
            import gc as _gc
            parts.append(f"потоков {threading.active_count()}, объектов Python {len(_gc.get_objects())}")
        except Exception:                                # noqa: BLE001
            pass
        try:
            tk_ = self.root.tk
            n = lambda *a: len(tk_.splitlist(tk_.call(*a)))
            parts.append(f"Tk: картинок {n('image', 'names')}, команд {n('info', 'commands')}, шрифтов {n('font', 'names')}")
        except Exception:                                # noqa: BLE001
            pass
        return "ресурсы: " + "; ".join(parts) if parts else ""

    def cpu_report(self, span):
        now = time.process_time()
        cpu = [f"Python {(now-self.cpu_start)*100/span:.1f}%"]
        self.cpu_start = now
        overlay = self.overlay
        if overlay is not None and os.name=="nt":
            for label,host in (("панели",getattr(overlay,"_native_panel_host",None)),
                               ("карта",getattr(overlay.map,"_native",None))):
                if host is None or not host.alive():
                    self.render_cpu.pop(label,None)
                    continue
                try:
                    proc = host.proc
                    times = [ctypes.c_ulonglong() for _ in range(4)]
                    if ctypes.windll.kernel32.GetProcessTimes(ctypes.c_void_p(int(proc._handle)),
                                                            *[ctypes.byref(t) for t in times]):
                        value = (times[2].value+times[3].value)/10_000_000
                        pid,prev = self.render_cpu.get(label,(proc.pid,0))
                        self.render_cpu[label] = (proc.pid,value)
                        cpu.append(f"Rust {label} {(value-(prev if pid==proc.pid else 0))*100/span:.1f}%")
                except (OSError,ValueError,AttributeError,ctypes.ArgumentError):
                    continue
        return f"v{APP_VERSION} CPU (% одного ядра): "+", ".join(cpu)

    def report(self, span):
        rows = sorted(self.stats.items(), key=lambda kv: -kv[1][1])
        n, busy, gap = self.ticks
        out = [time.strftime("%H:%M:%S"), f"главный цикл: {n / span:5.1f} тиков/с, занят {busy / span * 100:4.1f}% времени, самая длинная пауза {gap * 1000:.0f} мс",
               f"{'окно':<22}{'кадров/с':>9}{'сред. мс':>10}{'макс. мс':>10}{'доля, %':>9}"]
        for name, (c, tot, mx) in rows:
            out.append(f"{name:<22}{c / span:>9.1f}{tot / c * 1000:>10.2f}{mx * 1000:>10.1f}{tot / span * 100:>9.1f}")
        out.append(self.cpu_report(span))
        res = self.resources()
        if res:
            out.append(res)
        return "\n".join(out) + "\n"

    def flush(self, now):
        span = max(0.001, now - self.t0)
        text = self.report(span)
        self.stats, self.t0, self.ticks = {}, now, [0, 0.0, 0.0]
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
            if os.path.getsize(self.path) > 400_000:         # лог не раздуваем: оставляем хвост
                with open(self.path, encoding="utf-8") as f:
                    tail = f.read()[-150_000:]
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write(tail)
        except OSError:
            pass


class RelativeWindow:
    """Отдельное окно «релатив»: 3 машины впереди по трассе, вы, 3 позади."""
    NATIVE_PANEL = 0

    def native_eligible(self):
        m = self.main._m
        if m.cfg.get("panel_renderer", "rust") != "rust":
            self._native_panel_failed = False
            return False
        sx,sy = stretch_get(m.cfg,self.ON)
        return (os.name=="nt" and m.locked and self.top.winfo_viewable() and not m.hid(self.ON)
                and not getattr(self,"_native_panel_failed",False)
                and 0 < self.width*sx <= 2400 and 0 < self.height*sy <= 1800
                and (self.NATIVE_PANEL in (8,9,10,11) or (sx,sy)==(1.,1.)))

    def stop_native_panel(self):
        native = getattr(self, "_native_panel", None)
        if native is None:
            return
        native.hide_panel(self.NATIVE_PANEL)
        self._native_panel = None
        self._sig = None
        m = self.main._m
        if self.ON=="radar":
            self._radar_key = None
            self._ws_alpha = None
            self.top.attributes("-alpha",0.0)
            self.canvas.back_want = True
        else:
            m.apply_op(self.top, self.canvas, m.hid(self.ON) or not m.cfg.get(self.ON, True),
                       m.op(self.ON, m.cfg["alpha"]))

    def draw_native_panel(self, frame):
        if not self.native_eligible():
            return False
        m, canvas = self.main._m, self.canvas
        try:
            native = getattr(self, "_native_panel", None)
            now = time.monotonic()
            if native is None:
                native = getattr(m, "_native_panel_host", None)
                if native is None or not native.alive():
                    if not m.native_renderer_ready():
                        return False
                    if native is not None:
                        native.close()
                    m._native_panel_host = native = NativeMap(os.path.join(HERE, RENDERER_FILE))
                self._native_panel = native
                self._native_panel_since = now
            last_frame = native.panel_frames.get(self.NATIVE_PANEL, 0)
            if not native.alive() or now - max(self._native_panel_since, last_frame) > 3:
                raise OSError("нет кадров от Rust")
            commands = _PanelRec()
            commands.back = canvas.back
            commands._back_alpha = getattr(canvas,"_back_alpha",1)
            self.canvas = commands
            try:
                if self.ON=="radar":
                    (self.draw_ir if self._ir else self.draw_canvas)(*frame)
                else:
                    self.draw(frame)
            finally:
                self.canvas = canvas
            op = m.op(self.ON, m.cfg["alpha"])
            mode = m.cfg.get("opacity_mode", "background" if m.cfg.get("op_bg_only", True) else "window")
            bg_only = self.rounded and mode == "background"
            background = (BG, HDR_BG, ROW_A, ROW_B, ME_BG, BORDER)
            opacity = 255 if bg_only else round(op*255)
            coverage = round(min(1.0,op/.94)*255) if bg_only else 255
            if self.ON=="radar":
                opacity = round(self._ws_alpha*255)
                coverage = 255 if self._ir or not self.rounded else 87
                background = (RADAR_BG,)
            elif self.ON=="speedo":
                background += (self.LBG,)
            elif self.ON=="delta":
                background += (self.DARK,)
            size = self.width,self.height
            sx,sy = stretch_get(m.cfg,self.ON)
            if (sx,sy)!=(1.,1.):
                size = max(40,round(self.width*sx)),max(30,round(self.height*sy))
                commands.scale = (sx,sy)
            native.submit_panel(self.NATIVE_PANEL,(self.top.winfo_rootx(),self.top.winfo_rooty()),
                                size,opacity,commands,background,coverage)
            if not last_frame:
                return False
            canvas.back_want = False
            canvas.back_vis(False)
            self.top.attributes("-alpha", 0.0)
            return True
        except (OSError, ValueError, RuntimeError, tk.TclError, struct.error, OverflowError) as err:
            self.stop_native_panel()
            self._native_panel_failed = True
            print(f"{OVERLAY_NAMES[self.ON]}: возвращаю обычную отрисовку, Rust недоступен ({err})")
            return False

    AHEAD, BEHIND = 3, 3
    POS, ON = ("rel_x", "rel_y"), "relative"        # ключи конфигурации: положение и «включено ли»
    COLS = [("pos", 2.6, "e"), ("num", 3.8, "e"), ("name", 16.0, "w"), ("irat", 13.5, "e"), ("gap", 7.0, "e"), ("tag", 4.4, "e")]

    def __init__(self, main):
        self.main, cfg = ScaledMain(main, self), main.cfg
        self.top = t = tk.Toplevel(main.root)
        t.title("Relative")
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.attributes("-alpha", cfg.get("op_" + self.ON, cfg["alpha"]))
        self.rounded = main.rounded
        t.configure(bg=KEY if self.rounded else BG)
        if self.rounded:
            try:
                t.attributes("-transparentcolor", KEY)
            except Exception:
                self.rounded = False
                t.configure(bg=BG)
        t.geometry(f"+{cfg[self.POS[0]]}+{cfg[self.POS[1]]}")
        self.canvas = BgCanvas(t, width=420, height=300, bg=KEY if self.rounded else BG, highlightthickness=0)
        self.canvas.pack()
        self._sig = None
        self.build()
        if not getattr(self, "_wheel", False):          # колесо мыши — масштаб окна (как у карты)
            self._wheel = True
            self.canvas.bind("<MouseWheel>", lambda e, k="scale_" + self.ON: self.wheel(k, 0.05 if e.delta > 0 else -0.05))
        for w in (t, self.canvas):
            w.bind("<ButtonPress-1>", self.drag_start)
            w.bind("<B1-Motion>", self.drag_move)
            w.bind("<ButtonRelease-1>", self.drag_end)
        self.canvas.bind("<Motion>", lambda e: set_edge_cursor(self.canvas, self.main.locked, e))
        self._stretch_hooks()
        if not cfg.get(self.ON, True):
            t.withdraw()

    def _stretch_hooks(self):
        """Независимое растяжение по ширине и высоте: после каждой перерисовки и перестройки подгоняем размер."""
        c = self.canvas
        od, ob, ot = c.delete, self.build, self.tick
        self._fresh = False

        def delete(*a, **k):
            if a and a[0] == "all":
                self._fresh = True
            return od(*a, **k)

        def build(*a, **k):
            r = ob(*a, **k)
            self.stretch_size()
            return r

        def tick(*a, **k):
            r = ot(*a, **k)
            if self._fresh:
                self._fresh = False
                self.stretch_items()
            return r
        c.delete, self.build, self.tick = delete, build, tick
        self.stretch_size()

    def stretch_size(self):
        stretch_apply(self.canvas, self.main._m.cfg, self.ON, self.width, self.height, False)

    def stretch_items(self):
        stretch_apply(self.canvas, self.main._m.cfg, self.ON, self.width, self.height, True)

    def wheel(self, key, d):
        m = self.main._m
        m.cfg[key] = round(max(0.5, min(3.0, float(m.cfg.get(key, 1.0)) + d)), 2)
        self.build()
        m.save()

    def opf(self):
        """Множитель прозрачности для окон со своей логикой прозрачности (радар, огни, лимитер)."""
        try:
            value = max(0.0, min(1.0, float(self.main.cfg.get("op_" + self.ON, 1.0))))
            return value if self.main.locked or value else 0.45
        except (TypeError, ValueError):
            return 1.0

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        self.ahead = max(0, min(8, int(m.cfg.get("rel_ahead", self.AHEAD))))
        self.behind = max(0, min(8, int(m.cfg.get("rel_behind", self.BEHIND))))
        hide = set(m.cfg.get("rel_hide", []))
        if getattr(m, "game", "") != "iracing":
            hide.add("irat")                                    # iRating и лицензия есть только в iRacing
        self.h_title, self.h_foot = int(self.rh * 1.5), int(self.rh * 0.45)
        self.x_of, self.w_of, x = {}, {}, 14
        for key, w, _ in self.COLS:
            if key in hide:
                continue
            self.x_of[key], self.w_of[key] = x, int(w * self.cw)
            x += int(w * self.cw) + int(self.cw * 0.9)
        self.width = max(x + 6, int(self.cw * 24))
        self.height = self.h_title + self.rh * (self.ahead + 1 + self.behind) + self.h_foot
        self.canvas.config(width=self.width, height=self.height)
        self._sig = None

    def fit_on_screen(self):
        """Если окно оказалось за краем экрана — возвращаем его в видимую область."""
        try:
            bx, by, bw, bh = screen_bounds(self.top)
            x, y = int(self.main.cfg[self.POS[0]]), int(self.main.cfg[self.POS[1]])
        except (TypeError, ValueError, KeyError):
            return
        # Before the first map Tk reports a 1x1 window. The canvas already has
        # its final stretched size, also used by the native panel renderer.
        width, height = self.width, self.height
        try:
            width, height = (int(float(self.canvas.cget(k))) for k in ("width","height"))
        except (AttributeError,TypeError,ValueError,tk.TclError):
            pass
        nx, ny = max(bx, min(x, bx + bw - width)), max(by, min(y, by + bh - height))
        if (nx, ny) != (x, y):
            self.main.cfg[self.POS[0]], self.main.cfg[self.POS[1]] = nx, ny
            self.top.geometry(f"+{nx}+{ny}")

    def drag_start(self, e):
        if self.main.locked:
            return
        z = grip_zone(self.canvas, e)
        self._resizing = z is not None
        if self._resizing:
            self.main._m.resize_begin(self.ON, self.canvas, e, self.top, z)
            return
        self._dx, self._dy = e.x_root - self.top.winfo_x(), e.y_root - self.top.winfo_y()

    def drag_move(self, e):
        if self.main.locked:
            return
        if getattr(self, "_resizing", False):
            self.main._m.resize_drag(e)
            return
        nx, ny = e.x_root - self._dx, e.y_root - self._dy
        if not e.state & 0x1:                                  # Shift зажат — без магнита
            nx, ny = self.main.snap_pos(self.top, nx, ny)
        self.top.geometry(f"+{nx}+{ny}")

    def drag_end(self, e):
        if getattr(self, "_resizing", False):
            self._resizing = False
            self.main._m.resize_end()
        else:
            self.main.save()

    def panel(self, y1, y2, fill, top=False, bottom=False):
        W, R, c = self.width, self.R, self.canvas
        if R and (top or bottom):
            draw_rrect(c, 0, y1, W - 1, y2, R, fill=fill)
            if top and not bottom:
                c.create_rectangle(0, y1 + R, W, y2, fill=fill, outline="")
            elif bottom and not top:
                c.create_rectangle(0, y1, W, y2 - R, fill=fill, outline="")
        else:
            c.create_rectangle(0, y1, W, y2, fill=fill, outline="")

    def text(self, key, y, s, fill=FG, font=None):
        _, _, anchor = next(c for c in self.COLS if c[0] == key)
        x = self.x_of[key] + (self.w_of[key] if anchor == "e" else 0)
        self.canvas.create_text(x, y, text=s, fill=fill, anchor=anchor, font=font or self.main.font)

    def tick(self, frame, ver):
        sig = (self.main.cfg["font"], self.main.locked, int(time.time() * 6))
        if sig != self._sig:
            self._sig = sig
            self.draw(frame)

    def draw(self, frame):
        m, c, rh, W = self.main, self.canvas, self.rh, self.width
        c.delete("all")
        rel = relative_cars(frame, self.ahead, self.behind)
        pos = {}
        if frame:
            for i, car in enumerate(order_cars(frame["cars"], frame["kind"] in TIMED_KINDS)):
                pos[car["key"]] = i + 1

        # ---------- шапка ----------
        self.panel(0, self.h_title, HDR_BG, top=True)
        cy = self.h_title // 2
        c.create_rectangle(14, cy - int(rh * 0.42), 18, cy + int(rh * 0.42), fill=MARK, outline="")
        c.create_text(28, cy, text="РЕЛАТИВ", fill=FG, anchor="w", font=m.bold)
        hint = "РЕЖИМ ПЕРЕМЕЩЕНИЯ" if not m.locked else "ПО ТРАССЕ"
        c.create_text(W - 14, cy, text=hint, fill=ACCENT if not m.locked else DIM, anchor="e", font=m.small)
        c.create_rectangle(0, self.h_title - 3, W, self.h_title, fill=ACCENT, outline="")

        # ---------- строки ----------
        slots = ([None] * (self.ahead - len(rel[1])) + list(rel[1]) + ["me"] + list(rel[2]) +
                 [None] * (self.behind - len(rel[2]))) if rel else [None] * (self.ahead + 1 + self.behind)
        y = self.h_title
        for i, slot in enumerate(slots):
            cyr = y + rh // 2
            is_me = slot == "me"
            c.create_rectangle(0, y, W, y + rh, fill=ME_BG if is_me else (ROW_A if i % 2 == 0 else ROW_B), outline="")
            if is_me:
                c.create_rectangle(0, y, W - 1, y + rh, outline=ME_EDGE)
            if slot is not None:
                car, gap, lapflag = (rel[0], 0.0, 0) if is_me else slot
                ccol = class_color(car["cls"])
                c.create_rectangle(0, y + 3, 5, y + rh - 3, fill=ccol, outline="")
                if "pos" in self.x_of:
                    self.text("pos", cyr, str(pos.get(car["key"], "")), FG, m.bold)
                if "num" in self.x_of:
                    nx = self.x_of["num"]
                    draw_rrect(c, nx - 4, y + 5, nx + self.w_of["num"] + 6, y + rh - 5, 5, fill=BADGE, outline=BORDER)
                    c.create_rectangle(nx - 4, y + 9, nx - 1, y + rh - 9, fill=ccol, outline="")
                    self.text("num", cyr, car["number"] or "-", FG, m.bold)
                self.text("name", cyr, car["driver"].upper()[:20], FG, m.bold if is_me else m.font)
                if "irat" in self.x_of:
                    draw_irat(c, car, self.x_of["irat"] + self.w_of["irat"], cyr, m.small, rh)
                if is_me:
                    self.text("gap", cyr, "ВЫ", ACCENT, m.bold)
                else:
                    gcol = "#ff7a7a" if lapflag > 0 else "#6ab7ff" if lapflag < 0 else FG   # красный — круг впереди, синий — позади
                    self.text("gap", cyr, fmt_rel_gap(gap), gcol)
                if "tag" in self.x_of and (car["in_pits"] or car["garage"]):
                    self.text("tag", cyr, "PIT", ACCENT, m.bold)
            y += rh

        # ---------- подвал / сообщения ----------
        self.panel(y, y + self.h_foot, HDR_BG, bottom=True)
        if rel is None:
            msg = "жду данные игры" if not frame else "вас нет на трассе"
            c.create_text(W // 2, self.h_title + rh * max(1, self.ahead) + rh // 2, text=msg, fill=DIM, font=m.small)
        if self.R:
            draw_rrect(c, 0, 0, W - 1, self.height - 1, self.R, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, self.height - 1, outline=BORDER)


def wheel_geometry(cx, cy, r, angle_deg):
    """Точки для значка руля: концы трёх спиц и красной метки обода (угол — по часовой стрелке от верха)."""
    def pt(a, k):
        rad = math.radians(a)
        return (cx + r * k * math.sin(rad), cy - r * k * math.cos(rad))
    a = angle_deg
    return {"spokes": [(pt(a - 90, 0.86)), (pt(a + 90, 0.86)), (pt(a + 180, 0.86))],
            "mark": (pt(a, 0.80), pt(a, 1.0))}


_WHEEL_WARM = None


@lru_cache(maxsize=8)
def wheel_rotation_base(style, size):
    return wheels.base_image(style, size).resize((size * 2, size * 2), Image.Resampling.LANCZOS)


@lru_cache(maxsize=720)
def wheel_pil(style, size, ang):
    """Картинка руля для угла: из набора, который считается в фоне, а если ещё не готова — прямо сейчас."""
    if ang == 0:
        return wheels.render(style, size, ang)
    image = wheel_rotation_base(style, size).rotate(-ang, resample=Image.Resampling.BICUBIC)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def wheel_warm(style, size):
    """Один раз на (вид, размер): в фоновом потоке считаем руль для всех углов, начиная с близких к прямому положению.
    Иначе каждый новый угол при вращении рендерился в главном потоке (~20 мс) — руль заметно отставал."""
    global _WHEEL_WARM
    k = (style, size)
    if (_WHEEL_WARM and _WHEEL_WARM[0] == k) or wheels is None:
        return
    request = _WHEEL_WARM = (k, object())

    def work():
        for a in sorted(range(360), key=lambda v: min(v, 360 - v)):
            if _WHEEL_WARM is not request:
                return
            try:
                wheel_pil(style, size, a)
            except Exception:
                return
            time.sleep(0.002)                                   # не отбираем процессор у отрисовки
    threading.Thread(target=work, daemon=True).start()


class PedalsWindow(RelativeWindow):
    """Окно ввода: передача, скорость, руль, график газа/тормоза, столбики педалей."""
    NATIVE_PANEL = 8
    POS, ON = ("ped_x", "ped_y"), "pedals"
    SECONDS = 8.0                                   # сколько секунд показывает график
    THR, BRK, ABS, CLU = "#2ee26d", "#ff3b30", "#ffc107", "#4a90ff"

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        u, sz, fam = self.rh, m.cfg["font"], m.family
        self.u = u
        try:
            self.seconds = max(2.0, min(30.0, float(m.cfg.get("ped_seconds", self.SECONDS))))
        except (TypeError, ValueError):
            self.seconds = self.SECONDS
        self.f_gear = tkfont.Font(family=fam, size=int(sz * 3.2), weight="bold")
        self.f_speed = tkfont.Font(family=fam, size=int(sz * 1.7), weight="bold")
        self.led_h = int(u * 0.62) if m.cfg.get("shiftlight", True) else 0
        self.height = int(u * 3.7) + self.led_h
        self.gear_w, self.speed_w = int(u * 1.7), int(u * 2.5)
        self.wheel_d = int(self.height * 0.76)
        self.graph_w = int(u * 8.2)
        self.bar_w, self.bar_gap = int(u * 0.55), int(u * 0.14)
        hide = m.cfg.get("ped_hide", [])
        self.hide = set(hide) if isinstance(hide, list) else set()
        st = m.cfg.get("wheel_style", "round")
        self.style = st if st in ("round", "formula", "gt", "rally", "bar") else "round"
        self.wheel_w = int(self.wheel_d * 2.0) if self.style == "bar" else self.wheel_d
        w = 14
        if "gear" not in self.hide:
            w += self.gear_w
        if "speed" not in self.hide:
            w += self.speed_w
        if "wheel" not in self.hide:
            w += self.wheel_w + 20
        if "graph" not in self.hide:
            w += self.graph_w + 12
        if "bars" not in self.hide:
            w += 3 * self.bar_w + 2 * self.bar_gap
        self.width = max(w + 14, int(u * 7.0))
        self.canvas.config(width=self.width, height=self.height)
        self._graph_active = False
        self._sig = None

    def tick(self, frame, ver):
        inputs = frame.get("inputs") if frame else None
        now = time.monotonic()
        graph_tick = int(now * self.graph_w / self.seconds) if "graph" not in self.hide and self._graph_active else 0
        blink = int(now * 8) if inputs and self.led_h else 0
        if getattr(self,"_native_panel",None) and not self.native_eligible():
            self.stop_native_panel()
        sig = (ver if frame else 0, graph_tick, blink, self.main.locked)
        if sig != self._sig:
            self._sig = sig
            if not self.draw_native_panel(frame):
                self.draw(frame)

    def draw(self, frame):
        m, c, W, H, u, R = self.main, self.canvas, self.width, self.height, self.u, self.R
        c.delete("all")
        if R:
            draw_rrect(c, 0, 0, W - 1, H - 1, R, fill=HDR_BG, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline=BORDER)
        inp = frame.get("inputs") if frame else None
        me = next((x for x in frame["cars"] if x["player"]), None) if frame else None
        L = self.led_h
        cy = L + (H - L) // 2

        # ---------- шифт-лайт ----------
        if L:
            rpm, mx = (inp["rpm"], inp["max_rpm"]) if inp else (0.0, 0.0)
            frac = rpm / mx if mx else 0.0
            n, x0, x1 = 15, 14, W - 14
            gap = 4
            lw_ = (x1 - x0 - gap * (n - 1)) / n
            try:
                s0 = float(m.cfg.get("shift_start", 82)) / 100.0
                f0 = float(m.cfg.get("shift_flash", 98.5)) / 100.0
            except (TypeError, ValueError):
                s0, f0 = 0.82, 0.985
            f0 = max(f0, s0 + 0.02)
            blink = frac >= f0 and int(time.monotonic() * 8) % 2 == 0
            for i in range(n):
                th = s0 + (f0 - 0.005 - s0) * i / (n - 1)
                col = "#2ee26d" if i < 5 else "#ff3b30" if i < 10 else "#4a90ff"
                lit = frac >= th
                if frac >= f0:
                    lit = blink
                lx = x0 + i * (lw_ + gap)
                c.create_rectangle(lx, 8, lx + lw_, L - 4, fill=col if lit else TRACK, outline="")

        hide = self.hide
        # ---------- передача и скорость ----------
        x = 14
        if "gear" not in hide:
            gear = "-" if not inp else "R" if inp["gear"] < 0 else "N" if inp["gear"] == 0 else str(inp["gear"])
            c.create_text(x + self.gear_w // 2, cy, text=gear, fill=ACCENT if inp else DIM, font=self.f_gear)
            x += self.gear_w
        if "speed" not in hide:
            mph = bool(m.cfg.get("speed_mph", False))
            _pl = bool(me and me["in_pits"] and not me["garage"])               # на пит-лейне скорость с десятыми
            kph = f"{me['speed'] * (2.23694 if mph else 3.6):.{1 if _pl else 0}f}" if me else "0"
            sx = x + self.speed_w // 2
            c.create_text(sx, cy - int(u * 0.28), text=kph, fill=FG, font=self.f_speed)
            c.create_line(sx - int(u * 0.5), cy + int(u * 0.22), sx + int(u * 0.5), cy + int(u * 0.22), fill=BORDER)
            c.create_text(sx, cy + int(u * 0.5), text="MPH" if mph else "KPH", fill=DIM, font=m.small)
            x += self.speed_w

        # ---------- руль ----------
        if "wheel" not in hide:
            rng = (inp["range"] if inp and inp["range"] else 540.0)
            angle = (inp["steer"] * rng / 2.0) if inp else 0.0
            self.draw_wheel(c, x, cy, angle, inp["steer"] if inp else 0.0, rng)
            x += self.wheel_w + 20

        # ---------- график ----------
        if "graph" not in hide:
            gx0, gx1, gy0, gy1 = x, x + self.graph_w, L + 10, H - 10
            c.create_rectangle(gx0, gy0, gx1, gy1, fill=BG, outline=BORDER)
            for k in range(1, 4):                                      # горизонтальные пунктиры 25/50/75 %
                yy = gy1 - (gy1 - gy0) * k / 4
                c.create_line(gx0, yy, gx1, yy, fill=BORDER, dash=(3, 4))
            for k in range(1, 4):                                      # вертикальные линии
                xx = gx0 + (gx1 - gx0) * k / 4
                c.create_line(xx, gy0, xx, gy1, fill=BORDER)
            now = time.monotonic()
            t0 = now - self.seconds
            hist = []
            with lock:
                for h in reversed(state["history"]):
                    if h[0] < t0 - 0.3:
                        break
                    hist.append(h)
            hist.reverse()
            self._graph_active = len(hist) >= 2
            if len(hist)>=2 and isinstance(c,_PanelRec):
                c.create_graph(gx0,gx1,gy1-2,gy1-gy0-4,(gx1-gx0)/self.seconds,t0,hist,
                               colors=(self.THR,self.BRK,self.ABS,self.CLU))
            elif len(hist) >= 2:
                rate, height = (gx1 - gx0) / self.seconds, gy1 - gy0 - 4
                bottom = gy1 - 2
                gas, clutch, brakes = [], [], []
                show_clutch = any(h[3] > 0.02 for h in hist)
                run, run_abs = [], hist[0][4]
                for sample, thr, brk, clu, abs_on, _ in hist:
                    px = min(gx1, max(gx0, int(gx0 + (sample - t0) * rate)))
                    gas.extend((px, int(bottom - thr * height)))
                    if show_clutch:
                        clutch.extend((px, int(bottom - clu * height)))
                    point = (px, int(bottom - brk * height))
                    if abs_on != run_abs:                             # обе линии встречаются на границе срабатывания ABS
                        run.extend(point)
                        brakes.append((run, run_abs))
                        run, run_abs = [], abs_on
                    run.extend(point)
                brakes.append((run, run_abs))
                c.create_line(*gas, fill=self.THR, width=2)
                if clutch:
                    c.create_line(*clutch, fill=self.CLU, width=2)
                for points, abs_on in brakes:
                    if len(points) >= 4:
                        c.create_line(*points, fill=self.ABS if abs_on else self.BRK, width=2)
            elif not inp:
                c.create_text((gx0 + gx1) // 2, cy, text="жду данные игры", fill=DIM, font=m.small)
            x = gx1 + 12

        # ---------- столбики: сцепление, тормоз, газ ----------
        if "bars" not in hide:
            vals = [(inp["clu"] if inp else 0.0, self.CLU), (inp["brk"] if inp else 0.0, self.BRK),
                    (inp["thr"] if inp else 0.0, self.THR)]
            top, bot = L + 10 + int(u * 0.55), H - 10
            for v, col in vals:
                c.create_rectangle(x, top, x + self.bar_w, bot, fill=TRACK, outline="")
                if v > 0.005:
                    c.create_rectangle(x, bot - int((bot - top) * v), x + self.bar_w, bot, fill=col, outline="")
                c.create_text(x + self.bar_w // 2, L + 10 + int(u * 0.27), text=f"{v * 100:.0f}",
                              fill=FG if v > 0.005 else DIM, font=m.small)
                x += self.bar_w + self.bar_gap

    def draw_wheel(self, c, x, cy, angle, steer, rng):
        """Руль выбранного вида; angle — поворот в градусах по часовой стрелке."""
        G = "#b9bcc2"
        r = self.wheel_d // 2
        lw = max(4, int(r * 0.17))
        if self.style == "bar":                                    # полоса: заливка от центра в сторону поворота
            w, h = self.wheel_w, max(8, int(r * 0.5))
            x0, x1 = x + 2, x + 2 + w
            mid = (x0 + x1) // 2
            c.create_rectangle(x0, cy - h // 2, x1, cy + h // 2, fill=TRACK, outline="")
            xe = mid + max(-1.0, min(1.0, steer)) * (w // 2)
            c.create_rectangle(min(mid, xe), cy - h // 2, max(mid, xe), cy + h // 2, fill="#e5322d", outline="")
            c.create_line(mid, cy - h // 2 - 3, mid, cy + h // 2 + 3, fill=G, width=2)
            c.create_text(mid, cy + h // 2 + int(self.u * 0.5), text=f"{angle:+.0f}°", fill=DIM, font=self.main.small)
            return
        if not getattr(Overlay, "_wlogged", False) and (wheels is None and WHEEL_WHY or wheels is not None and self.style not in wheels.STYLES):
            if wheels is not None:
                WHY = f"вид руля «{self.style}» не из списка {wheels.STYLES}"
            else:
                WHY = WHEEL_WHY
            Overlay._wlogged = True
            try:
                os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"), exist_ok=True)
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "wheel.log"), "a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%H:%M:%S')} красивый руль выключен: {WHY}; python={sys.executable}\n")
            except OSError:
                pass
        if wheels is not None and self.style in wheels.STYLES:      # красивый руль-картинка (PIL); при любой ошибке падаем на плоский
            try:
                from PIL import ImageTk
                size = max(24, self.wheel_d)
                variant = (self.style, size)
                if isinstance(c,_PanelRec):
                    if getattr(self,"_sprite_key",None)!=variant:
                        self._wheel_pixels = wheels.render(self.style,size,0).convert("RGBA").tobytes("raw","BGRA")
                        self._sprite_key = variant
                    c.create_sprite(x+r+2,cy,size,size,angle,self._wheel_pixels)
                    return
                if variant != getattr(self, "_wimg_variant", None):
                    self._wimg_variant, self._wimgs = variant, {}
                key = int(round(angle)) % 360
                photo = self._wimgs.get(key)
                if photo is None:
                    wheel_warm(self.style, size)
                    photo = self._wimgs[key] = ImageTk.PhotoImage(wheel_pil(self.style, size, key))
                c.create_image(x + r + 2, cy, image=photo)
                return
            except Exception as _e:
                wheels_fail = True
                if not getattr(Overlay, "_wlogged", False):
                    Overlay._wlogged = True
                    try:
                        import traceback as _tb
                        os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"), exist_ok=True)
                        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "wheel.log"), "a", encoding="utf-8") as fh:
                            fh.write(f"{time.strftime('%H:%M:%S')} руль-картинка не получилась: {_tb.format_exc()}\n")
                    except OSError:
                        pass
        wx = x + r + 2
        a = math.radians(angle)
        ca, sa = math.cos(a), math.sin(a)
        T = lambda px, py: (wx + r * (px * ca - py * sa), cy + r * (px * sa + py * ca))   # точка в долях радиуса -> экран

        def poly(pts, **kw):
            c.create_polygon(*[v for p in pts for v in T(*p)], **kw)

        S, HOLE = "#7c8088", HDR_BG

        def poly(pts, fill=S, smooth=False, outline=""):
            c.create_polygon(*[v for p in pts for v in T(*p)], fill=fill, outline=outline, smooth=smooth)

        def dot(px, py, rr, fill=HOLE):
            x0, y0 = T(px, py)
            c.create_oval(x0 - r * rr, y0 - r * rr, x0 + r * rr, y0 + r * rr, fill=fill, outline="")

        if self.style == "formula":
            # плоский формульный руль: корпус с хватами, экран, кнопки и поворотные переключатели
            poly([(-0.78, -0.62), (-0.45, -0.74), (0.45, -0.74), (0.78, -0.62), (0.95, -0.3), (1.0, 0.35), (0.96, 0.82),
                  (0.84, 0.88), (0.74, 0.8), (0.72, 0.5), (0.55, 0.46), (-0.55, 0.46), (-0.72, 0.5), (-0.74, 0.8),
                  (-0.84, 0.88), (-0.96, 0.82), (-1.0, 0.35), (-0.95, -0.3)], smooth=True)
            poly([(-0.42, -0.5), (0.42, -0.5), (0.42, -0.02), (-0.42, -0.02)], fill=HOLE)
            poly([(-0.36, -0.44), (0.36, -0.44), (0.36, -0.08), (-0.36, -0.08)], fill=S)
            poly([(-0.33, -0.41), (0.33, -0.41), (0.33, -0.11), (-0.33, -0.11)], fill=HOLE)
            for px, py in ((-0.7, -0.2), (-0.7, 0.12), (0.7, -0.2), (0.7, 0.12)):
                dot(px, py, 0.1)
            dot(-0.3, 0.24, 0.12)
            dot(0.3, 0.24, 0.12)
            dot(-0.68, -0.52, 0.05)
            dot(0.68, -0.52, 0.05)
        elif self.style == "gt":
            # GT: массивная пластина со срезом снизу, ступица и два больших окна
            pts = []
            for i in range(41):
                t = 2 * math.pi * i / 40
                pts.append((math.sin(t), min(0.7, -math.cos(t))))
            poly(pts, smooth=False)
            poly([(-0.88, -0.2), (-0.62, -0.58), (-0.28, -0.4), (-0.3, 0.12), (-0.5, 0.42), (-0.82, 0.36)], fill=HOLE, smooth=True)
            poly([(0.88, -0.2), (0.62, -0.58), (0.28, -0.4), (0.3, 0.12), (0.5, 0.42), (0.82, 0.36)], fill=HOLE, smooth=True)
            dot(0, 0.02, 0.27, S)
            dot(0, 0.02, 0.22, HOLE)
            dot(0, 0.02, 0.18, S)
            dot(0, -0.62, 0.05)
            dot(-0.12, 0.5, 0.05)
            dot(0.12, 0.5, 0.05)
        elif self.style == "rally":
            # ралли: круглый обод с жёлтой меткой сверху, ступица с четырьмя отверстиями и три спицы
            c.create_oval(wx - r, cy - r, wx + r, cy + r, outline=S, width=max(4, int(r * 0.24)))
            for ang in (-90, 90, 180):
                e = T(math.sin(math.radians(ang)) * 0.9, -math.cos(math.radians(ang)) * 0.9)
                c.create_line(wx, cy, *e, fill=S, width=max(4, int(r * 0.26)))
            poly([(-0.42, -0.3), (-0.2, -0.46), (0.2, -0.46), (0.42, -0.3), (0.42, 0.3), (0.2, 0.46), (-0.2, 0.46), (-0.42, 0.3)], smooth=True)
            dot(0, 0, 0.12)
            for px, py in ((-0.27, -0.27), (0.27, -0.27), (-0.27, 0.27), (0.27, 0.27)):
                dot(px, py, 0.05)
            poly([(-0.1, -1.04), (0.1, -1.04), (0.1, -0.78), (-0.1, -0.78)], fill="#ffb300")
        else:                                                      # классика
            geo = wheel_geometry(wx, cy, r, angle)
            c.create_oval(wx - r, cy - r, wx + r, cy + r, outline=G, width=lw)
            for (ex, ey) in geo["spokes"]:
                c.create_line(wx, cy, ex, ey, fill=G, width=max(3, lw - 1))
            c.create_oval(wx - 4, cy - 4, wx + 4, cy + 4, fill=G, outline="")
            (x1, y1), (x2, y2) = geo["mark"]
            c.create_line(x1, y1, x2, y2, fill="#e5322d", width=lw)
            return


class _Rec:
    """Записывает вызовы create_* и потом воспроизводит их на холсте — так неизменный слой карты считается один раз, а не 60 раз в секунду."""
    def __init__(self):
        self.ops = []

    def __getattr__(self, name):
        if name.startswith("create_"):
            def f(*a, **k):
                self.ops.append((name, a, k))
            return f
        raise AttributeError(name)

    def play(self, c):
        for n, a, k in self.ops:
            getattr(c, n)(*a, **k)


class _PanelRec(_Rec):
    back = None
    _back_alpha = 1

    def delete(self, tag):
        if tag != "all":
            raise ValueError(f"Rust: выборочное удаление команды {tag} не поддерживается")
        self.ops.clear()


def map_keyed_image(image, keyed):
    """На окне с цветовым ключом полупрозрачные пиксели смешиваются с KEY.
    Убираем этот ореол по силуэту, сохраняя сглаживание цветов внутри карты."""
    if keyed:
        image.putalpha(image.getchannel("A").point([0] * 128 + [255] * 128))
    return image


class TrackRaster:
    """Рисует ленту в повышенном разрешении. На холсте это одна картинка."""

    def __init__(self, side, scale=None):
        self.side = side
        self.scale = scale or (3 if side <= 500 else 2)
        self.image = Image.new("RGBA", (side * self.scale, side * self.scale))
        self.draw = ImageDraw.Draw(self.image)

    def create_line(self, *coords, fill, width, **_):
        s = self.scale
        pts = [(round(x * s), round(y * s)) for x, y in zip(coords[::2], coords[1::2])]
        w = round(width * s)
        self.draw.line(pts, fill=fill, width=w, joint="curve")
        r = w / 2.0
        for x, y in (pts[0], pts[-1]):
            self.draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)

    def photo(self, canvas, previous=None, fast=False, keyed=False):
        small = self.image.reduce(self.scale) if fast else self.image.resize(
            (self.side, self.side), Image.Resampling.LANCZOS)
        map_keyed_image(small, keyed)
        if previous is not None and previous.width() == self.side:
            previous.paste(small)
            return previous
        return ImageTk.PhotoImage(small, master=canvas)


def _lum(col):
    try:
        r, g, b = int(col[1:3], 16), int(col[3:5], 16), int(col[5:7], 16)
    except (ValueError, IndexError):
        return 0.0
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255.0


class MapWindow(RelativeWindow):
    """Карта трассы без рамки: рисуется по вашему проезду, затем уточняется; на ней все машины.
    Три вида: полная карта, линейная (круг как полоса) и местная (участок вокруг вашей машины). Рисуется до 60 кадров в секунду."""
    POS, ON = ("map_x", "map_y"), "trackmap"

    def mode(self):
        v = self.main.cfg.get("map_mode", "full")
        return v if v in ("full", "linear", "local") else "full"

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        self.side = int(self.rh * 11.6 * max(0.5, min(3.0, float(m.cfg.get("map_scale", 1.0)))))
        self.tw = max(8, int(self.side * 0.030))                     # ширина ленты трассы
        self._mode = self.mode()
        self._bare = True                                            # рамки и заголовка нет ни в одном виде
        self.h_title = self.h_foot = 0
        self.gx = 0
        self._fonts = {}
        self.f_turn = tkfont.Font(family=m.family, size=max(8, int(m.cfg["font"] * 0.72)), weight="bold")
        self.f_lab = tkfont.Font(family=m.family, size=max(7, int(m.cfg["font"] * 0.6)), weight="bold")
        if not getattr(self, "_wheel", False):
            self._wheel = True
            self.canvas.bind("<MouseWheel>", lambda e: m.scale_map(0.1 if e.delta > 0 else -0.1))
        if self._mode == "linear":
            self.width = int(self.side * 1.55) + 28
            self.lane_h = int(self.rh * 1.0)
            self.height = int(self.rh * 1.6) + 3 * self.lane_h
        else:
            self.width = self.height = self.side
        self.canvas.config(width=self.width, height=self.height)
        self._sig = None
        self._static_key = None
        self._dots = {}
        self._local_track = None
        if not getattr(self, "_fps_on", False):
            self._fps_on = True
            self._t_prev = time.perf_counter()
            self._cpos = {}
            self.top.after(200, self._frame_loop)

    def tick(self, frame, ver):
        cf = self.main.cfg
        if self.mode() != self._mode:
            self.build()

    def _frame_loop(self):
        """Своя развёртка карты: ~60 кадров в секунду, независимо от остального оверлея."""
        t0 = time.perf_counter()
        try:
            m = self.main._m
            if m.cfg.get(self.ON, True) and self.top.winfo_viewable():
                with lock:
                    frame, ok = state["frame"], state["ok"]
                if frame is not None or int(t0 * 4) != getattr(self, "_idle_sig", None):
                    self._idle_sig = int(t0 * 4)
                    if not self.draw_native(frame, ok):
                        self.draw(frame, show_yellows=ok)
                        if self._fresh:
                            self._fresh = False
                            self.stretch_items()
                        move_decor(self.canvas, m.locked, self.R, lambda: m.close_window(self.ON))
            else:
                self.release_native()
        except Exception as e:
            if not getattr(self, "_err", False):
                self._err = True
                print("Карта: ошибка отрисовки:", repr(e))
        self._next_frame, delay = next_frame_delay(getattr(self, "_next_frame", None), t0, time.perf_counter())
        self.top.after(delay, self._frame_loop)

    def release_native(self):
        native = getattr(self, "_native", None)
        if native is not None:
            native.hide()
        if getattr(self, "_native_active", False):
            self._native_active = False
            m = self.main._m
            m.apply_op(self.top, self.canvas, m.hid(self.ON) or not m.cfg.get(self.ON, True),
                       m.op(self.ON, m.cfg["alpha"]))

    def draw_native(self, frame, ok):
        m = self.main._m
        wanted = m.cfg.get("map_renderer") == "rust"
        if not wanted:
            self._native_failed = False
            native = getattr(self, "_native", None)
            if native is not None:
                self.release_native()
                native.close()
                self._native = None
        if (not wanted or not m.locked or self._mode != "full" or not ok or m.hid(self.ON)
                or self.side > 1800 or getattr(self, "_native_failed", False)
                or stretch_get(m.cfg, self.ON) != (1.0, 1.0)):
            self.release_native()
            return False
        snapshot = mapper.snapshot()
        if not snapshot[0]:
            self.release_native()
            return False
        now = time.monotonic()
        native = getattr(self, "_native", None)
        try:
            if native is None:
                if os.name != "nt":
                    raise OSError("требуется Windows")
                if not m.native_renderer_ready():
                    return False
                self._native = native = NativeMap(os.path.join(HERE, RENDERER_FILE))
            if native.hidden:
                self._native_since = now
            if not native.alive() or now - max(self._native_since, native.last_frame) > 3:
                raise OSError("нет кадров от Rust")
            rec = _Rec()
            self.draw(frame, show_yellows=ok, native=rec, snapshot=snapshot)
            op = m.op(self.ON, m.cfg["alpha"])
            mode = m.cfg.get("opacity_mode", "background" if m.cfg.get("op_bg_only", True) else "window")
            full_alpha = 255 if mode == "background" else round(op * 255)
            bg_alpha = round(min(1.0, op / .94) * 255) if mode == "background" else 255
            native.submit((self.top.winfo_rootx(), self.top.winfo_rooty()), self.side, full_alpha, self._static, rec, BG, bg_alpha)
            if not native.ready:
                return False
            if not getattr(self, "_native_active", False) or self.top.attributes("-alpha") != 0:
                self.canvas.back_want = False
                self.canvas.back_vis(False)
                self.top.attributes("-alpha", 0.0)
                self._native_active = True
            return True
        except (OSError, ValueError, RuntimeError, tk.TclError) as e:
            print(f"Карта Rust недоступна, возвращаю обычную карту: {e}")
            self.release_native()
            if native is not None:
                native.close()
            self._native = None
            self._native_failed = True
            return False

    # ---------- мелочи ----------
    def font_for(self, r, k=1.12):
        px = max(7, int(r * k))
        f = self._fonts.get(px)
        if f is None:
            f = self._fonts[px] = tkfont.Font(family=self.main.family, size=-px, weight="bold")
        return f

    def car_r(self, player):
        c = self.main.cfg
        try:
            r = int(c.get("map_pdot", 14) if player else c.get("map_dot", 10))
        except (TypeError, ValueError):
            r = 14 if player else 10
        return max(5 if not c.get("map_nums", True) else 8, min(34, r))

    def black(self):
        return self.main.cfg.get("map_style", "classic") == "black"

    def white(self):
        return self.main.cfg.get("map_style") == "white"

    def car_col(self, car):
        if self.black():
            return "#ffffff"
        return "#e8eaee" if self.main.cfg.get("map_one_color", False) else class_color(car["cls"])

    def draw_wind(self, c, cx, cy, r, wind, rot, mirror):
        """Круглый компас ветра: стрелка показывает, куда дует, цвет и подпись — сила."""
        m = self.main
        c.create_oval(cx - r - 3, cy - r - 3, cx + r + 3, cy + r + 3, fill="#0e1218", outline="#2a3140", width=1)
        for i in range(12):                                   # метки по кругу
            a = math.radians(30 * i)
            r1 = r - (4 if i % 3 else 7)
            c.create_line(cx + math.sin(a) * r, cy - math.cos(a) * r, cx + math.sin(a) * r1, cy - math.cos(a) * r1,
                          fill="#4b5563" if i % 3 else "#8b95a5", width=1 if i % 3 else 2)
        spd = 0.0
        if wind:
            wx, wz = wind
            spd = math.hypot(wx, wz)
        if spd < 0.3:
            c.create_text(cx, cy, text="штиль", fill=DIM, font=m.small)
            return
        (vx, vy), = self.transform([wind], rot, mirror)
        th = math.atan2(vx, -vy)                              # угол по часовой от «вверх»
        col = (_mix("#6cb8ff", "#5fe0a0", spd / 3.0) if spd < 3.0 else _mix("#5fe0a0", "#ffd23a", (spd - 3.0) / 5.0)
               if spd < 8.0 else _mix("#ffd23a", "#ff6a3d", (spd - 8.0) / 6.0))
        shape = [(0, -0.80), (0.32, -0.30), (0.13, -0.30), (0.13, 0.58), (0, 0.42), (-0.13, 0.58),
                 (-0.13, -0.30), (-0.32, -0.30)]
        ct, st = math.cos(th), math.sin(th)
        pts = []
        for px, py in shape:
            px, py = px * r, py * r
            pts += [cx + px * ct - py * st, cy + px * st + py * ct]
        c.create_polygon(*pts, fill=col, outline="#0d1117", width=1)
        c.create_text(cx, cy + r + 13, text=f"{spd:.1f} м/с", fill=col, font=m.small)

    def transform(self, pts, rot, mirror):
        """Мировые (x, z) -> экран: поворот на rot*90°, +z вверх, по желанию зеркально."""
        a = math.radians(90 * rot)
        ca, sa = math.cos(a), math.sin(a)
        out = []
        for x, z in pts:
            rx, rz = x * ca - z * sa, x * sa + z * ca
            out.append((-rx if mirror else rx, -rz))
        return out

    def halo_text(self, c, x, y, text, fill, font, anchor="center"):
        """Подпись с тёмным контуром — читается и на ленте, и на фоне игры."""
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
            c.create_text(x + dx, y + dy, text=text, fill="#05070a", font=font, anchor=anchor)
        c.create_text(x, y, text=text, fill=fill, font=font, anchor=anchor)

    # ---------- неизменный слой ----------
    def draw_track(self, c, sp, closed, sec, ok=None):
        """Лента трассы с контрастной кромкой."""
        n = len(sp)
        ok = ok or (lambda i: True)
        white, black = self.white(), self.black()
        tw = self.tw * .85 if white else self.tw
        hi_all = n if closed else n - 1

        def runs(lo, hi):
            out, run = [], []
            for i in range(lo, hi + 1):
                if ok(i % n):
                    run.append(i)
                else:
                    if len(run) >= 2:
                        out.append(run)
                    run = []
            if len(run) >= 2:
                out.append(run)
            return out

        def draw(rs, col, wd):
            for r in rs:
                pts, last = [], None
                for i in r:                                   # точки чаще 1.5 px только рвут линию
                    q = sp[i % n]
                    if last is None or abs(q[0] - last[0]) + abs(q[1] - last[1]) >= 1.5:
                        pts.append(q)
                        last = q
                if len(pts) >= 2:
                    c.create_line(*[v for p in pts for v in p], fill=col, width=wd, capstyle="round", joinstyle="round")
        full = runs(0, hi_all)
        if not full:
            return
        edge_w = 5 if black else 3
        if closed and sec and self.main.cfg.get("map_sectors", True) and not (white or black):
            cuts = [0, int(sec[0] * n), int(sec[1] * n), hi_all]
            for j in range(3):
                draw(runs(cuts[j], cuts[j + 1]), SEC_COL[j], tw + edge_w)
        else:
            draw(full, "#1b1d22" if white else "#f2f4f8", tw + edge_w)
        draw(full, "#ffffff" if white else "#050607" if black else "#1b1d22", tw)

    def draw_marks(self, c, sp, sec, visible=None):
        """Старт/финиш двойной белой чертой, границы секторов — цветной чертой с подписью S2/S3."""
        m = self.main
        n_ = len(sp)
        ok = visible or (lambda i: True)
        half = self.tw / 2 + 5

        def tick(i):
            (xa, ya), (xb, yb) = sp[i], sp[(i + 1) % n_]
            dx, dy = xb - xa, yb - ya
            n = math.hypot(dx, dy) or 1.0
            return xa, ya, dx / n, dy / n
        if sec and m.cfg.get("map_sectors", True):
            for j, f in enumerate(sec):
                i = int(f * n_)
                if ok(i):
                    xa, ya, ux, uy = tick(i)
                    col = SEC_COL[j + 1]
                    c.create_line(xa + uy * half, ya - ux * half, xa - uy * half, ya + ux * half, fill=col, width=3, capstyle="round")
                    self.halo_text(c, xa - uy * (half + 11), ya + ux * (half + 11), f"S{j + 2}", col, self.f_lab)
        if ok(0):
            x0, y0, ux, uy = tick(0)
            for off in (-2.5, 2.5):                                   # двойная линия старта/финиша
                px, py = x0 + ux * off, y0 + uy * off
                c.create_line(px + uy * half, py - ux * half, px - uy * half, py + ux * half, fill="#05070a", width=4)
                if not self.white():
                    c.create_line(px + uy * half, py - ux * half, px - uy * half, py + ux * half, fill="#ffffff", width=2)

    def draw_turns(self, c, sp, loop, gx0, gy0, side):
        """Номера поворотов: аккуратная цифра снаружи от вершины поворота."""
        key = (len(loop), loop[0], loop[len(loop) // 2])
        if getattr(self, "_corner_key", None) != key:
            self._corner_key, self._corners = key, detect_corners(loop)
        n_ = len(sp)
        for idx, num, _sgn in self._corners:
            i = idx % n_
            a, b = sp[(i - 4) % n_], sp[(i + 4) % n_]
            mx, my = sp[i]
            tx, ty = b[0] - a[0], b[1] - a[1]
            tn = math.hypot(tx, ty) or 1.0
            cross = (mx - a[0]) * (b[1] - my) - (my - a[1]) * (b[0] - mx)    # знак поворота уже на экране (учтены поворот и зеркало карты)
            side_ = -1.0 if cross > 0 else 1.0
            nx, ny = -ty / tn * side_, tx / tn * side_
            dist = self.tw / 2 + 4 + self.f_turn.measure(str(num)) / 2 + 5
            px = min(max(mx + nx * dist, gx0 + 8), gx0 + side - 8)
            py = min(max(my + ny * dist, gy0 + 8), gy0 + side - 8)
            self.halo_text(c, px, py, str(num), "#ffffff", self.f_turn)

    # ---------- машины ----------
    def draw_car(self, c, sx, sy, car, nums):
        blk = self.black()
        yellow = blk or self.white()
        pl = car["place"] if car["place"] > 0 else None
        if car["player"]:
            r = self.car_r(True)
            ring, fill, outer = "#15803d", MAP_PLAYER, MAP_PLAYER
            width, tc = max(2, r // 4), "#000000"
        else:
            r = self.car_r(False)
            fill = "#facc15" if yellow else self.car_col(car)
            if car.get("in_pits"):
                fill = _mix(fill, "#14171d", 0.45)
            outer, ring, width = "", "#0b0e13", 2
            tc = "#000000" if (yellow and not car.get("in_pits")) or _lum(fill) > 0.55 else "#ffffff"
        dot = self.dot_image(c, r, fill, ring, width, outer)
        if dot:
            c.create_image(sx, sy, image=dot)
        else:
            if outer:
                c.create_oval(sx - r - 4, sy - r - 4, sx + r + 4, sy + r + 4, outline=outer, width=1)
            c.create_oval(sx - r, sy - r, sx + r, sy + r, fill=fill, outline=ring, width=width)
        if nums and pl:
            c.create_text(sx, sy, text=str(pl), fill=tc, font=self.font_for(r, 1.28 if blk else 1.12))

    def dot_image(self, canvas, radius, fill, ring, width, outer):
        if not getattr(self, "_map_aa", False):
            return None
        key = (radius, fill, ring, width, outer)
        if key not in self._dots:
            s, size = 4, 2 * (radius + 6) + 1
            mid = size * s / 2
            image = Image.new("RGBA", (size * s, size * s))
            d = ImageDraw.Draw(image)
            if outer:
                r = (radius + 4) * s
                d.ellipse((mid - r, mid - r, mid + r, mid + r), outline=outer, width=s)
            r = radius * s
            d.ellipse((mid - r, mid - r, mid + r, mid + r), fill=fill, outline=ring, width=width * s)
            small = map_keyed_image(image.resize((size, size), Image.Resampling.LANCZOS), self.rounded)
            self._dots[key] = ImageTk.PhotoImage(small, master=canvas)
        return self._dots[key]

    def draw_cars(self, c, items, gx0, gy0, side, clip=None):
        """items: [(машина, x, y)]; игрок рисуется последним."""
        nums = self.main.cfg.get("map_nums", True)
        for car, sx, sy in sorted(items, key=lambda t: t[0]["player"]):
            if not (gx0 <= sx <= gx0 + side and gy0 <= sy <= gy0 + side):
                continue
            if clip and not clip(sx, sy):
                continue
            self.draw_car(c, sx, sy, car, nums)

    def smooth(self, cars):
        """Плавное движение точек между обновлениями данных игры: возвращает копии машин с плавной позицией."""
        now = time.perf_counter()
        dt = max(0.001, min(0.2, now - self._t_prev))
        self._t_prev = now
        k = 1.0 - math.exp(-dt / 0.05)
        out, seen = [], set()
        for car in cars:
            key = car["key"]
            seen.add(key)
            x, z = car["pos"]
            old = self._cpos.get(key)
            if old is None or math.hypot(x - old[0], z - old[1]) > 150.0:
                nx, nz = x, z
            else:
                nx, nz = old[0] + (x - old[0]) * k, old[1] + (z - old[1]) * k
            self._cpos[key] = (nx, nz)
            c2 = dict(car)
            c2["pos"] = (nx, nz)
            out.append(c2)
        for key in [q for q in self._cpos if q not in seen]:
            del self._cpos[key]
        return out

    # ---------- кадр ----------
    def draw_yellow_zones(self, c, sp, ranges, visible=None):
        n = len(sp)
        for lo, hi, color in ranges:
            first, last = int(lo * n), min(n, math.ceil(hi * n))
            step = max(1, (last - first) // 180) if visible is None else 1
            run = []
            for i in (*range(first, last, step), last):
                j = i % n
                if visible is None or visible(j):
                    run.extend(sp[j])
                    continue
                self.draw_yellow_line(c, run, color)
                run = []
            self.draw_yellow_line(c, run, color)

    def draw_yellow_line(self, c, points, color):
        if len(points) >= 4:
            tw = self.tw * .85 if self.white() else self.tw
            for fill, width in (("#382b13", tw + 9), (color, tw + 5)):
                c.create_line(*points, fill=fill, width=width, capstyle="round", joinstyle="round")

    def draw_yellow_markers(self, c, items, incidents):
        for car, x, y in items:
            if car["key"] in incidents:
                r = self.car_r(car["player"]) + 5
                c.create_oval(x - r, y - r, x + r, y + r, outline=INCIDENT_YELLOW, width=3)

    def draw(self, frame, show_yellows=True, native=None, snapshot=None):
        m, c, W, H = self.main, self.canvas, self.width, self.height
        if native is not None:
            c = native
        else:
            c.delete("all")
        if not self.rounded and native is None:
            c.create_rectangle(0, 0, W, H, fill=BG, outline="")
        RUNTIME["ir_svg"] = bool(m.cfg.get("map_ir_svg", True))
        loop, partial, status, laps, track_name, sec = snapshot or mapper.snapshot()
        self._map_aa = native is None and self.map_antialias()
        rot, mirror = int(m.cfg.get("map_rot", 0)) % 4, bool(m.cfg.get("map_mirror", False))
        mode = self._mode
        raw = [x for x in (frame["cars"] if frame else []) if not x["garage"] and x["pos"] != (0.0, 0.0)
               and (m.cfg.get("map_pit", True) or x["player"] or not x["in_pits"])]
        cars = self.smooth(raw) if raw else []
        me = next((x for x in cars if x["player"]), None)
        incidents = frame.get("yellow_locations", frame.get("yellow_incidents", {})) if frame and show_yellows else {}
        zones = yellow_map_ranges(frame, sec) if show_yellows else []
        yellow_caption = rf2_yellow_caption(frame) if show_yellows else ""
        if mode == "linear":
            self.draw_linear(c, frame, me, sec, W, zones, yellow_caption)
            return
        side = self.side
        base = loop if loop else partial
        if mode == "local" and len(base) >= 2 and me is not None and me["pos"] != (0.0, 0.0):
            self.draw_local(c, base, bool(loop), sec, cars, me, 0, 0, side, rot, mirror, zones, incidents)
        elif len(base) >= 2:
            skey = (side, rot, mirror, self._map_aa, id(loop), len(base), base[0], base[len(base) // 2], base[-1], tuple(sec) if sec else None,
                    m.cfg.get("map_style", "classic"), bool(m.cfg.get("map_bg", True)), bool(m.cfg.get("map_turns", True)), bool(m.cfg.get("map_sectors", True)), m.cfg["font"])
            if skey != self._static_key:
                tp = self.transform(base, rot, mirror)
                xs, ys = [p[0] for p in tp], [p[1] for p in tp]
                minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
                margin = max(18, self.tw + 14)
                span = max(maxx - minx, maxy - miny, 1.0)
                k = (side - 2 * margin) / span
                ox = side / 2 - (minx + maxx) / 2 * k
                oy = side / 2 - (miny + maxy) / 2 * k
                self._to_screen = lambda pts, ox=ox, oy=oy, k=k: [(ox + x * k, oy + y * k) for x, y in pts]
                sp = self._to_screen(tp)
                self._screen_track = sp
                rec = _Rec()
                track = TrackRaster(side) if loop and self._map_aa else rec
                if loop:
                    if m.cfg.get("map_bg", True) and (self.rounded or native is not None):
                        poly, last = [], None
                        for q in sp:
                            if last is None or abs(q[0] - last[0]) + abs(q[1] - last[1]) >= 2.0:
                                poly.append(q)
                                last = q
                        if len(poly) >= 3:
                            rec.create_polygon(*[v for q in poly for v in q], fill=BG, outline="")
                    self.draw_track(track, sp, True, sec)
                    if track is not rec:
                        rec.create_image(0, 0, image=track.photo(c, keyed=self.rounded), anchor="nw")
                    self.draw_marks(rec, sp, sec)
                    if m.cfg.get("map_turns", True):
                        self.draw_turns(rec, sp, loop, 0, 0, side)
                elif self.white():
                    self.draw_track(track, sp, False, None)
                else:
                    step = max(1, len(sp) // 700)
                    pts_ = [v for p in sp[::step] for v in p]
                    track.create_line(*pts_, fill="#f2f4f8", width=self.tw + 3, capstyle="round", joinstyle="round")
                    track.create_line(*pts_, fill="#1b1d22", width=self.tw, capstyle="round", joinstyle="round")
                self._static, self._static_key = rec, skey
            if native is None:
                self._static.play(c)
            cp = self._to_screen(self.transform([x["pos"] for x in cars], rot, mirror)) if cars else []
            items = [(car, sx, sy) for car, (sx, sy) in zip(cars, cp)]
            if loop:
                self.draw_yellow_zones(c, self._screen_track, zones)
            elif incidents:
                self.draw_yellow_markers(c, items, incidents)
            self.draw_cars(c, items, 0, 0, side)
            if loop and sec and yellow_caption:
                cuts = (0.0, *sec, 1.0)
                for sector in rf2_unlocated_yellows(frame):
                    i = (sector or 3) - 1
                    fraction = (cuts[i] + cuts[i + 1]) / 2
                    sx, sy = self._screen_track[int(fraction * len(loop))]
                    self.halo_text(c, sx, sy, f"S{i + 1} ⚑", INCIDENT_YELLOW, self.f_lab)
        else:
            msg = "жду данные игры" if not frame else "проедьте круг — карта нарисуется по вашей траектории"
            self.halo_text(c, side // 2, side // 2, msg, DIM, m.small)
        if m.cfg.get("map_wind", True):
            self.draw_wind(c, side - 30, 30, 21, frame.get("wind") if frame else None, rot, mirror)
        if status == "recording":
            self.halo_text(c, 8, side - 10, "запись карты: проедьте круг без боксов", ACCENT, m.small, anchor="w")
        if yellow_caption:
            self.halo_text(c, 10, 14, yellow_caption, INCIDENT_YELLOW, m.small, anchor="w")

    def map_antialias(self):
        return HAS_PIL and stretch_get(self.main.cfg, self.ON) == (1.0, 1.0)

    def draw_local(self, c, base, is_loop, sec, cars, me, gx0, gy0, side, rot, mirror, zones, incidents):
        """Только участок вокруг игрока радиусом map_radius метров; можно крутить так, чтобы «вперёд» было вверх."""
        m = self.main
        R = max(100.0, float(m.cfg.get("map_radius", 500)))
        cx, cy = gx0 + side / 2, gy0 + side / 2
        rr = side / 2 - 8
        k = rr / R
        px, pz = me["pos"]
        headup = bool(m.cfg.get("map_headup", True))
        fx, fz = 0.0, 1.0
        if headup:                                              # направление — по движению машины (как у радара)
            last = getattr(self, "_hp", None)
            if last is None or math.hypot(px - last[0], pz - last[1]) > 120.0:
                self._hp = (px, pz)
            elif math.hypot(px - last[0], pz - last[1]) >= 1.5:
                dx, dz = px - last[0], pz - last[1]
                n = math.hypot(dx, dz)
                old = getattr(self, "_hd", None)
                nx, nz = dx / n, dz / n
                if old:
                    nx, nz = old[0] * 0.8 + nx * 0.2, old[1] * 0.8 + nz * 0.2
                    n2 = math.hypot(nx, nz) or 1.0
                    nx, nz = nx / n2, nz / n2
                self._hd, self._hp = (nx, nz), (px, pz)
            if getattr(self, "_hd", None):
                fx, fz = self._hd

        if headup:
            ax, az, bx, bz = fz * k, -fx * k, -fx * k, -fz * k
        else:
            ca, sa = math.cos(rot * math.pi / 2), math.sin(rot * math.pi / 2)
            flip = -1 if mirror else 1
            ax, az, bx, bz = flip * ca * k, -flip * sa * k, -sa * k, -ca * k

        def project(dx, dz):
            return cx + dx * ax + dz * az, cy + dx * bx + dz * bz
        if is_loop and self.rounded and m.cfg.get("map_bg", True):
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=BG, outline="")             # подложка местной карты — только круг обзора, когда карта готова
        c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill="" if self.rounded else "#0e1218", outline="#2a3140", width=1)
        limit = (R * 1.02) ** 2
        visible = [False] * len(base)
        sp = [None] * len(base)
        for i, (x, z) in enumerate(base):
            dx, dz = x - px, z - pz
            if dx * dx + dz * dz <= limit:
                visible[i] = True
                sp[i] = project(dx, dz)
        vis = visible.__getitem__
        track = TrackRaster(side, scale=2) if self._map_aa and side <= 400 else c
        self.draw_track(track, sp, is_loop, sec, ok=vis)
        if is_loop:
            self.draw_yellow_zones(track, sp, zones, vis)
        if track is not c:
            self._local_track = track.photo(c, self._local_track, fast=True, keyed=self.rounded)
            c.create_image(0, 0, image=self._local_track, anchor="nw")
        if is_loop:
            # Для направления отметки нужна следующая точка, даже если она сразу за краем обзора.
            for i in (0, *(int(f * len(sp)) for f in sec or ())):
                j = (i + 1) % len(sp)
                if vis(i) and sp[j] is None:
                    x, z = base[j]
                    sp[j] = project(x - px, z - pz)
            self.draw_marks(c, sp, sec, visible=vis)
        items = []
        radius_sq = R * R
        for car in cars:
            if car["player"]:
                items.append((car, cx, cy))
            else:
                x, z = car["pos"]
                dx, dz = x - px, z - pz
                if dx * dx + dz * dz <= radius_sq:
                    items.append((car, *project(dx, dz)))
        if not is_loop and incidents:
            self.draw_yellow_markers(c, items, incidents)
        self.draw_cars(c, items, gx0, gy0, side)
        if headup:                                                  # стрелка «вперёд» у игрока
            r0 = self.car_r(True)
            c.create_polygon(cx, cy - r0 - 16, cx - 6, cy - r0 - 6, cx + 6, cy - r0 - 6, fill=MAP_PLAYER, outline="")

    def draw_linear(self, c, frame, me, sec, W, zones, yellow_caption):
        """Круг как горизонтальная полоса: сектора, старт/финиш и машины по пройденной доле круга, по полосам классов."""
        m = self.main
        x0, x1 = 22, W - 22
        L = frame.get("track_len", 0.0) if frame else 0.0
        by = int(self.rh * 0.7)
        white = self.white()
        bh = max(5 if white else 6, int(self.rh * (0.255 if white else 0.3)))
        cuts = [0.0] + (list(sec) if sec and m.cfg.get("map_sectors", True) else []) + [1.0]
        c.create_rectangle(x0 - 1, by - 1, x1 + 1, by + bh + 1, fill="#1b1d22" if white else "#f2f4f8", outline="")
        for j in range(len(cuts) - 1):
            col = "#ffffff" if white else SEC_COL[j] if len(cuts) == 4 else "#1b1d22"
            c.create_rectangle(x0 + (x1 - x0) * cuts[j], by, x0 + (x1 - x0) * cuts[j + 1], by + bh, fill=col, outline="")
            if len(cuts) == 4 and not yellow_caption:
                self.halo_text(c, x0 + (x1 - x0) * (cuts[j] + cuts[j + 1]) / 2, by - int(self.rh * 0.38), f"S{j + 1}", SEC_COL[j], self.f_lab)
        if white and len(cuts) == 4:
            for cut, color in zip(cuts[1:-1], SEC_COL[1:]):
                x = x0 + (x1 - x0) * cut
                c.create_line(x, by - 2, x, by + bh + 2, fill=color, width=2)
        if yellow_caption:
            self.halo_text(c, W / 2, by - int(self.rh * 0.38), yellow_caption, INCIDENT_YELLOW, self.f_lab)
        for xx in (x0, x1):
            c.create_rectangle(xx - 2, by - 5, xx + 2, by + bh + 5, fill="#05070a" if white else "#ffffff", outline="#05070a")
        for lo, hi, color in zones:
            c.create_line(x0 + (x1 - x0) * lo, by + bh / 2, x0 + (x1 - x0) * hi, by + bh / 2,
                          fill="#382b13", width=bh + 6, capstyle="round")
            c.create_line(x0 + (x1 - x0) * lo, by + bh / 2, x0 + (x1 - x0) * hi, by + bh / 2,
                          fill=color, width=bh + 2, capstyle="round")
        lane0 = by + bh + int(self.rh * 0.6)
        for ln in range(3):
            yy = lane0 + ln * self.lane_h + self.lane_h // 2
            c.create_line(x0, yy, x1, yy, fill="#232a36", dash=(2, 5))
        if not frame or L < 500 or not me:
            self.halo_text(c, W // 2, lane0 + self.lane_h, "жду данные игры", DIM, m.small)
            return
        classes = [k for k in CLASS_ORDER if any(x["cls"] == k for x in frame["cars"])]
        classes += sorted({x["cls"] for x in frame["cars"]} - set(classes))
        nums = m.cfg.get("map_nums", True)
        r0 = self.car_r(False)
        cars = [x for x in frame["cars"] if not x["garage"] and (self.main.cfg.get("map_pit", True) or x["player"] or not x["in_pits"])]
        lane_of = lambda car: (car["place"] % 3 if len(classes) <= 1 else min(2, classes.index(car["cls"]) if car["cls"] in classes else 2))
        jit = {}
        for ln in range(3):                                          # близкие машины в одной полосе разводим по вертикали
            row = sorted((x for x in cars if lane_of(x) == ln), key=lambda t: t["lap_dist"])
            prev_x, flip = -1e9, 1
            for car in row:
                sx_ = x0 + (x1 - x0) * max(0.0, min(1.0, car["lap_dist"] / L))
                if sx_ - prev_x < 2 * r0 + 2:
                    jit[car["key"]] = flip * int(self.lane_h * 0.28)
                    flip = -flip
                else:
                    flip = 1
                prev_x = sx_
        for car in sorted(cars, key=lambda t: t["player"]):
            f = max(0.0, min(1.0, car["lap_dist"] / L))
            sx = x0 + (x1 - x0) * f
            sy = lane0 + lane_of(car) * self.lane_h + self.lane_h // 2 + jit.get(car["key"], 0)
            if car["player"]:
                c.create_line(sx, by + bh + 2, sx, lane0 + 3 * self.lane_h, fill=MAP_PLAYER, width=1)
            self.draw_car(c, sx, sy, car, nums)


def _mix(c1, c2, t):
    """Смесь двух цветов #rrggbb: t=0 -> c1, t=1 -> c2."""
    t = max(0.0, min(1.0, t))
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(a[k] + (b[k] - a[k]) * t) for k in range(3))


SEC_COL = ("#ffd400", "#3da9ff", "#ff5ad1")          # цвета секторов S1, S2, S3


def glow_image(master, W, H, bg, blobs, step=2):
    """Плавное размытое свечение без внешних библиотек: считаем цвета точек и кладём в PhotoImage.
    blobs: (x0, x1, y0, y1, цвет, fx(x), fy(y), сила) — свечение = fx*fy*сила, смешивается с фоном."""
    w, h = max(1, int(W) // step), max(1, int(H) // step)
    rgb = lambda c: (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16))
    rows = [[rgb(bg)] * w for _ in range(h)]
    for x0, x1, y0, y1, col, fx, fy, gain in blobs:
        cr = rgb(col)
        xs = range(max(0, int(x0 / step)), min(w, int(x1 / step) + 1))
        ys = range(max(0, int(y0 / step)), min(h, int(y1 / step) + 1))
        fxs = {x: fx(x * step + step / 2) * gain for x in xs}
        for y in ys:
            a_y = fy(y * step + step / 2)
            if a_y <= 0.01:
                continue
            row = rows[y]
            for x in xs:
                a = fxs[x] * a_y
                if a < 0.02:
                    continue
                if a > 1.0:
                    a = 1.0
                r, g, b = row[x]
                row[x] = (int(r + (cr[0] - r) * a), int(g + (cr[1] - g) * a), int(b + (cr[2] - b) * a))
    img = tk.PhotoImage(master=master, width=w, height=h)
    for y, row in enumerate(rows):
        img.put("{" + " ".join("#%02x%02x%02x" % p for p in row) + "}", to=(0, y))
    return img.zoom(step) if step > 1 else img


def radar_glow_image(canvas, size, background, blobs, photo):
    """Маски свечения в полном разрешении: две одномерные кривые объединяет Pillow."""
    image = Image.new("RGB", (size, size), background)
    for x0, x1, y0, y1, color, fx, fy, gain in blobs:
        xa, xb = max(0, math.floor(x0)), min(size, math.ceil(x1))
        ya, yb = max(0, math.floor(y0)), min(size, math.ceil(y1))
        w, h = xb - xa, yb - ya
        if w <= 0 or h <= 0:
            continue
        horizontal = bytes(round(255 * min(1.0, fx(x + 0.5) * gain)) for x in range(xa, xb))
        vertical = bytes(round(255 * min(1.0, fy(y + 0.5))) for y in range(ya, yb))
        mx = Image.frombytes("L", (w, 1), horizontal).resize((w, h), Image.Resampling.NEAREST)
        my = Image.frombytes("L", (1, h), vertical).resize((w, h), Image.Resampling.NEAREST)
        image.paste(color, (xa, ya, xb, yb), ImageChops.multiply(mx, my))
    if photo is None or photo.width() != size:
        return ImageTk.PhotoImage(image, master=canvas)
    photo.paste(image)
    return photo


def ir_radar_blobs(W, H, cx, cy, ch, cw, items, rng, car_l=4.8):
    """Пятна радара iRacing (общие для оверлея и предпросмотра): красные сбоку, жёлтые спереди/сзади."""
    blobs, lim = [], W / 2 - 8
    soft = lambda d, core, blur, p=1.8: 1.0 if d <= core else max(0.0, 1.0 - (d - core) / blur) ** p
    k = ch / car_l
    for it in sorted(items, key=lambda t: t["kind"] in ("L", "R")):          # жёлтые первыми, красные поверх
        kind = it["kind"]
        if kind in ("L", "R"):
            off = max(-(lim - ch / 2), min(lim - ch / 2, it["dy"] * k))
            yc = cy - off
            sg = -1 if kind == "L" else 1
            x_in = cx + sg * (cw / 2 + 8)
            x_out = 6 if sg < 0 else W - 6
            blur = ch * 0.9
            span = abs(x_out - x_in)
            fx = lambda x, x_in=x_in, sg=sg, span=span: (max(0.0, 1.0 - (x - x_in) * sg / span) ** 1.3 if (x - x_in) * sg >= 0 else 0.0)
            fy = lambda y, yc=yc, ch=ch, blur=blur: soft(abs(y - yc), ch / 2, blur)
            blobs.append((min(x_in, x_out), max(x_in, x_out), yc - ch / 2 - blur, yc + ch / 2 + blur, "#ff3b30", fx, fy, 1.0))
        else:
            gap = it["d"]
            sgn = -1 if kind == "F" else 1
            span = lim - ch / 2 - 14
            yn = cy + sgn * (ch / 2 + 6 + (gap / rng) * span)               # ближний к вам край машины соперника
            room = (yn - 8) if kind == "F" else (W - 8 - yn)
            ln = max(8.0, min(ch * 1.7, room))
            w2, blur = W * 0.26, ch * 0.8
            prox = max(0.35, 1.0 - 0.6 * gap / rng)

            def fy(y, yn=yn, sgn=sgn, ln=ln, ch=ch):
                s = (y - yn) * sgn
                if s < 0:
                    return max(0.0, 1.0 + s / (ch * 0.10))                    # почти резкий край у вашей стороны
                return (1.0 - s / ln) ** 0.9 if s <= ln else 0.0
            fx = lambda x, w2=w2, blur=blur: soft(abs(x - cx), w2, blur)
            ya, yb = (yn - ln, yn + ch * 0.12) if sgn < 0 else (yn - ch * 0.12, yn + ln)
            blobs.append((cx - w2 - blur, cx + w2 + blur, ya, yb, "#ffd23a", fx, fy, prox))
    return blobs


class RadarWindow(RelativeWindow):
    """Круглый радар: моя машина в центре, соперники вокруг. Прозрачный, пока рядом никого нет."""
    NATIVE_PANEL = 11
    POS, ON = ("radar_x", "radar_y"), "radar"
    OWN_ALPHA = True                                  # прозрачностью управляет сам радар
    RANGES = (15, 20, 30, 40, 60, 80, 120)
    CAR_L, CAR_W = 4.8, 2.0                           # размеры машины в метрах для рисунка

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, 0
        self.diam = int(self.rh * 7.2 * max(0.3, min(3.0, float(m.cfg.get("radar_scale", 1.0)))))
        self.width = self.height = self.diam + 8
        self.canvas.config(width=self.width, height=self.height)
        self._sig = None
        self._radar_layers = None
        self._radar_sprites = collections.OrderedDict()
        self._alpha = 0.0
        self._ws_alpha = None
        self._hist, self._last_h = getattr(self, "_hist", {}), getattr(self, "_last_h", {})
        self.top.attributes("-alpha", 0.0)
        if not getattr(self, "_wheel", False):
            self._wheel = True
            self.canvas.bind("<MouseWheel>", lambda e: m.scale_radar(0.1 if e.delta > 0 else -0.1))

    def range_m(self):
        r = float(self.main.cfg.get("radar_range", 40))
        return r if r > 0 else 40.0

    def _track(self, frame):
        """Копим короткую историю позиций машин — по ней считаем, куда каждая едет."""
        now = time.monotonic()
        keep = {}
        for car in frame["cars"]:
            if car["garage"] or car["pos"] == (0.0, 0.0):
                continue
            h = self._hist.get(car["key"], [])
            if not h or h[-1][1:] != car["pos"]:
                h.append((now, car["pos"][0], car["pos"][1]))
            while h and now - h[0][0] > 1.0:
                h.pop(0)
            keep[car["key"]] = h
        self._hist = keep
        return now

    def _heading(self, key, now):
        """Единичный вектор движения машины (x, z) по её следу; None, если стоит."""
        h = self._hist.get(key)
        if not h or len(h) < 2:
            return self._last_h.get(key)
        t1, x1, z1 = h[-1]
        ref = next((p for p in h if p[0] <= now - 0.3), None) or next((p for p in reversed(h) if p[0] <= now - 0.1), None)
        if ref:
            dx, dz = x1 - ref[1], z1 - ref[2]
            n = math.hypot(dx, dz)
            if n >= 0.8:
                self._last_h[key] = (dx / n, dz / n)
        return self._last_h.get(key)

    def _pos_now(self, key, pos, now):
        """Позиция машины «сейчас»: данные игры приходят реже, чем мы рисуем, поэтому между обновлениями продолжаем движение
        по скорости, посчитанной по следу (не дольше 0,12 с). Так машины на радаре едут плавно, а не прыжками."""
        h = self._hist.get(key)
        if not h or len(h) < 2:
            return pos
        t1, x1, z1 = h[-1]
        e = now - t1
        if e <= 0 or e > 0.12:
            return pos
        ref = next((p for p in h if p[0] <= t1 - 0.12), None)
        if ref is None:
            return pos
        dt = t1 - ref[0]
        return (x1 + (x1 - ref[1]) / dt * e, z1 + (z1 - ref[2]) / dt * e)

    def scan(self, frame):
        """Соперники в системе координат моей машины: направление «вперёд» берём из моего движения."""
        if not frame:
            return None, []
        me = next((x for x in frame["cars"] if x["player"]), None)
        if not me or me["garage"] or me["pos"] == (0.0, 0.0):
            return None, []
        now = self._track(frame)
        hm = self._heading(me["key"], now)
        if not hm:
            return None, []
        fx, fz = hm
        lx, lz = -fz, fx                                    # лево в левосторонней системе rF2 (x вправо, z вперёд)
        flip = 1.0
        items = []
        mp = self._pos_now(me["key"], me["pos"], now)
        for car in frame["cars"]:
            if car["player"] or car["garage"] or car["pos"] == (0.0, 0.0):
                continue
            cp = self._pos_now(car["key"], car["pos"], now)
            dx, dz = cp[0] - mp[0], cp[1] - mp[1]
            fwd = dx * fx + dz * fz
            left = dx * lx + dz * lz
            d = math.hypot(fwd, left)
            if d > 400:
                continue
            hc = self._heading(car["key"], now) or hm
            hf, hl = hc[0] * fx + hc[1] * fz, hc[0] * lx + hc[1] * lz
            items.append({"x": -left * flip, "y": fwd, "dx": -hl * flip, "dy": hf, "d": d, "car": car,
                          "side": abs(fwd) < 6.0 and abs(left) < 4.6})
        return me, items

    def tick(self, frame, ver):
        m = self.main
        self._ir = bool(frame and frame.get("game") == "iracing")
        me, items = self.scan_ir(frame) if self._ir else self.scan(frame)
        rng = self.range_m()
        near = min((it["d"] for it in items), default=1e9)
        if m.hid(self.ON):
            target = 0.0
        elif not m.locked:
            target = 0.75                                    # при перемещении окна радар виден всегда
        elif me is None or near >= rng * 1.15:
            target = 0.0
        elif not m.cfg.get("radar_fade", True):
            target = 0.97                                    # без плавного проявления: виден, пока есть машины в радиусе
        else:
            p = 1.0 - near / (rng * 1.15)
            target = min(0.97, 0.12 + 0.9 * p ** 0.8)
        self._alpha += (target - self._alpha) * 0.4
        if abs(self._alpha - target) < 0.01:
            self._alpha = target
        a = round(self._alpha * self.opf(), 2)
        if a>0 and self.native_eligible():
            self._ws_alpha = a
            host = getattr(self,"_native_panel",None)
            now = time.monotonic()
            key = (ver,a,self._ir,rng,self.width,m.cfg.get("radar_arcs",True))
            if (host and host.alive() and key==getattr(self,"_radar_key",None)
                    and now-self._radar_sent<.25):
                return
            if self.draw_native_panel((me,items)):
                self._radar_key,self._radar_sent = key,now
                return
            self._ws_alpha = None
        elif getattr(self,"_native_panel",None):
            self.stop_native_panel()
        # Keep the road visible through the disc without dimming the cars.
        if self.rounded and m.locked and not self._ir and a > 0:
            level = round(.34 * a, 3)
            if self.canvas.back is None or level != self.canvas._back_alpha:
                if self.canvas.back_on(level):
                    self._sig = None
        elif self.canvas.back is not None:
            self.canvas.back_off()
            self._sig = None
        if a != self._ws_alpha:
            self._ws_alpha = a
            self.top.attributes("-alpha", a)
        if a > 0.0 or self._sig is None:
            if self._ir:
                isig = tuple((it["kind"], round(it["dy"], 1), round(it["d"], 1)) for it in items)
            else:
                isig = tuple((round(it["x"], 2), round(it["y"], 2), round(it["dx"], 2),
                              round(it["dy"], 2), it["side"]) for it in items if it["d"] <= rng * 1.05)
            sig = (self._ir, me is not None, m.cfg["font"], m.locked, rng, isig, m.cfg.get("radar_arcs", True))
            if sig != self._sig:
                self._sig = sig
                (self.draw_ir if self._ir else self.draw)(me, items)

    def scan_ir(self, frame):
        """iRacing: координат соперников нет, поэтому берём разницу по кругу (метры) и сигнал игры «машина слева/справа»."""
        if not frame:
            return None, []
        me = next((x for x in frame["cars"] if x["player"]), None)
        L = frame.get("track_len") or 0.0
        if not me or me["garage"] or L <= 0:
            return None, []
        rng = self.range_m()
        cands = []
        for car in frame["cars"]:
            if car["player"] or car["garage"] or (car["in_pits"] and not me["in_pits"]):
                continue
            dd = (car["lap_dist"] - me["lap_dist"] + L / 2) % L - L / 2          # + впереди, - позади
            if abs(dd) <= max(rng, 12.0) + self.CAR_L:
                cands.append((abs(dd), dd, car))
        cands.sort(key=lambda t: t[0])
        st = int(frame.get("side_state") or 0)
        want_l, want_r = st in (2, 4, 5), st in (3, 4, 6)
        near = [t for t in cands if t[0] <= 9.0]
        items, used = [], set()
        sides = []
        if want_l:
            sides.append("L")
        if want_r:
            sides.append("R")
        for i, sd in enumerate(sides):
            t = near[i] if i < len(near) else (near[0] if near else None)
            dd = t[1] if t else 0.0
            if t:
                used.add(id(t[2]))
            items.append({"kind": sd, "dy": dd, "d": 0.0, "car": t[2] if t else None})
        ahead = next((t for t in cands if t[1] > 0 and id(t[2]) not in used), None)
        behind = next((t for t in cands if t[1] <= 0 and id(t[2]) not in used), None)
        for kind, t in (("F", ahead), ("B", behind)):
            if t:
                gap = max(0.0, t[0] - self.CAR_L)
                if gap <= rng:
                    items.append({"kind": kind, "dy": t[1], "d": gap, "car": t[2]})
        return me, items

    def draw_ir(self, me, items):
        """Как в симуляторах: красные полосы сбоку (смещение = насколько машина впереди/позади), жёлтая — расстояние до машины спереди/сзади."""
        c, W = self.canvas, self.width
        c.delete("all")
        cx = cy = W / 2
        rng = self.range_m()
        bgc, edge = RADAR_BG, "#2a3240"
        ch, cw = W * 0.19, W * 0.09                                  # моя машина (рисунок)
        blobs = ir_radar_blobs(W, W, cx, cy, ch, cw, items, rng, self.CAR_L)
        if isinstance(c,_PanelRec):
            c.create_rectangle(0,0,W,W,fill=bgc,outline="")
            for x0,x1,y0,y1,color,fx,fy,gain in blobs:
                xa,xb = max(0,math.floor(x0)),min(W,math.ceil(x1))
                ya,yb = max(0,math.floor(y0)),min(W,math.ceil(y1))
                if xa<xb and ya<yb:
                    mx = bytes(round(255*min(1.,fx(x+.5)*gain)) for x in range(xa,xb))
                    my = bytes(round(255*min(1.,fy(y+.5))) for y in range(ya,yb))
                    c.create_glow((xa+xb)/2,(ya+yb)/2,color,mx,my)
        else:
            if HAS_PIL:
                self._img = radar_glow_image(c, W, bgc, blobs, getattr(self, "_img", None))
            else:
                self._img = glow_image(c, W, W, bgc, blobs, 2)
            c.create_image(0, 0, image=self._img, anchor="nw")
        c.create_rectangle(2, 2, W - 2, W - 2, fill="", outline=edge, width=2)
        if me is None:
            c.create_text(cx, cy + W * 0.32, text="радар", fill=DIM, font=self.main.small)
        for it in items:
            if it["kind"] in ("F", "B"):
                sgn = -1 if it["kind"] == "F" else 1
                yn = cy + sgn * (ch / 2 + 6 + (it["d"] / rng) * (W / 2 - 8 - ch / 2 - 14))
                c.create_text(cx + W * 0.26 + 8, yn + sgn * ch * 0.4, text="%d м" % round(it["d"]), fill="#ffd23a",
                              font=self.main.small, anchor="w")
        c.create_rectangle(cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2, fill="#ffffff", outline="")

    def _car_poly(self, cx, cy, k, ux, uy, hl, hw):
        """Прямоугольник: центр (cx, cy), ось вперёд (ux, uy) в экранных координатах (y вниз)."""
        vx, vy = -uy, ux
        pts = []
        for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1)):
            pts += [cx + (ux * a * hl + vx * b * hw) * k, cy + (uy * a * hl + vy * b * hw) * k]
        return pts

    def draw(self, me, items):
        """Сглаженные слои и машины, с отрисовкой через Tk при отсутствии Pillow."""
        if not getattr(self, "_pil_bad", False):
            try:
                return self.draw_aa(me, items)
            except Exception as e:
                self._pil_bad = True
                try:
                    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"), exist_ok=True)
                    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "radar.log"), "a", encoding="utf-8") as fh:
                        fh.write(f"{time.strftime('%H:%M:%S')} сглаженный радар выключен: {e!r}\n")
                except OSError:
                    pass
        return self.draw_canvas(me, items)

    def draw_base(self):
        # Both the antialiased and the Tk path share the same circular backdrop.
        edge = (self.width - self.diam) / 2 + 3
        self.canvas.create_oval(edge, edge, self.width-edge, self.width-edge,
                                fill=RADAR_BG, outline="")

    def draw_aa(self, me, items):
        if not HAS_PIL:
            return self.draw_canvas(me, items)
        c, W = self.canvas, self.width
        locked = bool(self.main.locked)
        S = 3
        N = W * S
        cx = cy = N / 2
        rr = self.diam / 2 * S
        rng = self.range_m()
        k = (rr - 6 * S) / rng
        ring = "#7c8696"
        bg = self._radar_layers
        if bg is None or bg[0] != W:
            base = Image.new("RGBA", (N, N), (0, 0, 0, 0))
            d = ImageDraw.Draw(base)
            d.ellipse((cx - rr + 3 * S, cy - rr + 3 * S, cx + rr - 3 * S, cy + rr - 3 * S), outline=ring, width=2 * S)
            box0 = (cx - rr + 3 * S, cy - rr + 3 * S, cx + rr - 3 * S, cy + rr - 3 * S)
            arcs = {}
            for nm, (a1, a2) in (("L", (142, 218)), ("R", (-38, 38))):      # красные дуги сбоку тоже готовим заранее (толстая дуга считается долго)
                lay = Image.new("RGBA", (N, N), (0, 0, 0, 0))
                ImageDraw.Draw(lay).arc(box0, a1, a2, fill="#ff3b30", width=7 * S)
                arcs[nm] = ImageTk.PhotoImage(lay.resize((W, W), Image.Resampling.LANCZOS), master=c)
            photo = ImageTk.PhotoImage(base.resize((W, W), Image.Resampling.LANCZOS), master=c)
            bg = self._radar_layers = (W, photo, arcs)
        c.delete("all")
        self.draw_base()
        c.create_image(0, 0, image=bg[1], anchor="nw")
        left_busy = any(it["side"] and it["x"] < 0 for it in items)
        right_busy = any(it["side"] and it["x"] > 0 for it in items)
        if left_busy and self.main.cfg.get("radar_arcs", True):
            c.create_image(0, 0, image=bg[2]["L"], anchor="nw")
        if right_busy and self.main.cfg.get("radar_arcs", True):
            c.create_image(0, 0, image=bg[2]["R"], anchor="nw")
        cx = cy = W / 2
        k /= S
        sprites = self._radar_sprites
        if getattr(self, "_sprite_scale", None) != k:
            sprites.clear()
            self._sprite_scale = k
        for it in sorted(items, key=lambda t: -t["d"]):
            if it["d"] > rng * 1.05:
                continue
            sx, sy = cx + it["x"] * k, cy - it["y"] * k
            t = round(it["d"] / rng * 48) / 48
            col = _mix("#ff3b30", "#ffd23a", t * 2) if t < 0.5 else _mix("#ffd23a", "#2ee26d", (t - 0.5) * 2)
            hx, hy = it["dx"], it["dy"]
            angle = round(math.degrees(math.atan2(hx, hy)) / 3) * 3 if hx * hx + hy * hy > 0.04 else 0
            c.create_image(sx, sy, image=self.car_sprite(k, angle, col, "#0d1117", False))
        c.create_image(cx, cy, image=self.car_sprite(k, 0, "#ffffff", ACCENT, True))
        if not locked:
            c.create_text(W / 2, W / 2 - self.diam / 2 * 0.55, text="тяните мышью", fill=DIM, font=self.main.small, tags="rtxt")
        if me is None:
            c.create_text(W / 2, W / 2 + self.diam / 2 * 0.45, text="радар", fill=DIM, font=self.main.small, tags="rtxt")

    def car_sprite(self, k, angle, color, edge, player):
        sprites = self._radar_sprites
        key = (angle, color, edge, player)
        if key in sprites:
            sprites.move_to_end(key)
            return sprites[key]
        s, size = 3, 2 * (math.ceil(k * math.hypot(self.CAR_L, self.CAR_W) / 2) + 4) + 1
        mid = size * s / 2
        a = math.radians(angle)
        pts = self._car_poly(mid, mid, k * s, math.sin(a), -math.cos(a), self.CAR_L / 2, self.CAR_W / 2)
        xy = list(zip(pts[::2], pts[1::2]))
        im = Image.new("RGBA", (size * s, size * s))
        d = ImageDraw.Draw(im)
        d.polygon(xy, fill=color)
        d.line(xy + [xy[0]], fill=edge, width=s * (2 if player else 1), joint="curve")
        d.line(xy[:2], fill=edge, width=s * (3 if player else 2))
        photo = ImageTk.PhotoImage(im.resize((size, size), Image.Resampling.LANCZOS), master=self.canvas)
        sprites[key] = photo
        if len(sprites) > 256:
            sprites.popitem(last=False)
        return photo

    def draw_canvas(self, me, items):
        c, W = self.canvas, self.width
        c.delete("all")
        cx = cy = W / 2
        rr = self.diam / 2
        rng = self.range_m()
        k = (rr - 6) / rng
        ring = "#7c8696"
        self.draw_base()
        if not self.main.locked:
            c.create_text(cx, cy - rr * 0.55, text="перетаскивайте мышью", fill=DIM, font=self.main.small)
        c.create_oval(cx - rr + 3, cy - rr + 3, cx + rr - 3, cy + rr - 3, outline=ring, width=2)
        if me is None:
            c.create_text(cx, cy + rr * 0.45, text="радар", fill=DIM, font=self.main.small)
        # машины рядом сбоку — красные дуги слева/справа
        left_busy = any(it["side"] and it["x"] < 0 for it in items)
        right_busy = any(it["side"] and it["x"] > 0 for it in items)
        box = (cx - rr + 3, cy - rr + 3, cx + rr - 3, cy + rr - 3)
        if left_busy and self.main.cfg.get("radar_arcs", True):
            c.create_arc(*box, start=180 - 38, extent=76, style="arc", outline="#ff3b30", width=7)
        if right_busy and self.main.cfg.get("radar_arcs", True):
            c.create_arc(*box, start=-38, extent=76, style="arc", outline="#ff3b30", width=7)
        # соперники
        for it in sorted(items, key=lambda t: -t["d"]):
            if it["d"] > rng * 1.05:
                continue
            sx, sy = cx + it["x"] * k, cy - it["y"] * k
            t = it["d"] / rng
            col = _mix("#ff3b30", "#ffd23a", t * 2) if t < 0.5 else _mix("#ffd23a", "#2ee26d", (t - 0.5) * 2)
            hx, hy = it["dx"], it["dy"]
            n = math.hypot(hx, hy)
            ux, uy = (hx / n, -hy / n) if n > 0.2 else (0.0, -1.0)
            poly = self._car_poly(sx, sy, k, ux, uy, self.CAR_L / 2, self.CAR_W / 2)
            c.create_polygon(*poly, fill=col, outline="#0d1117", width=1)
            nose = self._car_poly(sx, sy, k, ux, uy, self.CAR_L / 2, self.CAR_W / 2)
            c.create_line(nose[0], nose[1], nose[2], nose[3], fill="#0d1117", width=2)    # передняя кромка
        # моя машина в центре
        poly = self._car_poly(cx, cy, k, 0.0, -1.0, self.CAR_L / 2, self.CAR_W / 2)
        c.create_polygon(*poly, fill="#ffffff", outline=ACCENT, width=2)
        c.create_line(poly[0], poly[1], poly[2], poly[3], fill=ACCENT, width=3)


class WeatherWindow(RelativeWindow):
    """Погода: температура трассы и воздуха, влажность трассы, осадки."""
    POS, ON = ("wx_x", "wx_y"), "weather"
    CARD = "#141922"

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        self.f_val = tkfont.Font(family=m.family, size=int(m.cfg["font"] * 1.5), weight="bold")
        self.card_h = int(self.rh * 2.5)
        self.gap = 8
        self.width = int(self.rh * 8.2)
        hide = set(m.cfg.get("wx_hide", []))
        self.cards = [k for k in ("track", "air", "wet", "rain") if k not in hide] or ["track"]
        n = len(self.cards)
        self._v = self.view()
        self.height = n * self.card_h + (n + 1) * self.gap
        if self._v == "compact":                                   # одна строка: трасса, воздух, влажность, осадки
            self.height = int(self.rh * 2.1)
            self.width = int(14 + sum(self.cw * {"track": 8.6, "air": 8.6, "wet": 15.0, "rain": 8.6}[k] for k in self.cards) + 8)
        self.canvas.config(width=self.width, height=self.height)
        self._sig = None

    def view(self):
        return "compact" if self.main.cfg.get("weather_view", "cards") == "compact" else "cards"

    @staticmethod
    def wet_label(w):
        return ("dry" if w < 0.03 else "damp" if w < 0.15 else "lightly wet" if w < 0.35
                else "wet" if w < 0.6 else "very wet" if w < 0.85 else "flooded")

    def tick(self, frame, ver):
        if self.view() != self._v:
            self.build()
        sig = (int(time.time() * 4), self.main.cfg["font"])
        if sig != self._sig:
            self._sig = sig
            self.draw(frame)

    def draw_compact(self, frame):
        m, c, W, H = self.main, self.canvas, self.width, self.height
        c.delete("all")
        if self.R:
            draw_rrect(c, 0, 0, W - 1, H - 1, self.R, fill=HDR_BG, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline=BORDER)
        f = frame or {}
        ok = bool(frame)
        num = lambda v, lo, hi: isinstance(v, (int, float)) and lo < v < hi
        x = 14
        for k in self.cards:
            if k == "track":
                tag, val, col = "ТРАССА", (f"{f['track_temp']:.0f}°" if ok and num(f.get("track_temp"), -50, 90) else "—"), FG
            elif k == "air":
                tag, val, col = "ВОЗДУХ", (f"{f['air']:.0f}°" if ok and num(f.get("air"), -50, 90) else "—"), FG
            elif k == "wet":
                w = max(0.0, min(1.0, f.get("wet") or 0.0)) if ok else 0.0
                tag, val, col = "ВЛАЖН.", (self.wet_label(w) if ok else "—"), ("#3aa0ff" if w >= 0.03 else FG)
            else:
                r = f.get("rain")
                pr = max(0.0, min(1.0, r)) * 100 if ok and isinstance(r, (int, float)) else None
                tag, val, col = "ДОЖДЬ", (f"{pr:.0f}%" if pr is not None else "—"), ("#3aa0ff" if pr else FG)
            c.create_text(x, int(H * 0.30), text=tag, fill=DIM, anchor="w", font=m.small)
            c.create_text(x, int(H * 0.68), text=val, fill=col, anchor="w", font=m.bold)
            x += int(self.cw * {"track": 8.6, "air": 8.6, "wet": 15.0, "rain": 8.6}[k])

    def _card(self, name, title):
        c, W, h, g = self.canvas, self.width, self.card_h, self.gap
        y = g + self.cards.index(name) * (h + g)
        draw_rrect(c, 2, y, W - 3, y + h, max(8, self.R // 2), fill=self.CARD, outline=BORDER)
        c.create_text(16, y + int(h * 0.22), text=title, fill=DIM, anchor="w", font=self.main.small)
        return y

    def draw(self, frame):
        if self._v == "compact":
            return self.draw_compact(frame)
        m, c, W, h = self.main, self.canvas, self.width, self.card_h
        c.delete("all")
        f = frame or {}
        air, trk = f.get("air"), f.get("track_temp")
        wet, rain = f.get("wet"), f.get("rain")
        ok = bool(frame)
        fv = lambda v: f"{v:.0f} °C" if (ok and isinstance(v, (int, float)) and -50 < v < 90) else "—"
        on = self.cards
        if "track" in on:        # температура трассы (значок дороги)
            y = self._card("track", "TRACK TEMP")
            iy = y + int(h * 0.64)
            c.create_polygon(18, iy + 11, 42, iy + 11, 36, iy - 11, 24, iy - 11, fill="#8b95a5", outline="")
            c.create_line(30, iy - 9, 30, iy + 9, fill=self.CARD, dash=(3, 3), width=2)
            c.create_text(54, iy, text=fv(trk), fill=FG, anchor="w", font=self.f_val)
        if "air" in on:          # температура воздуха (термометр)
            y = self._card("air", "AIR TEMP")
            iy2 = y + int(h * 0.64) + 2
            c.create_oval(24, iy2, 36, iy2 + 12, fill="#8b95a5", outline="")
            c.create_rectangle(27, iy2 - 14, 33, iy2 + 4, fill="#8b95a5", outline="")
            c.create_text(54, y + int(h * 0.64), text=fv(air), fill=FG, anchor="w", font=self.f_val)
        if "wet" in on:          # влажность трассы
            self.draw_wet(frame, ok, wet)
        if "rain" in on:         # осадки (облако с каплями)
            self.draw_rain(ok, rain)

    def draw_wet(self, frame, ok, wet):
        m, c, W, h = self.main, self.canvas, self.width, self.card_h
        y = self._card("wet", "TRACK WETNESS")
        bx0, bx1, by = 18, W - 20, y + int(h * 0.50)
        c.create_line(bx0, by, bx1, by, fill=TRACK, width=6, capstyle="round")
        w = max(0.0, min(1.0, wet)) if (ok and isinstance(wet, (int, float))) else 0.0
        if w > 0.005:
            c.create_line(bx0, by, bx0 + (bx1 - bx0) * w, by, fill="#3aa0ff", width=6, capstyle="round")
        tx = bx0 + (bx1 - bx0) * w
        c.create_oval(tx - 5, by - 5, tx + 5, by + 5, fill=FG, outline="#3aa0ff", width=2)
        c.create_text(16, y + int(h * 0.80), text=self.wet_label(w) if ok else "—", fill=FG, anchor="w", font=m.bold)

    def draw_rain(self, ok, rain):
        m, c, W, h = self.main, self.canvas, self.width, self.card_h
        y = self._card("rain", "PRECIPITATION")
        iy = y + int(h * 0.62)
        c.create_oval(16, iy - 6, 32, iy + 6, fill="#8b95a5", outline="")
        c.create_oval(26, iy - 11, 42, iy + 3, fill="#8b95a5", outline="")
        c.create_oval(34, iy - 6, 50, iy + 6, fill="#8b95a5", outline="")
        for dx in (22, 31, 40):
            c.create_line(dx, iy + 9, dx - 2, iy + 14, fill="#3aa0ff", width=2)
        pr = (max(0.0, min(1.0, rain)) * 100) if (ok and isinstance(rain, (int, float))) else None
        c.create_text(64, iy, text=f"{pr:.0f} %" if pr is not None else "—", fill=FG, anchor="w", font=self.f_val)


class StartLightsWindow(RelativeWindow):
    """Стартовые огни: видны только на стартовой решётке, синхронно с игрой."""
    POS, ON = ("lights_x", "lights_y"), "lights"
    OWN_ALPHA = True
    GREEN_HOLD = 4.0                                   # сколько секунд показывать зелёный после старта

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        self.lamp = int(self.rh * 1.7)
        self.n = 5
        self.width = int(self.n * self.lamp * 1.25 + self.lamp * 0.9)
        self.height = int(self.lamp * 1.9)
        self.canvas.config(width=self.width, height=self.height)
        self.top.attributes("-alpha", 0.0)
        self._sig = None
        self._prev_phase = None
        self._green_until = 0.0
        self._vis = None

    def state(self, frame):
        """(видно ли, сколько красных горит, всего красных, зелёный ли)."""
        now = time.monotonic()
        if not frame:
            return False, 0, 5, False
        phase, total = frame.get("game_phase"), int(frame.get("red_lights") or 5)
        total = total if 1 <= total <= 8 else 5
        me = next((x for x in frame["cars"] if x["player"]), None)
        on_grid = bool(me and not me["garage"] and me["speed"] < 8.0)
        prev, self._prev_phase = self._prev_phase, phase
        if phase == 4 and on_grid:
            self._green_until = 0.0
            return True, max(0, min(int(frame.get("start_light") or 0), total)), total, False
        if prev == 4 and phase == 5 and on_grid:         # огни погасли — игра дала зелёный
            self._green_until = now + float(self.main.cfg.get("lights_hold", self.GREEN_HOLD))
        if now < self._green_until:
            return True, 0, total, True
        return False, 0, total, False

    def tick(self, frame, ver):
        m = self.main
        show, lit, total, green = self.state(frame)
        if not m.locked:                                   # режим перемещения: показываем образец
            show, lit, total, green = True, 3, 5, False
        if m.hid(self.ON):
            show = False
        if total != self.n:
            self.n = total
            self.width = int(self.n * self.lamp * 1.25 + self.lamp * 0.9)
            self.canvas.config(width=self.width)
            self._sig = None
        key = (show, lit, total, green, m.locked)
        if key != self._sig:
            self._sig = key
            self.top.attributes("-alpha", 0.95 * self.opf() if show else 0.0)
            if show:
                self.draw(lit, total, green)

    def draw(self, lit, total, green):
        c, W, H, L = self.canvas, self.width, self.height, self.lamp
        c.delete("all")
        step = (W - L * 0.9) / total
        for i in range(total):
            cx, cy, r = L * 0.45 + step * (i + 0.5) + L * 0.0, H / 2, L * 0.46
            c.create_oval(cx - r - 3, cy - r - 3, cx + r + 3, cy + r + 3, fill="#1a1f29", outline="#05070a", width=2)
            if green:
                col, glow = "#2ee26d", "#1b7a3c"
            elif i < lit:
                col, glow = "#ff2a22", "#7a1511"
            else:
                col, glow = "#2a2f39", "#2a2f39"
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=glow, outline="")
            c.create_oval(cx - r * 0.82, cy - r * 0.82, cx + r * 0.82, cy + r * 0.82, fill=col, outline="")
            if col not in ("#2a2f39",):
                c.create_oval(cx - r * 0.45, cy - r * 0.55, cx - r * 0.05, cy - r * 0.2, fill=_mix(col, "#ffffff", 0.45), outline="")


class PitLimiterWindow(RelativeWindow):
    """Пит-лимитер: зелёный — включён, красный — выключен (на пит-лейне). Вне пит-лейна без лимитера скрыт."""
    POS, ON = ("lim_x", "lim_y"), "limiter"
    OWN_ALPHA = True

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        self.f_big = tkfont.Font(family=m.family, size=int(m.cfg["font"] * 1.3), weight="bold")
        self.height = int(self.rh * 2.1)
        self.width = int(self.rh * 7.6)
        self.canvas.config(width=self.width, height=self.height)
        self.top.attributes("-alpha", 0.0)
        self._sig = None

    def state(self, frame):
        """None — скрыт, True — лимитер включён, False — выключен, но мы на пит-лейне."""
        if not frame:
            return None
        me = next((x for x in frame["cars"] if x["player"]), None)
        inp = frame.get("inputs")
        on = bool(inp and inp.get("limiter"))
        if on:
            return True
        if me and me["in_pits"] and not me["garage"] and inp is not None:
            return False
        return None

    def tick(self, frame, ver):
        m = self.main
        st = self.state(frame)
        if not m.locked:
            st = True if st is None else st                  # образец при перемещении окна
        if m.hid(self.ON):
            st = None
        if st != self._sig:
            self._sig = st
            self.top.attributes("-alpha", 0.0 if st is None else 0.95 * self.opf())
            if st is not None:
                self.draw(st)

    def draw(self, on):
        c, W, H = self.canvas, self.width, self.height
        c.delete("all")
        col, glow = ("#2ee26d", "#17803f") if on else ("#ff3b30", "#8a1f19")
        draw_rrect(c, 0, 0, W - 1, H - 1, int(H * 0.4), fill="#0d1015", outline=glow)
        r = H * 0.30
        cx, cy = H * 0.55, H / 2
        c.create_oval(cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4, fill=glow, outline="")
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")
        c.create_oval(cx - r * 0.55, cy - r * 0.7, cx - r * 0.1, cy - r * 0.25, fill=_mix(col, "#ffffff", 0.5), outline="")
        c.create_text(H * 1.05, cy - H * 0.17, text="PIT LIMITER", fill=DIM, anchor="w", font=self.main.small)
        c.create_text(H * 1.05, cy + H * 0.17, text="ON" if on else "OFF", fill=col, anchor="w", font=self.f_big)


class FuelWindow(RelativeWindow):
    """Топливный калькулятор: уровень, расход (последний круг и среднее за 5), сколько нужно до конца."""
    POS, ON = ("fuel_x", "fuel_y"), "fuel"
    CARD = "#141922"

    def build(self):
        m = self.main
        sc = max(0.5, min(2.0, float(m.cfg.get("fuel_scale", 0.8))))
        sz = max(7, int(m.cfg["font"] * sc))
        fam = m.family
        self.cw, self.rh, self.R = int(m.cw * sc), int(m.rh * sc), int(m.R * sc) if self.rounded else 0
        self.f_val = tkfont.Font(family=fam, size=int(sz * 1.7), weight="bold")
        self.f_mid = tkfont.Font(family=fam, size=int(sz * 1.15), weight="bold")
        self.f_n = tkfont.Font(family=fam, size=sz)
        self.f_b = tkfont.Font(family=fam, size=sz, weight="bold")
        self.f_s = tkfont.Font(family=fam, size=max(6, sz - 3))
        self.width = int(self.rh * 9.2)
        self.height = int(self.rh * 11.2)
        self.height_ve = int(self.rh * 16.4)
        if not getattr(self, "_wheel", False):
            self._wheel = True
            self.canvas.bind("<MouseWheel>", lambda e: m.scale_fuel(0.05 if e.delta > 0 else -0.05))
        self.canvas.config(width=self.width, height=self.height)
        self._sig = None

    def stretch_size(self):
        stretch_apply(self.canvas, self.main._m.cfg, self.ON, self.width, getattr(self, "_cur_h", self.height), False)

    def stretch_items(self):
        stretch_apply(self.canvas, self.main._m.cfg, self.ON, self.width, getattr(self, "_cur_h", self.height), True)

    def fit_screen(self, H):
        """Окно с блоком энергии выше обычного и растёт вниз: если у нижнего края экрана, поднимаем его, чтобы блок не уезжал за экран."""
        if not self.main.locked:
            return
        try:
            x, y = int(self.main.cfg[self.POS[0]]), int(self.main.cfg[self.POS[1]])
            bx, by, bw, bh = screen_bounds(self.top)
            H = round(H * stretch_get(self.main._m.cfg, self.ON)[1])
            ny = max(by, min(y, by + bh - H - 6)) if by <= y < by + bh else y
            if ny != self.top.winfo_y():
                self.top.geometry(f"+{x}+{ny}")
        except (tk.TclError, KeyError, ValueError, TypeError):
            pass

    def tick(self, frame, ver):
        sig = (int(time.time() * 5), self.main.cfg["font"], self.main.cfg.get("fuel_reserve", 0.0), self.main.cfg.get("ve_reserve", 0.0), self.main.cfg.get("fuel_scale", 0.8))
        if sig != self._sig:
            self._sig = sig
            self.draw(frame)

    def draw(self, frame):
        m, c, W, rh = self.main, self.canvas, self.width, self.rh
        reserve = float(m.cfg.get("fuel_reserve", 0.0))
        ve_res = float(m.cfg.get("ve_reserve", 0.0))
        d = fuel_calc.compute(frame, reserve, m.cfg.get("fuel_avg", 5), ve_res) if frame else None
        if d and not m.cfg.get("fuel_ve", True):
            d["ve"] = None
        H = self.height_ve if (d and d.get("ve")) else self.height
        if int(c.cget("height")) != H:
            c.config(height=H)
        self._cur_h = H
        self.fit_screen(H)
        c.delete("all")
        if self.R:
            draw_rrect(c, 0, 0, W - 1, H - 1, self.R, fill=HDR_BG, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline=BORDER)
        # шапка
        cy = int(rh * 0.75)
        c.create_rectangle(14, cy - int(rh * 0.4), 18, cy + int(rh * 0.4), fill=MARK, outline="")
        c.create_text(28, cy, text="ТОПЛИВО", fill=FG, anchor="w", font=self.f_b)
        if reserve:
            c.create_text(W - 14, cy, text=f"запас +{reserve:g} кр.", fill=DIM, anchor="e", font=self.f_s)
        if not d:
            c.create_text(W // 2, H // 2, text="жду данные игры\n(топливо игрока)", fill=DIM, font=self.f_s, justify="center")
            return
        fuel, cap = d["fuel"], d["cap"]
        # уровень + полоска
        y = int(rh * 2.0)
        c.create_text(16, y, text=f"{fuel:.1f}", fill=FG, anchor="w", font=self.f_val)
        c.create_text(16 + self.f_val.measure(f"{fuel:.1f}") + 6, y + int(rh * 0.25), text="л", fill=DIM, anchor="w", font=self.f_n)
        if d["laps_fuel"] is not None:
            c.create_text(W - 14, y, text=f"{d['laps_fuel']:.1f} кр.", fill=ACCENT, anchor="e", font=self.f_mid)
        frac = max(0.0, min(1.0, fuel / cap)) if cap > 0 else 0.0
        col = "#2ee26d" if frac > 0.35 else "#ffc107" if frac > 0.15 else "#ff3b30"
        by, bh = int(rh * 3.05), max(8, int(rh * 0.32))
        c.create_rectangle(14, by, W - 14, by + bh, fill=TRACK, outline="")
        if frac > 0.005:
            c.create_rectangle(14, by, 14 + (W - 28) * frac, by + bh, fill=col, outline="")
        if cap > 0:
            c.create_text(14, by + bh + int(rh * 0.38), text=f"бак {cap:.0f} л", fill=DIM, anchor="w", font=self.f_s)
        # расход
        y0 = int(rh * 4.5)
        half = W // 2
        c.create_line(W // 2, y0, W // 2, y0 + int(rh * 2.0), fill=BORDER)
        c.create_text(16, y0 + int(rh * 0.2), text="ПОСЛЕДНИЙ КРУГ", fill=DIM, anchor="w", font=self.f_s)
        c.create_text(16, y0 + int(rh * 1.2), text=f"{d['last']:.2f} л" if d["last"] else "—", fill=FG, anchor="w", font=self.f_mid)
        c.create_text(half + 12, y0 + int(rh * 0.2), text=f"СРЕДНЕЕ ({d['n']} кр.)" if d["n"] else "СРЕДНЕЕ", fill=DIM, anchor="w", font=self.f_s)
        c.create_text(half + 12, y0 + int(rh * 1.2), text=f"{d['avg']:.2f} л" if d["avg"] else "—", fill=FG, anchor="w", font=self.f_mid)
        # до конца гонки
        y1 = int(rh * 7.0)
        c.create_line(14, y1 - int(rh * 0.3), W - 14, y1 - int(rh * 0.3), fill=BORDER)
        c.create_text(16, y1, text="ДО ФИНИША", fill=DIM, anchor="w", font=self.f_s)
        rows = [("кругов осталось", f"{d['left']:.1f}" if d["left"] is not None else "—", FG),
                ("нужно топлива", f"{d['need']:.1f} л" if d["need"] is not None else "—", FG)]
        for i, (lab, val, colr) in enumerate(rows):
            yy = y1 + int(rh * (0.95 + i * 0.85))
            c.create_text(16, yy, text=lab, fill=DIM, anchor="w", font=self.f_s)
            c.create_text(W - 14, yy, text=val, fill=colr, anchor="e", font=self.f_b)
        yy = y1 + int(rh * 2.85)
        if d["add"] is None:
            c.create_text(16, yy, text="ДОБАВИТЬ", fill=DIM, anchor="w", font=self.f_b)
            c.create_text(W - 14, yy, text="—", fill=DIM, anchor="e", font=self.f_mid)
        elif d["add"] > 0:
            c.create_text(16, yy, text="ДОБАВИТЬ", fill=FG, anchor="w", font=self.f_b)
            c.create_text(W - 14, yy, text=f"+{d['add']:.1f} л", fill="#ff5a4f", anchor="e", font=self.f_mid)
            if d["stops"]:
                c.create_text(W - 14, yy + int(rh * 0.8), text=f"заездов в боксы: {d['stops']}", fill=DIM, anchor="e", font=self.f_s)
        else:
            c.create_text(16, yy, text="ХВАТИТ", fill="#2ee26d", anchor="w", font=self.f_b)
            c.create_text(W - 14, yy, text=f"запас {-d['add']:.1f} л", fill="#2ee26d", anchor="e", font=self.f_mid)
        v = d.get("ve")
        if v:
            y2 = int(rh * 11.6)
            c.create_line(14, y2 - int(rh * 0.5), W - 14, y2 - int(rh * 0.5), fill=BORDER)
            c.create_text(16, y2, text="ВИРТ. ЭНЕРГИЯ", fill=DIM, anchor="w", font=self.f_s)
            if ve_res:
                c.create_text(W - 14, y2, text=f"запас +{ve_res:g} кр.", fill=DIM, anchor="e", font=self.f_s)
            vcol = "#2ee26d" if v["level"] > 35 else "#ffc107" if v["level"] > 15 else "#ff3b30"
            c.create_text(16, y2 + int(rh * 0.95), text=f"{v['level']:.1f}%", fill=FG, anchor="w", font=self.f_mid)
            if v["laps"] is not None:
                c.create_text(W - 14, y2 + int(rh * 0.95), text=f"{v['laps']:.1f} кр.", fill=ACCENT, anchor="e", font=self.f_mid)
            by2, bh2 = y2 + int(rh * 1.6), max(6, int(rh * 0.26))
            c.create_rectangle(14, by2, W - 14, by2 + bh2, fill=TRACK, outline="")
            if v["level"] > 0.5:
                c.create_rectangle(14, by2, 14 + (W - 28) * min(1.0, v["level"] / 100.0), by2 + bh2, fill=vcol, outline="")
            r0 = by2 + bh2 + int(rh * 0.75)
            c.create_text(16, r0, text="за круг", fill=DIM, anchor="w", font=self.f_s)
            c.create_text(W - 14, r0, text=(f"{v['last']:.2f}%" if v["last"] else "—") + "  /  ср. " + (f"{v['avg']:.2f}%" if v["avg"] else "—"),
                          fill=FG, anchor="e", font=self.f_n)
            r1 = r0 + int(rh * 0.85)
            if v["add"] is None:
                c.create_text(16, r1, text="до финиша", fill=DIM, anchor="w", font=self.f_s)
                c.create_text(W - 14, r1, text="—", fill=DIM, anchor="e", font=self.f_b)
            elif v["add"] > 0:
                c.create_text(16, r1, text=f"нужно {v['need']:.0f}%", fill=DIM, anchor="w", font=self.f_s)
                c.create_text(W - 14, r1, text=f"ДОЛИТЬ +{v['add']:.0f}%", fill="#ff5a4f", anchor="e", font=self.f_b)
            else:
                c.create_text(16, r1, text=f"нужно {v['need']:.0f}%", fill=DIM, anchor="w", font=self.f_s)
                c.create_text(W - 14, r1, text=f"хватит, запас {-v['add']:.0f}%", fill="#2ee26d", anchor="e", font=self.f_b)


# =========================================================================
# 4b. Новые панели: дельта, предупреждения, шины и тормоза, пит-стоп и стинт, гэпы
# =========================================================================
class MicroTracker:
    """Время каждого куска круга у каждой машины в кадре: сравниваем свой кусок со своим лучшим и с лучшим в своём классе."""
    G = 200                                           # опорных отметок на круге; куски любой длины считаются по ним

    def __init__(self):
        self.reset(None)

    def reset(self, key):
        self.key = key
        self.cars = {}
        self.laps = collections.deque(maxlen=800)     # (класс, моя ли, времена на отметках от начала круга)
        self.best = {}                                # n -> {"all": {класс: [..]}, "own": [..]}
        self.me, self.cls = None, None

    def segs(self, rel, n):
        G = self.G

        def T(f):
            pos = f * G
            i = min(G - 1, int(pos))
            return rel[i] + (rel[i + 1] - rel[i]) * (pos - i)
        return [T((i + 1) / n) - T(i / n) for i in range(n)]

    def ensure(self, n):
        b = self.best.get(n)
        if b is None:
            b = self.best[n] = {"all": {}, "own": [None] * n}
            for cls, mine, rel in self.laps:
                self._add(b, n, cls, mine, rel)
        return b

    def _add(self, b, n, cls, mine, rel):
        sg = self.segs(rel, n)
        al = b["all"].setdefault(cls, [None] * n)
        for i, v in enumerate(sg):
            if v <= 0.0:
                continue
            if al[i] is None or v < al[i]:
                al[i] = v
            if mine and (b["own"][i] is None or v < b["own"][i]):
                b["own"][i] = v

    def commit(self, st, cls, mine):
        arr = st["arr"]
        if not st["valid"] or any(a is None for a in arr):
            return
        lt = arr[-1] - arr[0]
        if not 15.0 < lt < 1800.0:
            return
        rel = [a - arr[0] for a in arr]
        if any(rel[i + 1] < rel[i] for i in range(self.G)):
            return
        self.laps.append((cls, mine, rel))
        for n, b in self.best.items():
            self._add(b, n, cls, mine, rel)

    def update(self, frame, now):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        length = frame.get("track_len", 0.0) if frame else 0.0
        if not me or length < 500.0 or not frame.get("track"):
            return
        key = (frame["track"], me["vehicle"])
        if key != self.key:
            self.reset(key)
        self.me, self.cls = me["key"], me["cls"]
        G = self.G
        for c in frame["cars"]:
            k, f = c["key"], (c["lap_dist"] % length) / length
            pit = bool(c["in_pits"] or c.get("garage"))
            st = self.cars.get(k)
            if st is None:
                self.cars[k] = {"f": f, "t": now, "arr": [None] * (G + 1), "valid": False}
                continue
            df, dt = f - st["f"], now - st["t"]
            if pit or dt > 2.5 or dt < 0.0 or df >= 0.15 or -0.5 < df < -1e-6:
                st["valid"] = False                       # бокс, зависание кадров, телепорт, задний ход — круг не считается
                if df < -0.5:
                    pass                                  # переход через линию ниже обработаем как обычно
                else:
                    st.update(f=f, t=now)
                    continue
            if df < -0.5:                                 # пересекли линию старта/финиша
                share = (1.0 - st["f"]) / max(1e-9, (1.0 - st["f"]) + f)
                tw = st["t"] + share * dt
                arr = st["arr"]
                j0 = int(st["f"] * G + 1e-6) + 1
                for j in range(max(1, j0), G):
                    fr = (j / G - st["f"]) / max(1e-9, 1.0 - st["f"])
                    arr[j] = st["t"] + fr * (tw - st["t"])
                arr[G] = tw
                self.commit(st, c["cls"], c["player"])
                st["arr"] = arr = [None] * (G + 1)
                arr[0] = tw
                st["valid"] = not pit
                for j in range(1, int(f * G + 1e-6) + 1):
                    arr[j] = tw + (j / G) / max(1e-9, f) * (now - tw)
            elif df >= -1e-6:
                arr = st["arr"]
                j0 = int(st["f"] * G + 1e-6) + 1
                for j in range(max(1, j0), int(f * G + 1e-6) + 1):
                    if arr[j] is None:
                        arr[j] = st["t"] + (j / G - st["f"]) / max(1e-9, df) * dt
            st.update(f=f, t=now)

    def mine(self, n):
        """Масти кусков текущего круга игрока: 'P' лучший среди всех в классе, 'G' личный лучший, 'Y' хуже личного лучшего,
        None — не проехан/круг не считается. Второй результат — номер текущего куска."""
        st = self.cars.get(self.me)
        if not st or not st["valid"] or st["arr"][0] is None:
            return [None] * n, None
        b = self.ensure(n)
        al, ow = b["all"].get(self.cls), b["own"]
        arr, G = st["arr"], self.G
        rel = [(a - arr[0]) if a is not None else None for a in arr]

        def T(p):
            i = min(G - 1, int(p))
            if rel[i] is None or rel[i + 1] is None:
                return None
            return rel[i] + (rel[i + 1] - rel[i]) * (p - i)
        out = []
        for i in range(n):
            t0, t1 = T(i / n * G), T((i + 1) / n * G)
            if t0 is None or t1 is None:
                out.append(None)
                continue
            v = t1 - t0
            ba = al[i] if al else None
            bo = ow[i]
            if ba is not None and v <= ba + 1e-4:
                out.append("P")
            elif bo is None or v <= bo + 1e-4:
                out.append("G")
            else:
                out.append("Y")
        cur = next((i for i, v in enumerate(out) if v is None), None)
        return out, cur


class BrakeTracker:
    """Точки торможения на лучшем круге: где (на карте) вы начали давить на тормоз перед поворотом."""
    ON_LEVEL, OFF_LEVEL, REARM_M = 0.30, 0.08, 70.0

    def __init__(self):
        self.reset(None)

    def reset(self, key):
        self.key = key
        self.points, self.best_t = [], None            # точки лучшего круга: (x, z, пройдено по кругу)
        self.lap, self.cur, self.clean = None, [], False
        self.armed, self.low, self.prev = True, 0.0, None

    def update(self, frame):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        length = frame.get("track_len", 0.0) if frame else 0.0
        inp = frame.get("inputs") if frame else None
        if not me or length < 500.0 or not frame.get("track") or not inp:
            return
        key = (frame["track"], me["vehicle"])
        if key != self.key:
            self.reset(key)
        lap, dist = me["laps"], me["lap_dist"]
        pit = bool(me["in_pits"] or me.get("garage"))
        if self.lap is None or lap < self.lap:
            self.lap, self.cur, self.clean = lap, [], not pit
            self.armed, self.low = True, 0.0
        elif lap > self.lap:
            lt = me["last"]
            if self.clean and lap == self.lap + 1 and 15.0 < lt < 1800.0 and len(self.cur) >= 1 and (self.best_t is None or lt < self.best_t):
                self.best_t, self.points = lt, list(self.cur)
            self.lap, self.cur, self.clean = lap, [], not pit
            self.armed, self.low = True, 0.0
        step = 0.0
        if self.prev is not None:
            step = (dist - self.prev) % length
            if step > length / 2.0:
                step = 0.0
        self.prev = dist
        if pit or step >= 200.0:
            self.clean = False
            return
        brk = float(inp.get("brk", 0.0))
        if brk < self.OFF_LEVEL:
            self.low += step
            if self.low >= self.REARM_M:
                self.armed = True
        else:
            self.low = 0.0
            if brk >= self.ON_LEVEL and self.armed and me["pos"] != (0.0, 0.0):
                self.cur.append((me["pos"][0], me["pos"][1], dist))
                self.armed = False


class DeltaTracker:
    """Дельта к лучшему (или прошлому) кругу: время на каждом отрезке круга сравнивается с эталоном."""
    STEP = 4.0

    def __init__(self):
        self.reset(None)

    def reset(self, key):
        self.key = key
        self.best = self.last = None                  # (расстояния, времена)
        self.best_t = self.last_t = None
        self.cur, self.lap, self.t0, self.clean = [], None, None, False
        self.pos_t = None
        self.acc, self.prev = 0.0, None               # пройдено с начала круга (не зависит от того, где у игры «ноль» дистанции)
        self.cuts, self.best_cuts, self.last_cuts = [], None, None      # времена конца S1 и S2 (от начала круга)
        self.best_time, self.last_time, self.psec = None, None, None
        self.delta = self.pred = self.ref_t = None
        self.hist = collections.deque(maxlen=400)     # (время, дельта) — для мини-графика
        self.ref_name = ""
        self.ref_pair = None
        self._delta_source = None
        self._dt_t = None
        self.micro_prev = None                        # результат прошлого круга по микро-секторам (держим, пока идёт начало нового)
        self.micro_key = None

    @staticmethod
    def _at(ds, ts, x):
        """Время на отметке пути x по записи (ds — пройденный путь, ts — время)."""
        i = bisect.bisect_left(ds, x)
        if i <= 0:
            return ts[0]
        if i >= len(ds):
            return ts[-1]
        f = (x - ds[i - 1]) / max(1e-6, ds[i] - ds[i - 1])
        return ts[i - 1] + (ts[i] - ts[i - 1]) * f

    def micro(self, n):
        """Список из n значений: на сколько секунд текущий круг быстрее (<0) или медленнее (>0) эталона в каждом куске круга
        (куски равной длины); None — этот кусок ещё не проехан. Второй результат — номер текущего куска или None."""
        ref = self.ref_pair
        if not ref or len(self.cur) < 2 or n < 2:
            return [None] * max(n, 0), None
        ds, ts = ref
        total = ds[-1]
        if total < 100.0:
            return [None] * n, None
        cds = [d for d, _ in self.cur]
        cts = [t for _, t in self.cur]
        reach = cds[-1]
        out = []
        for i in range(n):
            a, b = total * i / n, total * (i + 1) / n
            if reach < b:
                out.append(None)
                continue
            dc = self._at(cds, cts, b) - self._at(cds, cts, a)
            dr = self._at(ds, ts, b) - self._at(ds, ts, a)
            out.append(dc - dr)
        cur = next((i for i, v in enumerate(out) if v is None), None)
        return out, cur

    def update(self, frame, ref="best"):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        length = frame.get("track_len", 0.0) if frame else 0.0
        native = bool(frame and frame.get("game") == "lmu" and "player_delta_best" in frame and ref == "best")
        if not me or length < 500.0 or not frame.get("track"):
            if native:
                self.delta = self.pred = self.ref_t = None
            return
        key = (frame["track"], me["vehicle"])
        if key != self.key:
            self.reset(key)
        source = "lmu" if native else ref
        if source != self._delta_source:
            self._delta_source = source
            self.delta = self._dt_t = None
            self.hist.clear()
        gn = game_now()
        now = gn if gn is not None else frame["elapsed"]
        lap, dist = me["laps"], me["lap_dist"]
        pit = bool(me["in_pits"] or me["garage"])
        if self.lap is None or lap < self.lap:
            self.lap, self.t0, self.cur, self.clean = lap, now, [], False
            self.acc = 0.0
            self.cuts, self.psec = [], me.get("sector")
        elif lap > self.lap:
            if self.clean and len(self.cur) > 30 and lap == self.lap + 1:
                lt = me["last"] if me["last"] > 0 else now - self.t0
                if abs(lt - (now - self.t0)) >= 4.0:
                    lt = now - self.t0                       # время игры и наши часы разошлись — верим своим замерам
                if 15.0 < lt < 1800.0:
                    ds = [d for d, _ in self.cur] + [max(self.acc, self.cur[-1][0] + 1.0)]
                    ts = [t for _, t in self.cur] + [lt]
                    self.last, self.last_t = (ds, ts), lt
                    if len(self.cuts) == 2:
                        self.last_cuts, self.last_time = list(self.cuts), lt
                    if self.best_t is None or lt < self.best_t:
                        self.best, self.best_t = (ds, ts), lt
                        if len(self.cuts) == 2:
                            self.best_cuts, self.best_time = list(self.cuts), lt
            self.lap, self.t0, self.cur, self.clean = lap, now, [], not pit
            self.acc = 0.0
            self.pos_t = now
            self.cuts, self.psec = [], me.get("sector")
        sec = me.get("sector")
        if self.psec is not None and sec != self.psec and len(self.cuts) < 2 and now - self.t0 > 8.0:
            self.cuts.append(now - self.t0)              # граница сектора
        self.psec = sec
        # путь по кругу копим шагами: у игры «ноль» дистанции не всегда на линии таймера (особенно в rF2)
        step = 0.0
        if self.prev is not None:
            step = (dist - self.prev) % length
            if step > length / 2.0:
                step -= length
        self.prev = dist
        if pit:
            self.clean = False
            self.delta = self.pred = self.ref_t = None
            if native:
                self.hist.clear()
            return
        if abs(step) >= 200.0:
            self.clean = False                              # телепорт/сброс
            step = 0.0
        if step > 0.0:
            self.acc += step
            self.pos_t = now                                # момент, когда игра в последний раз обновила позицию
        if not self.cur:
            self.cur.append((0.0, 0.0))
        elif self.acc - self.cur[-1][0] >= self.STEP:
            self.cur.append((self.acc, (self.pos_t if self.pos_t is not None else now) - self.t0))
        use, name = (self.best, "к лучшему") if ref == "best" else (self.last, "к прошлому")
        if ref == "best" and use is None and self.last is not None:
            use, name = self.last, "к прошлому"
        self.ref_name = name
        self.ref_pair = use
        if native:
            # Точное значение из игры. Локальный круг по-прежнему нужен секторам и режиму «К прошлому».
            self.ref_name = "к лучшему"
            self.delta = frame["player_delta_best"]
            self.ref_t = me["best"] if self.delta is not None else None
            self.pred = self.ref_t + self.delta if self.ref_t is not None else None
            if self.delta is None:
                self.hist.clear()
            else:
                self.hist.append((now, self.delta))
            return
        if use is None or not self.cur:
            self.delta = self.pred = self.ref_t = None
            return
        ds, ts = use
        pos = self.acc
        if self.pos_t is not None:                          # позиция в данных игры обновляется реже кадров — доезжаем по скорости до текущего момента
            pos += max(0.0, min(0.3, now - self.pos_t)) * max(0.0, me["speed"])
        i = bisect.bisect_left(ds, pos)
        if i <= 0:
            rt = ts[0]
        elif i >= len(ds):
            rt = ts[-1]
        else:
            f = (pos - ds[i - 1]) / max(1e-6, ds[i] - ds[i - 1])
            rt = ts[i - 1] + (ts[i] - ts[i - 1]) * f
        self.ref_t = ts[-1]
        raw = (now - self.t0) - rt
        prev = self.delta
        pt = getattr(self, "_dt_t", None)
        self._dt_t = now
        if prev is None or abs(raw - prev) > 1.0 or pt is None or not (0.0 < now - pt < 1.0):
            self.delta = raw
        else:
            dt = now - pt
            alpha = 1.0 - math.exp(-dt / 0.3)                  # сглаживание по времени, не по кадрам: не зависит от частоты обновлений
            lim = 0.7 * dt + 0.004                             # реальная дельта меняется медленно — резкие скачки отсекаем
            self.delta = prev + max(-lim, min(lim, (raw - prev) * alpha))
        self.pred = self.ref_t + self.delta
        self.hist.append((now, self.delta))


class StintTracker:
    """Стинт, время в боксах и время за рулём у каждого пилота."""

    def __init__(self):
        self.reset(None)

    def reset(self, key):
        self.key = key
        self.drive = {}
        self.stint_t0 = self.stint_lap0 = None
        self.prev_pit = None
        self.pit_in_t, self.stand, self.last_stop, self.prev_t = None, 0.0, None, None
        self.in_stop = False
        self.now = 0.0
        self.stops = []
        self.laps, self.seen_lap = [], None                  # времена кругов текущего стинта

    def update(self, frame):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        if not me:
            return
        key = (frame.get("session_start"), frame.get("track"), frame.get("kind"))
        if key != self.key:
            self.reset(key)
        gn = game_now()
        now = gn if gn is not None else frame["elapsed"]
        self.now = now
        dt = now - self.prev_t if self.prev_t is not None else 0.0
        self.prev_t = now
        if not 0.0 <= dt < 5.0:
            dt = 0.0
        pit = bool(me["in_pits"] or me["garage"])
        drv = me["driver"] or frame.get("player_name") or "—"
        if not pit and me["speed"] > 1.0:
            self.drive[drv] = self.drive.get(drv, 0.0) + dt
        if self.stint_t0 is None:
            self.stint_t0, self.stint_lap0 = now, me["laps"]
        if pit and not self.prev_pit:
            self.pit_in_t, self.stand, self.in_stop = now, 0.0, True
        if pit and self.in_stop and me["speed"] < 1.0:
            self.stand += dt
        if self.prev_pit and not pit and self.in_stop:
            self.last_stop = (now - (self.pit_in_t or now), self.stand)
            self.stops.append(self.last_stop)
            self.in_stop = False
            self.laps = []
            self.stint_t0, self.stint_lap0 = now, me["laps"]
        self.prev_pit = pit
        if self.seen_lap is not None and me["laps"] > self.seen_lap and 20.0 < (me.get("last") or 0.0) < 3600.0 and not pit:
            self.laps.append(float(me["last"]))
            del self.laps[:-40]
        self.seen_lap = me["laps"]


class GapTracker:
    """Гэпы до соседей по классу и их изменение от круга к кругу."""

    def __init__(self):
        self.key, self.hist, self.lap = None, collections.deque(maxlen=8), None

    def neighbours(self, frame):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        if not me or frame["kind"] in TIMED_KINDS:
            return None
        ordered = order_cars(frame["cars"], False)
        group = [c for c in ordered if c["cls"] == me["cls"]] if me["cls"] != "UNKNOWN" else ordered
        i = next((k for k, c in enumerate(group) if c["player"]), None)
        if i is None:
            return None
        gaps = group_gaps(group, False)
        ahead = group[i - 1] if i > 0 else None
        behind = group[i + 1] if i + 1 < len(group) else None
        ga = gaps[me["key"]][1] if ahead else None
        gb = gaps[behind["key"]][1] if behind else None
        num = lambda v: v if isinstance(v, (int, float)) else None
        return {"me": me, "ahead": ahead, "behind": behind, "ga": num(ga), "gb": num(gb), "pos": i + 1, "n": len(group),
                "ga_txt": gaps[me["key"]][0] if ahead else "", "gb_txt": gaps[behind["key"]][0] if behind else ""}

    def update(self, frame):
        nb = self.neighbours(frame)
        if not nb:
            return
        key = (frame.get("session_start"), frame.get("track"))
        if key != self.key:
            self.key, self.hist, self.lap = key, collections.deque(maxlen=8), None
        lap = nb["me"]["laps"]
        if self.lap is not None and lap == self.lap + 1:
            self.hist.append((lap, nb["ga"], nb["gb"], nb["ahead"]["key"] if nb["ahead"] else None,
                              nb["behind"]["key"] if nb["behind"] else None))
        self.lap = lap

    def trend(self, which, nb):
        """(изменение секунд за круг, список значений) для соседа 'a' (впереди) или 'b' (позади)."""
        idx, who = (1, "ahead") if which == "a" else (2, "behind")
        key = nb[who]["key"] if nb.get(who) else None
        vals = [h[idx] for h in self.hist if h[idx] is not None and h[3 if which == "a" else 4] == key]
        cur = nb["ga" if which == "a" else "gb"]
        if cur is not None:
            vals = vals + [cur]
        vals = vals[-5:]
        if len(vals) < 2:
            return None, vals
        return (vals[-1] - vals[0]) / (len(vals) - 1), vals


class AlertEngine:
    """Предупреждения: часть горит, пока условие верно, часть показывается несколько секунд."""

    def __init__(self):
        self.events, self.cond = {}, {}
        self.pen_seen, self.rain_prev, self.key = {}, 0.0, None

    def post(self, ident, text, level, hold, kind=None):
        self.events[ident] = (text, level, time.time() + hold, kind)

    def active(self):
        now = time.time()
        for k in [k for k, v in self.events.items() if v[2] < now]:
            del self.events[k]
        items = [(v[1], v[0], v[2] if len(v) > 2 else None) for v in self.cond.values()] + \
                [(v[1], v[0], v[3] if len(v) > 3 else None) for v in self.events.values()]
        items.sort(key=lambda t: -t[0])
        return items

    def update(self, frame, cfg):
        self.cond = {}
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        if not me or me["garage"] or frame.get("in_realtime") is False:
            return
        key = (frame.get("session_start"), frame.get("track"), frame.get("kind"))
        if key != self.key:
            self.key, self.pen_seen, self.rain_prev = key, {}, frame.get("rain", 0.0)
            self.events.clear()
        if frame.get("yellow", 0) > 0 or frame.get("game_phase") == 6:
            self.cond["yellow"] = ("ЖЁЛТЫЙ ФЛАГ", 2, "yellow")
        if me.get("flag") == 1:
            self.cond["blue"] = ("СИНИЙ ФЛАГ: ПРОПУСТИТЕ", 2, "blue")
        pen = me["penalties"]
        if pen > self.pen_seen.get("p", pen):
            self.post("pen", f"ШТРАФ  ({pen})", 3, 12.0, "red")
        self.pen_seen["p"] = pen
        rain = frame.get("rain", 0.0)
        if rain > 0.08 and self.rain_prev <= 0.03:
            self.post("rain", "НАЧИНАЕТСЯ ДОЖДЬ", 2, 12.0)
        self.rain_prev = rain
        if not me["in_pits"]:
            d = fuel_calc.compute(frame, float(cfg.get("fuel_reserve", 0.0)), cfg.get("fuel_avg", 5))
            if d and frame["kind"] not in TIMED_KINDS:
                lf = d.get("laps_fuel")
                try:
                    pit_thr = float(cfg.get("fuel_pit_laps", 1.0))          # «пора в боксы»: топлива меньше, чем на столько кругов (0 — выключено)
                except (TypeError, ValueError):
                    pit_thr = 1.0
                if lf is not None and pit_thr > 0 and lf < pit_thr:
                    self.cond["fuel"] = ("ПИТ-СТОП: ТОПЛИВА МЕНЬШЕ КРУГА" if lf < 1.0
                                         else f"ПИТ-СТОП: ТОПЛИВА ~{lf:.1f} КР.", 4, "red")
                elif lf is not None and lf < 2.5:
                    self.cond["fuel"] = (("ЗАЕЗД В БОКСЫ: ТОПЛИВО ЗАКАНЧИВАЕТСЯ" if lf < 1.3 else f"МАЛО ТОПЛИВА: ~{lf:.1f} кр."), 3 if lf < 1.3 else 2)
                v = d.get("ve")
                if v and v.get("laps") is not None and v["laps"] < 2.5:
                    self.cond["ve"] = (("ЗАЕЗД В БОКСЫ: ЭНЕРГИЯ ЗАКАНЧИВАЕТСЯ" if v["laps"] < 1.3 else f"МАЛО ЭНЕРГИИ: ~{v['laps']:.1f} кр."), 3 if v["laps"] < 1.3 else 2)
        wh = me.get("wheels")
        if wh:
            if max(w["temp"] for w in wh) > 118.0:
                self.cond["tyre"] = ("ПЕРЕГРЕВ ШИН", 2)
            if max(w["brake"] for w in wh) >= 1100.0:
                self.cond["brake"] = ("ПЕРЕГРЕВ ТОРМОЗОВ", 2)
        if 0 < frame.get("max_laps", 0) < 100_000 and me["laps"] == frame["max_laps"] - 1 and frame["kind"] == "RACE":
            self.cond["last"] = ("ПОСЛЕДНИЙ КРУГ", 1, "white")


class WearTracker:
    """Износ каждого колеса за круг: разница остатка протектора между началом и концом круга."""
    KEEP = 10

    def __init__(self):
        self.reset(None)

    def reset(self, key):
        self.key, self.lap, self.start, self.hist = key, None, None, []

    def update(self, frame):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        if not me:
            return
        key = (intel.session_key(frame), me.get("key"), me.get("model"), me.get("vehicle"), me.get("front"), me.get("rear"))
        wh = me.get("wheels") or []
        w = [x.get("wear") if x.get("wear_known",True) else None for x in wh] or me.get("tyre_wear") or []
        if len(w)!=4 or not all(isinstance(v,(float,int)) and 0<=v<=1 for v in w):
            self.reset(None)
            return
        lap = me["laps"]
        if key != self.key or (self.lap is not None and (lap < self.lap or any(b>a+.01 for a,b in zip(self.start,w)))):
            self.reset(key)
        dirty = intel.in_lane(me) or me.get("lap_invalid") or intel.caution(frame)
        if self.lap is None or lap != self.lap:
            if self.lap is not None and lap==self.lap+1 and not (self.dirty or dirty):
                loss = [(a-b)*100 for a,b in zip(self.start,w)]
                if min(loss)>=0 and max(loss)<8:
                    self.hist = (self.hist+[loss])[-self.KEEP:]
            self.dirty = self.lap is None or dirty
            self.lap, self.start = lap, tuple(w)
        elif dirty:
            self.dirty = True

    def per_lap(self, n=3):
        """Средний износ за круг по четырём колёсам (последние n кругов) или None."""
        if not self.hist:
            return None
        part = self.hist[-n:]
        return [sum(h[i] for h in part) / len(part) for i in range(4)]




class LapLog:
    """Журнал кругов игрока: номер, время, температура трассы, заезд через боксы."""

    def __init__(self):
        self.reset(None)

    def reset(self, key):
        self.key, self.laps, self.seen, self.game_best = key, [], None, None

    def update(self, frame):
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        if not me:
            return
        key = (frame.get("session_start"), frame.get("track"), frame.get("kind"))
        if key != self.key:
            self.reset(key)
        b = me.get("best")
        self.game_best = float(b) if isinstance(b, (int, float)) and 20.0 < b < 3600.0 else None
        n = me.get("laps") or 0
        last = me.get("last")
        if self.seen is not None and n > self.seen and isinstance(last, (int, float)) and 20.0 < last < 3600.0:
            tt = frame.get("track_temp")
            self.laps.append({"n": n, "t": float(last), "pit": bool(me.get("in_pits") or me.get("garage")),
                              "temp": float(tt) if isinstance(tt, (int, float)) and -50 < tt < 90 else None})
            del self.laps[:-200]
        self.seen = n

    def best(self):
        """(время, номер круга или None): лучший из записанных и из данных игры."""
        rec = min((l for l in self.laps if not l["pit"]), key=lambda l: l["t"], default=None)
        if self.game_best is not None and (rec is None or self.game_best < rec["t"] - 1e-6):
            return self.game_best, None
        return (rec["t"], rec["n"]) if rec else (None, None)

    def rows(self, count, ref="prev"):
        """Последние count кругов (старые → новые) с дельтой: к прошлому кругу или к лучшему."""
        out = []
        for i in range(max(0, len(self.laps) - count), len(self.laps)):
            l, d = self.laps[i], None
            if not l["pit"]:
                if ref == "best":
                    before = [x["t"] for x in self.laps[:i] if not x["pit"]]
                    d = l["t"] - min(before) if before else None
                elif i > 0 and not self.laps[i - 1]["pit"]:
                    d = l["t"] - self.laps[i - 1]["t"]
            out.append(dict(l, d=d))
        return out


delta_tracker, stint_tracker, gap_tracker, alert_engine = DeltaTracker(), StintTracker(), GapTracker(), AlertEngine()
micro_tracker = MicroTracker()
brake_tracker = BrakeTracker()
def draw_radio_icon(c, x, cy, col):
    """Маленький микрофон: капсула, дужка, ножка + волны."""
    c.create_rectangle(x - 2, cy - 6, x + 2, cy + 1, fill=col, outline="")
    c.create_arc(x - 5, cy - 4, x + 5, cy + 5, start=180, extent=180, style="arc", outline=col, width=1)
    c.create_line(x, cy + 5, x, cy + 8, fill=col)
    c.create_line(x - 3, cy + 8, x + 3, cy + 8, fill=col)
    c.create_arc(x + 5, cy - 6, x + 11, cy + 2, start=-50, extent=100, style="arc", outline=col)


class PitLog:
    """Пит-стопы всех машин в гонке: на каком круге заехал и сколько стоял (от въезда в пит-лейн до выезда)."""
    MIN_S = 3.0                                          # короче — считаем помехой в данных, не стопом

    def __init__(self):
        self.session = None
        self.cars = {}

    def update(self, frame, now=None):
        now = time.time() if now is None else now
        if frame.get("session_start") != self.session:
            self.session, self.cars = frame.get("session_start"), {}
        if frame.get("kind") != "RACE":
            return
        for c in frame["cars"]:
            r = self.cars.setdefault(c["key"], {"in": False, "t0": 0.0, "lap": 0, "last": None, "n": 0, "armed": False})
            pit = bool(c.get("in_pits"))
            if not pit and not r["armed"] and (frame.get("game_phase", 5) >= 5 or c["laps"] >= 1):
                r["armed"] = True                          # машина уже на трассе после старта гонки
            if not r["armed"]:
                continue                                   # выезд из боксов на стартовую решётку — не пит-стоп
            if pit and not r["in"]:
                r["in"], r["t0"], r["lap"] = True, now, int(c["laps"]) + 1
            elif not pit and r["in"]:
                r["in"] = False
                dur = now - r["t0"]
                if dur >= self.MIN_S:
                    r["last"], r["n"] = (r["lap"], dur), r["n"] + 1

    def info(self, key, now=None):
        """(круг, секунды, идёт_сейчас) для последнего или текущего стопа, либо None."""
        r = self.cars.get(key)
        if not r:
            return None
        now = time.time() if now is None else now
        if r["in"]:
            return r["lap"], now - r["t0"], True
        if r["last"]:
            return r["last"][0], r["last"][1], False
        return None


lap_log = LapLog()
pit_log = PitLog()
wear_tracker = WearTracker()


def _card(win, title, sub=""):
    """Общая подложка и шапка небольшой панели."""
    m, c, W, H = win.main, win.canvas, win.width, win.height
    c.delete("all")
    if win.R:
        draw_rrect(c, 0, 0, W - 1, H - 1, win.R, fill=HDR_BG, outline=BORDER)
    else:
        c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline=BORDER)
    cy = int(win.rh * 0.75)
    c.create_rectangle(14, cy - int(win.rh * 0.38), 18, cy + int(win.rh * 0.38), fill=MARK, outline="")
    c.create_text(28, cy, text=title, fill=FG, anchor="w", font=m.bold)
    if sub:
        c.create_text(W - 14, cy, text=sub, fill=DIM, anchor="e", font=m.small)
    return c, cy


def _hm(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


class SimpleWindow(RelativeWindow):
    """Основа для новых панелей: размер задаёт WIDTH/HEIGHT в единицах строки, перерисовка по таймеру."""
    WIDTH, HEIGHT, HZ = 22.0, 6.0, 8
    TITLE = ""
    VIEW_KEY = None                      # ключ cfg с видом панели (если у неё несколько видов)
    NATIVE_PANEL = 0

    def view(self):
        return self.main.cfg.get(self.VIEW_KEY, "full") if self.VIEW_KEY else ""

    def dims(self, view):
        return self.WIDTH, self.HEIGHT

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        self._view = self.view()
        wd, ht = self.dims(self._view)
        self.width = int(self.cw * wd)
        self.height = int(self.rh * ht)
        self.f_huge = tkfont.Font(family=m.family, size=max(8, int(m.cfg["font"] * 2.1)), weight="bold")
        self.f_mid = tkfont.Font(family=m.family, size=max(8, int(m.cfg["font"] * 1.25)), weight="bold")
        if not getattr(self, "_wheel", False):
            self._wheel = True
            self.canvas.bind("<MouseWheel>", lambda e, k="scale_" + self.ON: self.wheel(k, 0.05 if e.delta > 0 else -0.05))
        self.canvas.config(width=self.width, height=self.height)
        self._sig = None

    def wheel(self, key, d):
        m = self.main._m
        m.cfg[key] = round(max(0.5, min(3.0, float(m.cfg.get(key, 1.0)) + d)), 2)
        self.build()
        m.save()

    def tick(self, frame, ver):
        if self.VIEW_KEY and self.view() != self._view:
            self.build()
        if self.NATIVE_PANEL and not self.native_eligible():
            self.stop_native_panel()
        sig = (int(time.time() * self.HZ), self.main.cfg["font"], self.main.locked)
        if sig != self._sig:
            self._sig = sig
            if not self.NATIVE_PANEL or not self.draw_native_panel(frame):
                self.draw(frame)

    def me(self, frame):
        return next((c for c in frame["cars"] if c["player"]), None) if frame else None


class LiveEngineerWindow(SimpleWindow):
    POS, ON = ("live_x", "live_y"), "live_engineer"
    HZ = 2
    VIEW_KEY = "live_view"

    def view(self):
        return tuple(intel.live_rows(self.main.cfg))

    def dims(self, view):
        return 42, 1.8 + max(1, len(view))

    def plan_for(self, frame, me):
        if frame.get("kind") != "RACE":
            self.pilot = None
            self.plan_key = None
            return {}
        key = (intel.session_key(frame), intel.identity(frame, me), frame.get("max_laps"),me.get("driver"),frame.get("track_config"))
        now = time.monotonic()
        if getattr(self, "plan_key", None) != key:
            self.plan_key, self.next_check, self.active = key, 0, {}
            self.history = self.pilot = None
        if now >= self.next_check and not (getattr(self, "reader", None) and self.reader.is_alive()):
            self.next_check = now + 5
            def load():
                plan = intel.active_plan(frame, me)
                if self.plan_key == key:
                    self.active = plan
                    if self.pilot is None and me.get("driver") and frame.get("track_len"):
                        import yassno_debrief as db
                        try:
                            pilot = db.read_pilot(STATS_DIR,frame,me)
                        except (OSError,ValueError,TypeError,KeyError,ArithmeticError,AttributeError) as exc:
                            print("Pilot history:",exc)
                            pilot = {}
                        if self.plan_key != key:
                            return
                        self.pilot = pilot
                    if not plan and self.history is None and all(key[1]) and frame.get("track_len"):
                        import yassno_strategy as strategy
                        try:
                            current = dict(game=frame.get("game"),kind="RACE",track=frame.get("track"),
                                           track_config=frame.get("track_config"),track_len=frame.get("track_len"),
                                           driver=me.get("driver"),model=me.get("model"),car=me.get("vehicle"),
                                           cls=me.get("cls"),car_path=me.get("car_path"),weekend=frame.get("weekend"))
                            history = strategy.race_history(STATS_DIR,key[1],current=current)
                        except (OSError,ValueError,TypeError,KeyError,ArithmeticError,AttributeError) as exc:
                            print("Race history:",exc)
                            history = {}
                        if self.plan_key == key:
                            self.history = history
            self.reader = threading.Thread(target=load, daemon=True)
            self.reader.start()
        return self.active

    def snapshot(self, frame, advice=None):
        m = self.main
        data, plan = {}, {}
        me = self.me(frame)
        values = {}
        if me:
            plan = self.plan_for(frame, me)
            if m.cfg.get("radio_enabled") and radio.button(m.cfg.get("radio_contact")):
                contact = m._m.radio.contact
                if not plan and contact.auto and contact.auto["visits"] == (me.get("pitstops") or 0):
                    plan = contact.auto
                else:
                    plan = contact.apply(plan, me)
                if advice is None:
                    advice = {}
            n = m.cfg.get("live_samples", 5)
            if n not in intel.WINDOWS:
                n = 5
            d = fuel_calc.compute(frame, 0., n, clean=True) if me.get("has_tel") and me.get("fuel") else None
            data = dict(d or {})
            rates = wear_tracker.per_lap(n) if len(wear_tracker.hist)>=2 else None
            if (not plan or plan.get("auto")) and getattr(self,"history",None):
                import yassno_strategy as strategy
                rates = strategy.seed_history(frame,me,data,rates,self.history)
            if frame.get("game")=="iracing":
                rates = None
                tracker = getattr(m._m,"ir_tread",None)
                if tracker and not frame.get("teammate_driving"):
                    data["ir_tread"] = tracker.estimate()
            if data.get("n", 0) < 2 and not data.get("history"):
                data["avg"] = data["stops"] = None
            if data.get("left") is not None and m.cfg.get("live_extra") and frame.get("end_et") and not 0 < (frame.get("max_laps") or 0) < 100000:
                data["left"] += 1
                if data.get("avg") and data.get("cap"):
                    data["stops"] = max(0, math.ceil((data["left"]*data["avg"] - data["fuel"])/data["cap"]))
            marker = None
            if frame.get("kind") == "RACE" and (advice is not None or "exit" in self._view):
                group = sorted((car for car in frame["cars"] if (car.get("place") or 0)>0),
                               key=lambda car: car["place"])
                _, marker = m._m.intel.analyze(frame, group, me, n, True)
            import yassno_debrief as db
            pilot = getattr(self,"pilot",None) or {}
            model = pilot.get("calibration",{})
            m._m.intel.pilot = pilot
            rates = db.apply_calibration(model,frame,me,data,rates)
            if "raw_avg" in data and data.get("stops") is not None and data.get("cap") and data.get("left") is not None and data.get("fuel") is not None:
                data["stops"] = max(0, math.ceil((data["left"]*data["avg"] - data["fuel"])/data["cap"]))
            radio_state = m._m.radio
            data["tyre_report"] = getattr(getattr(radio_state,"tyre_advisor",None),"report",None)
            window = getattr(radio_state,"weather",None)
            if window and m.cfg.get("radio_enabled") and m.cfg.get("radio_cat_weather",True):
                data["weather"] = window.current
            observed = radio_state.detector.pit_compare.observed_loss
            context = intel.pit_context(frame,me,getattr(m._m.intel,"history",{}),
                                        m.cfg.get("st_pit_loss"),observed)
            if (not context.blocked and not context.loss and (not plan or plan.get("auto")) and model.get("loss")):
                context.loss = model["loss"]
                context.measured = True
                data["confidence"] = model["loss_grade"]
                if model["loss_grade"]!="высокая":
                    context.scatter = max(context.scatter,1.25)
            if advice is not None and (not plan or plan.get("auto")) and frame.get("kind")=="RACE":
                candidate = intel.auto_plan(frame, me, data, rates)
                candidate = intel.refine_auto(candidate,radio_state.contact.auto,frame,me,context)
                advice["candidate"] = intel.explain_revision(candidate,radio_state.contact.auto)
                if candidate.get("rejoins"):
                    data["rejoins"] = candidate["rejoins"]
                # A rolling estimate needs no wheel binding and never changes the saved plan.
                if (not plan and candidate and not radio.button(m.cfg.get("radio_contact"))
                        and m.cfg.get("radio_cat_strategy",True)):
                    plan = candidate
            values = intel.live_values(frame, me, data, rates, plan, marker, advice, context, spoken=data)
            if frame.get("kind")=="RACE" and not context.blocked:
                data["audit_time"] = frame.get("elapsed") or 0.
                data["audit_loss"] = (marker[1] if marker else context.loss or intel.next_loss(plan,int(me.get("pitstops") or 0)))
        return values, data, plan

    def draw(self, frame):
        m = self.main
        c, cy = _card(self, "ТЕЛЕМЕТРИЯ")
        me = self.me(frame)
        values, data, _ = self.snapshot(frame)
        if not me or not self._view:
            c.create_text(14, self.rh*1.95, anchor="w", fill=DIM, font=m.small,
                          text="Жду телеметрию" if not me else "Выберите показатели")
            return
        for i,k in enumerate(self._view):
            y = int((1.95+i)*self.rh)
            text = values.get(k, "—")
            alert = (k == "balance" and text.startswith("-")) or (k == "pit" and text=="этот круг")
            color = "#ff735e" if alert else ACCENT if k in ("pit","exit","balance","lap") else FG
            label = intel.LIVE_ROWS[k][0]
            if k=="avg":
                label += " · история" if data.get("history") else f" · {data.get('n') or 0} кр."
            while len(text)>2 and m.bold.measure(text) > self.width*.51:
                text = text[:-2]+"…"
            c.create_text(14,y,text=label,fill=DIM,font=m.small,anchor="w")
            c.create_text(self.width-14,y,text=text,fill=color,font=m.bold,anchor="e")


def coach_turn(frame, distance, target):
    """Match the full map's automatic numbering. Unknown and intervening turns differ."""
    length = frame.get("track_len") or 0
    loop,_,_,_,track,_ = mapper.snapshot()
    if not loop or track!=frame.get("track") or not length or abs(mapper.length-length)>25:
        return ""
    return turn_marker(detect_corners(loop),len(loop),length,distance,target)


def turn_marker(corners,count,length,distance,target):
    points = [(idx*length/count,num) for idx,num,_ in corners]
    if not points:
        return ""
    delta = lambda x: abs((x-target+length/2)%length-length/2)
    x,num = min(points,key=lambda p:delta(p[0]))
    if any(12 < (pos-distance)%length < (target-distance)%length-75 for pos,_ in points):
        return None
    if delta(x)>75 or sum(delta(pos)<=75 for pos,_ in points)!=1:
        return ""
    return f"T{num}"


class EngineerWindow(SimpleWindow):
    POS, ON = ("radio_x", "radio_y"), "radio_enabled"
    WIDTH, HEIGHT = 40, 4.5
    OWN_ALPHA = True

    def update_contact(self, frame, now):
        m = self.main._m
        r = m.radio
        q = r.contact
        q.focus = r.team.focus
        me = self.me(frame)
        bound = bool(radio.button(m.cfg.get("radio_contact")))
        if not me or not r.session:
            return
        if not bound:
            q.poll(now, False)
            if frame.get("kind") != "RACE":
                return
            if not m.cfg.get("radio_cat_strategy", True):
                if not me.get("finish") and (m.cfg.get("radio_cat_lap",True) or m.cfg.get("radio_cat_fuel",True)):
                    m.live_engineer.plan_for(frame,me)
                return
        visits = me.get("pitstops") or 0
        if any(p and p["visits"] != visits for p in (q.auto, q.declined, q.proposal)):
            q.auto = q.proposal = q.declined = None
            q.plan, q.auto_after, q.refresh = {}, 0, 0
            if q.mode.startswith("auto") or q.mode == "estimate":
                q.show("",now,0)
        if q.auto and q.auto["target"] and (me.get("laps") or 0) >= q.auto["target"] and not intel.in_lane(me):
            q.auto, q.plan, q.refresh, q.auto_after = None, {}, 0, 0
        active = q.proposal if q.mode in ("auto","estimate") else getattr(q,"details",None) if q.mode=="offer" else None
        if active and not r.team.strategy(active):
            q.show("",now,0)
            active = None
        if q.mode=="grid" and not radio.grid_open(frame,me):
            if getattr(q,"grid_audio",None) is getattr(r.player,"cancel",False):
                r.player.stop()
            q.show("",now,0)
        if active and active.get("cover"):
            rival = next((c for c in frame.get("cars",()) if c.get("key")==active["opponent"]),None)
            if (not rival or intel.caution(frame) or frame.get("safety_flag") or intel.in_lane(rival)
                    or rival.get("place")!=active["cover"] or rival.get("missing_position")
                    or me.get("off_track") or me.get("local_yellow") or rival.get("off_track")):
                q.show("",now,0)
        if q.mode in ("auto","estimate") and (intel.in_lane(me) or me.get("finish")
                or (q.proposal["target"] or q.proposal["laps"]) <= (me.get("laps") or 0)):
            q.show("",now,0)
        if q.accepted and (me.get("pitstops") or 0) != q.accepted[0][1]:
            q.accepted = None
        if q.mode == "offer" and (me.get("in_pits") or me.get("garage") or me.get("finish")
                or (me.get("laps") or 0) >= q.offered[1] or (me.get("pitstops") or 0) != q.offered[0][1]):
            q.show("", now, 0)
        if now >= getattr(q, "refresh", 0) and (q.mode or frame.get("kind") == "RACE"):
            q.refresh = now + (.5 if q.mode else 2.)
            advice = {}
            q.values, q.fuel, plan = m.live_engineer.snapshot(frame, advice)
            candidate = advice.pop("candidate", {})
            if advice and not r.team.strategy(advice):
                advice.clear()
            if candidate and not r.team.strategy(candidate):
                candidate = {}
                if q.mode in ("auto","estimate"):
                    q.show("",now,0)
            key = q.key(plan, me)
            trial = (key,advice["stop"],advice.get("opponent")) if advice else None
            tactical = (candidate.get("gain") or candidate.get("cover") or
                        (candidate.get("revision") and candidate.get("reason") in
                         ("Топливо","Шины","Энергия","До финиша")))
            if tactical:
                trial = ("auto",candidate["visits"],candidate["target"],candidate.get("opponent"))
            stable = q.stable_change(trial,now)
            q.pair = intel.plan_pair(frame,me,q.fuel,plan,candidate,advice,stable or not trial)
            q.plan = plan
            pilot = getattr(m.live_engineer,"pilot",None)
            if (pilot and set(pilot)!={"familiar"} and not r.calls.briefed and radio.grid_open(frame,me)
                    and not q.mode and not q.tap and q.held is None and not r.caption
                    and not r.pending and not r.player.busy and not m.hid(self.ON)
                    and m.cfg.get("radio_cat_strategy",True)):
                if (frame.get("wet") or 0)>.05 or (frame.get("rain") or 0)>.02:
                    pilot = dict(pilot,calibration={})
                elif m.cfg.get("st_pit_loss") and intel.loss_seconds(m.cfg.get("st_pit_loss")) or plan and not plan.get("auto"):
                    pilot = dict(pilot,calibration={k:v for k,v in pilot.get("calibration",{}).items() if not k.startswith("loss")})
                rows,words = radio.team_briefing(pilot,frame,me,plan,q.fuel.get("ir_tread"),m.cfg)
                r.calls.briefed = True
                if rows:
                    q.grid_rows = rows
                    q.show("grid",now,9)
                    if words and not r.muted and not m.cfg.get("radio_text"):
                        r.player.play(m.cfg,"strategy.brief",words=words)
                        q.grid_audio = r.player.cancel
            if q.mode=="offer" and key and advice.get("stop")==q.offered[1] and advice.get("opponent")==getattr(q,"details",{}).get("opponent"):
                advice["previous"] = key[2]
                q.details = advice
            if q.mode=="estimate":
                if not candidate:
                    q.show("",now,0)
                else:
                    q.proposal = candidate
                    q.declined = candidate
            if plan and not plan.get("auto"):
                q.auto = q.declined = None
                if q.mode in ("auto","estimate"):
                    q.show("",now,0)
            elif frame.get("kind") == "RACE":
                can_offer = (not r.caption and not r.pending and not r.player.busy and not m.hid(self.ON)
                             and m.cfg.get("radio_cat_strategy", True)
                             and not (getattr(m.live_engineer,"reader",None) and m.live_engineer.reader.is_alive()))
                if not tactical or stable or q.mode=="auto":
                    q.consider_auto(candidate,now,can_offer,bound)
            if q.mode == "offer" and (key != q.offered[0] or advice.get("stop") != q.offered[1]
                                      or advice.get("opponent")!=getattr(q,"details",{}).get("opponent")):
                q.show("", now, 0)
            if (key and stable and advice and not q.mode and not q.tap and q.held is None and not q.accepted
                    and (not q.offered or q.offered[0]!=key or (advice.get("resource") and advice["stop"]<q.offered[1]))
                    and not r.caption and not r.player.busy and not r.pending
                    and not me.get("garage") and not me.get("in_pits") and not me.get("finish")
                    and m.cfg.get("radio_cat_strategy", True) and not m.hid(self.ON)):
                q.inform_only = not bound
                q.offered = key, advice["stop"], advice["gain"]
                advice["previous"] = key[2]
                q.details = advice
                q.show("offer", now, 9, "offer" if advice["stop"]<key[2] else "status")
        if (q.voice and not r.player.busy and not (r.caption and r.caption[0]>=5)
                and (q.mode in ("accept","keep","auto_yes","auto_no") or
                     (radio.clear_to_speak(frame) and (q.mode not in ("auto","estimate","offer")
                      or r.timing.free or (active and (active.get("resource") or active.get("reason") in ("Прокол","Повреждение"))))))):
            if not (r.muted or m.cfg.get("radio_text") or frame.get("kind") == "QUALIFYING"):
                proposal = q.details if q.mode=="offer" else q.proposal if q.mode in ("auto","estimate") else None
                if proposal and proposal.get("switch") and r.weather.spoken==proposal["switch"] and now<r.weather.next_call:
                    q.voice = ""
                    return
                if proposal and radio.overcut_call(proposal,proposal.get("stop") or proposal.get("target"),frame,me):
                    key,words = "strategy.overcut",()
                    r.gate = max(r.gate,now+5)
                else:
                    words = radio.spoken_answer(q,frame,me)
                    key = "strategy."+q.voice
                if words:
                    r.last = key
                    r.gate = max(r.gate,now+4)
                r.player.play(m.cfg,key,words=words)
            q.voice = ""

    @staticmethod
    def tactic_rows(data):
        rows = []
        if data.get("rejoins"):
            rows.extend(data["rejoins"])
        elif data.get("loss"):
            rows.append(("Потеря на пите",f'≈ {data["loss"]:.1f} с'))
        if data.get("gain"):
            rows.append(("Прогноз выигрыша",f'≈ {data["gain"]:.1f} с'))
        if data.get("cover"):
            rows.append((f'Отрыв от P{data["cover"]} на выезде',f'{data["baseline"]:+.1f} → {data["margin"]:+.1f} с'))
        if data.get("cut"):
            if data.get("rival_lap") is None:
                rows.append((f'P{data["rival_place"]} уже в гонке после пита',"Оверкат"))
                rows.append(("Отрыв после пита",f'{data["baseline"]:+.1f} → {data["margin"]:+.1f} с'))
            else:
                rows.append((f'Если пит P{data["rival_place"]} на {data["rival_lap"]}-м',data["cut"].split()[0]))
        return rows

    def detail(self, q, frame, me):
        v = getattr(q, "values", {})
        title = "Сводка"
        tag = "КРУГ " + v.get("lap", "—")
        keys = ("pit","range","wear","exit")
        if q.mode=="grid":
            return "Перед стартом","БРИФИНГ",q.grid_rows,""
        if q.mode == "menu":
            return "Запрос инженеру", f"{q.index+1:02} / 06", [(t,"") for t in radio.TOPICS], "Нажми для выбора  ·  Удерживай для ответа"
        if q.mode in ("auto","auto_yes","auto_no","estimate"):
            p = q.proposal
            if q.mode == "auto_no":
                return "План оставлен" if q.auto else "Предложение пропущено", tag, [("Стратегия","Без изменений")], ""
            title = {"auto":"Автостратегия","auto_yes":"План принят","estimate":"Прогноз стратегии"}[q.mode]
            rows = [("Ближайший пит",f'{p["target"]}-й круг' if p["target"] else "Без остановок"),
                    ("Остановок до финиша",str(p["count"])),("Причина" if p["target"] else "Учтено",p["reason"] if p["target"] else "Топливо и шины" if p["tyres"] else "Расход")]
            if p.get("previous"):
                rows[0] = ("Пит-стоп",f'{p["previous"]} → {p["target"]} кр.')
            if p.get("revision"):
                rows[0] = ("Пересчёт",p["revision"])
            if p.get("burn_change"):
                rows.append(("Расход за круг",p["burn_change"]))
            if p.get("save_target"):
                rows.append(("Без дозаправки",f"≤ {p['save_target']:.2f} л/кр."))
            if p.get("pace_loss") or p.get("switch") or (p.get("revision") and not p.get("gain") and not p.get("save_target")):
                rows.extend(row for row in intel.reason_rows(p) if row not in rows)
            if p.get("tyre_estimate"):
                rows.append(("Шины · оценка",f"порог {p['minimum']} %"))
            rows.extend(self.tactic_rows(p))
            if p.get("target") and v.get("exit") and not p.get("rejoins"):
                rows.append(("Выезд сейчас",v["exit"]))
            if p.get("history") and not p.get("rejoins"):
                rows.append((f"История · {p['history']} кр.",f"{p['burn']:.2f} л/кр."))
            if q.mode!="auto_yes" and len(getattr(q,"pair",()))>=4:
                rows = q.pair + rows[1:2] + rows[3:]
                if q.mode=="auto":
                    option = "Б" if p.get("revision") else "А"
                    return title,tag,rows,f"Удерживай 1,2 с · принять план {option}"
            return title, tag, rows, "Удерживай 1,2 с, чтобы принять" if q.mode=="auto" else ""
        if q.mode in ("offer","accept","keep"):
            key, stop, gain = q.offered
            if q.mode == "offer":
                details = getattr(q,"details",{"gain":gain})
                rows = [("Пит-стоп",f"{key[2]} → {stop} кр."),("Причина",details.get("reason","Темп"))]
                hint = "Прогноз · план без изменений" if getattr(q,"inform_only",False) else "Удерживай 1,2 с, чтобы принять"
                if len(getattr(q,"pair",()))>=4:
                    return "Смена стратегии","А → Б",q.pair+self.tactic_rows(details),hint
                return "Смена стратегии", "А → Б", rows+self.tactic_rows(details), hint
            ok = q.mode == "accept"
            return ("Меняем план" if ok else "Едем по плану"), tag, [("Пит-стоп",f"{stop if ok else key[2]} кр.")], ""
        if q.mode == "answer":
            title = radio.TOPICS[q.index]
            report = getattr(q,"fuel",{}).get("tyre_report")
            if q.index==2 and report:
                a,b,c,d = report["pct"]
                prefix = "≈ " if frame.get("game")=="iracing" else ""
                rows = [("Передние · Л / П",prefix+f"{a:.0f} / {b:.0f} %"),
                        ("Задние · Л / П",prefix+f"{c:.0f} / {d:.0f} %")]
                if "life" in v:
                    rows.append(("До порога",v["life"]))
                if report["finish"] is not None:
                    rows.append(("Финиш · мин.",f"≈ {report['finish']:.0f} %"))
                if "mix" in v:
                    rows.append(("Следующие шины",v["mix"]))
                if report["error"] is not None:
                    rows.append(("Ошибка на питах",f"{report['error']:.1f} п.п."))
                return "Остаток шин", "ПРОГНОЗ", rows, report["note"]+" · точность "+report["grade"]
            if q.index==2 and frame.get("game")=="iracing":
                estimate = getattr(q,"fuel",{}).get("ir_tread")
                if not estimate:
                    return title,"iRacing",[("Остаток","Недостаточно данных")],"Нужны замеры в боксах и дистанция"
                pct = estimate["pct"]
                labels = ("Передняя левая","Передняя правая","Задняя левая","Задняя правая")
                idx = min(range(4),key=pct.__getitem__)
                rows = [(labels[idx],f"≈ {int(pct[idx]+.5)} %"),
                        ("Передние · Л / П",f"{pct[0]:.0f} / {pct[1]:.0f} %"),
                        ("Задние · Л / П",f"{pct[2]:.0f} / {pct[3]:.0f} %")]
                if "finish" in v:
                    rows.append(("Финиш без смены",v["finish"]))
                return "Остаток шин","ОЦЕНКА",rows,f"Отрезков в расчёте · {estimate['count']}"
            if q.index in (3,4):
                place = (me.get("place") or 0) + (-1 if q.index == 3 else 1)
                other = next((c for c in frame["cars"] if c.get("place")==place and place>0), None)
                if not other or not me.get("place"):
                    return title, tag, [("Соперник","—")], ""
                rows = self.main._m.intel.rival_rows(frame,me,other,q.plan)
                return title,f"P{place}",rows,""
            if q.index == 5:
                rows = [(label, fmt.format(frame[k]) if frame.get(k) is not None else "—") for label,k,fmt in
                        (("Дождь","rain","{:.0%}"),("Воздух","air","{:.0f}°"),("Трасса","track_temp","{:.0f}°"))]
                if frame.get("weather_valid") is False:
                    rows[0] = ("Дождь","Нет данных")
                elif frame.get("wet") is not None:
                    rows.insert(1,("Влажность трассы",f'{frame["wet"]:.0%}'))
                window = getattr(self.main._m.radio,"weather",None)
                if window:
                    rows.extend(window.rows())
                return title, tag, rows, ""
            keys = (("plan","pit","window","add","exit"),("range","avg","balance","save"),("wear","life","finish","mix"))[q.index]
        rows = [(intel.LIVE_ROWS[k][0],v.get(k,"—")) for k in keys]
        if q.mode=="brief" or (q.mode=="answer" and q.index==0):
            if getattr(q,"focus",None):
                rows.insert(0,("Сейчас",q.focus))
        if q.mode=="answer" and q.index==0:
            if getattr(q,"pair",None):
                rows = q.pair + [row for row in rows if row[0] not in (intel.LIVE_ROWS["plan"][0],intel.LIVE_ROWS["pit"][0])]
            current = getattr(q,"plan",None) or {}
            if current.get("auto"):
                # The accepted plan holds the range at proposal time. Use live values here.
                current = dict(current,range_left=None)
                if current.get("reason")=="Топливо" and v.get("range"):
                    rows.append(("По топливу",v["range"]))
                elif current.get("reason")=="Шины" and v.get("life"):
                    rows.append(("Ресурс шин",v["life"]))
            rows.extend(intel.reason_rows(current))
            rows.extend(getattr(q,"fuel",{}).get("rejoins",[]))
            grade = getattr(q,"fuel",{}).get("confidence")
            if grade:
                rows.append(("Уверенность · пит",grade))
            rows.extend((label,v[k]) for k,label in (("loss","Потеря на пите"),("traffic","Трафик")) if k in v)
        return title,tag,rows,""

    def tick(self, frame, ver):
        m = self.main._m
        r, q = m.radio, m.radio.contact
        msg = r.caption
        text = msg[2] if msg else ""
        if not m.locked:
            text = text or "Через два круга в боксы"
        active = q.mode if frame and r.session and not (msg and msg[0]>=5) else ""
        hidden = m.hid(self.ON) or (not active and m.locked and
                  (not text or not (m.cfg.get("radio_captions", True) or m.cfg.get("radio_text"))))
        title, tag, rows, hint = ("Командная связь", "ТЕКСТ" if r.muted or m.cfg.get("radio_text") else "", [], "")
        if active and not hidden:
            title, tag, rows, hint = self.detail(q, frame, self.me(frame) or {})
        card = getattr(r,"coach_card",None) if msg and str(msg[1]).startswith("coach.") and not active else None
        feedback = getattr(r,"feedback_card",None)
        if feedback and msg is feedback[0] and not active:
            _,finished,detail,position = feedback
            tag = f"P{position}" if finished and position else "РАЗБОР" if finished else "ГОНКА"
            title = detail
        battle = getattr(r,"battle_card",None)
        if battle and msg is battle[0] and not active:
            _,edge,code = battle
            if code=="conserve" or edge:
                rows = [("Тактика","Береги шины" if code=="conserve" else "Защищай позицию")]
                if edge:
                    rows.append(("Соперник быстрее",edge))
                hint = msg[2] if code=="conserve" else ""
        traffic = getattr(r,"traffic_card",None)
        if traffic and msg is traffic[0] and not active:
            rows = list(rows or [])+traffic[1]
            hint = msg[2]
        scout = getattr(r,"scout_card",None)
        if scout and msg is scout[0] and not active:
            rows = [(scout[1],scout[2])] + list(rows or [])
            hint = msg[2]
        training = getattr(r,"training_card",None)
        if training and msg is training[0] and not active:
            title,tag,rows = msg[2],"ПРАКТИКА",training[1]
        pit = getattr(r,"pit_card",None)
        if pit and msg is pit[0] and not active:
            title,tag,rows = msg[2],"ПИТ",pit[1]
        if card and msg[1] in ("coach.better","coach.triple"):
            tag,action,gain,count = card
            title = "Задание выполнено" if count==3 else "Есть улучшение"
            rows = [("",action),("К исходному",f"−{gain:.2f} с")]
            hint = "● "*count+"○ "*(3-count)+f"   {count}/3"
        elif card and msg[1]=="coach.done":
            tag,_,gain,previous = card
            title = "Выигрыш в этом повороте"
            rows = [("Прошлый круг",f"−{previous:.2f} с".replace(".",",")),
                    ("Этот круг",f"−{gain:.2f} с".replace(".",","))]
            hint = "Оба круга быстрее исходного"
        elif card:
            tag,action,loss,brake_diff = card
            title = "Следующий поворот"
            hint = "Цель — три раза подряд"
            if getattr(r,"coach_returning",False):
                hint = "С прошлой тренировки  ·  цель 3/3"
            rows = [("",action)]
            if loss is not None:
                rows.append(("Потеря на участке",f"+{loss:.2f} с".replace(".",",")))
            if brake_diff:
                rows.append(("Раньше эталона" if brake_diff>0 else "Позже эталона",f"{round(abs(brake_diff))} м"))
        bar = 0
        if active in ("offer","auto","menu") and q.held is not None:
            bar = min(1., round((time.monotonic()-q.held)/(1.2 if active in ("offer","auto") else .65),2))
        pack = m.cfg.get("radio_pack")
        from yassno_radio_ui import crew_index, crew_name
        sig = (hidden,pack,title,tag,rows,hint,text,active,q.index,bar,m.op(self.ON,.94))
        if self._sig == sig:
            return
        self._sig = sig
        m.apply_op(self.top, self.canvas, hidden, sig[-1])
        if hidden:
            return
        c, h, w, f = self.canvas, self.rh, self.width, self.main
        height = int(h*(2.5+len(rows)*1.12+bool(hint)*1.2 if rows else 4.7))
        if self.height != height:
            self.height = height
            c.config(height=height)
        c.delete("all")
        accent = "#ffc265" if active in ("offer","auto") else "#d7fa74"
        draw_rrect(c,0,0,w-1,height-1,max(1,self.R),fill=HDR_BG,outline=BORDER)
        x = 14
        try:
            from yassno_radio_ui import portrait
            size = int(h*1.52)
            c.create_image(x,h*1.08,image=portrait(self,crew_index(pack),size,circle=True),anchor="w")
            x += size+10
        except (ImportError,OSError,tk.TclError):
            pass
        def label(x,y,t,font,color=FG,anchor="w",**kw):
            c.create_text(x,y,text=t,font=font,fill=color,anchor=anchor,**kw)
        label(x,.65*h,crew_name(pack).upper()+("  ·  ТРЕНЕР" if card else "  ·  TEAM RADIO"),f.small,accent)
        label(x,1.48*h,title,f.small if f.bold.measure(title)>w-x-10 else f.bold)
        label(w-14,.65*h,tag,f.bold if card and tag.startswith("T") else f.small,accent if card else DIM,"e")
        c.create_line(14,h*2.08,w-14,h*2.08,fill=BORDER)
        if not rows:
            label(14,h*3.32,text,f.bold,width=w-28)
        for i,(name,val) in enumerate(rows):
            y = h*(2.81+i*1.12)
            selected = active=="menu" and q.index==i
            if selected:
                draw_rrect(c,8,y-h*.54,w-8,y+h*.54,5,fill=accent,outline="")
            if card and not name:
                label(14,y,val,f.bold if f.bold.measure(val)<w-28 else f.small,accent)
                continue
            label(16,y,name,f.bold if selected else f.small,HDR_BG if selected else DIM)
            while len(val)>2 and f.bold.measure(val)>w-44-f.small.measure(name):
                val = val[:-2]+"…"
            label(w-16,y,"›" if selected else val,f.bold,HDR_BG if selected else accent if i==0 else FG,"e")
        if hint:
            label(14,height-h*.77,hint,f.small,accent)
        if bar:
            c.create_rectangle(10,height-5,10+(w-20)*bar,height-2,fill=accent,outline="")


class BobbleWindow(RelativeWindow):
    """The figure uses the normal drag/lock hooks. The plaque never changes its hit box."""
    POS, ON = ("bobble_x", "bobble_y"), "bobble"
    OWN_ALPHA = True

    def __init__(self, main):
        self.painter = bobble.Painter()
        self.driver = bobble.Driver()
        self.notice_top = self.notice_key = None
        self.last_draw = 0.
        super().__init__(main)
        self.top.title("Болванчик на приборке")
        self.top.bind("<Unmap>", self.hide_notice, add="+")

    def build(self):
        self.R = 8
        self.width = self.height = round(bobble.SIZE * self.main.scale)
        self.canvas.configure(width=self.width, height=self.height, bg=KEY)
        self.top.configure(bg=KEY)
        if os.name == "nt":
            self.top.attributes("-transparentcolor", KEY)
        self.rounded = True
        self._sig = None

    def stretch_items(self):
        # Tk Canvas.scale moves the anchor of a bitmap but cannot resize its pixels.
        # The sprite below is already sized for the stretched canvas.
        pass

    def hide_notice(self, event=None):
        if self.notice_key is not None:
            self.notice_top.withdraw()
            self.notice_key = None

    def notice(self, message):
        if not message or not self.main.locked or not self.top.winfo_ismapped() or self.opf() == 0:
            self.hide_notice()
            return
        x, y = self.top.winfo_rootx(), self.top.winfo_rooty()
        key = (message, x, y, self.width, self.height, self.opf())
        if self.notice_key == key:
            return
        if self.notice_top is None:
            t = self.notice_top = tk.Toplevel(self.top)
            t.withdraw()
            t.overrideredirect(True)
            t.attributes("-topmost", True)
            t.configure(bg=KEY)
            if os.name == "nt":
                t.attributes("-transparentcolor", KEY)
            self.notice_canvas = tk.Canvas(t, bg=KEY, highlightthickness=0)
            self.notice_canvas.pack()
            t.update_idletasks()
            set_click_through(t, True)
        t, cv = self.notice_top, self.notice_canvas
        screens = monitor_rects(self.top)
        width, height, font = bobble.card_format(cv, message[2], 400)
        px, py = bobble.placement((x, y, self.width, self.height), (width, height), screens)
        cv.delete("all")
        cv.configure(width=width, height=height)
        bobble.draw_card(cv, 0, 0, width, height, font, message)
        t.geometry(f"{width}x{height}+{px}+{py}")
        t.attributes("-alpha", max(.90, self.opf()))
        if self.notice_key is None:
            t.deiconify()
            set_click_through(t, True)
        self.notice_key = key

    def tick(self, frame, ver):
        now = time.monotonic()
        if now - self.last_draw < 1 / 36 and self._sig is not None:
            return
        self.last_draw = now
        m, c = self.main, self.canvas
        if m.hid(self.ON):
            frame = None
        cfg = m._m.cfg
        if not state["ok"] and frame is state["frame"] and time.time() - state["frame_ts"] > .35:
            frame = None
        pose, message = self.driver.tick(now, frame, lambda f: fuel_calc.compute(f, 0., cfg.get("fuel_avg", 5)))
        if not cfg.get("bobble_messages", True):
            message = None
        self.notice(message)
        size = min(int(c.cget("width")), int(c.cget("height")))
        style = (m.locked, m.hid(self.ON), self.opf(), cfg.get("win_style"))
        if self._sig != style:
            self._sig = style
            self.top.attributes("-alpha", 0. if style[1] else style[2])
        if style[1]:
            return
        photo = self.painter.picture(c, cfg.get("bobble_model", "pilot"), size, pose)
        if getattr(self, "_photo", None) is photo and self._draw_locked == m.locked:
            return
        self._photo, self._draw_locked = photo, m.locked
        if not hasattr(self, "_item"):
            self._item = c.create_image(0, 0, image=photo, anchor="nw")
            c.tag_lower(self._item)
        else:
            c.itemconfigure(self._item, image=photo)


class MicroWindow(SimpleWindow):
    """Микро-сектора: круг режется на N равных кусков, каждый красится как в F1:
    фиолетовый — лучший среди всех в классе, зелёный — личный лучший, жёлтый — хуже личного лучшего."""
    NATIVE_PANEL = 1
    POS, ON = ("micro_x", "micro_y"), "micro"
    WIDTH, HEIGHT, HZ = 28.0, 2.6, 10
    COL = {"P": "#b84dff", "G": "#2ee26d", "Y": "#ffd23f"}

    def n(self):
        try:
            return max(5, min(40, int(self.main.cfg.get("micro_n", 20))))
        except (TypeError, ValueError):
            return 20

    def values(self, frame):
        n = self.n()
        if not self.main.locked:                      # режим перемещения: образец
            vals = ["G", "P", "G", "Y", "Y", "G", "P", "P", "Y", "G"]
            k = max(1, n * 3 // 5)
            return [vals[i % 10] for i in range(k)] + [None] * (n - k), k
        return micro_tracker.mine(n)

    def draw(self, frame):
        m, c, W, H = self.main, self.canvas, self.width, self.height
        c.delete("all")
        if self.R:
            draw_rrect(c, 0, 0, W - 1, H - 1, self.R, fill=HDR_BG, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline=BORDER)
        n = self.n()
        vals, cur = self.values(frame)
        key = (n, micro_tracker.key)
        if vals and all(v is not None for v in vals):
            delta_tracker.micro_prev, delta_tracker.micro_key = list(vals), key       # круг закончен: запоминаем итог
        prev = delta_tracker.micro_prev if delta_tracker.micro_key == key else None
        pad, gap = 10, 2
        bw = (W - 2 * pad - gap * (n - 1)) / n
        top, bot = int(H * 0.30), int(H * 0.82)
        for i in range(n):
            v, dim = vals[i], False
            if v is None and prev:
                v, dim = prev[i], True                  # ещё не проехали — показываем, как было на прошлом круге
            x0 = pad + i * (bw + gap)
            col = "#2a3140" if v is None else _mix("#2a3140", self.COL[v], 0.45 if dim else 1.0)
            c.create_rectangle(x0, top, x0 + bw, bot, fill=col, outline="")
        if cur is not None and cur < n:
            x = pad + cur * (bw + gap) + bw / 2
            c.create_polygon(x - 4, 3, x + 4, 3, x, 9, fill=FG, outline="")


class DeltaWindow(SimpleWindow):
    NATIVE_PANEL = 10
    POS, ON = ("delta_x", "delta_y"), "delta"
    WIDTH, HEIGHT, HZ = 26.0, 7.0, 25
    VIEW_KEY = "delta_view"

    THEMES = ("ring", "wide", "pill", "tick", "segments", "chevrons")

    def theme(self):
        t = self.main.cfg.get("delta_theme", "full")
        return t if t in self.THEMES else ""

    def view(self):
        th = self.theme()
        if th:
            cf = self.main.cfg
            return "t:" + th + ":" + "".join("1" if cf.get(k, True) else "0" for k in ("delta_show_session", "delta_show_mine", "delta_show_pred"))
        v = self.main.cfg.get("delta_theme", "full")
        if v not in ("full", "bar", "sectors"):
            v = self.main.cfg.get("delta_view", "full")
        if v == "sectors":
            return "sectors" if self.main.cfg.get("delta_sec_bar", True) else "sectors_nb"
        return "bar" if v == "bar" else "full"

    def dims(self, view):
        return {"bar": (26.0, 2.2), "sectors": (34.0, 9.9), "sectors_nb": (34.0, 7.6)}.get(view, (26.0, 7.0))

    @staticmethod
    def _lt(t):
        return f"{int(t) // 60}:{t - 60 * (int(t) // 60):06.3f}" if t >= 60 else f"{t:.3f}"

    # ---------- темы оформления ----------
    DARK, GRN, RED_, GOLD = "#060708", "#24e84e", "#ff4a40", "#f2b705"
    LABELS = {"session": "ЛУЧШИЙ СЕССИИ", "mine": "МОЙ ЛУЧШИЙ", "pred": "ПРОГНОЗ"}

    def build(self):
        super().build()
        if self._view.startswith("t:"):
            self._theme_size()

    def _theme_size(self):
        m, rh = self.main, self.rh
        _, th, flags = self._view.split(":")
        self.th_name = th
        self.show = [k for k, f in zip(("session", "mine", "pred"), flags) if f == "1"]
        fs = m.cfg["font"]
        self.f_tm = tkfont.Font(family=m.family, size=max(9, int(fs * 1.3)), weight="bold")
        self.f_num = tkfont.Font(family=m.family, size=max(10, int(fs * 1.8)), weight="bold")
        self.f_lb = tkfont.Font(family=m.family, size=max(6, int(fs * 0.62)), weight="bold")
        n, gap = len(self.show), 6
        lw = max([self.f_lb.measure(self.LABELS[k]) for k in self.show] + [0])
        self.card_w = max(self.f_tm.measure("00:00.000"), lw) + int(rh * 1.1)
        self.card_h = int(rh * 2.55)
        self.cards_w = n * self.card_w + max(0, n - 1) * gap
        self.gap = gap
        if th == "ring":
            self.ring_d = int(rh * 5.2)
            self.width = self.ring_d + (10 + self.cards_w if n else 0)
            self.height = self.ring_d
        else:
            self.bar_w = max(self.cards_w, int(rh * 13))
            self.bar_h = {"wide": int(rh * 1.9), "pill": int(rh * 1.2), "tick": int(rh * 0.7), "segments": int(rh * 1.9), "chevrons": int(rh * 1.9)}[th]
            top = int(rh * 1.6) if th in ("tick", "pill") else 0
            self.width = self.bar_w
            self.height = top + self.bar_h + (gap + 4 + self.card_h if n else 0)
        self.canvas.config(width=self.width, height=self.height)

    def _tm(self, t):
        return "--:--.---" if not t or t <= 0 else f"{int(t) // 60:02d}:{t - 60 * (int(t) // 60):06.3f}"

    def _theme_values(self, frame):
        dt, m = delta_tracker, self.main
        if not m.locked:
            return -0.85, {"session": 138.120, "mine": 138.120, "pred": 138.120}
        me = next((c for c in frame["cars"] if c["player"]), None) if frame else None
        allb = [c["best"] for c in frame["cars"] if c.get("best", 0) > 0] if frame else []
        mine = (me["best"] if me and me.get("best", 0) > 0 else None) or dt.best_t
        return dt.delta, {"session": min(allb) if allb else None, "mine": mine, "pred": dt.pred}

    def _cards(self, c, x0, y0, style):
        """Карточки с лучшими кругами: rect — прямоугольники, pill — капсулы, panel — одна панель."""
        vals = self._vals
        n, cw, ch, gap = len(self.show), self.card_w, self.card_h, self.gap
        if not n:
            return
        if style == "panel":
            draw_rrect(c, x0, y0, x0 + self.cards_w, y0 + ch, int(ch * 0.25), fill=self.DARK, outline="")
        for i, k in enumerate(self.show):
            x = x0 + i * (cw + gap)
            if style == "pill":
                draw_rrect(c, x, y0, x + cw, y0 + ch, ch // 2, fill=self.DARK, outline="")
            elif style == "rect":
                draw_rrect(c, x, y0, x + cw, y0 + ch, int(ch * 0.18), fill=self.DARK, outline="")
            v = vals.get(k)
            col = self.GRN if k == "pred" else FG
            c.create_text(x + cw / 2, y0 + ch * 0.40, text=self._tm(v), fill=col, font=self.f_tm)
            c.create_text(x + cw / 2, y0 + ch * 0.78, text=self.LABELS[k], fill="#d6dae2", font=self.f_lb)
            if i == 0:                                      # золотая метка у первой карточки
                if style == "pill":
                    for xx in (x + 9, x + cw - 9):
                        c.create_oval(xx - 4, y0 + ch / 2 - 6, xx + 4, y0 + ch / 2 + 6, fill=self.GOLD, outline="")
                elif self.th_name in ("chevrons", "segments"):
                    c.create_polygon(x + 3, y0 + ch * 0.3, x + 9, y0 + ch / 2, x + 3, y0 + ch * 0.7, fill=self.GOLD, outline="")
                else:
                    c.create_line(x + 6, y0 + ch * 0.18, x + 6, y0 + ch * 0.82, fill=self.GOLD, width=2)

    def draw_theme(self, frame):
        m, c = self.main, self.canvas
        c.delete("all")
        d, self._vals = self._theme_values(frame)
        th, W = self.th_name, self.width
        span = max(0.1, float(m.cfg.get("delta_range", 1.0)))
        f = 0.0 if d is None else max(-1.0, min(1.0, d / span))
        col = self.GRN if (d is None or d <= 0) else self.RED_
        txt = "—" if d is None else f"{d:+.2f}"
        rh = self.rh
        if th == "ring":
            D = self.ring_d
            c.create_oval(2, 2, D - 2, D - 2, fill=self.DARK, outline="")
            pad = int(D * 0.07)
            c.create_arc(pad, pad, D - pad, D - pad, start=0, extent=359.9, style="arc", outline="#2a2d31", width=max(6, int(D * 0.09)))
            if d is not None and abs(f) > 0.005:
                c.create_arc(pad, pad, D - pad, D - pad, start=90, extent=-f * 270, style="arc", outline=col, width=max(6, int(D * 0.09)))
            tx, ty = D / 2, pad
            c.create_polygon(tx, ty - 6, tx + 6, ty, tx, ty + 6, tx - 6, ty, fill="#bfc3ca", outline="#111")
            bw, bh = int(D * 0.74), int(D * 0.32)
            c.create_rectangle(D / 2 - bw / 2, D / 2 - bh / 2, D / 2 + bw / 2, D / 2 + bh / 2, fill="#000", outline="")
            c.create_text(D / 2, D / 2 - bh / 2 - 9, text="ДЕЛЬТА", fill="#7d838d", font=self.f_lb)
            c.create_text(D / 2, D / 2, text=txt, fill=col if d is not None else DIM, font=self.f_num)
            self._cards(c, D + 10, (D - self.card_h) / 2, "panel")
            return
        top = int(rh * 1.6) if th in ("tick", "pill") else 0
        bh, bw = self.bar_h, self.bar_w
        y0 = top
        cy = y0 + bh / 2
        numw = self.f_num.measure("-0.00") + 18
        if th == "chevrons":
            pts = [0, cy, bh / 2, y0, bw - bh / 2, y0, bw, cy, bw - bh / 2, y0 + bh, bh / 2, y0 + bh]
            c.create_polygon(*pts, fill=self.DARK, outline="")
            mid = bw / 2
            half = bw / 2 - bh * 0.8
            step = max(10, int(bh * 0.5))
            nchev = int(abs(f) * half / step)
            sgn = 1 if f < 0 else -1                      # быстрее (минус) — стрелки вправо
            for i in range(nchev):
                x = mid + sgn * (i * step + 6)
                a = bh * 0.26
                c.create_line(x - sgn * a * 0.6, cy - a, x + sgn * a * 0.6, cy, x - sgn * a * 0.6, cy + a, fill=col, width=3)
            nx = mid - sgn * 12 if d is not None else mid
            c.create_text(nx, cy, text=txt, fill=col if d is not None else DIM, anchor=("e" if sgn > 0 else "w") if d is not None else "center", font=self.f_num)
        elif th in ("wide", "segments"):
            draw_rrect(c, 0, y0, bw, y0 + bh, int(bh * 0.15), fill=self.DARK, outline="")
            ix0, ix1 = 10, bw - numw - 6
            mid = (ix0 + ix1) / 2
            half = (ix1 - ix0) / 2
            xe = mid - f * half
            if th == "wide":
                if d is not None:
                    c.create_rectangle(min(mid, xe), y0 + bh * 0.22, max(mid, xe), y0 + bh * 0.78, fill=col, outline="")
                c.create_line(mid, y0 + bh * 0.1, mid, y0 + bh * 0.9, fill="#9aa0a8", width=1)
            else:
                n = 44
                for i in range(n):
                    x = ix0 + (ix1 - ix0) * (i + 0.5) / n
                    on = d is not None and min(mid, xe) <= x <= max(mid, xe)
                    c.create_line(x, y0 + bh * 0.22, x, y0 + bh * 0.78, fill=col if on else "#3a3d42", width=2)
                c.create_line(mid, y0 + bh * 0.1, mid, y0 + bh * 0.9, fill="#9aa0a8", width=1)
            c.create_text(bw - 10, cy, text=txt, fill=col if d is not None else DIM, anchor="e", font=self.f_num)
        elif th == "tick":
            draw_rrect(c, 0, y0, bw, y0 + bh, bh // 2, fill=self.DARK, outline="")
            mid = bw / 2
            half = bw / 2 - 14
            xe = mid - f * half
            if d is not None:
                c.create_line(min(mid, xe), cy, max(mid, xe), cy, fill=col, width=3)
            c.create_polygon(mid, cy - 4, mid + 4, cy, mid, cy + 4, mid - 4, cy, fill="#8a8f97", outline="")
            tw_ = self.f_num.measure(txt) + 28
            draw_rrect(c, mid - tw_ / 2, 0, mid + tw_ / 2, top - 2, 8, fill=self.DARK, outline="")
            c.create_text(mid, (top - 2) / 2, text=txt, fill=col if d is not None else DIM, font=self.f_num)
        else:                                               # pill
            mid = bw / 2
            half = bw / 2 - 30
            c.create_line(8, cy, bw - 8, cy, fill="#101214", width=max(5, int(bh * 0.3)), capstyle="round")
            px = mid - f * half
            tw_ = self.f_num.measure(txt) + 22
            draw_rrect(c, px - tw_ / 2, 0, px + tw_ / 2, top - 2, (top - 2) // 2, fill=col if d is not None else "#2a2d31", outline="")
            c.create_text(px, (top - 2) / 2, text=txt, fill="#04210b" if d is not None else DIM, font=self.f_num)
        cy0 = top + bh + self.gap + 4
        style = "pill" if th == "pill" else "rect"
        self._cards(c, (self.width - self.cards_w) / 2, cy0, style)

    def draw_sectors(self, frame):
        """Время текущего круга, прогноз и сектора: время и разница с секторами лучшего круга."""
        m, rh, W = self.main, self.rh, self.width
        dt = delta_tracker
        c, cy = _card(self, "ДЕЛЬТА", "к лучшему" if m.cfg.get("delta_ref", "best") == "best" else "к прошлому")
        gn = game_now()
        now = gn if gn is not None else (frame["elapsed"] if frame else 0.0)
        demo = not m.locked
        lap_t = (now - dt.t0) if dt.t0 is not None else None
        cuts, best, last = list(dt.cuts), dt.best_cuts, dt.last_cuts
        if demo:
            lap_t, cuts, best, last = 41.37, [28.9], [29.1, 61.0], [29.0, 60.8]
        c.create_text(14, int(rh * 1.95), text="КРУГ", fill=DIM, anchor="w", font=m.small)
        c.create_text(14, int(rh * 2.95), text=self._lt(lap_t) if lap_t is not None else "—", fill=FG, anchor="w", font=self.f_huge)
        pred = dt.pred if dt.pred else None
        if demo:
            pred = 90.55
        d = dt.delta if not demo else 0.34
        c.create_text(W - 14, int(rh * 1.95), text="ПРОГНОЗ", fill=DIM, anchor="e", font=m.small)
        c.create_text(W - 14, int(rh * 2.95), text=self._lt(pred) if pred else "—", fill=FG, anchor="e", font=self.f_mid)

        def secs(cs, total):
            out = []
            prev = 0.0
            for x in list(cs) + ([total] if total is not None and len(cs) == 2 else []):
                out.append(x - prev)
                prev = x
            return out
        cur = secs(cuts, None)
        ref = secs(best, dt.best_time) if best and dt.best_time else []
        old = secs(last, dt.last_time) if last and dt.last_time else []
        if demo:
            ref, old = [29.1, 31.9, 29.0], [29.0, 31.8, 29.1]
        cell = (W - 28) // 3
        for i in range(3):
            x0 = 14 + i * cell
            live = i < len(cur)
            val = cur[i] if live else (old[i] if i < len(old) else None)
            mx = x0 + cell // 2 - 4
            c.create_text(mx, int(rh * 4.65), text=f"S{i + 1}", fill=DIM, font=m.small)
            c.create_text(mx, int(rh * 5.45), text=f"{val:.3f}" if val is not None else "—", fill=FG if live else DIM, font=m.small)
            if val is not None and i < len(ref):
                dd = val - ref[i]
                col = "#2ee26d" if dd <= 0 else "#ff5a4f"
                if not live:
                    col = "#4a7a5a" if dd <= 0 else "#8a4a46"
                c.create_text(mx, int(rh * 6.4), text=f"{dd:+.3f}", fill=col, font=self.f_mid)
            else:
                c.create_text(mx, int(rh * 6.4), text="—", fill=DIM, font=self.f_mid)
            if i:
                c.create_line(x0 - 4, int(rh * 4.3), x0 - 4, int(rh * 6.9), fill=BORDER)
        # внизу: число и полоска дельты к лучшему кругу (можно отключить в настройках)
        if self._view == "sectors_nb":
            if d is not None:
                c.create_text(W - 14, int(rh * 3.75), text=f"{d:+.2f}", fill="#2ee26d" if d <= 0 else "#ff5a4f", anchor="e", font=m.bold)
        elif d is None:
            c.create_text(W // 2, int(rh * 7.9), text="Δ  —", fill=DIM, font=self.f_mid)
        else:
            col = "#2ee26d" if d <= 0 else "#ff5a4f"
            c.create_text(W // 2, int(rh * 7.9), text=f"{d:+.2f}", fill=col, font=self.f_mid)
            by, bh = int(rh * 8.7), max(8, int(rh * 0.36))
            x0, x1, mid = 14, W - 14, W // 2
            c.create_rectangle(x0, by, x1, by + bh, fill=TRACK, outline="")
            span = max(0.1, float(m.cfg.get("delta_range", 1.0)))
            xe = mid + max(-1.0, min(1.0, d / span)) * (mid - x0)
            c.create_rectangle(min(mid, xe), by, max(mid, xe), by + bh, fill=col, outline="")
            c.create_line(mid, by - 3, mid, by + bh + 3, fill=FG, width=2)

    def draw_bar(self, frame):
        """Только полоска и число."""
        m, rh, W, H = self.main, self.rh, self.width, self.height
        c = self.canvas
        c.delete("all")
        if self.R:
            draw_rrect(c, 0, 0, W - 1, H - 1, self.R, fill=HDR_BG, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline=BORDER)
        d = delta_tracker.delta
        if not m.locked:
            d = 0.34
        cy = H // 2
        if d is None:
            c.create_text(W // 2, cy, text="Δ  —", fill=DIM, font=self.f_mid)
            return
        col = "#2ee26d" if d <= 0 else "#ff5a4f"
        tw = int(self.cw * 6.4)
        c.create_text(12 + tw // 2, cy, text=f"{d:+.2f}", fill=col, font=self.f_mid)
        x0, x1 = 12 + tw + 4, W - 12
        mid = (x0 + x1) // 2
        bh = max(8, int(rh * 0.5))
        c.create_rectangle(x0, cy - bh // 2, x1, cy + bh // 2, fill=TRACK, outline="")
        span = max(0.1, float(m.cfg.get("delta_range", 1.0)))
        xe = mid + max(-1.0, min(1.0, d / span)) * (mid - x0)
        c.create_rectangle(min(mid, xe), cy - bh // 2, max(mid, xe), cy + bh // 2, fill=col, outline="")
        c.create_line(mid, cy - bh // 2 - 3, mid, cy + bh // 2 + 3, fill=FG, width=2)

    def tick(self, frame, ver):
        m = getattr(self.main, "_m", self.main)
        native = bool(frame and frame.get("game") == "lmu" and "player_delta_best" in frame
                      and m.cfg.get("delta_ref", "best") == "best")
        wait = bool(m.locked and not native and delta_tracker.best is None and delta_tracker.last is None)
        if wait != getattr(m, "delta_wait", False):          # нет круга-эталона — окно полностью прозрачное
            m.delta_wait = wait
            m.set_alpha()
            self._sig = None
        if wait:
            self.stop_native_panel()
            return
        super().tick(frame,ver)

    def draw(self,frame):
        self.draw_view(frame)

    def draw_view(self, frame):
        if self._view.startswith("t:"):
            return self.draw_theme(frame)
        if self._view in ("sectors", "sectors_nb"):
            return self.draw_sectors(frame)
        if self._view == "bar":
            return self.draw_bar(frame)
        m, rh, W = self.main, self.rh, self.width
        ref = m.cfg.get("delta_ref", "best")
        c, cy = _card(self, "ДЕЛЬТА", delta_tracker.ref_name if delta_tracker.ref_name else "")
        d = delta_tracker.delta
        demo = not m.locked
        if demo:
            d = 0.34
        if d is None:
            label = "Δ  —" if delta_tracker._delta_source == "lmu" else "проедьте чистый круг —\nпотом появится дельта"
            c.create_text(W // 2, int(rh * 3.0), text=label, fill=DIM, font=m.small, justify="center", width=W - 20)
            return
        col = "#2ee26d" if d <= 0 else "#ff5a4f"
        c.create_text(W // 2, int(rh * 2.2), text=f"{d:+.2f}", fill=col, font=self.f_huge)
        by, bh = int(rh * 3.55), max(8, int(rh * 0.36))
        x0, x1, mid = 14, W - 14, W // 2
        c.create_rectangle(x0, by, x1, by + bh, fill=TRACK, outline="")
        span = max(0.1, float(m.cfg.get("delta_range", 1.0)))
        f = max(-1.0, min(1.0, d / span))
        xe = mid + f * (mid - x0)
        c.create_rectangle(min(mid, xe), by, max(mid, xe), by + bh, fill=col, outline="")
        c.create_line(mid, by - 3, mid, by + bh + 3, fill=FG, width=2)
        # мини-график за последние секунды
        gy0, gh = int(rh * 4.3), int(rh * 1.4)
        c.create_line(x0, gy0 + gh // 2, x1, gy0 + gh // 2, fill=BORDER)
        if delta_tracker.hist and not demo:
            tn = delta_tracker.hist[-1][0]
            pts = [(x1 - (tn - t) / 12.0 * (x1 - x0), gy0 + gh / 2 - max(-1, min(1, dv / span)) * gh / 2) for t, dv in delta_tracker.hist if tn - t <= 12.0]
            if len(pts) >= 2:
                c.create_line(*[v for p in pts for v in p], fill=col, width=2)
        if delta_tracker.ref_t:
            c.create_text(14, int(rh * 6.0), text=f"эталон {fmt_lap(delta_tracker.ref_t)}", fill=DIM, anchor="w", font=m.small)
            if delta_tracker.pred and not demo:
                c.create_text(W - 14, int(rh * 6.0), text=f"прогноз {fmt_lap(delta_tracker.pred)}", fill=FG, anchor="e", font=m.small)


def session_clock(frame):
    """(название сессии, таймер, подпись) — то же, что в шапке таблицы: круг / осталось / прошло."""
    if not frame:
        return "", "", ""
    session = re.sub(r"(\D)(\d)", r"\1 \2", frame["label"]).upper()
    gn = game_now()
    now = gn if gn is not None else frame["elapsed"]
    end = frame["end_et"]
    if 0 < frame["max_laps"] < 100_000:
        lead_laps = max((x["laps"] for x in frame["cars"]), default=0)
        return session, f"{min(lead_laps + 1, frame['max_laps'])}/{frame['max_laps']}", "КРУГ"
    if 0 < end < 1e7:
        return session, fmt_hms(min(end, end - now)), ""
    return session, fmt_hms(now), "ПРОШЛО"


class _TimeCard(SimpleWindow):
    """Крупные часы в рамке: таймер сессии и локальное время. Размер подгоняется под шрифт."""
    WIDTH, HEIGHT, HZ = 17.0, 4.6, 4
    SAMPLE, TITLES = "0:00:00", ("PRACTICE 1", "")

    def build(self):
        super().build()
        m = self.main
        self.f_t = tkfont.Font(family=m.family, size=max(8, int(m.cfg["font"] * 1.7)), weight="bold")
        head = int(self.rh * 1.5)
        w = max(self.f_t.measure(self.SAMPLE) + 60,
                28 + m.bold.measure(self.TITLES[0]) + 20 + m.small.measure(self.TITLES[1]) + 44)
        self.width = int(w)
        self.height = head + self.f_t.metrics("linespace") + int(self.rh * 0.7)
        self.canvas.config(width=self.width, height=self.height)
        self._head = head

    def big_text(self, c, text, col=None):
        c.create_text(self.width // 2, self._head + (self.height - self._head) // 2, text=text, fill=col or FG, font=self.f_t)


class SessionTimerWindow(_TimeCard):
    NATIVE_PANEL = 3
    POS, ON = ("sesstime_x", "sesstime_y"), "sesstime"

    def draw(self, frame):
        m = self.main
        session, timer, caption = session_clock(frame)
        if not frame or not m.locked:
            session, timer, caption = ("RACE 1", "1:23:45", "") if not m.locked else ("", "", "")
        c, cy = _card(self, session or "СЕССИЯ", caption)
        if timer:
            self.big_text(c, timer)
        else:
            c.create_text(self.width // 2, self._head + (self.height - self._head) // 2, text="ЖДУ ИГРУ", fill=DIM, font=m.bold)


class ClockWindow(_TimeCard):
    NATIVE_PANEL = 4
    POS, ON = ("clock_x", "clock_y"), "clock"
    SAMPLE, TITLES = "00:00:00", ("ВРЕМЯ", "00.00")

    def draw(self, frame):
        m = self.main
        secs = bool(m.cfg.get("clock_seconds", True))
        c, cy = _card(self, "ВРЕМЯ", time.strftime("%d.%m"))
        self.big_text(c, time.strftime("%H:%M:%S" if secs else "%H:%M"))


class SpeedoWindow(SimpleWindow):
    """Спидометр: шесть видов — дуга, циферблат, тахометр, лента, цифровой, минимальный."""
    NATIVE_PANEL = 9
    POS, ON = ("speedo_x", "speedo_y"), "speedo"
    WIDTH, HEIGHT, HZ = 12.0, 12.0, 30
    VIEW_KEY = "speedo_view"
    VIEWS = ("arc", "dial", "tacho", "led", "digital", "minimal")

    def view(self):
        v = self.main.cfg.get("speedo_view", "arc")
        return v if v in self.VIEWS else "arc"

    def build(self):
        super().build()
        m, rh = self.main, self.rh
        v = self._view
        S = int(rh * 11.5)
        self.W, self.H = {"arc": (S, S), "dial": (S, S), "tacho": (S, S), "led": (int(rh * 17), int(rh * 4.6)),
                          "digital": (int(rh * 10.5), int(rh * 6.2)), "minimal": (int(rh * 7.0), int(rh * 3.0))}[v]
        self.width, self.height = self.W, self.H
        self.canvas.config(width=self.W, height=self.H)
        u = min(self.W, self.H)
        self.u = u

        def F(px, w="bold"):
            return tkfont.Font(family=m.family, size=-max(8, int(px)), weight=w)
        k = {"arc": (0.34, 0.2, 0.065), "dial": (0.07, 0.05, 0.08), "tacho": (0.22, 0.2, 0.075),
             "led": (0.5, 0.42, 0.2), "digital": (0.5, 0.0, 0.1), "minimal": (0.66, 0.6, 0.2)}[v]
        self.f_g, self.f_s, self.f_t = F(u * k[0]), F(u * k[1]), F(u * k[2])
        self.f_big = F(u * (0.52 if v == "digital" else 0.2))
        self._vmax = 0.0

    # ---------- данные ----------
    def values(self, frame):
        m = self.main
        mph = bool(m.cfg.get("speed_mph", False))
        if not m.locked:
            mx = 8500.0
            return {"spd": 255.0 if not mph else 158.0, "gear": "5", "rpm": 6900.0, "max": mx, "thr": 0.8, "brk": 0.0,
                    "fuel": 16.6, "mph": mph, "live": True, "pit_progress": 0.55}
        inp = frame.get("inputs") if frame else None
        me = self.me(frame)
        d = None
        try:
            d = fuel_calc.compute(frame, float(m.cfg.get("fuel_reserve", 0.0)), m.cfg.get("fuel_avg", 5)) if frame else None
        except Exception:
            d = None
        g = inp["gear"] if inp else 0
        return {"dec": bool(me and me["in_pits"] and not me["garage"]),
                "spd": me["speed"] * (2.23694 if mph else 3.6) if me else 0.0,
                "gear": "-" if not inp else "R" if g < 0 else "N" if g == 0 else str(g),
                "rpm": inp["rpm"] if inp else 0.0, "max": (inp["max_rpm"] if inp else 0.0) or 1.0,
                "thr": inp["thr"] if inp else 0.0, "brk": inp["brk"] if inp else 0.0,
                "fuel": d["fuel"] if d else None, "mph": mph, "live": bool(inp),
                "pit_progress": frame.get("pit_exit_progress") if frame else None}

    def pt(self, cx, cy, r, ang):
        a = math.radians(ang)
        return cx + r * math.cos(a), cy - r * math.sin(a)

    def rpm_col(self, f):
        s0 = float(self.main.cfg.get("shift_start", 82)) / 100.0
        return "#2ee26d" if f < s0 - 0.12 else "#ffc107" if f < s0 + 0.08 else "#ff3b30"

    def draw(self, frame):
        m, c = self.main, self.canvas
        c.delete("all")
        v = self.values(frame)
        self._vmax = max(self._vmax, v["spd"])
        W, H = self.W, self.H
        self.use_palette()
        # Не оставляем контур на переднем плане, когда подложка прозрачна.
        if c.back is None or c._back_alpha > 0:
            edge = self.EDGE if c.back is None else ""
            radius = min(self.R, H // 2) if self._view == "minimal" else self.R
            if radius:
                draw_rrect(c, 0, 0, W - 1, H - 1, radius, fill=self.LBG, outline=edge)
            else:
                c.create_rectangle(0, 0, W - 1, H - 1, fill=self.LBG, outline=edge)
        getattr(self, "draw_" + self._view)(c, v)

    # ---------- дуга оборотов ----------
    def draw_arc(self, c, v):
        W, u = self.W, self.u
        cx = cy = u / 2
        r = u * 0.43
        w = max(6, int(u * 0.075))
        f = max(0.0, min(1.0, v["rpm"] / v["max"]))
        box = (cx - r, cy - r, cx + r, cy + r)
        c.create_arc(*box, start=225, extent=-270, style="arc", outline=self.LTRACK, width=w)
        if f > 0.004:
            blink = f >= float(self.main.cfg.get("shift_flash", 98.5)) / 100.0 and int(time.time() * 8) % 2 == 0
            c.create_arc(*box, start=225, extent=-270 * f, style="arc", outline="#ffffff" if blink else self.rpm_col(f), width=w)
        r2 = r - w * 1.25
        b2 = (cx - r2, cy - r2, cx + r2, cy + r2)
        w2 = max(3, int(u * 0.03))
        c.create_arc(*b2, start=245, extent=-110, style="arc", outline=self.LTRACK, width=w2)
        c.create_arc(*b2, start=295, extent=110, style="arc", outline=self.LTRACK, width=w2)
        if v["thr"] > 0.01:
            c.create_arc(*b2, start=245, extent=-110 * min(1, v["thr"]), style="arc", outline="#2ee26d", width=w2)
        if v["brk"] > 0.01:
            c.create_arc(*b2, start=295, extent=110 * min(1, v["brk"]), style="arc", outline="#ff3b30", width=w2)
        c.create_text(cx, cy - u * 0.2, text=v["gear"], fill=self.INK if v["live"] else DIM, font=self.f_g)
        c.create_text(cx, cy + u * 0.1, text=f"{v['spd']:.1f}" if v.get("dec") else f"{v['spd']:.0f}", fill=self.INK, font=self.f_s)
        c.create_text(cx, cy + u * 0.23, text="MPH" if v["mph"] else "KPH", fill=self.INK2, font=self.f_t)
        if v["fuel"] is not None:
            c.create_text(cx, cy + u * 0.35, text=f"{v['fuel']:.1f} L", fill=self.INK, font=self.f_t)

    # ---------- аналоговый циферблат (светлый, «приборный») ----------
    NEEDLE = "#e5281d"
    SILVER = ("#17191c", "#4b5157", "#b3b8bf", "#a86b00", "#dde0e4", "#8e9298")     # приборная светлая палитра
    INK, INK2, LTRACK, AMB, LBG, EDGE = SILVER
    THEMED = False

    @classmethod
    def set_palette(cls, mode):
        cls.THEMED = mode != "light"          # в тёмной теме дуга/лента/цифры берут цвета темы, циферблаты остаются серебристыми

    def use_palette(self):
        if self.THEMED and self._view not in ("dial", "tacho"):
            self.INK, self.INK2, self.LTRACK, self.AMB, self.LBG, self.EDGE = FG, DIM, TRACK, ACCENT, BG, BORDER
        else:
            self.INK, self.INK2, self.LTRACK, self.AMB, self.LBG, self.EDGE = self.SILVER

    def dial_face(self, c, cx, cy, r):
        for k, col in enumerate(("#5d6065", "#8e9298", "#c8cbd0", "#9a9ea4", "#6f7378")):      # металлический ободок
            rr = r * (1.0 - k * 0.012)
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=col, outline="")
        rf = r * 0.94
        n = 14
        for k in range(n):                                                                   # светлая лицевая панель с мягким градиентом
            t = k / (n - 1)
            rr = rf * (1.0 - t * 0.55)
            col = _mix("#b7babf", "#e9ebed", t)
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=col, outline="")

    def hub(self, c, cx, cy, r, text=None, col="#ffffff"):
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#7b8794", outline="")
        r2 = r * 0.82
        c.create_oval(cx - r2, cy - r2, cx + r2, cy + r2, fill="#050607", outline="")
        if text is not None:
            c.create_text(cx, cy, text=text, fill=col, font=self.f_g)

    def needle(self, c, cx, cy, r0, r1, a, col=None, w=None):
        x0, y0 = self.pt(cx, cy, r0, a)
        x1, y1 = self.pt(cx, cy, r1, a)
        c.create_line(x0, y0, x1, y1, fill=col or self.NEEDLE, width=w or max(3, int(self.u * 0.018)), capstyle="round")

    def draw_dial(self, c, v):
        u = self.u
        cx = cy = u / 2
        r = u * 0.47
        self.dial_face(c, cx, cy, r)
        try:
            top = float(self.main.cfg.get("speedo_max", 340))
        except (TypeError, ValueError):
            top = 340.0
        if v["mph"]:
            top = round(top * 0.62137 / 20) * 20
        top = max(100.0, top)
        step = 20 if top <= 220 else 40
        for s in range(0, int(top) + 1, 10):
            a = 225 - 270 * s / top
            big = s % step == 0
            x0, y0 = self.pt(cx, cy, r * (0.80 if big else 0.86), a)
            x1, y1 = self.pt(cx, cy, r * 0.90, a)
            c.create_line(x0, y0, x1, y1, fill=self.INK, width=3 if big else 1)
            if big:
                tx, ty = self.pt(cx, cy, r * 0.64, a)
                c.create_text(tx, ty, text=str(s), fill=self.INK, font=self.f_t)
        draw_rrect(c, cx - r * 0.34, cy + r * 0.34, cx + r * 0.34, cy + r * 0.62, 6, fill="#0b0c0e", outline="#f2f3f4")
        c.create_text(cx, cy + r * 0.48, text=f"{v['spd']:.0f}", fill="#ffffff", font=self.f_s)
        c.create_text(cx, cy + r * 0.76, text="mph" if v["mph"] else "km/h", fill=self.INK2, font=self.f_t)
        a = 225 - 270 * min(1.0, v["spd"] / top)
        self.needle(c, cx, cy, -r * 0.14, r * 0.84, a)
        self.hub(c, cx, cy, r * 0.09)

    # ---------- тахометр ----------
    def draw_tacho(self, c, v):
        u = self.u
        cx = cy = u / 2
        r = u * 0.47
        self.dial_face(c, cx, cy, r)
        mx = v["max"]
        top = max(1000.0, math.ceil(mx / 1000.0) * 1000.0)
        rz = 0.92
        a0 = 225 - 270 * (mx * rz / top)
        rb = r * 0.86
        c.create_arc(cx - rb, cy - rb, cx + rb, cy + rb, start=a0, extent=-(a0 - (225 - 270 * mx / top)),
                     style="arc", outline=self.NEEDLE, width=max(4, int(u * 0.03)))
        for rpm in range(0, int(top) + 1, 500):
            a = 225 - 270 * rpm / top
            big = rpm % 1000 == 0
            x0, y0 = self.pt(cx, cy, r * (0.74 if big else 0.79), a)
            x1, y1 = self.pt(cx, cy, r * 0.83, a)
            c.create_line(x0, y0, x1, y1, fill=self.INK, width=3 if big else 1)
            if big:
                tx, ty = self.pt(cx, cy, r * 0.60, a)
                c.create_text(tx, ty, text=str(rpm // 1000), fill=self.INK, font=self.f_t)
        a = 225 - 270 * min(1.0, v["rpm"] / top)
        self.needle(c, cx, cy, r * 0.30, r * 0.86, a)
        self.hub(c, cx, cy, r * 0.27, text=v["gear"], col="#ffffff" if v["live"] else "#7b8794")
        c.create_text(cx, cy + r * 0.52, text=f"{v['spd']:.1f}" if v.get("dec") else f"{v['spd']:.0f}", fill=self.INK, font=self.f_s)
        c.create_text(cx, cy + r * 0.72, text="MPH" if v["mph"] else "KPH", fill=self.INK2, font=self.f_t)
        c.create_text(cx, cy + r * 0.86, text="x1000 rpm", fill=self.INK2, font=self.f_t)

    # ---------- лента светодиодов ----------
    def draw_led(self, c, v):
        W, H, u = self.W, self.H, self.u
        f = max(0.0, min(1.0, v["rpm"] / v["max"]))
        n, x0, x1, gap = 24, 10, W - 10, 3
        lw = (x1 - x0 - gap * (n - 1)) / n
        s0 = float(self.main.cfg.get("shift_start", 82)) / 100.0
        f0 = float(self.main.cfg.get("shift_flash", 98.5)) / 100.0
        blink = f >= f0 and int(time.time() * 8) % 2 == 0
        for i in range(n):
            th = s0 * (i + 1) / n * 0.0 + (f0 - 0.005) * (i + 1) / n
            col = "#2ee26d" if i < n * 0.45 else "#ff3b30" if i < n * 0.8 else "#4a90ff"
            lit = blink if f >= f0 else f >= th
            lx = x0 + i * (lw + gap)
            c.create_rectangle(lx, 8, lx + lw, 8 + H * 0.2, fill=col if lit else self.LTRACK, outline="")
        cy = H * 0.62
        c.create_text(W * 0.09, cy, text=v["gear"], fill=self.AMB if v["live"] else self.INK2, font=self.f_g)
        c.create_text(W * 0.5, cy - 2, text=f"{v['spd']:.1f}" if v.get("dec") else f"{v['spd']:.0f}", fill=self.INK, font=self.f_s)
        c.create_text(W * 0.5 + self.f_s.measure("000") / 2 + 8, cy + H * 0.16, text="MPH" if v["mph"] else "KPH", fill=self.INK2, anchor="w", font=self.f_t)
        for i, (val, col) in enumerate(((v["thr"], "#2ee26d"), (v["brk"], "#ff3b30"))):
            bx = W - 16 - i * 14
            c.create_rectangle(bx - 5, H * 0.4, bx + 5, H - 8, fill=self.LTRACK, outline="")
            hh = (H - 8 - H * 0.4) * max(0.0, min(1.0, val))
            c.create_rectangle(bx - 5, H - 8 - hh, bx + 5, H - 8, fill=col, outline="")
        progress = v.get("pit_progress")
        if progress is not None:
            c.create_rectangle(x0, H - 7, x1, H - 4, fill=self.LTRACK, outline="")
            if progress > 0:
                c.create_rectangle(x0, H - 7, x0 + (x1 - x0) * progress, H - 4, fill=ACCENT, outline="")

    # ---------- цифровой ----------
    def draw_digital(self, c, v):
        W, H = self.W, self.H
        gw = W * 0.26
        draw_rrect(c, 8, 8, 8 + gw, H * 0.62, 6, fill=ACCENT if v["live"] else TRACK, outline="")
        c.create_text(8 + gw / 2, H * 0.35, text=v["gear"], fill="#111", font=self.f_g)
        c.create_text(W - 12, H * 0.31, text=f"{v['spd']:.0f}", fill=self.INK, anchor="e", font=self.f_big)
        c.create_text(W - 12, H * 0.57, text="MPH" if v["mph"] else "KPH", fill=self.INK2, anchor="e", font=self.f_t)
        f = max(0.0, min(1.0, v["rpm"] / v["max"]))
        by = H * 0.74
        c.create_rectangle(8, by, W - 8, by + H * 0.08, fill=self.LTRACK, outline="")
        c.create_rectangle(8, by, 8 + (W - 16) * f, by + H * 0.08, fill=self.rpm_col(f), outline="")
        for i, (val, col) in enumerate(((v["thr"], "#2ee26d"), (v["brk"], "#ff3b30"))):
            yy = H * 0.86 + i * H * 0.06
            c.create_rectangle(8, yy, W - 8, yy + H * 0.045, fill=self.LTRACK, outline="")
            c.create_rectangle(8, yy, 8 + (W - 16) * max(0.0, min(1.0, val)), yy + H * 0.045, fill=col, outline="")

    # ---------- минимальный ----------
    def draw_minimal(self, c, v):
        W, H = self.W, self.H
        c.create_text(W * 0.14, H / 2, text=v["gear"], fill=self.AMB if v["live"] else self.INK2, font=self.f_g)
        c.create_text(W * 0.74, H * 0.45, text=f"{v['spd']:.0f}", fill=self.INK, anchor="e", font=self.f_s)
        c.create_text(W * 0.76, H * 0.62, text="MPH" if v["mph"] else "KPH", fill=self.INK2, anchor="w", font=self.f_t)


class LapLogWindow(SimpleWindow):
    """Журнал времён кругов: последние N кругов, дельта, температура трассы и лучший круг."""
    NATIVE_PANEL = 5
    POS, ON = ("laplog_x", "laplog_y"), "laplog"
    WIDTH, HEIGHT, HZ = 36.0, 12.0, 4
    COLS = (("n", "КРУГ", 5.5), ("t", "ВРЕМЯ", 9.5), ("d", "ДЕЛЬТА", 9.5), ("tmp", "ТРАССА", 8.5))      # ширины в цифрах жирного шрифта

    def u(self):
        return max(6, self.main.bold.measure("0"))

    def opts(self):
        cf = self.main.cfg
        try:
            n = max(1, min(12, int(cf.get("laplog_count", 5))))
        except (TypeError, ValueError):
            n = 5
        return (n, bool(cf.get("laplog_best", True)), bool(cf.get("laplog_delta", True)), bool(cf.get("laplog_temp", True)),
                "best" if cf.get("laplog_ref") == "best" else "prev", bool(cf.get("laplog_newest", True)),
                bool(cf.get("laplog_record", True)))

    def view(self):
        return "|".join(map(str, self.opts()))

    def cols(self):
        _, _, sd, st, _, _, _ = self.opts()
        return [c for c in self.COLS if (c[0] != "d" or sd) and (c[0] != "tmp" or st)]

    def dims(self, view):
        n, sb = self.opts()[:2]
        w = (2 * 14 + self.u() * sum(c[2] for c in self.cols())) / self.cw
        return w, 1.9 + 1.5 + n * 1.5 + (1.9 if sb else 0.3) + (1.05 if self.opts()[-1] else 0)

    @staticmethod
    def fmt(t):
        return f"{int(t // 60)}:{t - 60 * (int(t // 60)):06.3f}" if t is not None else "—"

    def sample(self, n):
        base = 136.9
        out, prev = [], None
        for i in range(n):
            t = base + (0.2, 0.55, -0.15, 0.3, 0.45, -0.1, 0.25, 0.6, 0.05, 0.35, 0.4, 0.15)[i % 12]
            out.append({"n": 20 - n + i, "t": t, "pit": False, "temp": 23.4, "d": None if prev is None else t - prev})
            prev = t
        return out, (136.75, 11)

    def draw(self, frame):
        m, rh, W, cw = self.main, self.rh, self.width, self.cw
        n, show_best, show_d, show_t, ref, newest, show_record = self.opts()
        rows = lap_log.rows(n, ref)
        best = lap_log.best()
        record = frame.get("lap_record") if frame else None
        c, cy = _card(self, "ЖУРНАЛ КРУГОВ", "")
        if not rows and not m.locked:
            rows, best = self.sample(n)
            record = 135.820 if record is None else record
        cols = self.cols()
        u = self.u()
        xs, x = {}, 14
        for key, title, w in cols:
            xs[key] = x
            x += int(u * w)
        hy = int(rh * 2.3)
        for key, title, w in cols:
            c.create_text(xs[key] + (int(u * w) - 8 if key != "n" else 4), hy, text=title, fill=ACCENT, anchor="e" if key != "n" else "w", font=m.small)
        bt = best[0]
        shown = list(reversed(rows)) if newest else rows
        y0 = int(rh * 3.0)
        step = int(rh * 1.5)
        if not rows:
            c.create_text(W // 2, y0 + step * n // 2, text="жду первый круг", fill=DIM, font=m.small)
        for i, r in enumerate(shown):
            ytop = y0 + i * step
            c.create_rectangle(4, ytop, W - 5, ytop + step, fill=ROW_A if i % 2 == 0 else ROW_B, outline="")
            yy = ytop + step // 2
            pit = r["pit"]
            c.create_text(xs["n"] + 4, yy, text=str(r["n"]), fill=DIM if pit else FG, anchor="w", font=m.bold)
            isbest = bt is not None and abs(r["t"] - bt) < 1e-6 and not pit
            c.create_text(xs["t"] + int(u * 9.5) - 8, yy, text=self.fmt(r["t"]), fill=PURPLE if isbest else (DIM if pit else FG), anchor="e", font=m.bold)
            if show_d:
                d = r["d"]
                if d is None:
                    txt, col = ("пит" if pit else "—"), DIM
                else:
                    txt, col = (f"{d:+.3f}" if abs(d) < 10 else f"{d:+.2f}"), (GREEN if d < 0 else RED if d > 0 else FG)
                c.create_text(xs["d"] + int(u * 9.5) - 8, yy, text=txt, fill=col, anchor="e", font=m.bold)
            if show_t:
                c.create_text(xs["tmp"] + int(u * 8.5) - 8, yy, text=f"{r['temp']:.1f} °C" if r["temp"] is not None else "—", fill=DIM if r["temp"] is None else FG, anchor="e", font=m.font)
        if show_best or show_record:
            yb = y0 + n * step + int(rh * 0.3)
            c.create_line(14, yb - int(rh * 0.15), W - 14, yb - int(rh * 0.15), fill=BORDER)
            yy = yb + int(rh * 0.8)
        if show_best:
            c.create_text(14, yy, text="ЛУЧШИЙ", fill=PURPLE, anchor="w", font=m.small)
            c.create_text(W - 14, yy, text=self.fmt(bt) if bt else "—", fill=PURPLE, anchor="e", font=m.bold)
        if show_record:
            yy += int(rh * 1.05) if show_best else 0
            c.create_text(14, yy, text="РЕКОРД", fill=ACCENT, anchor="w", font=m.small)
            c.create_text(W - 14, yy, text=self.fmt(record), fill=ACCENT if record else DIM, anchor="e", font=m.bold)


class AlertsWindow(SimpleWindow):
    POS, ON = ("alerts_x", "alerts_y"), "alerts"
    OWN_ALPHA = True
    WIDTH, HEIGHT, HZ = 36.0, 2.3, 6
    COLORS = {3: ("#c62828", "#ffffff"), 2: ("#f2b705", "#111111"), 1: ("#1e5aa8", "#ffffff")}
    KIND_COLORS = {"red": ("#c62828", "#ffffff"), "yellow": ("#f2b705", "#111111"), "blue": ("#1e5aa8", "#ffffff"),
                   "white": ("#f4f4f4", "#111111")}

    def build(self):
        super().build()
        self._a = None

    def tick(self, frame, ver):
        m = self.main
        items = alert_engine.active() if frame else []
        if not m.locked:
            items = [(3, "ПРИМЕР: ШТРАФ", "red"), (2, "ЖЁЛТЫЙ ФЛАГ", "yellow"), (2, "СИНИЙ ФЛАГ", "blue"), (1, "ПОСЛЕДНИЙ КРУГ", "white")]
        show = bool(items) and not m._m.hid(self.ON)
        want = m.cfg.get("op_alerts", 1.0) if show else 0.0
        if want != self._a:
            self._a = want
            self.top.attributes("-alpha", want)
        if not show:
            return
        sig = (tuple(items), int(time.time() * 2), self.main.cfg["font"])
        if sig != self._sig:
            self._sig = sig
            lv, text, kind = items[0]
            bg, fg = self.KIND_COLORS.get(kind) or self.COLORS.get(lv, self.COLORS[1])
            if lv >= 3 and int(time.time() * 2) % 2:
                bg = "#8e1b1b" if kind != "white" else bg
            c, W, H = self.canvas, self.width, self.height
            c.delete("all")
            if self.R:
                draw_rrect(c, 0, 0, W - 1, H - 1, self.R, fill=bg, outline=BORDER)
            else:
                c.create_rectangle(0, 0, W - 1, H - 1, fill=bg, outline=BORDER)
            c.create_text(W // 2, H // 2, text=text, fill=fg, font=self.f_mid)
            if len(items) > 1:
                c.create_text(W - 12, 6, text=f"+{len(items) - 1}", fill=fg, anchor="ne", font=m.small)


def _temp_color(t):
    return "#4da3ff" if t < 65 else "#2ee26d" if t < 105 else "#ffc107" if t < 118 else "#ff3b30"


class TyresWindow(SimpleWindow):
    NATIVE_PANEL = 2
    POS, ON = ("tyres_x", "tyres_y"), "tyres"
    WIDTH, HEIGHT, HZ = 38.0, 12.0, 4
    VIEW_KEY = "tyres_view"
    VIEWS = (("table", "подробная"), ("compact", "компактная (шины рисунком)"),
             ("wear", "износ: остаток и за круг"), ("zones", "три зоны: температура и остаток"))

    def view(self):
        v = self.main.cfg.get("tyres_view", "table")
        return v if v in ("compact", "wear", "zones") else "table"

    def dims(self, view):
        return {"compact": (19.5, 12.4), "wear": (40.0, 6.65), "zones": (34.0, 16.8)}.get(view, (38.0, 12.0))

    def draw_wear(self, c, wheels, width, height, rh, per_lap):
        if not self.main.locked and per_lap is None:
            per_lap = DEMO_WEAR
        top = rh * 1.65
        draw_tyre_wear(c, 14, top, width - 28, height - top - rh * .9, wheels, per_lap,
                       self.main.small, self.f_mid, FG, DIM, TRACK)
        c.create_text(width - 14, height - rh * .45, text="остаток % и износ за круг", fill=DIM,
                      anchor="e", font=self.main.small)

    def draw_compact(self, c, wh, W, H, rh, ir=False):
        """Машина сверху: четыре шины, внутри каждой температура, давление, остаток и тормоз."""
        m, cw = self.main, self.cw
        tw, th = int(cw * 7.2), int(rh * 4.9)
        gap = W - 2 * 12 - 2 * tw
        top = int(rh * 1.5)
        # кузов между шинами
        bx0, bx1 = 12 + tw + int(gap * 0.22), 12 + tw + int(gap * 0.78)
        by0, by1 = top + int(th * 0.15), top + 2 * th + int(rh * 0.5) + int(th * 0.85)
        c.create_rectangle(bx0, by0, bx1, by1, fill="#161d27", outline=BORDER, width=2)
        c.create_line((bx0 + bx1) // 2, by0, (bx0 + bx1) // 2, by1, fill=BORDER)
        for i, w in enumerate(wh):
            left = (i % 2 == 0)
            x0 = 12 if left else W - 12 - tw
            y0 = top + (i // 2) * (th + int(rh * 0.5))
            col = DIM if ir else _temp_color(w["temp"])
            c.create_rectangle(x0, y0, x0 + tw, y0 + th, fill="#0e131a", outline=col, width=3)
            # остаток протектора — вертикальная полоса по внешнему краю
            label = tread_label(w)
            pct = max(0.0, min(1.0, w["wear"])) if label!="—" else 0.
            wc = "#2ee26d" if pct > 0.5 else "#ffc107" if pct > 0.25 else "#ff3b30"
            bw = max(4, int(cw * 0.5))
            ox = x0 + 5 if left else x0 + tw - 5 - bw
            c.create_rectangle(ox, y0 + 5, ox + bw, y0 + th - 5, fill=TRACK, outline="")
            c.create_rectangle(ox, y0 + th - 5 - (th - 10) * pct, ox + bw, y0 + th - 5, fill=wc, outline="")
            tx = x0 + tw // 2 + (bw // 2 + 2 if left else -(bw // 2 + 2))
            if ir:
                c.create_text(tx, y0+th//2, text=label, fill=wc if label!="—" else DIM, font=m.bold)
                continue
            c.create_text(tx, y0 + int(th * 0.24), text=(f"{w['temp']:.0f}°" if w['temp'] else "—"), fill=col, font=self.f_mid)
            if w["press"]:
                c.create_text(tx, y0 + int(th * 0.50), text=f"{w['press'] / 100.0:.2f}", fill=FG, font=m.small)
            c.create_text(tx, y0 + int(th * 0.70), text=label, fill=wc if label!="—" else DIM, font=m.small)
            if w["brake"] > 0:
                bcol = brake_color(w["brake"])
                c.create_text(tx, y0 + int(th * 0.88), text=f"т{w['brake']:.0f}", fill=bcol, font=m.small)

    def draw(self, frame):
        m, rh, W = self.main, self.rh, self.width
        me = self.me(frame)
        wh = me.get("wheels") if me else None
        ir = bool(wh and frame.get("game")=="iracing")
        rates = None
        if ir:
            wh,rates = m._m.ir_tread.panel_data(frame,me)
        elif self._view=="wear":
            rates = wear_tracker.per_lap()
        comp = f"{compound_letter(me['front'])}/{compound_letter(me['rear'])}" if me and me.get("front") else ""
        baseline = ir and any(w.get("wear_start_km") is not None for w in wh)
        if ir and self._view in ("table","zones"):
            c,_ = _card(self,"ОСТАТОК ШИН","исходно" if baseline else "" if rates else "замер")
            return draw_ir_tread(c,10,int(rh*1.5),W-20,self.height-int(rh*1.5),wh,m.small,self.f_mid,DIM,TRACK,compact=self._view=="zones")
        if baseline:
            comp = "исходно"
        elif ir and not rates and any(w.get("wear_known",True) for w in wh):
            comp = ("замер · " + comp) if comp else "замер"
        c, cy = _card(self, {"compact": "ШИНЫ", "wear": "ИЗНОС ШИН", "zones": "ТЕМПЕРАТУРА И ОСТАТОК"}.get(self._view, "ШИНЫ И ТОРМОЗА"), comp)
        if not wh:
            c.create_text(W // 2, self.height // 2, text="жду данные шин", fill=DIM, font=m.small)
            return
        if self._view == "compact":
            return self.draw_compact(c, wh, W, self.height, rh, ir)
        if self._view == "wear":
            return self.draw_wear(c, wh, W, self.height, rh, rates)
        if self._view == "zones":
            top = int(rh * 1.65)
            return draw_tyre_zones(c, 14, top, W - 28, self.height - top - 4, wh, m.small, FG,
                                   ("ПЛ", "ПП", "ЗЛ", "ЗП"))
        names = ("ПЕРЕДНЯЯ ЛЕВАЯ", "ПЕРЕДНЯЯ ПРАВАЯ", "ЗАДНЯЯ ЛЕВАЯ", "ЗАДНЯЯ ПРАВАЯ")
        cw2 = (W - 28) // 2
        for i, w in enumerate(wh):
            x0 = 14 + (i % 2) * cw2
            y0 = int(rh * 1.75) + (i // 2) * int(rh * 4.9)
            c.create_text(x0, y0, text=names[i], fill=DIM, anchor="w", font=m.small)
            c.create_text(x0, y0 + int(rh * 1.0), text=(f"{w['temp']:.0f}°" if w['temp'] else "—"), fill=_temp_color(w["temp"]), anchor="w", font=self.f_mid)
            if w["press"]:
                c.create_text(x0 + cw2 - 16, y0 + int(rh * 1.0), text=f"{w['press'] / 100.0:.2f} бар", fill=FG, anchor="e", font=m.small)
            label = tread_label(w)
            pct = max(0.0, min(1.0, w["wear"])) if label!="—" else 0.
            wc = "#2ee26d" if pct > 0.5 else "#ffc107" if pct > 0.25 else "#ff3b30"
            by = y0 + int(rh * 1.65)
            c.create_rectangle(x0, by, x0 + cw2 - 16, by + int(rh * 0.3), fill=TRACK, outline="")
            c.create_rectangle(x0, by, x0 + (cw2 - 16) * pct, by + int(rh * 0.3), fill=wc, outline="")
            c.create_text(x0, y0 + int(rh * 2.25), text=f"остаток {label}", fill=DIM, anchor="w", font=m.small)
            if w["brake"] > 0:
                bcol = brake_color(w["brake"])
                c.create_text(x0, y0 + int(rh * 2.95), text=f"тормоз {w['brake']:.0f}°", fill=bcol, anchor="w", font=m.small)
        c.create_line(14, int(rh * 6.15), W - 14, int(rh * 6.15), fill=BORDER)


def _water_color(t):
    return "#4da3ff" if t < 70 else "#2ee26d" if t < 100 else "#ffc107" if t < 110 else "#ff3b30"


def _oil_color(t):
    return "#4da3ff" if t < 80 else "#2ee26d" if t < 120 else "#ffc107" if t < 135 else "#ff3b30"


class AeroTracker:
    """Estimate axle downforce against undamaged telemetry from the current car."""

    def __init__(self):
        self.key = None
        self.reset()

    def reset(self):
        self.clean = {}
        self.load_samples = {}
        self.load_local = {}
        self.load_models = {}
        self.load_kind = None
        self.static = None
        self.samples = collections.deque(maxlen=180)
        self.result = None
        self.last_estimate_at = -1.0
        self.last = -1.0
        self.status = "Калибровка"
        self.damage = None
        self.damage_state = None
        self.source = None
        self.in_garage = False
        self.ready = False
        self.reason = "waiting"
        self._fit_second = None

    @staticmethod
    def fuel_adjust(loads, fuel):
        # Fuel weighs about .75 kg/L. Equal axle split is an approximation.
        weight = fuel * .75 * 9.81 / 2
        return tuple(v - weight for v in loads)

    def direct_reference(self, speed, flap):
        band = round(speed / 8)
        # A nearby speed band on a different straight is usable after v²
        # normalisation. Prefer the actual speed band whenever it is known.
        for candidate in (band, band - 1, band + 1):
            ref = self.clean.get((flap, candidate))
            if ref and len(ref) >= 4:
                return tuple(sorted(row[j] for row in ref)[len(ref) // 2] for j in range(2))
        return None

    def fit_load_model(self, flap):
        """F = static load + aero coefficient * v² + acceleration weight transfer."""
        groups = [q for (f, _, _), q in self.load_samples.items() if f == flap]
        if not groups:
            return None
        # Give each speed/acceleration band equal weight; a long straight must
        # not dominate the estimate of the low-speed intercept.
        rows = [tuple(sum(r[j] for r in q) / len(q) for j in range(4)) for q in groups if len(q) >= 3]
        if not rows:
            return None
        if self.static is not None:
            # A stationary reading gives a direct intercept. Fit the remaining
            # two coefficients without requiring several different speeds.
            if sum(len(q) for q in groups) < 4:
                return None
            static = self.static
            if max(r[0] for r in rows) < .20:
                return None
            dx = [r[0] for r in rows]
            dz = [r[1] for r in rows]
            y = [[r[2 + j] - static[j] for r in rows] for j in range(2)]
        else:
            if len(rows) < 5 or sum(len(q) for q in groups) < 18 or max(r[0] for r in rows) - min(r[0] for r in rows) < .35:
                return None
            mx = sum(r[0] for r in rows) / len(rows)
            mz = sum(r[1] for r in rows) / len(rows)
            dx = [r[0] - mx for r in rows]
            dz = [r[1] - mz for r in rows]
            means = [sum(r[2 + j] for r in rows) / len(rows) for j in range(2)]
            y = [[r[2 + j] - means[j] for r in rows] for j in range(2)]
        xx = sum(x*x for x in dx)
        zz = sum(z*z for z in dz)
        xz = sum(x*z for x, z in zip(dx, dz))
        if xx < .01:
            return None
        det = xx * zz - xz*xz
        model = []
        for j in range(2):
            xy = sum(x*v for x, v in zip(dx, y[j]))
            zy = sum(z*v for z, v in zip(dz, y[j]))
            if det > xx * zz * .05 and zz > .05:
                aero = (xy * zz - zy * xz) / det
                transfer = (zy * xx - xy * xz) / det
            else:
                # With little acceleration variation only use the aero slope.
                if max(abs(r[1]) for r in rows) > .75:
                    return None
                aero, transfer = xy / xx, 0.0
            intercept = static[j] if self.static is not None else means[j] - aero * mx - transfer * mz
            if not (500 < intercept < 20000 and 100 < aero < 30000 and abs(transfer) < 3000):
                return None
            error = math.sqrt(sum((r[2 + j] - intercept - aero*r[0] - transfer*r[1])**2 for r in rows) / len(rows))
            if error > max(350.0, aero * .35):
                return None
            model.append((intercept, aero, transfer))
        return tuple(model)

    @staticmethod
    def median(values):
        values = sorted(values)
        n = len(values)
        return (values[(n - 1) // 2] + values[n // 2]) / 2

    def local_load_correction(self, flap, distance, speed, az, model):
        """Compensate road profile using clean samples on the same stretch."""
        pos, sp, acc = int(distance / 80), round(speed / 8), round(az / 2)
        candidates = []
        for p in (pos, pos - 1, pos + 1):
            for v in (sp, sp - 1, sp + 1):
                for z in (acc, acc - 1, acc + 1):
                    q = self.load_local.get((flap, p, v, z))
                    if q and len(q) >= 3:
                        # Prefer an exact track segment, then the speed and acceleration.
                        score = abs(p-pos)*4 + abs(v-sp)*2 + abs(z-acc)
                        candidates.append((score, q))
        if not candidates:
            return (0., 0.)
        _, rows = min(candidates, key=lambda x: x[0])
        return tuple(self.median(row[2+i] - (static + aero*row[0] + transfer*row[1]) for row in rows)
                     for i, (static, aero, transfer) in enumerate(model))

    def add_estimate(self, current, expected, reference, source):
        if self.source == 0 and source == 1:
            return
        if self.source != source:
            self.samples.clear()
            self.result = None
            self.last_estimate_at = -1.0
            self.source = source
        if min(reference) <= (450 if source == 1 else 100):
            return
        if self.samples and self.last - self.samples[-1][0] < .16:
            return
        lost = tuple(100 * (expected[i] - current[i]) / reference[i] for i in range(2))
        # Preserve signed residuals until aggregation. Clipping every noisy
        # observation to zero biases the estimate upward.
        weight = reference[0] / sum(reference)
        self.samples.append((self.last, lost[0], lost[1], weight))
        if source == 1:
            windows = {}
            for sample in self.samples:
                windows.setdefault(int(sample[0]), []).append(sample)
            if len(self.samples) < 12 or len(windows) < 3:
                return
            if self.result is not None and self.last - self.last_estimate_at < 1:
                return
            # Each independent second has the same influence, regardless of
            # how many accepted frames occurred there.
            rows = [tuple(self.median(row[j] for row in window) for j in (1, 2, 3)) for window in windows.values()]
        else:
            if len(self.samples) < 5:
                return
            rows = [row[1:] for row in self.samples]
        front, rear, balance = (self.median(row[j] for row in rows) for j in range(3))
        total = front * balance + rear * (1 - balance)
        estimate = tuple(max(0., min(100., value)) for value in (front, rear, total))
        if self.result is not None and source == 1:
            estimate = tuple(old + max(-3., min(3., .2 * (new - old))) for old, new in zip(self.result, estimate))
        self.result = estimate
        self.last_estimate_at = self.last

    def update(self, frame):
        me = next((c for c in frame.get("cars", ()) if c.get("player")), None)
        a = frame.get("aero")
        if frame.get("game") not in ("lmu", "rf2") or not me or not a:
            self.status = "Нет данных"
            self.result = None
            self.reason = "no telemetry"
            return
        key = (frame.get("game"), frame.get("track"), frame.get("session_start"), me.get("key"), me.get("vehicle"))
        t = frame.get("player_elapsed")
        if t is None:
            t = frame.get("elapsed")
        if t is None:
            return
        if key != self.key or t < self.last - 1:
            self.key = key
            self.reset()
        if t < self.last + .10:
            return
        self.last = t
        damaged = a["damage"]
        damage_state = a.get("damage_state", damaged)
        if damage_state != self.damage_state:
            self.samples.clear()
            self.result = None
            self.last_estimate_at = -1.0
            self.damage_state = damage_state
            self.source = None
        self.damage = damaged
        speed, fuel = me["speed"], me.get("fuel", 0)
        garage = bool(me.get("garage"))
        if garage and not self.in_garage and not damaged:
            self.clean.clear()
            self.load_samples.clear()
            self.load_local.clear()
            self.load_models.clear()
            self.static = None
            self.ready = False
            self.result = None
        self.in_garage = garage
        inp = frame.get("inputs") or {}
        ax, ay, az = a["accel"]
        loads = self.fuel_adjust(a["loads"], fuel) if a["loads"] else None
        if loads:
            kind = a.get("load_source", "tyre")
            if kind != self.load_kind:
                self.load_kind = kind
                self.load_samples.clear()
                self.load_local.clear()
                self.load_models.clear()
                self.static = None
                self.ready = any(len(ref) >= 4 for ref in self.clean.values())
                if self.source == 1:
                    self.samples.clear()
                    self.result = None
                    self.source = None
        force = a["force"]
        valid_force = all(0 <= v < 100000 for v in force) and max(force) > 100
        if a.get("wheel_damage"):
            # A detached or flat wheel alters its pushrod force independently
            # of aero. Do not contaminate the clean model or display a false loss.
            loads = None
            if not valid_force:
                self.result = None
                self.samples.clear()
                self.status = "Колёса поврежд."
                self.reason = "wheel damage"
                return
        if not damaged:
            # A clean car is the zero-loss reference. Keep collecting until
            # there are sufficient data to estimate subsequent damage.
            if valid_force or loads:
                self.result = (0, 0, 0)
            self.status = "Исправна" if self.ready else "Калибровка"
            if not valid_force and not loads:
                self.status = "Нет данных"
                self.result = None
            if speed < 2 and loads and abs(ay) < .7 and abs(az) < .7:
                self.static = loads if self.static is None else tuple(.9 * old + .1 * new for old, new in zip(self.static, loads))
        else:
            self.status = "Повреждение" if self.ready else "Нет эталона"
        if garage or me.get("in_pits") or me.get("off_track") or not inp or abs(inp.get("steer", 1)) > .2:
            self.reason = "not on a straight"
            return
        if inp.get("brk", 1) > .12 or abs(ax) > 3 or abs(ay) > 2.5 or abs(az) > 7:
            self.reason = "unstable load"
            return
        length = frame.get("track_len", 0)
        if length > 100:
            for car in frame["cars"]:
                if car is me or car.get("in_pits") or car.get("garage"):
                    continue
                if 0 < (car.get("lap_dist", 0) - me["lap_dist"]) % length < 45:
                    self.reason = "draft"
                    return
        flap = a["flap"]
        v2 = speed*speed
        if not damaged:
            if speed >= 25 and valid_force and min(force) > 100:
                q = self.clean.setdefault((flap, round(speed / 8)), collections.deque(maxlen=32))
                q.append(tuple(v / v2 for v in force))
                if len(q) >= 4:
                    self.ready = True
            if loads and speed >= 5:
                q = self.load_samples.setdefault((flap, round(speed / 8), round(az / 2)), collections.deque(maxlen=24))
                sample = (v2 / 2500, az, *loads)
                q.append(sample)
                local_key = (flap, int(me.get("lap_dist", 0) / 80), round(speed / 8), round(az / 2))
                local = self.load_local.setdefault(local_key, collections.deque(maxlen=16))
                local.append(sample)
                # Fit at most once per second while the car is clean.
                if int(t) != getattr(self, "_fit_second", None):
                    self._fit_second = int(t)
                    model = self.fit_load_model(flap)
                    if model:
                        self.load_models[flap] = model
                        self.ready = True
            if self.ready:
                self.status = "Исправна"
            self.reason = "clean reference"
            return
        if speed < 25:
            self.reason = "low speed"
            return
        ref = self.direct_reference(speed, flap)
        if ref and valid_force:
            expected = tuple(v * v2 for v in ref)
            self.add_estimate(force, expected, expected, 0)
            self.reason = "downforce channels"
            return
        if a.get("wheel_damage"):
            self.result = None
            self.samples.clear()
            self.status = "Колёса поврежд."
            self.reason = "wheel damage"
            return
        model = self.load_models.get(flap)
        if model is None:
            model = self.fit_load_model(flap)
            if model:
                self.load_models[flap] = model
        if model and loads:
            if speed < 35 or abs(ax) > 2.0 or abs(ay) > 1.5 or abs(az) > 4.0 or inp.get("brk", 1) > .05:
                self.reason = "waiting for steady straight"
                return
            # Do not extrapolate the suspension model far beyond observed speeds.
            band = round(speed / 8)
            if not any(f == flap and abs(v - band) <= 2 and len(q) >= 3
                       for (f, v, _), q in self.load_samples.items()):
                self.reason = "speed outside reference"
                return
            reference = tuple(aero * v2 / 2500 for _, aero, _ in model)
            correction = self.local_load_correction(flap, me.get("lap_dist", 0), speed, az, model)
            expected = tuple(static + reference[i] + transfer * az + correction[i]
                             for i, (static, _, transfer) in enumerate(model))
            self.add_estimate(loads, expected, reference, 1)
            self.ready = True
            self.reason = self.load_kind + " loads"
        else:
            self.reason = "missing clean reference"
            self.status = "Нет эталона"


    def log_diagnostics(self, frame):
        now = time.monotonic()
        if now < getattr(self, "_next_log", 0):
            return
        self._next_log = now + 15
        a = frame.get("aero") or {}
        me = next((c for c in frame.get("cars", ()) if c.get("player")), {})
        line = (f"{time.strftime('%H:%M:%S')} {self.status} | {self.reason} | "
                f"speed={me.get('speed', 0)*3.6:.0f}km/h damage={a.get('damage_state')} wheel_damage={a.get('wheel_damage')} "
                f"force={a.get('force')} loads={a.get('loads')} source={a.get('load_source')} accel={a.get('accel')} "
                f"direct={sum(map(len, self.clean.values()))} load={sum(map(len, self.load_samples.values()))} "
                f"static={self.static is not None} model={bool(self.load_models)} samples={len(self.samples)} result={self.result}\n")
        try:
            folder = os.path.join(HERE, "logs")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "aero-" + frame["game"] + ".log")
            mode = "w" if os.path.isfile(path) and os.path.getsize(path) > 256000 else "a"
            with open(path, mode, encoding="utf-8") as file:
                file.write(line)
        except OSError:
            pass


aero_tracker = AeroTracker()


class AeroWindow(SimpleWindow):
    POS, ON = ("aero_x", "aero_y"), "aero"
    WIDTH, HEIGHT, HZ = 27.0, 6.5, 5

    def draw(self, frame):
        demo = not self.main.locked or bool(frame and frame.get("aero_demo"))
        values = (3, 11, 7) if demo else aero_tracker.result
        status = aero_tracker.status
        if demo or (values is not None and aero_tracker.damage):
            status = "Оценка"
            if not demo and aero_tracker.source == 1 and aero_tracker.load_kind == "suspension":
                status = "Оценка подв."
        c, _ = _card(self, "ПРИЖИМ", status)
        W, rh = self.width, self.rh
        for i, label in enumerate(("Передняя", "Задняя", "Общая")):
            y = int(rh * (2.05 + i * 1.65))
            val = values[i] if values else None
            col = DIM if val is None else "#2ee26d" if val < 3 else "#ffc107" if val < 15 else "#ff3b30"
            c.create_text(14, y, text=label, fill=DIM, anchor="w", font=self.main.small)
            c.create_text(W - 14, y, text="—" if val is None else ("0%" if val < .5 else f"≈ −{val:.0f}%"), fill=col, anchor="e", font=self.f_mid)
            bx = int(W * .47)
            ex = int(W * .65)
            c.create_rectangle(bx, y-3, ex, y+3, fill=TRACK, outline="")
            if val is not None:
                c.create_rectangle(bx, y-3, bx + (ex-bx)*val/100, y+3, fill=col, outline="")


class EngineWindow(SimpleWindow):
    """Температура воды и масла, расход топлива и остаток резины. Виды: обычный, компактный, циферблаты."""
    POS, ON = ("engine_x", "engine_y"), "engine"
    WIDTH, HEIGHT, HZ = 30.0, 12.4, 5
    VIEW_KEY = "engine_view"

    def view(self):
        v = self.main.cfg.get("engine_view", "table")
        return v if v in ("compact", "gauges") else "table"

    def dims(self, view):
        return {"compact": (68.0, 2.3), "gauges": (27.0, 11.4)}.get(view, (30.0, 12.4))

    def data(self, frame):
        m = self.main
        inp = frame.get("inputs") if frame else None
        me = self.me(frame)
        d = fuel_calc.compute(frame, float(m.cfg.get("fuel_reserve", 0.0)), m.cfg.get("fuel_avg", 5)) if frame else None
        wh = me.get("wheels") if me else None
        out = {"water": inp.get("water") if inp else None, "oil": inp.get("oil") if inp else None, "fuel": d,
               "wear": [x["wear"] for x in wh] if wh else (list(me["tyre_wear"]) if me and me.get("tyre_wear") else None)}
        if not m.locked:                                           # пример в режиме перемещения
            out["water"], out["oil"] = out["water"] or 91.0, out["oil"] or 108.0
            out["fuel"] = out["fuel"] or {"fuel": 31.4, "cap": 60.0, "last": 3.72, "avg": 3.69, "laps_fuel": 8.5}
            out["wear"] = out["wear"] or [0.91, 0.88, 0.84, 0.86]
        return out

    @staticmethod
    def _wear_col(p):
        return "#2ee26d" if p > 0.5 else "#ffc107" if p > 0.25 else "#ff3b30"

    def temp_bar(self, c, x0, x1, cy, val, lo, hi, col):
        bh = max(6, int(self.rh * 0.42))
        c.create_rectangle(x0, cy - bh // 2, x1, cy + bh // 2, fill=TRACK, outline="")
        if val is not None:
            f = max(0.0, min(1.0, (val - lo) / (hi - lo)))
            c.create_rectangle(x0, cy - bh // 2, x0 + (x1 - x0) * f, cy + bh // 2, fill=col, outline="")

    def draw_table(self, c, W, d):
        m, rh = self.main, self.rh
        y = int(rh * 1.8)
        for name, val, lo, hi, colf in (("ВОДА", d["water"], 40, 130, _water_color), ("МАСЛО", d["oil"], 40, 150, _oil_color)):
            c.create_text(14, y, text=name, fill=DIM, anchor="w", font=m.small)
            col = colf(val) if val is not None else DIM
            c.create_text(W - 14, y, text=f"{val:.0f}°" if val is not None else "—", fill=col, anchor="e", font=self.f_mid)
            self.temp_bar(c, 14 + int(self.cw * 6.5), W - 14 - int(self.cw * 4.6), y, val, lo, hi, col)
            y += int(rh * 1.25)
        c.create_line(14, y - int(rh * 0.5), W - 14, y - int(rh * 0.5), fill=BORDER)
        f = d["fuel"]
        c.create_text(14, y + int(rh * 0.2), text="ТОПЛИВО", fill=DIM, anchor="w", font=m.small)
        if f:
            c.create_text(W - 14, y + int(rh * 0.2), text=f"{f['fuel']:.1f} л", fill=FG, anchor="e", font=m.bold)
            per = f"{f['avg']:.2f}" if f.get("avg") else (f"{f['last']:.2f}" if f.get("last") else "—")
            laps = f"  •  хватит на {f['laps_fuel']:.1f} кр." if f.get("laps_fuel") else ""
            c.create_text(14, y + int(rh * 1.1), text=f"расход {per} л/кр{laps}", fill=FG, anchor="w", font=m.small)
        else:
            c.create_text(W - 14, y + int(rh * 0.2), text="—", fill=DIM, anchor="e", font=m.bold)
        y += int(rh * 2.0)
        c.create_line(14, y - int(rh * 0.45), W - 14, y - int(rh * 0.45), fill=BORDER)
        c.create_text(14, y + int(rh * 0.05), text="ОСТАТОК РЕЗИНЫ", fill=DIM, anchor="w", font=m.small)
        self.tyres_grid(c, W, y + int(rh * 1.1), d["wear"])

    def tyres_grid(self, c, W, y, w):
        """Остаток резины 2x2 как в панели «Износ шин»: число и полоса у каждого колеса."""
        m, rh, cw = self.main, self.rh, self.cw
        cell = (W - 28 - int(cw * 2)) // 2
        for i in range(4):
            x0 = 14 + (i % 2) * (cell + int(cw * 2))
            cy = y + (i // 2) * int(rh * 1.7)
            p = max(0.0, min(1.0, w[i])) if w else None
            col = self._wear_col(p) if p is not None else DIM
            c.create_text(x0, cy, text=f"{p * 100:.1f}" if p is not None else "—", fill=col, anchor="w", font=self.f_mid)
            bx0, bx1 = x0 + int(cw * 4.6), x0 + cell
            bh = max(6, int(rh * 0.55))
            c.create_rectangle(bx0, cy - bh // 2, bx1, cy + bh // 2, fill=TRACK, outline="")
            if p is not None:
                c.create_rectangle(bx0, cy - bh // 2, bx0 + (bx1 - bx0) * p, cy + bh // 2, fill=col, outline="")

    def draw_compact(self, c, W, H, d):
        """Одна строка: вода, масло, топливо и резина."""
        m, cy = self.main, H // 2
        x = 14
        for tag, val, colf in (("В", d["water"], _water_color), ("М", d["oil"], _oil_color)):
            c.create_text(x, cy, text=tag, fill=DIM, anchor="w", font=m.small)
            c.create_text(x + int(self.cw * 1.5), cy, text=f"{val:.0f}°" if val is not None else "—",
                          fill=colf(val) if val is not None else DIM, anchor="w", font=self.f_mid)
            x += int(self.cw * 7.2)
        c.create_line(x - 6, 6, x - 6, H - 6, fill=BORDER)
        f = d["fuel"]
        txt = "—"
        if f:
            per = f.get("avg") or f.get("last")
            txt = f"{f['fuel']:.1f} л" + (f"  {per:.2f}/кр" if per else "") + (f"  ~{f['laps_fuel']:.0f} кр" if f.get("laps_fuel") else "")
        c.create_text(x, cy, text="⛽", fill=DIM, anchor="w", font=m.small)
        c.create_text(x + int(self.cw * 2.2), cy, text=txt, fill=FG, anchor="w", font=m.font)
        x += int(self.cw * 20.0)
        c.create_line(x - 6, 6, x - 6, H - 6, fill=BORDER)
        w = d["wear"]
        c.create_text(x, cy, text="ШИНЫ", fill=DIM, anchor="w", font=m.small)
        x += int(self.cw * 5.0)
        for i in range(4):
            p = max(0.0, min(1.0, w[i])) if w else None
            c.create_text(x, cy, text=f"{p * 100:.0f}" if p is not None else "—", fill=self._wear_col(p) if p is not None else DIM,
                          anchor="w", font=m.font)
            x += int(self.cw * 3.6)

    def dial(self, c, cx, cy, r, val, lo, hi, col, title, unit="°"):
        a0, span = 225.0, 270.0                                   # дуга 270°, начало слева снизу
        c.create_arc(cx - r, cy - r, cx + r, cy + r, start=a0 - span, extent=span, style="arc", outline=TRACK, width=max(5, int(r * 0.18)))
        if val is not None:
            f = max(0.0, min(1.0, (val - lo) / (hi - lo)))
            if f > 0.005:
                c.create_arc(cx - r, cy - r, cx + r, cy + r, start=a0, extent=-span * f, style="arc", outline=col, width=max(5, int(r * 0.18)))
        c.create_text(cx, cy - int(r * 0.08), text=f"{val:.0f}{unit}" if val is not None else "—", fill=col if val is not None else DIM, font=self.f_mid)
        c.create_text(cx, cy + int(r * 0.52), text=title, fill=DIM, font=self.main.small)

    def draw_gauges(self, c, W, H, d):
        m, rh = self.main, self.rh
        r = int(min(rh * 1.9, W / 4 - 10))
        cy = int(rh * 3.55)
        self.dial(c, W // 4 + 2, cy, r, d["water"], 40, 130, _water_color(d["water"]) if d["water"] is not None else DIM, "ВОДА")
        self.dial(c, W * 3 // 4 - 2, cy, r, d["oil"], 40, 150, _oil_color(d["oil"]) if d["oil"] is not None else DIM, "МАСЛО")
        y = int(rh * 6.6)
        c.create_line(14, y - int(rh * 0.4), W - 14, y - int(rh * 0.4), fill=BORDER)
        f = d["fuel"]
        if f:
            per = f.get("avg") or f.get("last")
            c.create_text(14, y, text=f"{f['fuel']:.1f} л", fill=FG, anchor="w", font=m.bold)
            c.create_text(W - 14, y, text=(f"{per:.2f} л/кр" if per else "—") + (f"  ~{f['laps_fuel']:.0f} кр" if f.get("laps_fuel") else ""),
                          fill=DIM, anchor="e", font=m.small)
        else:
            c.create_text(14, y, text="топливо —", fill=DIM, anchor="w", font=m.small)
        self.tyres_grid(c, W, y + int(rh * 1.7), d["wear"])

    def draw(self, frame):
        W, H = self.width, self.height
        title = {"compact": "", "gauges": "ДВИГАТЕЛЬ"}.get(self._view, "ДВИГАТЕЛЬ И РАСХОД")
        d = self.data(frame)
        if self._view == "compact":
            c = self.canvas
            c.delete("all")
            if self.R:
                draw_rrect(c, 0, 0, W - 1, H - 1, self.R, fill=HDR_BG, outline=BORDER)
            else:
                c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline=BORDER)
            return self.draw_compact(c, W, H, d)
        c, cy = _card(self, title)
        if self._view == "gauges":
            return self.draw_gauges(c, W, H, d)
        return self.draw_table(c, W, d)


class PitPlanWindow(SimpleWindow):
    NATIVE_PANEL = 6
    POS, ON = ("pitplan_x", "pitplan_y"), "pitplan"
    WIDTH, HEIGHT, HZ = 40.0, 14.6, 4

    def draw(self, frame):
        m, rh, W = self.main, self.rh, self.width
        c, cy = _card(self, "ПИТ-СТОП И СТИНТ")
        me = self.me(frame)
        if not me:
            c.create_text(W // 2, self.height // 2, text="жду данные игры", fill=DIM, font=m.small)
            return
        st = stint_tracker
        y = int(rh * 1.7)

        def row(label, value, col=FG, big=False):
            nonlocal y
            c.create_text(14, y, text=label, fill=DIM, anchor="w", font=m.small)
            c.create_text(W - 14, y, text=value, fill=col, anchor="e", font=m.bold if big else m.font)
            y += int(rh * 0.95)
        stint_t = (st.now - st.stint_t0) if st.stint_t0 is not None else 0.0
        row("Стинт", f"{_hm(stint_t)}  •  {max(0, me['laps'] - (st.stint_lap0 or 0))} кр.")
        if st.laps:
            last5 = st.laps[-5:]
            fmt = lambda t: f"{int(t // 60)}:{t % 60:06.3f}"
            row(f"Темп, последние {len(last5)} кр.", fmt(sum(last5) / len(last5)))
            row("Лучший круг стинта", fmt(min(st.laps)), GREEN if st.laps[-1] <= min(st.laps) + 1e-6 else FG)
        d = fuel_calc.compute(frame, float(m.cfg.get("fuel_reserve", 0.0)), m.cfg.get("fuel_avg", 5)) if frame else None
        lf = d["laps_fuel"] if d else None
        v = d.get("ve") if d else None
        lv = v["laps"] if v else None
        row("Топлива хватит на", f"{lf:.1f} кр." if lf is not None else "—")
        if v:
            row("Энергии хватит на", f"{lv:.1f} кр." if lv is not None else "—")
        cands = [(x, n) for x, n in ((lf, "топливу"), (lv, "энергии")) if x is not None]
        if cands:
            x, why = min(cands)
            nxt = int(x) - 1
            txt, col = ((f"через {nxt} кр. (по {why})", FG) if nxt >= 1 else ("в этот круг (по " + why + ")", "#ff5a4f"))
            row("Заезд в боксы", txt, col, big=True)
        else:
            row("Заезд в боксы", "—", DIM)
        if d and d.get("stops") is not None:
            row("Стопов до финиша (топливо)", str(d["stops"]))
        y += int(rh * 0.2)
        c.create_line(14, y - int(rh * 0.3), W - 14, y - int(rh * 0.3), fill=BORDER)
        if st.in_stop and (me["in_pits"] or me["garage"]):
            row("В боксах сейчас", _hm(st.now - (st.pit_in_t or st.now)) , "#ffc107", big=True)
            row("Стоянка", f"{st.stand:.1f} с", "#ffc107")
        elif st.last_stop:
            row("Последний стоп: пит-лейн", f"{st.last_stop[0]:.1f} с")
            row("Последний стоп: стоянка", f"{st.last_stop[1]:.1f} с")
        else:
            row("Пит-стопов пока не было", "")
        if st.drive:
            y += int(rh * 0.15)
            for name, t in sorted(st.drive.items(), key=lambda kv: -kv[1])[:3]:
                row("За рулём " + name.split()[-1][:12], _hm(t), ACCENT if name == me["driver"] else FG)


class GapsWindow(SimpleWindow):
    NATIVE_PANEL = 7
    POS, ON = ("gaps_x", "gaps_y"), "gaps"
    WIDTH, HEIGHT, HZ = 38.0, 7.4, 4

    def draw(self, frame):
        m, rh, W = self.main, self.rh, self.width
        nb = gap_tracker.neighbours(frame) if frame else None
        c, cy = _card(self, "СОПЕРНИКИ", f"P{nb['pos']}/{nb['n']}" if nb else "")
        if not nb:
            c.create_text(W // 2, self.height // 2, text="только в гонке", fill=DIM, font=m.small)
            return
        for idx, (which, car, txt, title) in enumerate((("a", nb["ahead"], nb["ga_txt"], "ВПЕРЕДИ"), ("b", nb["behind"], nb["gb_txt"], "ПОЗАДИ"))):
            y0 = int(rh * 1.5) + idx * int(rh * 3.05)
            c.create_text(14, y0, text=title, fill=DIM, anchor="w", font=m.small)
            if not car:
                c.create_text(14, y0 + int(rh * 1.0), text="—", fill=DIM, anchor="w", font=self.f_mid)
                continue
            c.create_text(14, y0 + int(rh * 1.0), text=f"#{car['number'] or '-'} {car['driver'].split()[-1][:12].upper()}", fill=FG, anchor="w", font=m.bold)
            c.create_text(W - 14, y0 + int(rh * 0.9), text=txt, fill=FG, anchor="e", font=self.f_mid)
            tr_, vals = gap_tracker.trend(which, nb)
            if tr_ is not None:
                good = (tr_ < 0) if which == "a" else (tr_ > 0)
                col = "#2ee26d" if good else "#ff5a4f"
                arrow = "▼" if tr_ < 0 else "▲"
                s = f"{arrow} {abs(tr_):.2f} с/кр."
                cur = nb["ga" if which == "a" else "gb"]
                if cur and ((which == "a" and tr_ < -0.02) or (which == "b" and tr_ < -0.02)):
                    n = cur / -tr_
                    if n < 60:
                        s += ("  догоните через ~" if which == "a" else "  догонит через ~") + f"{n:.0f} кр."
                c.create_text(14, y0 + int(rh * 1.85), text=s, fill=col, anchor="w", font=m.small)


class BestLapTracker:
    """Следит за лучшим кругом гонки: когда он обновляется, запоминает время, пилота и машину."""
    HOLD = 6.0

    def __init__(self):
        self.key = None
        self.best = None                     # текущий лучший круг гонки (в области «все» или «мой класс»)
        self.event = None                    # последнее обновление: время, пилот, номер, класс, прежний рекорд
        self.fresh = True

    def reset(self, key):
        self.key, self.best, self.event, self.fresh = key, None, None, True

    def update(self, frame, only_class=False):
        key = (frame.get("session_start"), frame.get("track"), frame.get("kind"))
        if key != self.key:
            self.reset(key)
        if frame.get("kind") != "RACE":
            return
        cars = frame.get("cars") or []
        me = next((c for c in cars if c.get("player")), None)
        if only_class and me:
            cars = [c for c in cars if c.get("cls") == me.get("cls")]
        cand = [c for c in cars if 5.0 < (c.get("best") or 0.0) < 3600.0]
        if not cand:
            self.fresh = False
            return
        top = min(cand, key=lambda c: c["best"])
        if self.fresh:                       # первый кадр уже с рекордом (зашли посреди гонки) — это не событие
            self.fresh = False
            self.best = top["best"]
            return
        if self.best is None:                # в гонке ещё не было ни одного круга — первый рекорд
            self.best = top["best"]
            self.event = self.make(top, None)
        elif top["best"] < self.best - 0.0005:
            self.event = self.make(top, self.best)
            self.best = top["best"]

    @staticmethod
    def make(car, prev):
        return {"time": float(car["best"]), "name": str(car.get("driver") or car.get("vehicle") or "—"),
                "num": str(car.get("number") or "").strip(), "cls": str(car.get("cls") or ""), "mine": bool(car.get("player")),
                "prev": prev, "lap": int(car.get("laps") or 0), "t0": time.monotonic()}

    def shown(self, hold=None):
        """(событие, непрозрачность 0..1) или (None, 0)."""
        ev = self.event
        if not ev:
            return None, 0.0
        hold = float(hold or self.HOLD)
        age = time.monotonic() - ev["t0"]
        fin, fout = 0.25, 0.9
        if age < 0 or age > hold + fout:
            return None, 0.0
        if age < fin:
            return ev, age / fin
        if age <= hold:
            return ev, 1.0
        return ev, max(0.0, 1.0 - (age - hold) / fout)


bestlap_tracker = BestLapTracker()


class BestLapWindow(RelativeWindow):
    """Лучший круг гонки: прозрачная надпись без подложки. Появляется на несколько секунд, когда рекорд обновили."""
    POS, ON = ("bestlap_x", "bestlap_y"), "bestlap"
    OWN_ALPHA = True
    PURPLE = "#c77dff"

    def build(self):
        m = self.main
        self.cw, self.rh, self.R = m.cw, m.rh, m.R if self.rounded else 0
        self.width, self.height = int(self.cw * 27), int(self.rh * 5.6)
        if not getattr(self, "_keyed", False):             # подложки нет в любом стиле окон: фон — «ключевой» цвет
            self._keyed = True
            self.top.configure(bg=KEY)
            self.canvas.config(bg=KEY)
            try:
                self.top.attributes("-transparentcolor", KEY)
            except tk.TclError:
                self.top.configure(bg=BG)
                self.canvas.config(bg=BG)
        base = max(8, int(m.cfg["font"]))
        self.f_time = tkfont.Font(family=m.family, size=int(base * 2.7), weight="bold")
        self.f_lbl = tkfont.Font(family=m.family, size=max(8, int(base * 0.95)), weight="bold")
        self.f_nm = tkfont.Font(family=m.family, size=int(base * 1.2), weight="bold")
        self.f_sm = tkfont.Font(family=m.family, size=max(8, int(base * 0.95)), weight="bold")
        self.f_mid = tkfont.Font(family=m.family, size=int(base * 1.5), weight="bold")
        w1 = 22 + self.f_time.measure("88:88.888") + 20 + self.f_mid.measure("-8.888") + 8          # время и дельта в одну строку
        w2 = 22 + self.f_nm.measure("#88  VLADIMIR ZINOVIEV") + 18 + self.f_sm.measure("HYPERCAR") + 8
        self.width = int(max(w1, min(w2, w1 * 1.25), self.cw * 20))
        self.canvas.config(width=self.width, height=self.height)
        self.top.attributes("-alpha", 0.0)
        self._sig = None
        self._a = 0.0

    def sample(self):
        return {"time": 98.421, "name": "A. FUOCO", "num": "50", "cls": "HYPERCAR", "mine": False, "prev": 98.733, "lap": 12, "t0": 0.0}

    def tick(self, frame, ver):
        m = self.main
        if frame and m.locked and ver != getattr(self, "_ver", None):
            self._ver = ver
            bestlap_tracker.update(frame, bool(m.cfg.get("bestlap_class")))
        ev, a = bestlap_tracker.shown(m.cfg.get("bestlap_hold", bestlap_tracker.HOLD)) if m.locked else (self.sample(), 1.0)
        if m.hid(self.ON):
            ev, a = None, 0.0
        a = round(a * 20) / 20.0
        key = (ev["time"], ev["name"], ev["mine"]) if ev else None
        sig = (key, a > 0, m.cfg["font"], m.locked, bool(m.cfg.get("bestlap_plate")))
        if sig != self._sig:
            self._sig = sig
            if ev:
                self.draw(ev)
        if a != self._a:
            self._a = a
            self.top.attributes("-alpha", a * self.opf())

    def shadow(self, c, x, y, text, fill, font, anchor="w"):
        for dx, dy in (() if self.main.cfg.get("bestlap_plate") else ((2, 2), (-1, 2), (2, -1), (-1, -1), (0, 2), (2, 0))):
            c.create_text(x + dx, y + dy, text=text, fill="#000000", anchor=anchor, font=font)
        c.create_text(x, y, text=text, fill=fill, anchor=anchor, font=font)

    def fit(self, text, font, room):
        """Обрезаем текст с многоточием, чтобы он не налезал на соседний."""
        if font.measure(text) <= room:
            return text
        while len(text) > 1 and font.measure(text + "…") > room:
            text = text[:-1]
        return text.rstrip() + "…"

    def draw(self, ev):
        c, W, H = self.canvas, self.width, self.height
        c.delete("all")
        cc = class_color(ev["cls"]) if ev["cls"] else DIM
        col = ME_EDGE if ev["mine"] else self.PURPLE
        x0, x1 = 22, W - 8
        if self.main.cfg.get("bestlap_plate"):             # вариант с плашкой: обычная карточка в стиле остальных панелей
            draw_rrect(c, 0, 0, W - 1, H - 1, self.R, fill=HDR_BG, outline=BORDER)
            c.create_rectangle(10, 10, 14, H - 10, fill=cc, outline="")
            x0 = 28
        else:
            c.create_rectangle(2, 6, 9, H - 6, fill="#000000", outline="")
            c.create_rectangle(3, 7, 8, H - 7, fill=cc, outline="")
        lbl = "ТВОЙ ЛУЧШИЙ КРУГ" if ev["mine"] else "ЛУЧШИЙ КРУГ ГОНКИ"
        self.shadow(c, x0, H * 0.13, lbl, DIM, self.f_lbl)
        if ev["lap"]:
            self.shadow(c, x1, H * 0.13, f"круг {ev['lap']}", DIM, self.f_lbl, "e")
        self.shadow(c, x0, H * 0.46, fmt_lap(ev["time"]), col, self.f_time)
        if ev["prev"]:
            self.shadow(c, x1, H * 0.50, f"{ev['time'] - ev['prev']:+.3f}", "#2ee26d", self.f_mid, "e")
        cls = ev["cls"]
        cw_ = self.f_sm.measure(cls) + 16 if cls else 0
        who = f"#{ev['num']}  {ev['name']}" if ev["num"] else ev["name"]
        self.shadow(c, x0, H * 0.85, self.fit(who, self.f_nm, x1 - x0 - cw_), FG, self.f_nm)
        if cls:
            self.shadow(c, x1, H * 0.86, cls, cc, self.f_sm, "e")


class Overlay:
    def __init__(self, cfg, logo_dir=None):
        self.cfg = cfg
        self.details_visible = False
        self.intel = intel.RaceIntel()
        from yassno_strategy import IrTread, TyreAdvisor
        self.ir_tread = IrTread(STATS_DIR)
        recorder.tread = self.ir_tread
        self.radio = radio.TeamRadio()
        from yassno_endurance import RaceSync
        self.endurance = RaceSync(os.path.join(HERE,"endurance"))
        self.radio.tyre_advisor = TyreAdvisor(STATS_DIR)
        self.radio.stats_dir = STATS_DIR
        self.radio.resolve_turn = coach_turn
        for k, v in (("delta", True), ("alerts", True), ("tyres", False), ("pitplan", False), ("gaps", False), ("engine", False),
                     ("sesstime", False), ("clock", False), ("speedo", False), ("live_engineer", False), ("radio_enabled", False), ("bobble", False), ("bobble_model", "pilot"), ("bobble_messages", True), ("laplog", False), ("micro", False), ("bestlap", False), ("aero", False), ("bestlap_hold", 6), ("bestlap_class", False), ("bestlap_plate", False), ("micro_n", 20), ("laplog_count", 5), ("laplog_best", True), ("laplog_delta", True),
                     ("laplog_temp", True), ("laplog_ref", "prev"), ("laplog_newest", True), ("speedo_view", "arc"), ("speedo_max", 340), ("st_session", True), ("st_timer", True), ("st_clock", True),
                     ("lmu_menu_hide", True), ("map_pit", True), ("map_turns", True), ("map_brake", True), ("st_poscol", True), ("st_battle", True), ("st_pitinfo", True), ("st_radio", True),
                     ("delta_show_session", True), ("delta_show_mine", True), ("delta_show_pred", True)):
            cfg.setdefault(k, v)
        self.logo_dir = logo_dir
        self._logos = {}
        self._ir_tried = set()
        self._start_pos = {}
        self._session_seen = None
        self._fuel, self._fuel_session, self._fuel_live = {}, None, set()
        self._out, self._out_session = {}, None
        self.root = r = tk.Tk()
        self.screen_sig = screen_signature(r)
        self.screen_b = screen_bounds(r)
        load_screen_layout(cfg, self.screen_sig, self.screen_b)
        r.title("LMU Standings")
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.attributes("-alpha", cfg.get("op_standings", cfg["alpha"]) if cfg.get("standings", True) else 0.0)
        r.configure(bg=KEY)
        r.geometry(f"+{cfg['x']}+{cfg['y']}")
        self.rounded = False
        try:                                  # цвет KEY станет прозрачным -> скруглённые углы
            r.attributes("-transparentcolor", KEY)
            self.rounded = True
        except Exception:
            r.configure(bg=BG)
        self.family = pick_family(r, cfg.get("family"))
        self.game = "lmu"
        self.canvas = BgCanvas(r, width=800, height=400, bg=KEY if self.rounded else BG, highlightthickness=0)
        self.canvas.pack()
        self._h = 0
        self.rel = self.ped = self.map = self.radar = self.weather = self.lights = self.limiter = self.fuel = None
        self.delta = self.alerts = self.tyres = self.pitplan = self.gaps = self.engine = self.sesstime = self.clock = self.speedo = self.live_engineer = self.radio_enabled = self.bobble = self.laplog = self.micro = self.bestlap = None
        self.subs = []                                   # дополнительные окна: релатив, ввод
        self.rebuild()
        cfg.setdefault("rel_x", cfg["x"] + self.width + 24)      # по умолчанию — справа от таблицы
        cfg.setdefault("rel_y", cfg["y"])
        self.locked = bool(cfg.get("locked", True))
        self.hidden = False
        self.user_hidden = False
        self._key_state = {"lock": False, "quit": False, "reset": False}

        self.menu = tk.Menu(r, tearoff=0)
        for label, what, delta in [("Строк больше", "rows", +2), ("Строк меньше", "rows", -2),
                                   ("Шрифт крупнее", "font", +1), ("Шрифт мельче", "font", -1),
                                   ("Менее прозрачное", "alpha", +0.1), ("Более прозрачное", "alpha", -0.1)]:
            self.menu.add_command(label=label, command=lambda w=what, d=delta: self.change(w, d))
        self.menu.add_separator()
        self.class_var = tk.BooleanVar(value=bool(cfg.get("class_only", False)))
        self.menu.add_checkbutton(label="Только мой класс", variable=self.class_var, command=self.toggle_class)
        self.rel_var = tk.BooleanVar(value=bool(cfg.get("relative", True)))
        self.menu.add_checkbutton(label="Релатив (3 впереди / 3 позади)", variable=self.rel_var, command=self.toggle_rel)
        self.map_var = tk.BooleanVar(value=bool(cfg.get("trackmap", True)))
        self.menu.add_checkbutton(label="Карта трассы", variable=self.map_var, command=self.toggle_map)
        smm = tk.Menu(self.menu, tearoff=0)
        self.smode_var = tk.StringVar(value=self.stand_mode())
        for v, lab in (("table", "таблица (как сейчас)"), ("compact", "компактная: топ-3 и соседи"), ("ticker", "бегущая строка")):
            smm.add_radiobutton(label=lab, variable=self.smode_var, value=v, command=self.set_smode)
        self.menu.add_cascade(label="Тайминг: вид", menu=smm)
        mm = tk.Menu(self.menu, tearoff=0)
        self.mmode_var = tk.StringVar(value=cfg.get("map_mode", "full"))
        for v, lab in (("full", "полная карта"), ("linear", "линейная (круг полосой)"), ("local", "местная (вокруг машины)")):
            mm.add_radiobutton(label=lab, variable=self.mmode_var, value=v, command=self.set_mmode)
        self.menu.add_cascade(label="Карта: вид", menu=mm)
        dm = tk.Menu(self.menu, tearoff=0)
        self.dview_var = tk.StringVar(value=cfg.get("delta_view", "full"))
        for v, lab in (("full", "полная панель"), ("bar", "только полоска"), ("sectors", "время круга и сектора")):
            dm.add_radiobutton(label=lab, variable=self.dview_var, value=v, command=self.set_dview)
        self.menu.add_cascade(label="Дельта: вид", menu=dm)
        tm = tk.Menu(self.menu, tearoff=0)
        self.tview_var = tk.StringVar(value=cfg.get("tyres_view", "table"))
        for v, lab in TyresWindow.VIEWS:
            tm.add_radiobutton(label=lab, variable=self.tview_var, value=v, command=self.set_tview)
        self.menu.add_cascade(label="Шины: вид", menu=tm)
        rm = tk.Menu(self.menu, tearoff=0)
        self.mrad_var = tk.IntVar(value=int(cfg.get("map_radius", 500)))
        for v in (200, 300, 500, 800, 1200):
            rm.add_radiobutton(label=f"радиус {v} м", variable=self.mrad_var, value=v, command=self.set_mrad)
        self.menu.add_cascade(label="Карта: радиус местной", menu=rm)
        self.headup_var = tk.BooleanVar(value=bool(cfg.get("map_headup", True)))
        self.menu.add_checkbutton(label="Карта: местная — «вперёд» вверх", variable=self.headup_var, command=self.set_headup)
        self.menu.add_command(label="Карта: повернуть на 90°", command=self.rotate_map)
        self.mirror_var = tk.BooleanVar(value=bool(cfg.get("map_mirror", False)))
        self.menu.add_checkbutton(label="Карта: отразить зеркально", variable=self.mirror_var, command=self.mirror_map)
        self.menu.add_command(label="Карта: крупнее", command=lambda: self.scale_map(+0.15))
        self.menu.add_command(label="Карта: мельче", command=lambda: self.scale_map(-0.15))
        self.menu.add_command(label="Карта: стереть и записать заново", command=mapper.clear)
        self.stand_var = tk.BooleanVar(value=bool(cfg.get("standings", True)))
        self.menu.add_checkbutton(label="Таблица (стендинг)", variable=self.stand_var, command=self.toggle_standings)
        self.weather_var = tk.BooleanVar(value=bool(cfg.get("weather", True)))
        self.menu.add_checkbutton(label="Погода", variable=self.weather_var, command=lambda: self._toggle_sub(self.weather, self.weather_var))
        self.fuel_var = tk.BooleanVar(value=bool(cfg.get("fuel", True)))
        self.menu.add_checkbutton(label="Топливный калькулятор", variable=self.fuel_var, command=lambda: self._toggle_sub(self.fuel, self.fuel_var))
        self.menu.add_command(label="Топливо: крупнее", command=lambda: self.scale_fuel(+0.1))
        self.menu.add_command(label="Топливо: мельче", command=lambda: self.scale_fuel(-0.1))
        resm = tk.Menu(self.menu, tearoff=0)
        self.res_var = tk.DoubleVar(value=float(cfg.get("fuel_reserve", 0.0)))
        for v in (0.0, 0.5, 1.0, 2.0):
            resm.add_radiobutton(label=f"запас {v:g} круга" if v else "без запаса", variable=self.res_var, value=v,
                                 command=self.set_reserve)
        self.menu.add_cascade(label="Топливо: запас", menu=resm)
        vem = tk.Menu(self.menu, tearoff=0)
        self.ve_res_var = tk.DoubleVar(value=float(cfg.get("ve_reserve", 0.0)))
        for v in (0.0, 0.5, 1.0, 2.0):
            vem.add_radiobutton(label=f"запас {v:g} круга" if v else "без запаса", variable=self.ve_res_var, value=v,
                                command=self.set_ve_reserve)
        if getattr(self, "game", "lmu") == "lmu":
            self.menu.add_cascade(label="Энергия (LMU): запас", menu=vem)
        self.new_vars = {}
        for key, label in (("delta", "Дельта к лучшему кругу"), ("alerts", "Предупреждения"),
                           ("tyres", "Шины и тормоза"), ("pitplan", "Пит-стоп и стинт"), ("gaps", "Соперники: гэпы и тренд"),
                           ("engine", "Двигатель и расход"), ("sesstime", "Таймер сессии"), ("clock", "Локальное время"), ("live_engineer", "Постоянная телеметрия"), ("radio_enabled", "Гоночный инженер"), ("bobble", "Болванчик на приборке"), ("speedo", "Спидометр"), ("laplog", "Журнал кругов"), ("micro", "Микро-сектора"), ("bestlap", "Лучший круг гонки"), ("aero", "Потеря прижима")):
            self.new_vars[key] = tk.BooleanVar(value=bool(cfg.get(key)))
            self.menu.add_checkbutton(label=label, variable=self.new_vars[key],
                                      command=lambda k=key: self._toggle_sub(getattr(self, k), self.new_vars[k]))
        self.lim_var = tk.BooleanVar(value=bool(cfg.get("limiter", True)))
        self.menu.add_checkbutton(label="Пит-лимитер", variable=self.lim_var, command=lambda: self._toggle_sub(self.limiter, self.lim_var))
        self.lights_var = tk.BooleanVar(value=bool(cfg.get("lights", True)))
        self.menu.add_checkbutton(label="Стартовые огни", variable=self.lights_var, command=lambda: self._toggle_sub(self.lights, self.lights_var))
        self.radar_var = tk.BooleanVar(value=bool(cfg.get("radar", True)))
        self.menu.add_checkbutton(label="Радар", variable=self.radar_var, command=self.toggle_radar)
        self.menu.add_command(label="Радар: крупнее", command=lambda: self.scale_radar(+0.15))
        self.menu.add_command(label="Радар: мельче", command=lambda: self.scale_radar(-0.15))
        self.menu.add_command(label="Радар: дальность больше", command=lambda: self.range_radar(+1))
        self.menu.add_command(label="Радар: дальность меньше", command=lambda: self.range_radar(-1))
        self.ped_var = tk.BooleanVar(value=bool(cfg.get("pedals", True)))
        self.menu.add_checkbutton(label="Ввод: руль, педали, передача", variable=self.ped_var, command=self.toggle_ped)
        self.shift_var = tk.BooleanVar(value=bool(cfg.get("shiftlight", True)))
        self.menu.add_checkbutton(label="Ввод: шифт-лайт", variable=self.shift_var, command=self.toggle_shift)
        self.dref_var = tk.BooleanVar(value=cfg.get("delta_ref", "best") == "last")
        self.menu.add_checkbutton(label="Дельта: к прошлому кругу (иначе к лучшему)", variable=self.dref_var, command=self.set_dref)
        lm = tk.Menu(self.menu, tearoff=0)
        self.lmode_var = tk.StringVar(value=self.layout_mode())
        for v, lab in (("off", "одна для всех"), ("session", "по типу сессии (практика / квала / гонка)"), ("class", "по классу машины"), ("car", "по модели машины")):
            lm.add_radiobutton(label=lab, variable=self.lmode_var, value=v, command=self.set_layouts)
        self.menu.add_cascade(label="Раскладки окон", menu=lm)
        gm = tk.Menu(self.menu, tearoff=0)
        self.grid_var = tk.IntVar(value=int(cfg.get("snap_grid", 0) or 0))
        for v, lab in ((0, "выкл (только магнит к краям и центрам)"), (10, "10 px"), (20, "20 px"), (40, "40 px")):
            gm.add_radiobutton(label=lab, variable=self.grid_var, value=v, command=self.set_snap_grid)
        self.menu.add_cascade(label="Сетка при перемещении", menu=gm)
        self.hide_var = tk.BooleanVar(value=bool(cfg.get("hide_garage", True)))
        self.menu.add_checkbutton(label="Скрывать в гараже", variable=self.hide_var, command=self.toggle_hide)
        cols = tk.Menu(self.menu, tearoff=0)
        self.col_vars = {}
        for key, label in TOGGLE_COLS:
            if key in settings.STAND_DETAILS:
                var = tk.StringVar(value=settings.column_mode(cfg, key))
                submenu = tk.Menu(cols, tearoff=0)
                for mode, title in settings.STAND_MODES.items():
                    submenu.add_radiobutton(label=title, variable=var, value=mode, command=self.toggle_cols)
                cols.add_cascade(label=label, menu=submenu)
            else:
                var = tk.BooleanVar(value=key not in cfg.get("hide_cols", []))
                cols.add_checkbutton(label=label, variable=var, command=self.toggle_cols)
            self.col_vars[key] = var
        self.menu.add_cascade(label="Колонки", menu=cols)
        self.menu.add_command(label="Закрепить на экране (" + self.hk_text("lock") + ")", command=self.toggle_lock)
        self.menu.add_command(label="Вернуть окна на экран (" + self.hk_text("reset") + ")", command=self.reset_layout)
        self.menu.add_separator()
        self.menu.add_command(label="Закрыть", command=self.close)
        for w in (r, self.canvas):
            w.bind("<ButtonPress-1>", self.drag_start)
            w.bind("<B1-Motion>", self.drag_move)
            w.bind("<ButtonRelease-1>", self.drag_end)
        self.canvas.bind("<Motion>", lambda e: set_edge_cursor(self.canvas, self.locked, e))
        _od = self.canvas.delete
        self._fresh = False

        def _delete(*a, **k):
            if a and a[0] == "all":
                self._fresh = True
            return _od(*a, **k)
        self.canvas.delete = _delete
        self.canvas.bind("<MouseWheel>", lambda e: self.scale_standings(0.05 if e.delta > 0 else -0.05))   # колесо — размер таблицы
        self.rel = RelativeWindow(self)
        self.rel.fit_on_screen()
        cfg.setdefault("ped_x", cfg["rel_x"])                    # окно ввода — под релативом (или над ним, если внизу нет места)
        cfg.setdefault("ped_y", self._below_or_above(self.rel, int(self.rh * 3.3)))
        self.ped = PedalsWindow(self)
        self.ped.fit_on_screen()
        cfg.setdefault("map_x", cfg["ped_x"])                    # карта — под окном ввода (или над ним)
        cfg.setdefault("map_y", self._below_or_above(self.ped, int(self.rh * 14.2)))
        self.map = MapWindow(self)
        self.map.fit_on_screen()
        cfg.setdefault("radar_x", min(cfg["rel_x"] + self.rel.width + 20, max(0, int(r.winfo_screenwidth()) - 300)))
        cfg.setdefault("radar_y", cfg["rel_y"])
        self.radar = RadarWindow(self)
        self.radar.fit_on_screen()
        cfg.setdefault("wx_x", min(cfg["radar_x"], max(0, int(r.winfo_screenwidth()) - 260)))
        cfg.setdefault("wx_y", cfg["radar_y"] + self.radar.height + 20)
        self.weather = WeatherWindow(self)
        self.weather.fit_on_screen()
        cfg.setdefault("lights_x", max(0, int(r.winfo_screenwidth()) // 2 - 150))
        cfg.setdefault("lights_y", 40)
        self.lights = StartLightsWindow(self)
        self.lights.fit_on_screen()
        cfg.setdefault("lim_x", cfg["lights_x"])
        cfg.setdefault("lim_y", cfg["lights_y"] + self.lights.height + 14)
        self.limiter = PitLimiterWindow(self)
        self.limiter.fit_on_screen()
        cfg.setdefault("fuel_x", cfg["map_x"])
        cfg.setdefault("fuel_y", self._below_or_above(self.map, int(self.rh * 11.2)))
        self.fuel = FuelWindow(self)
        self.fuel.fit_on_screen()
        sw_ = int(r.winfo_screenwidth())
        cfg.setdefault("delta_x", cfg["lim_x"])
        cfg.setdefault("delta_y", cfg["lim_y"] + self.limiter.height + 14)
        self.delta = DeltaWindow(self)
        self.delta.fit_on_screen()
        cfg.setdefault("alerts_x", max(0, sw_ // 2 - 260))
        cfg.setdefault("alerts_y", 120)
        self.alerts = AlertsWindow(self)
        self.alerts.fit_on_screen()
        cfg.setdefault("tyres_x", max(0, min(cfg["wx_x"] + 270, sw_ - 330)))
        cfg.setdefault("tyres_y", cfg["wx_y"])
        self.tyres = TyresWindow(self)
        self.tyres.fit_on_screen()
        cfg.setdefault("pitplan_x", cfg["tyres_x"])
        cfg.setdefault("pitplan_y", cfg["tyres_y"] + self.tyres.height + 16)
        self.pitplan = PitPlanWindow(self)
        self.pitplan.fit_on_screen()
        cfg.setdefault("gaps_x", cfg["delta_x"])
        cfg.setdefault("gaps_y", cfg["delta_y"] + self.delta.height + 16)
        self.gaps = GapsWindow(self)
        self.gaps.fit_on_screen()
        cfg.setdefault("engine_x", cfg["tyres_x"])
        cfg.setdefault("engine_y", cfg["pitplan_y"] + self.pitplan.height + 16)
        self.engine = EngineWindow(self)
        self.engine.fit_on_screen()
        cfg.setdefault("sesstime_x", cfg["x"])
        cfg.setdefault("sesstime_y", max(0, cfg["y"] - 90))
        self.sesstime = SessionTimerWindow(self)
        self.sesstime.fit_on_screen()
        cfg.setdefault("clock_x", cfg["sesstime_x"] + self.sesstime.width + 16)
        cfg.setdefault("clock_y", cfg["sesstime_y"])
        self.clock = ClockWindow(self)
        self.clock.fit_on_screen()
        cfg.setdefault("speedo_x", cfg["x"])
        cfg.setdefault("speedo_y", max(0, cfg["y"] - 330))
        self.speedo = SpeedoWindow(self)
        self.speedo.fit_on_screen()
        cfg.setdefault("bobble_x", max(0, r.winfo_screenwidth() // 2 - bobble.SIZE // 2))
        cfg.setdefault("bobble_y", max(0, r.winfo_screenheight() - bobble.SIZE - 72))
        cfg.setdefault("live_x", max(0, r.winfo_screenwidth()-440))
        cfg.setdefault("live_y", 170)
        self.live_engineer = LiveEngineerWindow(self)
        self.live_engineer.fit_on_screen()
        cfg.setdefault("radio_x", max(0, r.winfo_screenwidth() // 2 - 160))
        cfg.setdefault("radio_y", 90)
        self.radio_enabled = EngineerWindow(self)
        self.radio_enabled.fit_on_screen()
        self.bobble = BobbleWindow(self)
        self.bobble.fit_on_screen()
        cfg.setdefault("laplog_x", cfg["x"] + 260)
        cfg.setdefault("laplog_y", max(0, cfg["y"] - 330))
        self.laplog = LapLogWindow(self)
        self.laplog.fit_on_screen()
        cfg.setdefault("micro_x", cfg["delta_x"])
        cfg.setdefault("micro_y", cfg["delta_y"] + self.delta.height + 8)
        self.micro = MicroWindow(self)
        self.micro.fit_on_screen()
        cfg.setdefault("bestlap_x", max(0, int(r.winfo_screenwidth()) // 2 - 200))
        cfg.setdefault("bestlap_y", 200)
        self.bestlap = BestLapWindow(self)
        self.bestlap.fit_on_screen()
        cfg.setdefault("aero_x", cfg["engine_x"])
        cfg.setdefault("aero_y", cfg["engine_y"] + self.engine.height + 16)
        self.aero = AeroWindow(self)
        self.aero.fit_on_screen()
        self.subs = [self.rel, self.ped, self.map, self.radar, self.weather, self.lights, self.limiter, self.fuel,
                     self.delta, self.alerts, self.tyres, self.pitplan, self.gaps, self.engine, self.sesstime, self.clock, self.speedo, self.live_engineer, self.radio_enabled, self.bobble, self.laplog, self.micro, self.bestlap, self.aero]
        self.perf = None
        if PROFILE:
            self.perf = PerfProbe(PROFILE_GAME)
            self.perf.root = self.root
            self.perf.overlay = self
            for w in self.subs:
                nm = type(w).__name__
                if getattr(w,'NATIVE_PANEL',0):
                    original = w.draw_native_panel
                    measured = self.perf.wrap(nm+".rust",original)
                    w.draw_native_panel = lambda frame,w=w,measured=measured: w.native_eligible() and measured(frame)
                for meth in ("draw", "draw_ir"):
                    if hasattr(w, meth):
                        base = getattr(w,meth)
                        timed = self.perf.wrap(nm + ("" if meth == "draw" else ".ir"),base)
                        def draw_timed(*args,w=w,base=base,timed=timed,**kwargs):
                            return (base if isinstance(w.canvas,_PanelRec) else timed)(*args,**kwargs)
                        setattr(w,meth,draw_timed)
            self.draw = self.perf.wrap("Стендинг (Overlay.draw)", self.draw)
            print("Замер скорости включён: отчёт каждые 10 с в logs/perf-*.log")
        r.update_idletasks()
        self.apply_lock()
        self._sig = None
        self.prof_mark(from_disk=True)
        self.poll_keys()
        self.keep_on_top()
        self.tick()

    # ---------- размеры ----------
    def rebuild(self):
        try:
            st_sc = max(0.5, min(3.0, float(self.cfg.get("scale_standings", 1.0))))
        except (TypeError, ValueError):
            st_sc = 1.0
        sz, fam = max(7, int(round(self.cfg["font"] * st_sc))), self.family
        self.font = tkfont.Font(family=fam, size=sz)
        self.bold = tkfont.Font(family=fam, size=sz, weight="bold")
        self.small = tkfont.Font(family=fam, size=max(7, sz - 3))
        self.chipf = tkfont.Font(family=fam, size=max(8, sz - 2), weight="bold")
        self.tagf = tkfont.Font(family="Segoe UI Symbol", size=max(8, sz))
        self.big = tkfont.Font(family=fam, size=sz + 5, weight="bold")
        self.cw = self.font.measure("0")
        self.rh = self.font.metrics("linespace") + 14
        self.h_title, self.h_sub = int(self.rh * 1.7), int(self.rh * 1.0)
        self.ch, self.h_group, self.h_foot = int(self.rh * 0.8), int(self.rh * 0.95), int(self.rh * 0.95)
        self.R = int(self.rh * 0.42 * STYLE_R) if self.rounded else 0
        self._logos.clear()
        self.layout_columns()
        for w in self.subs:
            w.build()

    def layout_columns(self):
        hide = set(self.cfg.get("hide_cols", []))
        hide.update(k for k in settings.PACE_COLUMNS if settings.column_mode(self.cfg, k) == "off")
        if not self.details_visible:
            hide.update(k for k in settings.STAND_DETAILS if settings.column_mode(self.cfg, k) == "hold")
        if self.game in ("rf2", "iracing"):
            hide.add("ve")                       # в rFactor 2 виртуальной энергии нет
        if self.game == "iracing":
            hide.add("fuel")                     # в таблице iRacing топливо и энергия не нужны
        if self.game != "iracing":
            hide.add("irat")                     # iRating и лицензия есть только в iRacing
        self.pace_n = self.cfg.get("st_pace_n", 5)
        if self.pace_n not in intel.WINDOWS:
            self.pace_n = 5
        self.cols = [(k, f"ТЕМП {self.pace_n}" if k == "pace" else title, width, anchor)
                     for k, title, width, anchor in COLS if k not in hide]
        self.x_of, self.w_of, x = {}, {}, 14
        lap, duration = settings.pit_fields(self.cfg)
        for key, title, w, _ in self.cols:
            if key == "name":
                w += 4 * lap + 4 * duration
            width = int(w * self.cw)
            if key == "tyre":
                width = max(width, self.small.measure(title) + 3, self.small.measure("W/M") + 16)
            if key in settings.PACE_COLUMNS:
                width = max(width, self.small.measure(title) + 8)
            self.x_of[key], self.w_of[key] = x, width
            x += width + int(self.cw * 0.9)
        self.width = max(x + 6, 520)
        self._smode = self.stand_mode()
        if self._smode == "ticker":
            self.width = max(400, int(self.cfg.get("ticker_w", 1000)))
        self.canvas.config(width=self.width)
        self._h = 0
        self._sig = None
        self.stretch_stand(False)

    def stretch_stand(self, items):
        stretch_apply(self.canvas, self.cfg, "standings", self.width, getattr(self, "_h", 0), items)

    def stand_mode(self):
        v = self.cfg.get("stand_mode", "table")
        return v if v in ("table", "compact", "ticker") else "table"

    def change(self, what, delta):
        if what == "rows":
            self.cfg["rows"] = max(4, min(60, self.cfg["rows"] + int(delta)))
        elif what == "font":
            self.cfg["font"] = max(8, min(28, self.cfg["font"] + int(delta)))
            self.rebuild()
        else:
            self.cfg["alpha"] = round(max(0.0, min(1.0, self.cfg["alpha"] + delta)), 2)
            self.set_alpha(self.cfg["alpha"])
        self.save()

    def op(self, key, value):
        """Непрозрачность фона или окна, в зависимости от выбранного режима."""
        try:
            return max(0.0, min(1.0, float(self.cfg.get("op_" + key, value))))
        except (TypeError, ValueError):
            return value

    def hid(self, on):
        """Скрыто ли окно <on> сейчас: по горячей клавише или из-за гаража (настройка hg_<окно>, у стендинга hide_garage)."""
        if on == "aero" and getattr(self, "game", "lmu") == "iracing":
            return True
        if self.user_hidden or getattr(self, "nogame", False):
            return True
        if on == "delta" and getattr(self, "delta_wait", False):
            return True
        garage_key = "hide_garage" if on == "standings" else "hg_" + on
        if self.locked and getattr(self, "teammate_driving", False):
            return bool(self.cfg.get("ht_" + on, self.cfg.get(garage_key, True)))
        if not getattr(self, "garage", False):
            return False
        return bool(self.cfg.get(garage_key, True))

    def apply_op(self, top, canvas, hidden, op, on_change=None):
        """В закреплённых окнах фон может иметь отдельную непрозрачность."""
        if hidden:
            top.attributes("-alpha", 0.0)
            canvas.back_want = False
            canvas.back_vis(False)
            return
        canvas.back_want = True
        if not self.locked and op == 0:
            op = 0.45  # Keep a grab surface while moving an invisible panel.
        mode = self.cfg.get("opacity_mode")
        if mode not in ("background", "window"):
            mode = "background" if self.cfg.get("op_bg_only", True) else "window"
        background = mode == "background" and self.rounded and self.locked
        coverage = min(1.0, op / 0.94)
        if background and coverage < 0.985:
            changed = canvas.back_on(coverage)
        else:
            changed = canvas.back is not None
            if changed:
                canvas.back_off()
        top.attributes("-alpha", 1.0 if background else op)
        if changed and on_change:
            on_change()

    def native_renderer_ready(self):
        setup = getattr(self, "_native_renderer_setup", None)
        if setup is None:
            self._native_renderer_setup = install_renderer(os.path.join(HERE, RENDERER_FILE))
            return False
        if not setup.done():
            return False
        setup.result()
        return True

    def set_alpha(self, value=None):
        base = self.cfg["alpha"] if value is None else value
        self.apply_op(self.root, self.canvas, self.hid("standings") or not self.cfg.get("standings", True),
                      self.op("standings", base), lambda: setattr(self, "_sig", None))
        for w in self.subs:
            if not getattr(w, "OWN_ALPHA", False):
                if getattr(w,"_native_panel",None) and w.native_eligible() and self.cfg.get(w.ON,True):
                    w._sig = None
                    continue
                hidden = self.hid(w.ON) or not self.cfg.get(w.ON, True)
                self.apply_op(w.top, w.canvas, hidden, self.op(w.ON, base), lambda w=w: setattr(w, "_sig", None))

    def _toggle_sub(self, sub, var):
        self.cfg[sub.ON] = bool(var.get())
        if self.cfg[sub.ON]:
            sub.top.deiconify()
            self.apply_lock()
        else:
            sub.top.withdraw()
        self.save()

    def toggle_rel(self):
        self._toggle_sub(self.rel, self.rel_var)

    def toggle_ped(self):
        self._toggle_sub(self.ped, self.ped_var)

    def set_smode(self):
        self.cfg["stand_mode"] = self.smode_var.get()
        self._sig = None
        self.save()

    def set_mmode(self):
        self.cfg["map_mode"] = self.mmode_var.get()
        self.save()

    def set_dview(self):
        self.cfg["delta_view"] = self.dview_var.get()
        self.save()

    def set_tview(self):
        self.cfg["tyres_view"] = self.tview_var.get()
        self.save()

    def set_mrad(self):
        self.cfg["map_radius"] = int(self.mrad_var.get())
        self.save()

    def set_headup(self):
        self.cfg["map_headup"] = bool(self.headup_var.get())
        self.save()

    def set_dref(self):
        self.cfg["delta_ref"] = "last" if self.dref_var.get() else "best"
        self.save()

    def layout_mode(self):
        m = self.cfg.get("layout_mode")
        if m not in ("off", "session", "class", "car"):
            m = "session" if self.cfg.get("session_layouts", False) else "off"
        return m

    def set_layouts(self):
        self.capture_layout()
        self.cfg["layout_mode"] = self.lmode_var.get()
        self._layout_cat = None
        self.save()

    def layout_cat(self, frame):
        """Ключ раскладки: тип сессии или класс вашей машины (None — пока не определить)."""
        mode = self.layout_mode()
        if mode == "session":
            return LAYOUT_CAT.get(frame.get("kind"), "race")
        if mode == "car":
            if frame.get("teammate_driving") or frame.get("track")=="DEMO TRACK":
                return None
            me = next((c for c in frame.get("cars", ()) if c.get("player")), None)
            if me and me.get("has_tel",True):
                return intel.car_layout(frame.get("game") or PROFILE_GAME, me)
            return None
        if mode == "class":
            me = next((c for c in frame.get("cars", []) if c.get("player")), None)
            cls = str(me.get("cls", "")).strip().upper() if me else ""
            return "cls:" + cls if cls and cls != "UNKNOWN" else None
        return None

    def capture_layout(self):
        """Запомнить текущие окна (положение, размеры, виды) под текущей категорией."""
        cat = getattr(self, "_layout_cat", None)
        if self.layout_mode() == "off" or not cat:
            return
        self.cfg["x"], self.cfg["y"] = self.root.winfo_x(), self.root.winfo_y()
        for w in self.subs:
            self.cfg[w.POS[0]], self.cfg[w.POS[1]] = w.top.winfo_x(), w.top.winfo_y()
        self.cfg.setdefault("layouts", {})[cat] = {k: self.cfg.get(k) for k in LAYOUT_KEYS if k in self.cfg
                                                and not (cat.startswith("car:") and k=="radio_enabled")}
        if cat.startswith("car:"):
            self.cfg["last_car_layout"] = cat

    def check_layout(self, frame):
        """При смене сессии или класса машины подставляем сохранённую для неё раскладку."""
        if not frame or self.layout_mode() == "off":
            return
        if self.layout_mode()=="car":
            stamp = time.monotonic()
            if stamp < getattr(self,"_next_car_layout",0):
                return
            self._next_car_layout = stamp + .5
        cat = self.layout_cat(frame)
        if cat is None or cat == getattr(self, "_layout_cat", None):
            return
        if getattr(self, "_layout_cat", None):
            self.capture_layout()                              # сохраняем то, что было у прежней категории
        self._layout_cat = cat
        lay = (self.cfg.get("layouts") or {}).get(cat)
        if isinstance(lay, dict):
            for k, v in lay.items():
                if k in LAYOUT_KEYS:
                    self.cfg[k] = v
            self.sync_ui()
            self.root.geometry(f"+{self.cfg['x']}+{self.cfg['y']}")
            for w in self.subs:
                try:
                    w.top.geometry(f"+{self.cfg[w.POS[0]]}+{self.cfg[w.POS[1]]}")
                    w.build()
                    w.fit_on_screen()
                except Exception as exc:
                    if race_log:
                        race_log.error("раскладки " + w.ON,exc)
        else:
            self.capture_layout()                              # для нового класса пока берём текущую раскладку
        if cat.startswith("car:"):
            self.cfg["last_car_layout"] = cat
            self.root.after_idle(self.save)

    def sync_ui(self):
        """После смены раскладки: галочки меню, видимость окон, режимы."""
        cf = self.cfg
        pairs = {"standings": self.stand_var, "relative": self.rel_var, "pedals": self.ped_var, "shiftlight": self.shift_var,
                 "trackmap": self.map_var, "radar": self.radar_var, "weather": self.weather_var, "lights": self.lights_var,
                 "limiter": self.lim_var, "fuel": self.fuel_var, **self.new_vars}
        for k, var in pairs.items():
            var.set(bool(cf.get(k, True)))
        self.smode_var.set(self.stand_mode())
        self.mmode_var.set(cf.get("map_mode", "full"))
        self.dview_var.set(cf.get("delta_view", "full"))
        self.tview_var.set(cf.get("tyres_view", "table"))
        self.lmode_var.set(self.layout_mode())
        for w in self.subs:
            if cf.get(w.ON, True):
                w.top.deiconify()
            else:
                w.top.withdraw()
        self.ped.build()
        self.apply_lock()
        self.set_alpha(0.0 if self.hidden else cf["alpha"])
        self._sig = None

    def toggle_map(self):
        self._toggle_sub(self.map, self.map_var)

    def rotate_map(self):
        self.cfg["map_rot"] = (int(self.cfg.get("map_rot", 0)) + 1) % 4
        self.save()

    def scale_standings(self, delta):
        v = float(self.cfg.get("scale_standings", 1.0)) + delta
        self.cfg["scale_standings"] = round(max(0.5, min(3.0, v)), 2)
        self.rebuild()
        self.save()

    def scale_fuel(self, delta):
        v = float(self.cfg.get("fuel_scale", 0.8)) + delta
        self.cfg["fuel_scale"] = round(max(0.5, min(2.0, v)), 2)
        self.fuel.build()
        self.save()

    def decorate(self):
        """Голубая подсветка и крестик у каждого окна в режиме перемещения."""
        move_decor(self.canvas, self.locked or not self.cfg.get("standings", True), self.R,
                   lambda: self.close_window("standings"))
        for w in self.subs:
            move_decor(w.canvas, self.locked or not self.cfg.get(w.ON, True), w.R,
                       lambda on=w.ON: self.close_window(on))

    def close_window(self, on):
        """Крестик на окне: выключает этот оверлей (вернуть можно в меню или в лаунчере)."""
        if on == "standings":
            self.stand_var.set(False)
            self.toggle_standings()
            return
        var = {"relative": self.rel_var, "pedals": self.ped_var, "trackmap": self.map_var, "weather": self.weather_var,
               "fuel": self.fuel_var, "limiter": self.lim_var, "lights": self.lights_var, "radar": self.radar_var,
               **self.new_vars}.get(on)
        sub = next((w for w in self.subs if w.ON == on), None)
        if var is None or sub is None:
            return
        var.set(False)
        self._toggle_sub(sub, var)

    def toggle_standings(self):
        self.cfg["standings"] = bool(self.stand_var.get())
        self.set_alpha(0.0 if self.hidden else self.cfg["alpha"])
        self.save()

    def set_reserve(self):
        self.cfg["fuel_reserve"] = float(self.res_var.get())
        self.fuel._sig = None
        self.save()

    def set_ve_reserve(self):
        self.cfg["ve_reserve"] = float(self.ve_res_var.get())
        self.fuel._sig = None
        self.save()

    def toggle_radar(self):
        self._toggle_sub(self.radar, self.radar_var)

    def scale_radar(self, delta):
        v = float(self.cfg.get("radar_scale", 1.0)) + delta
        self.cfg["radar_scale"] = round(max(0.3, min(3.0, v)), 2)
        self.radar.build()
        self.save()

    def range_radar(self, step):
        rs = RadarWindow.RANGES
        cur = float(self.cfg.get("radar_range", 40))
        i = min(range(len(rs)), key=lambda j: abs(rs[j] - cur))
        self.cfg["radar_range"] = rs[max(0, min(len(rs) - 1, i + step))]
        self.radar._sig = None
        self.save()

    def scale_map(self, delta):
        v = float(self.cfg.get("map_scale", 1.0)) + delta
        self.cfg["map_scale"] = round(max(0.5, min(3.0, v)), 2)
        self.map.build()
        self.save()

    def toggle_shift(self):
        self.cfg["shiftlight"] = bool(self.shift_var.get())
        self.ped.build()
        self.save()

    def mirror_map(self):
        self.cfg["map_mirror"] = bool(self.mirror_var.get())
        self.save()

    def _below_or_above(self, ref, height):
        """Куда поставить окно высотой height рядом с ref: под ним, а если не влезает — над ним."""
        try:
            sh = int(self.root.winfo_screenheight())
        except (TypeError, ValueError):
            sh = 1080
        y = int(self.cfg[ref.POS[1]]) + ref.height + 20
        if y + height > sh:
            y = max(0, int(self.cfg[ref.POS[1]]) - height - 20)
        return y

    def reset_layout(self):
        """Вернуть все окна на экран: таблица слева сверху, рядом релатив, под ним ввод."""
        try:
            sw, sh = int(self.root.winfo_screenwidth()), int(self.root.winfo_screenheight())
        except (TypeError, ValueError):
            sw, sh = 1920, 1080
        x, y = 20, 20
        self.root.geometry(f"+{x}+{y}")
        rx = max(0, min(x + self.width + 24, sw - self.rel.width - 10))
        self.cfg.update(x=x, y=y, rel_x=rx, rel_y=y, ped_x=rx, map_x=rx)
        self.cfg["ped_y"] = self._below_or_above(self.rel, self.ped.height)
        self.cfg["map_y"] = self._below_or_above(self.ped, self.map.height)
        self.cfg.update(radar_x=min(rx + self.rel.width + 20, max(0, sw - self.radar.width - 10)), radar_y=y)
        self.cfg.update(wx_x=self.cfg["radar_x"], wx_y=y + self.radar.height + 20,
                        lights_x=max(0, sw // 2 - self.lights.width // 2), lights_y=40)
        self.cfg.update(lim_x=self.cfg["lights_x"], lim_y=40 + self.lights.height + 14)
        self.cfg.update(fuel_x=rx, fuel_y=self._below_or_above(self.map, self.fuel.height))
        self.cfg.update(delta_x=self.cfg["lights_x"], delta_y=40 + self.lights.height + self.limiter.height + 28,
                        alerts_x=max(0, sw // 2 - self.alerts.width // 2), alerts_y=130,
                        tyres_x=max(0, min(self.cfg["wx_x"] + 270, sw - self.tyres.width - 10)), tyres_y=self.cfg["wx_y"])
        self.cfg.update(pitplan_x=self.cfg["tyres_x"], pitplan_y=self.cfg["tyres_y"] + self.tyres.height + 16,
                        gaps_x=self.cfg["delta_x"], gaps_y=self.cfg["delta_y"] + self.delta.height + 16,
                        engine_x=self.cfg["tyres_x"], engine_y=self.cfg["pitplan_y"] + self.pitplan.height + 16,
                        sesstime_x=self.cfg["x"], sesstime_y=max(0, self.cfg["y"] - 90),
                        clock_x=self.cfg["x"] + self.sesstime.width + 16, clock_y=max(0, self.cfg["y"] - 90),
                        speedo_x=self.cfg["x"], speedo_y=max(0, self.cfg["y"] - 330),
                        live_x=max(0,self.root.winfo_screenwidth()-440), live_y=170,
                        radio_x=max(0,self.root.winfo_screenwidth()//2-self.radio_enabled.width//2), radio_y=90,
                        bobble_x=max(0, self.root.winfo_screenwidth() // 2 - self.bobble.width // 2),
                        bobble_y=max(0, self.root.winfo_screenheight() - self.bobble.height - 72),
                        laplog_x=self.cfg["x"] + 260, laplog_y=max(0, self.cfg["y"] - 330),
                        micro_x=self.cfg["delta_x"], micro_y=self.cfg["delta_y"] + self.delta.height + 8,
                        bestlap_x=max(0, sw // 2 - self.bestlap.width // 2), bestlap_y=200, aero_x=self.cfg["engine_x"], aero_y=self.cfg["engine_y"] + self.engine.height + 16)
        for w in self.subs:
            w.top.geometry(f"+{self.cfg[w.POS[0]]}+{self.cfg[w.POS[1]]}")
            w.fit_on_screen()
            if self.cfg.get(w.ON, True):
                w.top.deiconify()
        for win in [self.root] + [w.top for w in self.subs]:
            win.update_idletasks()               # пусть система применит новые координаты до сохранения
        self.save()

    def write_session(self, frame):
        """Текущая трасса и машина — для кнопки «Скачать сетапы» в лаунчере (logs\\session.json). Пишем только при смене."""
        try:
            profile = frame.get("ir_profile") if frame.get("game") == "iracing" and frame.get("track") != "DEMO TRACK" else None
            if profile and profile != getattr(self, "_ir_profile_saved", None):
                d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
                from yassno_ir_schedule import save_rating
                if time.monotonic() >= getattr(self,"_ir_retry",0):
                    self._ir_retry = time.monotonic()+3
                    if save_rating(d,profile):
                        self._ir_profile_saved = profile
            me = next((c for c in frame["cars"] if c["player"]), None)
            if not me or not frame.get("track"):
                return
            data = {"game": frame.get("game"), "track": frame.get("track"), "vehicle": me.get("vehicle", ""),
                    "model": me.get("model", ""), "cls": me.get("cls", "")}
            if data["game"] == "iracing":
                data.update(car_path=me.get("car_path", ""), track_slug=frame.get("track_slug", ""),
                            track_config=frame.get("track_config", ""))
            if data == getattr(self, "_sess_data", None):
                return
            self._sess_data = data
            d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "session.json"), "w", encoding="utf-8") as f:
                json.dump(dict(data, t=int(time.time())), f, ensure_ascii=False)
            if data["game"] == "iracing" and data["track"] != "DEMO TRACK":
                path = os.path.join(d, "iracing-session.json")
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(dict(data, t=int(time.time())), f, ensure_ascii=False)
                os.replace(path + ".tmp", path)
        except (OSError, TypeError, ValueError):
            pass

    def toggle_cols(self):
        modes = {k: var.get() if k in settings.STAND_DETAILS else ("always" if var.get() else "off")
                 for k, var in self.col_vars.items()}
        settings.save_column_modes(self.cfg, modes)
        self.rebuild()
        self._sig = None
        self.save()

    def toggle_class(self):
        self.cfg["class_only"] = bool(self.class_var.get())
        self._sig = None
        self.save()

    def toggle_hide(self):
        self.cfg["hide_garage"] = bool(self.hide_var.get())
        self.save()

    # ---------- окно ----------
    def apply_lock(self):
        ok = set_click_through(self.root, self.locked)
        for w in self.subs:
            w.top.update_idletasks()
            set_click_through(w.top, self.locked)
            if not self.locked and getattr(w, "NATIVE_PANEL", 0):
                w.stop_native_panel()
        if self.locked and not ok and os.name == "nt":
            print("Не удалось включить сквозные клики — окно останется кликабельным.")
        try:
            self.set_alpha()                                    # «настоящая» прозрачность включается только при закреплённых окнах
        except Exception:
            pass

    def toggle_lock(self):
        self.locked = not self.locked
        self.cfg["locked"] = self.locked
        self.apply_lock()
        self._sig = None
        self.save()
        self.write_state()

    # ---------- окно режима перемещения: список оверлеев с кнопками вкл/выкл ----------
    def overlay_var(self, on):
        if on == "standings":
            return self.stand_var
        return {"relative": self.rel_var, "pedals": self.ped_var, "trackmap": self.map_var, "weather": self.weather_var,
                "fuel": self.fuel_var, "limiter": self.lim_var, "lights": self.lights_var, "radar": self.radar_var,
                **self.new_vars}.get(on)

    def set_overlay(self, on, state):
        var = self.overlay_var(on)
        if var is None:
            return
        var.set(bool(state))
        if on == "standings":
            self.toggle_standings()
        else:
            sub = next((w for w in self.subs if w.ON == on), None)
            if sub is not None:
                self._toggle_sub(sub, var)
        self.refresh_move_panel()

    def update_move_panel(self):
        """Окно со списком оверлеев есть только в режиме перемещения."""
        mp = getattr(self, "move_panel", None)
        if self.locked:
            if mp is not None:
                try:
                    mp.destroy()
                except tk.TclError:
                    pass
                self.move_panel = None
            return
        if mp is None:
            self.build_move_panel()
        elif time.monotonic() - getattr(self, "_mp_t", 0.0) > 0.7:
            self.refresh_move_panel()

    def build_move_panel(self):
        r = self.root
        mp = self.move_panel = tk.Toplevel(r)
        mp.overrideredirect(True)
        mp.attributes("-topmost", True)
        mp.configure(bg=MOVE_BLUE)
        body = tk.Frame(mp, bg="#12171f")
        body.pack(padx=2, pady=2)
        f_s = tkfont.Font(family=self.family, size=9)
        f_b = tkfont.Font(family=self.family, size=9, weight="bold")
        l1 = tk.Label(body, text="РЕЖИМ ПЕРЕМЕЩЕНИЯ", bg="#12171f", fg=MOVE_BLUE, font=f_b, cursor="fleur")
        l1.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        l2 = tk.Label(body, text="тяните окно (магнит к краям; Shift — без него) · за угол — размер", bg="#12171f", fg="#8b95a5", font=f_s, cursor="fleur")
        l2.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(0, 4))

        def d_start(e):
            mp._dx, mp._dy = e.x_root - mp.winfo_x(), e.y_root - mp.winfo_y()

        def d_move(e):
            mp.geometry(f"+{e.x_root - mp._dx}+{e.y_root - mp._dy}")
        for wdg in (l1, l2, body, mp):                          # окно можно перетащить за заголовок и за фон
            wdg.bind("<ButtonPress-1>", d_start)
            wdg.bind("<B1-Motion>", d_move)
        self.mp_btns = {}
        items = [("standings", OVERLAY_NAMES["standings"])] + [(w.ON, OVERLAY_NAMES.get(w.ON, w.ON)) for w in self.subs]
        for i, (on, name) in enumerate(items):
            b = tk.Label(body, text=name, font=f_s, width=15, pady=2, cursor="hand2")
            b.grid(row=2 + i // 3, column=i % 3, padx=2, pady=1)
            b.bind("<Button-1>", lambda e, k=on: self.set_overlay(k, not self.cfg.get(k, True)))
            self.mp_btns[on] = b
        done = tk.Label(body, text="Закрепить и сохранить", bg=MOVE_DONE, fg="#ffffff", font=f_b, pady=3, cursor="hand2")
        done.grid(row=2 + (len(items) + 2) // 3, column=0, columnspan=3, sticky="ew", padx=4, pady=(5, 6))
        done.bind("<Button-1>", lambda e: self.toggle_lock())
        self.refresh_move_panel()
        mp.update_idletasks()
        w, h = mp.winfo_reqwidth(), mp.winfo_reqheight()
        mp.geometry(f"+{max(0, (r.winfo_screenwidth() - w) // 2)}+{max(0, (r.winfo_screenheight() - h) // 2)}")

    def refresh_move_panel(self):
        mp = getattr(self, "move_panel", None)
        if mp is None:
            return
        self._mp_t = time.monotonic()
        for on, b in self.mp_btns.items():
            if self.cfg.get(on, True):
                b.config(bg=MOVE_ACTIVE, fg="#ffffff")
            else:
                b.config(bg="#262d38", fg="#6b7585")
        try:
            mp.lift()
        except tk.TclError:
            pass

    def win_rects(self):
        """Где сейчас стоят окна и какого они размера: {элемент: [x, y, ш, в]} — для редактора раскладки в лаунчере."""
        out = {}
        for on, top in [("standings", self.root)] + [(w.ON, w.top) for w in getattr(self, "subs", [])]:
            try:
                if top.winfo_viewable() and top.winfo_width() > 20 and top.winfo_height() > 10:
                    out[on] = [top.winfo_x(), top.winfo_y(), top.winfo_width(), top.winfo_height()]
            except (tk.TclError, AttributeError):
                pass
        return out

    def live_snapshot(self):
        """Несколько живых чисел для предпросмотра в лаунчере (топливо, дельта, скорость, передача) — пока идёт телеметрия."""
        frame = state["frame"]
        if not state["ok"] or not frame:
            return None
        try:
            me = next((c for c in frame["cars"] if c["player"]), None)
            if not me:
                return None
            inp = frame.get("inputs") or {}
            d = None
            try:
                d = fuel_calc.compute(frame, float(self.cfg.get("fuel_reserve", 0.0)), self.cfg.get("fuel_avg", 5))
            except Exception:
                d = None
            g = int(inp.get("gear", 0) or 0)
            rnd = lambda v, n=2: round(v, n) if isinstance(v, (int, float)) else None
            if frame.get("game")=="iracing":
                source,loss = self.ir_tread.panel_data(frame,me)
            else:
                source,loss = me.get("wheels") or (),wear_tracker.per_lap()
            wheels = [{key: wheel.get(key) for key in ("wear", "brake", "temp", "temps", "press", "wear_estimated", "wear_start_km")}
                      | {"wear_known": wheel.get("wear_known", True)} for wheel in source[:4]]
            return {"wheels": wheels, "tyre_loss": loss, "fuel": rnd(me.get("fuel"), 1), "avg": rnd(d.get("avg")) if d else None, "last": rnd(d.get("last")) if d else None,
                    "laps_fuel": rnd(d.get("laps_fuel"), 1) if d else None, "add": rnd(d.get("add"), 1) if d else None,
                    "delta": rnd(getattr(delta_tracker, "delta", None)), "spd": int((me.get("speed") or 0) * 3.6),
                    "gear": "R" if g < 0 else "N" if g == 0 else str(g),
                    "rpm": rnd((inp.get("rpm") or 0) / ((inp.get("max_rpm") or 0) or 1.0)),
                    "place": me.get("place"), "laps": me.get("laps")}
        except Exception:
            return None

    def write_state(self):
        """Сообщаем лаунчеру, включён ли режим перемещения (файл рядом с профилем). 3.1: и где стоят окна, и живые числа."""
        try:
            with lock:
                self._state_conn, frame = bool(state["ok"]), state["frame"]
            drivers = taggable_drivers(frame["cars"]) if frame and self._state_conn else {}
            data = {"locked": bool(self.locked), "pid": os.getpid(), "ts": time.time(), "connected": self._state_conn,
                    "drivers": [{"id": key, "name": name, "number": car["number"]}
                                for key, (car, name) in drivers.items()],
                    "sig": getattr(self, "screen_sig", ""), "b": list(getattr(self, "screen_b", ()) or ()),
                    "wins": self.win_rects(), "live": self.live_snapshot(), "mons": [list(r) for r in monitor_rects(self.root)]}
            tmp = os.path.splitext(CFG_PATH)[0] + ".state.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, os.path.splitext(CFG_PATH)[0] + ".state")
        except OSError:
            pass

    def poll_cmd(self):
        """Команды от лаунчера: файл рядом с профилем с текстом lock / unlock / toggle."""
        now = time.monotonic()
        if now - getattr(self, "_cmd_t", 0.0) < 0.5:
            return
        self._cmd_t = now
        if (not getattr(self, "_state_written", False) or getattr(self, "_state_conn", None) != bool(state["ok"])
                or now - getattr(self, "_state_t", 0.0) > 1.0):
            self._state_written = True                     # лаунчер показывает «телеметрия идёт / жду игру» по этому файлу,
            self._state_t = now                            # а редактор раскладки — окна и живые числа (раз в секунду)
            self.write_state()
        self.poll_profile()
        path = os.path.splitext(CFG_PATH)[0] + ".cmd"
        if not os.path.exists(path):
            return
        try:
            with open(path, encoding="utf-8") as f:
                cmd = f.read().strip().lower()
            os.remove(path)
        except OSError:
            return
        if cmd == "reload":
            self.poll_profile(force=True)
        if cmd == "toggle" or (cmd == "unlock" and self.locked) or (cmd == "lock" and not self.locked):
            self.toggle_lock()

    def hk_text(self, name):
        user = self.cfg.get("hotkeys") if isinstance(self.cfg.get("hotkeys"), dict) else {}
        return user.get(name) if parse_hotkey(user.get(name, ""), allow_single=name == "stand_details") else HOTKEY_DEFAULTS[name]

    def hotkey(self, name):
        """Ctrl+Shift+H/T/M/D/Y: спрятать оверлей и переключить виды панелей."""
        cf = self.cfg
        if name == "stand_details":
            if cf.get("hold_cols") and self.stand_mode() != "ticker":
                self.details_visible = not self.details_visible
                self.layout_columns()
            return
        if name == "hide":
            self.user_hidden = not self.user_hidden
            self.hidden = self.user_hidden
            self.set_alpha(0.0 if self.hidden else cf["alpha"])
            return
        cyc = {"tim": ("stand_mode", ("table", "compact", "ticker"), self.smode_var, self.set_smode),
               "map": ("map_mode", ("full", "linear", "local"), self.mmode_var, self.set_mmode),
               "delta": ("delta_view", ("full", "bar", "sectors"), self.dview_var, self.set_dview),
               "tyres": ("tyres_view", tuple(v for v, _ in TyresWindow.VIEWS), self.tview_var, self.set_tview)}[name]
        key, vals, var, fn = cyc
        cur = cf.get(key, vals[0])
        var.set(vals[(vals.index(cur) + 1) % len(vals)] if cur in vals else vals[0])
        fn()

    def poll_keys(self):
        if getattr(self, "_hk", None) is None:
            self._radio_buttons = {key: radio.button(self.cfg.get("radio_" + key))
                                   for key in ("mute", "repeat", "contact")} if self.cfg.get("radio_enabled") else {}
            self._radio_buttons = {k:v for k,v in self._radio_buttons.items() if v}
            self._radio_down = set(self._radio_buttons.values())
            self._wheel = settings.standings_button(self.cfg)
            self._wheel_ready = False
            self._hk = {name: parse_hotkey(self.hk_text(name), allow_single=name == "stand_details")
                        for name in HOTKEY_DEFAULTS}
        for name, vks in self._hk.items():
            down = keys_down(*vks)
            if name == "stand_details" and self._wheel:
                # The press used for assignment might still be held when the profile reloads.
                held = self._wheel in joy_state((self._wheel[0],))
                if not held:
                    self._wheel_ready = True
                down = down or (held and self._wheel_ready)
            if down and not self._key_state.get(name):
                if name == "lock":
                    self.toggle_lock()
                elif name == "reset":
                    self.reset_layout()
                elif name == "quit":
                    self.close()
                    return
                else:
                    self.hotkey(name)
            self._key_state[name] = down
        if self._radio_buttons:
            pressed = joy_state(tuple({d for d, _ in self._radio_buttons.values()}))
            for action, pair in self._radio_buttons.items():
                if action == "contact":
                    if self.radio.session:
                        self.radio.contact.poll(time.monotonic(), pair in pressed)
                elif pair in pressed and pair not in self._radio_down:
                    self.radio.control(action)
            self._radio_down = pressed
        self.root.after(35 if self._wheel or self._radio_buttons else 80, self.poll_keys)

    def keep_on_top(self):
        try:
            self.root.attributes("-topmost", True)
            self.root.lift()
            if self.canvas.back is not None:
                self.canvas.back_vis(True)                      # подложка видна только пока видно её окно
                self.canvas.back_sync()
                self.canvas.back_restack()
            for w in self.subs:
                if self.cfg.get(w.ON, True):
                    w.top.attributes("-topmost", True)
                    w.top.lift()
                    if getattr(w.canvas, "back", None) is not None:
                        w.canvas.back_vis(True)
                        w.canvas.back_sync()
                        w.canvas.back_restack()
            mp = getattr(self, "move_panel", None)
            if mp is not None:                                  # окно режима перемещения — всегда поверх оверлеев
                mp.attributes("-topmost", True)
                mp.lift()
        except Exception:
            pass
        self.root.after(2000, self.keep_on_top)

    def update_visibility(self, frame):
        """Прозрачный, когда машина стоит в боксе гаража; в режиме перемещения виден всегда."""
        hide = False
        now = time.monotonic()
        if frame is not None:
            self._frame_seen = now
        elif not hasattr(self, "_frame_seen"):
            self._frame_seen = now
        # нет данных игры (игра не запущена) — в обычном режиме оверлеи прячутся; в режиме перемещения видны всегда
        self.nogame = bool(self.locked and frame is None and now - self._frame_seen > 2.0)
        self.teammate_driving = bool(self.locked and frame and frame.get("game") == "iracing" and frame.get("teammate_driving"))
        if frame and self.locked:
            me = next((c for c in frame["cars"] if c["player"]), None)
            hide = bool(me and me["garage"] and me["speed"] < 1.0
                        and (frame["kind"] != "RACE" or me["laps"] == 0))
            lmu_menu = frame.get("game") == "lmu" and self.cfg.get("lmu_menu_hide", True)
            if frame.get("in_realtime") is False and frame.get("game") != "lmu":      # игрок в мониторе (экран гаража)
                hide = True
            if self.teammate_driving:
                hide = False                                          # команда едет, индивидуальные переключатели в hid()
            if lmu_menu and (not frame["cars"] or not me):      # LMU в меню: машин нет или игрока в списке нет
                hide = True
            if lmu_menu and frame.get("game") == "lmu" and me and sys.platform == "win32":      # онлайн: время не стоит — следим за клавишей Esc
                raw = esc_down()
                dn = raw and lmu_foreground()
                if raw and not getattr(self, "_esc_raw", False):
                    state_log(f"Esc нажат: окно сверху «{fg_title()}», считаю игрой={'да' if dn else 'нет'}")
                self._esc_raw = raw
                if dn and not getattr(self, "_esc_prev", False):
                    self._esc_menu = not getattr(self, "_esc_menu", False)
                    self._esc_t = now
                    state_log(f"Esc: меню {'открыто' if self._esc_menu else 'закрыто'}")
                self._esc_prev = dn
                if getattr(self, "_esc_menu", False):
                    inp = frame.get("inputs") or {}
                    if now - getattr(self, "_esc_t", now) > 1.5 and (inp.get("thr", 0) > 0.05 or inp.get("brk", 0) > 0.05):
                        self._esc_menu = False                          # рассинхрон (меню закрыли мышью) — педали нажаты, значит едем
                    else:
                        hide = True
            if lmu_menu and frame.get("game") == "lmu" and me:         # Esc / пауза в одиночной игре: время сессии и машины стоят на месте
                sig = (frame.get("elapsed"), frame.get("player_elapsed"))
                if sig != getattr(self, "_pz_sig", None):
                    self._pz_sig, self._pz_t = sig, now
                elif now - getattr(self, "_pz_t", now) > 0.7:
                    hide = True
                    if not getattr(self, "_pz_log", False):
                        self._pz_log = True
                        state_log("пауза: время в игре стоит — прячу оверлей")
                if sig != getattr(self, "_pz_sig0", None):
                    self._pz_sig0 = sig
                    self._pz_log = False
            if frame.get("game") == "lmu":
                st = (frame.get("options_location"), len(frame["cars"]), bool(me), bool(hide))
                if st != getattr(self, "_ol_seen", None):               # пишем смену состояния в logs\lmu-state.log — для разбора, если оверлей ведёт себя странно
                    self._ol_seen = st
                    try:
                        os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"), exist_ok=True)
                        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "lmu-state.log"), "a", encoding="utf-8") as fh:
                            fh.write(f"{time.strftime('%H:%M:%S')} options_location={st[0]} машин={st[1]} игрок={'да' if st[2] else 'нет'} "
                                     f"сессия={frame.get('label')} трасса={frame.get('track')!r} скрыто={'да' if st[3] else 'нет'}\n")
                    except OSError:
                        pass
        if frame and time.time() >= getattr(self, "_sess_next", 0):
            self._sess_next = time.time() + 2.0
            self.write_session(frame)
        self.garage = hide
        self.hidden = hide or self.user_hidden or self.nogame
        hs = (self.hid("standings"),) + tuple(self.hid(w.ON) for w in self.subs)
        if hs != getattr(self, "_hs", None):
            self._hs = hs
            self.set_alpha(self.cfg["alpha"])

    def drag_start(self, e):
        if self.locked:
            return
        z = grip_zone(self.canvas, e)
        self._resizing = z is not None
        if self._resizing:
            self.resize_begin("standings", self.canvas, e, self.root, z)
            return
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def drag_move(self, e):
        if self.locked:
            return
        if getattr(self, "_resizing", False):
            self.resize_drag(e)
            return
        nx, ny = e.x_root - self._dx, e.y_root - self._dy
        if not e.state & 0x1:
            nx, ny = self.snap_pos(self.root, nx, ny)
        self.root.geometry(f"+{nx}+{ny}")

    SNAP = 12

    def snap_pos(self, win, nx, ny):
        """Магнит в режиме перемещения: края и центр окна прилипают к краям/центрам мониторов и соседних окон,
        иначе — к сетке (если включена). Пока магнит держит, показываем направляющие линии."""
        try:
            w, h = win.winfo_width(), win.winfo_height()
            xs, ys, cxs, cys = [], [], [], []
            for mx0, my0, mx1, my1 in monitor_rects(win):          # края каждого монитора (тройной экран, второй монитор слева — отрицательные координаты)
                xs += [mx0, mx1]
                ys += [my0, my1]
                cxs.append((mx0 + mx1) / 2)
                cys.append((my0 + my1) / 2)
            others = [self.root] + [x.top for x in self.subs]
            for o in others:
                if o is win or not o.winfo_viewable():
                    continue
                ox, oy, ow, oh = o.winfo_x(), o.winfo_y(), o.winfo_width(), o.winfo_height()
                xs += [ox, ox + ow]
                ys += [oy, oy + oh]
                cxs.append(ox + ow / 2)
                cys.append(oy + oh / 2)

            def fit(pos, size, lines, centers):
                best, bd, line = pos, self.SNAP + 1, None
                for ln in lines:
                    for cand in (ln, ln - size):                # левый/верхний край к линии или правый/нижний к линии
                        d = abs(cand - pos)
                        if d < bd:
                            best, bd, line = cand, d, ln
                for c0 in centers:                              # центр окна к центру монитора / соседнего окна
                    cand = int(round(c0 - size / 2))
                    d = abs(cand - pos)
                    if d < bd:
                        best, bd, line = cand, d, c0
                return int(round(best)), line
            rx, lx = fit(nx, w, xs, cxs)
            ry, ly = fit(ny, h, ys, cys)
            g = int(self.cfg.get("snap_grid", 0) or 0)
            if g > 0:                                           # сетка — только там, где магнит ни к чему не прилип
                if lx is None:
                    rx = int(round(nx / g)) * g
                if ly is None:
                    ry = int(round(ny / g)) * g
            self.show_guides(lx, ly)
            return rx, ry
        except tk.TclError:
            return nx, ny

    def show_guides(self, lx, ly):
        """Тонкие линии выравнивания поверх всех окон; сами гаснут, когда окно перестали двигать."""
        try:
            if lx is None and ly is None:
                self.hide_guides()
                return
            rects = monitor_rects(self.root)
            gx0, gy0 = min(r[0] for r in rects), min(r[1] for r in rects)
            gx1, gy1 = max(r[2] for r in rects), max(r[3] for r in rects)
            gw = getattr(self, "_guide", None)
            if gw is None:
                top = tk.Toplevel(self.root)
                top.overrideredirect(True)
                top.attributes("-topmost", True)
                top.configure(bg=KEY)
                try:
                    top.attributes("-transparentcolor", KEY)
                except tk.TclError:
                    pass
                cv = tk.Canvas(top, bg=KEY, highlightthickness=0, bd=0)
                cv.pack(fill="both", expand=True)
                gw = self._guide = (top, cv)
            top, cv = gw
            top.geometry(f"{gx1 - gx0}x{gy1 - gy0}+{gx0}+{gy0}")
            cv.delete("all")
            col = "#ff3b8d"
            if lx is not None:
                cv.create_line(lx - gx0, 0, lx - gx0, gy1 - gy0, fill=col, width=1, dash=(4, 3))
            if ly is not None:
                cv.create_line(0, ly - gy0, gx1 - gx0, ly - gy0, fill=col, width=1, dash=(4, 3))
            top.deiconify()
            top.attributes("-topmost", True)
            if getattr(self, "_guide_job", None):
                self.root.after_cancel(self._guide_job)
            self._guide_job = self.root.after(700, self.hide_guides)
        except tk.TclError:
            pass

    def hide_guides(self):
        gw = getattr(self, "_guide", None)
        if gw is not None:
            try:
                gw[0].withdraw()
            except tk.TclError:
                pass

    def set_snap_grid(self):
        self.cfg["snap_grid"] = int(self.grid_var.get())
        self.save()

    def check_screen(self):
        """Сменились мониторы или разрешение прямо во время работы — берём раскладку для нового набора экранов."""
        now = time.time()
        if now < getattr(self, "_scr_next", 0):
            return
        self._scr_next = now + 3.0
        try:
            sig = screen_signature(self.root)
        except tk.TclError:
            return
        if sig == self.screen_sig:
            return
        self.save()                                             # раскладка прежнего набора экранов уходит под прежней подписью
        self.screen_sig = sig
        self.screen_b = screen_bounds(self.root)
        load_screen_layout(self.cfg, sig, self.screen_b)
        self.root.geometry(f"+{self.cfg['x']}+{self.cfg['y']}")
        for w in self.subs:
            try:
                w.top.geometry(f"+{self.cfg[w.POS[0]]}+{self.cfg[w.POS[1]]}")
                w.fit_on_screen()
            except Exception:
                pass
        self.save()

    def drag_end(self, e):
        if getattr(self, "_resizing", False):
            self._resizing = False
            self.resize_end()
        else:
            self.save()

    # ---------- растягивание окон за уголок ----------
    def resize_begin(self, on, canvas, e, top=None, zone=(1, 1)):
        key, lo, hi, dflt = SCALE_SPEC.get(on, ("scale_" + on, 0.5, 3.0, 1.0))
        try:
            s0 = float(self.cfg.get(key, dflt))
            w0, h0 = int(float(canvas.cget("width"))), int(float(canvas.cget("height")))
        except (TypeError, ValueError, tk.TclError):
            return
        try:
            wx, wy = top.winfo_x(), top.winfo_y()
        except (AttributeError, tk.TclError):
            top, wx, wy = None, 0, 0
        fx0, fy0 = stretch_get(self.cfg, on)
        free = on not in ASPECT_LOCKED and not (on == "delta" and self.cfg.get("delta_theme") == "ring")
        self._rs = {"on": on, "key": key, "lo": lo, "hi": hi, "s0": s0, "x0": e.x_root, "y0": e.y_root,
                    "free": free, "fx0": fx0, "fy0": fy0,
                    "w0": max(1, w0), "h0": max(1, h0), "t": 0.0, "last": s0, "canvas": canvas, "top": top,
                    "zone": zone, "right": wx + w0, "bottom": wy + h0, "wx": wx, "wy": wy}

    def resize_drag(self, e):
        rs = getattr(self, "_rs", None)
        if not rs:
            return
        sx, sy = rs["zone"]
        if rs["free"]:                                          # ширина и высота независимо: тянем только за ту сторону, за которую взялись
            fx = rs["fx0"] * max(0.1, (rs["w0"] + sx * (e.x_root - rs["x0"])) / rs["w0"]) if sx else rs["fx0"]
            fy = rs["fy0"] * max(0.1, (rs["h0"] + sy * (e.y_root - rs["y0"])) / rs["h0"]) if sy else rs["fy0"]
            fx, fy = round(max(0.4, min(6.0, fx)), 3), round(max(0.4, min(6.0, fy)), 3)
            now = time.monotonic()
            rs["want"] = (fx, fy)
            if now - rs["t"] < 0.05:
                return
            rs["t"] = now
            self.apply_stretch(rs, fx, fy)
            return
        rats = []
        if sx:
            rats.append((rs["w0"] + sx * (e.x_root - rs["x0"])) / rs["w0"])
        if sy:
            rats.append((rs["h0"] + sy * (e.y_root - rs["y0"])) / rs["h0"])
        ratio = max(rats) if rats else 1.0
        new = round(max(rs["lo"], min(rs["hi"], rs["s0"] * max(0.1, ratio))), 2)
        now = time.monotonic()
        if new == rs["last"] or now - rs["t"] < 0.06:
            rs["want"] = new
            return
        rs["t"], rs["last"] = now, new
        self.cfg[rs["key"]] = new
        self.apply_scale(rs["on"])
        self.resize_anchor(rs)

    def apply_stretch(self, rs, fx, fy):
        self.cfg["sx_" + rs["on"]], self.cfg["sy_" + rs["on"]] = fx, fy
        if rs["on"] == "standings":
            self.stretch_stand(False)
            self._sig = None
        else:
            sub = next((w for w in self.subs if w.ON == rs["on"]), None)
            if sub is not None:
                sub.stretch_size()
                sub._sig = None
        self.resize_anchor(rs)

    def resize_end(self):
        rs = getattr(self, "_rs", None)
        self._rs = None
        if rs and rs["free"]:
            fx, fy = rs.get("want", (rs["fx0"], rs["fy0"]))
            self.apply_stretch(rs, fx, fy)
        elif rs:
            new = rs.get("want", rs["last"])
            if new != self.cfg.get(rs["key"]) or new != rs["last"]:
                self.cfg[rs["key"]] = new
                self.apply_scale(rs["on"])
            self.resize_anchor(rs)
        self.save()

    def resize_anchor(self, rs):
        """Тянем за левый/верхний край — противоположный край окна остаётся на месте."""
        sx, sy = rs["zone"]
        top = rs.get("top")
        if top is None or (sx >= 0 and sy >= 0):
            return
        try:
            top.update_idletasks()
            w, h = int(float(rs["canvas"].cget("width"))), int(float(rs["canvas"].cget("height")))
            x = rs["right"] - w if sx < 0 else rs["wx"]
            y = rs["bottom"] - h if sy < 0 else rs["wy"]
            top.geometry(f"+{x}+{y}")
        except (tk.TclError, ValueError):
            pass

    def apply_scale(self, on):
        """Перестроить окно под новый масштаб."""
        if on == "standings":
            self.rebuild()
            return
        sub = next((w for w in self.subs if w.ON == on), None)
        if sub is not None:
            sub.build()
            sub._sig = None

    # ---------- настройки на лету: лаунчер сохранил профиль — применяем без перезапуска ----------
    LIVE_SKIP = ("locked", "ver", "screen_layouts", "screen_last")      # это оверлей ведёт сам

    def prof_sig(self):
        try:
            st = os.stat(CFG_PATH)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def prof_mark(self, from_disk=False):
        """Запоминаем, какой профиль сейчас на диске: изменения считаем относительно него, поэтому положения окон,
        которые вы двигали в оверлее, настройки из лаунчера не затирают."""
        self._prof_sig = self.prof_sig()
        snap = None
        if from_disk:
            try:
                with open(CFG_PATH, encoding="utf-8") as f:
                    snap = json.load(f)
            except (OSError, ValueError):
                snap = None
        self._prof_snap = snap if isinstance(snap, dict) else json.loads(json.dumps(self.cfg, default=str))

    def poll_profile(self, force=False):
        if getattr(self, "_prof_snap", None) is None:
            return
        sig = self.prof_sig()
        if sig is None or (sig == self._prof_sig and not force):
            return
        try:
            with open(CFG_PATH, encoding="utf-8") as f:
                new = json.load(f)
        except (OSError, ValueError):
            return                                           # лаунчер пишет файл прямо сейчас — подождём следующей проверки
        if not isinstance(new, dict):
            return
        self._prof_sig = sig
        snap = self._prof_snap
        keys = [k for k in new if k not in self.LIVE_SKIP and new[k] != snap.get(k)]
        keys += [k for k in snap if k not in new and k not in self.LIVE_SKIP]
        if "layout_mode" in keys:
            self.capture_layout()
            self._layout_cat = None
        self._prof_snap = new
        if not keys:
            return
        for k in keys:
            if k in new:
                self.cfg[k] = new[k]
            else:
                self.cfg.pop(k, None)
        try:
            self.apply_live(keys)
        except Exception as e:                               # noqa: BLE001  не даём ошибке настройки уронить оверлей
            print("Настройки на лету: не удалось применить —", e)

    def apply_live(self, keys):
        """Применяем изменённые настройки к уже работающим окнам."""
        ks, cf = set(keys), self.cfg
        if ks & {"theme", "win_style", "theme_mode"}:
            apply_theme(cf.get("theme"), cf.get("win_style", "classic"), cf.get("theme_mode", "dark"))
            self.rounded = getattr(self, "rounded", True)
            for top, cv, rounded in [(self.root, self.canvas, self.rounded)] + [(w.top, w.canvas, getattr(w, "rounded", True)) for w in self.subs]:
                if not rounded:
                    try:
                        top.configure(bg=BG)
                        cv.configure(bg=BG)
                    except tk.TclError:
                        pass
        if "family" in ks:
            self.family = pick_family(self.root, cf.get("family"))
        if ks & {"hide_cols", "hold_cols"}:
            for k, var in self.col_vars.items():
                mode = settings.column_mode(cf, k)
                var.set(mode if k in settings.STAND_DETAILS else mode != "off")
        if any(k.startswith("radio_") for k in ks):
            if ks & {"radio_pack", "radio_explicit", "radio_text", "radio_enabled", "radio_captions", "radio_contact"}:
                self.radio.reset()
            self._hk = None
        if ks & {"hotkeys", "stand_wheel"}:
            self._hk = None
        self.rebuild()                                       # шрифты, колонки, размеры и содержимое всех окон
        for w in self.subs:
            if w.ON in ks:
                try:
                    if cf.get(w.ON, True):
                        w.top.deiconify()
                    else:
                        w.top.withdraw()
                except tk.TclError:
                    pass
            if w.POS[0] in ks or w.POS[1] in ks:
                try:
                    w.top.geometry(f"+{int(cf[w.POS[0]])}+{int(cf[w.POS[1]])}")
                except (KeyError, TypeError, ValueError, tk.TclError):
                    pass
        if "x" in ks or "y" in ks:
            try:
                self.root.geometry(f"+{int(cf['x'])}+{int(cf['y'])}")
            except (KeyError, TypeError, ValueError, tk.TclError):
                pass
        self.apply_lock()                                    # прозрачность, сквозные клики, подложки
        self._sig = None
        for w in self.subs:
            w._sig = None

    def save(self):
        self.poll_profile()                                  # сначала подхватываем то, что лаунчер успел сохранить
        self.cfg["x"], self.cfg["y"] = self.root.winfo_x(), self.root.winfo_y()
        for w in self.subs:
            self.cfg[w.POS[0]], self.cfg[w.POS[1]] = w.top.winfo_x(), w.top.winfo_y()
        self.capture_layout()
        self.cfg.setdefault("screen_layouts", {})[self.screen_sig] = {
            "b": list(self.screen_b), "v": {k: self.cfg[k] for k in SCREEN_KEYS if k in self.cfg}, "wh": self.win_rects(),
            "m": [list(r) for r in monitor_rects(self.root)]}
        self.cfg["screen_last"] = self.screen_sig
        try:
            tmp = CFG_PATH + ".overlay.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f)
            os.replace(tmp, CFG_PATH)
            settings.mirror(HERE, CFG_PATH)
            self.prof_mark()
        except OSError as exc:
            if race_log:
                race_log.error("сохранения раскладки",exc)

    def close(self):
        self.radio.player.stop()
        self.save()
        native = getattr(self.map, "_native", None)
        if native is not None:
            native.close()
        native_panels = getattr(self, "_native_panel_host", None)
        if native_panels is not None:
            native_panels.close()
        try:
            recorder.flush()
            os.remove(os.path.splitext(CFG_PATH)[0] + ".state")
        except OSError:
            pass
        self.root.destroy()

    # ---------- рисование ----------
    def visible_cars(self, cars):
        """Тройка лидеров выбранного зачёта и непрерывный отрезок вокруг игрока."""
        me = next((i for i, car in enumerate(cars) if car["player"]), 0)
        if self.stand_mode() == "compact":
            return cars[:3] + cars[max(3, me - 2):me + 3]
        rows = max(4, int(self.cfg["rows"]))
        if len(cars) <= rows:
            return cars
        nearby = rows - 3
        start = max(3, min(me - nearby // 2, len(cars) - nearby))
        return cars[:3] + cars[start:start + nearby]

    def rrect(self, x1, y1, x2, y2, r, fill="", outline=""):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.canvas.create_polygon(pts, smooth=True, fill=fill, outline=outline)

    def panel_part(self, y1, y2, fill, top=False, bottom=False):
        """Прямоугольник во всю ширину; верхние/нижние углы скруглены, если нужно."""
        W, R = self.width, self.R
        if R and (top or bottom):
            self.rrect(0, y1, W - 1, y2, R, fill=fill)
            if top and not bottom:
                self.canvas.create_rectangle(0, y1 + R, W, y2, fill=fill, outline="")
            elif bottom and not top:
                self.canvas.create_rectangle(0, y1, W, y2 - R, fill=fill, outline="")
        else:
            self.canvas.create_rectangle(0, y1, W, y2, fill=fill, outline="")

    def pill(self, x_right, cy, text, fg, outline=None, fill="", font=None):
        font = font or self.small
        w, h = font.measure(text) + 18, int(self.rh * 0.62)
        x1 = x_right - w
        self.rrect(x1, cy - h // 2, x_right, cy + h // 2, 6, fill=fill, outline=outline or fg)
        self.canvas.create_text(x1 + w // 2, cy, text=text, fill=fg, font=font)
        return x1

    def text(self, key, y, s, fill=FG, font=None):
        anchor = next(c[3] for c in self.cols if c[0] == key)
        x = self.x_of[key] + (self.w_of[key] if anchor == "e" else 0)
        self.canvas.create_text(x, y, text=s, fill=fill, anchor=anchor, font=font or self.font)

    def ir_logo(self, name, size):
        """Логотип марки iRacing: берём из папки logos/ir, а если его нет — один раз скачиваем с сайта iRacing."""
        folder = os.path.join(self.logo_dir or os.path.join(HERE, "logos"), "ir")
        path = os.path.join(folder, name + ".png")
        key = ("ir:" + name, size)
        if key in self._logos:
            return self._logos[key]
        if not os.path.exists(path):
            if name not in self._ir_tried and svgmap is not None:
                self._ir_tried.add(name)
                threading.Thread(target=svgmap.download_logo, args=(name, path), daemon=True).start()
            return None                                              # скачается — нарисуем при следующем обновлении
        photo = None
        try:
            from PIL import Image, ImageTk
            im = Image.open(path).convert("RGBA")
            box = im.getbbox()
            if box:
                im = im.crop(box)
            k = min(size * 1.25 / im.width, size / im.height)
            photo = ImageTk.PhotoImage(im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS))
        except Exception:
            try:
                ph = tk.PhotoImage(file=path)
                photo = ph.subsample(max(1, round(max(ph.width(), ph.height()) / size)))
            except Exception:
                photo = None
        self._logos[key] = photo
        return photo

    def logo(self, slug, colour, size):
        if slug.startswith("ir:"):
            return self.ir_logo(slug[3:], size)
        key = (slug, colour, size)
        if key in self._logos:
            return self._logos[key]
        photo = None
        cpath = os.path.join(self.logo_dir, "c", slug + ".png") if (self.logo_dir and slug) else None
        if cpath and os.path.exists(cpath):                    # цветной логотип, как в игре
            try:
                from PIL import Image, ImageTk
                im = Image.open(cpath).convert("RGBA")
                photo = ImageTk.PhotoImage(im.resize((size, size), Image.LANCZOS))
            except Exception:
                photo = None
            if photo is not None:
                self._logos[key] = photo
                return photo
        path = os.path.join(self.logo_dir, slug + ".png") if (self.logo_dir and slug) else None
        if path and os.path.exists(path):
            try:
                from PIL import Image, ImageTk
                im = Image.open(path).convert("RGBA")
                tint = Image.new("RGBA", im.size, colour)
                tint.putalpha(im.getchannel("A"))
                photo = ImageTk.PhotoImage(tint.resize((size, size), Image.LANCZOS))
            except Exception:
                try:
                    photo = tk.PhotoImage(file=path)
                    photo = photo.subsample(max(1, round(photo.width() / size)))
                except Exception:
                    photo = None
        self._logos[key] = photo
        return photo

    def out_laps(self, frame):
        """Машины на первом круге после выезда с пит-лейна (до пересечения линии)."""
        if frame["session_start"] != self._out_session:
            self._out_session, self._out = frame["session_start"], {}
        res = set()
        for c in frame["cars"]:
            in_pit = bool(c["in_pits"] or c["garage"] or c["pit_state"] in (2, 3, 4))
            t = self._out.setdefault(c["key"], {"pit": in_pit, "lap": None})
            if t["pit"] and not in_pit:
                t["lap"] = c["laps"]                    # только что выехал
            if in_pit:
                t["lap"] = None
            elif t["lap"] is not None:
                if c["laps"] > t["lap"]:
                    t["lap"] = None                     # пересёк линию — out lap закончился
                else:
                    res.add(c["key"])
            t["pit"] = in_pit
        return res

    def fuel_stuck(self, frame):
        """Машины, у которых топливо не меняется, хотя они проехали круг: игра не отдаёт им реальный расход."""
        if frame["session_start"] != self._fuel_session:
            self._fuel_session, self._fuel, self._fuel_live = frame["session_start"], {}, set()
        stuck = set()
        for c in frame["cars"]:
            t = self._fuel.get(c["key"])
            if t is not None and abs(c["fuel"] - t["fuel"]) >= 0.05:
                self._fuel_live.add(c["key"])           # значение действительно меняется — данные живые
            if t is None or c["pitstops"] != t["pit"] or abs(c["fuel"] - t["fuel"]) >= 0.05:
                self._fuel[c["key"]] = {"laps": c["laps"], "fuel": c["fuel"], "pit": c["pitstops"]}   # движется — заново
            elif c["laps"] - t["laps"] >= 1 and not c["player"]:
                stuck.add(c["key"])
        return stuck

    def track_positions(self, frame, scope_key, group):
        """Сколько позиций отыграно с момента, когда оверлей увидел сессию."""
        if frame["session_start"] != self._session_seen:
            self._session_seen, self._start_pos = frame["session_start"], {}
        out = {}
        for i, c in enumerate(group):
            start = self._start_pos.setdefault((scope_key, c["key"]), i + 1)
            out[c["key"]] = start - (i + 1)
        return out

    POS_HOLD = 10.0                                    # сколько секунд подсвечиваем смену позиции
    BATTLE_GAP = 0.2                                   # интервал до машины впереди, при котором это «борьба», с

    def pos_events(self, frame, scope_key, cpos):
        """Кто только что выиграл (+1) или потерял (-1) позицию: подсветка держится POS_HOLD секунд."""
        now = time.monotonic()
        if frame["session_start"] != getattr(self, "_pe_session", None):
            self._pe_session, self._pe = frame["session_start"], {}
        out = {}
        for key, pos in cpos.items():
            rec = self._pe.get((scope_key, key))
            if rec is None:
                self._pe[(scope_key, key)] = [pos, 0, 0.0]
                continue
            if pos != rec[0]:
                rec[1] = 1 if pos < rec[0] else -1
                rec[2] = now
                rec[0] = pos
            if rec[1] and now - rec[2] < self.POS_HOLD:
                out[key] = rec[1]
        return out

    def draw(self):
        with lock:
            frame, ok, err, frame_ts = state["frame"], state["ok"], state["err"], state["frame_ts"]
        game = frame.get("game", "lmu") if frame else self.game
        if game != self.game:                     # сменилась игра -> другой набор колонок
            self.game = game
            self.rebuild()
        if self.stand_mode() != getattr(self, "_smode", None):
            self.rebuild()
        c, rh, W = self.canvas, self.rh, self.width
        c.delete("all")
        if frame is not None and not ok and time.time() - frame_ts > 6.0:
            frame = None                                  # давно нет данных — не показываем устаревшее
        self.update_visibility(frame)
        if self._smode == "ticker":
            self.draw_ticker(frame, ok)
            return

        cars = frame["cars"] if frame else []
        tags = standings_tags(frame, self.cfg)
        incidents = frame.get("yellow_incidents", {}) if frame and ok else {}
        timed = bool(frame and frame["kind"] in TIMED_KINDS)
        ordered = order_cars(cars, timed)
        me = next((x for x in ordered if x["player"]), None)
        class_mode = bool(self.cfg.get("class_only", False) and me and me["cls"] != "UNKNOWN")
        if class_mode:
            group, group_name, scope = [x for x in ordered if x["cls"] == me["cls"]], me["cls"], me["cls"]
        else:
            group, group_name, scope = ordered, "ВСЕ МАШИНЫ", "ALL"
        vis = self.visible_cars(group)
        gaps = group_gaps(group, timed)
        cpos = {x["key"]: i + 1 for i, x in enumerate(group)}
        deltas = self.track_positions(frame, scope, group) if frame and not timed else {}
        stuck = self.fuel_stuck(frame) if frame else set()
        race_like = bool(frame and not timed)
        pit_lap, pit_time = settings.pit_fields(self.cfg)
        show_pit = pit_lap or pit_time
        pevents = self.pos_events(frame, scope, cpos) if (frame and race_like and self.cfg.get("st_poscol", True)) else {}
        battle = set()
        if frame and not timed and self.cfg.get("st_battle", True):
            for gi in range(1, len(group)):
                gs = gaps[group[gi]["key"]][1]
                if isinstance(gs, (int, float)) and 0 < gs <= self.BATTLE_GAP:
                    battle.add(group[gi]["key"])
                    battle.add(group[gi - 1]["key"])
        ir_pred = ir_forecast(cars) if (frame and self.game == "iracing" and frame.get("kind") == "RACE" and "irat" in self.x_of) else None
        out_laps = self.out_laps(frame) if frame else set()
        all_best = [x["best"] for x in cars if x["best"] > 0]
        best_all = min(all_best) if all_best else None

        pace_rows, marker = {}, None
        slot, marker_h, exit_text = -1, 0, ""
        show_exit = self.cfg.get("st_pit_exit", False)
        if frame and ok and (show_exit or any(k in self.x_of for k in settings.PACE_COLUMNS)):
            pace_rows, marker = self.intel.analyze(frame, group, me, self.pace_n, show_exit)
            if marker:
                slot = intel.marker_slot(marker[0], vis, cpos)
                exit_text = intel.pit_caption(*marker)
            elif show_exit and me and frame.get("kind") == "RACE" and not intel.in_lane(me) and not me.get("finish"):
                slot = len(vis)
                exit_text = ("PIT EXIT   ·   нет плана или ручной потери" if not self.intel.loss
                           else "PIT EXIT   ·   ожидание данных")
            if exit_text:
                marker_h = max(self.small.metrics("linespace") + 6, int(rh * .78))
        H = self.h_title + self.h_sub + self.ch + self.h_group + rh * len(vis) + self.h_foot + 4 + marker_h
        if H != self._h:
            c.config(height=H)
            self._h = H

        # ---------- шапка ----------
        self.panel_part(0, self.h_title + self.h_sub, HDR_BG, top=True)
        cy = self.h_title // 2
        c.create_rectangle(14, cy - int(rh * 0.5), 18, cy + int(rh * 0.5), fill=MARK, outline="")
        logo_txt = {"rf2": "rF2", "iracing": "iR"}.get(self.game, "LMU")
        c.create_text(28, cy, text=logo_txt, fill=FG, anchor="w", font=self.big)
        c.create_text(28 + self.big.measure(logo_txt) + 10, cy + 3, text="STANDINGS", fill=DIM, anchor="w", font=self.small)

        timer, caption, session, flag, sub = "", "", "", "", ""
        if frame:
            session, timer, caption = session_clock(frame)
            phase = frame["game_phase"]
            flag = ("CHEQUERED" if phase == 8 else "YELLOW" if (phase == 6 or frame["yellow"] > 0) else
                    "START" if (phase in (3, 4) or frame["start_light"] > 0) else "GREEN" if phase == 5 else "")
            parts = [frame["track"].upper()] if frame["track"] else []
            parts.append(f"AIR {frame['air']:.0f}°")
            parts.append(f"TRACK {frame['track_temp']:.0f}°")
            sub = "   •   ".join(parts)
        cf = self.cfg
        show_t, show_s = cf.get("st_timer", True), cf.get("st_session", True)
        if timer:
            xl = W - 14
            if show_t:
                c.create_text(W - 14, cy, text=timer, fill=FG, anchor="e", font=self.big)
                xl = W - 14 - self.big.measure(timer) - 12
                if caption:
                    c.create_text(xl, cy + 2, text=caption, fill=DIM, anchor="e", font=self.small)
                    xl -= self.small.measure(caption) + 14
                if frame and not (0 < frame["max_laps"] < 100_000):      # при гонке «на круги» номер круга уже в таймере
                    if race_like:
                        nl = max((x["laps"] for x in cars), default=0)
                    else:
                        nl = next((x["laps"] for x in cars if x["player"]), 0)
                    if nl > 0:
                        lt = str(nl)
                        lw = laps_word(nl)
                        c.create_text(xl, cy + 2, text=lw, fill=DIM, anchor="e", font=self.small)
                        c.create_text(xl - self.small.measure(lw) - 8, cy, text=lt, fill=FG, anchor="e", font=self.big)
                        xl -= self.small.measure(lw) + self.big.measure(lt) + 22
            if session and show_s:
                self.pill(xl, cy, session, ACCENT)
        elif not ok:
            c.create_text(W - 14, cy, text="ЖДУ ИГРУ (LMU / rFactor 2)", fill=DIM, anchor="e", font=self.bold)

        sy = self.h_title + self.h_sub // 2
        if not self.locked:
            c.create_text(14, sy, text="РЕЖИМ ПЕРЕМЕЩЕНИЯ: тяните мышью  •  " + self.hk_text("lock") + " — закрепить",
                          fill=ACCENT, anchor="w", font=self.small)
        else:
            c.create_text(14, sy, text=sub or (err if not ok else ""), fill=DIM, anchor="w", font=self.small)
        xr = W - 14
        if flag:
            fcol = {"GREEN": GREEN, "YELLOW": YELLOW, "START": ACCENT, "CHEQUERED": FG}.get(flag, DIM)
            xr = self.pill(W - 14, sy, flag, fcol, fill=BG) - 14
        if cf.get("st_clock", True):
            clock = time.strftime("%H:%M:%S")             # реальное время на вашем компьютере
            c.create_text(xr, sy, text=clock, fill=FG, anchor="e", font=self.bold)
            c.create_text(xr - self.bold.measure(clock) - 8, sy, text="ВРЕМЯ", fill=DIM, anchor="e", font=self.small)
        c.create_rectangle(0, self.h_title + self.h_sub - 3, W, self.h_title + self.h_sub, fill=ACCENT, outline="")

        # ---------- заголовки колонок и шапка класса ----------
        y0 = self.h_title + self.h_sub
        c.create_rectangle(0, y0, W, y0 + self.ch, fill=BG, outline="")
        for key, title, _, _ in self.cols:
            if title:
                self.text(key, y0 + self.ch // 2, title, FG if key in ("tyre", "name") else DIM, self.small)
        y = y0 + self.ch
        gy = y + self.h_group // 2
        c.create_rectangle(0, y, W, y + self.h_group, fill=HDR_BG, outline="")
        c.create_rectangle(14, gy - 7, 18, gy + 7, fill=class_color(group_name) if class_mode else ACCENT, outline="")
        c.create_text(28, gy, text=group_name, fill=FG, anchor="w", font=self.bold)
        count_txt = cars_word(len(group))
        if len(cars) > len(group):                       # часть машин спрятана фильтром «только мой класс»
            count_txt += f"   •   ВСЕГО В СЕССИИ {len(cars)}"
        c.create_text(W - 14, gy, text=count_txt, fill=DIM, anchor="e", font=self.small)
        y += self.h_group

        # ---------- строки ----------
        for i, car in enumerate(vis):
            if i == slot:
                intel.draw_marker(c, 1, y, W - 2, marker_h, exit_text, self.small, ACCENT, BG)
                y += marker_h
            cy = y + rh // 2
            is_me = car["player"]
            c.create_rectangle(0, y, W, y + rh, fill=ME_BG if is_me else (ROW_A if i % 2 == 0 else ROW_B), outline="")
            if is_me:
                c.create_rectangle(0, y, W - 1, y + rh, outline=ME_EDGE)
            ccol = class_color(car["cls"])
            c.create_rectangle(0, y + 3, 5, y + rh - 3, fill=ccol, outline="")

            pos = cpos[car["key"]]
            leader = pos == 1
            ahead_txt, ahead_s, lead_txt = gaps[car["key"]]
            in_battle = car["key"] in battle
            close = in_battle and isinstance(ahead_s, (int, float)) and 0 < ahead_s <= self.BATTLE_GAP
            status, skind = status_of(car, car["key"] in out_laps)
            for key, *_ in self.cols:
                if key == "pos":
                    pe = pevents.get(car["key"], 0)
                    pcol = GREEN if pe > 0 else RED if pe < 0 else YELLOW if in_battle else ACCENT if leader else "#f2f4f8"
                    if car["key"] in incidents:
                        pcol = INCIDENT_YELLOW
                    px2 = self.x_of["pos"] + self.w_of["pos"] - 3
                    sw = min(max(self.bold.measure("00") + 8, rh - 8), self.w_of["pos"] - 3)
                    self.rrect(px2 - sw, cy - (rh - 8) // 2, px2, cy + (rh - 8) // 2, 5, fill=pcol)
                    self.canvas.create_text(px2 - sw / 2, cy, text=str(pos), fill="#10141a", font=self.bold)
                elif key == "delta":
                    d = deltas.get(car["key"], 0)
                    if d:
                        self.text("delta", cy, ("▲" if d > 0 else "▼") + str(abs(d)), GREEN if d > 0 else RED, self.small)
                elif key == "logo":
                    mono, colour, slug = brand_of(car)
                    s = int(rh * 0.58)
                    lx = self.x_of["logo"] + self.w_of["logo"] // 2
                    img = self.logo(slug, colour, s)
                    if img is not None:
                        c.create_image(lx, cy, image=img, anchor="center")
                elif key == "num":
                    nx = self.x_of["num"]
                    self.rrect(nx - 4, y + 5, nx + self.w_of["num"] + 6, y + rh - 5, 5, fill=BADGE, outline=BORDER)
                    c.create_rectangle(nx - 4, y + 9, nx - 1, y + rh - 9, fill=ccol, outline="")
                    self.text("num", cy, car["number"] or "-", FG, self.bold)
                elif key == "tyre":
                    t = tyre_text(car)
                    if t:
                        col = COMPOUND_COLORS.get(t[0], DIM)
                        tx = self.x_of["tyre"]
                        tw = self.small.measure(t) + 14
                        self.rrect(tx, cy - int(rh * 0.27), tx + tw, cy + int(rh * 0.27), 5, outline=col)
                        c.create_text(tx + tw // 2, cy, text=t, fill=col, font=self.small)
                elif key == "name":
                    pi = pit_log.info(car["key"]) if (show_pit and frame.get("kind") == "RACE") else None
                    nm = car["driver"].upper()
                    tag, mark = tags.get(car["key"], ("", None))
                    tag_font = self.tagf if mark else self.chipf
                    name_font = self.bold if is_me else self.font
                    radio = car.get("radio") and self.cfg.get("st_radio", True)
                    room = self.w_of["name"]
                    if pi:
                        t1, t2 = pit_chip_text(pi[0], pi[1])
                        cl, cr, fl, fr = PIT_CHIP[bool(pi[2])]
                        if not pit_lap:
                            t1, cl, fl = t2, cr, fr
                        w1 = self.chipf.measure(t1) + 10
                        w2 = self.chipf.measure(t2) + 12 if pit_lap and pit_time else 0
                        pw_ = w1 + w2
                        room = max(40, room - pw_ - 4)
                        while len(nm) > 4 and (self.bold if is_me else self.font).measure(nm) > room:
                            nm = nm[:-1]
                        rx2 = self.x_of["name"] + self.w_of["name"]
                        hh_ = max(int(rh * 0.30), min(rh // 2 - 1, self.chipf.metrics("linespace") // 2 + 1))
                        x0_ = rx2 - pw_
                        if w2:
                            self.rrect(x0_, cy - hh_, rx2, cy + hh_, 5, fill=cr)
                        self.rrect(x0_, cy - hh_, x0_ + w1, cy + hh_, 5, fill=cl)
                        c.create_text(x0_ + w1 // 2, cy, text=t1, font=self.chipf, fill=fl)
                        if w2:
                            c.create_rectangle(x0_ + w1 - 5, cy - hh_, x0_ + w1, cy + hh_ + 1, fill=cl, outline="")
                            c.create_text(x0_ + w1 + w2 // 2, cy, text=t2, font=self.chipf, fill=fr)
                    nm = nm[:22]
                    if tag:
                        reserve = 25 if radio else 0
                        max_tag = max(0, room - name_font.measure("AA…") - reserve - 18)
                        while tag and tag_font.measure(tag) > max_tag:
                            tag = tag[:-1]
                        if tag:
                            tw = tag_font.measure(tag) + (4 if mark else 10)
                            limit = room - reserve - tw - 8
                            if name_font.measure(nm) > limit:
                                while nm and name_font.measure(nm + "…") > limit:
                                    nm = nm[:-1]
                                nm += "…"
                            tx = self.x_of["name"] + name_font.measure(nm) + 6
                            hh = self.chipf.metrics("linespace") // 2 + 1
                            if not mark:
                                self.rrect(tx, cy - hh, tx + tw, cy + hh, 4, outline=ACCENT)
                            c.create_text(tx + tw / 2, cy, text=tag, fill=mark or ACCENT, font=tag_font)
                    self.text("name", cy, nm, FG, name_font)
                    if radio:
                        rx = self.x_of["name"] + name_font.measure(nm) + 9 + (tw + 6 if tag else 0)
                        draw_radio_icon(c, rx, cy, ACCENT)
                elif key == "irat":
                    draw_irat(c, car, self.x_of["irat"] + self.w_of["irat"], cy, self.small, rh,
                              ir_pred.get(car["key"]) if ir_pred is not None else None)
                elif key == "ahead":
                    self.text("ahead", cy, ahead_txt, YELLOW if close else FG, self.bold if close else None)
                elif key == "lead":
                    self.text("lead", cy, lead_txt, ACCENT if leader else FG)
                elif key == "best":
                    top = best_all is not None and car["best"] > 0 and abs(car["best"] - best_all) < 1e-6
                    self.text("best", cy, fmt_lap(car["best"]), PURPLE if top else FG, self.bold if top else self.font)
                elif key in settings.PACE_COLUMNS:
                    label, edge = intel.pace_text(key, pace_rows.get(car["key"], (None, None, None)))
                    tint = GREEN if edge > 0 else RED if edge < 0 else DIM if label == "—" else FG
                    self.text(key, cy, label, tint, self.bold if edge else self.font)
                elif key == "last":
                    pb = car["best"] > 0 and car["last"] > 0 and abs(car["last"] - car["best"]) < 5e-4
                    self.text("last", cy, fmt_lap(car["last"]), GREEN if pb else FG)
                elif key == "fuel":
                    # rFactor 2 не отдаёт реальный расход чужих машин: верим, только если значение движется
                    live = car["player"] or self.game not in ("rf2", "iracing") or car["key"] in self._fuel_live
                    if live and fuel_known(car) and car["key"] not in stuck:
                        self.text("fuel", cy, f"{car['fuel']:.1f}", DIM)
                    elif car["fuel"] > 0:
                        self.text("fuel", cy, "—", DIM)
                    elif car["fuel_fraction"] > 0 and self.game not in ("rf2", "iracing"):
                        self.text("fuel", cy, f"{car['fuel_fraction'] / 255 * 100:.0f}%", DIM)
                elif key == "ve":
                    ve = car["ve"]
                    col, bw, bh = ve_color(ve), int(6.0 * self.cw), max(8, rh // 3)
                    x = self.x_of["ve"]
                    c.create_rectangle(x, cy - bh // 2, x + bw, cy + bh // 2, fill=TRACK, outline="")
                    c.create_rectangle(x, cy - bh // 2, x + max(2, int(bw * min(ve, 1.0))), cy + bh // 2, fill=col, outline="")
                    c.create_text(x + bw + 8, cy, text=f"{ve * 100:.1f}%", fill=col, anchor="w", font=self.bold)
                elif key == "status":
                    if status:
                        col = {"out": RED, "pit": ACCENT, "pen": RED}.get(skind, DIM)
                        self.text("status", cy, status, col, self.bold)
                    elif car["pitstops"] > 0:
                        self.text("status", cy, f"{car['pitstops']} ПИТ", DIM, self.small)
            y += rh
            if i + 1 < len(vis) and cpos[vis[i + 1]["key"]] > pos + 1 and slot != i + 1:
                c.create_line(0, y, W, y, fill=ACCENT, dash=(3, 4))

        # ---------- подвал ----------
        if slot == len(vis):
            intel.draw_marker(c, 1, y, W - 2, marker_h, exit_text, self.small, ACCENT, BG)
            y += marker_h
        fy = y + self.h_foot // 2
        self.panel_part(y, H - 1, HDR_BG, bottom=True)                 # подложка футера до самой рамки (раньше не доходила на 4 px)
        with lock:
            now_t = time.time()
            rate = sum(1 for t in state["changes"] if now_t - t <= 2.0) / 2.0
        if not ok:
            dot, live = RED, "НЕТ ДАННЫХ"
        elif rate <= 0.0:
            dot, live = YELLOW, "ДАННЫЕ НЕ МЕНЯЮТСЯ"
        else:
            dot, live = GREEN, f"LIVE  {rate:.0f} Гц"
        c.create_oval(14, fy - 4, 22, fy + 4, fill=dot, outline="")
        c.create_text(30, fy, text=live, fill=DIM, anchor="w", font=self.small)
        if len(group) > len(vis):
            c.create_text(W - 14, fy, text=f"ЕЩЁ +{len(group) - len(vis)}", fill=DIM, anchor="e", font=self.small)
        if self.R:
            self.rrect(0, 0, W - 1, H - 1, self.R, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, outline=BORDER)

    def draw_ticker(self, frame, ok):
        """Бегущая строка: позиции, номера, имена и интервалы едут справа налево; слева — позиция и таймер."""
        c, rh, W = self.canvas, self.rh, self.width
        H = int(rh * 1.9)
        if H != self._h:
            c.config(height=H)
            self._h = H
        cars = frame["cars"] if frame else []
        tags = standings_tags(frame, self.cfg)
        incidents = frame.get("yellow_incidents", {}) if frame and ok else {}
        timed = bool(frame and frame["kind"] in TIMED_KINDS)
        ordered = order_cars(cars, timed)
        me = next((x for x in ordered if x["player"]), None)
        if self.cfg.get("class_only", False) and me and me["cls"] != "UNKNOWN":
            group = [x for x in ordered if x["cls"] == me["cls"]]
        else:
            group = ordered
        gaps = group_gaps(group, timed) if group else {}
        if self.R:
            self.rrect(0, 0, W - 1, H - 1, self.R, fill=HDR_BG)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, fill=HDR_BG, outline="")
        capw = int(self.cw * 21)
        cy = H // 2
        fnt, fb = self.font, self.bold
        items = []
        for i, car in enumerate(group):
            ahead_txt = gaps[car["key"]][0] if i > 0 else ("ЛИДЕР" if timed else f"{car.get('laps', 0)} кр.")
            has_incident = car["key"] in incidents
            pos_color = "#10141a" if has_incident else ACCENT if i == 0 else FG
            seg = [("bar", 5, class_color(car["cls"]), None),
                   ("yellow_pos" if has_incident else "t", fb.measure(f"{i + 1}") + 8, pos_color, (f"{i + 1}", fb)),
                   ("t", fb.measure(car["driver"].upper()[:14]) + 12, FG, (car["driver"].upper()[:14], fb if car["player"] else fnt)),
                   ("t", fnt.measure(ahead_txt) + 4, ACCENT if car["player"] else DIM, (ahead_txt, fnt))]
            if "num" in self.x_of:
                number = "#" + (car["number"] or "-")
                seg.insert(2, ("t", fnt.measure(number) + 10, DIM, (number, fnt)))
            tag, mark = tags.get(car["key"], ("", None))
            if tag:
                font = self.tagf if mark else self.chipf
                seg.insert(-1, ("tag_icon" if mark else "tag", font.measure(tag) + (8 if mark else 14),
                                mark or ACCENT, (tag, font)))
            items.append((car, seg, sum(w for _, w, *_ in seg) + int(self.cw * 4)))
        if items:
            total = sum(w for _, _, w in items)
            off = (time.time() * float(self.cfg.get("ticker_speed", 70))) % max(1, total)
            x = capw - off
            rounds = 0
            while x < W and rounds < 400:
                for car, seg, wd in items:
                    if x + wd >= capw and x < W - 12:
                        if car["player"]:
                            c.create_rectangle(max(capw, x - 4), 4, min(W - 12, x + wd - int(self.cw * 3)), H - 5, fill=ME_BG, outline=ME_EDGE)
                        xx = x
                        for kind, w, col, payload in seg:
                            if kind == "bar":
                                if xx >= capw and xx + w <= W - 12:
                                    c.create_rectangle(xx, 6, xx + 4, H - 7, fill=col, outline="")
                            elif xx >= capw and xx + w <= W - 12:
                                if kind == "yellow_pos":
                                    self.rrect(xx, 5, xx + w - 2, H - 6, 4, fill=INCIDENT_YELLOW)
                                    c.create_text(xx + (w - 2) / 2, cy, text=payload[0], fill=col, font=payload[1])
                                elif kind in ("tag", "tag_icon"):
                                    if kind == "tag":
                                        self.rrect(xx, 5, xx + w - 4, H - 6, 4, outline=col)
                                    c.create_text(xx + (w - 4) / 2, cy, text=payload[0], fill=col, font=payload[1])
                                else:
                                    c.create_text(xx, cy, text=payload[0], fill=col, anchor="w", font=payload[1])
                            xx += w
                    x += wd
                    if x >= W:
                        break
                rounds += 1
        # левая и правая «шторки» закрывают края строки
        if self.R:
            self.rrect(0, 0, capw, H - 1, self.R, fill=HDR_BG)
            c.create_rectangle(self.R, 0, capw, H - 1, fill=HDR_BG, outline="")
            self.rrect(W - 14 - self.R, 0, W - 1, H - 1, self.R, fill=HDR_BG)
            c.create_rectangle(W - 14 - self.R, 0, W - 1 - self.R, H - 1, fill=HDR_BG, outline="")
        else:
            c.create_rectangle(0, 0, capw, H - 1, fill=HDR_BG, outline="")
            c.create_rectangle(W - 14, 0, W - 1, H - 1, fill=HDR_BG, outline="")
        c.create_rectangle(capw - 1, 4, capw, H - 5, fill=ACCENT, outline="")
        pos_txt = f"P{[x['key'] for x in group].index(me['key']) + 1}/{len(group)}" if me and group else ("ЖДУ ИГРУ" if not ok else "—")
        c.create_text(12, cy, text=pos_txt, fill=FG, anchor="w", font=self.bold)
        if frame:
            gn = game_now()
            now = gn if gn is not None else frame["elapsed"]
            end = frame["end_et"]
            if 0 < frame["max_laps"] < 100_000:
                lead = max((x["laps"] for x in cars), default=0)
                timer = f"{min(lead + 1, frame['max_laps'])}/{frame['max_laps']}"
            elif 0 < end < 1e7:
                timer = fmt_hms(min(end, end - now))
            else:
                timer = fmt_hms(now)
            c.create_text(capw - 10, cy, text=timer, fill=ACCENT, anchor="e", font=self.small)
        if self.R:
            self.rrect(0, 0, W - 1, H - 1, self.R, outline=BORDER)
        else:
            c.create_rectangle(0, 0, W - 1, H - 1, outline=BORDER)

    def tick(self):
        t_busy = time.perf_counter()
        stage = "телеметрия"
        try:
            with lock:
                ver, frame = state["ver"], state["frame"]
                ok_, ts_ = state["ok"], state["frame_ts"]
            if race_log:
                race_log.tick(frame, ok_, time.time()-ts_ if ts_ else 999, self.radio, self.cfg)
            self.update_visibility(None if (frame is None or (not ok_ and time.time() - ts_ > 6.0)) else frame)   # скрытие/появление проверяем на каждом тике
            if frame and ok_ and frame.get("game")=="iracing" and not frame.get("teammate_driving"):
                driver = next((car for car in frame.get("cars",()) if car.get("player")),None)
                event = (frame.get("session_start"),frame.get("scoring_event"))
                if driver and event != getattr(self,"_ir_tread_event",None):
                    self._ir_tread_event = event
                    try:
                        self.ir_tread.update(frame,driver)
                    except (ValueError,TypeError,IndexError,OverflowError):
                        self.ir_tread.available = False
            advisor = self.radio.tyre_advisor
            if not frame or not ok_ or time.time()-ts_>=1.5:
                advisor.report = None
            elif ver!=getattr(self,"_wear_ver",None):
                self._wear_ver = ver
                try:
                    wear_tracker.update(frame)
                    me = next((c for c in frame["cars"] if c.get("player")),None)
                    ir = frame.get("game")=="iracing"
                    plan = self.radio.contact.plan or self.radio.plan.plan or {}
                    n = self.cfg.get("live_samples",5)
                    advisor.update(frame,me,wear_tracker.per_lap(n if n in intel.WINDOWS else 5),
                                   len(wear_tracker.hist),self.ir_tread.estimate() if ir else None,
                                   getattr(self.ir_tread,"changed",()) if ir else (),
                                   plan.get("minimum",10),self.cfg.get("live_extra",False))
                except (KeyError,ValueError,TypeError,IndexError,OverflowError,AttributeError) as exc:
                    advisor.report = None
                    if race_log:
                        race_log.error("шин",exc)
                    if not getattr(self,"_wear_error",False):
                        print("Tyre advisor:",repr(exc))
                        self._wear_error = True
            live = frame if ok_ and time.time()-ts_<1.5 else None
            try:
                wall = time.time()
                if wall>=self.endurance.next_poll:
                    estimate = self.ir_tread.estimate() if live and live.get("game")=="iracing" and not live.get("teammate_driving") else None
                    self.endurance.update(live,wall,estimate)
            except (OSError,ValueError,TypeError,IndexError,KeyError,OverflowError,AttributeError) as exc:
                if race_log:
                    race_log.error("Эндуранс",exc)
            if self.cfg.get("radio_enabled") or self.radio.session is not None:
                try:
                    valid = frame if ok_ and time.time() - ts_ < 1.5 else None
                    same = valid and recorder.sid==recording_key(valid)
                    self.radio.recording = recorder.data if same and self.cfg.get("stats",True) else None
                    self.radio.pilot = getattr(self.live_engineer,"pilot",None) if same else None
                    self.radio.race_intel = self.intel
                    if (valid and valid.get("kind")=="RACE" and not valid.get("teammate_driving")
                            and self.cfg.get("radio_enabled") and self.cfg.get("radio_cat_rivals",True)
                            and time.monotonic()>=getattr(self,"_rival_check",0)):
                        self._rival_check = time.monotonic()+1
                        driver = next((c for c in valid.get("cars",()) if c.get("player")),None)
                        if driver:
                            self.live_engineer.plan_for(valid,driver)
                            self.intel.pilot = getattr(self.live_engineer,"pilot",None) or {}
                    self.radio.practice_reference = (self.ir_tread.reference if valid and valid.get("game")=="iracing"
                                                     and getattr(self.ir_tread,"available",False) else None)
                    self.radio.tick(self.cfg, valid, fuel_calc, time.monotonic())
                    if self.cfg.get("radio_enabled") and valid:
                        self.radio_enabled.update_contact(valid, time.monotonic())
                        self.endurance.announce(self.radio,self.cfg,valid,time.monotonic())
                except Exception as exc:
                    if race_log:
                        race_log.error("рации",exc)
                    if not getattr(self, "_radio_error", False):
                        self._radio_error = True
                        print("Team Radio:", repr(exc))
            if frame:
                fuel_calc.update(frame)
                try:
                    delta_tracker.update(frame, self.cfg.get("delta_ref", "best"))
                    _gn = game_now()
                    micro_tracker.update(frame, _gn if _gn is not None else frame["elapsed"])
                    brake_tracker.update(frame)
                    stint_tracker.update(frame)
                    lap_log.update(frame)
                    if self.cfg.get("live_engineer") or self.cfg.get("radio_enabled") or (self.cfg.get("standings", True) and self.stand_mode() != "ticker"
                            and (self.cfg.get("st_pit_exit") or any(settings.column_mode(self.cfg, k) != "off"
                                                                  for k in settings.PACE_COLUMNS))):
                        self.intel.update(frame, self.cfg)
                    pit_log.update(frame)
                    gap_tracker.update(frame)
                    alert_engine.update(frame, self.cfg)
                    if frame.get("game") in ("lmu", "rf2"):
                        aero_tracker.update(frame)
                        if self.cfg.get("aero", False):
                            aero_tracker.log_diagnostics(frame)
                except Exception as e:
                    if race_log:
                        race_log.error("расчётов",e)
                    if not getattr(self, "_aux_err", False):
                        self._aux_err = True
                        print("Доп. панели: ошибка:", repr(e))
                try:
                    recorder.voice_pack = self.cfg.get("radio_pack","pizdabol")
                    recorder.confirmed_plan = recorder.forecast_values = recorder.tyre_check = None
                    recorder.contact = None
                    if frame.get("kind")=="RACE" and self.cfg.get("stats",True):
                        session = intel.session_key(frame)
                        check = getattr(advisor,"validation",None)
                        if check and check.get("session")==session:
                            recorder.tyre_check = check
                        if self.radio.session and self.radio.session[:4]==session:
                            q = self.radio.contact
                            recorder.contact = q
                            recorder.forecast_values = getattr(q,"fuel",None)
                            recorder.confirmed_plan = q.auto if (q.plan or {}).get("auto") else q.plan
                        key = getattr(self.live_engineer,"plan_key",None)
                        if not recorder.confirmed_plan and key and key[0]==session:
                            recorder.confirmed_plan = self.live_engineer.active
                    recorder.update(frame, self.cfg.get("stats", True))
                    if self.cfg.get("stats",True) and recorder.data and recorder.data.pop("_save_feedback",False):
                        recorder.save()
                    trainer = self.radio.coach
                    if trainer.notes or trainer.dirty:
                        if (self.cfg.get("stats",True) and recorder.data and frame.get("kind") in ("TEST","PRACTICE")
                                and recorder.sid==recording_key(frame)):
                            recorder.data.setdefault("pilot_turns",[]).extend(trainer.notes)
                            recorder.data["training_tasks"] = trainer.result_rows()
                            recorder.save()
                        trainer.notes.clear()
                        trainer.dirty = False
                except Exception as e:                   # статистика не должна мешать отрисовке
                    if race_log:
                        race_log.error("записи заезда",e)
                    if not recorder.error_shown:
                        recorder.error_shown = True
                        print("Статистика: ошибка записи:", repr(e))
            self.poll_cmd()
            for w in self.subs:
                if getattr(w, "NATIVE_PANEL", 0) and (not self.cfg.get(w.ON, True) or self.hid(w.ON)):
                    w.stop_native_panel()
                if self.cfg.get(w.ON, True):
                    # Дельта и окна с OWN_ALPHA сами управляют видимостью.
                    if w.ON != "delta" and not getattr(w, "OWN_ALPHA", False) and self.hid(w.ON):
                        w._sig = None
                        continue
                    stage = w.ON
                    w.tick(frame, ver)
            stage = "раскладка"
            self.check_layout(frame)
            self.check_screen()
            stage = "стендинг"
            if self.cfg.get("standings", True) and not self.hid("standings"):
                gn = game_now()
                fast = 60 if self.stand_mode() == "ticker" else 5
                sig = (0 if fast < 60 else ver // 6, int(gn) if gn is not None else 0, int(time.time() * fast), self.locked,
                       self.cfg["rows"], self.cfg["font"], self.cfg.get("class_only", False))
                if sig != self._sig:
                    self._sig = sig
                    self.draw()
                if self._fresh:
                    self._fresh = False
                    self.stretch_stand(True)
            else:
                self._sig = None
            # A locked HUD only needs one cleanup when leaving edit mode.
            if not self.locked or not getattr(self,"_decor_clean",False):
                self.decorate()
                self._decor_clean = self.locked
            self.update_move_panel()
        except Exception as e:                   # оверлей не должен падать из-за одной кривой записи
            if race_log:
                race_log.error(stage,e)
            if SELFTEST is not None and len(SELFTEST) < 8:
                import traceback
                _t = traceback.format_exc(limit=-3).strip()
                if _t not in SELFTEST:
                    SELFTEST.append(_t)
            self.canvas.delete("all")
            self.canvas.create_text(10, 10, text=f"Ошибка отрисовки: {e}", fill=RED, anchor="nw")
        if self.perf is not None:
            self.perf.tick(time.perf_counter() - t_busy)
        self._next_frame, delay = next_frame_delay(getattr(self, "_next_frame", None), t_busy, time.perf_counter())
        self.root.after(delay, self.tick)


# =========================================================================
# 5. Демо и запуск
# =========================================================================
SELFTEST = None                                   # список ошибок, пока идёт самопроверка (--selftest)


def make_demo_source(game="lmu"):
    t0 = time.monotonic()
    WARP, LEN = 10.0, 13626.0                         # в демо круг проезжается за ~20 секунд

    def shape(u):
        a = 2 * math.pi * u
        return (900 * math.cos(a) + 260 * math.cos(2 * a + 0.7) + 130 * math.sin(3 * a),
                520 * math.sin(a) + 190 * math.sin(2 * a) + 60 * math.cos(3 * a))
    raw_len = sum(math.hypot(*(b[i] - a[i] for i in (0, 1))) for a, b in
                  ((shape(i / 2000), shape((i + 1) / 2000)) for i in range(2000)))
    scale = LEN / raw_len
    world = lambda u: (shape(u % 1.0)[0] * scale, shape(u % 1.0)[1] * scale)
    names = [("HYPERCAR", "Ferrari 499P #50", "A. FUOCO"), ("HYPERCAR", "Toyota GR010 #8", "S. BUEMI"),
             ("HYPERCAR", "Porsche 963 #6", "K. ESTRE"), ("HYPERCAR", "Cadillac V-Series.R #12", "A. LYNN"),
             ("LMP2", "Oreca 07 #22", "F. ALBUQUERQUE"), ("LMP2", "Oreca 07 #28", "J. ALOMAR"),
             ("LMP2", "Oreca 07 #35", "P. KUBICA"),
             ("LMGT3", "Ferrari 296 GT3 #57", "VLADIMIR ZINOVIEV"), ("LMGT3", "Porsche 911 GT3 R #92", "R. LIETZ"),
             ("LMGT3", "BMW M4 GT3 #31", "D. HARPER"), ("LMGT3", "Corvette Z06 GT3.R #33", "N. CATSBURG"),
             ("LMGT3", "McLaren 720S GT3 #59", "N. MOLLER"), ("LMGT3", "Lexus RC F GT3 #87", "J. LOPEZ"),
             ("LMGT3", "Mercedes AMG GT3 #79", "M. CRESSONI")]

    def _demo_ori(world, f):
        import math as _mm
        (x0, z0), (x1, z1) = world(f), world(f + 0.0005)
        n = _mm.hypot(x1 - x0, z1 - z0) or 1.0
        fx, fz = (x1 - x0) / n, (z1 - z0) / n
        return (fz, -fx, fx, fz)                         # как в игре: первая ось вправо, третья вперёд

    def source():
        e = time.monotonic() - t0
        cars = []
        kb = int(e // 22)                                      # каждые ~22 с кто-то из пелотона обновляет лучший круг гонки
        rec = {}
        for kk in range(1, kb + 1):
            rec[(kk * 5) % len(names)] = 95.6 - 0.3 * kk
        for i, (cls, veh, drv) in enumerate(names):
            lap = 96.0 + i * 0.35
            dist_i = e * WARP * (60.0 + i * 0.08) + i * 330.0
            lat_i = 0.0
            if i in (6, 8, 9):                                  # для демонстрации радара: три машины рядом с игроком
                dist_i = e * WARP * (60.0 + 7 * 0.08) + 7 * 330.0
                dist_i += {6: -(26.0 + 22.0 * math.sin(e * 0.7)), 8: 4.0 * math.sin(e * 0.5 + 1.0),
                           9: 18.0 + 22.0 * math.sin(e * 0.4)}[i]
                lat_i = {6: 0.0, 8: 3.4 * math.sin(e * 0.3) , 9: -2.0}[i]
            ori_i = _demo_ori(world, (dist_i % LEN) / LEN)
            px_i, pz_i = world((dist_i % LEN) / LEN)
            px_i, pz_i = px_i - lat_i * ori_i[0], pz_i - lat_i * ori_i[1]
            cars.append({
                "key": i + 1, "driver": drv, "vehicle": veh, "model": veh.split(" #")[0],
                "irating": 900 + (i * 733) % 5200, "lic": ("A 4.12", "B 3.40", "C 2.75", "R 0.95")[i % 4],
                "lic_col": ("0x0153db", "0x00c702", "0xfeec04", "0xfc0706")[i % 4],
                "number": veh.split("#")[1], "cls": cls, "laps": int(dist_i // LEN) + 20 - i // 3, "finish": 0,
                "best": rec.get(i, lap + 0.2), "last": lap + (0.0 if i % 3 == 0 else 0.7), "place": i + 1,
                "player": drv.startswith("VLADIMIR"), "in_pits": i == 10 and int(e) % 40 > 30,
                "garage": False, "pit_state": 3 if (i == 10 and int(e) % 40 > 30) else 0,
                "pitstops": i % 3, "penalties": 1 if i == 5 else 0,
                "gap_next": 1.2 + i * 0.1, "laps_next": 0, "gap_leader": i * 4.7 + (e % 5) * 0.01,
                "laps_leader": 1 if i == 13 else 0, "front": "Medium", "rear": "Hard" if i % 4 == 0 else "Medium",
                "fuel": max(5.0, 85.0 - e * 0.12 - i), "fuel_cap": 90.0,
                "ve": 0.0 if game in ("rf2", "iracing") else max(0.04, 1.0 - (e * 0.004 + i * 0.03) % 1.0),
                "fuel_fraction": 200, "speed": 50.0, "has_tel": True,
                "wheels": [{"temp": 82 + 14 * math.sin(e * 0.3 + k) + (i % 3) * 3, "press": 168.0 + k * 2.5, "wear": max(0.05, 0.96 - e * 0.002 - 0.01 * k),
                            "brake": 480 + 380 * (0.5 + 0.5 * math.sin(e * 0.9 + k))} for k in range(4)],
                "lap_dist": dist_i % LEN, "est_lap": lap, "pos": (px_i, pz_i),
                "sector": (lambda f: 1 if f < 0.31 else 2 if f < 0.67 else 0)((dist_i % LEN) / LEN),
                "ori": ori_i})
        import math as _m
        phase = e * 1.1
        thr = max(0.0, min(1.0, 0.55 + 0.7 * _m.sin(phase)))
        brk = max(0.0, min(1.0, -0.2 - 1.1 * _m.sin(phase + 0.5)))
        player = next(c for c in cars if c["player"])
        for i, wheel in enumerate(player["wheels"]):
            temp = wheel["temp"]
            side = 1 if i % 2 == 0 else -1
            wheel["temps"] = (temp - 5 * side, temp, temp + 5 * side)
        player["speed"] = 22.0 + 28.0 * (0.5 + 0.5 * _m.sin(phase - 0.6))
        inputs = {"limiter": 44 <= e % 60 < 56, "rpm": 9000 + 6500 * (0.5 + 0.5 * _m.sin(e * 1.3)), "max_rpm": 15500.0,
                  "gear": 1 + int(4 * (0.5 + 0.5 * _m.sin(e * 0.5))), "thr": thr, "brk": brk,
                  "clu": 0.0, "steer": 0.7 * _m.sin(e * 0.9), "range": 540.0, "abs": brk > 0.75,
                  "water": 88.0 + 6.0 * _m.sin(e * 0.2), "oil": 104.0 + 9.0 * _m.sin(e * 0.15)}
        me = next(c for c in cars if c["player"])
        cyc = e % 40.0                                   # демо старта: формирующий круг, 5 красных, зелёный
        ph, sl = (3, 0) if cyc < 6 else (4, int(cyc - 6) + 1) if cyc < 11 else (5, 0)
        if cyc < 11:
            me["speed"] = 0.0
        if e % 60 >= 40:                                 # демо пит-лейна: красный -> зелёный (лимитер) -> красный
            me["in_pits"] = True
            me["speed"] = 22.0
        return {"inputs": inputs, "player_pos": me["pos"], "player_lap": me["laps"], "track": "DEMO TRACK",
                "session_type": 10, "kind": "RACE", "label": "RACE",
                "elapsed": 3600 + e, "end_et": 3600 + 1800.0, "max_laps": 0, "game_phase": ph, "yellow": 0,
                "start_light": sl, "red_lights": 5, "wet": 0.18 + 0.15 * _m.sin(e * 0.1), "player_name": "VLADIMIR ZINOVIEV", "air": 19.0, "track_temp": 31.0,
                "wind": (3.5 * _m.cos(e * 0.05), 2.2 * _m.sin(e * 0.05)),
                "rain": 0.04 + 0.03 * _m.sin(e * 0.2), "track_len": 13626.0, "options_location": 3, "game": game, "in_realtime": True, "session_start": 1, "scoring_event": int(e * 2),
                "player_elapsed": 3600 + e, "cars": cars, "aero_demo": game in ("rf2", "lmu")}
    return source


def diagnose(game="auto"):
    print(f"разделы памяти: {MAPPING_NAME} (LMU), {RF2_SCORING_NAME} + {RF2_TELEMETRY_NAME} (rFactor 2)")
    reader = AutoReader(game)
    try:
        f = reader.read()
    except SharedMemoryError as e:
        print("статус: НЕТ ДАННЫХ -", e)
        return 1
    print("игра:", GAME_NAMES.get(f["game"], "Le Mans Ultimate"))
    if f.get("layout"):
        print("раскладка:", f["layout"])
    inp = f.get("inputs")
    print("ввод игрока:", "не прочитан (нет телеметрии игрока)" if not inp else
          f"передача {inp['gear']}, газ {inp['thr'] * 100:.0f}%, тормоз {inp['brk'] * 100:.0f}%, "
          f"сцепление {inp['clu'] * 100:.0f}%, руль {inp['steer'] * 100:+.0f}% (диапазон {inp['range']:.0f}°)")
    if f.get("wheel_dbg"):
        wb, ww, wt, wp = f["wheel_dbg"]
        me = next((c for c in f["cars"] if c["player"]), None)
        print(f"колёса игрока: смещение {wb}, износ(FL)={ww!r}, температура(FL)={wt!r}, давление(FL)={wp!r}, "
              f"прочитано={'да' if me and me.get('wheels') else 'НЕТ'}")
    me_ = next((c for c in f["cars"] if c["player"]), None)
    if me_ is not None and "control" in me_:
        print("кто управляет вашей машиной:", {0: "вы (локальный игрок)", 1: "ИИ (бот)", 2: "удалённый игрок", 3: "повтор"}.get(me_["control"], me_["control"]))
    if f.get("tel_count") is not None:
        print(f"телеметрия есть у {f['tel_count']} из {len(f['cars'])} машин")
    print(f"трасса: {f['track']!r}  сессия: {f['label']}  время: {f['elapsed']:.1f} с  конец: {f['end_et']:.1f}")
    print(f"воздух {f['air']:.1f}°  трасса {f['track_temp']:.1f}°  options_location={f['options_location']}")
    from collections import Counter
    print("всего машин в сессии:", len(f["cars"]), "| по классам:",
          ", ".join(f"{k} x{v}" for k, v in Counter(c["cls"] for c in f["cars"]).items()) or "-")
    for c in order_cars(f["cars"], f["kind"] in TIMED_KINDS):
        print(f"  P{c['place']:>3} {c['cls']:<9} #{c['number'] or '?':<3} {c['driver']:<24} круги={c['laps']:<3} "
              f"лучший={c['best']:7.3f} VE={c['ve'] * 100:5.1f}% топливо={c['fuel']:5.1f} "
              f"шины={tyre_text(c) or '-'} гараж={int(c['garage'])} игрок={int(c['player'])} "
              f"| бак {c['fuel']:6.2f}/{c['fuel_cap']:6.2f} л, скорость {c['speed'] * 3.6:5.0f} км/ч, "
              f"телем.={'да' if c['has_tel'] else 'нет'} пит-стопов={c['pitstops']}")
    return 0


def fine_timer():
    """Windows по умолчанию тикает таймерами раз в ~15.6 мс, и after(16) превращается в ~31 мс, то есть в 30 кадров/с.
    timeBeginPeriod(1) делает таймеры точными (1 мс) — без него 60 кадров/с не получить."""
    if os.name != "nt":
        return False
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
        return True
    except Exception:                                    # noqa: BLE001
        return False


def tune_process():
    """Лаги в долгой сессии: (1) главный поток tkinter на каждом вызове рисования отдаёт GIL и ждёт его обратно — при интервале
    переключения 5 мс любой фоновый поток (чтение игры) растягивает кадр; (2) сборщик мусора на частых мелких порогах
    будит себя постоянно; (3) Windows 11 сама переводит «фоновые» процессы в экономный режим (EcoQoS) — оверлей не должен."""
    try:
        sys.setswitchinterval(0.001)
    except Exception:                                    # noqa: BLE001
        pass
    try:
        import gc
        gc.collect()
        gc.freeze()                                      # всё созданное при запуске в сборщик не попадает
        gc.set_threshold(20000, 20, 20)
    except Exception:                                    # noqa: BLE001
        pass
    if os.name != "nt":
        return
    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        h = k32.GetCurrentProcess()

        class THROTTLE(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]
        t = THROTTLE(1, 1, 0)                            # PROCESS_POWER_THROTTLING_EXECUTION_SPEED: управляю сам, экономный режим выключен
        k32.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        k32.SetProcessInformation(h, 4, ctypes.byref(t), ctypes.sizeof(t))        # ProcessPowerThrottling
        t2 = THROTTLE(1, 4, 0)                           # PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION: таймер 1 мс не сбрасывать
        k32.SetProcessInformation(h, 4, ctypes.byref(t2), ctypes.sizeof(t2))
        k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k32.SetPriorityClass(h, 0x00008000)              # ABOVE_NORMAL: игра, занимающая все ядра, не должна душить оверлей
    except Exception:                                    # noqa: BLE001
        pass


def main():
    fine_timer()
    tune_process()
    ap = argparse.ArgumentParser(description="LMU standings overlay")
    ap.add_argument("--config", help="файл профиля настроек (по умолчанию yassno_overlay.json рядом со скриптом)")
    ap.add_argument("--rows", type=int)
    ap.add_argument("--font", type=int)
    ap.add_argument("--alpha", type=float)
    ap.add_argument("--hz", type=float, default=60.0, help="как часто читать память игры (по умолчанию 60)")
    ap.add_argument("--game", choices=["auto", "lmu", "rf2", "iracing"], default="auto", help="какую игру читать")
    ap.add_argument("--logos", help="папка с логотипами марок (png)")
    ap.add_argument("--unlock", action="store_true", help="запустить в режиме перемещения")
    ap.add_argument("--demo", action="store_true", help="тестовая гонка без игры")
    ap.add_argument("--profile", action="store_true", help="замер скорости: время кадра по окнам, отчёт в logs/perf-<игра>.log")
    ap.add_argument("--selftest", action="store_true", help="самопроверка: демо со всеми панелями, отчёт в консоль")
    ap.add_argument("--theme", choices=("dark", "light"), help="тема оверлеев (для самопроверки)")
    ap.add_argument("--diagnose", action="store_true", help="напечатать, что видно в памяти игры")
    a = ap.parse_args()
    if a.diagnose:
        sys.exit(diagnose(a.game))
    global CFG_PATH, SELFTEST
    if a.selftest:
        import tempfile
        a.demo = True
        SELFTEST = []
        a.config = os.path.join(tempfile.mkdtemp(prefix="yassno_selftest_"), "selftest.json")
    if a.config:
        CFG_PATH = os.path.abspath(a.config)
        os.makedirs(os.path.dirname(CFG_PATH), exist_ok=True)

    cfg = {"x": 20, "y": 20, "rows": 12, "font": 13, "alpha": 0.94, "locked": True,
           "hide_garage": True, "class_only": False, "hide_cols": []}
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("ver") != CFG_VERSION:
            if saved.get("ver", 0) < 3:
                for k in ("font", "rows"):
                    saved.pop(k, None)           # новые значения по умолчанию для новой версии
            saved["class_only"] = False          # с версии 4 по умолчанию показываем все машины
        cfg.update(saved)
    except (OSError, ValueError):
        pass
    cfg["ver"] = CFG_VERSION
    if a.theme:
        cfg["theme_mode"] = a.theme
        if a.theme == "light":
            cfg["theme"] = {"accent": "#b7791f", "text": "#1b1f26", "dim": "#5d6673", "panel": "#e3e6ea",
                            "background": "#f2f4f6", "border": "#b9c0c9", "me": "#2b7de0"}
    if a.selftest:
        for k in ELEMENTS:
            cfg[k] = True
    apply_theme(cfg.get("theme"), cfg.get("win_style", "classic"), cfg.get("theme_mode", "dark"))
    for k in ("rows", "font", "alpha"):
        if getattr(a, k) is not None:
            cfg[k] = getattr(a, k)
    if a.unlock:
        cfg["locked"] = False

    logo_dir = find_logo_dir(a.logos)
    print("Игра:", {"auto": "определяется сама (LMU, rFactor 2 или iRacing)", "lmu": "Le Mans Ultimate", "rf2": "rFactor 2", "iracing": "iRacing"}[a.game])
    print("Оверлей запущен.  Ctrl+Shift+L — режим перемещения,  Ctrl+Shift+R — вернуть окна на экран,  Ctrl+Shift+Q — выход.")
    print("Логотипы марок:", logo_dir or "не найдены (положите папку logos рядом со скриптом)")
    print("Это окно не закрывайте, пока пользуетесь оверлеем.")
    stop = threading.Event()
    threading.Thread(target=poller, args=(stop, a.hz, make_demo_source(a.game if a.game in ("rf2", "iracing") else "lmu") if a.demo else None, a.game),
                     daemon=True).start()
    if not a.selftest and not single_instance():
        print("Оверлей уже запущен (второй экземпляр рисовал бы окна поверх первого — отсюда «двоение» и мерцание). Закрываюсь.")
        sys.exit(1)
    global PROFILE, PROFILE_GAME
    PROFILE, PROFILE_GAME = bool(a.profile), a.game
    global race_log
    if not a.selftest and not a.demo:
        try:
            race_log = radio.journal = RaceLog(a.game, os.path.join(HERE, "logs"))
        except (RuntimeError, OSError):
            pass
    ov = Overlay(cfg, logo_dir)
    try:
        sw, sh = ov.root.winfo_screenwidth(), ov.root.winfo_screenheight()
        print(f"Экран {sw}x{sh}. Окна: таблица ({cfg['x']},{cfg['y']}), релатив ({cfg['rel_x']},{cfg['rel_y']}), "
              f"ввод ({cfg['ped_x']},{cfg['ped_y']}), карта ({cfg['map_x']},{cfg['map_y']}).")
    except Exception:
        pass
    if a.selftest:
        def _err(*e):
            import traceback
            _t = "".join(traceback.format_exception(*e)[-3:]).strip()
            if len(SELFTEST) < 8 and _t not in SELFTEST:
                SELFTEST.append(_t)
        ov.root.report_callback_exception = _err

        def _finish():
            n = sum(1 for w in ov.subs if ov.cfg.get(w.ON, True))
            if SELFTEST:
                print(f"SELFTEST FAIL: ошибок {len(SELFTEST)}")
                for e in SELFTEST[:4]:
                    print("---\n" + e)
            else:
                print(f"SELFTEST OK: панелей {n + 1}, ошибок нет")
            sys.stdout.flush()
            os._exit(1 if SELFTEST else 0)
        def _views(i=0):                                    # перебираем виды спидометра
            vs = SpeedoWindow.VIEWS
            ov.cfg["speedo_view"] = vs[i % len(vs)]
            try:
                ov.speedo.build()
            except Exception:
                import traceback
                SELFTEST.append(traceback.format_exc(limit=-3).strip())
            if i < len(vs) * 2:
                ov.root.after(350, lambda: _views(i + 1))
        def _snap():                                        # магнит: возле края экрана окно должно прилипнуть
            try:
                ov.root.update_idletasks()
                x, _y = ov.snap_pos(ov.ped.top, 5, 300)
                if x != 0:
                    SELFTEST.append("магнит окон: ожидали x=0, получили %s" % x)
                far = ov.snap_pos(ov.ped.top, 400, 300)
                ox = ov.root.winfo_x() + ov.root.winfo_width()
                near = ov.snap_pos(ov.ped.top, ox + 6, 300)[0]
                # рядом с краем окна магнит обязан сработать; к какой именно линии — зависит от раскладки (рядом может быть
                # край другого окна ближе), поэтому проверяем сам факт прилипания, а не точную координату
                if near == ox + 6:
                    SELFTEST.append("магнит окон: к соседнему окну не прилип (%s, край окна на %s)" % (near, ox))
            except Exception:
                import traceback
                SELFTEST.append(traceback.format_exc(limit=-3).strip())
        def _grid():                                        # сетка и направляющие
            try:
                ov.cfg["snap_grid"] = 20
                got = [ov.snap_pos(ov.ped.top, 100 + 31 * i, 100 + 23 * i) for i in range(1, 40)]
                if not any(gx % 20 == 0 and gy % 20 == 0 for gx, gy in got):
                    SELFTEST.append("сетка 20 px: не округляет (%s)" % got[:4])
                ov.cfg["snap_grid"] = 0
                ov.show_guides(300, 300)
                ov.root.update()
                ov.hide_guides()
                ov.cfg["snap_grid"] = 0
                ov.screen_sig = "тест"                      # смена набора экранов на лету должна вернуть настоящую подпись
                ov._scr_next = 0
                ov.check_screen()
                if ov.screen_sig == "тест":
                    SELFTEST.append("смена экранов на лету не обработана")
            except Exception:
                import traceback
                SELFTEST.append(traceback.format_exc(limit=-3).strip())
        def _laps():                                        # журнал кругов: подкладываем круги и просим перерисовку
            lap_log.laps = [{"n": 10 + i, "t": 136.9 + (0.3, -0.2, 0.5, 0.1, -0.4, 0.2, 0.6)[i], "pit": i == 3,
                             "temp": 23.4 if i != 5 else None} for i in range(7)]
            lap_log.game_best = 136.4
            for cfgv in ({"laplog_count": 3}, {"laplog_ref": "best", "laplog_newest": False}, {"laplog_delta": False, "laplog_temp": False, "laplog_best": False}, {"laplog_count": 9}):
                ov.cfg.update(cfgv)
                try:
                    ov.laplog.build()
                    ov.laplog.draw(None)
                except Exception:
                    import traceback
                    SELFTEST.append(traceback.format_exc(limit=-3).strip())
        def _shot():                                        # YASSNO_SHOT=папка — сохранить снимок журнала кругов (для проверки глазами)
            d = os.environ.get("YASSNO_SHOT")
            if d:
                ov.cfg.update(laplog_count=5, laplog_ref="prev", laplog_newest=True, laplog_delta=True, laplog_temp=True, laplog_best=True)
                ov.laplog.build()
                ov.laplog.draw(None)
                ov.root.update()
                os.system("import -window %d %s/laplog.png" % (ov.laplog.top.winfo_id(), d))
                try:                                        # карта с номерами поворотов (полный вид)
                    ov.cfg.update(map_mode="full", map_turns=True)
                    with mapper.lock:                       # для снимка подставляем готовую петлю с несколькими поворотами
                        mapper.loop = [(500 * math.cos(t) + 130 * math.cos(3 * t + .4), 330 * math.sin(t) + 90 * math.sin(2 * t))
                                       for t in (2 * math.pi * i / 400 for i in range(400))]
                        mapper.laps, mapper.status = mapper.MAX_LAPS, "ready"
                    brake_tracker.points = [(mapper.loop[i][0], mapper.loop[i][1], 0.0) for i in (30, 120, 200, 310)]
                    ov.map.build()
                    ov.map.draw(state["frame"])
                    ov.map.top.geometry("+1300+300")
                    ov.map.top.lift()
                    ov.root.update()
                    os.system("import -window %d %s/map.png" % (ov.map.top.winfo_id(), d))
                except Exception:
                    pass
        ov.root.after(800, _views)
        ov.root.after(1350, _shot)
        ov.root.after(1200, _laps)
        ov.root.after(1500, _snap)
        ov.root.after(1700, _grid)
        ov.root.after(3000, ov.toggle_lock)                 # вторая половина проверки — режим перемещения
        ov.root.after(6500, _finish)
    try:
        ov.root.mainloop()
    finally:
        stop.set()
        if race_log:
            race_log.close()
            race_log = radio.journal = None


if __name__ == "__main__":
    main()

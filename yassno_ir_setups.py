"""iRacing setup discovery and installation using public, authorized sources."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
import json
import os
import re
import struct
import unicodedata
import urllib.parse
import urllib.request

from yassno_setup_sources import PARC, parc_query, get_json, get_text, UUID

HERE = Path(__file__).resolve().parent
GARAGE = "https://garage61.net/app"
MAJORS = "https://majorsgarage.com/search"
SOLOX = "https://solox.gg/iracing-car-setup-archive/"
RACEPAL = "https://www.racepal.live/setups/"
SOURCE_LABELS = {"local": "Уже в папке машины", "parc": "Parc Ferme", "garage": "Garage 61",
                 "majors": "Majors Garage · Baseline+", "solox": "SOLOX", "racepal": "RacePal",
                 "dav": "Open Source Setups · NASCAR", "tj": "GitHub · tjhayasaka"}
SOURCE_LINKS = {"Garage 61": GARAGE, "Majors Garage": MAJORS, "Parc Ferme": PARC + "/setups/iracing",
                "SOLOX": SOLOX, "RacePal": RACEPAL, "Open Source Setups": "https://opensourcesetups.x10.mx/",
                "GitHub · tjhayasaka": "https://github.com/tjhayasaka/tjh-iracing-setups"}
SOURCE_HINTS = {"Garage 61": "Вход и синхронизация через Garage 61 Agent", "Majors Garage": "Бесплатные Baseline+ · аккаунт",
                "Parc Ferme": "Каталог в лаунчере · вход через Discord для скачивания", "SOLOX": "Архив и статьи 2021–2022",
                "RacePal": "NASCAR · Discord", "Open Source Setups": "Прямые .sto для NASCAR", "GitHub · tjhayasaka": "Прямые .sto · архив 2020–2021"}


def norm(value):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower())


@lru_cache(maxsize=1)
def catalog():
    return json.loads((HERE / "iracing_setup_catalog.txt").read_text(encoding="utf-8"))


CAR_ALIASES = {
    "Audi R8 LMS GT3": "audir8gt3", "BMW M4 GT4": "bmwm4gt4", "BMW Z4 GT3": "bmwz4gt3",
    "Dallara DW12": "dallaradw12", "Dallara IR-05": "dallara", "Dallara P217 LMP2": "dallarap217",
    "Dirt Late Model - Limited": "dirtlatemodel 350", "Dirt Late Model - Pro": "dirtlatemodel 358",
    "Dirt Late Model - Super": "dirtlatemodel 438", "Dirt Sprint Car - 360 Non-Winged": "dirtsprint nonwinged 360",
    "Dirt Sprint Car - 410 Non-Winged": "dirtsprint nonwinged 410", "Ferrari 488 GT3": "ferrari488gt3",
    "Ford Falcon FG V8 Supercar": "v8supercars ford2014", "Holden VF Commodore V8 Supercar": "v8supercars holden2014",
    "Mazda MX-5 Cup": "mx5 mx52016", "Mazda MX-5 Cup - 2015": "mx5 cup", "Mercedes-AMG GT3": "mercedesamggt3",
    "NASCAR Cup Chevrolet Camaro ZL1": "stockcars camarozl12018", "NASCAR Cup Ford Mustang": "stockcars fordmustang2019",
    "NASCAR Cup Toyota Camry": "stockcars toyotacamry", "NASCAR Cup Next Gen Chevrolet Camaro ZL1": "stockcars chevycamarozl12022",
    "NASCAR Cup Next Gen Ford Mustang": "stockcars fordmustang2022", "NASCAR Cup Next Gen Toyota Camry": "stockcars toyotacamry2022",
    "NASCAR Truck Toyota Tundra": "trucks toyotatundra2022", "Porsche 911 Cup (992)": "porsche992cup",
    "Porsche 911 GT3 Cup (991)": "porsche911cup", "Pro Mazda": "formulamazda", "Stock Car Brasil Chevrolet Cruze": "stockcarbrasil cruze",
    "Stock Car Brasil Toyota Corolla": "stockcarbrasil corolla", "VW Beetle GRC": "vwbeetlegrc",
}
TRACK_ALIASES = {
    "Atlanta Motor Speedway": "atlanta", "Echo Park Speedway": "atlanta", "Autodromo Enzo e Dino Ferrari (Imola)": "imola",
    "Autódromo Hermanos Rodríguez": "mexicocity", "Autódromo Internacional do Algarve": "algarve",
    "Autódromo José Carlos Pace (Interlagos)": "interlagos", "Cadwell Park": "cadwell", "Canadian Tire Motorsport Park": "mosport",
    "Chilli Bowl": "chilibowl", "Donington Park": "donington", "Fuji Speedway": "fuji", "Hockenheimring": "hockenheim",
    "Hungaroring": "hungaroring", "Kern Raceway": "kern", "LA Coliseum": "lacoliseum",
    "Michelin Raceway Road Atlanta": "roadatlanta", "Mount Panorama Motor Racing Circuit": "bathurst",
    "Mugello Circuit": "mugello", "Philip Island Circuit": "phillipisland", "St. Petersburg Street Circuit": "stpetersburg",
    "Summit Point Motorsports Park": "summit", "The Bend Motorsport Park": "thebend", "The Bullring at LVMS": "bullring",
    "Daytona International Speedway - Rallycross": "daytona 2011 rallycross",
}


@lru_cache(maxsize=2)
def _names(kind):
    values = catalog()[kind]
    aliases = CAR_ALIASES if kind == "cars" else TRACK_ALIASES
    return {norm(k): v for k, v in {**values, **aliases, **{v: v for v in values.values()}}.items()}


def car_path(name):
    return _names("cars").get(norm(name), "")


def track_path(name):
    return _names("tracks").get(norm(name), "")


def car_display(path):
    return next((name for name, value in catalog()["cars"].items() if value == path), path)


def track_display(path):
    return next((name for name, value in catalog()["tracks"].items() if value == path), path)


def track_base(path):
    parts = path.split()
    return " ".join(parts[:2]) if len(parts) > 1 and parts[1].isdigit() else (parts[0] if parts else "")


def matches_track(source, selected):
    actual = track_path(source)
    if not actual or not selected:
        return False
    return actual == selected or (track_base(actual) == track_base(selected) and
                                  (actual == track_base(actual) or selected == track_base(selected)))


def find_setup_root():
    candidates = [Path.home() / "Documents", Path.home() / "OneDrive" / "Documents"]
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                candidates.insert(0, Path(os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0])))
        except OSError:
            pass
    return next((str(p / "iRacing" / "setups") for p in candidates if (p / "iRacing" / "setups").is_dir()), "")


def safe_car_folder(value):
    value = str(value or "").replace("\\", " ").replace("/", " ").strip().lower()
    return value if re.fullmatch(r"[a-z0-9][a-z0-9 _-]{0,80}", value) else ""


def read_session(logs_dir):
    for filename in ("iracing-session.json", "session.json"):
        try:
            data = json.loads((Path(logs_dir) / filename).read_text(encoding="utf-8"))
            if data.get("game") == "iracing" and data.get("track") and data.get("track") != "DEMO TRACK":
                return data
        except (OSError, ValueError, AttributeError):
            pass
    return {}


def safe_name(value):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value)).strip(" .")
    stem = value[:-4] if value.lower().endswith(".sto") else value
    stem = stem[:150].strip(" .") or "Setup"
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", stem, re.I):
        stem = "Setup - " + stem
    return stem + ".sto"


def valid_sto(data):
    if len(data) < 64 or len(data) > 4 * 1024 * 1024:
        return False
    version, size = struct.unpack_from("<II", data)
    # iRacing stores the binary payload size in the header; newer saved files can include a trailer.
    return version in (1, 2, 3) and size >= 32 and 16 <= len(data) - size <= 4096


def parc_candidates(car, track, json_fn=get_json):
    folder, course = car_path(car), track_path(track)
    if not folder or not course:
        return []
    cars = parc_query("cars.getAll", {"sim": "iracing"}, json_fn)
    tracks = parc_query("tracks.getAll", {"sim": "iracing"}, json_fn)
    out = []
    for model in cars:
        name = model.get("name", "")
        if car_path(name) != folder and not (name == "Super Formula SF23" and folder.startswith("superformulasf23 ")):
            continue
        for circuit in tracks:
            if not matches_track(circuit.get("name", ""), course):
                continue
            payload = {"sim": "iracing", "carId": model["id"], "trackId": circuit["id"]}
            data = parc_query("setups.getAll", payload, json_fn)
            seen = set()
            while True:
                for row in data.get("items", []):
                    sid = str(row.get("uuid", ""))
                    if row.get("isPrivate") or not UUID.fullmatch(sid) or sid in seen:
                        continue
                    seen.add(sid)
                    title = row.get("name") or "Setup"
                    user = row.get("user") or {}
                    ms = row.get("lapTimeMs")
                    lap = "%d:%06.3f" % (ms // 60000, (ms % 60000) / 1000) if ms else ""
                    version = row.get("gameVersion") or row.get("season") or (row.get("activeVersion") or {}).get("gameVersion") or ""
                    out.append({"source": "parc", "name": safe_name(title), "title": title, "external": True,
                                "url": PARC + "/setups/" + sid, "author": user.get("displayName") or user.get("name") or "",
                                "version": str(version) if isinstance(version, (str, int)) else "", "layout": circuit.get("name", ""),
                                "date": str(row.get("createdAt", ""))[:10], "rating": row.get("rating"), "downloads": row.get("downloads"),
                                "lap": lap, "type": ", ".join(row.get("tags") or []), "note": (f"Версия файла v{row['currentVersion']} · " if row.get("currentVersion") else "") + "Скачивание после входа через Discord, затем импорт .sto",
                                "action": "Открыть", "exists": False})
                cursor = data.get("nextCursor")
                if not cursor or cursor == payload.get("cursor"):
                    break
                payload["cursor"] = cursor
                data = parc_query("setups.getAll", payload, json_fn)
    return out


def nascar_series(folder):
    if folder in ("stockcars camarozl12022", "stockcars fordmustang2022", "stockcars toyotacamry2022", "stockcars chevycamarozl12022"):
        return "Cup"
    if folder in ("stockcars2 camaro2019", "stockcars2 mustang2019", "stockcars2 supra2019"):
        return "Xfinity"
    if folder in ("trucks fordf150", "trucks silverado2019", "trucks toyotatundra2022", "trucks ram2026"):
        return "Trucks"
    if folder.startswith("stockcars ") and folder.endswith("87"):
        return "Legends87"
    return ""


DAV_TRACKS = {"autoclub": "california", "cota": "cota", "daytonass": "daytona 2011 oval", "daytonaroad": "daytona 2011 road",
              "bristoldirt": "bristol dirt", "bristoloval": "bristol oval", "charlotteroval": "charlotte roval", "charlotte": "charlotte oval",
              "indianapolisoval": "indianapolis oval", "indianapolisroad": "indianapolis road", "chicagostreet": "chicagostreet",
              "gateway": "gateway", "nashvilless": "nashvillesuperspeedway", "iracingss": "iracingsuperspeedway", "lucasoilraceway": "irp"}


def archive_track_matches(value, selected):
    key = norm(value)
    candidate = DAV_TRACKS.get(key) or track_path(value)
    if not candidate:
        candidate = key
    if norm(candidate) == norm(selected):
        return True
    # Do not mix clearly different road/oval/dirt layouts.
    if candidate.split()[0] != selected.split()[0]:
        return False
    low = selected.lower()
    for layout in ("dirt", "roval", "road", "oval"):
        if layout in candidate and layout not in track_base(candidate) and any(x in low for x in ("dirt", "roval", "road", "oval")):
            return layout in low
    return True


def file_track_matches(value, selected):
    tokens = re.split(r"[^a-z0-9]+", value.lower())
    base = selected.split()[0]
    return base in tokens or norm(base) in norm(value)


def archive_candidates(source, folder, course, json_fn=get_json):
    saved = catalog()["archives"][source]
    repo, branch = saved["repo"], saved["branch"]
    series = nascar_series(folder)
    if source == "dav" and not series:
        return []
    if source == "tj" and not any(p.startswith("setups/" + folder + "/") for p in saved["paths"]):
        return []
    try:
        tree = json_fn(f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1")
        paths = [row["path"] for row in tree.get("tree", []) if row.get("type") == "blob" and row["path"].lower().endswith(".sto")]
        if not paths:
            raise ValueError("Empty tree")
    except (OSError, ValueError, KeyError):
        paths = saved["paths"]
    out = []
    for path in paths:
        parts = path.split("/")
        if source == "dav":
            if len(parts) != 3 or parts[0] != series or not archive_track_matches(parts[1], course):
                continue
        elif len(parts) < 3 or parts[0] != "setups" or parts[1] != folder or not file_track_matches(parts[-1], course):
            continue
        name = safe_name(parts[-1])
        season = re.search(r"(?:20)?(2[0-9])s([1-4])", name, re.I)
        short = re.match(r"(2[0-9])([1-4])[-_]", name)
        year = "20" + (season[1] if season else short[1]) + " S" + (season[2] if season else short[2]) if season or short else ""
        if not year:
            match = re.search(r"20[0-9]{2}", name)
            year = match[0] if match else ""
        out.append({"source": source, "name": name, "title": name, "ref": f"https://raw.githubusercontent.com/{repo}/{branch}/" + urllib.parse.quote(path),
                    "url": f"https://github.com/{repo}/blob/{branch}/" + urllib.parse.quote(path), "author": repo.split("/")[0],
                    "version": year, "layout": parts[1] if source == "dav" else "", "note": "Архив: проверьте совместимость с текущим сезоном", "exists": False})
    return out


SOLOX_PAGES = {
    "dallaraf3": {"sebring": "iracing-dallara-f3-sebring-setup", "roadamerica": "iracing-dallara-f3-road-america-setup",
                   "suzuka": "iracing-dallara-formula-3-suzuka-setup", "monza": "iracing-dallara-f3-monza-setup",
                   "interlagos": "iracing-dallara-f3-interlagos-setup", "nurburgring": "iracing-dallara-formula-3-nurburgring-setup",
                   "bathurst": "iracing-dallara-f3-bathurst-setup", "lagunaseca": "iracing-dallara-f3-laguna-seca-setup",
                   "spa": "iracing-dallara-f3-spa-setup", "zandvoort": "iracing-dallara-f3-zandvoort-setup",
                   "montreal": "iracing-dallara-f3-montreal-setup", "okayama": "iracing-dallara-f3-okayama-setup",
                   "brandshatch": "iracing-dallara-f3-brands-hatch-setup"},
    "dallarair18": {"daytona 2011": "iracing-indycar-daytona-car-setup", "cota": "iracing-indycar-cota-car-setup",
                    "lagunaseca": "iracing-dallara-indycar-laguna-seca-setup"},
    "mercedesamggt3": {"spa": "mercedes-amg-gt3-iracing-spa-francorchamps-setup", "monza": "iracing-mercedes-gt3-monza-setup",
                       "silverstone": "mercedes-amg-gt3-iracing-silverstone-setup", "brandshatch": "mercedes-amg-gt3-iracing-brands-hatch-setup",
                       "zandvoort": "mercedes-amg-gt3-iracing-zandvoort-setup", "cota": "mercedes-amg-gt3-iracing-cota-austin-setup",
                       "daytona 2011": "mercedes-amg-gt3-iracing-daytona-setup", "longbeach": "mercedes-amg-gt3-iracing-long-beach-setup"},
    "audir8gt3": {"spa": "audi-r8-lms-gt3-iracing-spa-francorchamps-setup"},
}


def solox_candidates(folder, course, text_fn=get_text):
    pages = SOLOX_PAGES.get(folder, {})
    slug = pages.get(track_base(course)) or pages.get(course.split()[0])
    if not slug:
        return []
    page = "https://solox.gg/" + slug + "/"
    try:
        html = text_fn(page)
        links = re.findall(r'href=["\']([^"\']+\.sto(?:\?[^"\']*)?)["\']', html, re.I)
    except OSError:
        links = []
    for link in links:
        url = urllib.parse.urljoin(page, link)
        if urllib.parse.urlparse(url).netloc == "solox.gg":
            return [{"source": "solox", "name": safe_name(urllib.parse.unquote(Path(urllib.parse.urlparse(url).path).name)),
                     "title": "SOLOX · " + track_display(course), "author": "Alessio Lorandi", "version": "2021–2022", "ref": url, "url": page,
                     "note": "Архив старых сезонов", "exists": False}]
    return [{"source": "solox", "name": "SOLOX · архив", "title": "SOLOX · " + track_display(course), "external": True, "link_only": True,
             "url": page, "author": "Alessio Lorandi", "version": "2021–2022", "note": "Публикация архива; прямой файл .sto сейчас не найден", "action": "Статья", "exists": False}]


def browser_entries(car, track, folder):
    query = f'site:majorsgarage.com/setupview "{car}" "{track}" "Baseline+"'
    rows = [
        {"source": "garage", "name": "Garage 61", "title": "Открыть поиск кругов и доступных сетапов", "url": GARAGE,
         "note": "Войдите на сайте, выберите машину и трассу; открытые сетапы можно синхронизировать Agent или импортировать .sto"},
        {"source": "majors", "name": "Majors Garage", "title": "Найти бесплатные Baseline+ для выбранной комбинации",
         "url": "https://www.google.com/search?" + urllib.parse.urlencode({"q": query}), "note": "Публичный поиск страниц $0.00; для получения сетапа нужен аккаунт Majors Garage"},
    ]
    if nascar_series(folder) == "Cup":
        rows.append({"source": "racepal", "name": "RacePal", "title": "Бесплатные сетапы NASCAR Cup", "url": RACEPAL,
                     "note": "Файлы распространяются в Discord #downloads"})
    return [dict(row, external=True, link_only=True, action="Открыть", exists=False) for row in rows]


def candidates(root, car, track, folder=None):
    folder = safe_car_folder(folder or car_path(car))
    course = track_path(track)
    if not folder or not course:
        return {"items": [], "errors": ["Не опознана машина или трасса"], "folder": None}
    target = Path(root) / folder
    out, errors = [], []
    if target.is_dir():
        for path in sorted(target.rglob("*.sto")):
            if file_track_matches(str(path.relative_to(target)), course):
                out.append({"source": "local", "name": path.name, "title": str(path.relative_to(target)), "exists": True})
    jobs = (("Parc Ferme", parc_candidates, (car_display(folder), track)), ("Open Source Setups", archive_candidates, ("dav", folder, course)),
            ("GitHub", archive_candidates, ("tj", folder, course)), ("SOLOX", solox_candidates, (folder, course)))
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        tasks = [(name, pool.submit(fn, *args)) for name, fn, args in jobs]
        for name, future in tasks:
            try:
                for entry in future.result():
                    if not entry.get("external"):
                        entry["exists"] = (target / entry["name"]).exists()
                    out.append(entry)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
    out.extend(browser_entries(car_display(folder), track, folder))
    return {"items": out, "errors": errors, "folder": str(target)}


def fetch_sto(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Yassno Overlay/4.0"})
    with urllib.request.urlopen(req, timeout=20) as res:
        return res.read(4 * 1024 * 1024 + 1)


def install_selected(root, folder, items, get_fn=fetch_sto):
    folder = safe_car_folder(folder)
    saved, skipped, failed = [], [], []
    if not folder:
        return {"saved": saved, "skipped": skipped, "failed": [it["name"] for it in items], "folder": None}
    target = Path(root) / folder
    target.mkdir(parents=True, exist_ok=True)
    for item in items:
        name = safe_name(item["name"])
        path = target / name
        if path.exists():
            skipped.append(name)
            continue
        try:
            if item.get("external"):
                raise ValueError("External download")
            if item["source"] == "local":
                data = Path(item["ref"]).read_bytes()
            else:
                data = get_fn(item["ref"])
            if not valid_sto(data):
                raise ValueError("Invalid .sto")
            with path.open("xb") as f:
                f.write(data)
            saved.append(name)
        except FileExistsError:
            skipped.append(name)
        except (OSError, ValueError, KeyError):
            failed.append(name)
    return {"saved": saved, "skipped": skipped, "failed": failed, "folder": str(target)}

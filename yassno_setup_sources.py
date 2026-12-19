"""Read public LMU setup libraries. Downloads are selected and installed by yassno_setups."""
from concurrent.futures import ThreadPoolExecutor
import html
import json
import re
import urllib.parse
import urllib.request

from yassno_setups import car_key, track_folder

ULTIMATE = "https://api.ultimatesetuphub.com/api/v1/"
ULTIMATE_WEB = "https://ultimatesetuphub.com/setups"
TSR = "https://tsracing.club"
PARC = "https://www.parcferme.cc"
LMUHUB = "https://lmuhub.com/setups"
SOURCE_LINKS = {
    "Ultimate Setup Hub": ULTIMATE_WEB,
    "LMUHub": LMUHUB,
    "Transatlantic Sim Racing": TSR + "/setups",
    "Parc Ferme": PARC + "/setups/lmu",
    "GitHub · seralaci": "https://github.com/seralaci/Le-Mans-Ultimate-Setups",
}
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


def get_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Yassno Overlay/4.0 (LMU setup browser)", "Accept": "application/json,text/html"})
    with urllib.request.urlopen(req, timeout=12) as res:
        data = res.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("Слишком большой ответ каталога")
    return data.decode("utf-8-sig", "replace")


def get_json(url):
    return json.loads(get_text(url))


def setup_name(value):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value or "Setup")).strip(" .")
    if name.lower().endswith(".svm"):
        name = name[:-4]
    name = name[:150].strip(" .") or "Setup"
    if re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", name, re.I):
        name = "Setup - " + name
    return name + ".svm"


def track_matches(candidate, folder):
    return track_folder(candidate) == folder


def base_track_matches(candidate, folder):
    base = {"Fuji_Cl": "Fuji", "Watkinsglen Short": "Watkins Glen International"}.get(folder, folder)
    return track_folder(candidate) == base


def ultimate_candidates(track, vehicle, json_fn=get_json):
    folder, key = track_folder(track), car_key(vehicle)
    cars = json_fn(ULTIMATE + "cars")
    tracks = json_fn(ULTIMATE + "tracks")
    car_ids = [str(c["id"]) for c in cars if car_key(c.get("manufacturer"), c.get("model"), c.get("race_class")) == key]
    track_ids = [str(t["id"]) for t in tracks if base_track_matches(t.get("track_name", ""), folder) or
                 base_track_matches(t.get("short_track_name", ""), folder)]
    out = []
    for cid in car_ids:
        for tid in track_ids:
            params = {"pagination[limit]": 50, "pagination[offset]": 0, "filter[car_id]": cid, "filter[track_id]": tid}
            while True:
                data = json_fn(ULTIMATE + "setups?" + urllib.parse.urlencode(params))
                rows = data.get("items", [])
                for row in rows:
                    sid = str(row.get("id", ""))
                    if row.get("visibility") != "public" or not UUID.fullmatch(sid) or not row.get("files"):
                        continue
                    layout = (row.get("track_layout") or {}).get("name", "")
                    directory = (row.get("metadata") or {}).get("lmu_setup_directory", "")
                    if directory and track_folder(directory) != folder:
                        continue
                    if folder == "Fuji_Cl" and "classic" not in layout.lower() and track_folder(directory) != folder:
                        continue
                    if folder == "Fuji" and "classic" in layout.lower():
                        continue
                    if ("watkins" in folder.lower()) and (("short" in layout.lower()) != (folder == "Watkinsglen Short")):
                        continue
                    file = row["files"][0]
                    name = setup_name(file.get("file_name") or row.get("name"))
                    user = row.get("user") or {}
                    version = (row.get("game_version") or {}).get("version_string", "")
                    model = row.get("car") or {}
                    car_detail = " ".join(str(model[k]) for k in ("manufacturer", "model", "spec", "year") if model.get(k))
                    out.append({"source": "ultimate", "name": name, "title": row.get("name") or name,
                                "ref": ULTIMATE + "setups/download/" + sid, "url": ULTIMATE_WEB + "/" + sid,
                                "author": user.get("display_name") or user.get("username") or "", "version": version,
                                "model": car_detail, "layout": layout, "rating": row.get("rating"), "downloads": row.get("downloads"),
                                "lap": row.get("laptime") or "", "date": str(row.get("uploaded_at", ""))[:10],
                                "type": row.get("type", ""), "condition": row.get("condition", ""),
                                "outdated": bool(row.get("outdated")), "car_key": key})
                params["pagination[offset]"] += len(rows)
                total = int((data.get("pagination") or {}).get("total") or 0)
                if not rows or params["pagination[offset]"] >= total:
                    break
    return out


def text_content(value):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value)).split())


def field(row, pattern):
    match = re.search(pattern, row, re.S | re.I)
    return text_content(match[1]) if match else ""


def tsr_candidates(track, vehicle, text_fn=get_text):
    folder, key = track_folder(track), car_key(vehicle)
    out = []
    page = text_fn(TSR + "/setups")
    if 'class="sl-list"' not in page and 'class="sl-count"' not in page:
        raise ValueError("Каталог TSR изменился")
    for row in page.split('<div class="sl-row">')[1:]:
        course = field(row, r'<div class="sl-track">(.*?)</div>')
        model = field(row, r'<span class="sl-car">(.*?)</span>')
        if not track_matches(course, folder) or car_key(model) != key:
            continue
        link = re.search(r'href="(/setup-download\.axd\?id=\d+)"', row)
        card = re.search(r'<a class="sl-title" href="(/setup-compare\?lib=\d+)">(.*?)</a>', row, re.S)
        if not link or not card:
            continue
        title = text_content(card[2])
        date = field(row, r'<span>by .*?</span><span>(.*?)</span>')
        out.append({"source": "tsr", "name": setup_name("TSR - " + key.upper() + " - " + title), "title": title,
                    "ref": TSR + link[1], "url": TSR + card[1], "author": field(row, r'<span>by (.*?)</span>'),
                    "date": date, "model": model, "downloads": field(row, r'fa-download"></i>\s*(\d+)'),
                    "lap": field(row, r'<span class="sl-lap"[^>]*>(.*?)</span>'),
                    "type": field(row, r'<span class="sl-fact" title="([^"]+)"'),
                    "condition": field(row, r'<span class="sl-fact c-[^"]+" title="([^"]+)"'), "car_key": key})
    return out


def parc_query(method, payload, json_fn):
    url = PARC + "/api/trpc/" + method + "?" + urllib.parse.urlencode({"input": json.dumps({"json": payload}, separators=(",", ":"))})
    return json_fn(url)["result"]["data"]["json"]


def parc_candidates(track, vehicle, json_fn=get_json):
    folder, key = track_folder(track), car_key(vehicle)
    cars = parc_query("cars.getAll", {"sim": "lmu"}, json_fn)
    tracks = parc_query("tracks.getAll", {"sim": "lmu"}, json_fn)
    out = []
    for car in cars:
        if car_key(car.get("name")) != key:
            continue
        for course in tracks:
            if not track_matches(course.get("name", ""), folder):
                continue
            payload = {"sim": "lmu", "carId": car["id"], "trackId": course["id"]}
            rows = parc_query("setups.getAll", payload, json_fn).get("items", [])
            for row in rows:
                sid = str(row.get("uuid", ""))
                if row.get("isPrivate") or not UUID.fullmatch(sid):
                    continue
                title = row.get("name") or "Setup"
                user = row.get("user") or {}
                lap_ms = row.get("lapTimeMs")
                lap = "%d:%06.3f" % (lap_ms // 60000, (lap_ms % 60000) / 1000) if lap_ms else ""
                out.append({"source": "parc", "name": setup_name(title), "title": title, "external": True,
                            "ref": PARC + "/setups/" + sid, "url": PARC + "/setups/" + sid,
                            "author": user.get("displayName") or user.get("name") or "", "rating": row.get("rating"),
                            "downloads": row.get("downloads"), "date": str(row.get("createdAt", ""))[:10],
                            "lap": lap, "model": (row.get("car") or {}).get("name", ""), "type": ", ".join(row.get("tags") or []), "car_key": key})
    return out


def community_candidates(track, vehicle):
    """Independent providers, with partial results if one source is unavailable."""
    providers = (("Ultimate Setup Hub", ultimate_candidates), ("Transatlantic Sim Racing", tsr_candidates), ("Parc Ferme", parc_candidates))
    out, errors = [], []
    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        jobs = [(name, pool.submit(fn, track, vehicle)) for name, fn in providers]
        for name, job in jobs:
            try:
                out.extend(job.result())
            except Exception as exc:
                errors.append(f"{name}: {exc}")
    return out, errors

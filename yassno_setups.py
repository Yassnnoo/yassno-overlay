"""Скачивание бесплатных сетапов Le Mans Ultimate из открытого репозитория сообщества (GitHub: seralaci/Le-Mans-Ultimate-Setups).

Оверлей пишет текущую трассу и машину в logs\\session.json, лаунчер по кнопке берёт отсюда подходящие .svm
и кладёт их в UserData\\player\\Settings\\<трасса>. Уже существующие файлы не трогаем."""
import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request

REPO = "seralaci/Le-Mans-Ultimate-Setups"
BRANCH = "main"
TREE_URL = f"https://api.github.com/repos/{REPO}/git/trees/{BRANCH}?recursive=1"
RAW_URL = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/"

# (что встречается в названии трассы у игры, папка в репозитории; она же папка в UserData\player\Settings)
TRACKS = [
    (r"fuji[ _]?cl|fuji.*classic", "Fuji_Cl"),
    (r"bahrain|sakhir", "Bahrain"),
    (r"daytona", "Daytonarc"),
    (r"barcelona|catalunya", "Circuit De Barcelona"),
    (r"watkins.*short|watkinsglen short", "Watkinsglen Short"),
    (r"watkins[ _]?glen", "Watkins Glen International"),
    (r"indianapolis|indy road", "Indianapolis Road Course"),
    (r"laguna", "Lagunaseca"),
    (r"long beach|longbeach", "Longbeach"),
    (r"ricard", "Paulricard"),
    (r"road atlanta", "Road Atlanta"),
    (r"americas|\bcota\b", "Circuit Of The Americas"),
    (r"fuji", "Fuji"),
    (r"imola|enzo e dino", "Imola"),
    (r"interlagos|carlos pace", "Interlagos"),
    (r"sarthe|le mans|lemans", "Lemans"),
    (r"monza", "Monza"),
    (r"portim|algarve", "Portimao"),
    (r"qatar|losail|lusail", "Qatar"),
    (r"sebring", "Sebring"),
    (r"silverstone", "Silverstone"),
    (r"\bspa\b|francorchamps", "Spa"),
]
# Машина → ключ. Ищем в «склеенном» тексте (без пробелов, подчёркиваний и дефисов, нижний регистр): название машины из игры,
# имя файла сетапа и строка VehicleClassSetting из самого файла дают один и тот же ключ.
CAR_KEYS = [
    ("sc63", r"sc63"),
    ("vantagegte", r"vantage.*gte|gte.*vantage"),
    ("488gte", r"488gte|ferrari488"),
    ("c8r", r"corvettec8r|chevroletc8r|c8r"),
    ("rsr", r"911rsr|porschersr"),
    ("genesis", r"gmr001|genesis"),
    ("glickenhaus", r"glickenhaus|scg007|ssg007"),
    ("isotta", r"isotta|tipo6"),
    ("vanwall", r"vandervell|vanwall"),
    ("adess", r"adess|ad25"),
    ("duqueine", r"duqueine|d09"),
    ("ginetta", r"ginetta|g61"),
    ("camaro", r"camaro|zl1"),
    ("720s", r"720s|mclaren"),
    ("m4", r"m4"),
    ("bmwhybrid", r"bmw.*hybrid|mhybrid|hybmw"),
    ("ligier", r"ligier"),
    ("valkyrie", r"valkyrie"),
    ("vantage", r"vantage|amrgt3|astongt3|astonmartin"),
    ("rcf", r"rcf|lexus"),
    ("296", r"296|ferrarigt3"),
    ("z06", r"z06|corvettez"),
    ("amg", r"amg|mercedes"),
    ("911", r"911|992|porsche.*gt3"),
    ("mustang", r"mustang"),
    ("huracan", r"huracan|lamborghini"),
    ("499p", r"499p"),
    ("963", r"963"),
    ("9x8", r"9x8"),
    ("vseries", r"vseries|cadillac"),
    ("gr010", r"gr0?10"),
    ("a424", r"a424"),
    ("oreca", r"oreca"),
]
CAR_TOKENS = {"amr": "vantage", "rcf": "rcf", "hur": "huracan"}                 # короткие обозначения в именах файлов («HYMO … AMR SEB CQ»)

# коды трасс в именах файлов (SEB, SPA, MNZ …) → папка
TRACK_CODES = {"day": "Daytonarc", "dyt": "Daytonarc", "daytona": "Daytonarc", "bcn": "Circuit De Barcelona",
               "lbh": "Longbeach", "prc": "Paulricard", "atl": "Road Atlanta",
               "seb": "Sebring", "sebring": "Sebring", "spa": "Spa", "mnz": "Monza", "mon": "Monza", "monza": "Monza",
               "lm": "Lemans", "lem": "Lemans", "lemans": "Lemans", "sarthe": "Lemans", "imo": "Imola", "imola": "Imola",
               "sil": "Silverstone", "silverstone": "Silverstone", "bhr": "Bahrain", "bah": "Bahrain", "bahrain": "Bahrain",
               "cota": "Circuit Of The Americas", "ame": "Circuit Of The Americas", "fuj": "Fuji", "fuji": "Fuji",
               "int": "Interlagos", "interlagos": "Interlagos", "por": "Portimao", "prt": "Portimao", "portimao": "Portimao",
               "qat": "Qatar", "qatar": "Qatar", "los": "Qatar", "losail": "Qatar"}


def _squash(s):
    return re.sub(r"[^a-z0-9]+", "", _norm(s))


def car_key(*texts):
    """Ключ машины по любому тексту (название из игры, имя файла, VehicleClassSetting) или None."""
    sq = _squash(" ".join(t for t in texts if t))
    for key, pat in CAR_KEYS:
        if re.search(pat, sq):
            return key
    for tok in re.split(r"[^a-z0-9]+", _norm(" ".join(t for t in texts if t))):
        if tok in CAR_TOKENS:
            return CAR_TOKENS[tok]
    return None


# Снимок списка файлов репозитория на момент выпуска: запасной вариант, если GitHub API недоступен (лимит запросов без входа — 60 в час)
KNOWN_PATHS = [
 "Bahrain/BMW M4 Mid DF 5.2.svm",
 "Bahrain/HY BMW LDF Low DF level 4.1.svm",
 "Bahrain/LMP3 Ligier High DF lvl 3.1.svm",
 "Bahrain/SRA 720S evo High DF LVL1.6.svm",
 "Bahrain/SRA 720S evo High DF LVL3.6.svm",
 "Bahrain/SRA 720S evo High DF LVL5.6.svm",
 "Bahrain/SRA BMW M4 High DF LVL 4.5.svm",
 "Circuit Of The Americas/BMW M4 Mid DF 5.2.svm",
 "Circuit Of The Americas/HY BMW LDF Low DF level 4.1.svm",
 "Circuit Of The Americas/LMP3 Ligier High DF lvl 3.1.svm",
 "Circuit Of The Americas/SRA 720S evo High DF LVL1.6.svm",
 "Circuit Of The Americas/SRA 720S evo High DF LVL3.6.svm",
 "Circuit Of The Americas/SRA 720S evo High DF LVL5.6.svm",
 "Circuit Of The Americas/SRA BMW M4 High DF LVL 4.5.svm",
 "Fuji/BMW M4 Mid DF 5.2.svm",
 "Fuji/HY BMW LDF Low DF level 4.1.svm",
 "Fuji/LMP3 Ligier High DF lvl 3.1.svm",
 "Fuji/SRA 720S evo High DF LVL1.6.svm",
 "Fuji/SRA 720S evo High DF LVL3.6.svm",
 "Fuji/SRA 720S evo High DF LVL5.6.svm",
 "Fuji/SRA BMW M4 High DF LVL 4.5.svm",
 "Imola/BMW M4 Mid DF 5.2.svm",
 "Imola/HY BMW LDF Low DF level 4.1.svm",
 "Imola/LMP3 Ligier High DF lvl 3.1.svm",
 "Imola/SRA 720S evo High DF LVL1.6.svm",
 "Imola/SRA 720S evo High DF LVL3.6.svm",
 "Imola/SRA 720S evo High DF LVL5.6.svm",
 "Imola/SRA BMW M4 High DF LVL 4.5.svm",
 "Interlagos/BMW M4 Mid DF 5.2.svm",
 "Interlagos/HY BMW LDF Low DF level 4.1.svm",
 "Interlagos/LMP3 Ligier High DF lvl 3.1.svm",
 "Interlagos/SRA 720S evo High DF LVL1.6.svm",
 "Interlagos/SRA 720S evo High DF LVL3.6.svm",
 "Interlagos/SRA 720S evo High DF LVL5.6.svm",
 "Interlagos/SRA BMW M4 High DF LVL 4.5.svm",
 "Lemans/BMW M4 Mid DF 5.2.svm",
 "Lemans/HY BMW LDF Low DF level 4.1.svm",
 "Lemans/LMP3 Ligier High DF lvl 3.1.svm",
 "Lemans/SRA 720S evo High DF LVL1.6.svm",
 "Lemans/SRA 720S evo High DF LVL3.6.svm",
 "Lemans/SRA 720S evo High DF LVL5.6.svm",
 "Lemans/SRA BMW M4 High DF LVL 4.5.svm",
 "Monza/BMW M4 Mid DF 5.2.svm",
 "Monza/HY BMW LDF Low DF level 4.1.svm",
 "Monza/LMP3 Ligier High DF lvl 3.1.svm",
 "Monza/SRA 720S evo High DF LVL1.6.svm",
 "Monza/SRA 720S evo High DF LVL3.6.svm",
 "Monza/SRA 720S evo High DF LVL5.6.svm",
 "Monza/SRA BMW M4 High DF LVL 4.5.svm",
 "Portimao/BMW M4 Mid DF 5.2.svm",
 "Portimao/HY BMW LDF Low DF level 4.1.svm",
 "Portimao/LMP3 Ligier High DF lvl 3.1.svm",
 "Portimao/SRA 720S evo High DF LVL1.6.svm",
 "Portimao/SRA 720S evo High DF LVL3.6.svm",
 "Portimao/SRA 720S evo High DF LVL5.6.svm",
 "Portimao/SRA BMW M4 High DF LVL 4.5.svm",
 "Qatar/BMW M4 Mid DF 5.2.svm",
 "Qatar/HY BMW LDF Low DF level 4.1.svm",
 "Qatar/LMP3 Ligier High DF lvl 3.1.svm",
 "Qatar/SRA 720S evo High DF LVL1.6.svm",
 "Qatar/SRA 720S evo High DF LVL3.6.svm",
 "Qatar/SRA 720S evo High DF LVL5.6.svm",
 "Qatar/SRA BMW M4 High DF LVL 4.5.svm",
 "Sebring/BMW M4 Mid DF 5.2.svm",
 "Sebring/HY BMW LDF Low DF level 4.1.svm",
 "Sebring/LMP3 Ligier High DF lvl 3.1.svm",
 "Sebring/SRA 720S evo High DF LVL1.6.svm",
 "Sebring/SRA 720S evo High DF LVL3.6.svm",
 "Sebring/SRA 720S evo High DF LVL5.6.svm",
 "Sebring/SRA BMW M4 High DF LVL 4.5.svm",
 "Showroom/BMW M4 Mid DF 5.2.svm",
 "Showroom/HY BMW LDF Low DF level 4.1.svm",
 "Showroom/LMP3 Ligier High DF lvl 3.1.svm",
 "Showroom/SRA 720S evo High DF LVL1.6.svm",
 "Showroom/SRA 720S evo High DF LVL3.6.svm",
 "Showroom/SRA 720S evo High DF LVL5.6.svm",
 "Showroom/SRA BMW M4 High DF LVL 4.5.svm",
 "Silverstone/BMW M4 Mid DF 5.2.svm",
 "Silverstone/HY BMW LDF Low DF level 4.1.svm",
 "Silverstone/LMP3 Ligier High DF lvl 3.1.svm",
 "Silverstone/SRA 720S evo High DF LVL1.6.svm",
 "Silverstone/SRA 720S evo High DF LVL3.6.svm",
 "Silverstone/SRA 720S evo High DF LVL5.6.svm",
 "Silverstone/SRA BMW M4 High DF LVL 4.5.svm",
 "Spa/BMW M4 Mid DF 5.2.svm",
 "Spa/HY BMW LDF Low DF level 4.1.svm",
 "Spa/LMP3 Ligier High DF lvl 3.1.svm",
 "Spa/SRA 720S evo High DF LVL1.6.svm",
 "Spa/SRA 720S evo High DF LVL3.6.svm",
 "Spa/SRA 720S evo High DF LVL5.6.svm",
 "Spa/SRA BMW M4 High DF LVL 4.5.svm"
]

CARS_KNOWN = "BMW M4 GT3, McLaren 720S GT3 Evo, BMW M Hybrid V8, Ligier LMP3"


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode("ascii")
    return s.lower()


def track_folder(track):
    t = _norm(track)
    for pat, folder in TRACKS:
        if re.search(pat, t):
            return folder
    return None


def fetch_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "yassno-overlay-setups", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_bytes(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "yassno-overlay-setups"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def read_session(logs_dir):
    """Что оверлей записал о текущей сессии: {'track', 'vehicle', 'game', 't'} или None."""
    try:
        with open(os.path.join(logs_dir, "session.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def plan(paths, track, vehicle):
    """Какие файлы репозитория подходят: (папка_трассы, [пути], ошибка).
    paths — все пути репозитория (строки вида 'Spa/BMW M4 Mid DF 5.2.svm')."""
    folder = track_folder(track)
    if not folder:
        return None, [], f"Трасса «{track}» не опознана — для неё в репозитории сетапов нет."
    key = car_key(vehicle)
    if not key:
        return folder, [], f"Для машины «{vehicle}» сетапов в репозитории нет (там есть: {CARS_KNOWN})."
    found = []
    for p in paths:
        parts = p.split("/")
        if len(parts) == 2 and parts[0] == folder and parts[1].lower().endswith(".svm") and car_key(parts[1]) == key:
            found.append(p)
    if not found:
        return folder, [], f"Для «{vehicle}» на трассе {folder} в репозитории сетапов нет."
    return folder, sorted(found), ""


def file_track(path):
    """Трасса локального сетапа: по папке, в которой он лежит, или по коду в имени файла (SEB, SPA …)."""
    for part in reversed(path.replace("\\", "/").split("/")[:-1]):
        f = track_folder(part)
        if f:
            return f
    for tok in re.split(r"[^a-z0-9]+", _norm(os.path.basename(path))):
        if tok in TRACK_CODES:
            return TRACK_CODES[tok]
    return track_folder(os.path.basename(path))


def file_car(path):
    """Машина локального сетапа: по строке VehicleClassSetting внутри файла и по имени."""
    head = ""
    try:
        with open(path, "rb") as f:
            for line in f.read(600).decode("utf-8", "ignore").splitlines():
                if line.startswith("VehicleClassSetting"):
                    head = line
                    break
    except OSError:
        pass
    return car_key(head) or car_key(os.path.basename(path))


def local_files(local_dirs, track, vehicle):
    """Подходящие сетапы из своих папок (в них может быть что угодно): [полные пути]."""
    folder, key = track_folder(track), car_key(vehicle)
    out = []
    if not folder or not key:
        return out
    for d in local_dirs:
        for root, _dirs, names in os.walk(d):
            for n in sorted(names):
                p = os.path.join(root, n)
                if n.lower().endswith(".svm") and file_track(p) == folder and file_car(p) == key:
                    out.append(p)
    return out


def install_local(settings_root, track, vehicle, local_dirs):
    """Копирует подходящие сетапы из своих папок в Settings\\<трасса>, не перезаписывая. Возвращает {'saved','skipped','folder'}."""
    folder = track_folder(track)
    saved, skipped = [], []
    dest = None
    for p in local_files(local_dirs, track, vehicle):
        if dest is None:
            dest = settings_track_dir(settings_root, folder)
            os.makedirs(dest, exist_ok=True)
        target = os.path.join(dest, os.path.basename(p))
        if os.path.exists(target):
            skipped.append(os.path.basename(p))
            continue
        with open(p, "rb") as f:
            data = f.read()
        if not looks_like_svm(data):
            continue
        with open(target, "wb") as f:
            f.write(data)
        saved.append(os.path.basename(p))
    return {"saved": saved, "skipped": skipped, "folder": dest}


def settings_track_dir(settings_root, folder):
    """Папка трассы в UserData\\player\\Settings: если такая уже есть (в любом регистре) — берём её."""
    try:
        for name in os.listdir(settings_root):
            if name.lower() == folder.lower() and os.path.isdir(os.path.join(settings_root, name)):
                return os.path.join(settings_root, name)
    except OSError:
        pass
    return os.path.join(settings_root, folder)


def looks_like_svm(data):
    head = data[:400].decode("utf-8", "ignore")
    return "VehicleClassSetting" in head or "UpgradeSetting" in head


def download(settings_root, track, vehicle, tree_fn=None, get_fn=None):
    """Скачивает подходящие сетапы. Возвращает словарь: ok, message, saved, skipped, folder."""
    tree_fn = tree_fn or fetch_json
    get_fn = get_fn or fetch_bytes
    try:
        tree = tree_fn(TREE_URL)
        paths = [t["path"] for t in tree.get("tree", []) if t.get("type") == "blob"]
        if not paths:
            raise ValueError("пустой список")
    except Exception:
        paths = list(KNOWN_PATHS)                                    # GitHub API недоступен или лимит — берём список из снимка
    folder, files, err = plan(paths, track, vehicle)
    if err:
        return {"ok": False, "message": err, "saved": [], "skipped": [], "folder": folder}
    dest = settings_track_dir(settings_root, folder)
    os.makedirs(dest, exist_ok=True)
    saved, skipped = [], []
    for p in files:
        name = p.split("/", 1)[1]
        target = os.path.join(dest, name)
        if os.path.exists(target):
            skipped.append(name)
            continue
        data = get_fn(RAW_URL + urllib.parse.quote(p))
        if not looks_like_svm(data):
            raise ValueError(f"Файл {name} скачался не как сетап — пропускаю.")
        with open(target, "wb") as f:
            f.write(data)
        saved.append(name)
    msg = f"{folder}: скачано {len(saved)}"
    if skipped:
        msg += f", уже были {len(skipped)} (не тронуты)"
    return {"ok": True, "message": msg, "saved": saved, "skipped": skipped, "folder": dest}


# --- Свой набор сетапов (HYMO, с разрешения автора), лежит в папке setups/ репозитория лаунчера ---
PACK_REPO = "Yassnnoo/yassno-overlay"
PACK_DIR = "setups"
PACK_TREE_URL = f"https://api.github.com/repos/{PACK_REPO}/git/trees/main?recursive=1"
PACK_RAW_URL = f"https://raw.githubusercontent.com/{PACK_REPO}/main/"
PACK_KNOWN = ['HYMO 1.4.1 720S SEB CQ.svm', 'HYMO 1.4.1 720S SEB CR.svm', 'HYMO 1.4.1 720S SEB EQ.svm', 'HYMO 1.4.1 720S SEB ER.svm', 'HYMO 1.4.1 720S SEB WQ.svm', 'HYMO 1.4.1 720S SEB WR.svm', 'HYMO 1.4.1 AMR SEB CQ.svm', 'HYMO 1.4.1 AMR SEB CR.svm', 'HYMO 1.4.1 AMR SEB EQ.svm', 'HYMO 1.4.1 AMR SEB ER.svm', 'HYMO 1.4.1 AMR SEB WQ.svm', 'HYMO 1.4.1 AMR SEB WR.svm', 'HYMO 1.4.1 RCF SEB CQ.svm', 'HYMO 1.4.1 RCF SEB CR.svm', 'HYMO 1.4.1 RCF SEB EQ.svm', 'HYMO 1.4.1 RCF SEB ER.svm', 'HYMO 1.4.1 RCF SEB WQ.svm', 'HYMO 1.4.1 RCF SEB WR.svm', 'HYMO2_1.4_296_DAY_CQ.svm', 'HYMO2_1.4_296_DAY_CR.svm', 'HYMO2_1.4_296_DAY_EQ.svm', 'HYMO2_1.4_296_DAY_ER.svm', 'HYMO2_1.4_296_DAY_WQ.svm', 'HYMO2_1.4_296_DAY_WR.svm', 'P1Doks_FerrariGT3_Daytona_E_1.4.svm', 'P1Doks_FerrariGT3_Daytona_Safe_E_1.4.svm', 'P1Doks_FerrariGT3_Daytona_Wet_E_1.4.svm', 'HYMO2_1.4.0_AMR_DAY_CQ.svm', 'HYMO2_1.4.0_AMR_DAY_CR.svm', 'HYMO2_1.4.0_AMR_DAY_ER.svm', 'HYMO2_1.4.0_AMR_DAY_WR.svm', 'P1Doks_AstonGT3_Daytona_1.4.1_E.svm', 'P1Doks_AstonGT3_Daytona_1.4.1_R.svm', 'P1Doks_AstonGT3_Daytona_1.4.1_Safe_E.svm', 'P1Doks_AstonGT3_Daytona_1.4.1_Safe_R.svm', 'P1Doks_AstonGT3_Daytona_1.4.1_Wet_R.svm', 'HYMO2_1.4_RCF_DAY_CQ.svm', 'HYMO2_1.4_RCF_DAY_EQ.svm', 'HYMO2_1.4_RCF_DAY_ER.svm', 'HYMO2_1.4_RCF_DAY_WR.svm', 'P1Doks_RCF_Daytona_E.svm', 'P1Doks_RCF_Daytona_R.svm', 'P1Doks_RCF_Daytona_SafeE.svm', 'P1Doks_RCF_Daytona_SafeR.svm', 'P1Doks_RCF_Daytona_WetR.svm', 'HYMO2_1.4_720S_DAY_CR.svm', 'HYMO2_1.4_720S_DAY_EQ.svm', 'HYMO2_1.4_720S_DAY_ER.svm', 'HYMO2_1.4_720S_DAY_WR.svm', 'P1Doks_MclarenGT3_Daytona_E_1.4.1.svm', 'P1Doks_MclarenGT3_Daytona_R_1.4.1.svm', 'P1Doks_MclarenGT3_Daytona_Safe_E_1.4.1.svm', 'P1Doks_MclarenGT3_Daytona_Safe_R_1.4.1.svm', 'P1Doks_MclarenGT3_Daytona_Wet_E_1.4.1.svm', 'P1Doks_MclarenGT3_Daytona_Wet_R_1.4.1.svm', 'GO 1.3.2 296 LMGT3 FUJI R ESPORT.svm', 'GO 1.3.2 296 LMGT3 FUJI R SAFE.svm', 'GO 1.3.2 296 LMGT3 FUJI R WET.svm', 'HYMO 1.4.1 296 FUJI CR.svm', 'HYMO 1.4.1 296 FUJI ER.svm', 'HYMO 1.4.1 296 FUJI WR.svm', 'HYMO 1.4.1 HUR FUJ CR.svm', 'HYMO 1.4.1 HUR FUJ ER.svm', 'HYMO 1.4.1 HUR FUJ WR.svm', 'HYMO 1.4.2 AMG FUJ CR.svm', 'HYMO 1.4.2 AMG FUJ ER.svm', 'HYMO 1.4.2 AMG FUJ WR.svm', 'P1Doks_FerrariGT3_Fuji_1.42_E.svm', 'P1Doks_FerrariGT3_Fuji_1.42_R.svm', 'P1Doks_FerrariGT3_Fuji_1.42_Safe_E.svm', 'P1Doks_FerrariGT3_Fuji_1.42_Safe_R.svm', 'P1Doks_FerrariGT3_Fuji_1.42_Wet_E.svm', 'P1Doks_FerrariGT3_Fuji_1.42_Wet_R.svm', 'P1Doks_LamborghiniGT3_Fuji_R_1.42.svm', 'P1Doks_LamborghiniGT3_Fuji_WetR_1.42.svm', 'P1Doks_MercedesGT3_Fuji_1.42_E.svm', 'P1Doks_MercedesGT3_Fuji_1.42_R.svm', 'P1Doks_MercedesGT3_Fuji_1.42_Safe_E.svm', 'P1Doks_MercedesGT3_Fuji_1.42_Safe_R.svm', 'P1Doks_MercedesGT3_Fuji_1.42_Wet_R.svm']


# Сетапы LMP2 и LMGT3 с ultimatesetuphub.com (версии игры 1.3 и новее): setups/<папка трассы>/<файл>.svm → ключ машины из самого файла
PACK_INDEX = {
 'Bahrain/BSR 992 BAHRAIN V1.3.3 R1.svm':'911',
 'Bahrain/BSR 992 BAHRAIN V1.4.3 R3.svm':'911',
 'Bahrain/BSR RF-F BAHRAIN R1 V1.4.3.svm':'rcf',
 'Bahrain/LMP2_ELMS_Bahrain_1.3.1.svm':'oreca',
 'Circuit De Barcelona/BSR 296 Barcelona R1 v1.3.svm':'296',
 'Circuit De Barcelona/BSR 992 Barcelona R1 v1.3.0.svm':'911',
 'Circuit De Barcelona/BSR 992 Barcelona R2 v1.4.3.svm':'911',
 'Circuit De Barcelona/BSR LMP2 ELMS BARC R.svm':'oreca',
 'Circuit De Barcelona/BSR RCF Barcelona R1 v1.3.0 (2).svm':'rcf',
 'Circuit De Barcelona/BSR RCF Barcelona R1 v1.3.0.svm':'rcf',
 'Circuit De Barcelona/LWK_LMP2_ELMS_Barcelona_R3.svm':'oreca',
 'Circuit Of The Americas/GT3_720SEvo_Balanced_Cota.svm':'720s',
 'Circuit Of The Americas/LWK_LMP2_ELMS_COTA_WR2.svm':'oreca',
 'Circuit Of The Americas/SCARWEC - 2024 Career Setup @ COTA 22C.svm':'911',
 'Daytonarc/BSR 296 DAYTONA R1 V1.4.0.svm':'296',
 'Daytonarc/BSR 992 DAYTONA R1 V1.4.svm':'911',
 'Daytonarc/BSR LMP2 WEC DAYTONA R V1.4.0.svm':'oreca',
 'Daytonarc/BSR RC-F DAYTONA R1 v1.4.0.svm':'rcf',
 'Daytonarc/BSR Z06 DAYTONA R1 V1.4.0.svm':'z06',
 'Daytonarc/GoodTopSpeedGoodCorner.svm':'296',
 'Daytonarc/Porsche gt3 R.svm':'911',
 'Fuji/BSR 296 Fuji R1 v1.3.2.svm':'296',
 'Fuji/BSR 992 FUJI R1 v1.4.2.svm':'911',
 'Fuji/BSR RC-F FUJI R1 v1.4.2.svm':'rcf',
 'Fuji/FordGT3_Fuji_R_V1.3.3.svm':'mustang',
 'Fuji/LWK LMP2 ELMS Fuji R.svm':'oreca',
 'Fuji_Cl/WM 720S EVO FUJIClassic Race.svm':'720s',
 'Fuji_Cl/WM Z06 FUJI Classic Race.svm':'z06',
 'Imola/BRN Setups (1.3) - Imola (LMP2 ELMS).svm':'oreca',
 'Imola/BSR 992 IMOLA R1 v1.3.2.svm':'911',
 'Imola/BSR Z06 IMOLA V1.3.3 R1.svm':'z06',
 'Imola/Calegan 1.3.1_RCF_IMO_R.svm':'rcf',
 'Imola/LWK_LMP2_ELMS_Imola_R_2.svm':'oreca',
 'Imola/better than stock setup_AMG_Imola.svm':'amg',
 'Interlagos/1.35.020 ferko gt3 new.svm':'296',
 'Interlagos/BNRS (v1.4.3) - Interlagos (GT3 296).svm':'296',
 'Interlagos/BSR 992 INTERLAGOS V1.3.3 R1.svm':'911',
 'Interlagos/BSR FC-F INTERLAGOS V1.3.3 R1.svm':'rcf',
 'Interlagos/BSR LMP2 ELMS INTERLAGOS R V1.3.3.svm':'oreca',
 'Lagunaseca/BSR 992 LAGUNA V1.4.0 R2.svm':'911',
 'Lagunaseca/BSR LMP2 WEC LAGUNA R V1.4.0.svm':'oreca',
 'Lagunaseca/S1232 LMP2 ELMS Laguna R v1.4.svm':'oreca',
 'Lemans/2.4 Special Event Race.svm':'911',
 'Lemans/BRNS (v1.4.3) - Le Mans (GT3 296).svm':'296',
 'Lemans/BSR RCF LEMANS R v1.4.3.svm':'rcf',
 'Lemans/PKS LeMans 992 R v1.4.3.svm':'911',
 'Lemans/PKS RCF LEMANS R v1.4.3.svm':'rcf',
 'Lemans/Porsche.svm':'911',
 'Lemans/Safer but Faster Race.svm':'mustang',
 'Lemans/Starkey_Mustang_Race_LeMans-adjusted.svm':'mustang',
 'Longbeach/BSR 992 LONG BEACH R1 v1.4.2.svm':'911',
 'Longbeach/BSR RC-F LONG BEACH R1 V1.4.2.svm':'rcf',
 'Longbeach/BSR Z06 LB R01 v1.4.2.svm':'z06',
 'Longbeach/LMP2 LongB R V1.4.2.svm':'oreca',
 'Longbeach/LWK_LMP2_ELMS_LBeach_R1.svm':'oreca',
 'Longbeach/PKS Z06 LB R ESP v03.svm':'z06',
 'Monza/GT3_M4_Race_Monza.svm':'m4',
 'Monza/WM LAMBO MONZA R.svm':'huracan',
 'Monza/WM LMP2 WEC Monza Safe.svm':'oreca',
 'Monza/WM Z06 MON Race.svm':'z06',
 'Paulricard/BSR 992 PR 1A R1 v1.3.1.svm':'911',
 'Paulricard/BSR 992 PR 1A-V2 Q4 v1.3.1.svm':'911',
 'Paulricard/BSR LMP2 ELMS R PR 1A-V2.svm':'oreca',
 'Paulricard/LWK LMP2 ELMS PR 1A-V2 Q.svm':'oreca',
 'Paulricard/LWK LMP2 ELMS PR 1A-V2 R.svm':'oreca',
 'Portimao/BRN Setups (1.3) - Portimao (GT3 RCF).svm':'rcf',
 'Portimao/BSR 296 Portimao R1 v1.3.2.svm':'296',
 'Portimao/BSR 992 Portimao R1 v1.3.2.svm':'911',
 'Portimao/BSR 992 Portimao R1 v1.4.3.svm':'911',
 'Portimao/GT3_M4_Portimao.svm':'m4',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_E.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_Q.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_R.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_Safe_E.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_Safe_Q.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_Safe_R.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_Wet_E.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_Wet_Q.svm':'296',
 'Portimao/P1Doks_FerrariGT3_Portimao_1.43_Wet_R.svm':'296',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_E_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_Q_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_R_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_SafeE_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_SafeQ_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_SafeR_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_WetE_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_WetQ_1.43.svm':'huracan',
 'Portimao/P1Doks_LamborghiniGT3_Portimao_WetR_1.43.svm':'huracan',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_E.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_Q.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_R.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_Safe_E.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_Safe_Q.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_Safe_R.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_Wet_E.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_Wet_Q.svm':'amg',
 'Portimao/P1Doks_MercedesGT3_Portimao_1.43_Wet_R.svm':'amg',
 'Portimao/PKS 296 PORT R v1.4.3.svm':'296',
 'Portimao/PKS 720S PORT R v1.4.3.svm':'720s',
 'Portimao/PKS 992 PORT R v1.4.3.svm':'911',
 'Portimao/PKS AMG PORT R v1.4.3.svm':'amg',
 'Portimao/PKS AMV8 PORT R v1.4.3.svm':'vantage',
 'Portimao/PKS LAM PORT R v1.4.3.svm':'huracan',
 'Portimao/PKS LEX PORT R v1.4.3.svm':'rcf',
 'Portimao/PKS LMP2ELMS PORT R v1.4.3.svm':'oreca',
 'Portimao/PKS M4 PORT R v1.4.3.svm':'m4',
 'Portimao/PKS STNG PORT R v1.4.3.svm':'mustang',
 'Portimao/PKS Z06 PORT R v1.4.3.svm':'z06',
 'Portimao/WIP Corvette.svm':'z06',
 'Portimao/WM LMP2ELMS Portimao Race.svm':'oreca',
 'Road Atlanta/BMW_M4_LMGT3_Road_Atlanta_SAFE_FINAL.svm':'m4',
 'Road Atlanta/BSR 296 RD ATLANTA R1 v1.4.2.svm':'296',
 'Road Atlanta/BSR ASTON GT3 RATL R v1.4.2.svm':'vantage',
 'Road Atlanta/BSR LMP2 ELMS ROAD ATLANTA R V1.4.2.svm':'oreca',
 'Road Atlanta/BSR LMP2 WEC ROAD ATLANTA R V1.4.2.svm':'oreca',
 'Road Atlanta/BSR RD ATLANTA 992 R1 V1.4.2.svm':'911',
 'Road Atlanta/LPDW Racing Team RA Macca 1.4.4.svm':'720s',
 'Road Atlanta/HYMO 1.4.3 296 RATL CQ.svm':'296',
 'Road Atlanta/HYMO 1.4.3 296 RATL CR.svm':'296',
 'Road Atlanta/HYMO 1.4.3 296 RATL EQ.svm':'296',
 'Road Atlanta/HYMO 1.4.3 296 RATL ER.svm':'296',
 'Road Atlanta/HYMO 1.4.3 296 RATL WQ.svm':'296',
 'Road Atlanta/HYMO 1.4.3 296 RATL WR.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_E.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_Q.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_R.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_Safe_E.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_Safe_Q.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_Safe_R.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_Wet_E.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_Wet_Q.svm':'296',
 'Road Atlanta/P1Doks_FerrariGT3_RoadAtlanta_1.43_Wet_R.svm':'296',
 'Road Atlanta/HYMO 1.4.2 HUR RATL CQ.svm':'huracan',
 'Road Atlanta/HYMO 1.4.2 HUR RATL CR.svm':'huracan',
 'Road Atlanta/HYMO 1.4.2 HUR RATL EQ.svm':'huracan',
 'Road Atlanta/HYMO 1.4.2 HUR RATL ER.svm':'huracan',
 'Road Atlanta/HYMO 1.4.2 HUR RATL WQ.svm':'huracan',
 'Road Atlanta/HYMO 1.4.2 HUR RATL WR.svm':'huracan',
 'Road Atlanta/P1Doks_LamborghiniGT3_RoadAtlanta_E_1.42.svm':'huracan',
 'Road Atlanta/P1Doks_LamborghiniGT3_RoadAtlanta_Q_1.42.svm':'huracan',
 'Road Atlanta/P1Doks_LamborghiniGT3_RoadAtlanta_SafeE_1.42.svm':'huracan',
 'Road Atlanta/P1Doks_LamborghiniGT3_RoadAtlanta_SafeQ_1.42.svm':'huracan',
 'Road Atlanta/P1Doks_LamborghiniGT3_RoadAtlanta_WetE_1.42.svm':'huracan',
 'Road Atlanta/P1Doks_LamborghiniGT3_RoadAtlanta_WetQ_1.42.svm':'huracan',
 'Road Atlanta/PKS 296 RATL R v1.4.3.svm':'296',
 'Road Atlanta/PKS 720S RATL R v1.4.3.svm':'720s',
 'Road Atlanta/PKS 992 RATL R v1.4.3.svm':'911',
 'Road Atlanta/PKS AMG RATL R v1.4.3.svm':'amg',
 'Road Atlanta/PKS ASTON GT3 RATL R v1.4.2.svm':'vantage',
 'Road Atlanta/PKS LAM RATL R v1.4.3.svm':'huracan',
 'Road Atlanta/PKS LEX RATL R v1.4.3.svm':'rcf',
 'Road Atlanta/Safe120.svm':'296',
 'Road Atlanta/WM LMP2 WEC RoadAtlanta Quali.svm':'oreca',
 'Road Atlanta/WM LMP2 WEC RoadAtlanta Race.svm':'oreca',
 'Sebring/BRN Setups (1.3) - Sebring (LMP2 ELMS).svm':'oreca',
 'Sebring/GT3_FM_Balanced_Sebring.svm':'mustang',
 'Sebring/NOVID 720S EVO Sebring v1.3.3.1.svm':'720s',
 'Sebring/SCARWEC - 2024 Career Setup @ Sebring 29C.svm':'911',
 'Silverstone/BSR 992 SILVERSTONE R1 v1.4.1.svm':'911',
 'Silverstone/CDA3_LAM_SIL_S01.svm':'huracan',
 'Spa/BRN Setups (1.3) - Spa-Francorchamps (GT3 M4).svm':'m4',
 'Spa/BRN Setups (1.3) - Spa-Francorchamps (GT3 RCF).svm':'rcf',
 'Spa/BSR 992 SPA v1.3.2 R2.svm':'911',
 'Spa/BSR LMP2 ELMS SPA R V1.4.svm':'oreca',
 'Spa/BSR RC-F SPA R1 v1.4.0.svm':'rcf',
 'Spa/GT3_M4_Balanced_Spa.svm':'m4',
 'Spa/GT3_RCF_Balanced_Spa2.svm':'rcf',
 'Spa/LWK LMP2 ELMS SPA R 1.svm':'oreca',
 'Spa/Macca Spa Q v1.4.1.svm':'720s',
 'Spa/Macca Spa R v1.4.1.svm':'720s',
 'Spa/Spa 6 Hour Race.svm':'rcf',
}


def pack_index_refs(folder, key):
    """Пути сетапов из PACK_INDEX для трассы (папка Settings) и машины (ключ): ['Spa/файл.svm', ...]."""
    out = []
    for ref, k in PACK_INDEX.items():
        if k == key and track_folder(ref.split("/", 1)[0]) == folder:
            out.append(ref)
    return sorted(out)


def download_pack(settings_root, track, vehicle, tree_fn=None, get_fn=None):
    """Скачивает подходящие сетапы из папки setups/ репозитория лаунчера. Возвращает {'saved','skipped','folder'}."""
    tree_fn = tree_fn or fetch_json
    get_fn = get_fn or fetch_bytes
    folder, key = track_folder(track), car_key(vehicle)
    if not folder or not key:
        return {"saved": [], "skipped": [], "folder": None}
    try:
        tree = tree_fn(PACK_TREE_URL)
        names = [t["path"].split("/", 1)[1] for t in tree.get("tree", [])
                 if t.get("type") == "blob" and t["path"].startswith(PACK_DIR + "/") and t["path"].count("/") == 1]
        if not names:
            raise ValueError("пусто")
    except Exception:
        names = list(PACK_KNOWN)
    saved, skipped, dest = [], [], None
    refs = [n for n in sorted(names) if n.lower().endswith(".svm") and file_track(n) == folder and car_key(n) == key]
    refs += pack_index_refs(folder, key)
    for ref in refs:
        n = ref.rsplit("/", 1)[-1]
        if dest is None:
            dest = settings_track_dir(settings_root, folder)
            os.makedirs(dest, exist_ok=True)
        target = os.path.join(dest, n)
        if os.path.exists(target):
            skipped.append(n)
            continue
        data = get_fn(PACK_RAW_URL + PACK_DIR + "/" + urllib.parse.quote(ref))
        if not looks_like_svm(data):
            continue
        with open(target, "wb") as f:
            f.write(data)
        saved.append(n)
    return {"saved": saved, "skipped": skipped, "folder": dest}


# --- Выбор сетапов вручную: сначала список кандидатов, потом установка только отмеченных ---
# User-facing choices for finding setups without entering a live session.
SETUP_TRACKS = ("Bahrain", "Barcelona", "Circuit of the Americas", "Daytona", "Fuji", "Fuji Speedway Classic", "Imola",
                "Indianapolis Road Course", "Interlagos", "Laguna Seca", "Le Mans", "Long Beach", "Monza", "Paul Ricard",
                "Portimão", "Qatar", "Road Atlanta", "Sebring", "Silverstone", "Spa-Francorchamps",
                "Watkins Glen International", "Watkins Glen Short")
SETUP_CARS = ("Aston Martin Vantage LMGT3", "BMW M4 LMGT3", "Chevrolet Corvette Z06 LMGT3.R", "Ferrari 296 LMGT3",
              "Ford Mustang LMGT3", "Lamborghini Huracán LMGT3", "Lexus RC F LMGT3", "McLaren 720S LMGT3",
              "Mercedes-AMG LMGT3", "Porsche 911 GT3 R", "Alpine A424", "Aston Martin Valkyrie AMR-LMH",
              "BMW M Hybrid V8", "Cadillac V-Series.R", "Ferrari 499P", "Genesis GMR-001", "Glickenhaus SCG 007",
              "Isotta Fraschini Tipo 6", "Lamborghini SC63", "Peugeot 9X8", "Porsche 963", "Toyota GR010 Hybrid",
              "Vanwall Vandervell 680", "Oreca 07 Gibson LMP2", "ADESS AD25", "Duqueine D09", "Ginetta G61-LT-P3",
              "Ligier JS P325", "Aston Martin Vantage GTE", "Chevrolet Corvette C8.R", "Ferrari 488 GTE",
              "Porsche 911 RSR-19", "Chevrolet Camaro ZL1")


SOURCE_LABELS = {"local": "Из ваших папок", "pack": "Набор лаунчера", "net": "GitHub · seralaci",
                 "ultimate": "Ultimate Setup Hub / LMUHub", "tsr": "Transatlantic Sim Racing", "parc": "Parc Ferme"}


def candidates(settings_root, track, vehicle, local_dirs, tree_fn=None, include_community=False):
    """Список подходящих сетапов без скачивания: [{'source','name','ref','exists'}]. Одинаковые имена берутся один раз (свои папки главнее)."""
    tree_fn = tree_fn or fetch_json
    folder = track_folder(track)
    dest = settings_track_dir(settings_root, folder) if folder else None
    seen, out, errors = set(), [], []

    def add(source, name, ref):
        key = name.lower()
        if key in seen:
            return
        seen.add(key)
        out.append({"source": source, "name": name, "ref": ref,
                    "exists": bool(dest and os.path.exists(os.path.join(dest, name)))})
    try:
        for p in local_files(local_dirs, track, vehicle):
            add("local", os.path.basename(p), p)
    except Exception as e:
        errors.append(f"свои папки: {e}")
    key = car_key(vehicle)
    if folder and key:
        try:
            try:
                tree = tree_fn(PACK_TREE_URL)
                names = [t["path"].split("/", 1)[1] for t in tree.get("tree", [])
                         if t.get("type") == "blob" and t["path"].startswith(PACK_DIR + "/") and t["path"].count("/") == 1]
                if not names:
                    raise ValueError("пусто")
            except Exception:
                names = list(PACK_KNOWN)
            for n in sorted(names):
                if n.lower().endswith(".svm") and file_track(n) == folder and car_key(n) == key:
                    add("pack", n, n)
            for ref in pack_index_refs(folder, key):
                add("pack", ref.rsplit("/", 1)[-1], ref)
        except Exception as e:
            errors.append(f"набор: {e}")
    try:
        try:
            tree = tree_fn(TREE_URL)
            paths = [t["path"] for t in tree.get("tree", []) if t.get("type") == "blob"]
            if not paths:
                raise ValueError("пустой список")
        except Exception:
            paths = list(KNOWN_PATHS)
        nf, files, err = plan(paths, track, vehicle)
        if not err:
            for pth in files:
                add("net", pth.split("/", 1)[1], pth)
            folder = folder or nf
    except Exception as e:
        errors.append(f"репозиторий: {e}")
    if include_community and folder and key:
        from yassno_setup_sources import community_candidates
        entries, remote_errors = community_candidates(track, vehicle)
        errors.extend(remote_errors)
        for entry in entries:
            # Keep source attribution even if two communities use the same filename.
            name = entry["name"]
            entry["exists"] = bool(dest and os.path.exists(os.path.join(dest, name)))
            out.append(entry)
    return {"items": out, "folder": folder, "errors": errors}


def install_selected(settings_root, track, items, get_fn=None):
    """Ставит только выбранные: items — элементы из candidates(). Не перезаписывает. Возвращает {'saved','skipped','failed','folder'}."""
    get_fn = get_fn or fetch_bytes
    folder = track_folder(track)
    saved, skipped, failed = [], [], []
    dest = settings_track_dir(settings_root, folder) if folder else None
    for it in items:
        name = it["name"]
        if dest is None or it.get("external") or not name.lower().endswith(".svm") or os.path.basename(name) != name or "\\" in name or ":" in name:
            failed.append(name)
            continue
        os.makedirs(dest, exist_ok=True)
        target = os.path.join(dest, name)
        if os.path.exists(target):
            skipped.append(it["name"])
            continue
        try:
            if it["source"] == "local":
                with open(it["ref"], "rb") as f:
                    data = f.read()
            elif it["source"] == "pack":
                data = get_fn(PACK_RAW_URL + PACK_DIR + "/" + urllib.parse.quote(it["ref"]))
            elif it["source"] == "net":
                data = get_fn(RAW_URL + urllib.parse.quote(it["ref"]))
            elif it["source"] in ("ultimate", "tsr"):
                data = get_fn(it["ref"])
            else:
                failed.append(name)
                continue
            header = next((line for line in data[:800].decode("utf-8-sig", "ignore").splitlines()
                           if line.lstrip().startswith("VehicleClassSetting")), "")
            if not looks_like_svm(data) or (it.get("car_key") and car_key(header) != it["car_key"]):
                failed.append(it["name"])
                continue
            with open(target, "xb") as f:
                f.write(data)
            saved.append(name)
        except FileExistsError:
            skipped.append(name)
        except Exception:
            failed.append(name)
    return {"saved": saved, "skipped": skipped, "failed": failed, "folder": dest}

"""Local-only bridge to the guarded Yassno LTS service."""
import base64
import hashlib
import io
import zipfile
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import tempfile
import urllib.request
from pathlib import Path


HERE = Path(__file__).resolve().parent
BUNDLED_LTS = HERE / 'cache' / 'lts-engine'
DEFAULT_LTS = BUNDLED_LTS
LEGACY_HISTORY = Path.home() / 'Documents' / 'Codex' / 'Yassno-LTS' / 'history'
BUNDLE_FILES = frozenset(('server.cjs', 'queue.cjs', 'scan.cjs', 'engine.cjs', 'model.cjs', 'learn.cjs',
                          'locations.cjs', 'track.cjs', 'telemetry.cjs', 'search.cjs', 'journal.cjs', 'pilot.cjs', 'stints.cjs', 'pit.cjs',
                          'physics.cjs', 'Guard.cs', 'guard.exe', 'index.html', 'ui.js', 'profiles.js'))


DAM_URL = "https://forum.studio-397.com/index.php?attachments/rf2_damplugin_v0_931_manualinstall-zip.51620/"
DAM_ZIP = "72ee45348087a319e218b6f5b4d4ffa5c90b1c87d7ec8b89b674247cba917c53"
DAM_DLL = "e78f12b1489ece6bcc8980c6074ca9b748c7c8f5199a2547075ba2774efbdcd0"
DAM_NAME = "DAMPlugin.dll"


def dam_files(root):
    root = Path(root)
    player = root / "UserData" / "player"
    return root / "Bin64" / "Plugins" / DAM_NAME, player / "CustomPluginVariables.JSON", player / "DAMPlugin.ini"


def disabled_dam_path(root):
    return Path(root) / "Bin64" / (DAM_NAME + ".lts-disabled")


def move_dam(root, require_closed, *, disable):
    """Move only DAMPlugin outside Plugins, preserving the original DLL and settings."""
    root = Path(root).resolve()
    dll = dam_files(root)[0]
    saved = disabled_dam_path(root)
    src, dst = (dll, saved) if disable else (saved, dll)
    if not (root / "Bin64/rFactor2.exe").is_file() or not src.is_file():
        raise ValueError(f"Проверь папку rFactor 2. Не найден {src}")
    if any(p.resolve() != p for p in (src, dst)):
        raise ValueError("Проверь пути DAMPlugin в папке игры")
    if dst.exists():
        raise FileExistsError(f"Файл уже существует. Сохрани обе версии DAMPlugin вручную: {dst}")
    require_closed()
    src.rename(dst)


def dam_status(root):
    dll, config, ini = dam_files(root)
    if not dll.is_file():
        if disabled_dam_path(root).is_file():
            return "Вернуть DAMPlugin"
        return "Установить DAMPlugin"
    if config.exists():
        try:
            values = json.loads(config.read_text(encoding="utf-8-sig"))
            enabled = next((v for k, v in values.items() if k.lower() == DAM_NAME.lower()), {})
            if not any(k.strip() == "Enabled" and v == 1 for k, v in enabled.items()):
                return "Включить DAMPlugin"
        except (OSError, ValueError, AttributeError):
            return "Проверить DAMPlugin"
    if ini.is_file():
        raw = ini.read_bytes()
        if re.search(rb'(?im)^\s*(?:Save Setup File\s*=\s*0|Append laptime to setup\s*=\s*1|Active on startup\s*=\s*2)\b', raw):
            return "Настроить DAMPlugin"
    return "DAMPlugin установлен"


def dam_archive(content):
    if hashlib.sha256(content).hexdigest() != DAM_ZIP:
        raise ValueError("Контрольная сумма архива DAMPlugin 0.931 не совпала")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        files = {}
        for entry in archive.infolist():
            name = entry.filename
            if name == 'Bin64/Plugins/DAMPlugin.dll' or re.fullmatch(r'PluginData/DAMPlugin/Sounds/(?:Beeps|Female|Male)/[A-Za-z]+\.wav', name):
                if entry.file_size > 1024 * 1024 or name in files:
                    raise ValueError("Некорректный архив DAMPlugin")
                files[name] = archive.read(entry)
    if hashlib.sha256(files.get('Bin64/Plugins/DAMPlugin.dll', b'')).hexdigest() != DAM_DLL:
        raise ValueError("Контрольная сумма DAMPlugin.dll не совпала")
    return files


def install_dam(root, require_closed, archive_path=None):
    """Called from LTS on explicit install. Keep the player's files and existing plugin version."""
    root = Path(root).resolve()
    dll, config, ini = dam_files(root)
    if not (root / "Bin64/rFactor2.exe").is_file() or not config.parent.is_dir():
        raise ValueError("Проверь папку rFactor 2")
    require_closed()
    payload = {}
    if not dll.exists():
        if disabled_dam_path(root).exists():
            raise ValueError("DAMPlugin отключён. Чтобы вернуть DLL, нажми «Вернуть DAMPlugin».")
        if archive_path:
            content = Path(archive_path).read_bytes()
        else:
            with urllib.request.urlopen(DAM_URL, timeout=40) as response:
                content = response.read(4 * 1024 * 1024)
        payload = dam_archive(content)
    require_closed()
    text = config.read_text(encoding="utf-8-sig") if config.exists() else "{}"
    try:
        values = json.loads(text)
        name = next((k for k in values if k.lower() == DAM_NAME.lower()), DAM_NAME)
        plugin = values.setdefault(name, {})
        key = next((k for k in plugin if k.strip() == "Enabled"), " Enabled")
        plugin[key] = 1
    except (ValueError, AttributeError, TypeError) as err:
        raise ValueError("Проверь CustomPluginVariables.JSON в папке игрока") from err
    updates = {}
    if values != json.loads(text):
        updates[config] = (json.dumps(values, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    if ini.exists():
        before = ini.read_bytes()
        after = before
        for key, value in ((b'Save Setup File', b'1'), (b'Append laptime to setup', b'0'), (b'Active on startup', b'1')):
            after = re.sub(rb'(?im)^(\s*'+key+rb'\s*=\s*)\d+', lambda m:m[1]+value, after)
        if before != after:
            updates[ini] = after
    for name, body in payload.items():
        dest = root / name
        if not dest.exists():
            updates[dest] = body
    backups = {}
    with tempfile.TemporaryDirectory(dir=root) as td:
        staged = []
        for i, (dst, body) in enumerate(updates.items()):
            if root not in dst.resolve().parents:
                raise ValueError("Путь DAMPlugin выходит за папку игры")
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(td, str(i))
            tmp.write_bytes(body)
            if dst.exists():
                backup = dst.with_name(dst.name + '.lts-' + os.path.basename(td) + '.bak')
                shutil.copyfile(dst, backup)
                backups[dst] = backup
            staged.append((dst, tmp))
        require_closed()
        changed = []
        try:
            for dst, tmp in staged:
                if dst in backups:
                    os.replace(tmp, dst)
                else:
                    tmp.rename(dst)
                changed.append(dst)
        except OSError:
            for dst in reversed(changed):
                if dst in backups:
                    shutil.copyfile(backups[dst], dst)
                else:
                    dst.unlink(missing_ok=True)
            raise
    return 'DAMPlugin включён. Запусти rFactor 2, проедь полный круг и вернись в боксы.'


def prepare_bundle(path=BUNDLED_LTS, bundle=HERE / 'lts_engine_bundle.txt'):
    raw = base64.b64decode(bundle.read_text(encoding='ascii').strip(), validate=True)
    digest = hashlib.sha256(raw).hexdigest()
    marker = path / '.bundle-version'
    if marker.is_file() and marker.read_text(encoding='ascii') == digest and all((path / n).is_file() for n in BUNDLE_FILES):
        return
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if set(archive.namelist()) != BUNDLE_FILES or len(archive.namelist()) != len(BUNDLE_FILES):
            raise ValueError('Некорректный архив LTS')
        path.mkdir(parents=True, exist_ok=True)
        for name in BUNDLE_FILES:
            data = archive.read(name)
            target = path / name
            temp = path / (name + '.new')
            temp.write_bytes(data)
            os.replace(temp, target)
    marker.write_text(digest, encoding='ascii')
PROFILES = ('Race', 'Qualifying', 'Stable', 'Personal', 'Experimental')
TRACK = re.compile(r'AOS_[A-Za-z0-9_]+\Z')


NODE_VERSION = '24.24.0'
NODE_SHA256 = '48d1892809ac34d21aed7b21b3fbf6d6a4273b34a6637215e02f2d8fcefcb38e'
NODE_URL = f'https://nodejs.org/dist/v{NODE_VERSION}/win-x64/node.exe'
NODE_DIR = Path(os.environ.get('LOCALAPPDATA') or HERE / 'cache') / 'Yassno' / 'node' / NODE_VERSION


def import_old_history(source, destination):
    """Keep earlier Ferrari feedback when upgrading from the standalone engine."""
    if not source.is_dir() or destination.exists():
        return
    with tempfile.TemporaryDirectory(dir=destination.parent) as stage:
        for folder in source.iterdir():
            if not folder.is_dir() or not TRACK.fullmatch(folder.name):
                continue
            for file in folder.iterdir():
                if not file.is_file() or not re.fullmatch(r'(?:forecasts|[a-f0-9]{64})\.json', file.name):
                    continue
                target = Path(stage, folder.name, file.name)
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(file, target)
        os.replace(stage, destination)


def node_ready(exe):
    if not exe or not Path(exe).is_file():
        return False
    try:
        version = subprocess.check_output([str(exe), '--version'], timeout=5, stderr=subprocess.DEVNULL,
                                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return int(version.strip().removeprefix(b'v').split(b'.')[0]) >= 18
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def ensure_node(notify=None):
    target = NODE_DIR / 'node.exe'
    candidates = [shutil.which('node.exe'), Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'nodejs/node.exe',
                  Path(os.environ.get('LOCALAPPDATA', str(HERE))) / 'Programs/nodejs/node.exe']
    for candidate in candidates:
        if node_ready(candidate):
            return str(candidate)
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == NODE_SHA256 and node_ready(target):
        return str(target)
    if notify:
        notify('Скачиваю Node.js для инженера с nodejs.org…')
    NODE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=NODE_DIR) as stage:
        temp = Path(stage) / 'node.exe'
        digest = hashlib.sha256()
        try:
            with urllib.request.urlopen(NODE_URL, timeout=60) as response, temp.open('wb') as out:
                while chunk := response.read(1024 * 1024):
                    if out.tell() + len(chunk) > 160 * 1024 * 1024:
                        raise RuntimeError('Слишком большой файл Node.js')
                    digest.update(chunk)
                    out.write(chunk)
        except OSError as exc:
            raise RuntimeError(f'Не удалось скачать Node.js. Проверь интернет и нажми «Обновить». {exc}') from exc
        if digest.hexdigest() != NODE_SHA256:
            raise RuntimeError('Контрольная сумма Node.js не совпала. Повтори загрузку кнопкой «Обновить».')
        if not node_ready(temp):
            raise RuntimeError('Не удалось запустить Node.js для Windows x64')
        os.replace(temp, target)
    return str(target)


class LTSClient:
    def __init__(self, path=DEFAULT_LTS):
        self.path = Path(path)
        self.process = None
        self.url = None
        self.root = None
        self.lock = threading.Lock()
        self.notify = None
        self.node = None

    def _start(self, root):
        if self.process and self.process.poll() is None and self.url and self.root == root:
            return
        self.close()
        if self.path == BUNDLED_LTS:
            prepare_bundle(self.path)
            import_old_history(LEGACY_HISTORY, self.path / "history")
        if not (self.path / 'server.cjs').is_file():
            raise RuntimeError('Не найден server.cjs в папке LTS')
        if not (self.path / 'guard.exe').is_file():
            raise RuntimeError('Не найден guard.exe — расчёт недоступен')
        if not self.node or not Path(self.node).is_file():
            self.node = ensure_node(self.notify)
        env = dict(os.environ, RF2_ROOT=str(root), YASSNO_STATS=str(HERE / "stats"))
        self.process = subprocess.Popen([self.node, 'server.cjs'], cwd=self.path, env=env,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        lines = queue.Queue()
        proc = self.process
        threading.Thread(target=lambda: lines.put(proc.stdout.readline()), daemon=True).start()
        try:
            url = lines.get(timeout=10).strip()
            if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}/[a-f0-9-]{36}/', url):
                raise RuntimeError('LTS не сообщил локальный адрес')
        except Exception:
            self.close()
            raise
        self.url, self.root = url, root

    def request(self, root, route, version=None):
        with self.lock:
            self._start(root)
            headers = {'X-Version': str(version or 0)}
            request = urllib.request.Request(self.url + route, headers=headers)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(request, timeout=8) as response:
                    return json.load(response)
            except OSError:
                self.close()
                raise

    def close(self):
        proc, self.process = self.process, None
        self.url = None
        if proc and proc.poll() is None:
            proc.terminate()


def settings_folder(lts_path, game_root, track_id):
    if not TRACK.fullmatch(track_id or ''):
        raise ValueError('Не определена трасса AOS')
    root = Path(game_root) / 'UserData' / 'player' / 'Settings'
    if not root.is_dir():
        raise ValueError('Не найдена папка Settings rFactor 2')
    installed = Path(game_root) / 'Installed' / 'Locations' / track_id
    versions = [v.name for v in installed.iterdir() if v.is_dir() and re.fullmatch(r'\d+(?:\.\d+)*', v.name)]
    if not versions:
        raise ValueError('Не найдена версия трассы')
    version = max(versions, key=lambda v: tuple(map(int, v.split('.'))))
    gdb = Path(lts_path) / 'data' / 'tracks' / track_id / version / (track_id + '.gdb')
    match = re.search(r'^\s*SettingsFolder\s*=\s*([A-Za-z0-9_ -]+)', gdb.read_text(encoding='latin1'), re.M | re.I)
    folder = match.group(1).strip() if match else track_id
    target = root / folder
    if target.resolve().parent != root.resolve():
        raise ValueError('Некорректная папка сетапов')
    return target


# (symptom, what the driver feels, how to check the hypothesis)
ISSUES = {
    "pushIn": ("Сносит перед на входе", "Вход",
               "Тормози с той же отметки. Уменьшился ли доворот руля к апексу при той же скорости?"),
    "pushMid": ("Сносит перед в середине", "Апекс",
                "Сравни скорость на апексе. Удерживается ли внутренняя линия без дополнительного поворота руля?"),
    "looseIn": ("Зад срывается на входе", "Вход",
                "Повтори сброс газа и отпускание тормоза. Приходится ли ловить зад до апекса?"),
    "looseOut": ("Зад срывается на газу", "Выход",
                 "Открой газ с той же точки. Сравни, сколько раз нужно отпустить газ или ловить машину рулём."),
    "pushOut": ("На газу выносит наружу", "Выход",
                "При одинаковой точке открытия газа сравни ширину выхода и скорость в конце поребрика."),
    "locks": ("Блокируются колёса", "Торможение",
              "При том же топливе тормози с привычной отметки. Сравни блокировки и скорость в точке поворота."),
    "straight": ("Не хватает скорости на прямой", "Прямая",
                 "Сравни скорость перед торможением без слипстрима. Если машина в отсечке, сначала проверь передачи."),
}


def save_driver_issue(engine, track, session, issue):
    """Keep feedback for this vehicle and recording across engine updates."""
    car, sid = session.get("car", ""), session.get("id", "")
    if not (TRACK.fullmatch(track or "") and re.fullmatch(r"[A-Z]+_RP94_\d{2}", car)
            and re.fullmatch("[a-f0-9]{16}", sid) and issue in ("", *ISSUES)):
        raise ValueError("Выбери выезд, машину и проблему из списка")
    target = Path(engine, "pilot", track, car, sid + ".json")
    if not issue:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        tmp = Path(stage, "driver.json")
        tmp.write_text(json.dumps({"issue": issue, "stamp": session["stamp"]}, allow_nan=False), encoding="utf-8")
        os.replace(tmp, target)


def race_history_text(data):
    history = data.get("raceHistory") or {}
    if not history.get("series"):
        return "Гонка · пока нет серий от 5 кругов. Подбор по модели и отдельным кругам."
    if not history.get("base"):
        return (f"Гонка · серий на трассе: {history['series']}. Для базового сетапа данных за 5 кругов подряд нет. "
                "Выбери выезд с серией и нажми «Рассчитать от А».")
    observed = (f"Гонка · серий на базе: {history['base']} из {history['outings']} выездов   ·   "
                f"разброс {history['sigma']:.3f} с   ·   конец − начало {history['fade']:+.3f} с")
    if history.get("wear") is not None:
        observed += f"   ·   износ нагруженной шины {history['wear']:.2f} п.п./кр."
    if history.get("caution"):
        observed += f"\nПо серии повышен вес стабильности. Штраф за риск выбранного варианта: +{history.get('riskCost',0):.3f} с/кр."
    extra = history.get("applied")
    if extra:
        observed += (f"\nУчтено пар: {extra['count']}   ·   разница темпа {extra['pace']:+.3f} с/кр.   ·   "
                     f"разница разброса {extra['sigma']:+.3f} с   ·   поправка к оценке {extra['correction']:+.3f} с/кр.")
    elif history.get("tested"):
        observed += f"\nСравнил вариантов: {history['tested']}. Для выбранного сетапа прямой пары нет."
    elif history.get("matched"):
        observed += "\nПроверенные варианты вышли за ограничения поиска. Использую стабильность базы."
    else:
        observed += "\nДля прямого сравнения нужен второй сетап в схожих условиях."
    if history.get("changed"):
        observed += " История изменила выбор сетапа."
    return observed


def pilot_evidence(row, issue, length):
    """Summarise measured signals. Driver balance remains a subjective observation."""
    evidence = row.get("evidence") or {}
    bins = evidence.get("bins") or []
    if issue == "straight":
        return f"Максимум {row['max']:.1f} км/ч · на ограничителе {row.get('limit', 0):.1f} с. Проверь передачу и выход на прямую."
    if len(bins) != 8:
        return "Для разбора этого круга обнови телеметрию."
    key, label = {
        "pushIn": ("pushIn", "торможение с поворотом руля"),
        "looseIn": ("pushIn", "торможение с поворотом руля"),
        "pushMid": ("pushMid", "поворот на частичном газу"),
        "pushOut": ("pushOut", "газ больше 60% при повороте руля"),
        "looseOut": ("looseOut", "резкие сбросы газа в поворотах"),
        "locks": ("locks", "признаки блокировки при торможении"),
    }[issue]
    if issue == "locks" and not evidence.get("valid"):
        return "Нет надёжных данных о скорости колёс. По педали тормоза блокировку определить нельзя. Проверь по DAMPlugin."
    if issue == "looseOut" and evidence.get("valid") and any(b["spin"] for b in bins):
        key, label = "spin", "признаки пробуксовки задних колёс на газу"
    values = [b[key] for b in bins]
    if not sum(values):
        return f"Нет сигнала «{label}». Проверь, проявлялась ли проблема на лучшем круге."
    i = values.index(max(values))
    location = f"Участок {i+1} ({round(length*i/8)}–{round(length*(i+1)/8)} м)"
    signal = f"{label} · эпизодов за круг {sum(values)}" if key in ("locks", "spin", "looseOut") else label
    speed = (evidence.get("speed") or {}).get(issue)
    if speed:
        signal += f" · типичная скорость в этой фазе {speed:.0f} км/ч"
    return f"{location} · {signal}. Здесь сигнал встречался чаще всего. Баланс оценивает пилот."


def pilot_advice(issue, change):
    if not change:
        return "Подходящего шага нет в пределах сетапа и ограничений модели. Повтори выезд на базе."
    name, before, after = change
    if name == "Заднее крыло" and issue == "straight":
        why = "Меньше сопротивление на прямой. На входе в быстрые повороты зад может стать подвижнее."
    elif name == "Переднее крыло" and issue == "straight":
        why = "Меньше сопротивление на прямой. Проверь, не уходит ли перед наружу в быстрых поворотах."
    elif name == "Переднее крыло":
        why = "Больше прижима спереди в быстрых поворотах. Проверь устойчивость задней оси и скорость на прямой."
    elif name == "Заднее крыло":
        why = "Больше прижима сзади в быстрых поворотах. На прямой можно потерять скорость."
    elif issue == "locks":
        why = "Чуть ниже усилие при полном нажатии, меньше риск блокировки. Тормозной путь может вырасти."
    elif issue == "pushIn" and name == "Coast":
        why = "Меньше блокировка дифференциала на сбросе. Машина охотнее повернёт, зад может стать подвижнее."
    elif issue == "looseIn" and name == "Coast":
        why = "Больше блокировка дифференциала на сбросе. Зад может стать спокойнее, но вход шире."
    elif issue == "pushOut" and name == "Power":
        why = "Меньше блокировка дифференциала на газу. Легче держать дугу, но внутреннее колесо может буксовать."
    elif issue in ("looseIn", "looseOut"):
        why = "Более мягкий задний стабилизатор помогает сохранить зацеп сзади. Машина может хуже доворачивать."
    else:
        why = "Более мягкий передний стабилизатор поможет загрузить внутреннюю шину. Реакция на смену направления может замедлиться."
    name = {"Coast": "Блокировка на сбросе", "Power": "Блокировка на газу",
            "Стабилизатор зад": "Задний стабилизатор",
            "Стабилизатор перед": "Передний стабилизатор"}.get(name, name)
    return f"Попробуй: {name.lower()}   {before} → {after}.   {why}"


def attach_setup(engine, session, filename):
    sid = session.get("id", "")
    if session.get("source") != "launcher" or not re.fullmatch(r"[a-f0-9]{16}", sid):
        raise ValueError("Выбери запись лаунчера в списке A")
    src = Path(filename)
    if src.suffix.lower() != '.svm' or src.stat().st_size > 256 * 1024:
        raise ValueError("Выбери файл SVM")
    raw = src.read_bytes()
    car = session["car"].encode("ascii")
    if b'[GENERAL]' not in raw.upper() or b'FuelSetting=' not in raw:
        raise ValueError('Неполная запись SVM')
    if not re.search(rb'^\s*//VEH\s*=\s*(?:.*[\\/])?'+re.escape(car)+rb'\.VEH\s*$', raw, re.I | re.M):
        raise ValueError("Сетап от другой машины или номера")
    dest = Path(engine, "bases", sid + ".svm")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as stage:
        f = Path(stage, "setup.svm")
        f.write_bytes(raw)
        os.replace(f, dest)


def setup_bytes(data, profile):
    if profile not in (*PROFILES, 'Pilot'):
        raise ValueError('Неизвестный профиль')
    report = data['report']
    raw = base64.b64decode(report['variants'][profile]['svm'], validate=True)
    if not (0 < len(raw) < 256 * 1024 and b'[GENERAL]' in raw.upper()):
        raise ValueError('Неверный сетап AOS RP 94')
    vehicles = re.findall(rb'^\s*//(?:VEH\s*=\s*(?:.*[\\/])?|\s+)([A-Z]+_RP94_\d{2})\.VEH\s*$', raw.upper(), re.M)
    # Older reports were generated exclusively for Ferrari 27.
    if len(vehicles) != 1 or vehicles[0].decode('ascii') != data.get('car', 'FERRARI_RP94_27'):
        raise ValueError('Машина в сетапе не соответствует выбранному выезду')
    return raw


def install_setup(lts_path, game_root, data, profile):
    raw = setup_bytes(data, profile)
    report = data["report"]
    folder = settings_folder(lts_path, game_root, data['id'])
    folder.mkdir(exist_ok=True)
    name = 'LTS_' + data['id'][4:] + '_' + data.get('car', 'FERRARI_RP94_27').replace('_RP94_', '_') + '_' + profile + ('_Night' if report.get('deep') else '')
    for i in range(1000):
        dest = folder / (name + (f'_{i+1}' if i else '') + '.svm')
        try:
            file = dest.open('xb')
        except FileExistsError:
            continue
        try:
            with file:
                file.write(raw)
            return dest
        except OSError:
            dest.unlink(missing_ok=True)
            raise
    raise FileExistsError('Слишком много сохранённых копий')

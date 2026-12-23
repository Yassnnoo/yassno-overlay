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
import urllib.request
from pathlib import Path


LOCAL_LTS = Path.home() / 'Documents' / 'Codex' / 'Yassno-LTS'
HERE = Path(__file__).resolve().parent
BUNDLED_LTS = HERE / 'cache' / 'lts-engine'
DEFAULT_LTS = LOCAL_LTS if (LOCAL_LTS / 'server.cjs').is_file() else BUNDLED_LTS
BUNDLE_FILES = frozenset(('server.cjs', 'queue.cjs', 'scan.cjs', 'engine.cjs', 'model.cjs', 'learn.cjs',
                          'locations.cjs', 'track.cjs', 'telemetry.cjs', 'search.cjs', 'journal.cjs', 'pit.cjs',
                          'physics.cjs', 'Guard.cs', 'guard.exe', 'index.html', 'ui.js', 'profiles.js'))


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


class LTSClient:
    def __init__(self, path=DEFAULT_LTS):
        self.path = Path(path)
        self.process = None
        self.url = None
        self.root = None
        self.lock = threading.Lock()

    def _start(self, root):
        if self.process and self.process.poll() is None and self.url and self.root == root:
            return
        self.close()
        if self.path == BUNDLED_LTS:
            prepare_bundle(self.path)
        node = shutil.which('node.exe') or shutil.which('node')
        if not node:
            candidate = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'nodejs' / 'node.exe'
            node = str(candidate) if candidate.is_file() else None
        if not node or not (self.path / 'server.cjs').is_file():
            raise RuntimeError('Для LTS нужен Node.js (nodejs.org) и исправная папка движка')
        if not (self.path / 'guard.exe').is_file():
            raise RuntimeError('Не найден guard.exe — расчёт недоступен')
        env = dict(os.environ, RF2_ROOT=str(root))
        self.process = subprocess.Popen([node, 'server.cjs'], cwd=self.path, env=env,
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


def setup_bytes(data, profile):
    if profile not in PROFILES:
        raise ValueError('Неизвестный профиль')
    report = data['report']
    raw = base64.b64decode(report['variants'][profile]['svm'], validate=True)
    if not (0 < len(raw) < 256 * 1024 and b'FERRARI_RP94_27.VEH' in raw.upper() and b'[GENERAL]' in raw.upper()):
        raise ValueError('Неверный сетап Ferrari AOS RP 94')
    return raw


def install_setup(lts_path, game_root, data, profile):
    raw = setup_bytes(data, profile)
    report = data["report"]
    folder = settings_folder(lts_path, game_root, data['id'])
    folder.mkdir(exist_ok=True)
    name = 'LTS_' + data['id'][4:] + '_' + profile + ('_Night' if report.get('deep') else '')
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

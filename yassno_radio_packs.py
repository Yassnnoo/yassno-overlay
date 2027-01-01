"""Voice packs with automatic updates."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import random
import re
import shutil
import stat
import tempfile
import threading
import zipfile
import urllib.request

import yassno_settings as profiles
from yassno_radio_events import EVENTS


def voices_dir():
    return profiles.settings_dir().parent / "voices"


def voice_path():
    root = voices_dir()
    root.mkdir(exist_ok=True, parents=True)
    return root


@dataclass(frozen=True)
class Clip:
    path: Path
    explicit: bool
    processed: bool


@dataclass
class Pack:
    root: Path
    meta: dict
    events: dict
    preview: Clip | None

    @property
    def count(self):
        return sum(len(clips) for clips in self.events.values())


def clip_path(root, name):
    if not isinstance(name, str) or not name or len(name) > 160 or "\\" in name:
        raise ValueError("Неверное имя записи")
    parts = name.split("/")
    if any(not seg or seg in (".", "..") or seg.endswith((" ", ".")) or
           re.search(r'[<>:"|?*\\\x00-\x1f]', seg) for seg in parts):
        raise ValueError("Неверный путь в пакете")
    path = root.joinpath(*parts)
    if path.suffix.lower() not in (".wav", ".mp3"):
        raise ValueError("Нужен файл WAV или MP3")
    return path


def parse_clip(root, value, meta):
    if isinstance(value, str):
        value = {"file": value}
    if not isinstance(value, dict):
        raise ValueError("Описание записи не является объектом")
    path = clip_path(root, value.get("file"))
    attrs = [value.get(k, meta[k]) for k in ("explicit", "radio_processed")]
    if not all(type(v) is bool for v in attrs):
        raise ValueError("Проверь флаги обработки и лексики")
    return Clip(path, *attrs)


def read_pack(root):
    p = Path(root)
    file = p / "manifest.json"
    if file.stat().st_size > 1_000_000:
        raise ValueError("Слишком большой manifest.json")
    meta = json.loads(file.read_text("utf-8-sig"))
    if not isinstance(meta, dict) or not isinstance(meta.get("id"),str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", str(meta.get("id",""))):
        raise ValueError("Неверный ID пакета")
    for key in ("name", "language", "version", "author", "description"):
        if not isinstance(meta.get(key), str) or not meta[key].strip():
            raise ValueError("Не заполнено поле " + key)
    if not all(type(meta.get(k)) is bool for k in ("explicit", "radio_processed")):
        raise ValueError("Укажи explicit и radio_processed")
    clips = {}
    events = meta.get("events")
    if not isinstance(events, dict):
        raise ValueError("Нужен словарь events")
    for name, entries in events.items():
        if not isinstance(entries, list):
            raise ValueError(name + ": нужен список файлов")
        clips[name] = [parse_clip(p, v, meta) for v in entries]
    preview = parse_clip(p, meta["preview"], meta) if meta.get("preview") else None
    return Pack(p, meta, clips, preview)


def inspect_pack(pack, deep=False):
    """Report partial packs without disabling captions or the remaining clips."""
    from yassno_radio_audio import check_clip
    errors = []
    count = 0
    for key, entries in pack.events.items():
        if key not in EVENTS:
            errors.append(f"{key}: событие пока не поддерживается")
        for clip in entries:
            if clip.path.is_file():
                count += 1
            else:
                errors.append(f"{clip.path.name}: файл не найден")
    if deep:
        files = {c.path for entries in pack.events.values() for c in entries}
        if pack.preview:
            files.add(pack.preview.path)
            if not pack.preview.path.is_file():
                errors.append("Не найден файл preview")
        for file in files:
            try:
                if not file.resolve().is_relative_to(pack.root.resolve()):
                    raise ValueError("Ссылка вне каталога")
                if file.is_file():
                    check_clip(file)
                    if file.suffix.lower() == ".mp3" and os.name == "nt":
                        from yassno_radio_audio import decode
                        from threading import Event
                        if not decode(file, Event())[0]:
                            raise ValueError("Пустая запись")
            except (OSError, ValueError) as err:
                errors.append(f"{file.name}: {err}")
    return count, errors


def scan():
    packs, issues = {}, []
    for path in sorted(voice_path().iterdir()):
        if path.name.startswith(".") or not path.is_dir():
            continue
        try:
            pack = read_pack(path)
            if path.name != pack.meta["id"]:
                raise ValueError("Имя папки должно совпадать с id")
            packs[path.name] = pack
        except (ValueError, KeyError, TypeError, OSError) as exc:
            issues.append(f"{path.name}: {exc}")
    return packs, issues


PACK_VERSION = '0.6.19'
CATALOG = {
    'pro': ('Pro-0.6.19.zip', 6209741, 'f663ef5780b4418679e7efe2d05a5e97a0ab4ccc888e9d07f62b1188556ea1a1'),
    'katya': ('Katya-0.6.19.zip', 10708230, '7431405674be97b063ecfd55a5221af87d1674cc2d5397fd6a5c08539a35a551'),
    'pizdabol': ('Pizdabol-0.6.19.zip', 10759167, 'c623c6a0eb746735bdd75f29c9a1b161351548fccacffab1aacc1025d51c9e6a'),
}


pending = set()
download_errors = {}


def pack_version(key):
    return CATALOG[key][0].removesuffix(".zip").rsplit("-",1)[1]


def needs_voice(key):
    root = voices_dir() / key
    if not root.exists():
        return True
    if root.is_symlink() or not (root / "manifest.json").is_file():
        return False
    pack = read_pack(root)
    version = pack.meta["version"]
    if (pack.meta["id"] != key or pack.meta["author"] != "Yassno"
            or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version)):
        return False
    return tuple(map(int, version.split("."))) < tuple(map(int, pack_version(key).split(".")))


_voice_locks = {key:threading.Lock() for key in CATALOG}


def ensure_voice(key):
    """Repair only a known official pack. Keep newer and custom installations."""
    with _voice_locks[key]:
        if needs_voice(key):
            install_voice(key)
            return
        folder = voices_dir()/key
        if folder.is_symlink():
            return
        pack = read_pack(folder)
        if (pack.meta["id"],pack.meta["author"],pack.meta["version"])!=(key,"Yassno",pack_version(key)):
            return
        if inspect_pack(pack)[1] or any(not clip_path(folder,name).is_file()
                                        for name in pack.meta.get("transcripts",{})):
            install_voice(key)


def sync_voices():
    for key in CATALOG:
        try:
            ensure_voice(key)
            download_errors.pop(key, None)
        except Exception as exc:
            download_errors[key] = f"Не удалось обновить пакет ({type(exc).__name__}). Повторите вручную."
        finally:
            pending.discard(key)


def start_downloads():
    pending.update(CATALOG)
    threading.Thread(target=sync_voices, daemon=True).start()


def install_voice(key):
    filename, size, expected = CATALOG[key]
    cached = voices_dir().parent/"voice-cache"/filename
    if cached.is_file() and cached.stat().st_size==size:
        with cached.open("rb") as stream:
            if hashlib.sha256(stream.read()).hexdigest()==expected:
                stream.seek(0)
                return import_pack(stream,expected_id=key,update=True)
    url = "https://github.com/Yassnnoo/yassno-overlay/releases/download/voices-v1/" + filename
    with tempfile.TemporaryFile() as archive:
        digest = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=30) as source:
            while chunk := source.read(256 * 1024):
                if archive.tell() + len(chunk) > size:
                    raise ValueError("Размер архива превышен")
                digest.update(chunk)
                archive.write(chunk)
        if archive.tell() != size or digest.hexdigest() != expected:
            raise ValueError("Архив не прошёл проверку")
        archive.seek(0)
        return import_pack(archive, expected_id=key, update=True)


def import_pack(zip_path, *, expected_id=None, update=False):
    root = voice_path()
    with zipfile.ZipFile(zip_path) as z, tempfile.TemporaryDirectory(dir=root, prefix=".import-") as tmp:
        entries = [e for e in z.infolist() if not e.is_dir()]
        manifest = [e for e in entries if PurePosixPath(e.filename).name == "manifest.json"]
        if len(manifest) != 1 or len(entries) > 5000 or sum(e.file_size for e in entries) > 512*1024**2:
            raise ValueError("Нужен один manifest.json и пакет не более 512 МБ")
        base = manifest[0].filename.removesuffix("manifest.json")
        used = set()
        for entry in entries:
            name = entry.filename.removeprefix(base)
            if not entry.filename.startswith(base) or name.casefold() in used or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("Повтор, ссылка или файл вне папки пакета")
            used.add(name.casefold())
            out = Path(tmp)/"manifest.json" if name == "manifest.json" else clip_path(Path(tmp), name)
            if entry.file_size > 24 * 1024**2:
                raise ValueError("Один файл превышает 24 МБ")
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(entry) as item, out.open("xb") as dst:
                shutil.copyfileobj(item, dst)
        pack = read_pack(tmp)
        ident = pack.meta["id"]
        if expected_id and ident != expected_id:
            raise ValueError("Архив другого инженера")
        dest = root/ident
        if dest.exists() and not (update and expected_id and not dest.is_symlink() and dest.is_dir()):
            raise ValueError("Пакет уже установлен. Существующие записи сохранены.")
        count, errors = inspect_pack(pack, True)
        if errors or not count:
            raise ValueError("; ".join(errors[:3]) or "Нет записей")
        previous = None
        if dest.exists():
            import uuid
            previous = root/(".backup-"+ident+"-"+uuid.uuid4().hex)
            dest.rename(previous)
        try:
            Path(tmp).rename(dest)
        except OSError:
            if previous:
                previous.rename(dest)
            raise
        return ident


def clean_clips(entries, allow_explicit):
    return [clip for clip in entries if allow_explicit or not clip.explicit]


def preferences_path(pack):
    return pack.root.parent / (pack.meta["id"] + ".preferences.json")


def preferences(pack):
    try:
        data = json.loads(preferences_path(pack).read_text("utf8"))
        if isinstance(data, dict):
            return {k:v for k,v in data.items() if v in ("off", "star")}
    except (ValueError, OSError):
        pass
    return {}


def save_preferences(pack, data):
    dest = preferences_path(pack)
    with tempfile.NamedTemporaryFile("w", dir=dest.parent, delete=False, encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(f.name, dest)


def recordings(pack):
    seen = set()
    for key, entries in pack.events.items():
        for clip in entries:
            if clip.path not in seen:
                seen.add(clip.path)
                yield key, clip
    for item in pack.meta.get("reserve", []) if isinstance(pack.meta.get("reserve"), list) else ():
        try:
            clip = parse_clip(pack.root, item, pack.meta)
        except ValueError:
            continue
        if clip.path not in seen:
            seen.add(clip.path)
            yield "reserve", clip


class Library:
    """The playback worker owns the manifest cache. PCM lives for one utterance only."""
    def __init__(self):
        self.cache = None
        self.history = {}
        self.pending = None

    def played(self):
        """Only consume a variant when the playback device actually starts."""
        if self.pending is None:
            return
        path, key, seq = self.pending
        self.pending = None
        self.history[path][key] = seq
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf8") as f:
                tmp = Path(f.name)
                json.dump(self.history[path], f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            # The in-memory cycle still works when storage is read-only.
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass

    def cycle(self, path, key):
        if path not in self.history:
            try:
                data = json.loads(path.read_text("utf8"))
            except (OSError, ValueError):
                data = {}
            self.history[path] = data if isinstance(data, dict) else {}
        seq = self.history[path].get(key)
        return seq if isinstance(seq, list) and all(isinstance(n, str) for n in seq) else []


    def load(self, folder):
        root = voices_dir() / folder
        stamp = (root, (root / "manifest.json").stat().st_mtime_ns)
        if not self.cache or self.cache[0] != stamp:
            self.cache = stamp, read_pack(root)
        return self.cache[1]

    def variation(self, folder, words):
        """Rotate whole tactical calls while leaving the numeric prefix intact."""
        self.pending = None
        if not words or not words[-1].startswith(("battle", "race", "pitwin", "pitmiss", "pitshort", "train")):
            return words
        key = words[-1]
        pack = self.load(folder)
        variants = pack.meta.get("variants")
        names = variants.get(key) if isinstance(variants,dict) else None
        if not isinstance(names,list):
            return words
        choices = [name for name in names if isinstance(name,str)
                   and re.fullmatch(re.escape(key)+r"(?:v[0-9]+)?",name)
                   and (pack.root/"numbers415"/(name+".mp3")).is_file()]
        if not choices:
            return words
        selected = self.pick(pack, "words."+key, choices, {})
        return (*words[:-1],selected)

    def choose(self, cfg, key, preview=False, *, defer=False):
        self.pending = None
        folder = cfg.get("radio_pack", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", folder):
            return None
        pack = self.load(folder)
        root = pack.root
        entries = [pack.preview] if preview and pack.preview else pack.events.get(key, [])
        if preview and cfg.get("_audition"):
            entries = [c for _, c in recordings(pack) if c.path.relative_to(root).as_posix() == cfg["_audition"]]
        prefs = {} if preview else preferences(pack)
        def rating(c):
            return prefs.get(c.path.relative_to(root).as_posix())
        allowed = clean_clips(entries, cfg.get("radio_explicit", False))
        active = [clip for clip in allowed if rating(clip) != "off" and clip.path.is_file() and clip.path.resolve().is_relative_to(root.resolve())]
        if not active:
            return None
        if preview:
            return active[0]
        clips = {c.path.relative_to(root).as_posix(): c for c in active}
        name = self.pick(pack, key, clips, prefs)
        if not defer:
            self.played()
        return clips[name]

    def pick(self, pack, key, clips, prefs):
        history = pack.root.parent / (pack.root.name + ".history.json")
        seq = self.cycle(history, key)
        used = set(seq)
        options = [name for name in clips if name not in used]
        if not options:
            # Do not repeat the last line when reshuffling across cycles.
            options = [name for name in clips if not seq or name != seq[-1]] or list(clips)
            seq = []
        weights = [3 if prefs.get(name) == "star" else 1 for name in options]
        name = random.choices(options, weights=weights, k=1)[0]
        self.pending = (history, key, seq + [name])
        return name

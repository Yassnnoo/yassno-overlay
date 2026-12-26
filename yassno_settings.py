"""Per-user backup for the launcher's writable configuration and overlay layouts."""
import json
import os
import tempfile
from pathlib import Path


def settings_dir():
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / "Yassno" / "Settings"


def _read(path):
    if path.is_file() and path.stat().st_size <= 16 * 1024 * 1024:
        raw = path.read_bytes()
        try:
            if isinstance(json.loads(raw.decode("utf-8-sig")), dict):
                return raw
        except (ValueError, RecursionError):
            pass
    return None


def _copy(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(raw)
            out.flush()
        except OSError:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


MAIN_FILES = ("launcher.json", "yassno_ets2.json")


def mirror(folder, path):
    """Only copy program settings. Never include log files, exports or cached data."""
    try:
        src = Path(path).resolve()
        rel = src.relative_to(Path(folder).resolve())
        if rel.as_posix() not in MAIN_FILES and not (
                len(rel.parts) == 2 and rel.parts[0] == "profiles" and rel.suffix == ".json"):
            return
        dest = settings_dir() / rel
        raw = _read(src)
        if not raw or dest == src:
            return
        previous = _read(dest)
        if raw == previous:
            return
        if previous is not None:
            _copy(dest.with_suffix(".json.bak"), previous)
        _copy(dest, raw)
    except (OSError, ValueError):
        # The working profile is still available if the user's backup location is offline.
        return


def restore(folder, games):
    """Migrate on first run. On a new installation restore missing or broken JSON."""
    saved = settings_dir()
    recovered = []
    for rel in [*map(Path, MAIN_FILES), *(Path("profiles", g + ".json") for g in games)]:
        src, dst = saved / rel, Path(folder) / rel
        try:
            if _read(dst) is not None:
                if not src.exists():
                    mirror(folder, dst)
                continue
            raw = _read(src) or _read(src.with_suffix(".json.bak"))
            if raw is not None:
                _copy(dst, raw)
                recovered.append(rel.as_posix())
        except OSError:
            continue
    return recovered

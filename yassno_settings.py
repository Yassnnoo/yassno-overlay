"""Per-user backup for the launcher's writable configuration and overlay layouts."""
import json
import os
import tempfile
from pathlib import Path


# "hide_cols" stays compatible with existing profiles and older overlays.
# Keep "hold" and "hold_cols" as the on-disk keys for existing profiles.
PACE_COLUMNS = ("pace", "pace_delta", "catch")
STAND_DETAILS = ("best", "last", "status") + PACE_COLUMNS
STAND_MODES = {"always": "Всегда", "hold": "По нажатию", "off": "Выкл."}
STAND_HOTKEY = "Ctrl+Shift+B"


def valid_button(device, button):
    # Legacy WinMM slot or DirectInput instance GUID fingerprint.
    return (0 <= device < 16 and 0 <= button < 32 or
            256 <= device <= 0xffffffff+256 and 0 <= button < 128)


def standings_button(cfg):
    """Windows joystick slot and button, both zero-based. Ignore invalid imports."""
    pair = cfg.get("stand_wheel")
    if isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair):
        device, button = pair
        if valid_button(device, button):
            return device, button
    return None


def column_mode(cfg, key):
    if key in cfg.get("hide_cols", []):
        return "off"
    if key in STAND_DETAILS and key in (cfg.get("hold_cols") or []):
        return "hold"
    if key in PACE_COLUMNS and not cfg.get("st_intel_configured"):
        return "off"
    return "always"


def save_column_modes(cfg, modes):
    cfg["st_intel_configured"] = True
    cfg["hide_cols"] = [key for key, mode in modes.items() if mode == "off"]
    cfg["hold_cols"] = [key for key in STAND_DETAILS if modes.get(key) == "hold"]


def pit_fields(cfg):
    """Old profiles used one flag for both halves of the pit badge."""
    lap = bool(cfg.get("st_pitinfo", True))
    return lap, bool(cfg.get("st_pittime", lap))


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

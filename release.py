#!/usr/bin/env python3
"""Выпуск версии одной командой.

  python release.py 2.5.41 "Короткое описание" "- пункт README 1" "- пункт README 2"
      — поднимает версию в оверлее и лаунчере, обновляет version.json и README, компилирует,
        прогоняет тесты (tests/run_tests.py), копирует файлы в deploy/ и собирает zip.
  python release.py verify <папка_с_копией_с_ПК>
      — сверяет файлы, снятые с ПК, с теми, что должны там лежать (same / DIFF).
Пути настроены под рабочее окружение сессии; при переезде поправьте SRC / DEPLOY / PKG / OUT.
"""
import filecmp
import base64
import io
import zipfile
import json
import os
import py_compile
import shutil
import subprocess
import sys
from pathlib import Path

SRC = os.path.dirname(os.path.abspath(__file__))
PKG = "/tmp/y/yassno-overlay"                      # папка, из которой собирается zip
DEPLOY = "/mnt/user-data/outputs/deploy"           # то, что кладётся на ПК
OUT = "/mnt/user-data/outputs"
START_SCRIPTS = ["yassno-start.cmd", "run-launcher.cmd", "run.cmd", "run-launcher-debug.cmd",
                 "diagnose.cmd", "run-demo-lmu.cmd", "run-demo-rf2.cmd"]
CODE = START_SCRIPTS + ["yassno_settings.py", "yassno_lts.py", "lts_engine_bundle.txt", "yassno_ir_setups.py", "iracing_setup_catalog.txt", "yassno_setup_sources.py", "yassno_move.py", "yassno_strategy.py", "yassno_coach.py", "yassno_debrief.py", "yassno_strategy_ui.py", "yassno_radio.py", "yassno_radio_audio.py", "yassno_radio_events.py", "yassno_radio_packs.py", "yassno_radio_ui.py", "yassno_engineers.png", "yassno_intel.py", "yassno_bobble.py", "yassno_bobble.png", "yassno_overlay.py", "yassno_launcher.py", "yassno_svgmap.py", "yassno_readers.py", "yassno_driver_tags.py", "yassno_native_map.py", "yassno-map-rust.exe", "yassno_tyre_panel.py", "yassno_wheels.py", "yassno_setups.py", "yassno_ets2.py", "yassno_ets2_save.py", "yassno_ets2_stats.py", "yassno_rf2_cars.py", "yassno_vcr.py", "yassno_route.py", "yassno_lmu_schedule.py", "yassno_ir_schedule.py", "ets2_roads.txt", "ets2_cities.txt", "README.txt", "version.json"]


def build_lts_bundle():
    from yassno_lts import BUNDLE_FILES
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(BUNDLE_FILES):
            info = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(os.path.join(SRC, "lts_engine_src", name), "rb") as file:
                archive.writestr(info, file.read())
    with open(os.path.join(SRC, "lts_engine_bundle.txt"), "w", encoding="ascii") as file:
        file.write(base64.b64encode(buf.getvalue()).decode("ascii") + "\n")


def fail(msg):
    print("ОШИБКА:", msg)
    sys.exit(1)


def verify(folder):
    bad = 0
    for name in CODE:
        a, b = os.path.join(folder, name), os.path.join(DEPLOY, name)
        if not os.path.isfile(a):
            print("нет на ПК:", name)
            bad += 1
        elif not filecmp.cmp(a, b, shallow=False):
            print("DIFF", name, os.path.getsize(a), "≠", os.path.getsize(b))
            bad += 1
        else:
            print("same", name)
    sys.exit(1 if bad else 0)


def write_manifest(path, manifest):
    from yassno_launcher import update_digest

    manifest["sha256"] = {
        rel: update_digest(rel, Path(SRC, rel).read_bytes())
        for rel in manifest["files"]
    }
    Path(path).write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "verify":
        verify(sys.argv[2])
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    ver, notes, items = sys.argv[1], sys.argv[2], sys.argv[3:]
    build_lts_bundle()
    old = None
    for f in ("yassno_overlay.py", "yassno_launcher.py"):
        p = os.path.join(SRC, f)
        s = open(p, encoding="utf-8").read()
        import re
        m = re.search(r'APP_VERSION = "([\d.]+)"', s)
        if not m:
            fail("нет APP_VERSION в " + f)
        old = m.group(1)
        open(p, "w", encoding="utf-8").write(s.replace(m.group(0), f'APP_VERSION = "{ver}"', 1))
    vp = os.path.join(SRC, "version.json")
    v = json.load(open(vp, encoding="utf-8"))
    v["version"], v["notes"] = ver, notes
    for need in ("yassno_strategy.py", "yassno_strategy_ui.py", "yassno_radio.py", "yassno_radio_audio.py", "yassno_radio_events.py", "yassno_radio_packs.py", "yassno_radio_ui.py", "yassno_engineers.png", "yassno_intel.py", "yassno_bobble.py", "yassno_bobble.png", "yassno_lts.py", "lts_engine_bundle.txt", "yassno_ir_setups.py", "iracing_setup_catalog.txt", "yassno_setup_sources.py", "yassno_move.py", "yassno_readers.py", "yassno_wheels.py", "yassno_setups.py", "yassno_svgmap.py", "yassno_ets2.py", "yassno_ets2_save.py", "yassno_ets2_stats.py", "yassno_rf2_cars.py", "yassno_vcr.py", "yassno_route.py", "ets2_roads.txt", "ets2_cities.txt", "logos/tile_ets2_on.png", "logos/tile_ets2_off.png", "logos/tile_ac_on.png", "logos/tile_ac_off.png", "logos/peugeot.png", "logos/genesis.png", "logos/ginetta.png", "logos/ligier.png") + tuple("logos/c/%s.png" % n for n in ("ferrari","porsche","bmw","mclaren","astonmartin","chevrolet","lamborghini","ford","lexus","mercedes","toyota","peugeot","cadillac","alpine","genesis","ginetta","ligier","oreca","isottafraschini")):
        if need not in v["files"]:
            v["files"].append(need)
    v["files"] = sorted(set(v["files"]) | set(START_SCRIPTS) | {"yassno_settings.py"})
    rp = os.path.join(SRC, "README.txt")
    r = open(rp, encoding="utf-8").read()
    marker = f"=== {old} ==="
    if marker not in r:
        fail(f"в README нет блока {marker}")
    block = f"=== {ver} ===\n" + "\n".join(items or [notes]) + "\n\n"
    open(rp, "w", encoding="utf-8").write(r.replace(marker, block + marker, 1))
    write_manifest(vp, v)
    for f in CODE:
        if f.endswith(".py"):
            try:
                py_compile.compile(os.path.join(SRC, f), doraise=True)
            except py_compile.PyCompileError as e:
                fail(f"{f} не компилируется: {e}")
    t = subprocess.run([sys.executable, os.path.join(SRC, "tests", "run_tests.py")], cwd=SRC, capture_output=True, text=True)
    tail = (t.stderr or t.stdout).strip().splitlines()[-3:]
    print("тесты:", " | ".join(tail))
    if t.returncode != 0:
        fail("тесты не прошли — выпуск остановлен (версия уже поднята в файлах, откатите или исправьте)")
    for dst in (PKG, DEPLOY):
        os.makedirs(dst, exist_ok=True)
        for f in CODE:
            shutil.copyfile(os.path.join(SRC, f), os.path.join(dst, f))
    if os.path.isdir(os.path.join(SRC, "plugins")):
        for dst in (PKG, DEPLOY):
            shutil.copytree(os.path.join(SRC, "plugins"), os.path.join(dst, "plugins"), dirs_exist_ok=True)
    if os.path.isdir(os.path.join(SRC, "artwork")):
        for dst in (PKG, DEPLOY):
            shutil.copytree(os.path.join(SRC, "artwork"), os.path.join(dst, "artwork"), dirs_exist_ok=True)
    if os.path.isdir(os.path.join(SRC, "logos")):
        shutil.copytree(os.path.join(SRC, "logos"), os.path.join(PKG, "logos"), dirs_exist_ok=True)
    shutil.copytree(os.path.join(SRC, "tests"), os.path.join(PKG, "tests"), dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(os.path.join(SRC, "release.py"), os.path.join(PKG, "release.py"))
    zp = os.path.join(OUT, f"yassno-overlay-{ver}.zip")
    if os.path.exists(zp):
        os.remove(zp)
    subprocess.run(["zip", "-qr", zp, os.path.basename(PKG)], cwd=os.path.dirname(PKG), check=True)
    print(f"готово: {old} → {ver}, {zp} ({os.path.getsize(zp)} байт)")
    for f in CODE:
        print(f"  {f}: {os.path.getsize(os.path.join(DEPLOY, f))} байт")


if __name__ == "__main__":
    main()

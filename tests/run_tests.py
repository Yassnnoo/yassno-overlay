#!/usr/bin/env python3
"""Проверки логики оверлея. Запуск из папки оверлея:  python tests/run_tests.py
Без экрана тесты с окнами пропускаются; полная самопроверка (все панели, три игры) идёт, если есть дисплей."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yassno_overlay as O          # noqa: E402
import irfake as T                  # noqa: E402


def patch_raw(raw, **vals):
    """Меняет значения переменных в готовом буфере irsdk: CarIdxTrackSurface=(idx, value) и т.п."""
    raw = bytearray(raw)
    nvars, var_off = struct.unpack_from("<10i", raw, 0)[6:8]
    buf = struct.unpack_from("<ii", raw, 48)[1]
    for i in range(nvars):
        b = var_off + i * 144
        _, o, _ = struct.unpack_from("<iii", raw, b)
        name = raw[b + 16:b + 48].split(b"\0")[0].decode()
        if name in vals:
            idx, val, code = vals[name]
            struct.pack_into("<" + code, raw, buf + o + idx * 4, val)
    return bytes(raw)


def run_reader(steps, car=1):
    r = O.IracingReader(source=lambda: None)
    out = None
    for i, (surf, flags) in enumerate(steps):
        raw = patch_raw(T.build(5 + i, 0.3 + i * 0.01, 40.0), CarIdxTrackSurface=(car, surf, "i"), CarIdxSessionFlags=(car, flags, "I"))
        r._src = lambda raw=raw: raw
        out = r.read()
    return [c for c in out["cars"] if c["key"] == car]


class LapsWord(unittest.TestCase):
    def test_plural(self):
        w = {1: "КРУГ", 2: "КРУГА", 4: "КРУГА", 5: "КРУГОВ", 11: "КРУГОВ", 12: "КРУГОВ", 14: "КРУГОВ", 20: "КРУГОВ",
             21: "КРУГ", 22: "КРУГА", 25: "КРУГОВ", 101: "КРУГ", 111: "КРУГОВ", 112: "КРУГОВ", 122: "КРУГА", 0: "КРУГОВ"}
        for n, word in w.items():
            self.assertEqual(O.laps_word(n), word, n)


class IncrementalUpdate(unittest.TestCase):
    def test_only_changed_or_missing_files_are_downloaded(self):
        import yassno_launcher as launcher

        payloads = {"README.txt": b"same\n", "yassno_launcher.py": b"version = 2\n",
                    "logos/c/ford.png": b"image"}
        info = {"files": list(payloads),
                "sha256": {name: launcher.update_digest(name, body) for name, body in payloads.items()},
                "ref": "release"}
        progress = []
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "README.txt").write_bytes(b"same\r\n")
            (root / "yassno_launcher.py").write_bytes(b"version = 1\n")
            with patch.multiple(launcher, HERE=folder, BACKUP_DIR=str(root / "backup")), \
                    patch.object(launcher, "raw_url", side_effect=lambda name, ref: name) as url, \
                    patch.object(launcher, "http_get", side_effect=lambda url: payloads[url.split("?")[0]]):
                self.assertIsNone(launcher.apply_online_update(info, lambda *args: progress.append(args)))
                self.assertEqual([call.args for call in url.call_args_list],
                                 [("yassno_launcher.py", "release"), ("logos/c/ford.png", "release")])
                self.assertEqual(progress, [(0, 2), (1, 2), (2, 2)])
                self.assertEqual((root / "README.txt").read_bytes(), b"same\r\n")
                self.assertEqual((root / "yassno_launcher.py").read_bytes(), payloads["yassno_launcher.py"])
                self.assertEqual((root / "logos/c/ford.png").read_bytes(), payloads["logos/c/ford.png"])
                url.reset_mock()
                self.assertIsNone(launcher.apply_online_update(info))
                url.assert_not_called()

    def test_bad_checksum_leaves_existing_files_intact(self):
        import yassno_launcher as launcher

        name = "README.txt"
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder, name)
            original.write_bytes(b"old")
            info = {"files": [name], "sha256": {name: launcher.update_digest(name, b"expected")}}
            with patch.object(launcher, "HERE", folder), patch.object(launcher, "http_get", return_value=b"other"):
                self.assertIn("контрольная сумма", launcher.apply_online_update(info))
            self.assertEqual(original.read_bytes(), b"old")

    def test_install_failure_restores_replaced_files(self):
        import yassno_launcher as launcher

        replace = os.replace
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "README.txt").write_bytes(b"old")
            (root / "yassno_overlay.py").write_bytes(b"old overlay")

            def replace_with_locked_overlay(src, dst):
                if dst == root / "yassno_overlay.py":
                    raise PermissionError("locked")
                return replace(src, dst)

            info = {"files": ["README.txt", "logo.png", "yassno_overlay.py"]}
            with patch.multiple(launcher, HERE=folder, BACKUP_DIR=str(root / "backup")), \
                    patch.object(launcher, "http_get", return_value=b"# new"), \
                    patch.object(launcher.os, "replace", side_effect=replace_with_locked_overlay):
                self.assertIn("locked", launcher.apply_online_update(info))
            self.assertEqual((root / "README.txt").read_bytes(), b"old")
            self.assertFalse((root / "logo.png").exists())
            self.assertEqual((root / "yassno_overlay.py").read_bytes(), b"old overlay")


class IracingRadio(unittest.TestCase):
    def test_radio_flag_on_talking_car(self):
        r = O.IracingReader(source=lambda: None)
        raw = patch_raw(T.build(5, 0.3, 40.0), RadioTransmitCarIdx=(0, 1, "i"))
        r._src = lambda: raw
        cars = {c["key"]: c for c in r.read()["cars"]}
        self.assertTrue(cars[1]["radio"])
        self.assertFalse(cars[2]["radio"])
        raw = patch_raw(T.build(6, 0.31, 40.0), RadioTransmitCarIdx=(0, -1, "i"))
        r._src = lambda: raw
        self.assertFalse(any(c["radio"] for c in r.read()["cars"]))


class IracingStatus(unittest.TestCase):
    def test_in_world_has_no_status(self):
        c = run_reader([(3, 0)] * 3)
        self.assertEqual(O.status_of(c[0]), ("", ""))

    def test_gone_in_race_is_out(self):
        c = run_reader([(3, 0), (3, 0), (-1, 0)])
        self.assertEqual(O.status_of(c[0])[0], "OUT")

    def test_checkered_is_finish_and_sticks(self):
        self.assertEqual(O.status_of(run_reader([(3, 0), (3, 1)])[0])[0], "FINISH")
        self.assertEqual(O.status_of(run_reader([(3, 0), (3, 1), (-1, 0)])[0])[0], "FINISH")

    def test_disqualified(self):
        self.assertEqual(O.status_of(run_reader([(3, 0), (3, 0x20000)])[0])[0], "DSQ")

    def test_never_seen_is_hidden(self):
        self.assertEqual(run_reader([(-1, 0)] * 2), [])


class Forecast(unittest.TestCase):
    def cars(self, ratings):
        return [{"key": i, "irating": r, "cls": "A", "place": i + 1, "garage": False} for i, r in enumerate(ratings)]

    def test_changes_sum_near_zero_and_order(self):
        f = O.ir_forecast(self.cars([3000, 2500, 2000, 1500, 1000]))
        self.assertAlmostEqual(sum(f.values()), 0.0, delta=60.0)
        self.assertGreater(f[0], 0.0)             # победитель в плюсе
        self.assertLess(f[4], 0.0)                # последний в минусе

    def test_favourite_winning_gains_less_than_underdog(self):
        a = O.ir_forecast(self.cars([3000, 1000]))
        b = O.ir_forecast([{"key": 0, "irating": 1000, "cls": "A", "place": 1, "garage": False},
                           {"key": 1, "irating": 3000, "cls": "A", "place": 2, "garage": False}])
        self.assertGreater(b[0], a[0])


class Radar(unittest.TestCase):
    def setUp(self):
        self.fake = types.SimpleNamespace(main=types.SimpleNamespace(cfg={}), CAR_L=4.8, range_m=lambda: 40.0)

    def car(self, k, ld, cls, best, me=False):
        return {"key": k, "player": me, "garage": False, "in_pits": False, "lap_dist": ld, "cls": cls, "best": best, "est_lap": best}

    def frame(self, others):
        return {"game": "iracing", "track_len": 5000.0, "side_state": 0, "cars": [self.car(0, 1000, "GT3", 100.0, True)] + others}

    def test_scan_ir_sides_and_distances(self):
        fr = self.frame([self.car(1, 1004, "GT3", 100.0), self.car(2, 1030, "GT3", 100.0), self.car(3, 972, "GT3", 100.0)])
        fr["side_state"] = 2                                                     # машина слева
        me, items = O.RadarWindow.scan_ir(self.fake, fr)
        kinds = {it["kind"]: it for it in items}
        self.assertEqual(set(kinds), {"L", "F", "B"})
        self.assertAlmostEqual(kinds["L"]["dy"], 4.0)
        self.assertGreater(kinds["F"]["d"], 20.0)
        self.assertAlmostEqual(kinds["B"]["dy"], -28.0)

    def test_blobs_built(self):
        items = [{"kind": "L", "dy": 3.0, "d": 0.0}, {"kind": "F", "dy": 20.0, "d": 15.0}]
        blobs = O.ir_radar_blobs(200, 200, 100, 100, 38, 18, items, 40.0)
        self.assertEqual(len(blobs), 2)
        yellow = next(b for b in blobs if b[4] == "#ffd23a")
        red = next(b for b in blobs if b[4] == "#ff3b30")
        self.assertGreater(yellow[6](yellow[2] + 1), 0.0)
        self.assertLessEqual(red[5](red[1] + 50), 0.0)


class LauncherSettingsTests(unittest.TestCase):
    def test_restore_after_reinstall_and_recover_previous_profile(self):
        import yassno_settings as backup
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"LOCALAPPDATA": td}):
            old, new = Path(td)/"old", Path(td)/"new"
            (old/"profiles").mkdir(parents=True)
            (old/"launcher.json").write_text('{"theme":"dark"}')
            (old/"yassno_ets2.json").write_text('{"scale":2}')
            profile = old/"profiles"/"rf2.json"
            profile.write_text('{"opacity":0,"layouts":{"race":[0,15]}}')
            backup.restore(old, ["rf2"])
            (old/"other.json").write_text("{}")
            backup.mirror(old, old/"other.json")
            self.assertFalse((backup.settings_dir()/"other.json").exists())
            profile.write_text('{"opacity":54}')
            backup.mirror(old, profile)
            new.mkdir()
            (new/"launcher.json").write_text('{"theme":"light"}')
            backup.restore(new, ["rf2"])
            self.assertEqual(json.loads((new/"launcher.json").read_text())["theme"], "light")
            self.assertEqual(json.loads((new/"yassno_ets2.json").read_text())["scale"], 2)
            result = new/"profiles"/"rf2.json"
            self.assertEqual(json.loads(result.read_text())["opacity"], 54)
            result.write_text("{")
            (backup.settings_dir()/"profiles"/"rf2.json").write_text("null")
            (new/"launcher.json").unlink()
            backup.restore(new, ["rf2"])
            self.assertEqual(json.loads(result.read_text()), {"opacity":0,"layouts":{"race":[0,15]}})
            self.assertEqual(json.loads((new/"launcher.json").read_text())["theme"], "dark")


class LauncherScrollTests(unittest.TestCase):
    def test_async_card_keeps_content_and_theme_font(self):
        import tkinter as tk
        from tkinter import ttk
        import yassno_launcher as launcher

        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("нет дисплея")
        try:
            root.attributes("-alpha", 0)
            root.geometry("590x310")
            launcher.setup_style(root)
            view = launcher.HomeViewport(root)
            view.pack(fill="both", expand=True)
            body = launcher.LauncherBackdrop(view)
            view.mount(body, 4)
            card = launcher.launcher_card_section(body, "Проверка прогноза")
            card.pack(fill="x")
            line = ttk.Label(card, style="CardDim.TLabel", wraplength=950)
            line.pack(anchor="w")
            controls = ttk.Frame(card)
            controls.pack(fill="x")
            ttk.Button(controls, text="Проверить").pack(side="left")
            combo = ttk.Combobox(controls, values=("Профиль",), state="readonly")
            combo.current(0)
            combo.pack(side="left")
            ttk.Spinbox(controls, from_=0, to=10, width=4).pack(side="left")
            ttk.Checkbutton(controls, text="Запись").pack(side="left")
            ttk.Scrollbar(controls, orient="vertical").pack(side="right")
            table = ttk.Treeview(card, style="Card.Treeview", height=1)
            table.pack(fill="x")
            launcher.style_card_tree(body)
            root.update()
            for count in (8, 2):
                line.configure(text="Прогноз и фактическое время на трассе. " * count)
                table.configure(height=count)
                root.update()
                frame = card._outer.inner
                self.assertEqual(frame.winfo_height(), frame.winfo_reqheight())
                self.assertEqual(line.winfo_height(), line.winfo_reqheight())
                self.assertLessEqual(line.winfo_reqwidth(), line.winfo_width())
                self.assertEqual(table.winfo_height(), table.winfo_reqheight())

            view._start_mirror()
            surface = view._mirror
            item = next(i for i in surface.find_all() if surface.type(i) == "text"
                        and surface.itemcget(i, "text") == line.cget("text"))
            self.assertEqual(surface.itemcget(item, "font"), str(ttk.Style(root).lookup("CardDim.TLabel", "font")))
            self.assertEqual(surface.itemcget(item, "anchor"), "w")
            # One dropdown, a pair on the numeric input and another on the scrollbar.
            arrows = surface.find_withtag("mirror_arrow")
            self.assertEqual(len(arrows), 5)
            self.assertTrue(all(surface.type(a) == "polygon" for a in arrows))
            fields = surface.find_withtag("mirror_control")
            self.assertEqual(sum(bool(surface.itemcget(i, "outline")) for i in fields), 3)
            captions = [surface.itemcget(i, "text") for i in surface.find_all() if surface.type(i) == "text"]
            self.assertIn("Профиль", captions)
            self.assertIn("Проверить", captions)
            view._finish_scroll(immediate=True)
        finally:
            root.destroy()


class LTSSeriesTests(unittest.TestCase):
    def run_js(self, body):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("Node required")
        script = """
const assert=require('node:assert/strict')
const stints=require('./stints.cjs')
const lap=(lap,time=80)=>({lap,time,fuel:100-3*lap,burn:3,loss:[1,.8,.75,.9],startWear:[lap,lap,lap,lap]})
const rows=n=>Array.from({length:n},(_,j)=>lap(j+1))
const base={id:'a',car:'car',trackC:33,z:[10],settings:{'[SUSPENSION]FrontAntiSwaySetting':1},laps:rows(8)}
const other={...base,id:'b',z:[20],settings:{'[SUSPENSION]FrontAntiSwaySetting':2}}
const controls=[['roll','FrontAntiSway',0,10,5]]
const fit=(a,b)=>stints.learn([a,b],[...stints.split(a),...stints.split(b)],a,controls)
""" + body
        subprocess.run([node, "-e", script], cwd=Path(ROOT)/"lts_engine_src", check=True, timeout=18)

    def test_contiguous_laps_fade_and_missing_wear(self):
        self.run_js("""
assert.equal(stints.split({laps:rows(4)}).length,0)
const set=stints.split({laps:rows(16).reverse()})
assert.deepEqual(set.map(s=>s.times.length),[10,6])
for(const n of [5,6,7,8,9,10]){
 assert.equal(set[0].stats[n].total,n*80)
 assert.deepEqual(set[0].stats[n].wear,[1,.8,.75,.9])
}
let laps=rows(8)
laps[3].time=81
assert.equal(stints.measure(laps).drop,null)
laps[4].time=81
assert.equal(stints.measure(laps).drop,4)
laps[0].loss[2]=null
assert.deepEqual(stints.measure(laps).wear,[1,.8,null,.9])
for(const bad of [{lap:7},{burn:0},{pit:true},{partial:true},{fuel:90},{loss:[-1,0,0,0]},
                  {startWear:[0,0,0,0]},{time:NaN}]){
 const group=rows(9)
 Object.assign(group[4],bad)
 assert.ok(stints.split({laps:group}).every(r=>r.times.length<=5))
}
assert.equal(stints.split({laps:rows(9).filter(r=>r.lap!==5)}).length,0)
const sample=stints.measure([lap(1,80),lap(2,81),lap(3,80),lap(4,81),lap(5,80)])
assert.equal(sample.mean,80.4)
assert.equal(sample.total,402)
assert.equal(sample.sigma,.4899)
""")

    def test_race_pairs_control_conditions_and_independence(self):
        self.run_js("""
const faster={...other,laps:rows(10).map(r=>({...r,time:79.7}))}
const result=fit(base,faster)
const eff=result.rank(faster.z,0)
assert.equal(eff.count,1)
assert.ok(eff.correction<0&&eff.correction>=-.2)
assert.equal(eff.pair.n,8)
assert.equal(eff.pace,-.3)
assert.equal(eff.wear,0)
assert.equal(result.rank([30],0),null)
assert.equal(fit({...base,laps:rows(30)},{...faster,laps:rows(30)}).summary.pairs,1)
assert.equal(fit(base,{...other,z:[10],settings:base.settings}).summary.pairs,0)
for(const patch of [{car:'different'},{trackC:39},{id:'a'},{z:null},{settings:{...other.settings,'[GENERAL]TireSetting':2}},
    {laps:rows(8).map(l=>({...l,fuel:l.fuel+9}))},{laps:rows(8).map(l=>({...l,startWear:[6,6,6,6]}))}]){
 assert.equal(fit(base,{...faster,...patch}).summary.pairs,0)
}
const unknown=fit(base,{...faster,trackC:null,laps:faster.laps.map(l=>({...l,startWear:null,loss:[null,null,null,null]}))}).rank(faster.z,0)
assert.equal(unknown.wear,null)
assert.ok(Math.abs(unknown.correction)<Math.abs(eff.correction))
const late={...other,laps:rows(8).map(l=>({...l,time:l.lap>5?81:80}))}
const tired={...other,laps:rows(8).map(l=>({...l,startWear:[2*l.lap-1,l.lap,l.lap,l.lap],loss:[2,.8,.75,.9]}))}
assert.ok(fit(base,late).rank(other.z,0).correction>0)
assert.ok(fit(base,tired).rank(other.z,0).correction>0)
""")

    def test_race_history_changes_only_race_selection(self):
        self.run_js("""
// A repeatable physical prediction: one click down is .030 s quicker.
const physics={}
require.cache[require.resolve('./model.cjs')]={loaded:true,exports:physics}
const {search}=require('./search.cjs')
const line=Array.from({length:400},(_,i)=>({d:i*10,ds:10}))
const a={...base,t:80,liters:90,fuel:90,driver:{},wear:[0,0,0,0]}
physics.ratio=(i,n)=>10-i
physics.plan=()=>(z,i,detail)=>{
 const t=80+(z[0]-10)*.003
 return {t,minF:1000,minR:1200,ex:0,max:300,times:line.map(()=>t/400),
  capacity:{entry:1,corner:1,brake:1,exit:1}}
}
const run=raceHistory=>search({line,cal:{scale:1},a,pool:[a],controls,
 learning:{weights:[[]],predict:()=>0},raceHistory,budget:2}).results
const standard=run(undefined)
const better={...other,laps:rows(8).map(l=>({...l,time:79.6}))}
const history=fit(a,better)
const result=run(history)
assert.deepEqual(standard.Race.z,[0])
assert.deepEqual(result.Race.z,[20])
assert.equal(history.summary.changed,true)
assert.ok(history.summary.applied.correction<0)
for(const m of Object.keys(standard).filter(k=>k!=='Race'))assert.deepEqual(standard[m].z,result[m].z)
const poor={...other,laps:rows(8).map(l=>({...l,time:81}))}
assert.deepEqual(run(fit(a,poor)).Race.z,standard.Race.z)
""")


class LTSPilotTests(unittest.TestCase):
    def test_driver_issue_belongs_to_one_recording_and_can_be_cleared(self):
        import yassno_lts as lts
        car = "FERRARI_RP94_27"
        row = dict(id="0123456789abcdef", stamp=12345678, car=car)
        with tempfile.TemporaryDirectory() as td:
            lts.save_driver_issue(td, "AOS_Italy", row, "pushIn")
            f = Path(td)/"pilot"/"AOS_Italy"/car/(row["id"]+".json")
            self.assertEqual(json.loads(f.read_text()), {"issue": "pushIn", "stamp": row["stamp"]})
            lts.save_driver_issue(td, "AOS_Italy", row, "locks")
            lts.save_driver_issue(td, "AOS_Italy", {**row, "id": "1234567890abcdef"}, "pushOut")
            self.assertEqual(json.loads(f.read_text())["issue"], "locks")
            for track, outing, issue in [("../", row, "locks"), ("AOS_Italy", dict(row, car="../"), "locks"),
                                         ("AOS_Italy", dict(row, id="../../id"), "locks"), ("AOS_Italy", row, "unknown")]:
                with self.assertRaises(ValueError):
                    lts.save_driver_issue(td, track, outing, issue)
            lts.save_driver_issue(td, "AOS_Italy", row, "")
            self.assertFalse(f.exists())
            self.assertEqual(len(list(f.parent.glob("*.json"))), 1)

    def test_issue_signals_and_one_click_limits(self):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("Node required")
        js = """
const assert=require('node:assert/strict')
const {observe,propose}=require('./pilot.cjs')
const lap=Array.from({length:50},(_,i)=>({d:i*100,time:i/10,turn:0,gas:.1,brake:0,kmh:125,spin:[110,110,110,110]}))
lap[12]={...lap[12],brake:.6,spin:[15,110,110,110]}
for(let j of [24,25,26])lap[j]={...lap[j],brake:.8,spin:[110,15,110,110]}
for(let j of [39,40,41])lap[j]={...lap[j],gas:.8,turn:.3,spin:[110,110,150,110]}
const view=observe(lap,5000)
assert.ok(view.valid)
assert.equal(view.bins.reduce((s,b)=>s+b.locks,0),1)
assert.equal(view.bins[3].locks,1)
assert.equal(view.bins[6].spin,1)
assert.equal(view.speed.pushOut,125)
assert.equal(observe(lap.map(p=>({...p,spin:null})),5000).valid,false)
const controls=[]
controls[2]=['','FrontAntiSway',0,10,26]
controls[12]=['','FW',0,1,59]
const car={settings:{'[SUSPENSION]FrontAntiSwaySetting':9,'[WING]FWSetting':4},z:Array(20).fill(0),issue:'pushMid'}
car.z[2]=90
car.z[12]=4
const trial=propose(car,controls)
assert.equal(trial.z[2],80)
assert.equal(car.z[2],90)
assert.equal(trial.z[12],4)
car.evidence={speed:{pushMid:190}}
assert.equal(propose(car,controls).z[12],5)
car.z[12]=59
car.settings['[WING]FWSetting']=59
assert.equal(propose(car,controls).z[2],80)
car.z[2]=0
car.settings['[SUSPENSION]FrontAntiSwaySetting']=0
assert.equal(propose(car,controls),null)
assert.equal(propose({...car,issue:'__proto__'},controls),null)
"""
        subprocess.run([node, "-e", js], cwd=Path(ROOT) / "lts_engine_src", check=True, timeout=10)


class LTSPublicBundleTests(unittest.TestCase):
    def test_bundle_contains_only_program_files_and_preserves_local_data(self):
        import tempfile
        from pathlib import Path
        import yassno_lts as lts
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            lts.prepare_bundle(target)
            self.assertEqual({p.name for p in target.iterdir()}, set(lts.BUNDLE_FILES) | {".bundle-version"})
            history = target / "history"
            history.mkdir()
            (history / "sample.json").write_text("{}", encoding="utf-8")
            lts.prepare_bundle(target)
            self.assertTrue((history / "sample.json").is_file())

    def test_setup_car_must_match_selected_car(self):
        import base64
        import yassno_lts as lts
        body = b"//VEH=C:\\rFactor 2\\MCLAREN_RP94_07.VEH\r\n[GENERAL]\r\nFuelSetting=20\r\n"
        data = {"car": "MCLAREN_RP94_07", "report": {"variants": {"Race": {"svm": base64.b64encode(body).decode()}}}}
        self.assertEqual(lts.setup_bytes(data, "Race"), body)
        data["car"] = "MCLAREN_RP94_08"
        with self.assertRaises(ValueError):
            lts.setup_bytes(data, "Race")

    def test_node_installs_once_and_rejects_bad_downloads(self):
        import hashlib, io
        import yassno_lts as lts
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "node.exe"
            with patch.multiple(lts, NODE_DIR=Path(td), NODE_SHA256=hashlib.sha256(b"node").hexdigest()), \
                    patch.object(lts, "node_ready", side_effect=lambda path: bool(path and target.parent in Path(path).parents)), \
                    patch.object(lts.urllib.request, "urlopen", side_effect=[io.BytesIO(b"bad"), io.BytesIO(b"node")]) as get:
                with self.assertRaisesRegex(RuntimeError, "сумма"):
                    lts.ensure_node()
                self.assertFalse(target.exists())
                self.assertEqual(lts.ensure_node(), str(target))
                self.assertEqual(lts.ensure_node(), str(target))
                self.assertEqual(get.call_count, 2)

    def test_existing_node_does_not_download(self):
        import yassno_lts as lts
        with patch.object(lts.shutil, "which", return_value="node.exe"), \
                patch.object(lts, "node_ready", return_value=True), patch.object(lts.urllib.request, "urlopen") as get:
            self.assertEqual(lts.ensure_node(), "node.exe")
            get.assert_not_called()

    def test_history_import_keeps_original_and_skips_foreign_files(self):
        import yassno_lts as lts
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td, "old"), Path(td, "new")
            track = src / "AOS_Test"
            track.mkdir(parents=True)
            (track / "forecasts.json").write_text("[]")
            (track / "notes.txt").write_text("private")
            lts.import_old_history(src, dst)
            self.assertTrue((track / "forecasts.json").exists())
            self.assertFalse((dst / track.name / "notes.txt").exists())
            current = dst / track.name / "forecasts.json"
            current.write_text("[1]")
            lts.import_old_history(src, dst)
            self.assertEqual(current.read_text(), "[1]")

    def test_lts_pause_reads_one_lap_and_diagnoses_missing_telemetry(self):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js required")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Installed/Locations/AOS_Hungary/1.0").mkdir(parents=True)
            (root / "Installed/Locations/AOS_Hungary/1.0/AOS_Hungary.mas").touch()
            ini = root / "UserData/player/DAMPlugin.ini"
            ini.parent.mkdir(parents=True)
            ini.write_text('Log dir = "<DATA_PATH>/MyLog/"\nUse track subfolder = 1\n', encoding="utf-8")
            logs = root / "MyLog/Budapest"
            logs.mkdir(parents=True)
            stem = logs / "2026-01-01 - 10-10-10 - Hungary, Budapest - P1"
            meta = stem.with_suffix(".ldx")
            meta.write_text('Id="Fastest Time" Value="0:59.821"\nId="Fastest Lap" Value="1"', encoding="utf-8")
            ld = stem.with_suffix(".ld")
            ld.write_bytes(b"not binary telemetry")
            os.utime(ld, (1, 1))

            def preview():
                worker = "require('./lts_engine_src/pit.cjs').preview('auto').then(d=>console.log(JSON.stringify(d)))"
                raw = subprocess.check_output([node, "-e", worker], cwd=ROOT, env=dict(os.environ, RF2_ROOT=td), timeout=10)
                return json.loads(raw)
            self.assertIn("SVM", preview()["note"])
            svm = stem.with_suffix(".svm")
            svm.write_text("//VEH=MCLAREN_RP94_07.VEH\n[GENERAL]\nFuelSetting=20", encoding="ascii")
            os.utime(svm, (1, 1))
            os.utime(meta, (1, 1))
            info = preview()
            self.assertEqual(info["latest"]["time"], "0:59.821")
            self.assertEqual(info["latest"]["car"], "MCLAREN_RP94_07")
            self.assertEqual(info["options"][0][0], "AOS_Hungary")
            self.assertFalse((root / "history").exists())
            meta.write_text('Id="Fastest Time" Value="0:00.000"\nId="Fastest Lap" Value="0"', encoding="utf-8")
            os.utime(meta, (1, 1))
            self.assertIn("LDX", preview()["note"])

    def test_zero_background_hides_border_only(self):
        import yassno_overlay as overlay
        from types import SimpleNamespace
        cfg = {"op_standings": 0.0, "op_relative": .64}
        main = SimpleNamespace(cfg=cfg)
        self.assertEqual(overlay.Overlay.op(main, "standings", .94), 0.0)
        self.assertEqual(overlay.Overlay.op(main, "relative", 0), .64)
        canvas = SimpleNamespace(back=True, _back_alpha=0, _surface=lambda v: v == overlay.HDR_BG, _rec_add=lambda item: None)
        box = overlay.BgCanvas._mirror(canvas, "create_rectangle", (1, 2, 30, 50),
                                       {"fill": overlay.HDR_BG, "outline": overlay.BORDER})
        self.assertEqual(box, {"fill": overlay.KEY, "outline": ""})
        self.assertEqual(overlay.BgCanvas._mirror(canvas, "create_oval", (), {"fill":"#fc0000"})["fill"], "#fc0000")

    def test_dam_disable_restore_without_reinstall(self):
        import yassno_lts as lts
        with tempfile.TemporaryDirectory() as root:
            dll, cfg, ini = lts.dam_files(root)
            dll.parent.mkdir(parents=True)
            (Path(root) / "Bin64/rFactor2.exe").touch()
            dll.write_bytes(b"original")
            cfg.parent.mkdir(parents=True)
            cfg.write_bytes(b"broken config")
            ini.write_bytes(b"settings")
            def running():
                raise RuntimeError("game running")
            with self.assertRaises(RuntimeError):
                lts.move_dam(root, running, disable=True)
            lts.move_dam(root, lambda: None, disable=True)
            self.assertFalse(dll.exists())
            self.assertEqual(lts.dam_status(root), "Вернуть DAMPlugin")
            with patch.object(lts.urllib.request, "urlopen") as download:
                with self.assertRaises(ValueError):
                    lts.install_dam(root, lambda: None)
                download.assert_not_called()
            dll.write_bytes(b"new")
            with self.assertRaises(FileExistsError):
                lts.move_dam(root, lambda: None, disable=False)
            self.assertEqual(dll.read_bytes(), b"new")
            dll.unlink()
            lts.move_dam(root, lambda: None, disable=False)
            self.assertEqual(dll.read_bytes(), b"original")
            self.assertEqual(cfg.read_bytes(), b"broken config")
            self.assertEqual(ini.read_bytes(), b"settings")

    def test_dam_preserves_existing_dll_and_other_settings(self):
        import yassno_lts as lts
        with tempfile.TemporaryDirectory() as root:
            dll, cfg, ini = lts.dam_files(root)
            cfg.parent.mkdir(parents=True)
            dll.parent.mkdir(parents=True)
            (Path(root)/"Bin64/rFactor2.exe").touch()
            dll.write_bytes(b"existing")
            cfg.write_text(json.dumps({"Other.dll":{" Enabled":1}, "DAMPlugin.dll":{" Enabled":0}}))
            ini.write_bytes(b' Save Setup File = 0\r\n Other = 0\r\n')
            with patch.object(lts.urllib.request, "urlopen") as download:
                lts.install_dam(root, lambda: None)
                download.assert_not_called()
            self.assertEqual(dll.read_bytes(),b"existing")
            self.assertEqual(json.loads(cfg.read_text())["Other.dll"][" Enabled"],1)
            self.assertEqual(json.loads(cfg.read_text())["DAMPlugin.dll"][" Enabled"],1)
            self.assertEqual(ini.read_bytes(),b' Save Setup File = 1\r\n Other = 0\r\n')
            self.assertEqual(len(list(cfg.parent.glob("*.bak"))),2)
            with self.assertRaises(ValueError):
                lts.dam_archive(b'broken')

    def test_lts_reads_launcher_lap_without_dam(self):
        import gzip, shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("Node required")
        with tempfile.TemporaryDirectory() as td:
            name = "rf2_20261222-190000_Italy__Monza_TEST"
            stats = Path(td)
            folder = stats/"tel"/name
            folder.mkdir(parents=True)
            (stats/(name+".json")).write_text(json.dumps({"game":"rf2","track":"Italy, Monza","car":"#07 Driver","cls":"McLaren"}))
            n = 1600
            c = {k:[0]*n for k in ("thr","brk","str")}
            c.update(t=[k/20 for k in range(n)],d=[k*3 for k in range(n)],spd=[216]*n,fuel=[80-k/400 for k in range(n)])
            for lap,pit,partial in [(1,True,False),(2,False,True),(3,False,False)]:
                with gzip.open(folder/f"lap{lap:03d}.json.gz","wt") as f:
                    json.dump(dict(lap=lap,time=80,cols=c,pit=pit,partial=partial),f)
            for filename in ("telemetry.cjs", "physics.cjs", "pilot.cjs"):
                shutil.copy(Path(ROOT) / "lts_engine_src" / filename, stats)
            worker = """const tel=require('./telemetry.cjs')
const entries={AOS_Italy:{title:'Italy, Monza'}}
const rows=tel.listSessions(entries,null,null)
const record=tel.outing(rows[0],4800)
console.log(JSON.stringify([record.car,record.lapCount,record.t,record.max,record.laps[0].burn,record.z||null]))"""
            raw = subprocess.check_output([node,"-e",worker],cwd=td,env=dict(os.environ,YASSNO_STATS=td), timeout=12)
            car,count,time,speed,burn,params = json.loads(raw)
            self.assertEqual((car,count,time,speed,params),("MCLAREN_RP94_07",1,80,216,None))
            self.assertAlmostEqual(burn,3.9975)

    def test_launcher_early_fast_lap_and_complete_history(self):
        import gzip, shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("Node required")
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            shutil.copy(Path(ROOT) / "lts_engine_src" / "telemetry.cjs", store)
            shutil.copy(Path(ROOT) / "lts_engine_src" / "pilot.cjs", store)
            columns = dict(t=[n/10 for n in range(401)], d=[n*5 for n in range(401)],
                           spd=[180]*401, fuel=[50-n/200 for n in range(401)],
                           brk=[0]*401, thr=[1]*401, str=[0]*401)
            for i in range(1, 103):
                with gzip.open(store / f"lap{i:03d}.json.gz", "wt") as stream:
                    json.dump(dict(lap=i, time=39.9 if i == 1 else 40, cols=columns), stream)
            script = """const tel=require('./telemetry.cjs'),fs=require('fs')
const row={folder:'.',laps:fs.readdirSync('.').filter(p=>p.endsWith('.gz')),stem:'a',id:'a',car:'a'}
const first=tel.outing(row,2000)
const second=tel.outing(row,2000)
row.laps.shift()
const third=tel.outing(row,2000)
console.log(JSON.stringify([first.lap,second.lapCount,third.lapCount,third.t]))"""
            result = subprocess.check_output([node, "-e", script], cwd=td, timeout=15)
            self.assertEqual(json.loads(result), [1, 102, 101, 40])

    def test_lts_verification_uses_only_later_matching_outings_and_measured_sections(self):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("Node required")
        worker = """
const assert=require('node:assert/strict')
const {splits}=require('./telemetry.cjs')
const journal=require('./journal.cjs')
const parts=(times)=>{
 const ends=[0]
 for(const value of times)ends.push(ends.at(-1)+value)
 return splits(4000,ends.at(-1),800,j=>j*5,j=>{
  const sector=Math.floor(j/100)
  return ends[sector]+(j%100)/100*times[sector]
 })
}
const original=parts(Array(8).fill(10))
const modified=parts([9.8,10.1,10,10,10,10,10,10])
assert.equal(original.length,8)
assert.equal(splits(4000,80,40,i=>i*100,i=>i*2),null)
const a={id:'a',car:'A',z:[1],settings:{wing:1},stamp:100,fuel:20,trackC:33,t:80,liters:25,sectors:original}
const b={...a,id:'b',stamp:300,t:79.9,settings:{wing:2},z:[2],sectors:modified}
const forecast={mode:'Race',base:'a',date:200,baseTime:80,signature:JSON.stringify([['wing',2]]),
                delta:-.15,fuel:20,trackC:33,liters:25,parts:[-.15,0,0,0,0,0,0,0]}
const matches=(extra={},list=[forecast])=>journal.comparisons(list,[a,{...b,...extra}]).map(journal.verification)
const [r]=matches()
assert.equal(r.reason,'')
assert.equal(r.predicted,-.15)
assert.ok(Math.abs(r.actual+.1)<1e-8)
assert.ok(Math.abs(r.sections[0].actual+.2)<1e-8)
assert.ok(Math.abs(r.sections[1].actual-.1)<1e-8)
assert.ok(Math.abs(r.sections.reduce((t,v)=>t+v.actual,0)-r.actual)<1e-8)
for(const patch of [{car:'B'},{stamp:199},{settings:{wing:3}},{settings:null},{liters:40}]){
 assert.equal(matches(patch).length,0)
}
assert.equal(matches({},[{...forecast,original:'changed'}]).length,0)
assert.equal(matches({sectors:null})[0].sections,undefined)
assert.equal(matches({trackC:null})[0].missingTemp,true)
for(const patch of [{fuel:23.1},{trackC:37}]){
 const [x]=matches(patch)
 assert.ok(x.reason&&!x.sections)
}
const latest=matches({},[forecast,{...forecast,date:250,delta:-.3},{...forecast,date:301,delta:-1}])
assert.equal(latest.length,1)
assert.equal(latest[0].predicted,-.3)
"""
        subprocess.run([node, "-e", worker], cwd=Path(ROOT) / "lts_engine_src", check=True, timeout=10)

    def test_launcher_stint_joins_summary_without_guessing_wear(self):
        import gzip, shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("Node required")
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            for name in ("telemetry.cjs", "pilot.cjs", "stints.cjs"):
                shutil.copy(Path(ROOT) / "lts_engine_src" / name, store)
            n = 801
            c = {k:[0]*n for k in ("thr","brk","str")}
            c.update(t=[i/10 for i in range(n)],d=[i*6 for i in range(n)],spd=[216]*n)
            for number in range(1,7):
                c["fuel"] = [70-4*(number-1)-i/200 for i in range(n)]
                with gzip.open(store/f"lap{number:03d}.json.gz","wt") as stream:
                    json.dump(dict(lap=number,time=80,cols=c,pit=False,partial=False),stream)
            worker = """
const assert=require("node:assert/strict")
const tel=require("./telemetry.cjs")
const {split}=require("./stints.cjs")
const fs=require("fs")
const row={folder:".",laps:fs.readdirSync(".").filter(f=>f.endsWith(".gz")),stem:"test",car:"car",id:"track"}
const summary=()=>split(tel.outing(row,4800))[0].stats[6]
assert.deepEqual(summary().wear,[null,null,null,null])
row.summary=[6,5,4,3,2,1].map(lap=>({lap,time:80,tyres:[1-lap*.01,1-lap*.02,1-lap*.005,1-lap*.015],
 tyre_used:[.01,.02,.005,.015]}))
assert.deepEqual(summary().wear,[1,2,.5,1.5])
assert.equal(summary().total,480)
assert.equal(summary().burn,4)
row.summary[4].time=81
assert.deepEqual(summary().wear,[null,null,null,null])
row.summary[4].time=80
row.summary[3].tyres[1]=null
assert.deepEqual(summary().wear,[1,null,.5,1.5])
"""
            subprocess.run([node, "-e", worker], cwd=td, check=True, timeout=10)

    def test_setup_install_validates_car_and_never_overwrites(self):
        import base64, tempfile
        from pathlib import Path
        import yassno_lts as lts
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "UserData/player/Settings").mkdir(parents=True)
            (root / "Installed/Locations/AOS_Test/1.0").mkdir(parents=True)
            local = root / "lts"
            gdb = local / "data/tracks/AOS_Test/1.0/AOS_Test.gdb"
            gdb.parent.mkdir(parents=True)
            gdb.write_text("SettingsFolder = AOS_Test", encoding="ascii")
            body = b"// FERRARI_RP94_27.VEH\n[GENERAL]\nFuelSetting=20\n"
            data = {"id":"AOS_Test", "report":{"variants":{"Race":{"svm":base64.b64encode(body).decode()}}}}
            a = lts.install_setup(local, root, data, "Race")
            b = lts.install_setup(local, root, data, "Race")
            self.assertNotEqual(a,b)
            self.assertEqual(a.read_bytes(),body)
            self.assertEqual(b.read_bytes(),body)


class RaceIntelligenceTests(unittest.TestCase):
    def setUp(self):
        import yassno_intel as intel
        self.i = intel
        self.engine = intel.RaceIntel()
        self.me = self.car(1, 13, 30)
        self.ahead = self.car(2, 13, 140)
        self.behind = self.car(3, 12, 4930)
        self.field = [self.ahead, self.me, self.behind]
        self.cfg = {"st_pit_exit": True, "st_pit_loss": 25}
        self.frame = {"game": "rf2", "track": "Spa", "track_len": 5000, "kind": "RACE",
                      "session_start": 1001, "cars": self.field, "elapsed": 0.0}

    def car(self, key, laps, dist):
        return dict(key=key, laps=laps, lap_dist=dist, best=99., last=100., driver=str(key),
                    model="GT", cls="GT", pitstops=0, player=key == 1, finish=0)

    def advance(self, seconds=100):
        self.frame["elapsed"] += seconds
        self.engine.update(self.frame, self.cfg)

    def lap(self, seconds=100., invalid=False):
        for car in self.field:
            car["laps"] += 1
            car["last"] = seconds + (1 if car is self.ahead else -1 if car is self.behind else 0)
            car["lap_invalid"] = invalid
        self.advance(seconds)

    def query(self, n=3):
        return self.engine.analyze(self.frame, self.field, self.me, n, True)

    def test_pit_position_full_field_wrap_and_class(self):
        for game in ("rf2", "lmu", "iracing"):
            self.frame["game"] = game
            self.field[:] = [self.ahead, self.me, self.behind, self.car(4, 12, 3940), self.car(5, 11, 4930)]
            self.advance()
            self.assertEqual(self.query()[1], (4, 25))
            # The next car is 2s behind across the start line. The final car is a full lap down.
            self.assertAlmostEqual(self.i.interval(self.me, self.behind, 5000, 100), -2)
            self.assertAlmostEqual(self.i.interval(self.me, self.field[-1], 5000, 100), -102)
            own = [self.me, self.behind, self.field[-1]]
            self.assertEqual(self.engine.analyze(self.frame, own, self.me, 5, True)[1], (2, 25))
            self.cfg["st_pit_loss"] = "1,5"
            self.advance()
            self.assertEqual(self.query()[1], (2, 1.5))
            self.cfg["st_pit_loss"] = 25

    def test_discontinuous_visible_rows(self):
        cars = [self.car(i, 2, 100) for i in range(1, 16)]
        vis = cars[:3]+cars[8:12]
        pos = {c["key"]: i for i,c in enumerate(cars, 1)}
        for rank, slot in ((1,1), (3,3), (6,7), (9,4), (10,5), (14,7), (15,7)):
            self.assertEqual(self.i.marker_slot(rank, vis, pos), slot)

    def test_competing_cars_require_a_clear_advantage(self):
        for car in self.field:
            car["in_pits"] = False
        self.advance()
        self.lap()
        for i in range(3):
            self.lap(100.1 + i*.1)
        self.ahead["laps"] += 1
        self.ahead["lap_dist"] = 400
        rows, _ = self.query()
        self.assertGreater(rows[2][2], 100)
        self.behind["finish"] = 3
        self.assertIsNone(self.query()[0][3][2])
        self.assertEqual(self.i.pace_text("pace_delta", (90, None, None)), ("—", 0))
        self.assertEqual(self.i.pace_text("pace_delta", (90, .10, None)), ("+0.10", 1))

    def test_each_pace_column_can_be_hidden_or_momentary(self):
        import yassno_settings as prefs
        cfg = {"hide_cols": ["status"], "hold_cols": ["best"]}
        modes = {k: prefs.column_mode(cfg, k) for k, _ in O.TOGGLE_COLS}
        for k in prefs.PACE_COLUMNS:
            self.assertEqual(modes[k], "off")
        modes.update(pace="always", pace_delta="hold", catch="off")
        prefs.save_column_modes(cfg, modes)
        self.assertEqual([prefs.column_mode(cfg, k) for k in prefs.PACE_COLUMNS], ["always","hold","off"])
        self.assertEqual(prefs.column_mode(cfg, "best"), "hold")
        self.assertEqual(prefs.column_mode(cfg, "status"), "off")

    def test_manual_loss_or_scoped_engineer_plan(self):
        import yassno_strategy as sim
        race = sim.Race(69, 3.63, 90, 3, 25, minimum=2, maximum=3, weight=.15)
        rubber = sim.Compound("Soft", 77, (2.5, 2.2, 1.7, 1.5), .04)
        plan = sim.strategies(race, [rubber])[0]
        self.cfg["st_pit_loss"] = 0
        with tempfile.TemporaryDirectory() as td, patch.object(self.i.profiles, "settings_dir", return_value=Path(td)):
            for game in ("rf2", "lmu", "iracing"):
                self.frame["game"] = game
                key = self.i.identity(self.frame, self.me)
                self.i.save_plan(key, race, plan)
                engine = self.i.RaceIntel()
                engine.update(self.frame, self.cfg)
                self.assertEqual(engine.loss, plan.legs[0].cost)
                self.assertNotEqual(engine.loss, plan.service)
                self.assertEqual(engine.pit_loss(self.frame, self.me, {"st_pit_loss": "22,4"}), 22.4)
                for other in ({"track":"Imola"}, {"track_len":5500}):
                    wrong = self.i.RaceIntel()
                    wrong.update(dict(self.frame, **other), self.cfg)
                    self.assertIsNone(wrong.loss)
                me = dict(self.me, model="Other")
                self.assertIsNone(self.i.RaceIntel().pit_loss(self.frame, me, {}))
                self.assertIsNone(self.i.next_loss({"stops": []}, 0))
                self.assertEqual(self.i.next_loss({"stops": [[21, 21.3], [40, 31.7]]}, 1), 31.7)

    def test_directions_windows_and_minimum_evidence(self):
        self.advance()
        self.lap()
        for i in range(10):
            self.lap(100 + .1*i)
            self.advance(1.2)
            values = self.query()[0]
            if i < 2:
                self.assertEqual(values[2], (None,None,None))
        for window in (3,5,10):
            results, marker = self.query(window)
            self.assertAlmostEqual(results[1][0], 100 + (19 - window)*.05)
            self.assertEqual(results[1][1:], (None, None))
            self.assertAlmostEqual(results[2][1], 1)
            self.assertAlmostEqual(results[2][2], .022 * results[2][0])
            self.assertAlmostEqual(results[3][1], -1)
            self.assertAlmostEqual(results[3][2], .02 * results[3][0])
            self.assertIn("↑", self.i.pace_text("catch", results[2])[0])
            self.assertIn("↓", self.i.pace_text("catch", results[3])[0])
        for gap, delta in ((-3, 1), (2, -1), (2, 0), (2, .001), (None, 1)):
            self.assertIsNone(self.i.catch_laps(gap, delta))
        self.assertAlmostEqual(self.i.catch_laps(6, .5), 12)

    def test_pit_outliers_invalid_and_session_reset(self):
        self.advance()
        self.lap()
        self.lap(100.1)
        self.lap(168)
        self.me["in_pits"] = True
        self.advance(12)
        self.lap(101.)
        self.me["in_pits"] = False
        self.advance(5)
        self.lap(102.)
        self.frame["yellow"] = 1
        self.advance(17)
        self.frame["yellow"] = 0
        self.lap(100.4)
        self.lap(100.8, True)
        self.lap(101.3)
        self.lap(100.5)
        self.lap(100.6)
        self.assertEqual(list(self.engine.history[1].samples), [100.1,100.5,100.6])
        self.assertAlmostEqual(self.query()[0][1][0], 100.4)
        self.frame["session_start"] += 1
        self.advance()
        self.assertIsNone(self.query()[0][1][0])
        self.frame["kind"]="QUALIFYING"
        self.advance()
        self.assertIsNone(self.query()[1])

    def test_delay_and_repeated_lap(self):
        self.advance()
        self.lap()
        self.lap()
        self.assertEqual(len(self.engine.history[1].samples),0)
        self.me["last"] = 101.
        self.advance(.25)
        self.advance(.25)
        self.assertEqual(list(self.engine.history[1].samples),[101.])
        self.lap(101.)
        self.advance(1.1)
        self.assertEqual(list(self.engine.history[1].samples),[101.,101.])
        self.me["laps"] -= 2
        self.advance()
        self.assertFalse(self.engine.history[1].samples)

    def test_no_guess_during_pit_yellow_or_disconnect(self):
        self.advance()
        self.assertIsNotNone(self.query()[1])
        self.frame["yellow"]=1
        self.assertIsNone(self.query()[1])
        self.frame["yellow"]=0
        self.me["in_pits"]=True
        self.assertIsNone(self.query()[1])
        self.me["in_pits"]=False
        self.behind["missing_position"]=True
        self.assertIsNone(self.query()[1])
        self.behind["finish"]=5
        self.assertEqual(self.query()[1],(2,25))
        self.assertIsNone(self.engine.analyze(self.frame,self.field,None,3,True)[1])


class RaceStrategyTests(unittest.TestCase):
    def setUp(self):
        import yassno_strategy as s
        self.s = s
        self.tyre = s.Compound("Soft", 77, (2.5, 2.2, 1.7, 1.5), .04)
        self.race = s.Race(69, 3.63, 90, 3, 25, minimum=2, maximum=3, weight=.15)

    def test_strategy_jerez_balance_and_crossover(self):
        plans = self.s.strategies(self.race, [self.tyre])
        self.assertEqual({len(p.stops) for p in plans}, {2,3})
        self.assertEqual(plans[0].stops, (23,46))
        self.assertEqual([p.total for p in plans], sorted(p.total for p in plans))
        for p in plans:
            self.assertAlmostEqual(p.legs[0].start + sum(l.add for l in p.legs), 3.63*69+p.legs[-1].left)
            for i, leg in enumerate(p.legs):
                self.assertGreaterEqual(leg.left, 3-1e-6)
                self.assertLessEqual(leg.left+leg.add, 90+1e-6)
                if i < len(p.stops):
                    self.assertAlmostEqual(leg.left+leg.add, p.legs[i+1].start)
                self.assertEqual(len(leg.rubber),4)
                self.assertAlmostEqual(min(leg.rubber), 100-(leg.age+leg.length)*2.5)
            self.assertAlmostEqual(p.service, 25*len(p.stops))
        explanation, safe = self.s.advice(plans, 15)
        self.assertIn("0.362", explanation)
        self.assertGreater(safe.worst, plans[0].worst)

    def test_tank_shortfall_and_bad_schedule(self):
        from dataclasses import replace
        for rules in (dict(capacity=60), dict(start=91), dict(refuel=False), dict(capacity=4, warmup=2)):
            with self.assertRaises(ValueError):
                self.s.strategies(replace(self.race, **rules), [self.tyre])
        self.assertIsNone(self.s.simulate(self.race, [self.tyre], [(20,0,True), (29,0,True), (20,0,True)]))
        self.assertIsNone(self.s.simulate(self.race, [self.tyre], [(24,0,True), (23,0,False), (22,0,True)]))

    def test_manual_plan_requires_evidence_or_explicit_inputs(self):
        data = dict(laps="69", burn="3,61", reserve="2", pit="24", warmup="0", minimum="0",
                    maximum="5", min_rubber="10", must_use="1")
        tyres = [["Soft","1:17,5","","1","2","3","4"]]
        with self.assertRaisesRegex(ValueError,"Бак"):
            self.s.read_race(data, tyres)
        data["capacity"]="90"
        with self.assertRaisesRegex(ValueError,"Потеря темпа"):
            self.s.read_race(data, tyres)
        tyres[0][2]="0"
        tyres[0][-1]=""
        with self.assertRaisesRegex(ValueError,"ЗП"):
            self.s.read_race(data, tyres)
        tyres[0][-1]="4"
        race, tyres, tolerance = self.s.read_race(data, tyres)
        self.assertAlmostEqual(tyres[0].pace,77.5)
        self.assertEqual(race.burn,3.61)
        self.assertIsNone(self.s.estimate([])["rate"])

    def test_simultaneous_service_no_refuel_and_tyres(self):
        s=self.s
        tyre=s.Compound("A", 90, (1,2,3,4), .1)
        other=s.Compound("B", 91, (2,1,1,1), .035)
        for service, loss in (("parallel",22),("serial",27),("fixed",15)):
            race=s.Race(10,2,14,2,15,minimum=1,maximum=1,must_use=2,service=service,
                        rate=2,tyre_time=7,change="always",start=12)
            plan=s.simulate(race,[tyre,other],[(5,0,True),(5,1,True)])
            self.assertEqual(plan.service, loss)
            self.assertEqual(plan.legs[0].add,10)
            self.assertEqual(plan.legs[0].left,2)
            self.assertEqual(plan.legs[0].rubber,(95,90,85,80))
            self.assertEqual(plan.legs[1].rubber,(90,95,95,95))
            self.assertIsNone(s.simulate(race,[tyre,other],[(5,0,True),(5,0,True)]))
            self.assertTrue(all(len({leg.compound.name for leg in p.legs})==2 for p in s.strategies(race,[tyre,other])))
        nofuel=s.Race(10,2,23,2,15,minimum=1,maximum=1,warmup=1,refuel=False,change="always")
        plan=s.strategies(nofuel,[tyre])[0]
        self.assertEqual((plan.legs[0].start,plan.legs[0].add,plan.legs[-1].left),(22,0,2))
        keep=s.Race(10,2,12,2,15,change="never")
        plan=s.strategies(keep,[tyre])[0]
        self.assertEqual(plan.legs[1].rubber,(90,80,70,60))
        self.assertFalse(plan.legs[1].new)

    def test_sessions_split_by_layout_and_clean_laps(self):
        s=self.s
        logs=[]
        for i, game in enumerate(("lmu","iracing","rf2")):
            for meters in (4120, 5170):
                rows=[dict(lap=j, time=82.5+j*.05, fuel_used=2.3, fuel_left=52-2.3*j, tyres=[1-j*.02]*4,
                           tyre_used=[.02]*4) for j in range(1,8)]
                rows[1]["pit"]=True
                rows[3]["time"]=None
                rows[4]["valid"]=False
                rows[5]["time"]=150
                rows[6]["wear_known"]=[False]*4
                entry=dict(game=game, model="GT", track="Park", track_len=meters, label="Race", started="2026-01-02",
                           tank_l=73, race_laps=40, laps=rows)
                logs.append((str((i,meters)),entry))
        groups=s.catalog(logs)
        self.assertEqual(len(groups),6)
        for trips in groups.values():
            d=s.estimate(trips)
            self.assertEqual((d["clean"],d["burns"],d["tank"],d["distance"]),(3,3,73,40))
            t=d["tyres"][0]
            self.assertEqual((t.longest,t.fade,t.wear[0]),(1,None,2.0))

    def test_lts_cache_duplicates_and_wear_units(self):
        s=self.s
        rec={"track":"Test","car":"XX1","id":"Test GP","sessions":[dict(source="dam",car="XX1",file="session.ld",
             laps=[dict(lap=i,time=91.,burn=2.4,fuel=70-i*2.4,loss=[.6,1.1,1.25,1.6]) for i in range(1,10)])]}
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,"result-auto.json").write_text(json.dumps(rec))
            groups=s.catalog([],folder,rec)
            stats=s.estimate(next(iter(groups.values())))
        self.assertEqual((len(groups),stats["clean"],stats["burns"]),(1,9,9))
        self.assertAlmostEqual(stats["tyres"][0].wear[1],1.1)
        self.assertIsNone(stats["tyres"][0].fade)

    def test_strategy_corrects_mass_only_between_matched_stints(self):
        s=self.s
        sessions=[]
        for i, initial in enumerate((30,55,80,105)):
            laps=[]
            for j in range(10):
                mid=initial - 2*j - 1
                pace=80+mid*.021+j*.072
                laps.append(s.Sample(j+1,pace,mid-1,2.,(1.,1.,1.,1.),"M",(1-(j+1)*.01,)*4))
            sessions.append(s.Session(str(i),laps))
        short=s.estimate(sessions[:1])
        self.assertIsNone(short["weight"])
        self.assertIsNone(short["tyres"][0].fade)
        fit=s.estimate(sessions)
        self.assertAlmostEqual(fit["weight"],.21)
        c=fit["tyres"][0]
        self.assertAlmostEqual(c.fade+.2*fit["weight"],.072)
        self.assertEqual((c.longest,c.count),(10,40))

    def test_stop_limits_degradation_and_lap_ledger(self):
        from dataclasses import replace
        s=self.s
        tyres=[s.Compound("Soft", 80,(2,1.8,1.5,1.4),.16),
               s.Compound("Hard", 81,(1,.9,.8,.7),.02)]
        r=s.Race(14,3,44,2,12,minimum=1,maximum=1,must_use=2,max_stint=9,service="serial",
                 tyre_time=7,rate=4,weight=.16)
        p=s.strategies(r,tyres)
        self.assertTrue(len({q.stops for q in p})>1)
        for option in p:
            self.assertEqual(len(option.stops),1)
            self.assertEqual(len({leg.compound.name for leg in option.legs}),2)
            for leg in option.legs:
                self.assertLessEqual(leg.length,9)
                self.assertAlmostEqual(leg.running, s.stint_time(r,leg.compound,leg.age,leg.length,leg.start))
        self.assertEqual(s.strategies(r,tyres,lambda:True),[])
        for opts in (dict(max_stint=5),dict(change="never"),dict(must_use=3)):
            with self.assertRaises(ValueError):
                s.strategies(replace(r,**opts),tyres)

    def test_strategy_rejects_bad_telemetry_and_unknown_wear(self):
        s=self.s
        rows=[dict(lap=1, time=72., pit=True),dict(lap=2, time=78.4, partial=True),
              dict(lap=3, time=78.1, tyre_used=[.02,.02,.02,.02], wear_known=[True,False,True,True]),
              dict(lap=4,time=78.5, fuel_used=float("nan"),tyre_used=[], fuel_left=0)]
        source=s.stats_session(dict(laps=rows))
        data=s.estimate([source])
        self.assertEqual(data["clean"],2)
        self.assertEqual(data["tyres"][0].wear,(2.,None,2.,2.))
        self.assertIsNone(data["rate"])
        self.assertIsNone(data["tyres"][0].fade)
        self.assertIsNone(data["tyres"][0].scatter)
        with self.assertRaises(ValueError):
            s.read_race(dict(laps="NaN"), [])
        self.assertEqual(s.catalog([("bad.json",None), ("bad2.json", [])]),{})

    def test_strategy_endpoints_without_computed_deltas(self):
        s = self.s
        def row(n, fuel, left, **kw):
            return dict(lap=n, time=81, fuel_left=fuel, tyres=[left]*4, **kw)
        data = s.stats_session(dict(laps=[
            row(1, 45, .99), row(2, 42, .97), row(3, 38, .95, pit=True),
            row(4, 34, .94), row(5, 65, 1, refuel=True), row(6, 62, .99)]))
        self.assertAlmostEqual(data.laps[1].burn, 3)
        self.assertAlmostEqual(data.laps[1].wear[1], 2)
        self.assertIsNone(data.laps[2].burn)
        self.assertIsNone(data.laps[-1].burn)
        self.assertEqual(len(data.laps), 4)

    def test_strategy_faster_tyres_change_stop_count(self):
        from dataclasses import replace
        s = self.s
        rules = replace(self.race, weight=0.)
        long = s.strategies(rules,[replace(self.tyre,fade=0.)])[0]
        short = s.strategies(rules,[replace(self.tyre,fade=.25)])[0]
        self.assertEqual(len(long.stops),2)
        self.assertEqual(len(short.stops),3)
        self.assertGreater(short.worst, long.worst)
        for plan in s.strategies(replace(rules,warmup=2.,start=90), [self.tyre]):
            self.assertAlmostEqual(plan.legs[0].start,88)
            self.assertAlmostEqual(plan.legs[-1].left,88+sum(g.add for g in plan.legs)-rules.burn*69)

class BobbleTests(unittest.TestCase):
    def test_motion_from_game_buffers_and_sdk(self):
        import yassno_readers as r
        import yassno_bobble as b

        def frame_for(game):
            if game == "rf2":
                sc, tel = bytearray(r.RF2_SCORING_SIZE), bytearray(r.RF2_TEL_SIZE)
                si, car, off = r.RF2_SCORING_INFO, r.RF2_SCORING_VEH, r.RF2_TEL_VEH
                scoring = {k: v + si for k, v in r.SCORING_REL.items()}
                tel[r.RF2_TEL_COUNT] = 1
                sc[si + r.RF2_IN_REALTIME] = 1
            else:
                sc = tel = bytearray(r.MAPPING_SIZE)
                scoring, car, off = r.SCORING, r.VEHICLE["base"], r.TELEMETRY["base"]
                sc[r.TELEMETRY_ACTIVE] = 1
            sc[scoring["num_vehicles"]] = 1
            sc[scoring["track"]:scoring["track"]+5] = b"Jerez"
            sc[car+199] = sc[car+196] = 1
            sc[car+4:car+9] = b"Pilot"
            sc[car] = tel[off] = 8
            struct.pack_into("<d", tel, off+r.TELEMETRY["elapsed"], 9.)
            struct.pack_into("<4d", tel, off+r.TELEMETRY["local_vel"]+16, -30., -9.81, 1., 6.)
            return r.parse_rf2(sc, tel) if game == "rf2" else r.parse_session(sc)

        for game in ("lmu", "rf2"):
            frame = frame_for(game)
            self.assertEqual(frame["bobble_accel"], (-9.81, 1., 6.))
            pose, _ = b.Driver().tick(0, frame, lambda f: None)
            self.assertGreater(pose[0], 0)
            self.assertGreater(pose[1], 0)

        def ir(values):
            return r.IracingReader().parse(T.build(12, .4, 45, values))
        sparse = ir({})
        self.assertEqual(b.forces(sparse), (None, None, None))
        self.assertIsNone(sparse["oil_warning"])
        frame = ir({"LatAccel": 10., "LongAccel": -5., "VertAccel": 13., "EngineWarnings": 4})
        x, y, z = b.forces(frame)
        self.assertLess(x, 0)
        self.assertGreater(y, 0)
        self.assertAlmostEqual(z, 13/b.G)
        me = next(c for c in frame["cars"] if c["player"])
        self.assertIn("oil", [m[1] for m in b.warnings_for(frame, me, None)])

    def test_no_motion_from_frozen_or_disconnected_session(self):
        import yassno_bobble as b
        me = dict(player=True, has_tel=True, speed=40)
        frame = dict(game="lmu", track="Spa", cars=[me], bobble_accel=(16., 0., 12.), rain=.2)
        for missing in (None, {"paused": True}, {"in_realtime": False}, {}):
            d = b.Driver()
            for i in range(50):
                frame["player_elapsed"] = i * .02
                pose, message = d.tick(i*.02, frame, lambda f: None)
            self.assertTrue(message)
            self.assertGreater(abs(pose[0]), 5)
            paused = None if missing is None else dict(frame, **missing)
            for i in range(50, 150):
                pose, message = d.tick(i*.02, paused, lambda f: None)
            self.assertIsNone(message)
            self.assertLess(max(map(abs, pose)), .01)

    def test_warning_priority_and_unknown_channels(self):
        import yassno_bobble as b
        me = dict(player=True, has_tel=True, speed=60, fuel=9, wheels=[dict(wear=.1, wear_known=False)])
        frame = {"cars": [me]}
        fuel = dict(n=1, laps_fuel=2.)
        self.assertFalse(b.warnings_for(frame, me, fuel))
        fuel["n"] = 2
        notice = b.Notices()
        active = b.warnings_for(frame, me, fuel)
        self.assertEqual(notice.update(0, active)[1], "fuel")
        me["wheels"][0]["wear_known"] = True
        active = b.warnings_for(frame, me, fuel)
        self.assertEqual(notice.update(1, active)[1], "tyres")
        self.assertIsNone(notice.update(5, active))
        self.assertIsNone(notice.update(120, active))
        notice.update(126, [])
        self.assertEqual(notice.update(128, active)[1], "tyres")

    def test_art_and_screen_bounds(self):
        import yassno_bobble as b
        self.assertEqual(len(b.FIGURES), 8)
        for key, _ in b.FIGURES:
            for scale in (.5, 1., 2.5):
                size = round(scale * b.SIZE)
                neutral = b.sprite(key, size, 0, 0)
                for angle, nod in [(-18, -1.15), (18, 1.15)]:
                    pose = b.sprite(key, size, angle, nod)
                    self.assertEqual(pose.size, (size, size))
                    self.assertTrue(0 < pose.getbbox()[0] < pose.getbbox()[2] < size)
                    self.assertGreater(pose.getbbox()[1], 0)
                    self.assertLess(pose.getbbox()[3], size)
                    foot = (0, round(size * .75), size, size)
                    self.assertEqual(neutral.crop(foot).tobytes(), pose.crop(foot).tobytes())
        screens = [(-1920, -180, 0, 900), (0, 0, 1280, 720)]
        for left, top, right, bottom in screens:
            for size in (45, 136, 408):
                for x in (left, right - size):
                    for y in (top, bottom - size):
                        px, py = b.placement((x, y, size, size), (190, 62), screens)
                        self.assertTrue(left <= px <= right - 190 and top <= py <= bottom - 62)
                        self.assertTrue(px + 190 <= x or px >= x + size)


class AeroTests(unittest.TestCase):
    def test_shared_memory_fields(self):
        from yassno_readers import read_aero
        raw = bytearray(1888)
        struct.pack_into("<2d", raw, 508, 1000, 2000)
        for i in range(4):
            struct.pack_into("<d", raw, 848 + i * 260 + 104, 2000)
        self.assertEqual(read_aero(raw, 0)["force"], (1000, 2000))
        self.assertEqual(read_aero(raw, 0)["loads"], (4000, 4000))
        self.assertEqual(read_aero(raw, 0)["load_source"], "tyre")
        for i in range(4):
            struct.pack_into("<d", raw, 848 + i * 260 + 104, 0)
            struct.pack_into("<d", raw, 848 + i * 260 + 16, 3400 + i * 100)
        self.assertEqual(read_aero(raw, 0)["loads"], (6900, 7300))
        self.assertEqual(read_aero(raw, 0)["load_source"], "suspension")
        raw[848+178] = 1
        self.assertTrue(read_aero(raw, 0)["wheel_damage"])
        raw[544] = 1
        self.assertTrue(read_aero(raw, 0)["damage"])
        raw[544] = 255
        self.assertIsNone(read_aero(raw, 0))

    def test_estimation_and_session_reset(self):
        for game in ("rf2", "lmu"):
            with self.subTest(game=game):
                tracker = O.AeroTracker()
                me = dict(player=True, key=1, vehicle="car", speed=0, fuel=30, lap_dist=120)
                aero = dict(damage=False, force=(0, 0), loads=(4000, 4000), accel=(0, 0, 0), flap=(0, 0))
                frame = dict(game=game, track="test", session_start=1, cars=[me], aero=aero,
                             inputs=dict(brk=0, steer=0), player_elapsed=0)
                tracker.update(frame)
                me["speed"] = 50
                aero["force"] = (1000, 2000) if game == "rf2" else (0, 0)
                aero["loads"] = (5000, 6000)
                for i in range(1, 8):
                    frame["player_elapsed"] = i * .2
                    tracker.update(frame)
                self.assertEqual(tracker.result, (0, 0, 0))
                aero["damage"] = True
                aero["force"] = (900, 1600) if game == "rf2" else (0, 0)
                aero["loads"] = (4900, 5600)
                for i in range(8, 28):
                    frame["player_elapsed"] = i * .2
                    tracker.update(frame)
                self.assertEqual(tuple(round(v, 1) for v in tracker.result), (10, 20, 16.7))
                frame.update(session_start=2, player_elapsed=0)
                tracker.update(frame)
                self.assertIsNone(tracker.result)


    def test_lmu_calibrates_without_stopping_or_repeating_track_position(self):
        tracker = O.AeroTracker()
        me = dict(player=True, key=1, vehicle="car", speed=0, fuel=30, lap_dist=0)
        aero = dict(damage=False, force=(0, 0), loads=None, load_source="suspension", accel=(0, 0, 0), flap=(0, 0))
        frame = dict(game="lmu", track="test", session_start=1, cars=[me], aero=aero,
                     inputs=dict(brk=0, steer=0), player_elapsed=0)
        fuel_weight = me["fuel"] * .75 * 9.81 / 2
        t = 0
        for speed in (15, 23, 31, 39, 47, 55):
            for accel in (0, 2):
                for _ in range(5):
                    t += .2
                    me.update(speed=speed, lap_dist=me["lap_dist"] + 17)
                    x = speed ** 2 / 2500
                    aero.update(loads=(4000 + 1000*x + 150*accel + fuel_weight,
                                       5000 + 2000*x - 150*accel + fuel_weight), accel=(0, 0, accel))
                    frame["player_elapsed"] = t
                    tracker.update(frame)
        self.assertIsNone(tracker.static)
        self.assertTrue(tracker.ready)
        self.assertEqual(tracker.result, (0, 0, 0))
        aero["damage"] = True
        for i in range(20):
            t += .2
            me.update(speed=50, lap_dist=2000 + i * 19)
            aero.update(loads=(4900 + fuel_weight, 6600 + fuel_weight), accel=(0, 0, 0))
            frame["player_elapsed"] = t
            tracker.update(frame)
        self.assertEqual(tuple(round(v, 1) for v in tracker.result), (10, 20, 16.7))
        aero["wheel_damage"] = True
        frame["player_elapsed"] = t + .2
        tracker.update(frame)
        self.assertIsNone(tracker.result)
        self.assertEqual(tracker.reason, "wheel damage")

    def test_suspension_estimate_ignores_short_load_spikes(self):
        tracker = O.AeroTracker()
        for i in range(20):
            tracker.last = i * .2
            tracker.add_estimate((900, 1600), (1000, 2000), (1000, 2000), 1)
        self.assertEqual(tuple(round(v, 1) for v in tracker.result), (10, 20, 16.7))
        # Short kerb/load-transfer disturbances must not rewrite the damage estimate.
        for i in range(20, 25):
            tracker.last = i * .2
            tracker.add_estimate((1500, 2600), (1000, 2000), (1000, 2000), 1)
        self.assertEqual(tuple(round(v, 1) for v in tracker.result), (10, 20, 16.7))

class Misc(unittest.TestCase):
    def test_session_clock(self):
        fr = {"label": "PRACTICE", "kind": "PRACTICE", "elapsed": 100.0, "end_et": 900.0, "max_laps": 0, "cars": []}
        old = O.game_now
        O.game_now = lambda: None
        try:
            self.assertEqual(O.session_clock(fr), ("PRACTICE", "0:13:20", ""))
        finally:
            O.game_now = old

    def test_parse_session_yaml(self):
        info = O.parse_ir_session(T.YAML)
        self.assertEqual(info["track"], "Circuit de Spa-Francorchamps")
        self.assertEqual([s["type"] for s in info["sessions"]], ["Practice", "Race"])
        self.assertIn(2, info["drivers"])

    def test_readers_module_names_visible(self):
        for name in ("IracingReader", "AutoReader", "FINISH_STATES", "_ir_val", "parse_ir_session"):
            self.assertTrue(hasattr(O, name), name)

    def test_lmu_rf2_reader_helpers(self):
        self.assertTrue(callable(O.class_from_name))


class LapLogTests(unittest.TestCase):
    @staticmethod
    def frame(laps, last, best=None, pit=False, temp=24.0, key="s1"):
        me = {"player": True, "laps": laps, "last": last, "best": best, "in_pits": pit, "garage": False}
        return {"cars": [me], "session_start": key, "track": "T", "kind": "race", "track_temp": temp}

    def feed(self, steps, key="s1"):
        ll = O.LapLog()
        for laps, last, kw in steps:
            ll.update(self.frame(laps, last, key=key, **kw))
        return ll

    def test_records_completed_laps_only(self):
        ll = self.feed([(3, 0, {}), (3, 0, {}), (4, 100.5, {}), (4, 100.5, {}), (5, 99.9, {"temp": 25.0})])
        self.assertEqual([l["n"] for l in ll.laps], [4, 5])
        self.assertEqual(ll.laps[1]["temp"], 25.0)

    def test_delta_prev_and_best(self):
        ll = self.feed([(1, 0, {}), (2, 100.0, {}), (3, 101.0, {}), (4, 99.5, {})])
        d = [r["d"] for r in ll.rows(5, "prev")]
        self.assertEqual(d[0], None)
        self.assertAlmostEqual(d[1], 1.0)
        self.assertAlmostEqual(d[2], -1.5)
        db = [r["d"] for r in ll.rows(5, "best")]
        self.assertAlmostEqual(db[2], -0.5)

    def test_count_best_and_pit_laps(self):
        ll = self.feed([(1, 0, {})] + [(1 + i, 100.0 + i, {"pit": i == 2}) for i in range(1, 8)])
        self.assertEqual(len(ll.rows(3)), 3)
        t, n = ll.best()
        self.assertAlmostEqual(t, 101.0)
        pit_row = next(r for r in ll.rows(8) if r["pit"])
        self.assertIsNone(pit_row["d"])

    def test_game_best_wins_and_session_reset(self):
        ll = self.feed([(1, 0, {}), (2, 100.0, {"best": 98.0})])
        self.assertEqual(ll.best(), (98.0, None))
        ll.update(self.frame(1, 0, key="s2"))
        self.assertEqual(ll.laps, [])


class CornerTests(unittest.TestCase):
    @staticmethod
    def rounded_rect(W=300, H=140, r=35, step=3.0):
        import math
        pts, x, y, h = [], 0.0, 0.0, 0.0
        for kind, v in (("L", W / 2 - r), ("A", 0), ("L", H - 2 * r), ("A", 0), ("L", W - 2 * r), ("A", 0), ("L", H - 2 * r), ("A", 0), ("L", W / 2 - r)):
            if kind == "L":
                for _ in range(int(v / step)):
                    pts.append((x, y)); x += math.cos(h) * step; y += math.sin(h) * step
            else:
                n = int(math.pi / 2 * r / step)
                for _ in range(n):
                    pts.append((x, y)); x += math.cos(h) * step; y += math.sin(h) * step; h += (math.pi / 2) / n
        return pts

    def test_four_corners_in_order(self):
        cs = O.detect_corners(self.rounded_rect())
        self.assertEqual([c[1] for c in cs], [1, 2, 3, 4])
        self.assertEqual([c[0] for c in cs], sorted(c[0] for c in cs))

    def test_gentle_bend_is_not_a_corner(self):
        import math
        R, n = 2000.0, 1200
        arc = [(R * math.cos(2 * math.pi * i / n), R * math.sin(2 * math.pi * i / n)) for i in range(n)]
        self.assertEqual(O.detect_corners(arc), [])


class FuelPitWarnTests(unittest.TestCase):
    def run_engine(self, laps_fuel, thr):
        eng = O.AlertEngine()
        me = {"player": True, "garage": False, "in_pits": False, "penalties": 0, "flag": 0, "wheels": None, "laps": 5}
        frame = {"cars": [me], "session_start": 1, "track": "T", "kind": "RACE", "yellow": 0, "game_phase": 5, "rain": 0.0, "max_laps": 0}
        old = O.fuel_calc.compute
        O.fuel_calc.compute = lambda *a, **k: {"laps_fuel": laps_fuel}
        try:
            eng.update(frame, {"fuel_pit_laps": thr})
        finally:
            O.fuel_calc.compute = old
        return eng.active()

    def test_pit_warning(self):
        it = self.run_engine(0.7, 1.0)
        self.assertEqual(it[0][0], 4)
        self.assertIn("ПИТ-СТОП", it[0][1])
        self.assertNotIn("ПИТ-СТОП", self.run_engine(1.4, 1.0)[0][1])      # 1.4 круга — ещё обычное «мало топлива»
        self.assertNotIn("ПИТ-СТОП", self.run_engine(0.7, 0)[0][1])         # порог 0 — выключено


class PitLogTests(unittest.TestCase):
    def test_stop_lap_and_duration(self):
        pl = O.PitLog()
        car = lambda pit, laps: {"session_start": 1, "kind": "RACE", "cars": [{"key": 7, "in_pits": pit, "laps": laps}]}
        pl.update(car(False, 23), now=100)
        self.assertIsNone(pl.info(7, now=100))
        pl.update(car(True, 23), now=110)                       # заехал на 24-м круге
        self.assertEqual(pl.info(7, now=115), (24, 5.0, True))
        pl.update(car(False, 24), now=142)                      # выехал: стоял 32 с
        self.assertEqual(pl.info(7, now=150), (24, 32.0, False))
        pl.update(car(True, 24), now=200); pl.update(car(False, 24), now=201)   # помеха 1 с — не стоп
        self.assertEqual(pl.info(7, now=300)[0:2], (24, 32.0))
        pl.update({"session_start": 1, "kind": "QUALIFY", "cars": []}, now=1)
        pl.update({"session_start": 2, "kind": "RACE", "cars": []}, now=2)
        self.assertIsNone(pl.info(7))                            # новая сессия — сброс


class MicroSectorTests(unittest.TestCase):
    L = 4000.0

    def lap(self, tr, speeds, start=0.0, others=None, dt=0.05, upto=None):
        """Один круг подряд (с продолжением с того же места); speeds — скорость на каждой четверти круга.
        others: список (ключ, класс, множитель времени)."""
        t = start
        st = tr.__dict__.setdefault("_h", {"d": 0.0, "o": {}})
        target = upto if upto is not None else (int(st["d"] // self.L) + 1) * self.L + 1.0
        while st["d"] < target:
            q = min(3, int((st["d"] % self.L) / (self.L / 4)))
            st["d"] += speeds[q] * dt
            cars = [{"key": 0, "cls": "HY", "player": True, "in_pits": False, "garage": False, "lap_dist": st["d"] % self.L, "vehicle": "v"}]
            for k, cl, m in (others or []):
                x = st["o"].get(k, 0.0)
                x += speeds[min(3, int((x % self.L) / (self.L / 4)))] / m * dt
                st["o"][k] = x
                cars.append({"key": k, "cls": cl, "player": False, "in_pits": False, "garage": False, "lap_dist": x % self.L, "vehicle": "o"})
            t += dt
            tr.update({"cars": cars, "track_len": self.L, "track": "T"}, t)
        return t

    def test_first_laps_colours(self):
        tr = O.MicroTracker()
        t = self.lap(tr, [50] * 4)                            # заход на круг: круг неполный, не считается
        self.assertEqual(len(tr.laps), 0)
        t = self.lap(tr, [50] * 4, t)
        self.assertEqual(len(tr.laps), 1)
        t = self.lap(tr, [50] * 4, t, upto=tr._h["d"] + self.L * 0.9)
        vals, cur = tr.mine(4)
        self.assertEqual(vals[:3], ["P", "P", "P"])           # история есть только своя, ничья лучше — равные куски

    def test_slower_is_yellow_faster_is_purple(self):
        tr = O.MicroTracker()
        t = self.lap(tr, [50] * 4)
        t = self.lap(tr, [50] * 4, t)
        t = self.lap(tr, [62, 50, 50, 40], t, upto=tr._h["d"] + self.L * 0.98)
        vals, cur = tr.mine(4)
        self.assertEqual(vals[0], "P")                        # быстрее всего, что было
        self.assertEqual(vals[1], "P")
        t = self.lap(tr, [62, 50, 50, 40], t)                 # круг закончили — он теперь лучший
        t = self.lap(tr, [50, 58, 50, 50], t, upto=tr._h["d"] + self.L * 0.8)
        vals, _ = tr.mine(4)
        self.assertEqual(vals[0], "Y")                        # хуже собственного лучшего куска
        self.assertEqual(vals[1], "P")                        # быстрее лучшего

    def test_pit_lap_not_counted(self):
        tr = O.MicroTracker()
        t = self.lap(tr, [50] * 4)
        n0 = len(tr.laps)
        tr.cars[0]["in_pits"] = True
        tr.update({"cars": [{"key": 0, "cls": "HY", "player": True, "in_pits": True, "garage": False, "lap_dist": tr._h["d"] % self.L, "vehicle": "v"}], "track_len": self.L, "track": "T"}, t + 0.05)
        t = self.lap(tr, [50] * 4, t + 0.05)
        self.assertEqual(len(tr.laps), n0)                    # круг с заездом в боксы не пишется

    def test_other_class_does_not_matter(self):
        tr = O.MicroTracker()
        t = self.lap(tr, [50] * 4, others=[(7, "GT3", 1.0)])
        t = self.lap(tr, [50] * 4, t, others=[(7, "GT3", 1.0)])
        self.assertTrue(any(c == "GT3" for c, _, _ in tr.laps))
        b = tr.ensure(4)
        self.assertIn("GT3", b["all"])
        self.assertIn("HY", b["all"])


class BrakeTrackerTests(unittest.TestCase):
    L = 4000.0

    def frame(self, lap, dist, brk, last=0.0, pit=False):
        return {"cars": [{"key": 0, "player": True, "cls": "HY", "vehicle": "v", "laps": lap, "lap_dist": dist % self.L, "in_pits": pit,
                          "garage": False, "last": last, "pos": (dist * 0.1, 5.0)}],
                "track_len": self.L, "track": "T", "inputs": {"brk": brk, "thr": 0.0}}

    def drive(self, tr, lap, last=0.0, brake_at=(500.0, 2000.0), pit=False):
        d = 0.0
        while d < self.L - 1:
            b = 0.9 if any(a <= d < a + 120 for a in brake_at) else 0.0
            tr.update(self.frame(lap, d, b, last, pit))
            d += 5.0

    def test_points_of_best_lap(self):
        tr = O.BrakeTracker()
        self.drive(tr, 1)
        self.drive(tr, 2, last=90.0)
        self.drive(tr, 3, last=89.0, brake_at=(800.0, 2500.0, 3300.0))
        tr.update(self.frame(4, 0.0, 0.0, last=88.0))
        self.assertEqual(len(tr.points), 3)                 # лучший круг — третий, у него три торможения
        self.assertAlmostEqual(tr.points[0][2], 800.0, delta=8)

    def test_slower_lap_does_not_replace(self):
        tr = O.BrakeTracker()
        self.drive(tr, 1)
        self.drive(tr, 2, last=90.0)
        self.drive(tr, 3, last=95.0, brake_at=(100.0,))
        tr.update(self.frame(4, 0.0, 0.0, last=95.0))
        self.assertEqual(len(tr.points), 2)

    def test_pit_lap_ignored(self):
        tr = O.BrakeTracker()
        self.drive(tr, 1, pit=True)
        self.drive(tr, 2, last=90.0, pit=True)
        tr.update(self.frame(3, 0.0, 0.0, last=90.0, pit=True))
        self.assertEqual(tr.points, [])


class SetupsTests(unittest.TestCase):
    PATHS = ["README.md", "Spa/BMW M4 Mid DF 5.2.svm", "Spa/SRA BMW M4 High DF LVL 4.5.svm", "Spa/HY BMW LDF Low DF level 4.1.svm",
             "Spa/SRA 720S evo High DF LVL1.6.svm", "Spa/LMP3 Ligier High DF lvl 3.1.svm", "Sebring/BMW M4 Mid DF 5.2.svm", "Spa/sub/BMW M4 x.svm"]

    def setUp(self):
        import yassno_setups as S
        self.S = S

    def test_tracks(self):
        S = self.S
        for name, folder in (("Sebring International Raceway", "Sebring"), ("Circuit de la Sarthe", "Lemans"), ("Spa-Francorchamps", "Spa"),
                             ("Autódromo José Carlos Pace", "Interlagos"), ("Circuit of the Americas", "Circuit Of The Americas"),
                             ("Autódromo Internacional do Algarve", "Portimao"), ("Losail International Circuit", "Qatar")):
            self.assertEqual(S.track_folder(name), folder, name)
        self.assertIsNone(S.track_folder("Какая-то трасса"))

    def test_plan_cars(self):
        S = self.S
        f, files, err = S.plan(self.PATHS, "Spa-Francorchamps", "BMW M4 GT3 #31")
        self.assertEqual((f, err), ("Spa", ""))
        self.assertEqual(files, ["Spa/BMW M4 Mid DF 5.2.svm", "Spa/SRA BMW M4 High DF LVL 4.5.svm"])      # без чужих машин и вложенных папок
        self.assertEqual(S.plan(self.PATHS, "Spa", "BMW M Hybrid V8 #15")[1], ["Spa/HY BMW LDF Low DF level 4.1.svm"])
        self.assertEqual(S.plan(self.PATHS, "Spa", "McLaren 720S GT3 Evo")[1], ["Spa/SRA 720S evo High DF LVL1.6.svm"])
        self.assertIn("нет", S.plan(self.PATHS, "Spa", "Ferrari 499P #50")[2])
        self.assertIn("не опознана", S.plan(self.PATHS, "Nowhere", "BMW M4 GT3")[2])

    def test_download_no_overwrite(self):
        import tempfile
        S = self.S
        tree = {"tree": [{"path": p, "type": "blob"} for p in self.PATHS]}
        body = b'VehicleClassSetting="X"\nUpgradeSetting=(1,0,0,0)\n'
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "spa"))                              # папка трассы уже есть в другом регистре
            mine = os.path.join(d, "spa", "BMW M4 Mid DF 5.2.svm")
            open(mine, "wb").write(b"MY OWN")
            res = S.download(d, "Spa-Francorchamps", "BMW M4 GT3", tree_fn=lambda u: tree, get_fn=lambda u: body)
            self.assertTrue(res["ok"])
            self.assertEqual(res["saved"], ["SRA BMW M4 High DF LVL 4.5.svm"])
            self.assertEqual(res["skipped"], ["BMW M4 Mid DF 5.2.svm"])
            self.assertEqual(open(mine, "rb").read(), b"MY OWN")                # свой файл не затёрт
            self.assertTrue(os.path.isfile(os.path.join(d, "spa", "SRA BMW M4 High DF LVL 4.5.svm")))

    def test_api_down_uses_snapshot(self):
        import tempfile
        S = self.S

        def boom(url):
            raise OSError("403")
        with tempfile.TemporaryDirectory() as d:
            res = S.download(d, "Sebring International Raceway", "BMW M4 GT3", tree_fn=boom, get_fn=lambda u: b'VehicleClassSetting="X"\n')
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["saved"]), 2)

    def test_pack(self):
        import tempfile
        body = b'VehicleClassSetting="GT3 McLaren_720S_GT3_Evo WEC2026"\n'
        with tempfile.TemporaryDirectory() as d:
            r = self.S.download_pack(d, "Sebring International Raceway", "McLaren 720S GT3 Evo",
                                tree_fn=lambda u: (_ for _ in ()).throw(OSError("x")), get_fn=lambda u: body)
            self.assertEqual(len(r["saved"]), 7)
            r2 = self.S.download_pack(d, "Sebring", "McLaren 720S GT3 Evo", tree_fn=lambda u: (_ for _ in ()).throw(OSError("x")), get_fn=lambda u: body)
            self.assertEqual((len(r2["saved"]), len(r2["skipped"])), (0, 7))

    def test_pack_fuji(self):
        import tempfile
        body = b'VehicleClassSetting="GT3 Lamborghini_Huracan_GT3_Evo2 WEC2024"\n'
        off = lambda u: (_ for _ in ()).throw(OSError("x"))
        want = {"Lamborghini Huracan GT3 Evo2": 5, "Mercedes-AMG GT3 Evo": 8, "Ferrari 296 GT3": 12}
        with tempfile.TemporaryDirectory() as d:
            r = self.S.download_pack(d, "Fuji Speedway", "Lamborghini Huracan GT3 Evo2", tree_fn=off, get_fn=lambda u: body)
            self.assertEqual(len(r["saved"]), 5)
            r = self.S.download_pack(d, "Fuji Speedway", "Mercedes-AMG GT3 Evo", tree_fn=off, get_fn=lambda u: body)
            self.assertEqual(len(r["saved"]), 8)
            r = self.S.download_pack(d, "Fuji Speedway", "Ferrari 296 GT3", tree_fn=off, get_fn=lambda u: body)
            self.assertEqual(len(r["saved"]), 13)     # 12 из набора + 1 с ultimatesetuphub

    def test_local_folder(self):
        import tempfile
        S = self.S
        body = b'VehicleClassSetting="GT3 McLaren_720S_LMGT3_Evo WEC2026"\nUpgradeSetting=(1,0,0,0)\n'
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as game:
            for n in ("PACK 1.0 720S SEB CQ.svm", "PACK 1.0 720S SEB WR.svm", "PACK 1.0 720S SPA CQ.svm", "notes.txt"):
                open(os.path.join(src, n), "wb").write(body)
            open(os.path.join(src, "PACK 1.0 AMR SEB CQ.svm"), "wb").write(b'VehicleClassSetting="GT3 AstonMartin_Vantage_LMGT3 WEC2026"\nUpgradeSetting=(1,0,0,0)\n')
            os.makedirs(os.path.join(src, "monza"))
            open(os.path.join(src, "monza", "any name.svm"), "wb").write(body)       # трасса — по папке, машина — по заголовку внутри файла
            res = S.install_local(game, "Sebring International Raceway", "McLaren 720S GT3 Evo #7", [src])
            self.assertEqual(sorted(res["saved"]), ["PACK 1.0 720S SEB CQ.svm", "PACK 1.0 720S SEB WR.svm"])     # чужая трасса и чужая машина не берутся
            self.assertEqual(S.install_local(game, "Sebring International Raceway", "McLaren 720S GT3 Evo", [src])["saved"], [])
            self.assertEqual(len(S.install_local(game, "Autodromo Nazionale Monza", "McLaren 720S", [src])["saved"]), 1)
            self.assertEqual(S.car_key("PACK AMR SEB.svm"), "vantage")

    def test_rejects_non_setup(self):
        import tempfile
        S = self.S
        tree = {"tree": [{"path": p, "type": "blob"} for p in self.PATHS]}
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                S.download(d, "Spa", "BMW M4 GT3", tree_fn=lambda u: tree, get_fn=lambda u: b"<html>rate limit</html>")


class PosEventTests(unittest.TestCase):
    def test_gain_and_loss(self):
        me = types.SimpleNamespace(_pe={}, POS_HOLD=O.Overlay.POS_HOLD)
        f = {"session_start": 1}
        O.Overlay.pos_events(me, f, "ALL", {"a": 1, "b": 2})                 # первый кадр — только запоминаем
        ev = O.Overlay.pos_events(me, f, "ALL", {"a": 2, "b": 1})            # поменялись местами
        self.assertEqual(ev, {"a": -1, "b": 1})
        ev = O.Overlay.pos_events(me, f, "ALL", {"a": 2, "b": 1})            # подсветка держится
        self.assertEqual(ev, {"a": -1, "b": 1})
        me._pe[("ALL", "a")][2] -= 60                                         # прошло больше POS_HOLD
        self.assertEqual(O.Overlay.pos_events(me, f, "ALL", {"a": 2, "b": 1}), {"b": 1})
        self.assertEqual(O.Overlay.pos_events(me, {"session_start": 2}, "ALL", {"a": 2, "b": 1}), {})   # новая сессия — сброс


@unittest.skipUnless(os.environ.get("DISPLAY") or os.name == "nt", "нет экрана — самопроверку панелей пропускаем")
class BestLapTrackerTests(unittest.TestCase):
    """Всплывашка «Лучший круг»: срабатывает только когда рекорд гонки реально обновили."""

    @staticmethod
    def frame(bests, kind="RACE", start=1, me=0):
        cars = [{"key": i + 1, "driver": f"D{i}", "number": str(10 + i), "cls": "LMP2" if i < 2 else "LMGT3", "laps": 5,
                 "best": b, "player": i == me} for i, b in enumerate(bests)]
        return {"kind": kind, "session_start": start, "track": "T", "cars": cars}

    def test_events(self):
        t = O.BestLapTracker()
        t.update(self.frame([0.0, 0.0, 0.0]))
        self.assertIsNone(t.event)
        t.update(self.frame([100.0, 0.0, 0.0]))                       # первый круг в гонке — уже рекорд
        self.assertEqual((t.event["name"], t.event["time"], t.event["prev"]), ("D0", 100.0, None))
        t.event = None
        t.update(self.frame([100.0, 101.0, 0.0]))                     # хуже рекорда — молчим
        self.assertIsNone(t.event)
        t.update(self.frame([100.0, 99.4, 0.0]))
        self.assertEqual((t.event["name"], t.event["prev"], t.event["mine"]), ("D1", 100.0, False))
        t.update(self.frame([99.0, 99.4, 0.0]))                       # мой рекорд
        self.assertTrue(t.event["mine"])
        ev = t.event
        t.update(self.frame([99.0, 99.4, 0.0]))                       # без изменений — то же событие, не новое
        self.assertIs(t.event, ev)

    def test_join_mid_race_is_silent(self):
        t = O.BestLapTracker()
        t.update(self.frame([100.0, 99.0, 101.0]))                    # зашли в уже идущую гонку
        self.assertIsNone(t.event)
        t.update(self.frame([100.0, 98.5, 101.0]))
        self.assertEqual(t.event["time"], 98.5)

    def test_only_race_and_session_reset(self):
        t = O.BestLapTracker()
        t.update(self.frame([100.0, 99.0, 0.0], kind="QUALIFY"))
        t.update(self.frame([98.0, 99.0, 0.0], kind="QUALIFY"))
        self.assertIsNone(t.event)
        t.update(self.frame([0.0, 0.0, 0.0], start=2))
        t.update(self.frame([0.0, 90.0, 0.0], start=2))
        self.assertEqual(t.event["name"], "D1")
        t.update(self.frame([95.0, 0.0, 0.0], start=3))               # новая сессия: старый рекорд забыт, молча
        self.assertIsNone(t.event)

    def test_my_class_only(self):
        t = O.BestLapTracker()
        t.update(self.frame([0.0, 0.0, 0.0, 0.0], me=2), True)
        t.update(self.frame([95.0, 96.0, 110.0, 0.0], me=2), True)    # я в LMGT3: LMP2-рекорд не наш
        self.assertEqual(t.event["name"], "D2")
        t.update(self.frame([90.0, 96.0, 110.0, 109.0], me=2), True)
        self.assertEqual(t.event["name"], "D3")

    def test_fade(self):
        t = O.BestLapTracker()
        t.event = {"time": 99.0, "name": "X", "num": "1", "cls": "", "mine": False, "prev": None, "lap": 1, "t0": O.time.monotonic()}
        ev, a = t.shown(6)
        self.assertTrue(ev and 0.0 <= a <= 1.0)
        t.event["t0"] -= 3.0
        self.assertEqual(t.shown(6)[1], 1.0)
        t.event["t0"] -= 100.0
        self.assertEqual(t.shown(6), (None, 0.0))


class SelfTest(unittest.TestCase):
    def test_all_games(self):
        for g in ("iracing", "lmu", "rf2"):
            r = subprocess.run([sys.executable, os.path.join(ROOT, "yassno_overlay.py"), "--selftest", "--game", g],
                               cwd=ROOT, capture_output=True, timeout=90)
            out = r.stdout.decode("utf-8", "replace")
            self.assertIn("SELFTEST OK", out, f"{g}: {out[-600:]}")


class PitChip(unittest.TestCase):
    def test_text(self):
        self.assertEqual(O.pit_chip_text(8, 7.44), ("L8", "7.4s"))
        self.assertEqual(O.pit_chip_text(5, 54.2), ("L5", "54s"))
        self.assertEqual(O.pit_chip_text(12, 9.97), ("L12", "10s"))
        self.assertEqual(len(O.PIT_CHIP[True]), 4)


class NewBrandLogos(unittest.TestCase):
    def test_oreca_isotta(self):
        for model, slug in (("Oreca 07 Gibson", "oreca"), ("Isotta Fraschini Tipo 6-C", "isottafraschini")):
            _, _, sl = O.brand_of({"model": model, "vehicle": ""})
            self.assertEqual(sl, slug)
            for sub in ("", "c"):
                self.assertTrue(os.path.exists(os.path.join(O.HERE, "logos", sub, slug + ".png")), (sub, slug))


class FuelStretchVE(unittest.TestCase):
    def test_stretch_keeps_ve_height(self):
        import tkinter as tk
        root = tk.Tk()
        try:
            cv = tk.Canvas(root, width=100, height=100)
            fake = type("F", (), {})()
            fake.canvas, fake.ON, fake.width, fake.height, fake._cur_h = cv, "fuel", 100, 100, 150
            fake.main = type("M", (), {})()
            fake.main._m = type("C", (), {"cfg": {"sx_fuel": 1.0, "sy_fuel": 1.1}})()
            O.FuelWindow.stretch_size(fake)
            self.assertEqual(int(float(cv.cget("height"))), 165)        # высота блока с энергией × растяжка, а не обычная 100 × 1.1
        finally:
            root.destroy()
class StandingsOptions(unittest.TestCase):
    def test_leaders_and_player_stay_visible(self):
        for mode in ("table", "compact"):
            for count in (1, 2, 3, 4, 9, 25):
                for rows in (4, 5, 8, 12):
                    panel = types.SimpleNamespace(cfg={"rows": rows}, stand_mode=lambda: mode)
                    for me in range(count):
                        cars = [{"player": i == me, "pos": i+1} for i in range(count)]
                        shown = O.Overlay.visible_cars(panel, cars)
                        positions = [c["pos"] for c in shown]
                        self.assertEqual(shown[:3], cars[:3])
                        self.assertIn(cars[me], shown)
                        self.assertEqual(positions, sorted(set(positions)))
                        if mode == "table":
                            self.assertEqual(len(shown), min(count, rows))
                            self.assertEqual(positions[4:], [x + 1 for x in positions[3:-1]])

    def test_columns_toggle_once_per_press(self):
        cfg = {"hide_cols": ["status", "num"]}
        modes = {k: O.settings.column_mode(cfg, k) for k, _ in O.TOGGLE_COLS}
        modes["best"] = "hold"
        O.settings.save_column_modes(cfg, modes)
        self.assertEqual(cfg["hold_cols"], ["best"])
        self.assertEqual(set(cfg["hide_cols"]), {"status", "num"} | set(O.settings.PACE_COLUMNS))
        self.assertEqual(O.settings.column_mode(cfg, "last"), "always")
        panel = O.Overlay.__new__(O.Overlay)
        panel.cfg = dict(cfg, hotkeys={"stand_details": "F9"})
        panel.root = types.SimpleNamespace(after=lambda *args: None)
        panel._key_state = {}
        panel.details_visible = False
        events = []
        panel.layout_columns = lambda: events.append(panel.details_visible)
        with patch.object(O, "keys_down", lambda *vks: down and vks == (0x78,)):
            for down in (False, True, True, False, False):
                panel.poll_keys()
            self.assertEqual(events, [True])
            self.assertTrue(panel.details_visible)
            for down in (True, True, False):
                panel.poll_keys()
        self.assertEqual(events, [True, False])
        self.assertFalse(panel.details_visible)
        self.assertEqual(panel.cfg["hold_cols"], ["best"])
        self.assertIsNone(O.parse_hotkey("F9"))

    def test_wheel_and_keyboard_toggle_the_same_columns(self):
        panel = O.Overlay.__new__(O.Overlay)
        panel.cfg = {"hold_cols": ["best"], "stand_wheel": [1, 4], "hotkeys": {"stand_details": "F9"}}
        panel.root = types.SimpleNamespace(after=lambda *args: None)
        panel._key_state = {}
        panel.details_visible = False
        events = []
        panel.layout_columns = lambda: events.append(panel.details_visible)
        with patch.object(O, "keys_down", lambda *keys: keyboard and keys == (0x78,)), patch.object(O, "joy_state") as joy:
            for down, keyboard, expected in (({(1, 4)}, False, False), (set(), False, False),
                                             ({(0, 4), (1, 3)}, False, False), ({(1, 4)}, False, True),
                                             ({(1, 4)}, False, True), (set(), False, True),
                                             (set(), True, False), (set(), False, False)):
                joy.return_value = down
                panel.poll_keys()
                joy.assert_called_with((1,))
                self.assertEqual(panel.details_visible, expected)
            self.assertEqual(events, [True, False])
            panel.cfg.pop("stand_wheel")
            panel._hk = None
            joy.reset_mock()
            panel.poll_keys()
            joy.assert_not_called()

    def test_wheel_profiles_keep_keyboard_and_layout(self):
        import yassno_launcher as launcher
        with tempfile.TemporaryDirectory() as td:
            path = lambda g: str(Path(td) / (g + ".json"))
            with patch.object(launcher, "profile_path", path), patch.object(O.settings, "mirror"):
                for g in launcher.GAMES:
                    launcher.write_json(path(g), {"x": 275, "hotkeys": {"stand_details": "F9"}})
                for key in ((0, 31), (1, 0), None):
                    launcher.save_standings_button(key)
                    for g in launcher.GAMES:
                        data = launcher.read_json(path(g))
                        self.assertEqual(O.settings.standings_button(data), key)
                        self.assertEqual(data["hotkeys"]["stand_details"], "F9")
                        self.assertEqual(data["x"], 275)
        for value in (False, [0], [1, -1], [1, True], [0, 32], [16, 0], ["0", 3]):
            self.assertIsNone(O.settings.standings_button({"stand_wheel": value}))

    def test_independent_pit_fields_and_old_profile(self):
        self.assertEqual(O.settings.pit_fields({}), (True, True))
        self.assertEqual(O.settings.pit_fields({"st_pitinfo": False}), (False, False))
        for lap in (True, False):
            for duration in (True, False):
                cfg = {"st_pitinfo": lap, "st_pittime": duration}
                self.assertEqual(O.settings.pit_fields(cfg), (lap, duration))




class PerfProbeTests(unittest.TestCase):
    def test_probe_report(self):
        import tempfile
        pr = O.PerfProbe("lmu")
        pr.path = os.path.join(tempfile.mkdtemp(), "perf.log")
        f = pr.wrap("Окно", lambda x: x * 2)
        self.assertEqual([f(i) for i in range(5)], [0, 2, 4, 6, 8])
        for _ in range(3):
            pr.tick(0.002)
        txt = pr.report(1.0)
        self.assertIn("Окно", txt)
        self.assertIn("тиков/с", txt)
        pr.flush(pr.t0 + 11.0)
        self.assertTrue(os.path.isfile(pr.path))
        self.assertEqual(pr.stats, {})                      # после записи счётчики сбрасываются
        self.assertFalse(O.PROFILE)                         # по умолчанию замер выключен


class ZLiveProfileTests(unittest.TestCase):
    """Настройки на лету: оверлей применяет только то, что лаунчер реально поменял в профиле, и не трогает своё (положения окон)."""

    def setUp(self):
        import tempfile
        self.path = os.path.join(tempfile.mkdtemp(), "p.json")
        self.old = O.CFG_PATH
        O.CFG_PATH = self.path
        self.disk = {"font": 13, "rel_x": 100, "alpha": 0.9, "locked": True}
        self.write(self.disk)

        class Stub:
            LIVE_SKIP = O.Overlay.LIVE_SKIP
            prof_sig, prof_mark, poll_profile = O.Overlay.prof_sig, O.Overlay.prof_mark, O.Overlay.poll_profile

            def __init__(s):
                s.cfg, s.applied = dict(self.disk), []
                s.cfg["rel_x"] = 555                       # окно подвинули в оверлее, на диск ещё не сохранили
                s.prof_mark(from_disk=True)

            def apply_live(s, keys):
                s.applied.append(sorted(keys))
        self.ov = Stub()

    def tearDown(self):
        O.CFG_PATH = self.old

    def write(self, d):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(d, f)
        t = time.time() + getattr(self, "_n", 0) + 2
        self._n = getattr(self, "_n", 0) + 2
        os.utime(self.path, (t, t))

    def test_only_changed_keys_are_applied(self):
        self.write(dict(self.disk, font=18))
        self.ov.poll_profile()
        self.assertEqual(self.ov.applied, [["font"]])
        self.assertEqual(self.ov.cfg["font"], 18)
        self.assertEqual(self.ov.cfg["rel_x"], 555)         # свои положения не затираются
        self.ov.poll_profile()
        self.assertEqual(len(self.ov.applied), 1)           # файл не менялся — ничего не делаем

    def test_removed_key_and_skip_list(self):
        d = dict(self.disk, locked=False)
        del d["alpha"]
        self.write(d)
        self.ov.poll_profile()
        self.assertEqual(self.ov.applied, [["alpha"]])      # locked оверлей ведёт сам
        self.assertNotIn("alpha", self.ov.cfg)

    def test_broken_file_is_retried(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"font": ')
        self.ov.poll_profile(force=True)
        self.assertEqual(self.ov.applied, [])
        self.write(dict(self.disk, font=20))
        self.ov.poll_profile()
        self.assertEqual(self.ov.applied, [["font"]])


class ZRetainedCanvasTests(unittest.TestCase):
    """Холст, который переиспользует элементы между кадрами, должен выглядеть точно так же, как обычный."""

    def test_same_as_plain_canvas(self):
        import random
        import tkinter as tk
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("нет дисплея")
        try:
            a, b = O.BgCanvas(root, width=300, height=200), tk.Canvas(root, width=300, height=200)
            rnd = random.Random(7)
            cols = ["#ff0000", "#00ff00", "#222222", "#eeeeee"]

            def item():
                k, x, y = rnd.choice(["rectangle", "text", "line", "polygon", "oval"]), rnd.randint(0, 250), rnd.randint(0, 150)
                if k == "text":
                    return k, (x, y), {"text": rnd.choice(["a", "bb", "12.3"]), "fill": rnd.choice(cols), "anchor": rnd.choice(["w", "e"])}
                if k == "polygon":
                    return k, (x, y, x + 10, y, x + 5, y + 9), {"fill": rnd.choice(cols)}
                return k, (x, y, x + 20, y + 10), {"fill": rnd.choice(cols)}

            def state(cv):
                out = []
                for i in cv.find_all():
                    o = {}
                    for n in ("fill", "text", "anchor"):
                        try:
                            o[n] = cv.itemcget(i, n)
                        except tk.TclError:
                            pass
                    out.append((cv.type(i), tuple(round(float(c), 3) for c in cv.coords(i)), tuple(sorted(o.items()))))
                return out
            spec = [item() for _ in range(40)]
            for n in range(150):
                m = rnd.random()
                if m < 0.5:
                    spec = [item() if rnd.random() < 0.05 else it for it in spec]
                elif m < 0.7:
                    spec = spec[:rnd.randint(5, 40)] + [item() for _ in range(rnd.randint(0, 8))]
                elif m < 0.85:
                    spec.insert(rnd.randint(0, len(spec)), item())
                elif m < 0.9:
                    a.move("all", 1, 1)
                    b.move("all", 1, 1)
                for cv in (a, b):
                    cv.delete("all")
                    for k, co, kw in spec:
                        getattr(cv, "create_" + k)(*co, **kw)
                root.update()
                self.assertEqual(state(a), state(b), f"кадр {n}")
        finally:
            root.destroy()


class LeaderLapsAndVE(unittest.TestCase):
    def _cars(self):
        mk = lambda k, laps, lg: {"key": k, "laps": laps, "laps_leader": 0, "gap_leader": lg, "best": 100.0}
        return [mk("a", 12, 0.0), mk("b", 12, 3.2)]

    def test_leader_shows_laps(self):
        g = O.group_gaps(self._cars(), False)
        self.assertEqual(g["a"][2], "12 кр.")
        self.assertEqual(g["b"][2], "+3.20")
        self.assertEqual(O.group_gaps(self._cars(), True)["a"][2], "ЛИДЕР")

    def test_leader_word_in_timed_sessions(self):
        cars = self._cars()
        cars[1]["laps"] = 9
        g = O.group_gaps(cars, True)                           # практика / квалификация
        self.assertEqual(g["a"][2], "ЛИДЕР")
        self.assertEqual(g["b"][2], "-")                       # у остальных — отставание от лидера
        self.assertEqual(O.group_gaps(cars, False)["a"][2], "12 кр.")

    def test_fine_timer_and_60fps(self):
        self.assertFalse(O.fine_timer() if os.name != "nt" else False)
        deadline, delay = O.next_frame_delay(None, 1.0, 1.003)
        self.assertEqual(delay, 14)
        later, delay = O.next_frame_delay(deadline, 1.018, 1.021)
        self.assertAlmostEqual(later, 1 + 2 / 60)
        self.assertEqual(delay, 12)
        _, delay = O.next_frame_delay(deadline, 1.018, 1.1)
        self.assertEqual(delay, 1)

    def test_ve_reserve(self):
        fc = O.FuelCalc()
        fc.ve_laps.extend([0.05] * 5)
        me = {"player": True, "fuel": 50.0, "fuel_cap": 90.0, "ve": 0.5, "laps": 3, "lap_dist": 0.0,
              "last": 100.0, "best": 100.0}
        fr = {"cars": [me], "max_laps": 13, "end_et": 0, "elapsed": 0, "track_len": 5000, "game": "lmu"}
        a = fc.compute(fr, 0.0, 5, 0.0)["ve"]
        b = fc.compute(fr, 0.0, 5, 2.0)["ve"]
        self.assertAlmostEqual(a["need"], 50.0, places=3)
        self.assertAlmostEqual(b["need"] - a["need"], 10.0, places=3)
        self.assertAlmostEqual(b["add"], 10.0, places=3)
        fr["game"] = "rf2"
        self.assertIsNone(fc.compute(fr, 0.0, 5, 0.0)["ve"])


class PitLogGrid(unittest.TestCase):
    def test_grid_exit_not_a_stop(self):
        pl = O.PitLog()
        car = lambda pit, laps=0: {"key": "a", "in_pits": pit, "laps": laps}
        fr = lambda pit, ph, laps=0: {"session_start": 1, "kind": "RACE", "game_phase": ph, "cars": [car(pit, laps)]}
        pl.update(fr(True, 3), 0.0)
        pl.update(fr(False, 4), 20.0)            # выехал на решётку до старта
        pl.update(fr(False, 5), 60.0)            # старт
        self.assertIsNone(pl.info("a", 61.0))
        pl.update(fr(True, 5, 9), 100.0)         # настоящий стоп
        pl.update(fr(False, 5, 9), 125.0)
        self.assertEqual(pl.info("a", 130.0)[0], 10)
        self.assertAlmostEqual(pl.info("a", 130.0)[1], 25.0)


class WetValue(unittest.TestCase):
    def test_full_wet_is_not_dry(self):
        import yassno_readers as R
        buf = bytearray(4096)
        rel = {"wet_min": 100, "wet_max": 108, "rain_intensity": 116}
        for mn, mx, want in ((0.0, 1.0, 1.0), (1.0, 1.0, 1.0), (0.2, 0.6, 0.6), (0.0, 0.0, 0.0)):
            struct.pack_into("<d", buf, 100, mn)
            struct.pack_into("<d", buf, 108, mx)
            self.assertAlmostEqual(R._wet_value(bytes(buf), 0, rel, "t"), want)


class DaytonaPack(unittest.TestCase):
    def test_daytona_ferrari_296(self):
        import yassno_setups as S
        self.assertEqual(S.track_folder("Daytona International Speedway"), "Daytonarc")
        self.assertEqual(S.car_key("Ferrari 296 GT3"), "296")
        self.assertEqual(S.file_track("HYMO2_1.4_296_DAY_EQ.svm"), "Daytonarc")
        self.assertEqual(S.car_key("HYMO2_1.4_296_DAY_EQ.svm"), "296")
        for n in ("P1Doks_FerrariGT3_Daytona_E_1.4.svm", "P1Doks_FerrariGT3_Daytona_Wet_E_1.4.svm"):
            self.assertEqual((S.file_track(n), S.car_key(n)), ("Daytonarc", "296"))
        self.assertEqual(S.car_key("Ferrari 499P"), "499p")
        for n in ("HYMO2_1.4.0_AMR_DAY_WR.svm", "P1Doks_AstonGT3_Daytona_1.4.1_Safe_R.svm"):
            self.assertEqual((S.file_track(n), S.car_key(n)), ("Daytonarc", "vantage"))
        self.assertEqual(S.car_key("Aston Martin Vantage GT3"), "vantage")
        for n in ("HYMO2_1.4_720S_DAY_WR.svm", "P1Doks_MclarenGT3_Daytona_Safe_R_1.4.1.svm"):
            self.assertEqual((S.file_track(n), S.car_key(n)), ("Daytonarc", "720s"))
        for n in ("HYMO2_1.4_RCF_DAY_WR.svm", "P1Doks_RCF_Daytona_SafeR.svm"):
            self.assertEqual((S.file_track(n), S.car_key(n)), ("Daytonarc", "rcf"))


class SetupHubPack(unittest.TestCase):
    def test_index_matches_files(self):
        import yassno_setups as S
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "setups")
        self.assertEqual(len(S.PACK_INDEX), 144)
        for ref, key in S.PACK_INDEX.items():
            p = os.path.join(base, *ref.split("/"))
            self.assertTrue(os.path.isfile(p), ref)
            self.assertEqual(S.file_car(p), key, ref)
            self.assertTrue(S.track_folder(ref.split("/")[0]), ref)

    def test_candidates_by_track_and_car(self):
        import tempfile
        import yassno_setups as S
        def boom(url):
            raise OSError("offline")
        with tempfile.TemporaryDirectory() as d:
            r = S.candidates(d, "Autodromo Nazionale Monza", "Oreca 07 Gibson #26", [], tree_fn=boom)
            names = [i["name"] for i in r["items"] if i["source"] == "pack"]
            self.assertEqual(r["folder"], "Monza")
            self.assertTrue(names and all(S.PACK_INDEX["Monza/" + n] == "oreca" for n in names))
            r = S.candidates(d, "Fuji Speedway Classic", "Porsche 911 GT3 R", [], tree_fn=boom)
            self.assertEqual(r["folder"], "Fuji_Cl")

    def test_install_from_pack(self):
        import tempfile
        import yassno_setups as S
        ref = "Monza/" + sorted(n.split("/")[1] for n in S.PACK_INDEX if n.startswith("Monza/"))[0]
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "setups", *ref.split("/"))
        got = []
        def fake(url):
            got.append(url)
            with open(base, "rb") as f:
                return f.read()
        with tempfile.TemporaryDirectory() as d:
            it = {"source": "pack", "name": ref.split("/")[1], "ref": ref}
            r = S.install_selected(d, "Monza", [it], get_fn=fake)
            self.assertEqual(len(r["saved"]), 1)
            self.assertTrue(os.path.isfile(os.path.join(d, "Monza", it["name"])))
            self.assertIn("/setups/Monza/", got[0])
            r2 = S.install_selected(d, "Monza", [it], get_fn=fake)
            self.assertEqual((r2["saved"], len(r2["skipped"])), ([], 1))


class CommunitySetups(unittest.TestCase):
    def test_ultimate_filter_and_metadata(self):
        import yassno_setup_sources as C
        sid = "12345678-2222-3333-4444-123456789abc"
        def get(url):
            if url.endswith("cars"):
                return [{"id": "m4", "manufacturer": "BMW", "model": "M4 GT3", "race_class": "LMGT3"},
                        {"id": "hyper", "manufacturer": "BMW", "model": "M Hybrid V8", "race_class": "HYPERCAR"}]
            if url.endswith("tracks"):
                return [{"id": "fuji", "track_name": "Fuji Speedway"}]
            self.assertIn("m4", url)
            self.assertIn("fuji", url)
            return {"items": [{"id": sid, "visibility": "public", "name": "Qualified", "files": [{"file_name": "BMW.svm"}],
                              "game_version": {"version_string": "v1.5.0.2"}, "user": {"display_name": "Driver"},
                              "metadata": {"lmu_setup_directory": "Fuji"}, "rating": 1000, "downloads": 20},
                              {"id": sid, "visibility": "private", "files": [{"file_name": "Hidden.svm"}]}], "pagination": {"total": 2}}
        rows = C.ultimate_candidates("Fuji", "BMW M4 LMGT3", get)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["name"], rows[0]["author"], rows[0]["version"]), ("BMW.svm", "Driver", "v1.5.0.2"))
        self.assertTrue(rows[0]["ref"].endswith(sid))

    def test_tsr_filter_and_parc_login(self):
        import yassno_setup_sources as C
        row = '<div class="sl-row"><div class="sl-track">Fuji Speedway</div><a class="sl-title" href="/setup-compare?lib=7">Race</a><span class="sl-car">BMW M4 LMGT3</span><span>by Driver</span><span>4 Nov 2026</span><a href="/setup-download.axd?id=7">Download</a></div>'
        rows = C.tsr_candidates("Fuji", "BMW M4 GT3", lambda _: '<div class="sl-list">' + row)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["ref"].endswith("id=7"))
        sid = "12345678-2222-3333-4444-123456789abc"
        def get(url):
            if "cars.getAll" in url:
                data = [{"id": 1, "name": "Ford Mustang LMGT3"}]
            elif "tracks.getAll" in url:
                data = [{"id": 2, "name": "Fuji Speedway"}]
            else:
                data = {"items": [{"uuid": sid, "name": "Qualifying", "user": {"name": "Driver"}}]}
            return {"result": {"data": {"json": data}}}
        rows = C.parc_candidates("Fuji", "Ford Mustang", get)
        self.assertTrue(rows[0]["external"])
        self.assertEqual(rows[0]["url"], C.PARC + "/setups/" + sid)

    def test_install_checks_vehicle_and_keeps_existing(self):
        import tempfile
        import yassno_setups as S
        it = {"source": "ultimate", "name": "BMW.svm", "ref": "https://example.invalid/fixture", "car_key": "m4"}
        wrong = b'VehicleClassSetting="Ferrari_296_LMGT3 GT3"\nUpgradeSetting=(1,0,0,0)\n'
        correct = b'VehicleClassSetting="BMW_M4_LMGT3 GT3"\nUpgradeSetting=(1,0,0,0)\n'
        with tempfile.TemporaryDirectory() as dest:
            self.assertEqual(S.install_selected(dest, "Fuji", [it], lambda _: wrong)["failed"], ["BMW.svm"])
            self.assertEqual(S.install_selected(dest, "Fuji", [it], lambda _: correct)["saved"], ["BMW.svm"])
            self.assertEqual(S.install_selected(dest, "Fuji", [it], lambda _: wrong)["skipped"], ["BMW.svm"])


class IracingSetups(unittest.TestCase):
    def test_car_and_track_folders(self):
        import yassno_ir_setups as I
        self.assertEqual(I.car_path("Ferrari 296 GT3"), "ferrari296gt3")
        self.assertEqual(I.car_path("Mercedes-AMG GT3 2020"), "mercedesamgevogt3")
        self.assertEqual(I.car_path("Mercedes-AMG GT3"), "mercedesamggt3")
        self.assertEqual(I.car_path("NASCAR Cup Series Next Gen Chevrolet Camaro ZL1"), "stockcars chevycamarozl12022")
        self.assertEqual(I.track_path("Michelin Raceway Road Atlanta"), "roadatlanta")
        self.assertEqual(I.track_path("Daytona International Speedway - Road Course"), "daytona 2011 road")
        self.assertFalse(I.archive_track_matches("DaytonaSS", "daytona 2011 road"))
        self.assertFalse(I.safe_car_folder("../external"))

    def test_parc_filters_exact_car(self):
        import yassno_ir_setups as I
        sid = "12345678-2222-3333-4444-123456789abc"
        def fixture(url):
            if "cars.getAll" in url:
                rows = [{"id": 1, "name": "Ferrari 296 GT3"}, {"id": 2, "name": "Ferrari 296 Challenge"}]
            elif "tracks.getAll" in url:
                rows = [{"id": 5, "name": "Red Bull Ring"}]
            else:
                self.assertIn("%22carId%22%3A1", url)
                rows = {"items": [{"uuid": sid, "name": "Race", "user": {"name": "Driver"}, "lapTimeMs": 89594},
                                  {"uuid": sid, "name": "Private", "isPrivate": True}]}
            return {"result": {"data": {"json": rows}}}
        setups = I.parc_candidates("Ferrari 296 GT3", "Red Bull Ring", fixture)
        self.assertEqual(len(setups), 1)
        self.assertTrue(setups[0]["external"])
        self.assertEqual(setups[0]["lap"], "1:29.594")

    def test_archive_and_binary_install(self):
        import tempfile
        import yassno_ir_setups as I
        folder = "stockcars chevycamarozl12022"
        path = "Cup/Atlanta/222-DavidHoskins-Atlanta-DavRace.sto"
        rows = I.archive_candidates("dav", folder, "atlanta", lambda _: {"tree": [{"path": path, "type": "blob"},
                                                                                 {"path": "Trucks/Atlanta/wrong.sto", "type": "blob"}]})
        self.assertEqual(len(rows), 1)
        body = struct.pack("<4I", 3, 80, 40, 40) + bytes(80)
        self.assertTrue(I.valid_sto(body))
        with tempfile.TemporaryDirectory() as root:
            result = I.install_selected(root, folder, rows, lambda _: body)
            self.assertEqual(result["saved"], [rows[0]["name"]])
            self.assertTrue(os.path.isfile(os.path.join(root, folder, rows[0]["name"])))
            self.assertEqual(I.install_selected(root, folder, rows, lambda _: b"bad")["skipped"], [rows[0]["name"]])
            self.assertEqual(I.install_selected(root, folder, [dict(rows[0], name="bad.sto")], lambda _: b"<html>")["failed"], ["bad.sto"])


from test_ets2_stats import *  # noqa: E402,F401,F403  (статистика ETS 2 из dll-плагина)
from test_vcr import *  # noqa: E402,F401,F403  (повторы rFactor 2: разбор и пересборка .vcr)
from test_ets2 import *  # noqa: E402,F401,F403  (проверки ETS2: структура телеметрии, карта, конвой, масштаб)


if __name__ == "__main__":
    unittest.main(verbosity=2)

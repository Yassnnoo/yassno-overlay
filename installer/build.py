"""Build Windows x64 setup from the local release manifest and pinned offline resources."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

src = Path(__file__).resolve().parent
repo = src.parent
sys.path.insert(0,str(repo))
import yassno_launcher as app
import yassno_radio_packs as voices
import yassno_lts as lts

out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True,exist_ok=True)
rt = Path(sys.base_prefix)
v = json.loads((repo/'version.json').read_bytes())
assert sys.version_info[:2]==(3,15) and sys.maxsize>2**32
assert v["version"]==app.APP_VERSION
app.HERE = str(out)
icon = app.make_icon()
compiler = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
def compile_exe(name,*extra):
    subprocess.run([compiler,"/nologo","/optimize+","/platform:x64","/target:winexe","/codepage:65001",
                    "/r:System.Web.Extensions.dll","/r:System.IO.Compression.dll","/r:System.IO.Compression.FileSystem.dll",
                    "/win32icon:"+icon,"/out:"+str(out/name),*extra,src/"Start.cs"],check=True)

def checked(path,digest):
    if hashlib.file_digest(path.open("rb"),"sha256").hexdigest()!=digest.lower():
        raise ValueError(path)
    return path

compile_exe("Yassno.exe")
payload = out/"payload.zip"
with zipfile.ZipFile(payload,"w",zipfile.ZIP_DEFLATED,compresslevel=5) as z:
    for name in v["files"]:
        path = repo/name
        if app.update_digest(name,path.read_bytes())!=v["sha256"][name]:
            raise ValueError(name)
        z.write(path,name)
    z.write(repo/"version.json","version.json")
    z.write(src/"setup_ui.py","setup_ui.py")
    z.write(out/"Yassno.exe","Yassno.exe")
    for name in ("python.exe","pythonw.exe","python3.dll","python315.dll","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt"):
        z.write(rt/name,"runtime/"+name)
    for folder in ("DLLs","Lib"):
        for p in (rt/folder).rglob("*"):
            rel=p.relative_to(rt)
            if not p.is_file() or "__pycache__" in rel.parts or p.suffix in (".pyc",".pdb",".pth"):
                continue
            if rel.parts[1] in ("test","idlelib","ensurepip","turtledemo","venv"):
                continue
            if "site-packages" in rel.parts and rel.parts[2] not in ("PIL","pillow-13.0.0.dist-info"):
                continue
            if p.name in ("direct_url.json","INSTALLER","REQUESTED","RECORD"):
                continue
            z.write(p,"runtime/"+rel.as_posix())
    z.writestr("runtime/python315._pth","..\n.\nDLLs\nLib\nLib/site-packages\n")
    for filename,digest in (
        ("pystray-0.19.5-py2.py3-none-any.whl","a0c2229d02cf87207297c22d86ffc57c86c227517b038c0d3c59df79295ac617"),
        ("six-1.17.0-py2.py3-none-any.whl","4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274")):
        with zipfile.ZipFile(checked(out/filename,digest)) as wheel:
            for n in wheel.namelist():
                if not n.endswith("/"):
                    z.writestr("runtime/Lib/site-packages/"+n,wheel.read(n))
    z.write(checked(out/"node.exe",lts.NODE_SHA256),"node/node.exe")
    z.write(out/"NODE-LICENSE.txt","node/LICENSE.txt")
    plugin=out/app.RF2_DLL
    if not plugin.exists():
        plugin=Path(app.find_rf2_dir())/"Bin64/Plugins"/app.RF2_DLL
    z.write(checked(plugin,app.RF2_PLUGIN_SHA256),"extras/"+app.RF2_DLL)
    for name,_,sha in voices.CATALOG.values():
        z.write(checked(voices.voices_dir().parent/"voice-cache"/name,sha),"extras/"+name)
    z.writestr("content.json",json.dumps([n for n in z.namelist() if not n.startswith("extras/") and n!="setup_ui.py"]))
name="Yassno-Overlay-"+v["version"]+"-Setup-x64.exe"
compile_exe(name,"/define:SETUP","/resource:"+str(payload)+",payload")
print(out/name,(out/name).stat().st_size)

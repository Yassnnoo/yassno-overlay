"""Runs from a private extracted build, never from the user's live settings folder."""
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import winreg

import yassno_launcher as app
import yassno_lts as lts
import yassno_radio_packs as voices

SOURCE = Path(__file__).parent
TARGET = Path(os.environ["LOCALAPPDATA"])/"Programs"/"Yassno Overlay"
FILES = json.loads((SOURCE/"content.json").read_bytes())
EXTRA = SOURCE/"extras"
MARK = ".yassno-installed"
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\YassnoOverlay"


def verify(path,sha):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=sha:
            raise ValueError(f"Файл повреждён · {path.name}")


def install_core(dest,node):
    manifest = dest/MARK
    if dest.exists() and not manifest.is_file() and any(dest.iterdir()):
        raise RuntimeError("В папке уже есть другая установка. Выбери пустую папку.")
    dest.mkdir(parents=True,exist_ok=True)
    names = [name for name in FILES if node or not name.startswith("node/")]
    if node:
        verify(SOURCE/"node/node.exe",lts.NODE_SHA256)
    if manifest.exists():
        previous = json.loads(manifest.read_bytes())
        if tuple(map(int,previous["version"].split(".")))>tuple(map(int,app.APP_VERSION.split("."))):
            raise RuntimeError("Уже установлена более новая версия.")
        names.extend(n for n in FILES if n.startswith("node/") and n not in names and (dest/n).exists())
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".yassno-") as work:
        staging = Path(work)
        staged = staging/"new"
        staged.mkdir()
        for name in names:
            path = staged/name
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(SOURCE/name,path)
        (staged/MARK).write_text(json.dumps(dict(version=app.APP_VERSION,files=names)),"utf8")
        moved = []
        try:
            for name in [*names,MARK]:
                to = dest/name
                if not to.resolve().is_relative_to(dest.resolve()):
                    raise RuntimeError("Папка содержит внешнюю ссылку.")
                to.parent.mkdir(exist_ok=True,parents=True)
                old = None
                if to.exists():
                    old = staging/"old"/name
                    old.parent.mkdir(exist_ok=True,parents=True)
                    to.replace(old)
                moved.append((to,old))
                (staged/name).replace(to)
            subprocess.run([dest/"runtime/python.exe","-B","-c",
                            "import tkinter,PIL.ImageTk,pystray,yassno_launcher,yassno_overlay; tkinter.Tcl()"],
                           cwd=dest,check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        except Exception:
            for to,old in reversed(moved):
                if old:
                    old.replace(to)
                else:
                    to.unlink(missing_ok=True)
            raise


def install_audio():
    for key,(name,size,sha) in voices.CATALOG.items():
        src = EXTRA/name
        verify(src,sha)
        if voices.needs_voice(key):
            voices.import_pack(src,expected_id=key,update=True)


def plugin(game):
    if not (game/"Bin64/rFactor2.exe").is_file():
        raise ValueError("Укажи папку rFactor 2 с Bin64.")
    if app.rf2_plugin_state(game)[1]:
        return
    dll = EXTRA/app.RF2_DLL
    verify(dll,app.RF2_PLUGIN_SHA256)
    app.rf2_setup(game,str(dll))
    if not app.rf2_plugin_state(game)[1]:
        raise RuntimeError("Плагин не включён.")


def shortcuts(dest,desktop):
    script = r"""
$ErrorActionPreference='Stop'
$ws=New-Object -ComObject WScript.Shell
foreach($folder in @('Programs','Desktop')){
 if($folder -eq 'Desktop' -and $env:YO_DESKTOP -ne '1'){continue}
 $path=Join-Path ([Environment]::GetFolderPath($folder)) 'Yassno Overlay.lnk'
 if((Test-Path -LiteralPath $path) -and $ws.CreateShortcut($path).TargetPath -ne $env:YO_EXE){
    $path=Join-Path ([Environment]::GetFolderPath($folder)) 'Yassno Overlay (EXE).lnk'
 }
 $s=$ws.CreateShortcut($path)
 $s.TargetPath=$env:YO_EXE
 $s.WorkingDirectory=$env:YO_DIR
 $s.IconLocation=$env:YO_EXE+',0'
 $s.Save()
}
"""
    subprocess.run([str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"),
                    "-NoProfile","-NonInteractive","-Command",script],timeout=30,check=True,
                   env=dict(os.environ,YO_DIR=str(dest),YO_EXE=str(dest/"Yassno.exe"),YO_DESKTOP=str(int(desktop))),
                   creationflags=subprocess.CREATE_NO_WINDOW)


def register(dest):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,UNINSTALL) as key:
        for name,value in dict(DisplayName="Yassno Overlay",DisplayVersion=app.APP_VERSION,
                               InstallLocation=str(dest),Publisher="Yassno",DisplayIcon=str(dest/"Yassno.exe"),
                               UninstallString=f'"{dest / "Yassno.exe"}" --uninstall').items():
            winreg.SetValueEx(key,name,0,winreg.REG_SZ,value)


def self_test():
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as work:
        base=Path(work)
        dest=base/"Проверка EXE"
        install_core(dest,True)
        assert lts.node_ready(dest/"node/node.exe")
        with patch.object(voices,"voices_dir",return_value=base/"voices"):
            install_audio()
            for key in voices.CATALOG:
                assert not voices.inspect_pack(voices.read_pack(base/"voices"/key),True)[1]
        game=base/"rFactor 2"
        (game/"Bin64/Plugins").mkdir(parents=True)
        (game/"Bin64/rFactor2.exe").touch()
        with patch.object(app,"rf2_require_closed"),patch.object(app.persistent,"mirror"):
            plugin(game)
            plugin(game)
        (dest/"launcher.json").write_text("keep")
        install_core(dest,False)
        assert (dest/"launcher.json").read_text()=="keep"
        root=tk.Tk()
        root.withdraw()
        window(root)
        root.update_idletasks()
        root.destroy()


def window(root):
    root.title("Установка Yassno Overlay")
    root.resizable(False,False)
    bg,fg,dim,accent="#12191e","#f4f6fb","#adc1ce","#d6ef71"
    root.configure(bg=bg,padx=28,pady=22)
    root.option_add("*Font","{Segoe UI} 10")
    def label(text,color=fg,size=10,bold=False):
        w=tk.Label(root,text=text,bg=bg,fg=color,font=("Segoe UI",size,"bold" if bold else "normal"),
                   anchor="w",justify="left",wraplength=510)
        w.pack(fill="x",pady=3)
        return w
    label("YASSNO    /    OVERLAY      "+app.APP_VERSION,accent,10,True)
    label("Подготовим всё к старту",fg,20,True)
    label("В комплекте Python, графика, поддержка трея и три голоса инженеров. Системный Python не меняется.",dim)
    game=app.find_rf2_dir()
    ready=bool(game and app.rf2_plugin_state(game)[1])
    has_node=any(lts.node_ready(p) for p in (shutil.which("node.exe"),TARGET/"node/node.exe",
                  Path(os.environ.get("ProgramFiles","C:/Program Files"))/"nodejs/node.exe"))
    controls=[]
    def option(text,checked,disabled=False):
        value=tk.BooleanVar(root,checked)
        w=tk.Checkbutton(root,text=text,variable=value,anchor="w",bg=bg,fg=fg,activebackground=bg,
                         activeforeground=accent,selectcolor="#26353d",disabledforeground=dim,padx=5,pady=5)
        w.pack(fill="x")
        if disabled:
            w.configure(state="disabled")
        controls.append(w)
        return value
    label("Дополнительно",accent,11,True)
    node=option("Node.js для аналитики LTS"+("   ·   уже есть" if has_node else ""),not has_node,has_node)
    rf=option("Плагин rFactor 2"+("   ·   уже включён" if ready else "   ·   выбрать папку" if not game else ""),bool(game),ready)
    desktop=option("Ярлык на рабочем столе",True)
    label("Папка установки",accent,10,True)
    label(str(TARGET),dim,9)
    bar=ttk.Progressbar(root,length=510,maximum=5)
    bar.pack(fill="x",pady=(14,4))
    info=label("Работает без скачивания дополнительных файлов.",dim,9)
    actions=tk.Frame(root,bg=bg)
    actions.pack(fill="x",pady=(12,0))
    button=tk.Button(actions,text="Установить",bg=accent,fg=bg,relief="flat",padx=24,pady=8)
    button.pack(side="right")
    cancel=tk.Button(actions,text="Закрыть",command=root.destroy,relief="flat",bg="#243039",fg=fg,padx=18,pady=8)
    cancel.pack(side="left")
    events=queue.Queue()

    def work(with_node,rf_path,shortcut):
        warnings=[]
        events.put((0,"Устанавливаю лаунчер и проверяю запуск…"))
        try:
            install_core(TARGET,with_node)
        except Exception as e:
            events.put((-1,str(e)))
            return
        steps=[("Голоса",install_audio),("rFactor 2",lambda: plugin(Path(rf_path)) if rf_path else None),
               ("Ярлыки",lambda: shortcuts(TARGET,shortcut)),("Регистрация",lambda:register(TARGET))]
        for i,(name,fn) in enumerate(steps,1):
            events.put((i,name+"…"))
            try:
                fn()
            except Exception as e:
                warnings.append(name+" · "+str(e))
        events.put((5,"\n".join(warnings)))

    def launch():
        subprocess.Popen([TARGET/"Yassno.exe"],cwd=TARGET)
        root.destroy()

    def poll():
        while not events.empty():
            i,msg=events.get()
            bar["value"]=max(0,i)
            if i in (-1,5):
                root.protocol("WM_DELETE_WINDOW",root.destroy)
                cancel.configure(state="normal")
                button.configure(state="normal")
                if i==-1:
                    if not has_node:
                        controls[0].configure(state="normal")
                    if not ready:
                        controls[1].configure(state="normal")
                    controls[2].configure(state="normal")
                    messagebox.showerror("Закрой лаунчер и оверлей и повтори установку",msg,parent=root)
                    info.configure(text="Не удалось завершить установку.")
                    return
                if msg:
                    messagebox.showwarning("Лаунчер установлен. Проверь компоненты",msg,parent=root)
                info.configure(text="Установлено с предупреждениями" if msg else "Готово. Можно запускать лаунчер.",fg=accent)
                button.configure(text="Запустить",command=launch)
                return
            info.configure(text=msg)
        root.after(100,poll)

    def start():
        path=game if rf.get() and not ready else ""
        if rf.get() and not ready and not game:
            path=filedialog.askdirectory(parent=root,title="Папка rFactor 2 с Bin64")
            if not path:
                return
        if path and not (Path(path)/"Bin64/rFactor2.exe").is_file():
            messagebox.showwarning("rFactor 2","В этой папке нет Bin64/rFactor2.exe.",parent=root)
            return
        for w in controls+[button,cancel]:
            w.configure(state="disabled")
        root.protocol("WM_DELETE_WINDOW",lambda:None)
        threading.Thread(target=work,args=(node.get() and not has_node,path,desktop.get()),daemon=True).start()
        poll()

    button.configure(command=start)


if __name__=="__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        root=tk.Tk()
        window(root)
        root.mainloop()

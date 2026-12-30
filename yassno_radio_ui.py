"""Independent Team Radio controls and crew preview."""
from pathlib import Path
import threading
import queue
from tkinter import ttk, font as tkfont

import yassno_radio as radio
import yassno_radio_packs as packs


CREW = (
    ("pizdabol", "Пиздабол", "Хрипит в рацию, крепко ругается и подкалывает тебя до самого финиша."),
    ("pro", "Профессионал", "Спокойно сообщает темп, интервалы и план остановок. Каждое слово по делу."),
    ("katya", "Катя", "Замечает мелочи в телеметрии и с улыбкой напоминает о твоих ошибках."),
    ("maestro", "Маэстро", "Горячий итальянец. Каждый обгон празднует как победу в Монце."),
    ("batya", "Батя", "Механик старой школы. По звуку узнает поломку и научит беречь машину."),
    ("valera", "Валера", "Сосед по гаражу. На прямой травит байки, перед поворотом даёт дельный совет."),
    ("computer", "Бортовой компьютер", "Ровный электронный голос. Чёткие цифры и короткие предупреждения."),
)


def crew_index(key):
    return next((i for i, crew in enumerate(CREW) if crew[0] == key), 0)


def crew_name(key):
    return CREW[crew_index(key)][1]


def portrait(panel, index, size, circle=False):
    from PIL import Image, ImageTk
    if not hasattr(panel, "_crew_sheet"):
        panel._crew_sheet = Image.open(Path(__file__).with_name("yassno_engineers.png"))
        panel._crew_cache = {}
    cache = panel._crew_cache
    if (index, size, circle) not in cache:
        sheet = panel._crew_sheet
        w, h = sheet.width / 4, sheet.height / 2
        x, y = index % 4 * w, index // 4 * h
        face = sheet.crop((round(x)+2, round(y)+2, round(x+w)-2, round(y+h)-2))
        if len(cache) > 24:
            cache.clear()
        if circle:
            from PIL import ImageDraw
            mask = Image.new("L", face.size)
            ImageDraw.Draw(mask).ellipse((0,0,face.width-1,face.height-1), fill=255)
            face.putalpha(mask)
        cache[index, size, circle] = ImageTk.PhotoImage(face.resize((size,size), Image.Resampling.LANCZOS), master=panel.canvas)
    return cache[index, size, circle]


def preview_crew(panel, fg, dim, accent):
    c, w, h = panel.canvas, panel.PW, panel.PH
    idx = getattr(panel, "_crew_index", 0)
    _, title, bio = CREW[idx]
    thumb = max(18, min(68, (w-44)//7-6, h//5))
    size = max(54, min(250, int(w*.34), h-thumb-38))
    left = max(8,(w-min(w-24,650))//2)
    cy = (h-thumb-22)//2
    x = left+size+18
    space = max(80,w-x-left)
    c._crew_images = []
    def photo(i, side, cx, y, tag):
        try:
            img = portrait(panel,i,side)
            c._crew_images.append(img)
            c.create_image(cx,y,image=img,tags=tag)
        except (OSError, ImportError):
            c.create_text(cx,y,text=str(i+1),fill=fg,tags=tag)
    photo(idx,size,left+size//2,cy,"crew_hero")
    label = "Выбрана" if idx == 2 else "Выбран"
    status = label if CREW[idx][0] in packs.CATALOG else "В разработке"
    color = accent if CREW[idx][0] in packs.CATALOG else dim
    # Pixel sizes follow the preview bounds, including on high-DPI displays.
    cache_key = (idx, space, cy, status)
    if getattr(c, "_crew_font_key", None) != cache_key:
        heading = tkfont.Font(root=c, family="Bahnschrift", weight="bold", slant="italic")
        body = tkfont.Font(root=c, family="Segoe UI")
        badge = tkfont.Font(root=c, family="Segoe UI Semibold")
        for px in range(min(19, max(12,space//20)), 9, -1):
            body.configure(size=-px)
            badge.configure(size=-max(10,round(px*.67)))
            heading.configure(size=-min(46,round(px*2.35)))
            for word in title.split():
                if heading.measure(word)>space-8:
                    heading.configure(size=-max(12,int(abs(heading.cget("size"))*(space-8)/heading.measure(word))))
            def wrap(text, font):
                lines = [""]
                for word in text.split():
                    line = (lines[-1]+" "+word).strip()
                    if lines[-1] and font.measure(line)>space-6:
                        lines.append(word)
                    else:
                        lines[-1]=line
                return "\n".join(lines)
            name, desc = wrap(title,heading), wrap(bio,body)
            bh = badge.metrics("linespace")
            nh = heading.metrics("linespace")*(1+name.count("\n"))
            dh = body.metrics("linespace")*(1+desc.count("\n"))
            if bh+nh+dh+32 <= 2*cy-8:
                break
        c._crew_fonts = badge, heading, body, name, desc, bh, nh, dh
        c._crew_font_key = cache_key
    badge, heading, body, name, desc, bh, nh, dh = c._crew_fonts
    top = cy-(bh+nh+dh+32)//2
    mid = top+bh//2
    c.create_oval(x,mid-3,x+6,mid+3,fill=color,outline="")
    c.create_text(x+12,mid,text=" ".join(status.upper()),anchor="w",fill=color,font=badge)
    y = top+bh+7
    c.create_text(x,y,text=name,anchor="nw",fill=fg,font=heading)
    y += nh+7
    for start,length in ((0,36),(40,6),(50,4)):
        a=x+start
        c.create_polygon(a,y+4,a+2,y,a+length+2,y,a+length,y+4,fill=accent)
    c.create_text(x,y+18,text=desc,anchor="nw",fill=fg,font=body)
    for i in range(len(CREW)):
        cx=w//2+(i-3)*(thumb+6)
        y=h-thumb//2-10
        tag=f"crew_{i}"
        if i==idx:
            r=thumb//2+2
            c.create_rectangle(cx-r,y-r,cx+r,y+r,outline=accent,width=2)
        photo(i,thumb,cx,y,tag)
        def inspect(event, n=i):
            panel.inspect_engineer(n)
            return "break"
        if not hasattr(c,"_crew_bindings"):
            c.tag_bind(tag,"<Button-1>",inspect)
    c._crew_bindings=True


def build(panel, side, wheel):
    v = panel.v
    box = panel.card("Гоночный инженер", side)

    def row(widget):
        widget.grid(row=panel.nr(box), column=0, columnspan=3, sticky="ew", pady=3)
        return widget

    def choice(label, values, callback):
        n = panel.lab(box, None, label)
        item = ttk.Combobox(box, values=values, state="readonly", width=16)
        item.grid(row=n, column=1, columnspan=2, sticky="ew", pady=3)
        item.bind("<<ComboboxSelected>>", lambda _: callback(item.current()))
        return item

    def toggle(label, key):
        panel.tg(box, None, label, v["radio_" + key])


    panel._crew_index = crew_index(v["radio_pack"].get())
    summaries = {}
    outdated = set()
    busy = set()
    errors = {}
    completed = queue.SimpleQueue()

    def refresh():
        key, name, _ = CREW[panel._crew_index]
        disabled = True
        if key not in packs.CATALOG:
            label, detail = "В разработке", "Озвучка пока недоступна"
        elif key in busy or key in packs.pending:
            label, detail = "Загрузка…", "Устанавливаем пакет фраз"
        elif key not in summaries:
            label, detail = "Проверка…", ""
        elif key in outdated:
            label = "Обновить пакет фраз · " + packs.PACK_VERSION
            detail = errors.get(key) or "Прежняя версия сохранится в резервной копии."
            disabled = False
        elif summaries[key]:
            label, detail = "Пакет установлен", summaries[key]
        else:
            size = packs.CATALOG[key][1] / 1_000_000
            label = f"Скачать пакет фраз · {size:.1f} МБ"
            detail = errors.get(key, f"{name} · пакет не установлен")
            disabled = False
        download.configure(text=label, state="disabled" if disabled else "normal")
        state.configure(text=detail)

    def install(key):
        try:
            packs.install_voice(key)
            count = packs.read_pack(packs.voices_dir()/key).count
            completed.put((key, count, ""))
        except Exception as exc:
            detail = str(exc) if isinstance(exc, ValueError) else "Пакет недоступен. Повторите позже."
            completed.put((key, 0, detail))

    def check_install():
        while not completed.empty():
            key, count, error = completed.get()
            busy.discard(key)
            errors[key] = error
            if count:
                outdated.discard(key)
                summaries[key] = f"Установлено реплик · {count}"
            refresh()
        if busy:
            download.after(150, check_install)

    def start_install():
        key = CREW[panel._crew_index][0]
        if key in busy or (summaries.get(key) is not None and key not in outdated):
            return
        busy.add(key)
        refresh()
        threading.Thread(target=install, args=(key,), daemon=True).start()
        if len(busy) == 1:
            download.after(150, check_install)

    def select(index):
        engineers.current(index)
        if CREW[index][0] in packs.CATALOG:
            v["radio_pack"].set(CREW[index][0])
        panel._crew_index = max(0,index)
        refresh()
        panel.draw_preview()

    panel.inspect_engineer = select
    engineers = choice("Инженер", [name if key in packs.CATALOG else name+" · скоро" for key,name,_ in CREW], select)
    engineers.current(panel._crew_index)
    def choose_strategy():
        app = panel.app
        if not app.lts_available():
            return
        app.show_lts()
        page = app.lts_page
        view = page.race_view
        if view.GAMES.get(view.game.get()) != app.selected:
            view.game.set(next(name for name, key in view.GAMES.items() if key == app.selected))
            view.game_changed()
        page.show_section("strategy")

    row(ttk.Button(box, text="Выбрать стратегию", style="Accent.TButton", command=choose_strategy))
    panel.spin(box, None, "Потеря на пите, с", "st_pit_loss", 0, 3600)
    row(ttk.Label(box, text="0 — из плана или по замеру в гонке. Вручную укажи общую потерю с обслуживанием.",
                  style="Dim.TLabel", wraplength=286))
    download = row(ttk.Button(box, command=start_install))
    state = row(ttk.Label(box, style="Dim.TLabel", wraplength=275))
    refresh()
    toggle("Разрешить мат", "explicit")
    panel.mcombo(box, "Разговорчивость", "radio_mode", width=16)
    results = queue.SimpleQueue()
    devices = [""]
    def scan():
        waiting = packs.pending.copy()
        summary = {}
        older = set()
        for key, name, _ in CREW:
            if key not in packs.CATALOG:
                continue
            try:
                pack = packs.read_pack(packs.voices_dir()/key)
                if packs.needs_voice(key):
                    older.add(key)
                summary[key] = f"{name}  ·  {pack.count} реплик"
            except (OSError, ValueError):
                summary[key] = None
        try:
            names=radio.audio.outputs()
        except Exception:
            names=[]
        results.put((summary,names,older,waiting))
    box = panel.card("Звук и частота", side)
    output = choice("Выход", [], lambda idx: v["radio_device"].set(devices[idx]))
    percent = lambda val: f"{round(val)}%"
    panel.slider(box, None, "Громкость", v["radio_volume"], 0, 100, percent)
    panel.slider(box, None, "Частота", v["radio_frequency"], 0, 100, percent)
    toggle("Рация для чистых записей", "fx")
    panel.slider(box, None, "Сила эффекта", v["radio_strength"], 0, 100, percent)
    box = panel.card("Категории сообщений", side)
    for key, title in radio.CATEGORIES.items():
        toggle(title, "cat_" + key)

    class Binding(wheel):
        def __init__(self, parent, key):
            self.var = v[key]
            super().__init__(parent, panel.game)

        def refresh(self, event=None):
            pair = radio.button(self.var.get())
            if pair:
                from yassno_ets2 import wheel_name
            self.label.configure(text=f"Устройство {wheel_name(pair[0])}  ·  Кнопка {pair[1]+1}" if pair else "Руль · кнопка не назначена")
            self.assign.configure(text="Назначить с руля", state="normal")
            self.clear.configure(state="normal" if pair else "disabled")

        def save(self, pair):
            binding = f"{pair[0]}:{pair[1]}" if pair else ""
            others = [v[k] for k in ("radio_contact","radio_mute","radio_repeat") if v[k] is not self.var]
            self.refresh()
            if binding and any(binding == var.get() for var in others):
                self.label.configure(text="Эта кнопка уже занята в Team Radio")
                return
            self.var.set(binding)
            self.refresh()

    box = panel.card("Кнопки руля · Team Radio", side)
    row(ttk.Label(box, text="Автоплан по истории машины и трассы. Без истории — после трёх чистых кругов.\nНажатие — сводка   ·   Двойное — меню\nВ меню нажимай для выбора, удерживай для ответа.\nНовый план — удерживай 1,2 с. Без ответа едем по старому.", wraplength=355))
    for name, key in (("Связь с инженером","radio_contact"), ("Включить / выключить голос","radio_mute"), ("Повторить сообщение","radio_repeat")):
        row(ttk.Label(box, text=name))
        row(Binding(box, key))


    def poll():
        if results.empty():
            output.after(200,poll)
            return
        summary,names,older,waiting=results.get()
        errors.update(packs.download_errors)
        outdated.clear()
        outdated.update(older)
        summaries.update(summary)
        refresh()
        if waiting:
            def check_pending():
                if waiting == packs.pending:
                    output.after(350, check_pending)
                else:
                    threading.Thread(target=scan, daemon=True).start()
                    output.after(200, poll)
            output.after(350, check_pending)
        devices[:] = [""] + [name for _, name in names]
        output.configure(values=["По умолчанию"]+devices[1:])
        name=v["radio_device"].get()
        output.current(devices.index(name) if name in devices else 0)
    threading.Thread(target=scan, daemon=True).start()
    output.after(200,poll)

"""Strategy tab for the launcher Engineer. Widgets use the active launcher theme."""
from dataclasses import replace
import math
import yassno_intel as intel
import tkinter as tk
from tkinter import ttk

import yassno_strategy as sim


def fmt(x, digits=2):
    if x is None:
        return ""
    return f"{x:.{digits}f}".rstrip("0").rstrip(".").replace(".", ",")


def clock(t):
    return sim.seconds(t).replace(".", ",")


def row(parent):
    return ttk.Frame(parent, style="Card.TFrame")


def label(parent, text="", muted=False, **kw):
    return ttk.Label(parent, text=text, style="CardDim.TLabel" if muted else "Card.TLabel", **kw)


def note(parent, text="", **kw):
    lab = label(parent, text, justify="left", wraplength=800, **kw)
    lab.pack(fill="x", pady=4)
    def resize(e):
        if e.width > 100 and int(lab.cget("wraplength")) != e.width-12:
            lab.configure(wraplength=e.width-12)
    lab.bind("<Configure>", resize)
    return lab


def grid(parent, cols, height):
    area = row(parent)
    area.pack(fill="x", pady=(5, 6))
    keys = [key for key, _, _ in cols]
    tree = ttk.Treeview(area, style="Card.Treeview", columns=keys, show="headings", height=height,
                        selectmode="browse", takefocus=True)
    for key, head, size in cols:
        tree.heading(key, text=head)
        tree.column(key, width=size, minwidth=min(size, 51), stretch=True, anchor="w" if size > 98 else "center")
    tree.grid(row=0, column=0, sticky="nsew")
    area.columnconfigure(0, weight=1)
    for orient in ("vertical", "horizontal"):
        bar = ttk.Scrollbar(area, orient=orient, command=tree.yview if orient == "vertical" else tree.xview)
        r, c, sticky = (0, 1, "ns") if orient == "vertical" else (1, 0, "ew")
        def update(start, end, bar=bar, r=r, c=c, sticky=sticky):
            bar.set(start, end)
            if float(start) > 0 or float(end) < 1:
                if not bar.winfo_manager():
                    bar.grid(row=r, column=c, sticky=sticky)
            elif bar.winfo_manager():
                bar.grid_remove()
        tree.configure(**{("y" if orient == "vertical" else "x") + "scrollcommand": update})
    return tree


class StrategyView(tk.Frame):
    SERVICES = {"fixed": "Пит целиком", "parallel": "Одновременно", "serial": "По очереди"}
    CHANGES = {"optional": "По расчёту", "always": "На каждом пите", "never": "Запрещена"}
    GAMES = {v: k for k, v in sim.GAMES.items()}

    def __init__(self, parent, host, ui):
        super().__init__(parent, bg=ui.UI_BG)
        self.host, self.ui = host, ui
        self.settings = {}
        self.edits = host.race_edits
        self.tyres = []
        self.table = {}
        self.summary = sim.estimate([])
        self.plans = []
        self.future = None
        self.choice = getattr(host, 'race_choice', None)
        self.generation = 0
        self.edited = False
        self.lock = True
        self.disclosures = []
        game = getattr(host.app, "selected", "rf2")
        self.game = tk.StringVar(self, sim.GAMES.get(self.choice[0] if self.choice else game, 'rFactor 2'))
        self.car = tk.StringVar(self)
        self.track = tk.StringVar(self)
        self.titles = {}
        self.inputs = {}
        self.build()
        self.lock = False
        self.bind("<Destroy>", self.stop, add="+")

    def stop(self, e):
        if e.widget == self:
            self.generation += 1
            self.remember()
            if self.future:
                self.future.cancel()

    def card(self, title):
        box = self.ui.launcher_card_section(self, title)
        box.pack(fill="x", pady=(0, 12))
        return box

    def toggle(self, parent, title, child, open_=False):
        btn = ttk.Button(parent)
        btn.pack(anchor="w", pady=4)
        def flip():
            if child.winfo_manager():
                child.pack_forget()
                btn.configure(text="▸  " + title)
            else:
                child.pack(fill="x", after=btn, pady=(4, 6))
                btn.configure(text="▾  " + title)
        btn.configure(command=flip, text="▸  " + title)
        if open_:
            flip()
        self.disclosures.append(btn)

    def field(self, parent, index, key, title, default="", options=None):
        pane = row(parent)
        pane.grid(row=index//4, column=index%4, sticky="ew", padx=(0, 12), pady=(2, 6))
        parent.columnconfigure(index%4, weight=1, uniform="args")
        self.ui.setting_tip(label(pane,title,True),title).pack(anchor="w")
        self.titles[key] = title
        var = self.settings[key] = tk.StringVar(self, default)
        if options:
            widget = ttk.Combobox(pane, textvariable=var, values=list(options.values()), state="readonly", width=13)
        else:
            widget = ttk.Entry(pane, textvariable=var, width=12)
        self.ui.setting_tip(widget,title).pack(fill="x", pady=(3, 0))
        var.trace_add("write", self.invalidate)
        self.inputs[key] = widget

    def quick_entry(self,parent,title,variable):
        key = "Износ" if "п.п./кр." in title else title
        self.ui.setting_tip(label(parent,title,True),key).pack(side="left",padx=(8,4))
        self.ui.setting_tip(ttk.Entry(parent,width=9,textvariable=variable),key).pack(side="left")

    def switch_mode(self):
        self.detailed = not self.detailed
        self.show_mode()

    def show_mode(self):
        # Both views edit the same variables, including any manual corrections.
        for var, token in self.wear_linked:
            var.trace_remove("write", token)
        self.wear_linked.clear()
        for child in self.quick.winfo_children():
            child.destroy()
        if self.detailed:
            self.quick.pack_forget()
            self.expert.pack(fill="x", before=self.action)
            self.mode_button.configure(text="Вернуться к быстрому расчёту")
            return
        self.expert.pack_forget()
        self.mode_button.configure(text="Расширенные настройки")
        self.quick.pack(fill="x", before=self.action)
        if not self.tyres:
            note(self.quick, "Добавь состав в расширенных настройках.")
            return
        for _, fields, sample in self.tyres:
            name, pace, fade, *wear = fields
            recorded = self.measured_row(sample) if sample and sample.name == name.get() else None
            line = row(self.quick)
            line.pack(fill="x", pady=3)
            label(line, name.get() or "Без названия", font=("Segoe UI Semibold", 10)).pack(side="left", padx=(0, 12))

            if recorded and pace.get() == recorded[1]:
                label(line, clock(sample.pace), True).pack(side="left")
            else:
                self.quick_entry(line, "Круг, мин:с", pace)
            if recorded and recorded[2] and fade.get() == recorded[2]:
                label(line, f"Потеря {fade.get()} с/кр.", True).pack(side="left", padx=12)
            else:
                self.quick_entry(line, "Потеря, с/кр.", fade)
                ttk.Button(line, text="Без потери", command=lambda v=fade: v.set("0")).pack(side="left", padx=5)
            readings = [v.get() for v in wear]
            if recorded and all(recorded[3:]) and readings == recorded[3:]:
                label(line, "Износ до " + fmt(max(sample.wear), 3) + " п.п./кр.", True).pack(side="left", padx=10)
            elif len(set(readings)) == 1 and not (recorded and any(recorded[3:])):
                self.quick_entry(line, "Износ всех, п.п./кр.", wear[0])
                token = wear[0].trace_add("write", lambda *_, vs=wear: self.set_wear(vs))
                self.wear_linked.append((wear[0], token))
            elif all(value.strip() for value in readings):
                label(line, "Износ задан по колёсам", True).pack(side="left", padx=10)
            else:
                for wheel, v in zip(sim.WHEELS, wear):
                    if not v.get().strip():
                        self.quick_entry(line, wheel + ", п.п./кр.", v)
        self.rules_note = note(self.quick, muted=True)
        self.update_rules_note()

    def update_rules_note(self):
        if self.detailed or not self.tyres:
            return
        start = self.settings["start"].get().strip()
        service = self.settings["service"].get()
        refuel = "дозаправка разрешена" if self.refuel.get() else "без дозаправки"
        self.rules_note.configure(text="  ·  ".join((
            "Старт " + (start + " л" if start else "авто"), refuel, service,
            "прогрев " + self.settings["warmup"].get() + " л",
            "резерв " + self.settings["reserve"].get() + " л")))

    def set_wear(self, fields):
        # The first wheel already triggers invalidate. Keep the others in sync.
        self.lock = True
        try:
            for field in fields[1:]:
                field.set(fields[0].get())
        finally:
            self.lock = False

    def build(self):
        main = self.card("Условия гонки")
        bar = row(main)
        bar.pack(fill="x", pady=(0, 6))
        for i, (title, var, changed) in enumerate((
                ("Симулятор", self.game, self.game_changed), ("Машина", self.car, self.car_changed),
                ("Трасса и конфигурация", self.track, self.track_changed))):
            bar.columnconfigure(i, weight=(2, 3, 4)[i])
            self.ui.setting_tip(label(bar,title,True),title).grid(row=0, column=i, sticky="w")
            box = ttk.Combobox(bar, textvariable=var, width=(14, 21, 24)[i], state="readonly" if i == 0 else "normal")
            self.ui.setting_tip(box,title).grid(row=1,column=i,sticky="ew",padx=(0,9),pady=3)
            box.bind("<<ComboboxSelected>>", changed)
            if i:
                box.bind("<Return>", changed)
                box.bind("<FocusOut>", changed)
                var.trace_add("write", self.invalidate)
            if i == 1:
                self.car_box = box
            elif i == 2:
                self.track_box = box
        self.reload = ttk.Button(bar, text="Обновить", command=self.refresh)
        self.reload.grid(row=1, column=3, sticky="ew")
        self.origin = note(main, "Журнал лаунчера и выезды LTS", muted=True)
        self.sources = row(main)
        self.toggle(main, "Выезды в расчёте", self.sources)
        self.log = grid(self.sources, (("source", "Сессия", 545), ("laps", "Чистых кругов", 148)), 4)
        fields = row(main)
        fields.pack(fill="x", pady=(4, 0))
        for i, args in enumerate((("laps", "Круги гонки"), ("burn", "Расход, л/кр."), ("capacity", "Бак, л"),
                                  ("pit", "Потери за пит, с"))):
            self.field(fields, i, *args)
        self.detailed = False
        self.wear_linked = []
        self.quick = row(main)
        self.expert = row(main)
        self.fill_note = note(self.expert, muted=True)
        extra = row(self.expert)
        extra.pack(fill="x", pady=(4, 6))
        for i, args in enumerate((("start", "Старт, л  ·  пусто = авто"), ("warmup", "Прогрев, л", "0"),
                                  ("reserve", "Резерв на отрезок, л", "0"), ("min_rubber", "Остаток шин, мин. %", "0"))):
            self.field(extra, i, *args)
        rule = row(self.expert)
        self.toggle(self.expert, "Регламент и обслуживание", rule)
        grid_rules = row(rule)
        grid_rules.pack(fill="x")
        for i, args in enumerate((("minimum", "Минимум питов", "0"), ("maximum", "Максимум питов", "5"),
                                  ("max_stint", "Лимит отрезка, кр."), ("must_use", "Мин. разных составов", "1"),
                                  ("service", "Работа в боксах", self.SERVICES["fixed"], self.SERVICES),
                                  ("rate", "Заправка, л/с"), ("change", "Смена комплекта", self.CHANGES["optional"], self.CHANGES),
                                  ("tyre_time", "Смена комплекта, с"),
                                  ("weight", "Штраф за 10 л, с/кр."), ("tolerance", "Допуск по времени, с"))):
            self.field(grid_rules, i, *args)
        self.refuel = tk.BooleanVar(self, True)
        self.refuel.trace_add("write", self.invalidate)
        ttk.Checkbutton(grid_rules, text="Дозаправка разрешена", variable=self.refuel).grid(
            row=2, column=2, columnspan=2, sticky="w")
        self.service_note = note(rule, muted=True)
        note(rule, "Пропуск лимита отрезка снимает ограничение. Пустой штраф за массу исключает её влияние на темп. "
                   "Резерв остаётся в баке на каждом пите и на финише. Прогрев вычитается только до старта.", muted=True)
        wheels = row(self.expert)
        wheels.pack(fill="x", pady=(8, 4))
        label(wheels, "Шины и темп", font=("Segoe UI Semibold", 12)).pack(anchor="w")
        self.evidence = note(wheels, muted=True)
        self.source_note = note(wheels, muted=True)
        self.compounds = row(wheels)
        self.compounds.pack(fill="x", pady=(3, 2))
        for i, caption in enumerate(("Состав", "Темп, с", "Потеря, с/кр.", *sim.WHEELS, "")):
            label(self.compounds, caption, True).grid(row=0, column=i, sticky="w", padx=3)
            self.compounds.columnconfigure(i, weight=2 if i == 0 else 1)
        controls = row(wheels)
        controls.pack(fill="x", pady=4)
        self.add = ttk.Button(controls, text="+ Состав", command=self.add_compound)
        self.add.pack(side="left")
        self.from_source = ttk.Menubutton(controls, text="Загрузить состав  ▾")
        self.from_source.pack(side="left", padx=(8, 0))
        self.known_compounds = tk.Menu(self.from_source, tearoff=False)
        self.from_source.configure(menu=self.known_compounds)
        ttk.Button(controls, text="Сбросить к замерам", command=self.reload_inputs).pack(side="left", padx=8)
        note(wheels, "Износ в п.п. за круг по колёсам: передние левое и правое, затем задние левое и правое. Потеря — сколько секунд прибавляется за каждый круг на комплекте. "
                     "Укажи 0 только для сценария без замедления. Добавь нужные смеси или убери запрещённые кнопкой ×.", muted=True)
        action = self.action = row(main)
        self.mode_button = ttk.Button(main, text="Расширенные настройки", command=self.switch_mode)
        self.mode_button.pack(anchor="w", pady=4)
        action.pack(fill="x", pady=(7, 0))
        self.run = ttk.Button(action, text="Рассчитать гонку", style="Accent.TButton", command=self.calculate)
        self.run.pack(side="left")
        self.status = label(action, "", wraplength=570)
        self.status.pack(side="left", fill="x", expand=True, padx=12)
        self.result = tk.Frame(self, bg=self.ui.UI_BG)
        self.outcome = self.ui.launcher_card_section(self.result, "Стратегии")
        self.outcome.pack(fill="x", pady=(0, 12))
        self.headline = note(self.outcome, font=("Segoe UI Semibold", 14))
        self.plans_box = grid(self.outcome, (("n", "№", 42), ("pits", "Питов", 56), ("laps", "В конце круга", 158),
                             ("start", "Старт, л", 78), ("rubber", "Мин. шин", 82), ("total", "Прогноз", 115),
                             ("gap", "Разница", 88), ("risk", "Запас", 102)), 5)
        self.plans_box.bind("<<TreeviewSelect>>", self.show_detail)
        self.tip = note(self.outcome)
        self.quality = note(self.outcome, muted=True)
        self.detail = self.ui.launcher_card_section(self.result, "План по отрезкам")
        self.detail.pack(fill="x", pady=(0, 12))
        self.plan_note = note(self.detail)
        self.pit_exit_note = note(self.detail, muted=True)
        ttk.Button(self.detail, text="Использовать в гонке", command=self.activate_plan,
                   style="Accent.TButton").pack(anchor="w", pady=5)
        ttk.Button(self.detail, text="Вернуть автостратегию", command=self.use_auto).pack(anchor="w", pady=2)
        self.legs = grid(self.detail, (("laps", "Круги", 75), ("mix", "Состав", 114), ("fuel", "Выезд, л", 83),
                        ("left", "До пита, л", 81), ("add", "Долив, л", 80), ("after", "Бак после, л", 98),
                        ("tyres", "На пите", 132), ("cost", "Пит, с", 66)), 4)
        self.wear = row(self.detail)
        self.wear.pack(fill="x", pady=(5, 4))
        note(self.detail, "Топливо в литрах. Старт указан до прогрева. Смена — комплект из четырёх новых шин. "
                          "Шины показаны до обслуживания, на последней строке — финиш.", muted=True)
        note(self.detail, "Модель сухой гонки с постоянным расходом и линейным износом. "
                          "Трафик, нейтрализации, погода и случайные задержки в прогноз не входят.", muted=True)
        self.service_changed()

    def service_changed(self):
        service = self.settings["service"].get()
        fixed = service == self.SERVICES["fixed"]
        self.inputs["rate"].configure(state="disabled" if fixed or not self.refuel.get() else "normal")
        tyres = self.settings["change"].get() != self.CHANGES["never"]
        self.inputs["tyre_time"].configure(state="normal" if not fixed and tyres else "disabled")
        self.service_note.configure(text=(
            "Фиксированная потеря за визит уже включает работы. Объём долива и смена не добавляют времени."
            if fixed else "В поле «Потеря за пит» введи только проезд по пит-лейну. К нему прибавляется " +
            ("более долгая из двух работ." if service == self.SERVICES["parallel"] else "время обеих работ по очереди.")))

    def invalidate(self, *_):
        if self.lock:
            return
        self.edited = True
        self.service_changed()
        self.update_rules_note()
        self.result.pack_forget()
        self.status.configure(text=self.missing() or "Можно рассчитать гонку.")
        self.plans = []
        self.generation += 1

    def remember(self):
        if self.choice and self.edited:
            self.edits[self.choice] = (self.values(), self.rows())

    def values(self):
        fields = {k: var.get().strip() for k, var in self.settings.items()}
        for name, opts in (("change", self.CHANGES), ("service", self.SERVICES)):
            fields[name] = next(k for k, v in opts.items() if v == fields[name])
        fields["refuel"] = self.refuel.get()
        return fields

    def rows(self):
        return [[v.get().strip() for v in group] for _, group, _ in self.tyres]

    def add_compound(self, preset=None, sample=None):
        if len(self.tyres) >= 4:
            return
        group = row(self.compounds)
        group.grid(row=len(self.tyres)+1, column=0, columnspan=8, sticky="ew")
        form = []
        for i, val in enumerate(preset or ("",)*7):
            var = tk.StringVar(self, val)
            form.append(var)
            var.trace_add("write", self.invalidate)
            group.columnconfigure(i, weight=2 if not i else 1)
            ttk.Entry(group, textvariable=var, width=(16 if not i else 11 if i<=2 else 6)).grid(
                row=0, column=i, sticky="ew", padx=3, pady=3)
        ttk.Button(group, text="×", width=3, command=lambda: self.remove_compound(group)).grid(row=0, column=7)
        self.tyres.append((group, form, sample))
        self.add.configure(state="disabled" if len(self.tyres)==4 else "normal")
        self.invalidate()

    def remove_compound(self, group):
        for item in self.tyres[:]:
            if item[0] == group:
                group.destroy()
                self.tyres.remove(item)
        for i, (g, _, _) in enumerate(self.tyres):
            g.grid(row=i+1)
        self.add.configure(state="normal")
        self.invalidate()

    def submit(self, job, ready):
        if self.future:
            self.future.cancel()
        future = self.future = self.host.race_pool.submit(job)
        self.run.configure(state="disabled")
        self.reload.configure(state="disabled")
        def collect():
            if self.future is not future or not self.winfo_exists():
                return
            if not future.done():
                self.after(65, collect)
                return
            self.future = None
            self.run.configure(state="normal")
            self.reload.configure(state="normal")
            try:
                ready(future.result())
            except ValueError as exc:
                self.status.configure(text=str(exc))
            except Exception as exc:
                self.status.configure(text=f"Не удалось рассчитать: {exc}")
        self.after(50, collect)

    def refresh(self):
        self.remember()
        self.generation += 1
        self.result.pack_forget()
        self.plans = []
        self.status.configure(text="Читаю записи…")
        self.origin.configure(text="Записи лаунчера, iRacing IBT и выезды LTS")
        folder, live = self.host.client.path, self.host.data
        load = self.ui.load_sessions
        self.submit(lambda: sim.catalog(sim.with_ibt(load()), folder, live), self.populated)

    def populated(self, table):
        self.table = table
        self.game_changed(force=True)

    def game_changed(self, event=None, force=False):
        if self.lock:
            return
        game = self.GAMES.get(self.game.get())
        names = list(dict.fromkeys(car for g, car, track in self.table if g == game))
        self.car_box.configure(values=names)
        if force and self.choice and self.choice[0] == game:
            self.car.set(self.choice[1])
            self.track.set(self.choice[2])
        else:
            self.car.set(names[0] if names else "")
            self.track.set("")
        self.car_changed(force=True)

    def car_changed(self, event=None, force=False):
        if self.lock:
            return
        game, car = self.GAMES.get(self.game.get()), self.car.get().strip()
        matches = [t for g,c,t in self.table if g == game and c == car]
        self.track_box.configure(values=matches)
        if force or not self.choice or (game, car) != self.choice[:2]:
            if self.track.get() not in matches:
                self.track.set(matches[0] if matches else "")
            self.track_changed(force=True)

    def track_changed(self, event=None, force=False):
        if self.lock:
            return
        key = self.GAMES.get(self.game.get()), self.car.get().strip(), self.track.get().strip()
        if not force and self.choice == key:
            return
        self.remember()
        self.choice = key
        self.host.race_choice = key
        self.reload_inputs(restore=True)

    def reload_inputs(self, restore=False):
        self.lock = True
        self.generation = getattr(self, "generation", 0) + 1
        self.result.pack_forget()
        self.plans = []
        sessions = self.table.get(self.choice, [])
        self.summary = summary = sim.estimate(sessions)
        self.log.delete(*self.log.get_children())
        self.log.configure(height=max(1, min(6, len(summary["samples"]))))
        for title, count in summary["samples"]:
            self.log.insert("", "end", values=(title, count))
        self.origin.configure(text=(
            f"{len(summary['samples'])} сессий  ·  {summary['clean']} чистых кругов  ·  "
            f"{summary['burns']} замеров расхода  ·  самая длинная серия {max(t.longest for t in summary['tyres'])} кр."
            if summary["clean"] else "По этой связке нет чистых кругов. Введи машину, конфигурацию трассы и исходные данные вручную."))
        self.fill_note.configure(text="Из записей: " + ("   ·   ".join(
            f"{label} {fmt(summary[k], 3)}" for k, label in (("distance","Дистанция, кр."),("rate","Расход, л/кр."),("tank","Бак, л"),("weight","Масса, с/10 л"))
            if summary[k] is not None) or "нет данных о баке, расходе или дистанции") +
            ". Проверь регламент, прогрев и резерв. Время пита вводится по условиям гонки.")
        values = dict(laps=fmt(summary["distance"]), burn=fmt(summary["rate"], 3), capacity=fmt(summary["tank"]),
                      start="", pit="", warmup="0", reserve="0", min_rubber="0", minimum="0", maximum="5",
                      change="optional", service="fixed", refuel=True, must_use="1", rate="", tyre_time="",
                      weight=fmt(summary["weight"],3), max_stint="", tolerance="")
        self.edited = restore and self.choice in self.edits
        if self.edited:
            values.update(self.edits[self.choice][0])
        self.refuel.set(values["refuel"])
        for k, v in self.settings.items():
            val = values[k]
            if k in ("change", "service"):
                val = (self.CHANGES if k == "change" else self.SERVICES)[val]
            v.set(val)
        for group, _, _ in self.tyres:
            group.destroy()
        self.tyres.clear()
        source = summary["tyres"]
        self.evidence.configure(text="   ·   ".join(
            f"{t.name}   {t.count} кр.  /  темп {clock(t.pace)}  /  серия до {t.longest} кр." for t in source[:4])
            or "Заполни темп, потерю темпа и износ всех четырёх колёс.")
        info = ["Темп — медиана чистых кругов."]
        if any(t.fade is None for t in source):
            info.append("Если нет двух серий от 8 кругов, укажи потерю темпа вручную.")
        if len(source)>1 and any(t.name == "Текущий" for t in source):
            info.append("«Текущий» — круги без названия смеси. В расчёте отдельно от известных составов.")
        if self.edited:
            info.append("Применены твои правки.")
        self.source_note.configure(text=" ".join(info))
        self.known_compounds.delete(0, "end")
        for t in source:
            self.known_compounds.add_command(label=f"{t.name} · {t.count} кр.", command=lambda t=t: self.use_recorded(t))
        self.from_source.configure(state="normal" if source else "disabled")
        if self.edited:
            for vals in self.edits[self.choice][1]:
                sample = next((t for t in source if t.name == vals[0]), None)
                self.add_compound(vals, sample)
        elif source:
            # Do not silently drop the longest series or mix different unidentified tyres.
            for sample in source[:4]:
                if self.tyres and "Текущий" in (source[0].name, sample.name):
                    continue
                self.add_compound(self.measured_row(sample), sample)
        else:
            self.add_compound(["Текущий", "", "", "", "", "", ""])
        self.lock = False
        self.service_changed()
        self.show_mode()
        self.status.configure(text=self.missing() or "Можно рассчитать гонку.")

    @staticmethod
    def measured_row(sample):
        return [sample.name, fmt(sample.pace, 3), fmt(sample.fade, 3), *(fmt(w, 3) for w in sample.wear)]

    def use_recorded(self, sample):
        if any(group[1][0].get() == sample.name for group in self.tyres):
            self.status.configure(text="Состав уже в таблице. Нажми «Сбросить к замерам», чтобы вернуть исходные значения.")
            return
        if len(self.tyres) >= 4:
            self.status.configure(text="Убери один из четырёх составов, чтобы выбрать другой.")
            return
        self.add_compound(self.measured_row(sample), sample)
        self.status.configure(text=self.missing() or "Можно рассчитать гонку.")


    def missing(self):
        try:
            self.parameters()
        except ValueError as exc:
            return str(exc)

    def parameters(self):
        if not self.car.get().strip() or not self.track.get().strip():
            raise ValueError("Выбери или впиши машину и трассу с конфигурацией.")
        if self.choice != (self.GAMES[self.game.get()], self.car.get().strip(), self.track.get().strip()):
            raise ValueError("Подтверди машину и трассу клавишей Enter.")
        values = self.values()
        if not values["tolerance"]:
            rates = [sample.scatter for _, _, sample in self.tyres if sample and sample.scatter is not None]
            if rates and values["laps"].isdigit() and len(values["laps"]) <= 3:
                values["tolerance"] = min(3600, round(max(rates)*math.sqrt(int(values["laps"])), 1))
        race, tyres, tolerance = sim.read_race(values, self.rows())
        # Measured pace is referenced to median tyre age and mid-lap fuel.
        # A manually supplied pace refers to fresh tyres, same fuel reference.
        settings = []
        if len(tyres)>1 and any(c.name=="Текущий" for c in tyres):
            raise ValueError("Укажи название неизвестной смеси или убери строку «Текущий».")
        for tyre, (_, fields, sample) in zip(tyres, self.tyres):
            if sample and tyre.name != sample.name and sample.name != "Текущий":
                sample = None
            observed = sample and abs(tyre.pace-sample.pace) < .001
            if sample and sample.slopes and sample.fade is not None and abs(tyre.fade-sample.fade) < .001 and race.weight:
                tyre = replace(tyre, fade=max(0., sim.median(sample.slopes) + race.burn*race.weight/10))
            settings.append(replace(tyre, observed=sample.longest if sample else 0,
                                    ref_fuel=sample.ref_fuel if sample and sample.ref_fuel else 0,
                                    ref_age=sample.ref_age if observed else 0,
                                    spread=sample.scatter if sample else None))
        return race, settings, tolerance

    def calculate(self):
        try:
            race, tyres, tolerance = self.parameters()
        except ValueError as e:
            self.status.configure(text=str(e))
            self.result.pack_forget()
            return
        self.remember()
        revision = self.generation
        self.status.configure(text="Сравниваю варианты…")
        def ready(plans):
            if revision != self.generation:
                return
            self.race = race
            self.plans = plans
            self.tolerance = tolerance
            self.status.configure(text=f"{len(plans)} вариантов  ·  {race.laps} кр.  ·  расход {fmt(race.burn, 3)} л/кр.")
            self.display()
        self.submit(lambda: sim.strategies(race, tyres, lambda: self.generation != revision), ready)

    def display(self):
        plans = self.plans
        first = plans[0]
        self.result.pack(fill="x")
        box = self.plans_box
        box.delete(*box.get_children())
        box.configure(height=min(7, len(plans)))
        self.headline.configure(text=f"Быстрее всех по модели   ·   Питы: {len(first.stops)}   ·   "
                            f"{' / '.join(str(s.length) for s in first.legs)} кр.   ·   {sim.seconds(first.total, forecast=True).replace(".", ",")}")
        box.tag_configure("pick", background=self.ui.UI_FIELD, foreground=self.ui.UI_ACCENT)
        box.tag_configure("near", foreground=self.ui.UI_GREEN)
        advice, safe = sim.advice(plans, self.tolerance)
        for i, p in enumerate(plans):
            gap = p.total-first.total
            nearby = gap <= self.tolerance+sim.EPS
            tag = "pick" if p is safe else "near" if nearby else ""
            start = p.legs[0].start + self.race.warmup
            box.insert("", "end", iid=str(i), tags=(tag,) if tag else (),
                       values=(i+1, len(p.stops), " · ".join(map(str,p.stops)) or "Без остановок",
                               fmt(start, 3), f"{p.worst:.1f}%", sim.seconds(p.total, forecast=True).replace(".", ","),
                               f"+{gap:.2f} с" if i else "—", "С запасом" if p is safe and p is not first else
                               "В допуске" if nearby and i else ""))
        self.tip.configure(text=advice)
        self.quality.configure(text=self.reliability(first))
        box.selection_set("0")
        box.focus("0")
        self.show_detail()
        self.ui.style_card_tree(self.result)
        self.host.update_idletasks()
        if self.winfo_ismapped():
            view = self.host.sc
            top = self.result.winfo_rooty()-self.host.holder.winfo_rooty()
            if top > 0 and self.host.holder.winfo_height() > 0:
                view.yview_moveto(max(0, top-24) / self.host.holder.winfo_height())

    def reliability(self, plan):
        messages = []
        horizon = {}
        for leg in plan.legs:
            t = leg.compound
            horizon[t] = max(leg.age+leg.length, horizon.get(t, 0))
        for t, age in horizon.items():
            if not t.observed:
                messages.append(f"{t.name} · введено вручную, измерений нет.")
            elif age > t.observed:
                messages.append(f"{t.name} · экстраполяция износа до {age} кр. по серии из {t.observed} кр.")
            if len(set(t.wear)) == 1 and not any(
                    sample.name == t.name and all(x is not None for x in sample.wear)
                    for sample in self.summary["tyres"]):
                messages.append(f"{t.name} · износ всех колёс принят одинаковым: {fmt(t.wear[0], 3)} п.п./кр.")
        measured = {t.name for t in self.summary["tyres"] if t.fade is not None}
        if any(t.name not in measured for t in horizon):
            messages.append("Для потери темпа нет двух серий от 8 кругов. Применено твоё допущение.")
        if not self.settings["weight"].get().strip():
            messages.append("Изменение массы топлива не моделируется.")
        if self.tolerance > 0 and not self.settings["tolerance"].get().strip():
            messages.append(f"Ориентир ±{fmt(self.tolerance)} с: разброс темпа × √кругов. Это приближённый допуск.")
        elif not self.settings["tolerance"].get().strip():
            messages.append("Погрешность неизвестна: малый отрыв не гарантирует преимущество.")
        if self.race.reserve == 0:
            messages.append("Резерв 0 л: даже небольшой перерасход может сорвать план.")
        if any(t.fade == 0 for t in horizon):
            messages.append("Для смеси с нулевой потерей темпа старение ограничивает длину отрезка, но не замедляет машину.")
        return "  ".join(messages)


    def use_auto(self):
        if not self.choice:
            return
        try:
            path = intel.plan_file(self.choice).with_suffix(".active.json")
            if path.exists():
                path.replace(path.with_suffix(".bak"))
            self.pit_exit_note.configure(text="Автостратегия · по истории или трём чистым кругам")
        except OSError as exc:
            self.pit_exit_note.configure(text=f"Не удалось переключить стратегию · {exc}")

    def activate_plan(self):
        sel = self.plans_box.selection()
        if not sel or not self.plans or int(sel[0]) >= len(self.plans):
            self.pit_exit_note.configure(text="Сначала рассчитайте и выберите стратегию.")
            return
        i = int(sel[0])
        game = self.choice[0]
        try:
            intel.activate(self.choice, self.race, self.plans[i], i+1)
            panel = self.host.app.panels.get(game)
            cfg = self.ui.load_settings(game)
            if not (cfg.get("radio_enabled") and cfg.get("radio_contact")):
                if panel:
                    panel.v["live_engineer"].set(True)
                self.ui.save_settings(game, {"live_engineer": True, "theme": cfg["theme"]})
        except (ValueError, OSError) as exc:
            self.pit_exit_note.configure(text=f"Не удалось включить план · {exc}")
            return
        self.pit_exit_note.configure(text=f"План №{i+1} активен · {self.choice[2]} · {self.race.laps} кр.")

    def show_detail(self, _=None):
        sel = self.plans_box.selection()
        if not sel or not self.plans or int(sel[0]) >= len(self.plans):
            return
        p = self.plans[int(sel[0])]
        self.plan_note.configure(text=f"№{int(sel[0])+1}   ·   Старт {fmt(p.legs[0].start+self.race.warmup, 3)} л   ·   "
              f"В боксах {p.service:.1f} с   ·   Финиш {fmt(p.legs[-1].left, 3)} л   ·   {self.reliability(p)}")
        # Selection, not the last rendered result row, drives the live table.
        try:
            plan = intel.save_plan(self.choice, self.race, p)
            loss = intel.next_loss(plan, 0)
            hint = (f"PIT EXIT   ·   {fmt(loss)} с   ·   Выбранный план передан в таблицу. "
                    "Ручной ввод в панели имеет приоритет." if loss else
                    "PIT EXIT   ·   В плане нет остановки. Потерю можно задать в настройках таблицы.")
        except (OSError, ValueError):
            hint = "Не удалось передать план в таблицу. Введи потерю за пит вручную."
        self.pit_exit_note.configure(text=hint)
        self.legs.delete(*self.legs.get_children())
        self.legs.configure(height=min(9, len(p.legs)))
        for widget in self.wear.winfo_children():
            widget.destroy()
        for idx, heading in enumerate(("Перед остановкой", "Передняя левая", "Передняя правая", "Задняя левая", "Задняя правая")):
            self.wear.columnconfigure(idx, weight=1)
            label(self.wear, heading, True).grid(row=0, column=idx, sticky="w", padx=3, pady=4)
        for i, leg in enumerate(p.legs, 1):
            nxt = p.legs[i] if i < len(p.legs) else None
            flag = "Финиш" if not nxt else "Круг " + str(leg.last)
            action = ("Смена · "+nxt.compound.name if nxt.new else "Оставить") if nxt else "Финиш"
            self.legs.insert("", "end", values=(f"{leg.first}–{leg.last}", leg.compound.name, fmt(leg.start, 3),
                             fmt(leg.left, 3), "+"+fmt(leg.add, 3) if nxt else "—",
                             fmt(nxt.start, 3) if nxt else "—", action, fmt(leg.cost) if nxt else "—"))
            label(self.wear, flag).grid(row=i, column=0, sticky="w", padx=3, pady=3)
            for col, left in enumerate(leg.rubber,1):
                weakest = abs(left-min(leg.rubber)) < .001
                tag = "▼  " if weakest else ""
                widget = label(self.wear, f"{tag}{left:.1f} %")
                if weakest:
                    widget.configure(foreground=self.ui.UI_ACCENT, font=("Segoe UI Semibold", 10))
                widget.grid(row=i,column=col,sticky="w",padx=3,pady=3)

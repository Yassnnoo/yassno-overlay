"""
Yassno Overlay — лаунчер: настройка и запуск оверлея для Le Mans Ultimate и rFactor 2.

 - вверху плитки игр (выбранная крупная и зелёная): у каждой игры свой профиль настроек;
 - слева список панелей оверлея, справа выбранная панель: предпросмотр и все её настройки;
 - сам определяет, какая игра запущена, и запускает оверлей с профилем этой игры.

Запуск: run-launcher.cmd (или python yassno_launcher.py). Только стандартная библиотека.
"""
import array
import struct
import bisect
import gzip
import uuid
import json
import glob
import re
import zipfile
import shutil
import math
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import weakref
import webbrowser
import tkinter as tk
import tkinter.font as tkfont
from yassno_driver_tags import PRESETS as DRIVER_TAG_PRESETS, driver_identity, tag_kind
from yassno_tyre_panel import PREVIEW_SIZE as TYRE_ZONES_SIZE, draw_tyre_zones
from tkinter import colorchooser, filedialog, messagebox, ttk
try:
    import yassno_ets2 as ETS2
except Exception:                                      # noqa: BLE001
    ETS2 = None
try:
    import yassno_ets2_save as ETS2SAVE                # lifetime-статистика профиля ETS 2 из файлов сохранений
except Exception:                                      # noqa: BLE001
    ETS2SAVE = None
try:
    import yassno_rf2_cars as RF2CARS                   # таблица сил машин AOS 1994 для rFactor 2
except Exception:                                      # noqa: BLE001
    RF2CARS = None
try:
    import yassno_vcr as VCR                            # пересборка повторов rFactor 2 (.vcr) из выбранных кругов
except Exception:                                      # noqa: BLE001
    VCR = None
try:
    import yassno_ets2_stats as ETS2STATS             # плагин-логгер статистики ETS 2 (dll) и чтение его файлов
except Exception:                                      # noqa: BLE001
    ETS2STATS = None
ETS2_TEST_BUILD = False                                # True — тестовая сборка: онлайн-обновление выключено
try:
    import yassno_setups as setups                # бесплатные сетапы LMU из открытого репозитория
except Exception:
    setups = None
class _LazyWheels:
    """Руль-картинки (PIL) подгружаются при первом рисовании, а не при старте: окно открывается быстрее.
    Если Pillow или yassno_wheels недоступны, render() бросает ошибку, и предпросмотр рисует плоский руль."""
    STYLES = ("round", "formula", "gt", "rally")

    @staticmethod
    def render(style, size, angle):
        import yassno_wheels
        if not yassno_wheels.OK:
            raise RuntimeError("PIL недоступен")
        return yassno_wheels.render(style, size, angle)


wheels = _LazyWheels


def _preload_pil():
    """Pillow грузится ~0,8 с — делаем это в фоне, пока строится окно."""
    try:
        import PIL.Image, PIL.ImageDraw, PIL.ImageFilter, PIL.ImageTk  # noqa: F401
        import yassno_wheels  # noqa: F401
    except Exception:
        pass


threading.Thread(target=_preload_pil, daemon=True).start()

APP_VERSION = "3.11.65"
HERE = os.path.dirname(os.path.abspath(__file__))
OVERLAY = os.path.join(HERE, "yassno_overlay.py")
PROFILES = os.path.join(HERE, "profiles")
LOGS = os.path.join(HERE, "logs")
LAUNCHER_CFG = os.path.join(HERE, "launcher.json")
CFG_VERSION = 4                                       # должен совпадать с CFG_VERSION в yassno_overlay.py
MAP_DIR = os.path.join(HERE, "maps")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

GAMES = {"lmu": "Le Mans Ultimate", "rf2": "rFactor 2", "iracing": "iRacing"}
DEFAULT_PROCS = {"lmu": "Le Mans Ultimate.exe, LMU.exe", "rf2": "rFactor2.exe", "iracing": "iRacingSim64DX11.exe, iRacingSim64DX12.exe"}

ELEMENTS = [("standings", "Таблица (стендинг)"), ("relative", "Релатив"), ("pedals", "Ввод: руль, педали, передача"),
            ("shiftlight", "Шифт-лайт"), ("trackmap", "Карта трассы и ветер"), ("radar", "Радар"),
            ("weather", "Погода"), ("lights", "Стартовые огни"), ("limiter", "Пит-лимитер"),
            ("fuel", "Топливный калькулятор"), ("delta", "Дельта к лучшему кругу"), ("alerts", "Предупреждения"),
            ("tyres", "Шины и тормоза"), ("pitplan", "Пит-стоп и стинт"), ("gaps", "Соперники: гэпы и тренд"),
            ("engine", "Двигатель и расход"), ("sesstime", "Таймер сессии"), ("clock", "Локальное время"), ("speedo", "Спидометр"), ("laplog", "Журнал кругов"), ("micro", "Микро-сектора дельты"), ("bestlap", "Лучший круг гонки")]
PRESETS = [("Эндуро", ("standings", "relative", "trackmap", "weather", "fuel", "delta", "alerts", "tyres", "pitplan", "gaps", "engine", "sesstime", "limiter", "laplog", "bestlap")),
           ("Спринт", ("standings", "relative", "pedals", "shiftlight", "trackmap", "radar", "lights", "limiter", "fuel", "delta", "alerts", "tyres", "laplog", "bestlap")),
           ("Для стрима", ("standings", "pedals", "trackmap", "weather", "delta", "alerts", "sesstime", "clock", "speedo", "bestlap")),
           ("Минимум", ("relative", "delta", "alerts", "limiter", "lights"))]
# список панелей слева: (ключ страницы, название, ключ включения или None)
PAGES = [("general", "Раскладка и вид", None), ("standings", "Таблица", "standings"), ("relative", "Релатив", "relative"),
         ("pedals", "Ввод и шифт-лайт", "pedals"), ("trackmap", "Карта и ветер", "trackmap"), ("radar", "Радар", "radar"),
         ("weather", "Погода", "weather"), ("lights", "Стартовые огни", "lights"), ("limiter", "Пит-лимитер", "limiter"),
         ("fuel", "Топливо", "fuel"), ("delta", "Дельта", "delta"), ("alerts", "Предупреждения", "alerts"),
         ("tyres", "Шины и тормоза", "tyres"), ("pitplan", "Пит-стоп и стинт", "pitplan"), ("gaps", "Соперники", "gaps"), ("engine", "Двигатель и расход", "engine"),
         ("laplog", "Журнал кругов", "laplog"), ("micro", "Микро-сектора", "micro"), ("bestlap", "Лучший круг гонки", "bestlap"), ("sesstime", "Таймер сессии", "sesstime"), ("clock", "Локальное время", "clock"), ("speedo", "Спидометр", "speedo"),
         ("apps", "Доп. программы", None)]
PAGE_GROUPS = [("", ("general",)), ("Таблицы", ("standings", "relative", "gaps")),
               ("Машина", ("pedals", "speedo", "delta", "micro", "fuel", "tyres", "engine", "limiter", "pitplan")),
               ("Трасса", ("trackmap", "radar", "weather", "lights")), ("Информация", ("laplog", "bestlap", "alerts", "sesstime", "clock"))]
PAGE_WORDS = {"general": "шрифт цвета тема светлая тёмная стиль окон раскладки наборы пресеты эндуро спринт стрим минимум прозрачность",
              "standings": "тайминг стендинг позиции колонки шины ирейтинг лидер круг", "relative": "релатив соседи впереди сзади гэпы",
              "pedals": "руль педали газ тормоз сцепление передача шифт лайт обороты", "trackmap": "карта трасса ветер направление",
              "radar": "радар машина рядом сбоку сзади быстрая предупреждение", "weather": "погода дождь температура асфальт",
              "lights": "старт огни светофор", "limiter": "пит лимитер скорость пит-лейн", "fuel": "топливо бензин расход круги хватит",
              "delta": "дельта лучший круг сектора прогноз", "alerts": "флаги штраф предупреждения жёлтый синий", "tyres": "шины тормоза износ температура",
              "pitplan": "пит-стоп стинт заправка замена", "gaps": "соперники гэпы тренд отрыв", "engine": "двигатель расход энергия температура масла",
              "sesstime": "таймер сессии до финиша осталось", "clock": "время часы локальное", "speedo": "спидометр скорость циферблат стрелка тахометр дуга", "laplog": "журнал кругов время круга лучший дельта температура лап лог", "bestlap": "лучший круг гонки рекорд быстрый круг фиолетовый всплывает", "micro": "микро сектора плашки куски круга фиолетовый зелёный жёлтый"}
STEAM_IDS = {"lmu": "2399420", "rf2": "365960", "iracing": "266410"}           # запуск игр через Steam, если путь к игре не задан
COMPANIONS = [("racelab", "RaceLab"), ("simhub", "SimHub"), ("crewchief", "Crew Chief"), ("tradingpaints", "Trading Paints")]
COMPANION_GAMES = {"tradingpaints": ("iracing",)}          # программы, которые есть только для одной игры


# официальные страницы скачивания (прямые ссылки на файлы меняются с каждой версией, поэтому — страницы загрузки)
APP_DOWNLOAD = {"racelab": "https://racelab.app/", "simhub": "https://www.simhubdash.com/download-2/",
                "crewchief": "https://thecrewchief.org/forumdisplay.php?28-Download-and-Links",
                "tradingpaints": "https://tradingpaints.com/install"}


def companion_runs(key, game):
    """Запускается ли программа для этой игры (в списке она видна всегда)."""
    return game in COMPANION_GAMES.get(key, tuple(GAMES))


def companions_for(game):
    return list(COMPANIONS)
THEME_DEFAULT = {"accent": "#f2b705", "text": "#eef1f5", "dim": "#8791a0", "panel": "#161b24",
                 "background": "#0b0e13", "border": "#2a3140", "me": "#4da3ff",
                 "throttle": "#2ee26d", "brake": "#ff3b30", "clutch": "#4a90ff"}
THEME_LIGHT = {"accent": "#b7791f", "text": "#1b1f26", "dim": "#5d6673", "panel": "#e3e6ea",
               "background": "#f2f4f6", "border": "#b9c0c9", "me": "#2b7de0",
               "throttle": "#1fa84f", "brake": "#d62d22", "clutch": "#2b6fd6"}
STYLE_PRESETS = [
    ("Классика", "dark", "classic", THEME_DEFAULT),
    ("Неон", "dark", "soft", {"accent": "#00e5ff", "text": "#eaf6ff", "dim": "#7f8fb5", "panel": "#120f22", "background": "#07060f",
                              "border": "#2f2a5c", "me": "#ff2fd1", "throttle": "#00ff9d", "brake": "#ff2e63", "clutch": "#7a7bff"}),
    ("Карбон", "dark", "square", {"accent": "#c9d0da", "text": "#f1f3f6", "dim": "#8a909b", "panel": "#19191b", "background": "#0d0d0e",
                                  "border": "#36363c", "me": "#8fa3c7", "throttle": "#5fe39a", "brake": "#ff5a4f", "clutch": "#6ea8ff"}),
    ("Красный", "dark", "accent", {"accent": "#ff3b30", "text": "#f6eeee", "dim": "#a08788", "panel": "#1a1012", "background": "#0c0809",
                                   "border": "#44242a", "me": "#ff8a4d", "throttle": "#3ddc84", "brake": "#ff3b30", "clutch": "#5aa0ff"}),
    ("Океан", "dark", "soft", {"accent": "#3ddbd9", "text": "#e6f4f8", "dim": "#7d9aa8", "panel": "#0e2230", "background": "#07131c",
                               "border": "#1f4058", "me": "#4da3ff", "throttle": "#37e39a", "brake": "#ff5d6c", "clutch": "#5b8dff"}),
    ("Лес", "dark", "classic", {"accent": "#7bd88f", "text": "#eaf3ec", "dim": "#84a08c", "panel": "#101f16", "background": "#08120c",
                                "border": "#244533", "me": "#c3e86b", "throttle": "#3fe07a", "brake": "#ff6a4d", "clutch": "#58b6ff"}),
    ("Закат", "dark", "soft", {"accent": "#ff8a3d", "text": "#fbeee6", "dim": "#a98c92", "panel": "#22121c", "background": "#130b10",
                               "border": "#4a2640", "me": "#ff5fa2", "throttle": "#3ee08f", "brake": "#ff4d4d", "clutch": "#8f7bff"}),
    ("Янтарь", "dark", "minimal", {"accent": "#ffb000", "text": "#ffd98a", "dim": "#a37b25", "panel": "#17110a", "background": "#0a0700",
                                   "border": "#3d2e12", "me": "#ffb000", "throttle": "#9be15d", "brake": "#ff6a3d", "clutch": "#ffd24a"}),
    ("Светлая", "light", "soft", THEME_LIGHT),
]
THEME_NAMES = {"accent": "Акцент (заголовки, таймер)", "text": "Основной текст", "dim": "Второстепенный текст",
               "panel": "Панели и шапки", "background": "Фон таблицы", "border": "Рамки", "me": "Моя строка",
               "throttle": "Газ", "brake": "Тормоз", "clutch": "Сцепление"}
PAGE_COLORS = {"general": list(THEME_NAMES), "standings": ["accent", "text", "dim", "background", "me", "border"],
               "relative": ["background", "me", "text", "dim"], "pedals": ["throttle", "brake", "clutch", "panel", "accent"],
               "trackmap": ["panel", "border", "text"], "radar": ["accent"], "weather": ["panel", "text", "dim"],
               "lights": [], "limiter": [], "fuel": ["panel", "text", "dim"], "apps": [],
               "delta": ["panel", "text"], "alerts": [], "tyres": ["panel", "text", "dim"], "pitplan": ["panel", "text", "dim"],
               "gaps": ["panel", "text", "dim"], "engine": ["panel", "text", "dim"], "sesstime": ["panel", "text", "dim"], "clock": ["panel", "text", "dim"], "speedo": ["panel", "text", "dim", "accent"], "laplog": ["panel", "text", "dim", "accent", "background"], "micro": ["panel", "dim"], "bestlap": ["text", "dim"]}
PAGE_NOTES = {
    "apps": "Программы, которые запускаются вместе с оверлеем этой игры (например, RaceLab, SimHub, Crew Chief). Для каждой игры свой набор.",
    "standings": "Главная таблица. Колонки включаются и выключаются переключателями ниже, предпросмотр показывает результат.",
    "relative": "Сколько машин впереди и позади, какие колонки показывать, размер и прозрачность. Всегда без разделения по классам.",
    "pedals": "Передача, скорость, руль, график газа/тормоза, столбики педалей и полоса шифт-лайта по оборотам.",
    "trackmap": "Карта рисуется сама по вашему проезду (пара кругов) и сохраняется. В углу — компас ветра.",
    "radar": "Вы в центре, соперники вокруг. Радар прозрачный, пока рядом никого нет. Красные дуги — машина сбоку.",
    "weather": "Выберите, какие карточки погоды показывать. Окно подстраивается под их число.",
    "lights": "Появляются только на стартовой решётке и горят синхронно с игрой. Цвета ламп фиксированные.",
    "limiter": "Зелёный — лимитер включён, красный — выключен, когда вы на пит-лейне. В остальное время скрыт.",
    "fuel": "Уровень топлива, расход за последний круг и среднее за N кругов, сколько нужно до финиша.",
    "delta": "На сколько секунд вы быстрее (зелёный) или медленнее (красный) лучшего круга в этой же точке трассы. Нужен один чистый круг без боксов.",
    "alerts": "Плашка появляется, только когда есть что сказать: жёлтый флаг, штраф, мало топлива или энергии, перегрев шин и тормозов, дождь, последний круг.",
    "tyres": "Температура, давление, остаток протектора и температура тормозов по каждому колесу.",
    "engine": "Температура воды и масла, расход топлива и остаток резины по каждому колесу. Виды: обычный, компактный (одна строка), циферблаты.",
    "pitplan": "Стинт, на сколько кругов хватит топлива и энергии, когда заезжать, таймеры пит-лейна и стоянки, время за рулём у каждого пилота.",
    "sesstime": "Название сессии (практика, квалификация, гонка) и таймер: сколько осталось, какой круг или сколько прошло. Те же данные, что в шапке таблицы, но отдельным окном.",
    "bestlap": "Прозрачная надпись без подложки. Появляется на несколько секунд, когда в гонке кто-то (или ты) обновляет лучший круг: время, пилот, номер, класс и на сколько быстрее прежнего рекорда. Потом плавно исчезает. Работает только в гонке.",
    "micro": "Круг режется на равные куски (по умолчанию 20). Цвета как в F1: фиолетовый — лучший кусок среди всех машин твоего класса, зелёный — твой личный лучший, жёлтый — хуже твоего лучшего. Куски, которых ещё не проехали, показывают результат прошлого круга бледнее. Круги с заездом в боксы не считаются.",
    "laplog": "Таблица последних кругов: номер, время, разница с прошлым (или лучшим) кругом и температура трассы, внизу — лучший круг сессии. Количество кругов, колонки и порядок настраиваются ниже.",
    "speedo": "Скорость, передача и обороты. Виды: дуга оборотов, круглый циферблат со стрелкой, тахометр, лента светодиодов, цифровой и минимальный. Выбор вида ниже.",
    "clock": "Реальное время на вашем компьютере крупными цифрами. Удобно, чтобы не терять счёт времени в длинной гонке.",
    "gaps": "Гэпы до соседей по классу спереди и сзади, как они меняются от круга к кругу и через сколько кругов вас догонят или вы догоните.",
}
MODES = {"stand_mode": [("table", "Таблица"), ("compact", "Компактная: топ-3 и соседи"), ("ticker", "Бегущая строка")],
         "map_mode": [("full", "Полная карта"), ("linear", "Линейная: круг полосой"), ("local", "Местная: вокруг машины")],
         "map_renderer": [("python", "Обычная (Python)"), ("rust", "Экспериментальная (Rust)")],
         "panel_renderer": [("python", "Обычная (Python)"), ("rust", "Экспериментальная (Rust)")],
         "delta_ref": [("best", "К лучшему кругу"), ("last", "К прошлому кругу")],
         "layout_mode": [("off", "Одна для всех"), ("session", "По сессии: практика, квалификация, гонка"),
                         ("class", "По классу машины")],
         "delta_theme": [("full", "Стандартная: полная панель"), ("bar", "Только полоска с числом"),
                         ("sectors", "Время круга, прогноз и сектора"), ("ring", "Кольцо со шкалой"), ("wide", "Широкая полоса"),
                         ("pill", "Тонкая линия и капсулы"), ("tick", "Тонкая полоса с плашкой"),
                         ("segments", "Сегменты"), ("chevrons", "Стрелки")],
         "delta_view": [("full", "Полная панель"), ("bar", "Только полоска с числом"),
                        ("sectors", "Время круга, прогноз и сектора")],
         "wheel_style": [("round", "Классика: круглый"), ("formula", "Формульный"), ("gt", "GT: со срезом снизу"),
                         ("rally", "Раллийный: толстый обод"), ("bar", "Полоса поворота")],
         "weather_view": [("cards", "Карточки столбиком"), ("compact", "Компактный: одной строкой")],
         "theme_mode": [("dark", "Тёмная"), ("light", "Светлая")],
         "opacity_mode": [("background", "Только фон"), ("window", "Вся панель")],
         "laplog_ref": [("prev", "К прошлому кругу"), ("best", "К лучшему кругу")],
         "win_style": [("classic", "Классика: красная метка"), ("square", "Строгий: прямые углы"),
                       ("soft", "Мягкий: сильно скруглённые"), ("minimal", "Минимализм: без цветной метки"),
                       ("accent", "Акцент: метка и рамка цвета акцента")],
         "map_style": [("classic", "Минимализм: тёмная лента"), ("black", "Чёрная, как в RaceLab"),
                       ("white", "Белая трасса")],
         "speedo_view": [("arc", "Дуга оборотов и скорость"), ("dial", "Круглый циферблат со стрелкой"),
                         ("tacho", "Тахометр со стрелкой"), ("led", "Лента светодиодов и передача"),
                         ("digital", "Цифровой: скорость и полоски"), ("minimal", "Минимальный: передача, скорость")],
         "engine_view": [("table", "Обычный"), ("compact", "Компактный: одна строка"), ("gauges", "Циферблаты")],
         "tyres_view": [("table", "Подробная"), ("compact", "Компактная: шины рисунком"),
                       ("wear", "Износ: остаток и за круг"), ("zones", "Три зоны: температура и остаток")]}
MAP_RADII = [200, 300, 500, 800, 1200]
UPDATE_FILES = ("yassno_overlay.py", "yassno_launcher.py", "yassno_svgmap.py", "yassno_readers.py", "yassno_driver_tags.py", "yassno_tyre_panel.py", "yassno_native_map.py", "yassno-map-rust.exe", "yassno_ets2.py", "yassno_ets2_save.py", "yassno_ets2_stats.py", "yassno_route.py", "ets2_roads.txt", "ets2_cities.txt", "README.txt")
BACKUP_DIR = os.path.join(HERE, "backup")
UPDATE_REPO, UPDATE_BRANCH = "Yassnnoo/yassno-overlay", "main"        # откуда лаунчер сам берёт обновления
UPDATE_EXT = (".py", ".txt", ".png", ".cmd")
UPDATE_BLOCK = ("profiles", "stats", "maps", "logs", "backup")        # свои данные обновление не трогает


def ver_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4])


def raw_url(path, ref=None):
    return f"https://raw.githubusercontent.com/{UPDATE_REPO}/{ref or UPDATE_BRANCH}/{path}"


def head_sha():
    """Хеш последнего коммита ветки (через API GitHub). По нему файлы берутся без задержки кэша raw.githubusercontent
    (по имени ветки свежий релиз виден только минут через пять). Не вышло — пустая строка, тогда качаем по ветке."""
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{UPDATE_REPO}/commits/{UPDATE_BRANCH}",
                                     headers={"User-Agent": "yassno-overlay-updater", "Accept": "application/vnd.github.sha"})
        with urllib.request.urlopen(req, timeout=8) as r:
            sha = r.read(100).decode("ascii", "ignore").strip()
        return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else ""
    except Exception:                                    # noqa: BLE001
        return ""


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "yassno-overlay-updater", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(8_000_000)
    return data


# ---------------------------------------------------------------------------
#  rFactor 2: плагин разделяемой памяти (rF2SharedMemoryMapPlugin)
# ---------------------------------------------------------------------------
RF2_DLL = "rFactor2SharedMemoryMapPlugin64.dll"
RF2_PLUGIN_REF = "6b4f2f5e112c0690d6c694e9c1e18cb450d3f8df"
RF2_PLUGIN_SHA256 = "9d98d77b767812dca5afeb6663f486b3ad5be090c3e10783f36bc73a470ab5e6"


def steam_libraries():
    """Папки библиотек Steam (из реестра и libraryfolders.vdf)."""
    roots = []
    try:
        import winreg
        for hive, sub, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    roots.append(str(winreg.QueryValueEx(k, val)[0]).replace("/", "\\"))
            except OSError:
                pass
    except ImportError:
        pass
    roots += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"]
    libs = []
    for r in roots:
        if r and r not in libs:
            libs.append(r)
        vdf = os.path.join(r, "steamapps", "libraryfolders.vdf")
        try:
            txt = open(vdf, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
            q = m.group(1).replace("\\\\", "\\")
            if q not in libs:
                libs.append(q)
    return libs


def find_rf2_dir():
    """Папка rFactor 2: рядом с запущенной игрой не ищем — берём из библиотек Steam."""
    for lib in steam_libraries():
        d = os.path.join(lib, "steamapps", "common", "rFactor 2")
        if os.path.isfile(os.path.join(d, "Bin64", "rFactor2.exe")):
            return d
    return ""


def find_lmu_settings():
    """Папка UserData\\player\\Settings у Le Mans Ultimate: из библиотек Steam."""
    for lib in steam_libraries():
        d = os.path.join(lib, "steamapps", "common", "Le Mans Ultimate", "UserData", "player", "Settings")
        if os.path.isdir(d):
            return d
    return ""


def rf2_json_path(root):
    return os.path.join(root, "UserData", "player", "CustomPluginVariables.JSON")


def rf2_plugin_state(root):
    """(dll_есть, включён) для папки rFactor 2."""
    dll = os.path.isfile(os.path.join(root, "Bin64", "Plugins", RF2_DLL))
    on = False
    try:
        data = json.load(open(rf2_json_path(root), encoding="utf-8-sig"))
        ent = data.get(RF2_DLL) or {}
        on = any(str(k).strip() == "Enabled" and int(v) == 1 for k, v in ent.items())
    except Exception:
        pass
    return dll, dll and on


def rf2_enable_json(root):
    """Ставит Enabled=1 для плагина (ключ у плагина с пробелом: " Enabled"), старый файл сохраняет как .bak."""
    path = rf2_json_path(root)
    data = {}
    if os.path.isfile(path):
        try:
            data = json.load(open(path, encoding="utf-8-sig"))
        except Exception:
            raise RuntimeError("CustomPluginVariables.JSON не читается — исправьте файл вручную или удалите его.")
        shutil.copyfile(path, path + ".bak")
    ent = data.setdefault(RF2_DLL, {})
    for k in list(ent):
        if str(k).strip() == "Enabled":
            del ent[k]
    ent[" Enabled"] = 1
    write_json(path, data)


RF2_PLUGIN_PAGE = "https://www.mediafire.com/file/s6ojcr9zrs6q9ls/rf2_sm_tools_3.7.15.1.zip/file"


def rf2_find_local_plugin(root=""):
    """Ищет уже скачанный плагин: папка «Загрузки» (rf2_sm_tools*.zip или сама dll)."""
    for path in (os.path.join(HERE, "plugins", RF2_DLL), os.path.join(root, "Plugins", RF2_DLL) if root else ""):
        if os.path.isfile(path):
            return path
    home = os.path.expanduser("~")
    best = ""
    for folder in (os.path.join(home, "Downloads"), os.path.join(home, "Desktop"), HERE):
        for pat in ("rf2_sm_tools*.zip", "rF2SharedMemoryMapPlugin*.zip", RF2_DLL):
            for f in glob.glob(os.path.join(folder, pat)):
                if os.path.isfile(f) and (not best or os.path.getmtime(f) > os.path.getmtime(best)):
                    best = f
    return best


def rf2_install_from(src, dest):
    """Кладёт rFactor2SharedMemoryMapPlugin64.dll в dest — из самой dll или из zip (в том числе вложенного)."""
    import io

    def from_zip(zf, depth=0):
        for n in zf.namelist():
            if os.path.basename(n) == RF2_DLL:
                return zf.read(n)
        if depth < 2:
            for n in zf.namelist():
                if n.lower().endswith(".zip") and zf.getinfo(n).file_size < 40_000_000:
                    try:
                        with zipfile.ZipFile(io.BytesIO(zf.read(n))) as inner:
                            data = from_zip(inner, depth + 1)
                        if data:
                            return data
                    except zipfile.BadZipFile:
                        pass
        return None

    if src.lower().endswith(".zip"):
        with zipfile.ZipFile(src) as z:
            data = from_zip(z)
        if not data:
            raise RuntimeError("В этом архиве нет " + RF2_DLL + " (возможно, это исходный код, а не готовый плагин).")
    else:
        data = open(src, "rb").read()
    if data[:2] != b"MZ":
        raise RuntimeError("Файл не похож на dll.")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(data)


def rf2_require_closed():
    if os.name == "nt" and "rfactor2.exe" in process_names():
        raise RuntimeError("Закройте rFactor 2 перед установкой плагина.")


def rf2_download_and_setup(root):
    import hashlib
    import tempfile

    rf2_require_closed()
    body = http_get(raw_url("plugins/" + RF2_DLL, RF2_PLUGIN_REF), timeout=12)
    if hashlib.sha256(body).hexdigest() != RF2_PLUGIN_SHA256:
        raise RuntimeError("Скачанный файл плагина не прошёл проверку.")
    with tempfile.TemporaryDirectory() as folder:
        source = os.path.join(folder, RF2_DLL)
        with open(source, "wb") as file:
            file.write(body)
        return rf2_setup(root, source)


def rf2_setup(root, src=""):
    """Полная настройка: dll на месте (из файла src, если её нет) + плагин включён в JSON. Возвращает текст итога."""
    rf2_require_closed()
    dll_path = os.path.join(root, "Bin64", "Plugins", RF2_DLL)
    lines = []
    if not os.path.isfile(dll_path):
        if not src:
            raise RuntimeError("Нет файла плагина.")
        rf2_install_from(src, dll_path)
        lines.append("Плагин скопирован в Bin64\\Plugins.")
    else:
        lines.append("Файл плагина уже на месте.")
    rf2_enable_json(root)
    lines.append("В CustomPluginVariables.JSON плагин включён (Enabled = 1).")
    return "\n".join(lines)


def safe_rel(p):
    """Путь из списка обновления: только внутри папки программы, только свои файлы."""
    p = str(p).replace("\\", "/").strip()
    parts = p.split("/")
    if (not p or p.startswith("/") or ":" in p or ".." in parts or len(parts) > 2 or "" in parts
            or parts[0] in UPDATE_BLOCK or (p != "yassno-map-rust.exe" and not p.lower().endswith(UPDATE_EXT))):
        return None
    return p


def check_online_update():
    """Возвращает (сведения, ошибка). Берёт version.json из репозитория."""
    try:
        ref = head_sha()
        data = json.loads(http_get(raw_url("version.json", ref) + "?t=%d" % time.time(), 15).decode("utf-8"))
        ver = str(data["version"])
        files = [f for f in (safe_rel(x) for x in data.get("files", [])) if f]
        if not ver_tuple(ver) or "yassno_overlay.py" not in files or "yassno_launcher.py" not in files:
            return None, "в version.json нет нужных файлов"
    except Exception as e:
        return None, str(e)
    return {"version": ver, "notes": str(data.get("notes", ""))[:700], "files": files, "ref": ref,
            "newer": ver_tuple(ver) > ver_tuple(APP_VERSION) and not ETS2_TEST_BUILD}, None


def prune_backups(keep=3):
    """Оставляет только последние keep папок backup (по имени — это дата и время); возвращает, сколько удалено."""
    removed = 0
    try:
        dirs = sorted(d for d in os.listdir(BACKUP_DIR) if os.path.isdir(os.path.join(BACKUP_DIR, d)))
    except OSError:
        return 0
    for d in dirs[:-keep] if keep > 0 else []:
        try:
            shutil.rmtree(os.path.join(BACKUP_DIR, d))
            removed += 1
        except OSError:
            pass
    return removed


def apply_online_update(info, progress=None):
    """Скачивает все файлы, проверяет, сохраняет копию старых в backup и заменяет. Возвращает текст ошибки или None."""
    got = {}
    try:
        total = len(info["files"])
        for n, rel in enumerate(info["files"]):
            if progress:
                progress(n, total)
            body = http_get(raw_url(rel, info.get("ref")) + "?t=%d" % time.time())
            if not body:
                return f"пустой файл {rel}"
            if rel.endswith(".py"):
                compile(body, rel, "exec")                       # битый файл не ставим
            got[rel] = body
    except Exception as e:
        return f"{e}"
    if progress:
        progress(total, total)
    try:
        bdir = os.path.join(BACKUP_DIR, time.strftime("%Y%m%d-%H%M%S"))
        os.makedirs(bdir, exist_ok=True)
        for name in UPDATE_FILES:
            src = os.path.join(HERE, name)
            if os.path.isfile(src):
                shutil.copyfile(src, os.path.join(bdir, name))
        for rel, body in got.items():
            dst = os.path.join(HERE, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst + ".new", "wb") as f:
                f.write(body)
            os.replace(dst + ".new", dst)
    except OSError as e:
        return f"{e}"
    prune_backups()                                          # старые копии не копятся (раньше папка росла до сотен МБ)
    return None

HOTKEYS = [("lock", "Режим перемещения окон"), ("reset", "Вернуть окна на экран"), ("quit", "Выйти из оверлея"),
           ("hide", "Спрятать / показать оверлей"), ("tim", "Вид тайминга"), ("map", "Вид карты"),
           ("delta", "Вид дельты"), ("tyres", "Вид шин")]
HOTKEY_DEFAULTS = {"lock": "Ctrl+Shift+L", "reset": "Ctrl+Shift+R", "quit": "Ctrl+Shift+Q", "hide": "Ctrl+Shift+H",
                   "tim": "Ctrl+Shift+T", "map": "Ctrl+Shift+M", "delta": "Ctrl+Shift+D", "tyres": "Ctrl+Shift+Y"}
HK_MODS = ["Ctrl+Shift", "Ctrl+Alt", "Alt+Shift", "Ctrl", "Alt"]
HK_KEYS = [chr(c) for c in range(65, 91)] + [str(i) for i in range(10)] + [f"F{i}" for i in range(1, 13)]
# колонки таблицы: ключ, название, ширина в предпросмотре
STAND_COLS = [("delta", "Позиции ▲▼ (изменение места)", 14), ("logo", "Логотип марки", 18), ("tyre", "Шины", 22),
              ("ahead", "Отставание от передней", 50), ("lead", "Отставание от лидера", 50), ("best", "Лучший круг", 64),
              ("last", "Последний круг", 64), ("fuel", "Топливо", 36), ("ve", "Энергия", 76), ("status", "Статус", 44),
              ("irat", "iRating и лицензия (iRacing)", 124)]
PED_PARTS = [("gear", "Передача"), ("speed", "Скорость"), ("wheel", "Руль"),
             ("graph", "График газа и тормоза"), ("bars", "Столбики педалей")]
REL_COLS = [("pos", "Позиция"), ("num", "Номер"), ("tag", "Метка PIT"), ("irat", "iRating и лицензия (iRacing)")]
WX_CARDS = [("track", "Температура трассы"), ("air", "Температура воздуха"), ("wet", "Влажность трассы"), ("rain", "Осадки")]
OP_DEFAULT = {"standings": 0.94, "relative": 0.94, "pedals": 0.94, "trackmap": 0.6, "radar": 1.0,
              "weather": 0.94, "lights": 1.0, "limiter": 1.0, "fuel": 0.94, "delta": 0.94, "alerts": 1.0,
              "tyres": 0.94, "pitplan": 0.94, "gaps": 0.94, "engine": 0.94, "sesstime": 0.94, "clock": 0.94, "speedo": 0.94, "laplog": 0.94, "micro": 0.94, "bestlap": 1.0}
SCALE_KEYS = {"standings": "scale_standings", "relative": "scale_relative", "pedals": "scale_pedals", "weather": "scale_weather", "lights": "scale_lights",
              "limiter": "scale_limiter", "trackmap": "map_scale", "radar": "radar_scale", "fuel": "fuel_scale",
              "delta": "scale_delta", "alerts": "scale_alerts", "tyres": "scale_tyres", "pitplan": "scale_pitplan", "gaps": "scale_gaps", "engine": "scale_engine", "sesstime": "scale_sesstime", "clock": "scale_clock", "speedo": "scale_speedo", "laplog": "scale_laplog", "micro": "scale_micro", "bestlap": "scale_bestlap"}
SCALE_DEFAULT = {"scale_standings": 1.0, "scale_relative": 1.0, "scale_pedals": 1.0, "scale_weather": 1.0, "scale_lights": 1.0, "scale_limiter": 1.0,
                 "map_scale": 1.0, "radar_scale": 1.0, "fuel_scale": 0.8, "scale_delta": 1.0, "scale_alerts": 1.0,
                 "scale_tyres": 1.0, "scale_pitplan": 1.0, "scale_gaps": 1.0, "scale_engine": 1.0, "scale_sesstime": 1.0, "scale_clock": 1.0, "scale_speedo": 1.0, "scale_laplog": 1.0, "scale_micro": 1.0, "scale_bestlap": 1.0}
DEFAULTS = {**{k: True for k, _ in ELEMENTS}, "font": 13, "family": "", "rows": 12,
            "hide_garage": True, "class_only": False, **SCALE_DEFAULT, **{"op_" + k: v for k, v in OP_DEFAULT.items()},
            "radar_range": 40, "fuel_reserve": 0.0, "ve_reserve": 0.0, "fuel_pit_laps": 1.0, "fuel_avg": 5,
            "rel_ahead": 3, "rel_behind": 3, "ped_seconds": 8, "shift_start": 82.0, "shift_flash": 98.0, "speed_mph": False,
            "map_wind": True, "map_dot": 10, "map_pdot": 14, "map_mirror": False, "map_rot": 0,
            "radar_arcs": True, "radar_fade": True, "lights_hold": 4,
            "map_nums": True, "map_pit": True, "map_turns": True, "map_sectors": True, "fuel_ve": True,
            "app_racelab": False, "app_simhub": False, "app_crewchief": False, "app_tradingpaints": False, "stats": True,
            "stand_mode": "table", "ticker_w": 1000, "ticker_speed": 70, "map_mode": "full", "map_renderer": "python", "map_radius": 500,
            "map_headup": True, "delta_ref": "best", "delta_range": 1.0, "delta_view": "full", "delta_theme": "full", "delta_show_session": True, "delta_show_mine": True, "delta_show_pred": True, "tyres_view": "table", "layout_mode": "off", "wheel_style": "round"}
DEFAULTS.update({"panel_renderer": "rust", "map_ir_svg": True, "weather_view": "cards", "map_style": "classic", "map_one_color": False, "map_bg": True,
                 **{"hg_" + k: True for k, _ in ELEMENTS if k not in ("standings", "shiftlight")}})
DEFAULTS.update({"tyres": False, "pitplan": False, "gaps": False, "engine": False, "engine_view": "table", "delta_sec_bar": True,
                 "sesstime": False, "clock": False, "speedo": False, "laplog": False, "micro": False, "bestlap": False, "bestlap_hold": 6, "bestlap_class": False, "bestlap_plate": False, "micro_n": 20, "laplog_count": 5, "laplog_best": True, "laplog_delta": True, "laplog_temp": True,
                 "laplog_ref": "prev", "laplog_newest": True, "laplog_record": True, "speedo_view": "arc", "speedo_max": 340, "clock_seconds": True, "st_session": True, "st_timer": True, "st_clock": True, "st_poscol": True, "st_battle": True, "st_pitinfo": True, "st_radio": True,
                 "win_style": "classic", "theme_mode": "dark", "opacity_mode": "background", "op_all": 0.94, "lmu_menu_hide": True})        # эти панели по умолчанию выключены
POS_KEYS = ["x", "y", "rel_x", "rel_y", "ped_x", "ped_y", "map_x", "map_y", "radar_x", "radar_y",
            "wx_x", "wx_y", "lights_x", "lights_y", "lim_x", "lim_y", "fuel_x", "fuel_y",
            "delta_x", "delta_y", "alerts_x", "alerts_y", "tyres_x", "tyres_y", "pitplan_x", "pitplan_y", "gaps_x", "gaps_y", "engine_x", "engine_y", "sesstime_x", "sesstime_y", "clock_x", "clock_y", "speedo_x", "speedo_y", "laplog_x", "laplog_y", "micro_x", "micro_y", "bestlap_x", "bestlap_y"]
RADAR_RANGES = [15, 20, 30, 40, 60, 80, 120]
RESERVES = ["0", "0.5", "1", "2"]

UI_THEMES = {
    # 2.12: новая палитра — фон темнее и холоднее, меньше контраста у рамок, один акцент (цвет игры)
    "dark": dict(BG="#0b0d12", PANEL="#12151c", FIELD="#1d222d", FG="#eceef2", DIM="#9aa3b2", ACCENT="#f2b705",
                 BORDER="#1f2430", ACTIVE="#181c25", ACCENT_HI="#ffd24a", OFF="#2c3240", KNOB_OFF="#9aa3b2",
                 TILE_TEXT="#ffffff", ACCENT_FG="#111111"),
    "light": dict(BG="#f4f6f9", PANEL="#e9edf2", FIELD="#ffffff", FG="#12151c", DIM="#5b6474", ACCENT="#e0a100",
                  BORDER="#d6dce5", ACTIVE="#dfe4eb", ACCENT_HI="#f2b705", OFF="#c5ccd6", KNOB_OFF="#ffffff",
                  TILE_TEXT="#ffffff", ACCENT_FG="#111111"),
}
UI_THEMES.update({
    "pitwall": dict(BG="#101619", PANEL="#192328", FIELD="#202a2f", FG="#eef2ee", DIM="#9eafb4",
                    ACCENT="#d5fa71", BORDER="#2d3a40", ACTIVE="#28382d", ACCENT_HI="#e4ff9a",
                    OFF="#36454b", KNOB_OFF="#9eafb4", TILE_TEXT="#ffffff", ACCENT_FG="#101619"),
    "midnight": dict(BG="#101524", PANEL="#192236", FIELD="#232e46", FG="#f0f4ff", DIM="#aab9d3",
                     ACCENT="#9acaff", BORDER="#364969", ACTIVE="#283a55", ACCENT_HI="#b9dcff",
                     OFF="#394967", KNOB_OFF="#aab9d3", TILE_TEXT="#ffffff", ACCENT_FG="#101524"),
    "copper": dict(BG="#1b1514", PANEL="#2a211e", FIELD="#372b27", FG="#fff0e7", DIM="#cbb0a2",
                   ACCENT="#ffac7e", BORDER="#513c34", ACTIVE="#493128", ACCENT_HI="#ffc7a6",
                   OFF="#503d36", KNOB_OFF="#cbb0a2", TILE_TEXT="#ffffff", ACCENT_FG="#1b1514"),
})
UI_BG = UI_PANEL = UI_FIELD = UI_FG = UI_DIM = UI_ACCENT = UI_BORDER = UI_ACTIVE = UI_ACCENT_HI = ""
UI_OFF = UI_KNOB_OFF = UI_ACCENT_FG = ""
UI_GREEN, UI_GREEN_DK = "#2ee26d", "#1f9d4f"
UI_THEME_NAME = "dark"


def set_ui_theme(name):
    """Переключает палитру интерфейса лаунчера (глобальные цвета UI_*)."""
    global UI_BG, UI_PANEL, UI_FIELD, UI_FG, UI_DIM, UI_ACCENT, UI_BORDER, UI_ACTIVE, UI_ACCENT_HI, UI_OFF
    global UI_KNOB_OFF, UI_ACCENT_FG, UI_THEME_NAME
    if name == "system":
        name = system_theme()
    pal = UI_THEMES.get(name, UI_THEMES["dark"])
    UI_THEME_NAME = name if name in UI_THEMES else "dark"
    UI_BG, UI_PANEL, UI_FIELD, UI_FG, UI_DIM, UI_ACCENT = (pal[k] for k in ("BG", "PANEL", "FIELD", "FG", "DIM", "ACCENT"))
    UI_BORDER, UI_ACTIVE, UI_ACCENT_HI, UI_OFF = pal["BORDER"], pal["ACTIVE"], pal["ACCENT_HI"], pal["OFF"]
    UI_KNOB_OFF, UI_ACCENT_FG = pal["KNOB_OFF"], pal["ACCENT_FG"]


def system_theme():
    """Тема Windows: светлая или тёмная (по умолчанию тёмная)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
    except (ImportError, OSError):
        return "dark"


set_ui_theme("dark")
MOCK_BG = "#1d2431"                                     # «экран игры» в предпросмотре


# ---------------------------------------------------------------------------
# профили и настройки лаунчера
# ---------------------------------------------------------------------------
def profile_path(game):
    return os.path.join(PROFILES, f"{game}.json")


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_settings(game):
    data = read_json(profile_path(game))
    st = {k: data.get(k, v) for k, v in DEFAULTS.items()}
    if data.get("opacity_mode") not in ("background", "window"):
        st["opacity_mode"] = "background" if data.get("op_bg_only", True) else "window"
    if "layout_mode" not in data and data.get("session_layouts"):
        st["layout_mode"] = "session"                      # профиль со старой галочкой «по сессиям»
    hide = data.get("hide_cols", [])
    st["hide_cols"] = [k for k in hide if k in dict((a, b) for a, b, _ in STAND_COLS)] if isinstance(hide, list) else []
    for key, valid in (("rel_hide", REL_COLS), ("wx_hide", WX_CARDS), ("ped_hide", PED_PARTS)):
        got = data.get(key, [])
        st[key] = [k for k in got if k in dict(valid)] if isinstance(got, list) else []
    if "op_standings" not in data and isinstance(data.get("alpha"), (int, float)):
        for k in OP_DEFAULT:                              # профиль со старой общей прозрачностью
            if k in ("standings", "relative", "pedals", "trackmap", "weather", "fuel"):
                st["op_" + k] = float(data["alpha"])
    theme = dict(THEME_DEFAULT)
    if isinstance(data.get("theme"), dict):
        theme.update({k: v for k, v in data["theme"].items() if k in THEME_DEFAULT and isinstance(v, str)})
    st["theme"] = theme
    if game == "lmu":
        st["lights"] = False                               # в LMU стартовые огни рисует сама игра
    return st


def save_settings(game, st):
    """Записываем настройки в профиль, не трогая положение окон, которое хранит сам оверлей."""
    data = read_json(profile_path(game))
    # раскладки (по сессиям или классам) при запуске перекрывают общие настройки — переносим в них то, что вы изменили здесь
    lays = data.get("layouts")
    if isinstance(lays, dict) and lays:
        always = [k for k, _ in ELEMENTS] + ["stand_mode", "map_mode", "delta_view", "delta_theme", "tyres_view", "engine_view", "speedo_view"]
        for k in always + list(SCALE_DEFAULT):
            if k in st and data.get(k) != st[k]:
                for lay in lays.values():
                    if isinstance(lay, dict) and (k in always or k in lay):
                        lay[k] = st[k]
    data.update({k: v for k, v in st.items() if k != "theme"})
    if "opacity_mode" in st:
        for key in ("op_bg_only", "true_alpha", "text_outline"):
            data.pop(key, None)
    data["alpha"] = st.get("op_standings", 0.94)
    data["theme"] = dict(st["theme"])
    data["ver"] = CFG_VERSION
    data["locked"] = data.get("locked", True)
    write_json(profile_path(game), data)



def reset_positions(game):
    data = read_json(profile_path(game))
    for k in POS_KEYS:
        data.pop(k, None)
    data.pop("screen_layouts", None)                  # раскладки по мониторам тоже сбрасываются
    data.pop("screen_last", None)
    data["ver"] = CFG_VERSION
    write_json(profile_path(game), data)


def saved_driver_tags(game):
    raw = read_json(profile_path(game)).get("driver_tags")
    if not isinstance(raw, dict):
        return {}
    return {key: entry for key, entry in raw.items() if isinstance(entry, dict)
            and isinstance(entry.get("name"), str) and isinstance(entry.get("tag"), str)}


def session_tag_drivers(game):
    path = os.path.splitext(profile_path(game))[0] + ".state"
    state = read_json(path)
    ts = state.get("ts")
    if not state.get("connected") or not isinstance(ts, (int, float)) or abs(time.time() - ts) > 5:
        return []
    drivers = state.get("drivers")
    return [entry for entry in drivers if isinstance(entry, dict) and isinstance(entry.get("id"), str)
            and isinstance(entry.get("name"), str)] if isinstance(drivers, list) else []


def archived_tag_drivers(session):
    results = session.get("results")
    results = results if isinstance(results, list) else []
    drivers = session.get("drivers")
    drivers = drivers if isinstance(drivers, dict) else {}
    rows = {str(r.get("key", i)): r for i, r in enumerate(results) if isinstance(r, dict)}
    for key, driver in drivers.items():
        if isinstance(driver, dict):
            rows[key] = {**rows.get(key, {}), **driver}
    entries, seen, ambiguous = {}, {}, set()
    for row in rows.values():
        key, name = driver_identity(row.get("driver"), row.get("driver_id"))
        if not key or row.get("cls") == "PACE":
            continue
        name_key, _ = driver_identity(name)
        seen[name_key] = seen.get(name_key, 0) + 1
        if not key.startswith("id:"):
            ambiguous.add(name_key)
        entries[key] = {"id": key, "name": name, "number": row.get("number", "")}
    return [entry for key, entry in entries.items() if key not in ambiguous or seen[key] == 1]


def default_launcher():
    return {"autostart": True, "close_with_game": True, "theme": "dark", "lang": "ru", "win_start": False,
            "start_min": False, "min_tray": False, "close_tray": False, "stop_on_exit": False, "poll_sec": 2.5,
            "apps_close": True, "launch_with_game": True, "telemetry": True, "i2_path": "", "tel_strips": [],
            "auto_update": True, "shortcut_asked": False, "last_view": "", "intro_anim": True, "ui_anim": True, "accent_by_game": True, "shadows": True, "pv_bg": "dark", "perf_log": False, "rf2_dir": ""}


def load_launcher():
    d = read_json(LAUNCHER_CFG)
    procs = d.get("procs", {}) if isinstance(d.get("procs"), dict) else {}
    cfg = default_launcher()
    for k, dv in list(cfg.items()):
        if k in d and isinstance(d[k], type(dv)) or (k == "poll_sec" and isinstance(d.get(k), (int, float))):
            cfg[k] = d[k]
    if cfg["theme"] != "system" and cfg["theme"] not in UI_THEMES:
        cfg["theme"] = "dark"
    if cfg["lang"] not in ("ru", "en"):
        cfg["lang"] = "ru"
    cfg["win_start"] = bool(cfg["win_start"]) or win_start_enabled()
    cfg["procs"] = {g: str(procs.get(g, DEFAULT_PROCS[g])) for g in GAMES}
    cfg["last_game"] = d.get("last_game") if d.get("last_game") in GAMES else next(iter(GAMES))
    gp, ap = d.get("game_paths", {}), d.get("app_paths", {})
    cfg["game_paths"] = {g: str(gp.get(g, "")) if isinstance(gp, dict) else "" for g in GAMES}
    cfg["app_paths"] = {k: str(ap.get(k, "")) if isinstance(ap, dict) else "" for k, _ in COMPANIONS}
    cfg["custom_apps"] = []
    for it in d.get("custom_apps", []) if isinstance(d.get("custom_apps"), list) else []:
        if isinstance(it, dict) and str(it.get("path", "")).strip():
            games = [g for g in it.get("games", []) if g in GAMES] if isinstance(it.get("games"), list) else []
            cfg["custom_apps"].append({"id": str(it.get("id") or "c_" + uuid.uuid4().hex[:8]),
                                       "name": str(it.get("name") or os.path.splitext(os.path.basename(str(it["path"])))[0]),
                                       "path": str(it["path"]), "games": games})
    return cfg


# ---------------------------------------------------------------------------
# определение запущенной игры (только по имени процесса)
# ---------------------------------------------------------------------------
def process_names(strict=False):
    """Имена запущенных процессов (в нижнем регистре). Только Windows."""
    if os.name != "nt":
        return set()
    try:
        result = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, timeout=8,
                                creationflags=NO_WINDOW, check=True)
        out = result.stdout.decode("latin-1", "ignore")
    except (OSError, subprocess.SubprocessError):
        if strict:
            raise
        return set()
    names = set()
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('"'):
            names.add(line[1:].split('"')[0].lower())
    if strict and not names:
        raise OSError("tasklist не вернул список процессов")
    return names


def detect_game(procs):
    """('lmu' | 'rf2' | None, имя найденного процесса)."""
    names = process_names(strict=True)
    for game in ("lmu", "rf2", "iracing"):
        wanted = [p.strip().lower() for p in procs.get(game, "").split(",") if p.strip()]
        for w in wanted:
            if w in names:
                return game, w
    return None, ""


def similar_processes():
    keys = ("lmu", "mans", "rfactor", "rf2", "iracing")
    return sorted(n for n in process_names() if any(k in n for k in keys))


# ---------------------------------------------------------------------------
# запуск оверлея
# ---------------------------------------------------------------------------
def send_cmd(game, text):
    """Передаёт команду работающему оверлею (lock / unlock / toggle) через файл рядом с профилем."""
    path = os.path.splitext(profile_path(game))[0] + ".cmd"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return True
    except OSError:
        return False


def read_locked(game):
    """True — окна закреплены, False — режим перемещения, None — оверлей ещё не сообщил."""
    d = read_json(os.path.splitext(profile_path(game))[0] + ".state")
    return d.get("locked") if isinstance(d.get("locked"), bool) else None


def telemetry_status(game):
    """Статус связи из файла оверлея. Старые версии могли не писать отметку времени."""
    path = os.path.join(HERE, "yassno_ets2.state") if game == "ets2" else os.path.splitext(profile_path(game))[0] + ".state"
    state = read_json(path)
    stamp = state.get("ts")
    if type(stamp) in (int, float) and time.time() - stamp > 6:
        return "stale"
    if state.get("connected") is True:
        return "live"
    if state.get("connected") is False:
        return "waiting"
    return "unknown"


def pid_alive(pid):
    """Жив ли процесс с таким pid."""
    try:
        if os.name == "nt":
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))       # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return bool(ok) and code.value == 259                                  # STILL_ACTIVE
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def kill_pid(pid):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], creationflags=NO_WINDOW, capture_output=True, timeout=5)
        else:
            os.kill(int(pid), 15)
    except Exception:
        pass


class Runner:
    def __init__(self):
        self.proc = None
        self.game = None
        self.auto = False
        self.mode = ""                                 # "", "demo", "unlock"
        self._log = None
        self.on_start = None                           # вызывается после запуска оверлея: (game, mode, auto)
        self.on_stop = None                            # вызывается, когда оверлей остановлен совсем (не при перезапуске)

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def exited_normally(self):
        return self.proc is not None and self.proc.poll() == 0

    def stray_pids(self):
        """pid оверлеев, оставшихся от прошлого экземпляра лаунчера (по state-файлам профилей), кроме нашего процесса."""
        out = []
        for g in GAMES:
            d = read_json(os.path.splitext(profile_path(g))[0] + ".state")
            try:
                pid = int(d.get("pid", 0))
                fresh = time.time() - float(d.get("ts", 0)) < 30        # state обновляется часто; старый — pid мог достаться чужому процессу
            except (TypeError, ValueError):
                continue
            if pid > 0 and fresh and pid != os.getpid() and not (self.proc is not None and pid == self.proc.pid) and pid_alive(pid):
                out.append(pid)
        return out

    def kill_strays(self):
        pids = self.stray_pids()
        for pid in pids:
            kill_pid(pid)
        for pid in pids:
            for _ in range(30):
                if not pid_alive(pid):
                    break
                time.sleep(0.1)
        return bool(pids)

    def start(self, game, mode="", auto=False):
        self.stop(final=False)
        if not os.path.isfile(profile_path(game)):
            save_settings(game, load_settings(game))
        exe = sys.executable or "python"
        if exe.lower().endswith("python.exe"):
            w = exe[:-10] + "pythonw.exe"
            exe = w if os.path.isfile(w) else exe
        cmd = [exe, "-u", OVERLAY, "--game", game, "--config", profile_path(game)]
        if mode == "demo":
            cmd.append("--demo")
        elif mode == "unlock":
            cmd.append("--unlock")
        if read_json(LAUNCHER_CFG).get("perf_log"):
            cmd.append("--profile")                      # замер времени кадра по окнам -> logs/perf-<игра>.log
        for ext in (".cmd", ".state"):
            try:
                os.remove(os.path.splitext(profile_path(game))[0] + ext)
            except OSError:
                pass
        os.makedirs(LOGS, exist_ok=True)
        self._log = open(os.path.join(LOGS, f"overlay-{game}.log"), "w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, cwd=HERE, stdin=subprocess.DEVNULL, stdout=self._log,
                                     stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.game, self.auto, self.mode = game, auto, mode
        if self.on_start and mode != "demo":
            self.on_start(game, mode, auto)

    def stop(self, final=True):
        was = self.running()
        if self.kill_strays():                           # оверлей, оставшийся после перезапуска лаунчера: иначе окон станет два
            was = True
        if was and self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()
        self.proc = None
        if self._log:
            try:
                self._log.close()
            except OSError:
                pass
            self._log = None
        self.mode = ""
        if final and was and self.on_stop:
            self.on_stop()


# ---------------------------------------------------------------------------
# сопутствующие программы (RaceLab, SimHub, Crew Chief) и запуск игр
# ---------------------------------------------------------------------------
def app_candidates(key):
    """Где обычно лежат программы; первый существующий путь берём по умолчанию."""
    pf = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    local = os.environ.get("LOCALAPPDATA", "")
    out = []
    if key == "simhub":
        out += [os.path.join(b, "SimHub", "SimHubWPF.exe") for b in pf]
    elif key == "crewchief":
        out += [os.path.join(b, "Britton IT Ltd", "CrewChiefV4", "CrewChiefV4.exe") for b in pf]
        out += [os.path.join(b, "CrewChiefV4", "CrewChiefV4.exe") for b in pf]
        out += [os.path.join(local, "CrewChiefV4", "CrewChiefV4.exe")] if local else []
    elif key == "tradingpaints":
        for base in ([local] if local else []) + pf:
            for folder in (("Rhinode LLC", "Trading Paints"), ("Trading Paints",), ("TradingPaints",),
                           ("Programs", "Trading Paints"), ("Programs", "TradingPaints")):
                d = os.path.join(base, *folder)
                out.append(os.path.join(d, "Trading Paints.exe"))
                try:                                           # на случай другого имени exe-файла
                    out += [os.path.join(d, f) for f in sorted(os.listdir(d))
                            if f.lower().endswith(".exe") and "trading" in f.lower() and "unins" not in f.lower()]
                except OSError:
                    pass
    elif key == "racelab":
        for base in ([local] if local else []) + pf:
            out += [os.path.join(base, "RaceLabApps", "RacelabApps.exe"),           # установка Squirrel: %LOCALAPPDATA%\racelabapps
                    os.path.join(base, "Programs", "RaceLab", "RaceLab.exe"), os.path.join(base, "RaceLab", "RaceLab.exe"),
                    os.path.join(base, "RaceLabApps", "RaceLab.exe"), os.path.join(base, "Programs", "racelab", "RaceLab.exe")]
    return out


def resolve_app(key, cfg):
    """Путь к программе: заданный вручную или найденный в обычных местах (пустая строка — не найдена)."""
    if key.startswith("c_"):
        it = next((c for c in cfg.get("custom_apps", []) if c["id"] == key), None)
        path = (it["path"] if it else "").strip().strip('"')
        return path if path and os.path.exists(path) else ""
    manual = (cfg.get("app_paths", {}).get(key) or "").strip().strip('"')
    if manual:
        return manual if os.path.exists(manual) else ""
    for c in app_candidates(key):
        if os.path.isfile(c):
            return c
    return ""


def spawn(path):
    """Запускает программу отдельно от лаунчера. Возвращает Popen или None (для ярлыков и т.п.)."""
    low = path.lower()
    if low.endswith((".lnk", ".url")) and hasattr(os, "startfile"):
        os.startfile(path)
        return None
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen([path], cwd=os.path.dirname(path) or None, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)


class Companions:
    """Запускает выбранные программы вместе с оверлеем и закрывает только те, что запустил сам."""

    def __init__(self):
        self.procs = {}

    def start(self, keys, cfg):
        """Возвращает список сообщений о том, что не удалось запустить."""
        problems = []
        if not keys:
            return problems
        running = process_names()
        for key in keys:
            name = dict(COMPANIONS).get(key) or next((c["name"] for c in cfg.get("custom_apps", []) if c["id"] == key), key)
            path = resolve_app(key, cfg)
            if not path:
                problems.append(f"{name}: не найден (проверьте путь на странице «Доп. программы»)")
                continue
            if os.path.basename(path).lower() in running:
                continue                                         # уже запущена — не трогаем
            try:
                p = spawn(path)
                if p is not None:
                    self.procs[key] = p
            except OSError as e:
                problems.append(f"{name}: {e}")
        return problems

    def stop(self):
        for key, p in list(self.procs.items()):
            try:
                if p.poll() is None:
                    p.terminate()
            except OSError:
                pass
        self.procs.clear()


def start_game_cmd(game, cfg):
    """Запускает игру: по заданному пути или через Steam. Возвращает текст ошибки или пустую строку."""
    path = (cfg.get("game_paths", {}).get(game) or "").strip().strip('"')
    try:
        if path:
            if not os.path.exists(path):
                return f"Не найден файл игры: {path}"
            if path.lower().endswith((".lnk", ".url", ".bat", ".cmd")) and hasattr(os, "startfile"):
                os.startfile(path)
            else:
                spawn(path)
            return ""
        if hasattr(os, "startfile"):
            os.startfile(f"steam://rungameid/{STEAM_IDS[game]}")
            return ""
        return "Запуск через Steam работает только в Windows."
    except OSError as e:
        return str(e)


# ---------------------------------------------------------------------------
# стиль
# ---------------------------------------------------------------------------
def setup_style(root):
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    root.configure(bg=UI_BG)
    st.configure(".", background=UI_BG, foreground=UI_FG, fieldbackground=UI_FIELD, bordercolor=UI_BORDER,
                 lightcolor=UI_PANEL, darkcolor=UI_PANEL, troughcolor=UI_FIELD, focuscolor=UI_BG)
    st.configure("TFrame", background=UI_BG)
    st.configure("TLabel", background=UI_BG, foreground=UI_FG)
    st.configure("Dim.TLabel", foreground=UI_DIM)
    st.configure("Head.TLabel", font=("Segoe UI Semibold", 11))
    st.configure("Title.TLabel", font=("Segoe UI Semibold", 20))
    st.configure("TLabelframe", background=UI_BG, bordercolor=UI_BORDER)
    st.configure("TLabelframe.Label", background=UI_BG, foreground=UI_ACCENT, font=("Segoe UI Semibold", 10))
    st.configure("TCheckbutton", background=UI_BG, foreground=UI_FG)
    st.map("TCheckbutton", background=[("active", UI_BG)])
    st.configure("TButton", background=UI_PANEL, foreground=UI_FG, padding=(14, 7), borderwidth=1, bordercolor=UI_BORDER,
                 lightcolor=UI_PANEL, darkcolor=UI_PANEL, focuscolor=UI_PANEL)
    st.map("TButton", background=[("active", UI_ACTIVE)], lightcolor=[("active", UI_ACTIVE)], darkcolor=[("active", UI_ACTIVE)])
    st.configure("TMenubutton", background=UI_PANEL, foreground=UI_FG, padding=(13, 7), borderwidth=1, arrowcolor=UI_FG)
    st.map("TMenubutton", background=[("active", UI_ACTIVE)])
    for sb in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):            # 2.14: тихие полосы прокрутки
        st.configure(sb, background=UI_FIELD, troughcolor=UI_PANEL, bordercolor=UI_PANEL, lightcolor=UI_FIELD,
                     darkcolor=UI_FIELD, arrowcolor=UI_DIM, gripcount=0)
        st.map(sb, background=[("active", UI_OFF), ("pressed", UI_OFF)], lightcolor=[("active", UI_OFF)], darkcolor=[("active", UI_OFF)])
    st.configure("TNotebook", background=UI_BG, borderwidth=0)
    st.configure("TNotebook.Tab", background=UI_PANEL, foreground=UI_DIM, padding=(18, 8), font=("Segoe UI Semibold", 10))
    st.map("TNotebook.Tab", background=[("selected", UI_FIELD)], foreground=[("selected", UI_FG)])
    st.configure("TCombobox", fieldbackground=UI_FIELD, background=UI_PANEL, foreground=UI_FG, arrowcolor=UI_FG)
    st.map("TCombobox", fieldbackground=[("readonly", UI_FIELD)], foreground=[("readonly", UI_FG)])
    st.configure("TSpinbox", fieldbackground=UI_FIELD, background=UI_PANEL, foreground=UI_FG, arrowcolor=UI_FG)
    st.configure("TEntry", fieldbackground=UI_FIELD, foreground=UI_FG)
    st.configure("Ghost.TButton", background=UI_BG, foreground=UI_FG, bordercolor=UI_BORDER, lightcolor=UI_BG, darkcolor=UI_BG,
                 padding=(14, 7))                                                  # 2.13: второстепенные действия внизу
    st.map("Ghost.TButton", background=[("active", UI_ACTIVE)], lightcolor=[("active", UI_ACTIVE)], darkcolor=[("active", UI_ACTIVE)])
    st.configure("Ghost.TMenubutton", background=UI_BG, foreground=UI_FG, bordercolor=UI_BORDER, lightcolor=UI_BG, darkcolor=UI_BG,
                 padding=(12, 7), arrowcolor=UI_DIM)
    st.map("Ghost.TMenubutton", background=[("active", UI_ACTIVE)])
    st.configure("Mini.TButton", padding=(8, 3), font=("Segoe UI", 9))                 # ряд маленьких кнопок под предпросмотром
    st.configure("Saved.TButton", background=UI_GREEN_DK, foreground="#ffffff")        # «Сохранено ✓» на секунду после сохранения
    st.map("Saved.TButton", background=[("active", UI_GREEN_DK)])
    st.configure("Active.TButton", background=UI_GREEN_DK, foreground="#ffffff", font=("Segoe UI Semibold", 10))
    st.map("Active.TButton", background=[("active", UI_GREEN)])
    st.configure("Treeview", background=UI_FIELD, fieldbackground=UI_FIELD, foreground=UI_FG, rowheight=26, borderwidth=0)
    st.configure("Treeview.Heading", background=UI_PANEL, foreground=UI_FG, font=("Segoe UI Semibold", 9), relief="flat")
    st.map("Treeview.Heading", background=[("active", UI_ACTIVE)])
    for opt, val in (("background", UI_FIELD), ("foreground", UI_FG), ("selectBackground", UI_ACCENT),
                     ("selectForeground", UI_ACCENT_FG)):
        root.option_add("*TCombobox*Listbox." + opt, val)
    style_accent(st)


def style_accent(st):
    """Часть стилей ttk, которая зависит от акцентного цвета: вызывается и при плавной смене акцента под игру."""
    st.configure("TLabelframe.Label", foreground=UI_ACCENT)
    st.configure("Accent.TButton", background=UI_ACCENT, foreground=UI_ACCENT_FG, font=("Segoe UI Semibold", 10),
                 bordercolor=UI_ACCENT, lightcolor=UI_ACCENT, darkcolor=UI_ACCENT)
    st.map("Accent.TButton", background=[("active", UI_ACCENT_HI)], bordercolor=[("active", UI_ACCENT_HI)],
           lightcolor=[("active", UI_ACCENT_HI)], darkcolor=[("active", UI_ACCENT_HI)])
    st.configure("Launch.TButton", background=UI_ACCENT, foreground=UI_ACCENT_FG, font=("Segoe UI Semibold", 11),
                 padding=(18, 8), bordercolor=UI_ACCENT, lightcolor=UI_ACCENT, darkcolor=UI_ACCENT)
    st.map("Launch.TButton", background=[("active", UI_ACCENT_HI)], bordercolor=[("active", UI_ACCENT_HI)],
           lightcolor=[("active", UI_ACCENT_HI)], darkcolor=[("active", UI_ACCENT_HI)])
    st.configure("Horizontal.TScale", background=UI_ACCENT, troughcolor=UI_OFF, bordercolor=UI_BG,
                 lightcolor=UI_ACCENT, darkcolor=UI_ACCENT)
    st.map("Horizontal.TScale", background=[("active", UI_ACCENT_HI)])
    st.configure("MiniSel.TButton", padding=(8, 3), font=("Segoe UI Semibold", 9), background=UI_ACCENT, foreground=UI_ACCENT_FG)
    st.map("MiniSel.TButton", background=[("active", UI_ACCENT_HI)])
    st.configure("Dirty.TButton", foreground=UI_ACCENT, bordercolor=UI_ACCENT)         # есть несохранённые изменения
    st.map("Treeview", background=[("selected", UI_ACCENT)], foreground=[("selected", UI_ACCENT_FG)])


def glow_image(master, W, H, bg, blobs, step=2):
    """Плавное размытое свечение без внешних библиотек: считаем цвета точек и кладём в PhotoImage.
    blobs: (x0, x1, y0, y1, цвет, fx(x), fy(y), сила) — свечение = fx*fy*сила, смешивается с фоном."""
    w, h = max(1, int(W) // step), max(1, int(H) // step)
    rgb = lambda c: (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16))
    rows = [[rgb(bg)] * w for _ in range(h)]
    for x0, x1, y0, y1, col, fx, fy, gain in blobs:
        cr = rgb(col)
        xs = range(max(0, int(x0 / step)), min(w, int(x1 / step) + 1))
        ys = range(max(0, int(y0 / step)), min(h, int(y1 / step) + 1))
        fxs = {x: fx(x * step + step / 2) * gain for x in xs}
        for y in ys:
            a_y = fy(y * step + step / 2)
            if a_y <= 0.01:
                continue
            row = rows[y]
            for x in xs:
                a = fxs[x] * a_y
                if a < 0.02:
                    continue
                if a > 1.0:
                    a = 1.0
                r, g, b = row[x]
                row[x] = (int(r + (cr[0] - r) * a), int(g + (cr[1] - g) * a), int(b + (cr[2] - b) * a))
    img = tk.PhotoImage(master=master, width=w, height=h)
    for y, row in enumerate(rows):
        img.put("{" + " ".join("#%02x%02x%02x" % p for p in row) + "}", to=(0, y))
    return img.zoom(step) if step > 1 else img


def ir_radar_blobs(W, H, cx, cy, ch, cw, items, rng, car_l=4.8):
    """Пятна радара iRacing (общие для оверлея и предпросмотра): красные сбоку, жёлтые спереди/сзади."""
    blobs, lim = [], W / 2 - 8
    soft = lambda d, core, blur, p=1.8: 1.0 if d <= core else max(0.0, 1.0 - (d - core) / blur) ** p
    k = ch / car_l
    for it in sorted(items, key=lambda t: t["kind"] in ("L", "R")):          # жёлтые первыми, красные поверх
        kind = it["kind"]
        if kind in ("L", "R"):
            off = max(-(lim - ch / 2), min(lim - ch / 2, it["dy"] * k))
            yc = cy - off
            sg = -1 if kind == "L" else 1
            x_in = cx + sg * (cw / 2 + 8)
            x_out = 6 if sg < 0 else W - 6
            blur = ch * 0.9
            span = abs(x_out - x_in)
            fx = lambda x, x_in=x_in, sg=sg, span=span: (max(0.0, 1.0 - (x - x_in) * sg / span) ** 1.3 if (x - x_in) * sg >= 0 else 0.0)
            fy = lambda y, yc=yc, ch=ch, blur=blur: soft(abs(y - yc), ch / 2, blur)
            blobs.append((min(x_in, x_out), max(x_in, x_out), yc - ch / 2 - blur, yc + ch / 2 + blur, "#ff3b30", fx, fy, 1.0))
        else:
            gap = it["d"]
            sgn = -1 if kind == "F" else 1
            span = lim - ch / 2 - 14
            yn = cy + sgn * (ch / 2 + 6 + (gap / rng) * span)               # ближний к вам край машины соперника
            room = (yn - 8) if kind == "F" else (W - 8 - yn)
            ln = max(8.0, min(ch * 1.7, room))
            w2, blur = W * 0.26, ch * 0.8
            prox = max(0.35, 1.0 - 0.6 * gap / rng)

            def fy(y, yn=yn, sgn=sgn, ln=ln, ch=ch):
                s = (y - yn) * sgn
                if s < 0:
                    return max(0.0, 1.0 + s / (ch * 0.10))                    # почти резкий край у вашей стороны
                return (1.0 - s / ln) ** 0.9 if s <= ln else 0.0
            fx = lambda x, w2=w2, blur=blur: soft(abs(x - cx), w2, blur)
            ya, yb = (yn - ln, yn + ch * 0.12) if sgn < 0 else (yn - ch * 0.12, yn + ln)
            blobs.append((cx - w2 - blur, cx + w2 + blur, ya, yb, "#ffd23a", fx, fy, prox))
    return blobs


def mix(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(a[k] + (b[k] - a[k]) * max(0.0, min(1.0, t))) for k in range(3))


# ---------------------------------------------------------------------------
# акцент под игру и анимации интерфейса
# ---------------------------------------------------------------------------
# игра: {тема: (акцент, акцент при наведении, текст на акценте)}
GAME_ACCENTS = {
    "lmu": {"dark": ("#e5323f", "#ff5a64", "#ffffff"), "light": ("#cf2a20", "#e8382d", "#ffffff")},
    "rf2": {"dark": ("#dfe5ee", "#ffffff", "#111111"), "light": ("#3b4658", "#566379", "#ffffff")},
    "iracing": {"dark": ("#2563eb", "#4f86f7", "#ffffff"), "light": ("#1f5fd6", "#2563eb", "#ffffff")},
    "ets2": {"dark": ("#f97316", "#fb923c", "#111111"), "light": ("#dd6a00", "#f97316", "#111111")},
}
ACCENT_DRAWN = weakref.WeakSet()                        # виджеты-холсты, которые рисуют акцент сами: draw() при его смене
UI_ANIM = True                                          # «Анимации интерфейса» в настройках лаунчера
ACCENT_BY_GAME = True                                   # «Цвет интерфейса под выбранную игру»
_ACCENT_HIST = set()                                    # цвета акцента, уже разошедшиеся по виджетам (для перекраски)
TINT_OPTS = ("background", "foreground", "highlightbackground", "highlightcolor", "activebackground",
             "selectbackground", "insertbackground")


def accent_for(view, by_game=True):
    """(акцент, при наведении, текст на акценте) для плитки view в текущей теме; без «цвета под игру» — цвет темы."""
    pal = UI_THEMES.get(UI_THEME_NAME, UI_THEMES["dark"])
    base = (pal["ACCENT"], pal["ACCENT_HI"], pal["ACCENT_FG"])
    if not by_game:
        return base
    accents = GAME_ACCENTS.get(view, {})
    if UI_THEME_NAME in ("dark", "light"):
        return accents.get(UI_THEME_NAME, base)
    game_colors = accents.get("dark")
    if game_colors is None:
        return base
    return (mix(base[0], game_colors[0], 0.15), mix(base[1], game_colors[1], 0.15), base[2])


def ease(t):
    return 1.0 - (1.0 - max(0.0, min(1.0, t))) ** 3


def animate(widget, key, ms, step, done=None):
    """Плавное изменение: step(p), p от 0 до 1, по таймеру widget.after. Новый запуск с тем же ключом отменяет прежний.
    При выключенных анимациях сразу step(1)."""
    reg = widget.__dict__.setdefault("_anims", {})
    old = reg.pop(key, None)
    if old is not None:
        try:
            widget.after_cancel(old)
        except (tk.TclError, ValueError):
            pass
    if not UI_ANIM or ms <= 0:
        step(1.0)
        if done:
            done()
        return
    t0 = time.perf_counter()

    def tick():
        try:
            if not widget.winfo_exists():
                return
            p = min(1.0, (time.perf_counter() - t0) * 1000.0 / ms)
            step(ease(p))
            if p < 1.0:
                reg[key] = widget.after(15, tick)
            else:
                reg.pop(key, None)
                if done:
                    done()
        except tk.TclError:
            pass
    tick()


SCENE_BASE = {False: "#1d2431", True: "#8793a1"}     # средний цвет сцены под панелями: с ним смешивается прозрачность


def draw_scene(c, W, H, kind="track", light=False, tag="scene"):
    """Фон предпросмотра «как в игре»: небо, горизонт и дорога в перспективе, нарисованные на холсте.
    kind: track — гоночная трасса с поребриком, road — шоссе с разметкой. light — день, иначе сумерки.
    Картинка нарочно приглушённая, чтобы панели оверлея на ней читались."""
    if light:
        sky0, sky1, far = "#6d9bcb", "#c4d8ea", "#7c95a6"
        g0, g1, r0, r1 = "#7a9f63", "#55783f", "#9a9ea6", "#62666f"
        line, ka, kb, post = "#eef1f5", "#c8493f", "#eceef2", "#59626e"
    else:
        sky0, sky1, far = "#0c1220", "#283350", "#182033"
        g0, g1, r0, r1 = "#1b2823", "#101814", "#30353f", "#1b1f27"
        line, ka, kb, post = "#6a7384", "#6e2b2b", "#555c69", "#0f1420"
    W, H = float(W), float(H)
    hz = H * 0.40
    n = 14
    for i in range(n):                                  # небо: полосы от зенита к горизонту
        c.create_rectangle(0, hz * i / n, W, hz * (i + 1) / n + 1, fill=mix(sky0, sky1, i / (n - 1.0)), outline="", tags=tag)
    pts = [0, hz + 1]
    for i in range(25):                                 # дальний план: холмы и лес одной линией
        x = W * i / 24.0
        pts += [x, hz - (5 + 9 * abs(math.sin(i * 0.9 + 1.3)) + 5 * math.sin(i * 2.3)) * H / 420.0]
    pts += [W, hz + 1]
    c.create_polygon(pts, fill=far, outline="", tags=tag)
    m = 10
    for i in range(m):                                  # земля
        c.create_rectangle(0, hz + (H - hz) * i / m, W, hz + (H - hz) * (i + 1) / m + 1, fill=mix(g0, g1, i / (m - 1.0)), outline="", tags=tag)
    vx, xl, xr = W * 0.56, W * 0.10, W * 0.94                 # точка схода и края дороги у нижней кромки
    px = lambda edge, t: vx + (edge - vx) * t
    py = lambda t: hz + (H - hz) * t
    ts = [1.0 / (1.0 + k * 0.42) for k in range(15)] + [0.0]   # равные отрезки дороги в перспективе
    for k in range(len(ts) - 1):                        # асфальт: ближе — светлее
        t0, t1 = ts[k], ts[k + 1]
        c.create_polygon(px(xl, t0), py(t0), px(xr, t0), py(t0), px(xr, t1), py(t1), px(xl, t1), py(t1),
                         fill=mix(r1, r0, t0 ** 0.7), outline="", tags=tag)
    lw = W * 0.012
    for edge, sgn in ((xl, 1), (xr, -1)):               # белые линии по краям
        c.create_polygon(px(edge, 1), H, px(edge + sgn * lw * 2, 1), H, px(edge, 0) + sgn * 0.5, hz, px(edge, 0), hz,
                         fill=line, outline="", tags=tag)
    if kind == "road":                                  # шоссе: прерывистая осевая и столбики
        mid = (xl + xr) / 2.0
        for k in range(0, len(ts) - 1, 2):
            t0, t1 = ts[k], ts[k + 1]
            c.create_polygon(px(mid - lw, t0), py(t0), px(mid + lw, t0), py(t0), px(mid + lw, t1), py(t1), px(mid - lw, t1), py(t1),
                             fill=line, outline="", tags=tag)
        for k in range(1, 9, 2):
            t = ts[k]
            for edge, sgn in ((xl, -1), (xr, 1)):
                x, y, hh = px(edge + sgn * W * 0.05, t), py(t), (H - hz) * 0.16 * t
                c.create_line(x, y, x, y - hh, fill=post, width=max(1, int(4 * t)), tags=tag)
                c.create_rectangle(x - 3 * t, y - hh, x + 3 * t, y - hh + 5 * t, fill=line, outline="", tags=tag)
    else:                                               # трасса: красно-белый поребрик слева, отбойник справа
        kw = W * 0.045
        for k in range(len(ts) - 1):
            t0, t1 = ts[k], ts[k + 1]
            c.create_polygon(px(xl - kw, t0), py(t0), px(xl, t0), py(t0), px(xl, t1), py(t1), px(xl - kw, t1), py(t1),
                             fill=ka if k % 2 == 0 else kb, outline="", tags=tag)
        bx = xr + W * 0.07
        c.create_polygon(px(bx, 1), H, px(bx, 1), py(1) - (H - hz) * 0.10, px(bx, 0), hz, fill=post, outline="", tags=tag)
        c.create_line(px(bx, 1), py(1) - (H - hz) * 0.10, px(bx, 0), hz, fill=line, tags=tag)
    c.tag_lower(tag)


def flash_saved(btn, restore):
    """Кнопка «Сохранить» на секунду становится зелёной «Сохранено ✓», потом restore() возвращает обычный вид."""
    try:
        old = getattr(btn, "_flash", None)
        if old is not None:
            btn.after_cancel(old)
        btn.configure(text=tr("Сохранено") + " ✓", style="Saved.TButton")

        def back():
            btn._flash = None
            try:
                restore()
            except tk.TclError:
                pass
        btn._flash = btn.after(1300, back)
    except tk.TclError:
        pass


def slide_in(canvas, win, title=None, still=False):
    """Смена страницы: колонка настроек плавно въезжает справа, заголовок проявляется из фона.
    still=True — без анимации («Общие и цвета»: страница тяжёлая, на ней въезд только тормозит)."""
    def step(p):
        canvas.coords(win, 28.0 * (1.0 - p), 0)
        if title is not None:
            title.configure(foreground=mix(UI_BG, UI_FG, p) if p < 1.0 else "")
    try:
        if canvas.winfo_viewable() and not still:
            animate(canvas, "slide", 130, step)
        else:
            animate(canvas, "slide", 0, step)               # отменяет начатый въезд и ставит конечное положение
    except tk.TclError:
        pass


def nav_hover(row, parts, lbl, on):
    """Плавная подсветка пункта левого меню под мышью; выбранную страницу (фон UI_FIELD) не трогаем."""
    try:
        cur = str(lbl.cget("bg")).lower()
        if cur == UI_FIELD.lower():
            return
        to = UI_ACTIVE if on else UI_PANEL
        c0 = cur if valid_hex(cur) else UI_PANEL

        def step(p):
            if str(lbl.cget("bg")).lower() == UI_FIELD.lower():
                return                                   # пока шла анимация, страницу выбрали
            col = mix(c0, to, p)
            for w_ in parts:
                w_.config(bg=col)
        animate(row, "hover", 110, step)
    except tk.TclError:
        pass


def _nav_icon(row, sel):
    """2.12: выбранный пункт левого меню — заливка и значок цвета акцента (без цветной полоски слева)."""
    ic = getattr(row, "_icon", None)
    if ic is not None:
        try:
            ic.config(fg=UI_ACCENT if sel else UI_DIM)
        except tk.TclError:
            pass


def retint(root, colors, new, fg, visible_only=False):
    """Перекрашивает обычные (не ttk) виджеты: любой цвет из colors в перечисленных опциях заменяется на new.
    Поддеревья с _no_tint (предпросмотр оверлея, образцы цветов, плитки игр) не трогаем."""
    stack = [root]
    while stack:
        w = stack.pop()
        if getattr(w, "_no_tint", False):
            continue
        try:
            if visible_only and w is not root and not w.winfo_ismapped() and not isinstance(w, tk.Menu):
                continue
            stack.extend(w.winfo_children())
            if isinstance(w, ttk.Widget):
                continue
            conf = w.configure()
        except tk.TclError:
            continue
        hit = {}
        for opt in TINT_OPTS:
            v = conf.get(opt)
            if v and str(v[-1]).lower() in colors:
                hit[opt] = new
        if hit:
            if "activebackground" in hit and "activeforeground" in conf:
                hit["activeforeground"] = fg
            if "selectbackground" in hit and "selectforeground" in conf:
                hit["selectforeground"] = fg
            try:
                w.configure(**hit)
            except tk.TclError:
                pass


def set_accent(root, a, h, f, final=True):
    """Ставит акцент интерфейса: глобальные UI_*, стили ttk и уже созданные виджеты.
    final=False — промежуточный кадр анимации: красим только видимое, остальное догоняет на последнем кадре."""
    global UI_ACCENT, UI_ACCENT_HI, UI_ACCENT_FG
    _ACCENT_HIST.add(UI_ACCENT.lower())
    UI_ACCENT, UI_ACCENT_HI, UI_ACCENT_FG = a, h, f
    try:
        style_accent(ttk.Style(root))
        retint(root, _ACCENT_HIST - {a.lower()}, a, f, visible_only=not final)
    except tk.TclError:
        return
    for w in list(ACCENT_DRAWN):                       # нарисованные на холсте (тумблеры, логотип) перерисовываем сами
        try:
            if final or w.winfo_ismapped():
                w.draw()
        except tk.TclError:
            pass
    if final:
        _ACCENT_HIST.clear()


def valid_hex(c):
    return isinstance(c, str) and len(c) == 7 and c.startswith("#") and all(ch in "0123456789abcdefABCDEF" for ch in c[1:])




# ---------------------------------------------------------------------------
# язык интерфейса
# ---------------------------------------------------------------------------
LANG = "ru"
EN = {}                                   # русская строка -> английская (заполняется ниже)
EN_PREFIX = []                            # (русский префикс, английский префикс) для строк с подстановками
EN_SUFFIX = []


def set_lang(code):
    global LANG
    LANG = code if code in ("ru", "en") else "ru"


def tr(s):
    if LANG == "ru" or not isinstance(s, str) or not s:
        return s
    got = EN.get(s)
    if got is not None:
        return got
    for ru, en in EN_PREFIX:
        if s.startswith(ru):
            return en + en_rest(s[len(ru):])
    return en_rest(s)


EN.update({
    "Износ: остаток и за круг": "Wear: remaining and per lap", "остаток % и износ за круг": "remaining % and wear per lap",
    "Остаток шин": "Tyres left", "Износ за круг": "Wear per lap",
    "лаунчер": "launcher", "оверлей": "overlay",
    "Режим прозрачности": "Opacity mode", "Только фон": "Background only", "Вся панель": "Entire panel",
    "Белая трасса": "White track",
    "Отрисовка карты": "Map renderer", "Отрисовка панелей": "Panel renderer",
    "Обычная (Python)": "Standard (Python)", "Экспериментальная (Rust)": "Experimental (Rust)",
    "Rust используется в закреплённой полной карте, когда схема трассы готова.":
        "Rust is used for the locked full map once the track layout is ready.",
    "Рекорд машины на этой трассе": "Car record on this track",
    "Теги пилотов": "Driver tags", "Тег": "Tag",
    "Друг": "Friend", "Соперник": "Rival",
    "Опасный": "Dangerous", "Читер": "Cheater", "Чистый": "Clean", "Котлета": "Ace", "Сессия": "Session",
    "Текущая сессия": "Current session", "Сохранённые теги": "Saved tags",
    "Выбери прошлую сессию из статистики.": "Select a saved session from your statistics.",
    "Пилотов в этой сессии нет.": "No drivers in this session.",
    "Сохранить тег": "Save tag", "Удалить тег": "Remove tag",
    "Тег сохранён.": "Tag saved.", "Тег удалён.": "Tag removed.",
    "Выбери пилота из списка.": "Choose a driver from the list.",
    "Введи тег до 12 символов.": "Enter a tag up to 12 characters.",
    "В режиме «Только фон» у закреплённых панелей текст и значки остаются чёткими. При перемещении меняется непрозрачность всей панели.":
        "Background only keeps text and icons fully opaque when panels are locked. While moving panels, opacity applies to the entire panel.",
    "Раскладки окон": "Window layouts", "Одна для всех": "One for everything",
    "По сессии: практика, квалификация, гонка": "By session: practice / qualifying / race", "По классу машины": "By car class",
    "класс": "class", "практика": "practice", "квалификация": "qualifying", "гонка": "race", "пока ничего": "nothing yet",
    "Сохранено: ": "Saved: ", "Сбросить сохранённые раскладки": "Reset saved layouts",
    "Окна, их положение, размеры и виды запоминаются сами: настройте их в режиме перемещения, и оверлей подставит нужную раскладку при смене класса или сессии.":
        "Windows, their positions, sizes and views are remembered automatically: set them up in move mode (or by right-click) and the overlay applies the right layout when the class or session changes.",
    "Удалить все сохранённые раскладки (по сессиям и по классам)? Текущие настройки останутся.": "Delete all saved layouts (by session and by class)? Current settings stay.",
    "Все сессии в один CSV…": "All sessions to one CSV…", "Пока нет сохранённых сессий.": "No saved sessions yet.",
    "в Google Таблицах: Файл → Импортировать → Загрузка": "in Google Sheets: File → Import → Upload",
    "ПИЛОТ": "DRIVER", "ШИНЫ": "TYRES", "У каждого пилота свои раскладка окон, виды и цвета.": "Each driver has their own window layout, views and colours.",
    "Новый пилот": "New driver", "Имя пилота (копия текущих настроек):": "Driver name (copy of the current settings):",
    "Такой уже есть": "Already exists", "Пилот с таким именем уже существует.": "A driver with this name already exists.",
    "Основной профиль удалить нельзя.": "The main profile cannot be deleted.", "Удалить пилота": "Delete driver",
    "Обновление программы": "Program update", "Установить из zip…": "Install from zip…", "Откатить": "Roll back",
    "Оверлей": "Overlay", "Лаунчер": "Launcher", "Архив с обновлением": "Update archive",
    "Время круга": "Lap time", "Сектора": "Sectors", "Топливо": "Fuel", "Шины": "Tyres", "Скорость": "Speed",
    "график появится после двух кругов": "the chart appears after two laps", "лучший ": "best ", "расход за круг, л": "fuel per lap, l",
    "время круга": "lap time", "График появится после двух кругов": "The chart appears after two laps",
    "S1 к лучшему": "S1 vs best", "S2 к лучшему": "S2 vs best", "S3 к лучшему": "S3 vs best",
    "Горячие клавиши оверлея": "Overlay hotkeys", 
    "Вернуть окна на экран": "Bring windows back", "Выйти из оверлея": "Quit the overlay",
    "Спрятать / показать оверлей": "Hide / show the overlay", "Вид тайминга": "Timing view", "Вид карты": "Map view",
    "Ярлык на рабочем столе": "Desktop shortcut", "Какие сетапы поставить": "Which setups to install", "Выбрано: ": "Selected: ",
    "Из ваших папок": "From your folders", "Набор лаунчера (HYMO)": "Launcher pack (HYMO)", "Из открытого репозитория": "From the open repository",
    "  — уже установлен": "  — already installed", "Выбрать все": "Select all", "Снять все": "Clear all", "Поставить выбранные": "Install selected", "Ярлык уже есть на рабочем столе.": "The shortcut is already on the desktop.",
    "Создать ярлык лаунчера на рабочем столе?\n\nБольше этот вопрос показываться не будет. Ярлык можно создать позже: «Настройки лаунчера» → «Ярлык на рабочем столе».":
        "Create a launcher shortcut on the desktop?\n\nThis question will not be shown again. You can create it later: Launcher settings → Desktop shortcut.",
    "Ярлык «Yassno Overlay» создан на рабочем столе.": "The “Yassno Overlay” shortcut was created on the desktop.",
    "Вид дельты": "Delta view", "Вид шин": "Tyres view", "Стандартные": "Defaults",
    "Применяются при следующем запуске оверлея.": "Applied the next time the overlay starts.",
    "Одинаковое сочетание у двух действий — не сохранено.": "Two actions share one combination — not saved.",
    "Сохранено. Применится при следующем запуске оверлея.": "Saved. Applied the next time the overlay starts.",
    "Перенос настроек": "Move settings", "Экспорт настроек…": "Export settings…", "Импорт настроек…": "Import settings…",
    "Диагностика": "Diagnostics", "Проверить систему…": "Check the system…", "Проверяю…": "Checking…",
    "Экспорт настроек": "Export settings", "Импорт настроек": "Import settings",
    "Вид": "View", "Полная панель": "Full panel", "Только полоска с числом": "Bar with the number only",
    "Подробная": "Detailed", "Компактная: шины рисунком": "Compact: tyres drawn",
    "Три зоны: температура и остаток": "Three zones: temperature and tread left",
    "ТЕМПЕРАТУРА И ОСТАТОК": "TEMPERATURE & TREAD",
    "Акцент (заголовки, таймер)": "Accent (headers, timer)", "Основной текст": "Main text", "Второстепенный текст": "Secondary text",
    "Панели и шапки": "Panels and headers", "Фон таблицы": "Table background", "Рамки": "Borders", "Моя строка": "My row",
    "Газ": "Throttle", "Газ, тормоз и сцепление": "Throttle, brake and clutch", "Тормоз": "Brake", "Сцепление": "Clutch",
    "Главная таблица. Колонки включаются и выключаются переключателями ниже, предпросмотр показывает результат.":
        "The main standings table. Switch columns on and off below; the preview shows the result.",
    "Сколько машин впереди и позади, какие колонки показывать, размер и прозрачность. Всегда без разделения по классам.":
        "How many cars ahead and behind, which columns to show, size and opacity. Always all classes together.",
    "Передача, скорость, руль, график газа/тормоза, столбики педалей и полоса шифт-лайта по оборотам.":
        "Gear, speed, steering wheel, throttle/brake graph, pedal bars and the RPM shift-light strip.",
    "Карта рисуется сама по вашему проезду (пара кругов) и сохраняется. В углу — компас ветра.":
        "The map draws itself from your driving (a couple of laps) and is saved. The wind compass is in the corner.",
    "Вы в центре, соперники вокруг. Радар прозрачный, пока рядом никого нет. Красные дуги — машина сбоку.":
        "You are in the centre, rivals around you. The radar is transparent while nobody is near. Red arcs mean a car alongside.",
    "Выберите, какие карточки погоды показывать. Окно подстраивается под их число.":
        "Choose which weather cards to show. The window adapts to their number.",
    "Появляются только на стартовой решётке и горят синхронно с игрой. Цвета ламп фиксированные.":
        "Shown only on the starting grid, in sync with the game. Lamp colours are fixed.",
    "Зелёный — лимитер включён, красный — выключен, когда вы на пит-лейне. В остальное время скрыт.":
        "Green: limiter on. Red: limiter off while you are in the pit lane. Hidden otherwise.",
    "Уровень топлива, расход за последний круг и среднее за N кругов, сколько нужно до финиша.":
        "Fuel level, last-lap consumption, average over N laps and how much you need to the finish.",
    "Таблица (стендинг)": "Standings table", "Релатив": "Relative", "Ввод: руль, педали, передача": "Input: wheel, pedals, gear",
    "Шифт-лайт": "Shift light", "Карта трассы и ветер": "Track map and wind", "Радар": "Radar", "Погода": "Weather",
    "Стартовые огни": "Start lights", "Пит-лимитер": "Pit limiter", "Топливный калькулятор": "Fuel calculator",
    "Общие и цвета": "General and colours", "Раскладка и вид": "Layout and look", "Выбранное окно": "Selected window",
    "Показывать это окно": "Show this window", "Размер": "Size", "Все настройки окна →": "All window settings →",
    "Вернуть как было": "Revert", "Живые данные": "Live data", "Демо — игра не запущена": "Demo — the game is not running",
    "живые данные": "live data", "второй монитор появится здесь, когда оверлей запустится на нём": "another monitor shows up here once the overlay runs on it",
    "клик — выбрать · тащи — двигать · угол — размер · Shift — без магнита · двойной клик — настройки окна": "click — select · drag — move · corner — resize · Shift — no snapping · double-click — window settings",
    "Кликни окно на превью: здесь появятся его быстрые настройки. Двойной клик — все настройки окна.": "Click a window in the preview to see its quick settings here. Double-click opens all its settings.",
    "Таблица": "Standings", "Ввод и шифт-лайт": "Input and shift light",
    "Карта и ветер": "Map and wind", "Топливо": "Fuel",
    "Позиции ▲▼ (изменение места)": "Positions ▲▼ (place change)", "Логотип марки": "Make logo", "Шины": "Tyres",
    "Отставание от передней": "Gap to car ahead", "Отставание от лидера": "Gap to leader", "Лучший круг": "Best lap",
    "Последний круг": "Last lap", "Энергия": "Energy", "Позиция": "Position", "Номер": "Number", "Метка PIT": "PIT tag",
    "Температура трассы": "Track temperature", "Температура воздуха": "Air temperature", "Влажность трассы": "Track wetness",
    "Осадки": "Precipitation",
    "Положение окон": "Window positions", "Вернуть все окна оверлея на стандартные места?": "Put all overlay windows back to their default places?",
    "Журнал оверлея": "Overlay log", "Тёмная": "Dark", "Светлая": "Light", "Как в Windows": "Same as Windows", "Русский": "Русский",
    "Запускать лаунчер вместе с Windows": "Start the launcher with Windows", "Запускать свёрнутым": "Start minimised",
    "Сворачивать в трей (значок у часов)": "Minimise to the tray (icon by the clock)",
    "Крестик окна сворачивает в трей, а не закрывает": "The window's close button hides to the tray instead of closing",
    "Сам определять игру и запускать оверлей": "Detect the game and start the overlay automatically",
    "Закрывать оверлей вместе с игрой": "Close the overlay together with the game",
    "Останавливать оверлей при выходе из лаунчера": "Stop the overlay when the launcher exits",
    "Yassno Overlay — лаунчер": "Yassno Overlay — launcher", "Рядом с лаунчером нет": "Next to the launcher there is no",
    "Открыть лаунчер": "Open launcher", "Остановить оверлей": "Stop overlay", "Выход": "Exit", "● запущена": "● running",
    "Показывать эту панель": "Show this panel", "Непрозрачность": "Opacity", "Шрифт": "Font", "Размер шрифта": "Font size",
    "Скрывать оверлей, когда машина в гараже": "Hide the overlay while the car is in the garage",
    "Какие панели показывать": "Panels to show", "Строк в таблице": "Rows in the table", "Только мой класс": "My class only",
    "Скрывать, когда машина в гараже": "Hide while the car is in the garage", "Колонки таблицы": "Table columns",
    "Сохранено, оверлей перезапущен.": "Saved, overlay restarted.",
    "Сохранить и применить": "Save and apply", "Перезапустить оверлей": "Restart overlay", "Оверлей перезапущен.": "Overlay restarted.",
    "Сохранено и применено — оверлей обновился на лету.": "Saved and applied — the overlay updated live.",
    "Сохранено. Изменения применятся при следующем запуске оверлея.": "Saved. Changes apply the next time the overlay starts.",
    "Нет файла": "File missing", "Положение сброшено — применится при следующем запуске.": "Positions reset — applies on the next start.",
    "Карты трасс": "Track maps", "Стереть все сохранённые карты трасс?\nОни нарисуются заново за пару кругов.":
        "Erase all saved track maps?\nThey will be redrawn in a couple of laps.",
    "Журнала пока нет — оверлей ещё не запускался.": "No log yet — the overlay has not been started.", "Выбор цвета": "Choose a colour",
    "Ввод": "Input", "Карта": "Map", "Огни": "Lights", "Лимитер": "Limiter", "клик по панели — включить / выключить": "click a panel to switch it on / off",
    "ВЫ": "YOU", "КАРТА": "MAP", "ТОПЛИВО": "FUEL",
    "Внешний вид": "Appearance", "Запуск": "Startup", "Свёрнутое окно": "Minimised window",
    "Установить поддержку трея": "Install tray support", "Оверлей и игра": "Overlay and game", "Файлы": "Files", "Сброс": "Reset",
    "Вернуть настройки лаунчера к стандартным? Автозапуск с Windows будет выключен.":
        "Restore the launcher settings to defaults? Start with Windows will be turned off.",
    "Имена процессов игр": "Game process names", "Ищу похожие процессы…": "Looking for similar processes…",
    "Закрыть и оверлей тоже?\n\nДа — закрыть всё\nНет — оставить оверлей работать":
        "Close the overlay too?\n\nYes — close everything\nNo — leave the overlay running",
    "(авто)": "(auto)", "Цвета": "Colours", "Размер": "Size", "Машин впереди": "Cars ahead", "Машин позади": "Cars behind",
    "Колонки релатива": "Relative columns", "Цвета (общие для всего оверлея)": "Colours (shared by the whole overlay)",
    "Не удалось сохранить": "Could not save", "Оверлей запущен.": "Overlay started.",
    "Режим перемещения: двигайте окна мышью, затем Ctrl+Shift+L — закрепить.":
        "Move mode: drag the windows with the mouse, then Ctrl+Shift+L to lock them.",
    "Демо без игры (закрыть: Ctrl+Shift+Q или «Остановить оверлей»).": "Demo without the game (close: Ctrl+Shift+Q or “Stop overlay”).",
    "(журнал пуст)": "(log is empty)", "выключено": "off", "\nвыключено": "\noff", "последний круг": "last lap", "добавить": "to add",
    "Открыть папку профилей": "Open profiles folder", "Открыть папку журналов": "Open logs folder",
    "Открыть папку карт трасс": "Open track maps folder", "Открыть папку лаунчера": "Open launcher folder",
    "Устанавливаю…": "Installing…", "Не удалось открыть": "Could not open", "Настройки лаунчера": "Launcher settings",
    "Сам определять игру и запускать оверлей с её профилем": "Detect the game and start the overlay with its profile",
    "Лаунчер не запустился": "The launcher failed to start", "ПАНЕЛИ ОВЕРЛЕЯ": "OVERLAY PANELS", "Сохранить": "Save",
    "Сохранить и перезапустить оверлей": "Save and restart the overlay", "Не сохранено": "Not saved", "Трипл": "Triple", "1 монитор": "1 monitor", "Весь трипл": "Whole triple", "Только центр": "Centre only", "план": "plan", "Два монитора": "Two monitors", "Трипл-скрин": "Triple screen",
    "Подготовить раскладку для трёх мониторов заранее: оверлей возьмёт её, когда запустится на трипл-скрине.": "Prepare a layout for three monitors in advance: the overlay picks it up when it starts on a triple screen.",
    "Главная": "Home", "Оверлей": "Overlay", "Сетапы": "Setups", "Статистика": "Statistics", "Программы": "Programs",
    "Версия": "Version", "Запущена": "Running", "Найдена · Steam": "Found · Steam", "Не найдена в Steam": "Not found in Steam",
    "Найдена · плагин включён": "Found · plugin on", "Найдена · плагин выключен": "Found · plugin off", "Готова к запуску": "Ready",
    "Найдена · нужен плагин": "Found · plugin needed", "Установить плагин rF2": "Install rF2 plugin", "Включить плагин rF2": "Enable rF2 plugin",
    "Скоро": "Soon", "Тестовая версия": "Test build", "включено": "on", "панелей из": "panels of", "раскладок": "layouts",
    "с игрой": "with the game", "Сетапы HYMO": "HYMO setups", "в наборе": "in the pack", "Трасса": "Track", "Машина": "Car",
    "зайдите на трассу с оверлеем": "go on track with the overlay", "Подобрать сетап в игру": "Find a setup for the game",
    "HYMO и P1Doks — бесплатные сетапы, авторы разрешили их раздавать.": "HYMO and P1Doks are free setups shared with the authors' permission.",
    "Сетапы пока есть только для Le Mans Ultimate.": "Setups are only available for Le Mans Ultimate for now.",
    "Личные рекорды": "Personal bests", "Силы машин · AOS 94": "Car strengths · AOS 94", "Гран при Италии": "Italian GP", "Гран при Бельгии": "Belgian GP", "Гран-при Японии": "Japanese GP", "Команда": "Team", "Пилот": "Driver", "Масса": "Mass", "Диф.": "Diff.", "Приж.": "DF", "На кг": "Per kg", "Крылья": "Wings",
    "Двигатель и диффузор (−0,63) общие. STD — стандартные крылья, EXTRA — усиленные. Прижим — оценка по файлам мода.": "Same engine and diffuser (−0.63). STD means standard wings, EXTRA means higher-downforce wings. Downforce is an estimate based on mod files.",
    "Пока нет записанных кругов. Рекорды появятся после первой сессии с оверлеем.": "No laps recorded yet. Records appear after your first session with the overlay.",
    "Для этой игры нет программ-спутников.": "No companion programs for this game.", "своя": "custom",
    "Сам определять игру и запускать оверлей": "Detect the game and start the overlay", "Автозапуск оверлея с игрой": "Auto-start overlay with the game", "Закрывать вместе с игрой": "Close with the game", "ГОТОВО К ГОНКЕ": "READY TO RACE", "Только оверлей": "Overlay only",
    "Настроить панели →": "Set up panels →", "Статус": "Status", "Телеметрия": "Telemetry", "Последняя сессия": "Last session",
    "Вся статистика": "All statistics", "Запускать вместе с игрой": "Start with the game", "Настроить": "Set up",
    "Быстрые действия": "Quick actions", "Журнал оверлея": "Overlay log", "Выбрана игра": "Selected game",
    "Включено панелей": "Panels on", "из": "of", "не запущена": "not running", "работает": "running", "остановлен": "stopped",
    "идёт": "live", "ждёт игру": "waiting for the game", "Лучший круг": "Best lap", "Кругов": "Laps", "Топливо/круг": "Fuel/lap",
    "Пока нет записанных сессий для этой игры. Статистика пишется сама, пока идёт оверлей.": "No recorded sessions for this game yet. Statistics are written while the overlay runs.",
    "Ничего не запускается вместе с игрой. RaceLab, SimHub, Crew Chief и свои программы добавляются в «Настроить».": "Nothing starts with the game. Add RaceLab, SimHub, Crew Chief or your own programs in “Set up”.",
    "Поиск панели": "Find a panel", "Всё сохранено": "All saved", "Двигать окна": "Move windows",
    "✔ Окна двигаются — закрепить": "✔ Windows movable — lock", "Тени у карточек (со следующего запуска лаунчера)": "Card shadows (from the next launcher start)", "Сбросить положение окон": "Reset window positions",
    "Режим перемещения окон": "Window move mode", "Демо без игры": "Demo without the game", "Журнал": "Log",
    "Все панели оверлея сразу. Клик по панели в предпросмотре включает или выключает её. Шрифт и цвета общие для всего оверлея.":
        "All overlay panels at once. Click a panel in the preview to switch it on or off. Font and colours are shared by the whole overlay.",
    "Шифт-лайт (полоса огней по оборотам)": "Shift light (RPM light strip)", "Шифт-лайт: начало": "Shift light: starts at",
    "Шифт-лайт: мигание": "Shift light: flashes at", "График, секунд": "Graph length, seconds",
    "Скорость в милях в час (иначе км/ч)": "Speed in mph (otherwise km/h)",
    "Всё, что относится к самой программе. Настройки оверлея — на страницах игр.":
        "Everything about the program itself. Overlay settings are on the game pages.",
    "Тема": "Theme", "Язык": "Language", "Проверять запущенную игру каждые": "Check for a running game every", "сек.": "sec.",
    "Процессы игр…": "Game processes…", "Сбросить настройки лаунчера": "Reset launcher settings",
    "Профили оверлея (LMU и rFactor 2) не затрагиваются.": "Overlay profiles (LMU and rFactor 2) are not affected.",
    "Поддержка трея установлена.": "Tray support is installed.",
    "Для трея нужны пакеты pystray и pillow. Без них окно просто сворачивается на панель задач.":
        "The tray needs the pystray and pillow packages. Without them the window just minimises to the taskbar.",
    "ИГРА": "GAME", "Имена .exe через запятую — по ним лаунчер понимает, какая игра запущена.":
        "Comma-separated .exe names — the launcher uses them to tell which game is running.",
    "Игра не запущена": "Game is not running", "Оверлей: остановлен": "Overlay: stopped", "Игра": "Game",
    "Оверлей: работает для": "Overlay: running for", "Сбросить цвета": "Reset colours", "Размер карты": "Map size",
    "Размер точек машин": "Car dot size", "Таймер сессии": "Session timer", "Локальное время": "Local time", "Стиль окон": "Window style",
    "Шапка таблицы": "Table header", "Название сессии": "Session name", "Таймер: круг / осталось": "Timer: lap / time left",
    "Показывать секунды": "Show seconds", "Классика: красная метка": "Classic: rounded, red mark",
    "Строгий: прямые углы": "Strict: square corners", "Мягкий: сильно скруглённые": "Soft: heavily rounded",
    "Минимализм: без цветной метки": "Minimal: no colour mark", "Акцент: метка и рамка цвета акцента": "Accent: mark and border in accent colour", "Показывать ветер на карте": "Show wind on the map", "Зеркально отразить карту": "Mirror the map",
    "Поворот карты": "Map rotation", "Размер радара": "Radar size", "Дальность, м": "Range, m",
    "Красные дуги, когда машина сбоку": "Red arcs when a car is alongside", "Плавное проявление при приближении": "Fade in as cars approach",
    "ВИРТ. ЭНЕРГИЯ": "VIRT. ENERGY", "Дельта": "Delta", "Предупреждения": "Alerts", "Шины и тормоза": "Tyres and brakes",
    "Пит-стоп и стинт": "Pit stop and stint", "Соперники": "Rivals", "Дельта к лучшему кругу": "Delta to best lap",
    "Соперники: гэпы и тренд": "Rivals: gaps and trend", "Вид тайминга": "Timing view", "Таблица": "Table",
    "Компактная: топ-3 и соседи": "Compact: top 3 and neighbours", "Бегущая строка": "Ticker",
    "Вид карты": "Map view", "Полная карта": "Full map", "Линейная: круг полосой": "Linear: lap as a strip",
    "Местная: вокруг машины": "Local: around the car", "Местная карта": "Local map", "Радиус, м": "Radius, m",
    "«Вперёд» всегда вверх (иначе север сверху)": "Forward is always up (otherwise north is up)",
    "Сравнивать": "Compare", "К лучшему кругу": "To best lap", "К прошлому кругу": "To last lap",
    "Шкала, секунд (±)": "Scale, seconds (±)", "Ширина, пикселей": "Width, pixels", "Скорость, пикселей в секунду": "Speed, pixels per second",
    "Раскладки по сессиям: своя для практики, квалификации и гонки": "Per-session layouts: own for practice, qualifying and race",
    "к лучшему": "to best", "к прошлому": "to last", "эталон 1:41.230": "reference 1:41.230",
    "ШТРАФ  (1)": "PENALTY  (1)", "ЖЁЛТЫЙ ФЛАГ": "YELLOW FLAG", "ПОСЛЕДНИЙ КРУГ": "LAST LAP", "ДЕЛЬТА": "DELTA",
    "ШИНЫ И ТОРМОЗА": "TYRES AND BRAKES", "ПИТ-СТОП И СТИНТ": "PIT STOP AND STINT", "СОПЕРНИКИ": "RIVALS",
    "ВПЕРЕДИ": "AHEAD", "ПОЗАДИ": "BEHIND", "→ едет справа налево": "→ scrolls right to left", "за круг 6.2%": "per lap 6.2%", "СТАРТ": "START",
    "Номера мест на машинах": "Position numbers on cars", "Сектора и отметка старта/финиша": "Sectors and start/finish mark",
    "На карте": "On the map", "Оформление": "Appearance", "Панель": "Panel", "Шрифт и вид": "Font and look",
    "Какие панели показывать": "Panels to show", "Колонки таблицы": "Table columns", "Колонки релатива": "Relative columns",
    "Виртуальная энергия (LMU)": "Virtual energy (LMU)", "Показывать блок энергии и её расчёт": "Show the energy block and its calculation",
    "Остаток в %, расход за круг, среднее и сколько\nэнергии нужно до финиша — как для топлива.": "Level in %, use per lap, average and how much\nenergy is needed to the finish — same as for fuel.",
    "Запускать вместе с оверлеем этой игры": "Start together with this game's overlay", "Свои программы": "Your own programs",
    "+ Добавить программу…": "+ Add program…", "Параметры": "Options",
    "Здесь можно добавить любое приложение или ярлык — оно запустится вместе с оверлеем.": "Add any application or shortcut here — it starts together with the overlay.",
    "Запускать оверлей вместе с игрой (кнопка «Запустить игру»)": "Start the overlay with the game (\"Launch game\" button)",
    "Скорость в милях в час (иначе км/ч)": "Speed in mph (otherwise km/h)", "Полоса огней по оборотам": "Shift-light bar by RPM",
    "Начало": "Start", "Мигание": "Flash",
    "Поменять лево и право местами": "Swap left and right", "Карточки погоды": "Weather cards",
    "ничего не найдено (запустите игру и откройте окно заново)": "nothing found (start the game and reopen this window)",
    "Стереть сохранённые карты трасс": "Erase saved track maps", "Зелёный горит, секунд": "Green stays on, seconds",
    "Размер окна": "Window size", "Запас, кругов": "Reserve, laps", "Средний расход за": "Average consumption over", "кругов": "laps",
    "▶ Запустить игру": "▶ Start the game", "Доп. программы": "Extra programs", "Скачать программу": "Download the program",
    "Программы, которые запускаются вместе с оверлеем этой игры (например, RaceLab, SimHub, Crew Chief). Для каждой игры свой набор.":
        "Programs started together with this game's overlay (for example RaceLab, SimHub, Crew Chief). Each game has its own set.",
    "Запускать вместе с оверлеем этой игры:": "Start together with this game's overlay:", "Обзор…": "Browse…",
    "Закрывать эти программы вместе с оверлеем (только те, что запустил лаунчер)": "Close these programs together with the overlay (only the ones the launcher started)",
    "Путь можно не указывать, если программа стоит в обычном месте — лаунчер найдёт её сам. Уже запущенные программы повторно не открываются.":
        "You can leave the path empty if the program is in its usual place — the launcher will find it. Programs that are already running are not opened again.",
    "Найдена: ": "Found: ", "Файл не найден — проверьте путь": "File not found — check the path",
    "Не найдена — нажмите «Обзор…» и укажите программу": "Not found — click “Browse…” and pick the program",
    "Запуск игр": "Launching games", "Пусто — игра запускается через Steam.": "Empty — the game is launched through Steam.",
    "Игра уже запущена.": "The game is already running.", "Не удалось запустить игру": "Could not start the game",
    "Выберите программу": "Choose a program", "Выберите файл игры": "Choose the game file", "Программы и ярлыки": "Programs and shortcuts",
    "Все файлы": "All files", "запустится": "will start", "не запускается": "not started", "не найдена": "not found",
    " (демо)": " (demo)", " (режим перемещения)": " (move mode)", "Выберите": "Choose",
})
EN.update({
    "Сохранено": "Saved", "Фон: день": "Background: day", "Фон: ночь": "Background: night",
    "Телеметрия идёт": "Telemetry live", "Жду данные игры…": "Waiting for game data…",
    "Анимации интерфейса (плавные переходы, подсветка, статус)": "Interface animations (smooth transitions, hover, status)",
    "Цвет интерфейса под выбранную игру": "Interface colour follows the selected game",
    "Фон предпросмотра: ночная или дневная трасса — проверить, как оверлей читается на тёмной и светлой картинке.":
        "Preview background: night or day track — check how the overlay reads on a dark and a light picture.",
    "Фон предпросмотра: ночное или дневное шоссе — проверить, как окна читаются на тёмной и светлой картинке.":
        "Preview background: night or day highway — check how the windows read on a dark and a light picture.",
})
EN.update({
    "Города по пути": "Cities on the way", "Маршрут": "Route", "Трека нет": "No track",
    "Для этого рейса нет записанного трека.": "No track was recorded for this trip.",
    "Рядом с трассой нет известных городов.": "No known cities near the route.",
    "Топливо": "Fuel",
})
EN.update({
    "✔ Режим перемещения ВКЛ — нажмите, чтобы закрепить": "✔ Move mode ON — click to lock the windows",
    "Окна закреплены, режим перемещения выключен.": "Windows locked, move mode is off.",
    "Режим перемещения: двигайте окна мышью, затем нажмите эту кнопку ещё раз.": "Move mode: drag the windows with the mouse, then click this button again.",
    "Не удалось": "Failed", "Не получилось передать команду оверлею.": "Could not send the command to the overlay.",
    "Статистика": "Statistics", "Статистика сессий": "Session statistics", "Сессии": "Sessions", "Обновить": "Refresh",
    "Экспорт в CSV…": "Export to CSV…", "Очистить папку статистики": "Clear the statistics folder", "Папка статистики уже пуста.": "The statistics folder is already empty.", "Очистить статистику": "Clear statistics", "Удалить сессию": "Delete session", "Открыть папку статистики": "Open the statistics folder",
    "Пока пусто. Статистика пишется, пока работает оверлей: каждый круг сохраняется в папку stats.":
        "Nothing yet. Statistics are recorded while the overlay runs: every lap is saved to the stats folder.",
    "начало": "started", "лучшее": "best", "Круги": "Laps", "Лучший круг": "Best lap", "Средний (без пит)": "Average (no pit laps)",
    "Топливо, л/круг": "Fuel, L/lap", "Износ шин, %/круг": "Tyre wear, %/lap", "Макс. скорость": "Top speed", "Мин. скорость": "Min speed",
    " км/ч": " km/h", "График времён круга появится после двух кругов": "The lap-time chart appears after two laps",
    "Удалить выбранную сессию из статистики? Это нельзя отменить.": "Delete the selected session from the statistics? This cannot be undone.",
    "Не удалось удалить": "Could not delete",
    "Записывать статистику сессий (вкладка «Статистика»)": "Record session statistics (the “Statistics” tab)",
    "Круг": "Lap", "Время": "Time", "Топливо, л": "Fuel, L", "Остаток, л": "Left, L", "Износ/круг, %": "Wear/lap, %", "Пит": "Pit",
})
EN.update({
    "Повторы": "Replays", "Повторы rFactor 2": "rFactor 2 replays", "Исходный повтор": "Source replay", "Круги в повторе": "Laps in the replay",
    "Новый повтор": "New replay", "Открыть повтор…": "Open replay…", "Пилот:": "Driver:", "Все": "All", "только с временем": "timed laps only",
    "Пилот": "Driver", "Машина": "Car", "Круг": "Lap", "Время": "Time", "Добавить выбранные →": "Add selected →",
    "Лучшие круги всех пилотов": "Best laps of all drivers", "Убрать": "Remove", "Очистить": "Clear",
    "Сохранить новый повтор…": "Save new replay…", "Сохранить новый повтор": "Save new replay", "Читаю повтор…": "Reading replay…",
    "Собираю повтор…": "Building replay…", "машин": "cars", "кругов": "laps", "МБ": "MB", "Откройте его в игре: Мониторинг → Повторы.": "Open it in the game: Monitor → Replays.",
    "Готово: ": "Done: ", "Не получилось открыть повтор: ": "Could not open the replay: ", "Не получилось сохранить: ": "Could not save: ",
    "Отметьте круги слева (двойной клик или кнопка) и сохраните новый повтор.": "Pick laps on the left (double-click or the button) and save the new replay.",
    "Повторы берутся из UserData\\Replays игры, новые сохраняются туда же. Другой файл — «Открыть повтор…».": "Choose a .Vcr replay from UserData\\Replays (it appears there after a race or when you save a replay in the game).",
    "(повторы не найдены — нажмите «Открыть повтор…»)": "(no replays found — press “Open replay…”)",
    "Нельзя сохранять поверх исходного повтора: выберите другое имя.": "You cannot overwrite the source replay: pick another name.",
    "Повтор": "Replay", "Повторы rFactor 2": "rFactor 2 replays", "Все файлы": "All files",
    "Соберите свой повтор: откройте любой повтор гонки, отметьте круги нужных пилотов — лаунчер запишет новый файл, где эти круги едут одновременно. Исходный повтор не меняется.":
        "Build your own replay: open any race replay, pick the laps you want — the launcher writes a new file where those laps run together. The source replay is not changed.",
})
EN.update({
    "Внешний вид лаунчера": "Launcher appearance",
    "Тема лаунчера": "Launcher theme",
    "Пит-уолл": "Pit Wall",
    "Полночь": "Midnight",
    "Медь": "Copper",
    "Панели оверлея": "Overlay panels",
    "Предпросмотр заставки": "Intro preview",
    "Воспроизвести": "Play",
    "Открыть сессию": "Open session",
    "Нет свежих данных": "No recent data",
})

EN_PREFIX.extend([
    ("Запустить оверлей (", "Start overlay ("), ("Сохранено: ", "Saved: "), ("Стёрто карт: ", "Maps erased: "),
    ("Рядом с лаунчером не найден ", "Next to the launcher this file was not found: "),
    ("Сейчас запущено похожее: ", "Similar processes running now: "), ("Ошибка записана в logs/launcher-error.log:", "The error was written to logs/launcher-error.log:"),
    ("среднее (", "average ("), ("Запускаю ", "Starting "), ("Не найден файл игры: ", "Game file not found: "),
])
EN_SUFFIX[:] = [(" км/ч", " km/h"), (" кр.)", " laps)"), (" кр.", " laps"), (" л", " L"), (" м", " m")]


def en_rest(s):
    """Переводит хвосты вроде « кр.)», « л», « м» в числовых подписях."""
    for ru, en in EN_SUFFIX:
        if s.endswith(ru):
            return s[:-len(ru)] + en
    return s


def translate_tree(widget):
    """Переводит подписи всех виджетов внутри (кнопки, надписи, рамки, переключатели)."""
    if LANG == "ru":
        return
    try:
        kids = widget.winfo_children()
    except tk.TclError:
        return
    for w in kids:
        try:
            txt = w.cget("text")
        except (tk.TclError, AttributeError):
            txt = ""
        if isinstance(txt, str) and txt:
            new = tr(txt)
            if new != txt:
                try:
                    w.configure(text=new)
                except tk.TclError:
                    pass
        translate_tree(w)


class TrCanvas(tk.Canvas):
    """Холст предпросмотра: подписи на нём тоже переводятся."""

    def create_text(self, *a, **k):
        if "text" in k and LANG != "ru":
            t = tr(k["text"])
            if t == k["text"] and isinstance(t, str) and t.endswith(" м"):
                t = t[:-2] + " m"
            k["text"] = t
        return super().create_text(*a, **k)


def mb_info(title, msg):
    return messagebox.showinfo(tr(title), tr(msg))


_WHEEL = {"areas": [], "root": None}


def enable_wheel(canvas, area):
    """Колесо мыши листает canvas, когда курсор над area (работает и над вложенными виджетами)."""
    root = canvas.winfo_toplevel()
    _WHEEL["areas"].append((canvas, area))
    if _WHEEL["root"] is not root:
        _WHEEL["root"] = root

        def handler(e):
            try:
                w = root.winfo_containing(e.x_root, e.y_root)
            except (KeyError, tk.TclError):
                return
            while w is not None:
                for cv, ar in list(_WHEEL["areas"]):
                    try:
                        alive = cv.winfo_exists() and ar.winfo_exists()
                    except tk.TclError:
                        alive = False
                    if not alive:
                        _WHEEL["areas"].remove((cv, ar))
                    elif w is ar:
                        if cv.yview() != (0.0, 1.0):
                            cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
                        return "break"
                w = getattr(w, "master", None)
        root.bind_all("<MouseWheel>", handler)


def mb_error(title, msg):
    return messagebox.showerror(tr(title), tr(msg))


def stats_dir_usage(folder):
    """(число файлов, их размер в байтах) в папке статистики: сессии *.json и всё в подпапках (телеметрия кругов)."""
    n = size = 0
    for root, _, files in os.walk(folder):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(root, f))
                n += 1
            except OSError:
                pass
    return n, size


def clear_stats_dir(folder):
    """Удаляет содержимое папки статистики, саму папку оставляет. Возвращает, сколько файлов удалить не удалось."""
    bad = 0
    for root, dirs, files in os.walk(folder, topdown=False):
        for f in files:
            try:
                os.remove(os.path.join(root, f))
            except OSError:
                bad += 1
        if root != folder:
            try:
                os.rmdir(root)
            except OSError:
                pass
    return bad


def mb_yesno(title, msg):
    return messagebox.askyesno(tr(title), tr(msg))


def mb_yesnocancel(title, msg):
    return messagebox.askyesnocancel(tr(title), tr(msg))


# ---------------------------------------------------------------------------
# ярлык на рабочем столе
# ---------------------------------------------------------------------------
SHORTCUT_NAME = "Yassno Overlay.lnk"


def desktop_dirs():
    """Папки рабочего стола (личная и общая) — с учётом переноса в OneDrive."""
    out = []
    if os.name != "nt":
        return out
    try:
        import ctypes
        for csidl in (0x10, 0x19):                       # DESKTOPDIRECTORY, COMMON_DESKTOPDIRECTORY
            buf = ctypes.create_unicode_buffer(520)
            if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
                out.append(buf.value)
    except Exception:
        pass
    return out


def shortcut_exists():
    for d in desktop_dirs():
        try:
            if any(n.lower().startswith("yassno") and n.lower().endswith(".lnk") for n in os.listdir(d)):
                return True
        except OSError:
            pass
    return False


def make_icon():
    """Значок ярлыка рядом с лаунчером (рисуется один раз). Возвращает путь или пустую строку."""
    path = os.path.join(HERE, "yassno.ico")
    if os.path.isfile(path):
        return path
    try:
        from PIL import Image, ImageDraw, ImageFont
        S = 256
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((8, 8, S - 8, S - 8), radius=52, fill=(22, 27, 36, 255), outline=(60, 70, 88, 255), width=4)
        d.rounded_rectangle((34, 54, 52, S - 54), radius=6, fill=(229, 50, 45, 255))
        font = None
        for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
            try:
                font = ImageFont.truetype(name, 150)
                break
            except OSError:
                pass
        if font is not None:
            d.text((S // 2 + 12, S // 2 + 4), "Y", fill=(242, 244, 248, 255), font=font, anchor="mm")
        im.save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        return path
    except Exception:
        return ""


def create_desktop_shortcut():
    """Создаёт ярлык лаунчера на рабочем столе (через PowerShell, без доп. программ). Возвращает (успех, сообщение)."""
    if os.name != "nt":
        return False, "Ярлыки на рабочем столе создаются только в Windows."
    dirs = desktop_dirs()
    if not dirs:
        return False, "Не удалось найти рабочий стол."
    env = dict(os.environ, YO_LNK=os.path.join(dirs[0], SHORTCUT_NAME), YO_EXE=gui_python(), YO_ARG='"%s"' % os.path.join(HERE, "yassno_launcher.py"),
               YO_DIR=HERE, YO_ICO=make_icon())
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:YO_LNK);$s.TargetPath=$env:YO_EXE;$s.Arguments=$env:YO_ARG;"
          "$s.WorkingDirectory=$env:YO_DIR;if($env:YO_ICO){$s.IconLocation=$env:YO_ICO};$s.Description='Yassno Overlay';$s.Save()")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, capture_output=True, timeout=30,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except Exception as e:
        return False, "Не получилось создать ярлык: %s" % e
    if r.returncode != 0 or not os.path.isfile(env["YO_LNK"]):
        return False, "Не получилось создать ярлык: %s" % (r.stderr or b"").decode("utf-8", "replace").strip()[:200]
    return True, "Ярлык «Yassno Overlay» создан на рабочем столе."



# ---------------------------------------------------------------------------
# запуск вместе с Windows
# ---------------------------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "YassnoOverlayLauncher"


def gui_python():
    exe = sys.executable or "python"
    if exe.lower().endswith("python.exe"):
        w = exe[:-10] + "pythonw.exe"
        if os.path.isfile(w):
            return w
    return exe


def set_win_start(on, minimized=False):
    """Добавляет или убирает лаунчер из автозагрузки Windows (раздел реестра текущего пользователя)."""
    try:
        import winreg
    except ImportError:
        return False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if on:
                cmd = f'"{gui_python()}" "{os.path.join(HERE, "yassno_launcher.py")}"' + (" --minimized" if minimized else "")
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def win_start_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except (ImportError, OSError):
        return False


# ---------------------------------------------------------------------------
# значок в трее (нужны пакеты pystray и pillow; без них окно просто сворачивается)
# ---------------------------------------------------------------------------
def tray_supported():
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def make_tray(on_show, on_stop, on_quit, running_game):
    import pystray
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=(31, 157, 79, 255))
    d.rectangle((22, 18, 42, 46), fill=(255, 255, 255, 255))
    menu = pystray.Menu(
        pystray.MenuItem(tr("Открыть лаунчер"), lambda *a: on_show(), default=True),
        pystray.MenuItem(tr("Остановить оверлей"), lambda *a: on_stop()),
        pystray.MenuItem(tr("Выход"), lambda *a: on_quit()))
    return pystray.Icon("yassno", img, "Yassno Overlay", menu)


class Tip:
    """Подсказка при наведении: появляется через полсекунды, пропадает при уходе курсора."""
    def __init__(self, widget, text):
        self.w, self.text, self.tw, self.job = widget, text, None, None
        widget.bind("<Enter>", self.on_enter, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def on_enter(self, e=None):
        self.hide()
        self.job = self.w.after(450, self.show)

    def show(self):
        if self.tw is not None or not self.text:
            return
        try:
            x, y = self.w.winfo_pointerx() + 14, self.w.winfo_pointery() + 18
            self.tw = tw = tk.Toplevel(self.w)
            tw.overrideredirect(True)
            tw.attributes("-topmost", True)
            tk.Label(tw, text=tr(self.text), bg="#fff7d6", fg="#1b1f26", relief="solid", bd=1, justify="left",
                     wraplength=320, font=("Segoe UI", 9), padx=8, pady=5).pack()
            tw.geometry(f"+{x}+{y}")
        except tk.TclError:
            self.tw = None

    def hide(self, e=None):
        if self.job:
            try:
                self.w.after_cancel(self.job)
            except (tk.TclError, ValueError):
                pass
            self.job = None
        if self.tw is not None:
            try:
                self.tw.destroy()
            except tk.TclError:
                pass
            self.tw = None


TIPS = {
    "Отрисовка карты": "Rust используется в закреплённой полной карте, когда схема трассы готова.",
    "Отрисовка панелей": "Rust используется в закреплённых панелях: микро-сектора, шины, часы, таймер сессии, журнал кругов, пит-стоп и соперники.",
    "Шрифт": "Шрифт всех панелей оверлея. «(авто)» — Bahnschrift или Segoe UI.",
    "Размер шрифта": "Базовый размер текста. Остальные размеры панелей считаются от него.",
    "Скрывать оверлей, когда машина в гараже": "Оверлей пропадает в гараже и в меню и возвращается на трассе.",
    "Записывать статистику сессий": "Сохраняет итоги сессий в раздел «Статистика» лаунчера.",
    "Тема оверлеев": "Светлая или тёмная палитра для всех панелей сразу. Цвета потом можно подправить вручную.",
    "Стиль окон": "Форма углов и цветная метка у заголовков панелей.",
    "Режим прозрачности": "В режиме «Только фон» у закреплённых панелей текст и значки остаются чёткими. При перемещении меняется непрозрачность всей панели.",
    "Раскладки окон": "Запоминать положение и размеры окон отдельно для практики, квалификации, гонки или класса машины.",
    "Размер радара": "Масштаб окна радара.",
    "Дальность, м": "На каком расстоянии от тебя радар начинает показывать машины.",
    "Плавное проявление при приближении": "Машина появляется на радаре постепенно, а не резко.",
    "Красные дуги, когда машина сбоку": "Красные дуги по краю радара, если соперник рядом сбоку.",
    "Вид": "Как выглядит панель. Меняется сразу в предпросмотре.",
    "Вид руля": "Рисунок руля в панели ввода.",
    "Сравнивать": "С каким кругом сравнивается текущий: лучшим или предыдущим.",
    "Зелёный горит, секунд": "Сколько секунд после старта горят зелёные огни.",
}
ADV_CARDS = ("Цвета", "Бегущая строка", "Шапка таблицы", "Выделение в таблице", "Оформление")                 # в простом виде эти разделы прячутся (поиск и кнопка «Все настройки» показывают их)
NAV_ICONS = {"general": "⚙", "standings": "≡", "relative": "⇅", "gaps": "⚔", "pedals": "◔", "speedo": "◎", "delta": "Δ",
             "micro": "▦", "bestlap": "★", "fuel": "◍", "tyres": "◐", "engine": "✦", "limiter": "⚑", "pitplan": "⏱", "trackmap": "⌖",
             "radar": "◉", "weather": "☁", "lights": "●", "laplog": "☰", "alerts": "⚠", "sesstime": "◷", "clock": "◷"}
NAV_TIPS = {
    "general": "Шрифт, тема, цвета, готовые наборы и список панелей.", "standings": "Таблица позиций: колонки, строки, режимы.",
    "relative": "Соседи спереди и сзади с отрывом.", "pedals": "Педали, руль, передача и шифт-лайт.",
    "trackmap": "Карта трассы с машинами и направлением ветра.", "radar": "Круговой радар: кто рядом сбоку, спереди и сзади.",
    "weather": "Температура трассы и воздуха, влажность, дождь.", "lights": "Стартовые огни перед стартом гонки.",
    "limiter": "Индикатор пит-лимитера.", "fuel": "Топливо, расход и сколько кругов хватит.",
    "delta": "Разница времени с лучшим кругом по ходу круга.", "alerts": "Флаги, штрафы и последний круг.",
    "tyres": "Износ и температура шин и тормозов.", "pitplan": "План пит-стопа и темп стинта.",
    "gaps": "Отрыв до соперников спереди и сзади и тренд.", "engine": "Температуры двигателя и расход.",
    "bestlap": "Всплывающий лучший круг гонки: время и кто проехал.", "sesstime": "Сколько осталось до конца сессии.", "clock": "Локальное время ПК.", "speedo": "Спидометр: шесть видов приборов.", "laplog": "Последние круги с дельтой и температурой, плюс лучший круг.",
}


_PV_TRACK = {"t": 0.0, "d": None}


def pv_track(n=60):
    """Самая свежая сохранённая карта трассы, ужатая до n точек (нормализована к -1..1), для предпросмотра.
    Возвращает (имя, [(x, y), ...]) или None, если карт ещё нет."""
    try:
        files = [os.path.join(MAP_DIR, f) for f in os.listdir(MAP_DIR) if f.lower().endswith(".json")]
        newest = max(files, key=os.path.getmtime) if files else None
        stamp = os.path.getmtime(newest) if newest else -1.0
    except OSError:
        return None
    if newest is None:
        return None
    if _PV_TRACK["t"] == stamp and _PV_TRACK["d"] is not None:
        return _PV_TRACK["d"]
    out = None
    try:
        with open(newest, encoding="utf-8") as f:
            d = json.load(f)
        pts = [(float(a), float(b)) for a, b in d["points"]]
        if len(pts) >= 20:
            seg = [0.0]
            for i in range(1, len(pts) + 1):
                a, b = pts[i - 1], pts[i % len(pts)]
                seg.append(seg[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
            tot = seg[-1] or 1.0
            res, j = [], 0
            for k in range(n):
                t = tot * k / n
                while j < len(pts) - 1 and seg[j + 1] < t:
                    j += 1
                a, b = pts[j], pts[(j + 1) % len(pts)]
                L = (seg[j + 1] - seg[j]) or 1.0
                u = (t - seg[j]) / L
                res.append((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u))
            xs, ys = [p[0] for p in res], [p[1] for p in res]
            cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
            sc = max(max(xs) - min(xs), max(ys) - min(ys)) / 2 or 1.0
            name = str(d.get("track") or os.path.splitext(os.path.basename(newest))[0])
            out = (name, [((x - cx) / sc, (y - cy) / sc) for x, y in res])
    except (OSError, ValueError, KeyError, TypeError):
        out = None
    _PV_TRACK["t"], _PV_TRACK["d"] = stamp, out
    return out


SHADOWS = True                                          # «Тени у карточек» в настройках лаунчера (нужен Pillow)
_SHADOW_CACHE = {}


def shadow_image(master, w, h, r, m, bg):
    """Мягкая тень под скруглённую карточку размером w×h с полями m (Pillow). Нет Pillow — None, карточка без тени.
    Картинки кэшируются по размеру: одинаковые карточки не пересчитываются."""
    if not valid_hex(bg):
        return None
    key = (id(master.tk), w, h, r, m, bg.lower(), UI_THEME_NAME)        # картинка живёт в интерпретаторе Tk своего окна
    img = _SHADOW_CACHE.get(key)
    if img is not None:
        return img
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageTk
    except Exception:                                    # noqa: BLE001
        return None
    try:
        dark = UI_THEME_NAME != "light"
        k = 0.85 if dark else 0.22                     # на тёмном фоне тень должна быть плотнее, иначе её не видно
        dy = max(1, m // 3)
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((m, m + dy, w - m - 1, h - m - 1 + dy), radius=r, fill=int(255 * k))
        mask = mask.filter(ImageFilter.GaussianBlur(max(1, m * 0.55)))
        base = Image.new("RGB", (w, h), bg)
        shade = Image.new("RGB", (w, h), "#000000" if dark else "#1b2230")
        pic = ImageTk.PhotoImage(Image.composite(shade, base, mask), master=master)
    except Exception:                                    # noqa: BLE001
        return None
    if len(_SHADOW_CACHE) > 160:
        _SHADOW_CACHE.clear()
    _SHADOW_CACHE[key] = pic
    return pic


def style_titlebar(root):
    """Windows 10/11: заголовок окна в цвет темы лаунчера (тёмный заголовок, цвет полосы и рамки как у фона)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_int(1 if UI_THEME_NAME != "light" else 0)
        for attr in (20, 19):                          # DWMWA_USE_IMMERSIVE_DARK_MODE (новые и старые сборки Windows 10)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark)) == 0:
                break

        def colorref(c):
            return ctypes.c_int(int(c[5:7], 16) << 16 | int(c[3:5], 16) << 8 | int(c[1:3], 16))
        for attr, col in ((35, UI_BG), (34, UI_BORDER), (36, UI_FG)):   # заголовок, рамка, текст — только Windows 11
            v = colorref(col)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:                                    # noqa: BLE001
        pass


class RoundBox(tk.Canvas):
    """Скруглённая рамка: внутрь кладутся виджеты через .inner; высота подстраивается под содержимое."""

    def __init__(self, parent, radius=12, fill=None, border=None, outer=None, m=1, autow=True, fillh=False, shadow=0):
        self.autow, self.fillh = autow, fillh
        self.shadow = shadow if shadow and SHADOWS else 0      # 2.13: мягкая тень вокруг рамки (поля под неё — m)
        if self.shadow:
            m = max(m, self.shadow)
        self.fill, self.border, self.rad, self.m = fill or UI_BG, border or UI_BORDER, radius, m
        super().__init__(parent, bg=outer or UI_BG, highlightthickness=0, borderwidth=0, height=20)
        self.inner = tk.Frame(self, bg=self.fill)
        self.off = m + 1 + max(2, radius // 3)                  # отступ, чтобы углы внутренней рамки не закрывали скругление
        self._win = self.create_window(self.off, self.off, window=self.inner, anchor="nw")
        self.bind("<Configure>", self._redraw)
        self.inner.bind("<Configure>", self._fit)

    def _fit(self, e=None):
        h = self.inner.winfo_reqheight() + 2 * self.off
        if abs(int(self.cget("height")) - h) > 0:
            self.configure(height=h)
        if self.autow:
            w = self.inner.winfo_reqwidth() + 2 * self.off
            if getattr(self, "_wlast", None) != w:
                self._wlast = w
                self.configure(width=w)

    def _redraw(self, e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 8:
            return
        self.delete("box")
        r, m = self.rad, self.m
        if self.shadow:
            img = shadow_image(self, w, h, r, self.m, str(self.cget("bg")))
            if img is not None:
                self._shimg = img
                self.create_image(0, 0, image=img, anchor="nw", tags="box")
        x0, y0, x1, y1 = m, m, w - m - 1, h - m - 1
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        self.create_polygon(pts, smooth=True, fill=self.fill, outline=self.border, tags="box")
        self.tag_lower("box")
        self.itemconfigure(self._win, width=max(1, w - 2 * self.off))
        if self.fillh:
            self.itemconfigure(self._win, height=max(1, h - 2 * self.off))


class _SecInner(ttk.Frame):
    """Внутренняя часть раздела: pack/grid относятся к скруглённой рамке вокруг неё."""
    def pack(self, **kw):
        self._outer.pack(**kw)

    def grid(self, **kw):
        self._outer.grid(**kw)

    def pack_forget(self):
        self._outer.pack_forget()

    def grid_remove(self):
        self._outer.grid_remove()


def section(parent, title):
    """Раздел настроек в скруглённой рамке с заголовком (страницы лаунчера, в одном стиле с карточками оверлея)."""
    rb = RoundBox(parent, radius=14, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.18), shadow=8)
    tk.Label(rb.inner, text=tr(title), bg=UI_BG, fg=UI_FG, font=("Segoe UI Semibold", 11), anchor="w",
             padx=12, pady=10).pack(fill="x")
    inner = _SecInner(rb.inner, padding=(8, 0, 6, 8))
    inner._outer = rb
    ttk.Frame.pack(inner, fill="x")
    return inner


class Intro:
    """Заставка при запуске лаунчера: циферблат с разгоном стрелки, надпись по буквам, затем шторка уходит вверх.
    Клик или любая клавиша пропускают. Выключается в «Настройках лаунчера»."""
    DUR = 2.3
    REVEAL = 0.55

    def __init__(self, root, w=1240, h=700):
        self.root, self.hw, self.hh = root, w, h
        self.t0 = None
        self.done = False
        self.cv = tk.Canvas(root, bg=UI_BG, highlightthickness=0, bd=0, takefocus=1)
        self.cv.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.lift(self.cv)
        self.cv.bind("<Button-1>", self.finish)
        self.cv.bind("<Key>", self.finish)
        try:
            self.cv.focus_set()
            root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.f1 = tkfont.Font(family="Segoe UI Semibold", size=44)
        self.f2 = tkfont.Font(family="Segoe UI", size=15)
        self.f3 = tkfont.Font(family="Segoe UI", size=10)
        try:                                             # первый кадр заставки рисуем и показываем, пока окно ещё прозрачное, и только потом открываем окно
            self.draw(0.0)
            root.update()
            root.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        self.after_id = self.root.after(16, self.tick)

    @staticmethod
    def clamp(x):
        return 0.0 if x < 0 else 1.0 if x > 1 else x

    @classmethod
    def ease_out(cls, x):
        x = cls.clamp(x)
        return 1 - (1 - x) ** 3

    @classmethod
    def ease_in(cls, x):
        x = cls.clamp(x)
        return x ** 3

    def tick(self):
        if self.done:
            return
        now = time.monotonic()
        if self.t0 is None:                              # отсчёт с первого кадра: время сборки интерфейса не съедает анимацию
            self.t0 = now
        t = now - self.t0
        if t >= self.DUR:
            self.finish()
            return
        self.draw(t)
        self.after_id = self.root.after(16, self.tick)

    def finish(self, e=None):
        if self.done:
            return
        self.done = True
        try:
            self.root.after_cancel(self.after_id)
        except Exception:
            pass
        try:
            self.cv.destroy()
            self.root.attributes("-alpha", 1.0)
        except tk.TclError:
            pass

    def spaced(self, cv, text, font, cx, y, gap, t, t0, step, col_to, rise=18):
        """Надпись по буквам: каждая выезжает снизу и проявляется из фона."""
        widths = [font.measure(ch) for ch in text]
        total = sum(widths) + gap * (len(text) - 1)
        x = cx - total / 2.0
        for i, ch in enumerate(text):
            q = self.ease_out((t - (t0 + step * i)) / 0.38)
            if q > 0:
                cv.create_text(x + widths[i] / 2.0, y + (1 - q) * rise, text=ch, font=font, fill=mix(UI_BG, col_to, q))
            x += widths[i] + gap

    def draw(self, t):
        cv = self.cv
        W = cv.winfo_width() if cv.winfo_width() > 50 else self.hw
        H = cv.winfo_height() if cv.winfo_height() > 50 else self.hh
        cv.delete("all")
        cx, cy = W / 2.0, H / 2.0 - 46
        R = max(70, min(W, H) * 0.17)
        # шторка: в конце весь экран уезжает вверх
        rv = self.ease_in((t - (self.DUR - self.REVEAL)) / self.REVEAL)
        try:
            cv.place_configure(y=int(-rv * H))
        except tk.TclError:
            return
        p = self.ease_out(t / 1.05)                      # заполнение дуги
        glow = mix(UI_BG, UI_ACCENT, 0.18)
        cv.create_arc(cx - R, cy - R, cx + R, cy + R, start=210, extent=-240, style="arc", outline=mix(UI_BG, UI_DIM, 0.35 * self.ease_out(t / 0.4)), width=3)
        n = 33
        for i in range(n):                               # риски шкалы
            f = i / float(n - 1)
            if f > p + 0.001:
                break
            a = math.radians(210 - 240 * f)
            big = i % 4 == 0
            r1, r2 = R + 10, R + (24 if big else 17)
            head = max(0.0, 1 - (p - f) * 5)             # риски у «головы» горят ярче
            col = mix(mix(UI_BG, UI_DIM, 0.8), UI_ACCENT, min(1.0, 0.25 + head))
            cv.create_line(cx + r1 * math.cos(a), cy - r1 * math.sin(a), cx + r2 * math.cos(a), cy - r2 * math.sin(a), fill=col, width=3 if big else 2)
        if p > 0:
            cv.create_arc(cx - R, cy - R, cx + R, cy + R, start=210, extent=-240 * p, style="arc", outline=glow, width=14)
            cv.create_arc(cx - R, cy - R, cx + R, cy + R, start=210, extent=-240 * p, style="arc", outline=UI_ACCENT, width=5)
        # стрелка: разгон до красной зоны и возврат на «холостые»
        nf = self.ease_out(t / 0.95) if t < 1.0 else 1 - 0.38 * self.ease_out((t - 1.0) / 0.45)
        a = math.radians(210 - 240 * nf)
        L = R * 0.86
        cv.create_line(cx, cy, cx + L * math.cos(a), cy - L * math.sin(a), fill=UI_FG, width=4, capstyle="round")
        cv.create_oval(cx - 9, cy - 9, cx + 9, cy + 9, fill=UI_BG, outline=UI_ACCENT, width=3)
        # надпись
        ty = cy + R + 78
        self.spaced(cv, "YASSNO", self.f1, cx, ty, 16, t, 0.35, 0.075, UI_FG)
        self.spaced(cv, "OVERLAY", self.f2, cx, ty + 50, 12, t, 1.0, 0.05, UI_ACCENT, 10)
        lw = self.ease_out((t - 1.25) / 0.5) * 150           # линия расходится от центра
        if lw > 1:
            cv.create_line(cx - lw, ty + 78, cx + lw, ty + 78, fill=UI_ACCENT, width=2)
        q = self.ease_out((t - 1.45) / 0.4)
        if q > 0:
            cv.create_text(cx, ty + 98, text="v" + APP_VERSION, font=self.f3, fill=mix(UI_BG, UI_DIM, q))


class NavSwitch(tk.Canvas):
    """2.14: индикатор в левом меню — маленький тумблер вместо точки. Понимает тот же config, что и прежняя метка:
    text="●" — включено (цвет акцента), "○" — выключено, "" — пусто; bg — фон строки."""
    W, H = 26, 16

    def __init__(self, parent, text="", bg=None, **kw):
        self._txt = text
        super().__init__(parent, width=self.W + 12, height=self.H, bg=bg or UI_PANEL, highlightthickness=0, borderwidth=0)
        ACCENT_DRAWN.add(self)
        self.draw()

    def configure(self, cnf=None, **kw):
        if cnf is None and not kw:
            return super().configure()
        kw = dict(cnf or {}, **kw)
        redraw = "text" in kw or "bg" in kw or "background" in kw
        if "text" in kw:
            self._txt = kw.pop("text")
        for k in ("fg", "foreground", "font", "padx", "pady"):
            kw.pop(k, None)
        if kw:
            super().configure(**kw)
        if redraw:
            self.draw()

    config = configure

    def cget(self, key):
        return self._txt if key == "text" else super().cget(key)

    def draw(self):
        try:
            self.delete("all")
            want = self.W + 12 if self._txt in ("●", "○") else 6
            if int(super().cget("width")) != want:
                super().configure(width=want)
            if self._txt not in ("●", "○"):
                return
            on = self._txt == "●"
            bg = str(super().cget("bg"))
            col = UI_ACCENT if on else UI_OFF
            W, H, x0 = self.W, self.H, 4
            r = H / 2
            self.create_oval(x0, 0, x0 + H, H, fill=col, outline=col)
            self.create_oval(x0 + W - H, 0, x0 + W, H, fill=col, outline=col)
            self.create_rectangle(x0 + r, 0, x0 + W - r, H, fill=col, outline=col)
            kx = x0 + (W - r if on else r)
            knob = UI_ACCENT_FG if on else (UI_KNOB_OFF if valid_hex(bg) else "#9aa3b2")
            self.create_oval(kx - r + 3, 3, kx + r - 3, H - 3, fill=knob, outline="")
        except tk.TclError:
            pass


def nav_search(parent, var, bg):
    """2.14: поле поиска в левом меню — значок лупы и подсказка, пока поле пустое."""
    box = tk.Frame(parent, bg=UI_FIELD, highlightthickness=1, highlightbackground=UI_BORDER, highlightcolor=UI_BORDER)
    tk.Label(box, text="⌕", bg=UI_FIELD, fg=UI_DIM, font=("Segoe UI Symbol", 12), bd=0).pack(side="left", padx=(8, 2))
    e = tk.Entry(box, textvariable=var, bg=UI_FIELD, fg=UI_FG, insertbackground=UI_FG, relief="flat", highlightthickness=0,
                 font=("Segoe UI", 10), bd=0)
    e.pack(side="left", fill="x", expand=True, ipady=5, padx=(2, 8))
    ph = tk.Label(box, text=tr("Поиск панели"), bg=UI_FIELD, fg=UI_DIM, font=("Segoe UI", 10), bd=0, cursor="xterm")
    ph.bind("<Button-1>", lambda ev: e.focus_set())

    def sync(*a):
        try:
            if var.get() or e == e.focus_get():
                ph.place_forget()
            else:
                ph.place(in_=e, x=1, rely=0.5, anchor="w")
        except (tk.TclError, KeyError):
            pass
    var.trace_add("write", sync)
    e.bind("<FocusIn>", sync, add="+")
    e.bind("<FocusOut>", sync, add="+")
    e.bind("<Escape>", lambda ev: var.set(""), add="+")
    box.after_idle(sync)
    return box, e


class StatusChip(tk.Canvas):
    """Чип статуса в шапке: скруглённая плашка с точкой и текстом. Состояния: on — зелёный, wait — жёлтый
    (оба с пульсирующей точкой), off — серый."""
    H = 28

    def __init__(self, parent, bg=None, max_width=None):
        super().__init__(parent, height=self.H, width=10, bg=bg or UI_BG, highlightthickness=0, borderwidth=0)
        self._no_tint = True
        self.max_width = max_width
        self._height = self.H
        self.font = tkfont.Font(family="Segoe UI Semibold", size=10)
        self.text, self.state = "", "off"

    def color(self):
        return {"on": UI_GREEN, "wait": "#f5b921"}.get(self.state, UI_OFF)

    def set(self, text, state):
        if (text, state) == (self.text, self.state) and self.find_all():
            return
        self.text, self.state = text, state
        self.draw()

    def draw(self):
        try:
            self.delete("all")
            col, H, live = self.color(), self.H, self.state != "off"
            w = 44 + max(self.font.measure(line) for line in self.text.split("\n"))
            if self.max_width is not None:
                w = min(w, self.max_width)
            label = self.create_text(30, 0, text=self.text, anchor="nw", width=w - 43,
                                     font=self.font, fill=mix(UI_FG, col, 0.2) if live else UI_DIM)
            _, y0, _, y1 = self.bbox(label)
            self._height = H = max(H, y1 - y0 + 10)
            self.config(width=w, height=H)
            self.fillc = mix(UI_BG, col, 0.12) if live else UI_BG
            r, x0, y0, x1, y1 = self.H / 2 - 1, 1, 1, w - 2, H - 2
            pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
                   x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
            self.create_polygon(pts, smooth=True, fill=self.fillc, outline=mix(UI_BORDER, col, 0.6) if live else mix(UI_BORDER, UI_DIM, 0.35))
            cy = H / 2
            self.create_oval(11, cy - 5, 21, cy + 5, outline=col, width=1, tags="ring", state="hidden")
            self.create_oval(12, cy - 4, 20, cy + 4, fill=col, outline="", tags="dot")
            self.itemconfigure(label, anchor="w")
            self.coords(label, 30, cy)
            self.tag_raise(label)
        except tk.TclError:
            pass

    def pulse(self, ph):
        """Кадр пульса, ph от 0 до 1: от точки расходится и гаснет кольцо, сама точка чуть «дышит»."""
        if self.state == "off":
            return
        try:
            col, cy = self.color(), self._height / 2
            r = 4 + 6.5 * ph
            self.coords("ring", 16 - r, cy - r, 16 + r, cy + r)
            self.itemconfigure("ring", state="normal", outline=mix(col, self.fillc, min(1.0, ph * 1.15)))
            self.itemconfigure("dot", fill=mix(col, "#ffffff", 0.35 * (1.0 - ph) ** 2))
        except tk.TclError:
            pass


class Toggle(tk.Frame):
    """Переключатель-«пилюля»: цвета акцента с ползунком справа — включено, серый с ползунком слева — выключено."""
    W, H = 38, 22

    def __init__(self, parent, text, var, bg=None, command=None, font=("Segoe UI", 10)):
        bg = bg or UI_BG
        super().__init__(parent, bg=bg, cursor="hand2")
        self.var, self.command, self.bg = var, command, bg
        self.cv = tk.Canvas(self, width=self.W, height=self.H, bg=bg, highlightthickness=0, cursor="hand2")
        self.cv.pack(side="left")
        self.lbl = tk.Label(self, text=text, bg=bg, fg=UI_FG, font=font, cursor="hand2", anchor="w")
        self.lbl.pack(side="left", padx=(8, 0))
        for w in (self, self.cv, self.lbl):
            w.bind("<Button-1>", self.flip)
        self._tid = var.trace_add("write", lambda *a: self.on_var())
        self.bind("<Destroy>", self.on_destroy)
        ACCENT_DRAWN.add(self)
        try:
            self.pos = 1.0 if var.get() else 0.0             # положение ползунка: 0 — выключено, 1 — включено
        except tk.TclError:
            self.pos = 0.0
        self.draw()

    def on_var(self):
        try:
            to = 1.0 if self.var.get() else 0.0
        except tk.TclError:
            return
        p0 = self.pos
        if abs(to - p0) < 1e-6 or not self.winfo_viewable():
            self.pos = to
            self.draw()
            return

        def step(p):
            self.pos = p0 + (to - p0) * p
            self.draw()
        animate(self, "knob", 140, step)

    def on_destroy(self, e=None):
        if e is not None and e.widget is not self:
            return
        try:
            self.var.trace_remove("write", self._tid)
        except (tk.TclError, ValueError, AttributeError):
            pass

    def flip(self, e=None):
        self.var.set(not self.var.get())
        if self.command:
            self.command()

    def draw(self):
        try:
            on = bool(self.var.get())
            pos = max(0.0, min(1.0, getattr(self, "pos", 1.0 if on else 0.0)))
            c, W, H = self.cv, self.W, self.H
            c.delete("all")
            r = H / 2
            col = mix(UI_OFF, UI_ACCENT, pos)
            c.create_oval(1, 1, H - 1, H - 1, fill=col, outline=col)
            c.create_oval(W - H + 1, 1, W - 1, H - 1, fill=col, outline=col)
            c.create_rectangle(r, 1, W - r, H - 1, fill=col, outline=col)
            kx = r + (W - 2 * r) * pos
            c.create_oval(kx - r + 4, 4, kx + r - 4, H - 4, fill=mix(UI_KNOB_OFF, UI_ACCENT_FG, pos), outline="")
            self.lbl.config(fg=UI_FG if on else UI_DIM)
        except tk.TclError:
            pass


AC_TITLES = [("AC", "Assetto Corsa", "Память игры: твоя машина, положения соперников на трассе (радар). Имён, классов и времён соперников нет."),
             ("ACC", "Assetto Corsa Competizione", "Память игры и Broadcasting API: твоя машина, таблица, релатив, радар, отрывы и времена всех машин."),
             ("EVO", "Assetto Corsa EVO", "Память игры (с версии 0.6): твоя машина. Соперники пока не подтверждены — игра в раннем доступе.")]


_PV_LOGOS = {}


def pv_logo(slug, size):
    """Цветной логотип марки для предпросмотра (те же файлы, что рисует оверлей)."""
    key = (slug, size)
    if key not in _PV_LOGOS:
        pic = None
        try:
            from PIL import Image, ImageTk
            fp = os.path.join(HERE, "logos", "c", slug + ".png")
            if os.path.isfile(fp):
                pic = ImageTk.PhotoImage(Image.open(fp).convert("RGBA").resize((size, size), Image.LANCZOS))
        except Exception:
            pic = None
        _PV_LOGOS[key] = pic
    return _PV_LOGOS[key]


class AcSoonPage(ttk.Frame):
    """Единая страница семейства Assetto Corsa (AC, ACC, EVO): пока описание, поддержка появится после проверки на реальных играх."""

    def __init__(self, parent, app):
        super().__init__(parent, padding=18)
        self.app = app
        ttk.Label(self, text="Assetto Corsa: AC, ACC и EVO — одна плашка", style="Head.TLabel").pack(anchor="w")
        ttk.Label(self, text="Оверлей будет сам определять, какая из трёх игр запущена, и работать с одним общим профилем настроек. "
                             "Поддержка в разработке: формат данных игр нужно проверить на реальных запусках.",
                  style="Dim.TLabel", wraplength=760, justify="left").pack(anchor="w", pady=(6, 14))
        for code, name, text in AC_TITLES:
            box = tk.Frame(self, bg=UI_PANEL, highlightthickness=1, highlightbackground=UI_BORDER)
            box.pack(fill="x", pady=4)
            tk.Label(box, text=code, bg=UI_PANEL, fg="#e22226", font=("Segoe UI Semibold", 14), width=5).pack(side="left", padx=(10, 4), pady=10)
            col = tk.Frame(box, bg=UI_PANEL)
            col.pack(side="left", fill="x", expand=True, pady=8)
            tk.Label(col, text=name, bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 11), anchor="w").pack(fill="x")
            tk.Label(col, text=text, bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), anchor="w", justify="left", wraplength=640).pack(fill="x")
        ttk.Label(self, text="Во всех трёх сработают панели по данным твоей машины: ввод и шифт-лайт, спидометр, шины, двигатель, топливо, "
                             "журнал кругов, дельта и предупреждения. Таблица и релатив — в ACC, радар — в ACC и AC.",
                  style="Dim.TLabel", wraplength=760, justify="left").pack(anchor="w", pady=(14, 0))


class Ets2Page(ttk.Frame):
    """Euro Truck Simulator 2: как у остальных игр — слева список панелей оверлея, по центру предпросмотр, справа настройки."""
    SIZES = [("300", 300), ("360", 360), ("450", 450), ("560", 560)]
    KEYSETS = {"numpad": "Num1–Num7, Num+ / Num−", "ctrlf": "Ctrl+F5 … Ctrl+F11", "custom": "Свои (кнопка «Назначить»)"}
    PAGES = [("general", "Игра и оформление"), ("mfd", "МФД"), ("dash", "Приборы"), ("trip", "Рейс и топливо"), ("map", "Карта"), ("convoy", "Конвой")]
    GROUPS = [("", ("general",)), ("Окна оверлея", ("mfd", "dash", "trip", "map", "convoy"))]
    ICONS = {"general": "⚙", "mfd": "▦", "dash": "◎", "trip": "◍", "map": "⌖", "convoy": "⇅"}
    WIN = {"mfd": "win_mfd", "dash": "win_dash", "trip": "win_trip", "map": "win_map", "convoy": "win_convoy"}
    NOTES = {"general": "Игра, плагин телеметрии, запуск оверлея и общий вид. Тема, прозрачность и единицы действуют на все окна.",
             "mfd": "Многофункциональный дисплей на 7 экранов: обзор, груз, урон, топливо, двигатель, рейс, карта. Экраны листаются клавишами прямо в игре.",
             "dash": "Приборы: пять видов. Выберите вид кнопками под предпросмотром — окно в игре поменяется сразу.",
             "trip": "Топливо, расстояние и время до цели, груз и повреждения одним окном.",
             "map": "Карта Европы с положением грузовика. Тайлы докачиваются из интернета по мере поездки и кэшируются в папке ets2_tiles.",
             "convoy": "Список друзей из конвоя TruckersMP: кто в сети, где и как далеко от вас."}
    RW = 500

    def __init__(self, parent, app):
        super().__init__(parent, padding=12)
        self.app = app
        self.proc = None
        self.busy = False
        self.cfg = ETS2.load_cfg() if ETS2 else {}
        self.v = {}
        self.key = "general"
        self.rows_ui = {}
        self.nav = None
        self.preview = None
        self.mfd_screen = 0
        if ETS2 is None:
            ttk.Label(self, text="Не найден файл yassno_ets2.py рядом с лаунчером.", style="Dim.TLabel").pack(anchor="w")
            return
        for k in ("win_mfd", "win_map", "win_dash", "win_trip", "win_convoy", "mph", "autostart", "hide_idle", "map_heading_up", "map_auto_zoom", "show_route"):
            self.v[k] = tk.BooleanVar(value=bool(self.cfg.get(k)))
        self.dir_var = tk.StringVar(value=self.cfg.get("game_dir", ""))
        self.keys_var = tk.StringVar(value=self.KEYSETS.get(self.cfg.get("mfd_keys", "numpad"), self.KEYSETS["numpad"]))
        self.size_var = tk.StringVar(value=str(int(self.cfg.get("map_size", 360))))
        self.convoy_var = tk.StringVar(value=self.cfg.get("convoy_ids", ""))
        self.alpha_var = tk.DoubleVar(value=float(self.cfg.get("alpha", 0.94)))
        self.dash_names = {n: label for n, label, _ in ETS2.DashWin.STYLES}
        self.dash_var = tk.StringVar(value=self.dash_names.get(self.cfg.get("dash_style", "classic"), self.dash_names["classic"]))
        self.wstyle_names = dict(ETS2.WIN_STYLE_NAMES)
        self.wstyle_var = tk.StringVar(value=self.wstyle_names.get(self.cfg.get("win_style", "classic"), self.wstyle_names["classic"]))
        self.build_nav()
        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, minsize=self.RW)
        self.rowconfigure(0, weight=1)
        # --- центр: запуск, заголовок, предпросмотр ---
        center = ttk.Frame(self)
        center.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        center.columnconfigure(0, weight=1)
        self.title = ttk.Label(center, text="", style="Title.TLabel")
        self.title.grid(row=0, column=0, sticky="w")
        self.note = ttk.Label(center, text="", style="Dim.TLabel", wraplength=640, justify="left")
        self.note.grid(row=1, column=0, sticky="w", pady=(2, 10))
        self.pbox = RoundBox(center, radius=16, fill=MOCK_BG, border=mix(UI_BORDER, UI_DIM, 0.3))
        self.pbox.grid(row=2, column=0, sticky="n")
        self.pwrap = tk.Canvas(self.pbox.inner, bg=MOCK_BG, highlightthickness=0, borderwidth=0, width=200, height=120)
        self.pwrap._no_tint = True                          # сцена «как в игре», окно оверлея лежит поверх неё
        self.pwrap.pack(padx=11, pady=11)
        self._pv_child, self._scene_key = None, None
        self.btn_bg = ttk.Button(center, style="Mini.TButton", width=0, command=self.app.toggle_pv_bg,
                                 text=tr("Фон: день") if self.app.cfg.get("pv_bg", "dark") == "light" else tr("Фон: ночь"))
        self.btn_bg.grid(row=0, column=0, sticky="e")
        Tip(self.btn_bg, "Фон предпросмотра: ночное или дневное шоссе — проверить, как окна читаются на тёмной и светлой картинке.")
        self.ctrl = ttk.Frame(center)
        self.ctrl.grid(row=3, column=0, sticky="w", pady=(10, 0))
        # --- снизу, как у остальных игр: сохранить слева, запуск/перемещение/«Ещё» справа, статус строкой ниже ---
        tk.Frame(self, bg=UI_BORDER, height=1).grid(row=1, column=0, columnspan=2, sticky="new", pady=(10, 0))
        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(21, 0))
        more = ttk.Menubutton(bar, text=tr("Ещё"), style="Ghost.TMenubutton")
        mm = tk.Menu(more, tearoff=0, bg=UI_PANEL, fg=UI_FG, activebackground=UI_ACCENT, activeforeground=UI_ACCENT_FG, bd=0, font=("Segoe UI", 10))
        mm.add_command(label=tr("Демо без игры"), command=lambda: self.start(True))
        mm.add_command(label=tr("Остановить оверлей"), command=self.stop)
        mm.add_separator()
        mm.add_command(label=tr("Сбросить положение окон"), command=self.reset_pos)
        more.configure(menu=mm)
        more.pack(side="right")
        ttk.Button(bar, text="Сохранить и перезапустить оверлей", style="Accent.TButton", command=lambda: self.start(False)).pack(side="right", padx=(0, 8))
        self.btn_save = ttk.Button(bar, text="Сохранить", command=self.save_click)
        self.btn_save.pack(side="right", padx=(0, 8))
        self.btn_start = ttk.Button(bar, text="Запустить оверлей (ETS2)", command=self.run_or_stop, style="Ghost.TButton")
        self.btn_start.pack(side="right", padx=(0, 20))
        self.btn_move = ttk.Button(bar, text="Двигать окна", command=self.toggle_move, style="Ghost.TButton")
        self.btn_move.pack(side="right", padx=(0, 8))
        Tip(self.btn_move, "Окна можно двигать мышью и растягивать за край или угол; красный крестик убирает окно.")
        self.run_lbl = ttk.Label(self, text="", style="Dim.TLabel")
        self.run_lbl.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        # --- справа: настройки страницы ---
        holder = ttk.Frame(self, width=self.RW)
        holder.grid(row=0, column=1, sticky="nsew")
        holder.grid_propagate(False)
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        self.scroll = tk.Canvas(holder, bg=UI_BG, highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(holder, orient="vertical", command=self.scroll.yview)
        self.scroll.configure(yscrollcommand=sb.set)
        self.scroll.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.settings = ttk.Frame(self.scroll)
        self.settings.columnconfigure(0, weight=1)
        win = self._swin = self.scroll.create_window(0, 0, window=self.settings, anchor="nw")
        self.scroll.bind("<Configure>", lambda e: self.scroll.itemconfigure(win, width=e.width))
        # область прокрутки — по размеру самих настроек, а не по bbox: иначе въезд страницы сбоку сдвигал бы вид
        self.settings.bind("<Configure>", lambda e: self.scroll.configure(scrollregion=(0, 0, e.width, e.height)))
        enable_wheel(self.scroll, holder)
        self.autodetect(quiet=True)
        self._procs = set()
        self.open_page("general")
        self.after(1500, self.tick)
        self.after(2500, self.poll_game)
        self.after(500, self.tick_preview)

    # ---- левый список ----
    def build_nav(self):
        nav = self.nav = tk.Frame(self.app.navhost, bg=UI_PANEL, width=268)
        nav.pack_propagate(False)
        tk.Label(nav, text="ПАНЕЛИ ОВЕРЛЕЯ", bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Semibold", 9), anchor="w").pack(fill="x", padx=20, pady=(12, 4))
        prog = tk.Frame(nav, bg=UI_PANEL)
        prog.pack(side="bottom", fill="x", pady=(0, 6))
        mid = tk.Frame(nav, bg=UI_PANEL)
        mid.pack(side="top", fill="both", expand=True)
        rpad = 4 if self.app.root.winfo_screenheight() < 1000 else 8

        def make_row(text, cmd, dot=True, parent=None, icon=""):
            row = tk.Frame(parent or mid, bg=UI_PANEL, cursor="hand2")
            row.pack(fill="x", padx=8)
            strip = tk.Frame(row, bg=UI_PANEL, width=2)
            strip.pack(side="left", fill="y")
            ic = tk.Label(row, text=icon, bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Symbol", 12), width=2, anchor="center", cursor="hand2")
            ic.pack(side="left", padx=(10, 0))
            row._icon = ic
            d = NavSwitch(row, text="", bg=UI_PANEL)
            d.pack(side="right")
            lbl = tk.Label(row, text=tr(text), bg=UI_PANEL, fg=UI_FG, font=("Segoe UI", 11), anchor="w", padx=8, pady=rpad)
            lbl.pack(side="left", fill="x", expand=True)
            for w in (row, lbl, d, strip, ic):
                w.bind("<Button-1>", lambda e: cmd())

            def hov(on, row=row, lbl=lbl, d=d):
                nav_hover(row, (row, lbl, d, row._icon), lbl, on)
            for w in (row, lbl, d, strip, ic):
                w.bind("<Enter>", lambda e, h=hov: h(True), add="+")
                w.bind("<Leave>", lambda e, h=hov: h(False), add="+")
            return row, lbl, d, strip
        titles = dict(self.PAGES)
        for gname, keys in self.GROUPS:
            if gname:
                tk.Label(mid, text=tr(gname).upper(), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Semibold", 9), anchor="w", padx=20, pady=6).pack(fill="x")
            for k in keys:
                self.rows_ui[k] = make_row(titles[k], lambda k=k: self.open_page(k), icon=self.ICONS.get(k, "•"))
        tk.Frame(prog, bg=UI_BORDER, height=1).pack(fill="x", padx=14, pady=(6, 0))
        tk.Label(prog, text="ПРОГРАММА", bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Semibold", 9), anchor="w").pack(fill="x", padx=20, pady=(8, 2))
        make_row("Статистика", self.app.show_stats, dot=False, parent=prog, icon="▤")
        make_row("Настройки лаунчера", self.app.show_settings, dot=False, parent=prog, icon="⚙")
        self.refresh_dots()

    def refresh_dots(self):
        for k, (row, lbl, dot, strip) in self.rows_ui.items():
            wk = self.WIN.get(k)
            dot.config(text=("●" if self.v[wk].get() else "○") if wk else "")
            sel = k == self.key
            bg = UI_FIELD if sel else UI_PANEL
            for w in (row, lbl, dot, row._icon):
                w.config(bg=bg)
            _nav_icon(row, sel)

    # ---- страницы ----
    def open_page(self, key):
        self.key = key
        self.title.config(text=tr(dict(self.PAGES)[key]))
        self.note.config(text=tr(self.NOTES[key]))
        for w in self.settings.winfo_children():
            w.destroy()
        for w in self.ctrl.winfo_children():
            w.destroy()
        for w in self.pwrap.winfo_children():
            w.destroy()
        self.preview = None
        self.map_cv = None
        self.plugin_lbl = None
        self.btn_install = None
        getattr(self, "page_" + key)()
        self.refresh_dots()
        self.scroll.yview_moveto(0)
        self.show_preview({"general": "dash"}.get(key, key))
        translate_tree(self.settings)
        slide_in(self.scroll, self._swin, self.title)

    def card(self, title):
        wrap = RoundBox(self.settings, radius=14, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.18))
        wrap.pack(fill="x", pady=(0, 10))
        tk.Label(wrap.inner, text=tr(title), bg=UI_BG, fg=UI_FG, font=("Segoe UI Semibold", 11), anchor="w", padx=14, pady=10).pack(fill="x")
        f = tk.Frame(wrap.inner, bg=UI_BG)
        f.pack(fill="x", padx=14, pady=(0, 12))
        return f

    def tgl(self, parent, key, text):
        Toggle(parent, text, self.v[key], bg=UI_BG, command=self.toggled).pack(anchor="w", pady=3)

    def toggled(self):
        self.save()
        self.refresh_dots()
        self.redraw_preview()

    def hint(self, parent, text, size=9):
        tk.Label(parent, text=tr(text), bg=UI_BG, fg=UI_DIM, font=("Segoe UI", size), anchor="w", justify="left", wraplength=self.RW - 90).pack(fill="x", pady=(4, 2))

    def frame_row(self, f, key):
        """Фон и рамка конкретного окна: прозрачность (содержимое остаётся чётким) или режим «без рамки»."""
        names = dict(ETS2.FRAME_LEVELS)
        var = tk.StringVar(value=names[ETS2.frame_level(self.cfg, key)])
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x", pady=(6, 0))
        tk.Label(row, text=tr("Фон и рамка окна"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left")
        cb = ttk.Combobox(row, textvariable=var, values=[tr(n) for n in names.values()], width=24, state="readonly")
        cb.pack(side="left", padx=(8, 0))

        def chosen(e=None, key=key, var=var):
            for lv, n in ETS2.FRAME_LEVELS:
                if var.get() in (n, tr(n)):
                    fo = dict(self.cfg.get("frame_op") or {})
                    if int(self.cfg.get("frame_all", -1)) >= 0:
                        fo = {k: int(self.cfg["frame_all"]) for k in ("mfd", "map", "dash", "trip", "convoy")}
                        self.cfg["frame_all"] = -1
                    fo[key] = lv
                    self.cfg["frame_op"] = fo
                    self._frame_dirty = True
            self.save(keep_look=True)
            self.redraw_preview()
        cb.bind("<<ComboboxSelected>>", chosen)

    def page_general(self):
        f = self.card("Игра и плагин телеметрии")
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.dir_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Выбрать папку…", command=self.browse).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="Найти в Steam", command=self.autodetect).pack(side="left", padx=(6, 0))
        self.plugin_lbl = tk.Label(f, text="", bg=UI_BG, fg=UI_DIM, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=self.RW - 90)
        self.plugin_lbl.pack(fill="x", pady=(8, 4))
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x")
        self.btn_install = ttk.Button(row, text="Установить / обновить плагин", command=self.install)
        self.btn_install.pack(side="left")
        ttk.Button(row, text="Страница плагина", command=lambda: webbrowser.open(ETS2.PLUGIN_PAGE)).pack(side="left", padx=(6, 0))
        self.hint(f, "При первом запуске ETS2 после установки плагина игра спросит подтверждение для расширенных функций SDK — ответьте «Да». Плагин работает в одиночной игре; в мультиплеере проверьте правила сервера.", 8)
        self.refresh_plugin()
        f = self.card("Тема оверлея")
        sw = tk.Frame(f, bg=UI_BG)
        sw.pack(fill="x")
        self.theme_cv = {}
        short = {"amber": "Янтарь", "blue": "Синяя", "red": "Красная", "green": "Зелёная", "black": "AMOLED", "light": "Светлая"}
        for i, name in enumerate(ETS2.THEME_ORDER):
            t = ETS2.THEMES[name]
            cv = tk.Canvas(sw, width=118, height=46, bg=UI_BG, highlightthickness=2, highlightbackground=UI_BG, cursor="hand2")
            cv.grid(row=i // 3, column=i % 3, padx=(0, 6), pady=(0, 6))
            cv.create_rectangle(3, 3, 115, 43, fill=t[1], outline=t[3])
            cv.create_rectangle(3, 3, 115, 15, fill=t[2], outline="")
            cv.create_rectangle(3, 3, 6, 15, fill=t[6], outline="")
            cv.create_text(11, 9, text=tr(short[name]), fill=t[4], anchor="w", font=("Segoe UI", 7, "bold"))
            cv.create_rectangle(8, 22, 62, 27, fill=t[7], outline="")
            cv.create_rectangle(8, 22, 38, 27, fill=t[6], outline="")
            cv.create_text(8, 35, text="83 км/ч", fill=t[4], anchor="w", font=("Segoe UI", 8))
            cv.bind("<Button-1>", lambda e, n=name: self.set_theme(n))
            self.theme_cv[name] = cv
        self.mark_theme()
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=tr("Непрозрачность окон"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left")
        ttk.Scale(row, from_=0.3, to=1.0, variable=self.alpha_var, length=200, command=lambda v: self.after_idle(self.save_quiet)).pack(side="left", padx=(10, 0))
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x", pady=(6, 0))
        tk.Label(row, text=tr("Стиль окон"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left")
        cb = ttk.Combobox(row, textvariable=self.wstyle_var, values=[tr(n) for n in self.wstyle_names.values()], width=34, state="readonly")
        cb.pack(side="left", padx=(8, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.wstyle_changed())
        self.hint(f, "Форма углов и цветная метка у заголовков — как в оверлеях других игр.")
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x", pady=(6, 0))
        tk.Label(row, text=tr("Фон и рамка всех окон"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left")
        names = {-1: "Для каждого окна отдельно"}
        names.update(dict(ETS2.FRAME_LEVELS))
        fvar = tk.StringVar(value=names.get(int(self.cfg.get("frame_all", -1)), names[-1]))
        fcb = ttk.Combobox(row, textvariable=fvar, values=[tr(n) for n in names.values()], width=26, state="readonly")
        fcb.pack(side="left", padx=(8, 0))

        def frame_all_chosen(e=None):
            for lv, n in names.items():
                if fvar.get() in (n, tr(n)):
                    self.cfg["frame_all"] = lv
                    self._frame_dirty = True
            self.save(keep_look=True)
            self.redraw_preview()
        fcb.bind("<<ComboboxSelected>>", frame_all_chosen)
        self.hint(f, "«Без рамки и фона» убирает подложку и обводку у всех окон сразу, остаются только цифры и приборы. Для отдельного окна — на его странице.")
        f = self.card("Общие")
        self.tgl(f, "mph", "Мили и мили в час вместо километров")
        self.tgl(f, "autostart", "Запускать оверлей сам, когда запущена игра")
        self.tgl(f, "hide_idle", "Прятать оверлей, когда вы не в мире (меню, пауза, загрузка)")
        self.hint(f, "Окна двигаются мышью в режиме перемещения; размер меняется за любой край или угол (зелёная рамка), красный крестик убирает окно; то же — через ПКМ. Настройки применяются при следующем запуске оверлея.")
        f = self.card("Горячие клавиши")
        hk = ETS2.load_hotkeys()
        for lab, k in (("Закрепить / двигать окна", "lock"), ("Вернуть окна на экран", "reset"), ("Спрятать / показать", "hide"), ("Вид приборов", "tim"), ("Вид карты", "map"), ("Выйти из оверлея", "quit")):
            r = tk.Frame(f, bg=UI_BG)
            r.pack(fill="x")
            tk.Label(r, text=tr(lab), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10), anchor="w").pack(side="left")
            tk.Label(r, text=hk[k], bg=UI_BG, fg=UI_ACCENT, font=("Segoe UI Semibold", 10)).pack(side="right")
        self.hint(f, "Сочетания общие для всех игр и меняются в «Настройки лаунчера» → «Горячие клавиши оверлея».")

    def page_mfd(self):
        f = self.card("МФД")
        self.tgl(f, "win_mfd", "Показывать МФД")
        self.frame_row(f, "mfd")
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x", pady=(6, 0))
        tk.Label(row, text=tr("Клавиши экранов"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left")
        kb = ttk.Combobox(row, textvariable=self.keys_var, values=list(self.KEYSETS.values()), width=26, state="readonly")
        kb.pack(side="left", padx=(8, 6))
        kb.bind("<<ComboboxSelected>>", lambda e: self.save())
        ttk.Button(row, text="Назначить…", command=self.bind_dialog).pack(side="left")
        self.hint(f, "Экраны: 1 обзор, 2 груз, 3 урон, 4 топливо, 5 двигатель, 6 рейс, 7 карта (колесо мыши — масштаб). Клавиши работают поверх игры; свои кнопки можно назначить и на руль.")
        self.scr_btns = []
        for i, n in enumerate(ETS2.MfdWin.TABS):
            b = ttk.Button(self.ctrl, text=f"{i + 1} {n.capitalize()}", style="Mini.TButton", width=0, command=lambda i=i: self.set_screen(i))
            b.pack(side="left", padx=(0, 3))
            self.scr_btns.append(b)
        self.mark_screen()

    def page_dash(self):
        f = self.card("Приборы")
        self.tgl(f, "win_dash", "Показывать приборы")
        self.frame_row(f, "dash")
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x", pady=(6, 0))
        tk.Label(row, text=tr("Вид"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left")
        cb = ttk.Combobox(row, textvariable=self.dash_var, values=list(self.dash_names.values()), width=40, state="readonly")
        cb.pack(side="left", padx=(8, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self.look_changed())
        self.tgl(f, "mph", "Мили и мили в час вместо километров")
        self.hint(f, "В игре вид приборов переключается горячей клавишей (по умолчанию Ctrl+Shift+T).")
        for n, label, _ in ETS2.DashWin.STYLES:
            ttk.Button(self.ctrl, text=label.split(":")[0], style="Mini.TButton", width=0, command=lambda n=n: self.pick_dash(n)).pack(side="left", padx=(0, 3))

    def page_trip(self):
        f = self.card("Рейс и топливо")
        self.tgl(f, "win_trip", "Показывать окно рейса")
        self.frame_row(f, "trip")
        self.hint(f, "Топливо и запас хода, расход, AdBlue, расстояние и время до цели, груз, срок доставки и повреждения.")

    def page_map(self):
        f = self.card("Карта")
        self.tgl(f, "win_map", "Показывать карту")
        self.frame_row(f, "map")
        self.tgl(f, "map_heading_up", "Карта поворачивается по ходу движения (иначе север вверху)")
        self.tgl(f, "map_auto_zoom", "Авто-масштаб: на скорости смотреть дальше")
        self.tgl(f, "show_route", "Маршрут по дорогам до пункта назначения (если есть груз)")
        row = tk.Frame(f, bg=UI_BG)
        row.pack(fill="x", pady=(6, 0))
        tk.Label(row, text=tr("Размер карты, px"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left")
        cb = ttk.Combobox(row, textvariable=self.size_var, values=[n for n, _ in self.SIZES], width=6, state="readonly")
        cb.pack(side="left", padx=(8, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: (self.save(), self.redraw_preview()))
        self.hint(f, "Колесо мыши на карте меняет масштаб, ПКМ открывает меню. Окно можно растянуть уголком.")

    def page_convoy(self):
        f = self.card("Конвой")
        self.tgl(f, "win_convoy", "Показывать список конвоя")
        self.frame_row(f, "convoy")
        tk.Label(f, text=tr("TruckersMP ID через запятую"), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(6, 2))
        ent = ttk.Entry(f, textvariable=self.convoy_var)
        ent.pack(fill="x")
        ent.bind("<FocusOut>", lambda e: self.save())
        ent.bind("<Return>", lambda e: self.save())
        self.hint(f, "ID — число из адреса профиля на truckersmp.com/user/…; можно с подписью: 123456=Вася. Данные о положении других игроков берутся из открытого API (Trucky/TruckersMP): плагин SCS их не отдаёт. Расстояние видно, если сервис отдаёт координаты, иначе — город и статус «в сети».", 8)

    # ---- предпросмотр ----
    def show_preview(self, kind):
        for w in self.pwrap.winfo_children():
            w.destroy()
        self.preview = self.map_cv = None
        self._pv_min = (0, 0)
        if kind == "map":
            self.map_cv = tk.Canvas(self.pwrap, width=360, height=360, bg=MOCK_BG, highlightthickness=0)
            self.place_preview(self.map_cv)
            self.map_tm = getattr(self, "map_tm", None) or (ETS2.TileMap() if ETS2.HAVE_PIL else None)
            self.map_t0 = time.monotonic()
            self.redraw_preview()
            return
        try:
            self.preview = ETS2.Preview(self.pwrap, self.cfg, kind, 1.0)
            self._pv_min = (0, 0)
            if kind == "mfd":                            # экраны МФД разной высоты: резервируем по самому большому, чтобы кнопки под ним не прыгали
                mw = mh = 0
                for i in range(len(ETS2.MfdWin.TABS)):
                    self.preview.draw(i)
                    mw = max(mw, int(float(self.preview.canvas.cget("width"))))
                    mh = max(mh, int(float(self.preview.canvas.cget("height"))))
                self._pv_min = (mw, mh)
                self.preview.draw(self.mfd_screen)
            self.place_preview(self.preview.canvas)
        except Exception:                                # noqa: BLE001
            self.preview = None

    SCENE_MX, SCENE_MY = 56, 36                         # поля сцены вокруг окна в предпросмотре

    def place_preview(self, child):
        self._pv_child, self._scene_key = child, None
        self.fit_scene()

    def fit_scene(self):
        """Сцена-шоссе под окном предпросмотра: размер — окно плюс поля; перерисовывается, только если что-то изменилось."""
        ch = self._pv_child
        try:
            if ch is None or not ch.winfo_exists():
                return
            w, h = int(float(ch.cget("width"))), int(float(ch.cget("height")))
            light = self.app.cfg.get("pv_bg", "dark") == "light"
            mw, mh = getattr(self, "_pv_min", (0, 0))
            key = (w, h, light, str(ch), mw, mh)
            if key == self._scene_key:
                return
            self._scene_key = key
            W, H = max(w, mw) + 2 * self.SCENE_MX, max(h, mh) + 2 * self.SCENE_MY
            cv = self.pwrap
            cv.delete("all")
            cv.config(width=W, height=H)
            draw_scene(cv, W, H, "road", light)
            cv.create_window((W - w) // 2, (H - h) // 2, window=ch, anchor="nw")
        except tk.TclError:
            pass

    def on_pv_bg(self):
        try:
            self.btn_bg.config(text=tr("Фон: день") if self.app.cfg.get("pv_bg", "dark") == "light" else tr("Фон: ночь"))
            self.fit_scene()
        except (tk.TclError, AttributeError):
            pass

    def pick_dash(self, name):
        self.cfg["dash_style"] = name
        self.dash_var.set(self.dash_names.get(name, ""))
        self.save(keep_look=True)
        self.redraw_preview()

    def mark_screen(self):
        for i, b in enumerate(getattr(self, "scr_btns", [])):
            try:
                b.configure(style="MiniSel.TButton" if i == getattr(self, "mfd_screen", 0) else "Mini.TButton")
            except tk.TclError:
                pass

    def set_screen(self, i):
        self.mfd_screen = i
        self.mark_screen()
        self.redraw_preview()

    def mark_theme(self):
        cur = self.cfg.get("theme", "amber")
        for n, cv in getattr(self, "theme_cv", {}).items():
            try:
                cv.config(highlightbackground=UI_ACCENT if n == cur else UI_BG)
            except tk.TclError:
                pass

    def set_theme(self, name):
        self.cfg["theme"] = name
        self.mark_theme()
        self.save(keep_look=True)
        self.redraw_preview()

    def wstyle_changed(self):
        cur = self.wstyle_var.get()
        for n, label in self.wstyle_names.items():
            if tr(label) == cur or label == cur:
                self.cfg["win_style"] = n
        self.save(keep_look=True)
        self.redraw_preview()

    def look_changed(self):
        for n, label in self.dash_names.items():
            if label == self.dash_var.get():
                self.cfg["dash_style"] = n
        self.save(keep_look=True)
        self.redraw_preview()

    def redraw_preview(self):
        try:
            if self.map_cv is not None and self.map_tm is not None:
                d = ETS2.DemoReader().read()
                sz = int(self.cfg.get("map_size", 360))
                sz = min(sz, 420)
                img = ETS2.map_frame(self.map_tm, d, float(self.cfg.get("map_span", 1600.0)), sz, sz, bool(self.cfg.get("map_heading_up", True)))
                self.map_photo = ETS2.ImageTk.PhotoImage(img)
                self.map_cv.config(width=sz, height=sz)
                self.map_cv.delete("all")
                self.map_cv.create_image(0, 0, image=self.map_photo, anchor="nw")
            elif self.preview:
                self.preview.cfg = self.cfg
                self.preview.draw(self.mfd_screen if self.key == "mfd" else None)
            self.fit_scene()
        except Exception:                                # noqa: BLE001
            pass

    def tick_preview(self):
        try:
            if self.winfo_ismapped():
                self.redraw_preview()
        except tk.TclError:
            return
        self.after(700, self.tick_preview)

    def save_quiet(self):
        self.save()

    def save_click(self):
        self.save()
        self.app.say("Сохранено. Запущенный оверлей подхватит настройки после перезапуска.")
        flash_saved(self.btn_save, lambda: self.btn_save.configure(text=tr("Сохранить"), style="TButton"))

    def move_on(self):
        """Режим перемещения включён у запущенного оверлея (по его state-файлу)."""
        if not self.running():
            return False
        return read_json(os.path.join(HERE, "yassno_ets2.state")).get("locked") is False

    def toggle_move(self):
        """Как у остальных игр: первое нажатие включает режим перемещения (при необходимости запускает оверлей), второе — закрепляет окна."""
        if self.running():
            on = self.move_on()
            self.cmd("lock" if on else "unlock")
            self.set_move_btn(not on)
        else:
            self.start(False)
            self.cmd("unlock")
            self.set_move_btn(True)
        self._move_t = time.time()

    def set_move_btn(self, on):
        try:
            self.btn_move.config(style="Active.TButton" if on else "Ghost.TButton",
                                 text=tr("✔ Окна двигаются — закрепить") if on else tr("Двигать окна"))
        except tk.TclError:
            pass

    def reset_pos(self):
        """Вернуть окна оверлея на экран: стираем сохранённые позиции и просим запущенный оверлей переставить окна."""
        try:
            c = ETS2.load_cfg()
            c["pos"] = {}
            ETS2.save_cfg(c)
            self.cfg["pos"] = {}
        except Exception:                                # noqa: BLE001
            pass
        self.cmd("reset")

    def set_plugin(self, text, fg=None):
        self.plugin_text = text
        lbl = getattr(self, "plugin_lbl", None)
        try:
            if lbl is not None and lbl.winfo_exists():
                lbl.config(text=text, fg=fg or UI_DIM)
        except tk.TclError:
            pass

    # ---- настройки ----
    def save(self, keep_look=False):
        if not ETS2:
            return
        if hasattr(self, "alpha_var"):
            self.cfg["alpha"] = round(float(self.alpha_var.get()), 2)
        if hasattr(self, "convoy_var"):
            self.cfg["convoy_ids"] = self.convoy_var.get().strip()
        try:                                             # окна, которые оверлей включил/убрал сам (крестик, панель перемещения), не затираем
            fresh0 = ETS2.load_cfg()
            for k, var in self.v.items():
                if k.startswith("win_") and bool(var.get()) == bool(self.cfg.get(k)) and k in fresh0:
                    var.set(bool(fresh0[k]))
        except Exception:                                # noqa: BLE001
            pass
        for k, var in self.v.items():
            self.cfg[k] = bool(var.get())
        try:
            self.cfg["map_size"] = int(self.size_var.get())
        except ValueError:
            pass
        self.cfg["game_dir"] = self.dir_var.get().strip()
        for k, name in self.KEYSETS.items():
            if getattr(self, "keys_var", None) is not None and self.keys_var.get() == name:
                self.cfg["mfd_keys"] = k
        try:                                             # то, что оверлей поменял сам (позиции, размеры, экран МФД), не затираем
            fresh = ETS2.load_cfg()
            for k in ("pos", "scale", "mfd_screen", "map_span") + (() if keep_look else ("dash_style",)):
                self.cfg[k] = fresh[k]
            if not getattr(self, "_frame_dirty", False):          # фон окон мог поменяться в игре (ПКМ → «Фон и рамка»)
                self.cfg["frame_op"] = fresh.get("frame_op", {})
                self.cfg["frame_all"] = fresh.get("frame_all", -1)
            self._frame_dirty = False
            if not keep_look and hasattr(self, "dash_var"):
                self.dash_var.set(self.dash_names.get(self.cfg["dash_style"], self.dash_var.get()))
        except Exception:                                # noqa: BLE001
            pass
        ETS2.save_cfg(self.cfg)

    # ---- свои кнопки МФД ----
    LABELS = [("s0", "Экран 1: Обзор"), ("s1", "Экран 2: Груз"), ("s2", "Экран 3: Урон"), ("s3", "Экран 4: Топливо"),
              ("s4", "Экран 5: Двигатель"), ("s5", "Экран 6: Рейс"), ("s6", "Экран 7: Карта"), ("next", "Следующий экран"), ("prev", "Предыдущий экран")]

    def bind_dialog(self):
        """Окно назначения: жмёшь «Назначить» у строки, затем клавишу клавиатуры или кнопку руля."""
        top = tk.Toplevel(self.winfo_toplevel())
        top.title(tr("Кнопки МФД"))
        top.configure(bg=UI_BG)
        top.transient(self.winfo_toplevel())
        binds = dict(self.cfg.get("mfd_binds", {}))
        btns, state = {}, {"wait": None, "base": set()}
        tk.Label(top, text=tr("Нажмите «Назначить», затем клавишу или кнопку руля. Esc — отмена, «Сброс» — очистить."), bg=UI_BG, fg=UI_DIM,
                 font=("Segoe UI", 9), wraplength=420, justify="left").grid(row=0, column=0, columnspan=3, padx=14, pady=(12, 6), sticky="w")

        def show():
            for n, b in btns.items():
                b.config(text=tr("жду нажатия…") if state["wait"] == n else ETS2.bind_name(binds.get(n, "")))

        def arm(n):
            state["wait"], state["base"] = n, ETS2.joy_state()
            show()
            top.focus_force()
            watch()

        def take(n, spec):
            if spec:
                binds[n] = spec
            state["wait"] = None
            self.cfg["mfd_binds"] = binds
            self.cfg["mfd_keys"] = "custom"
            self.keys_var.set(self.KEYSETS["custom"])
            ETS2.save_cfg(self.cfg)
            show()

        def watch():
            n = state["wait"]
            if n is None:
                return
            now = ETS2.joy_state()
            for j in sorted(now - state["base"]):
                take(n, f"j:{j[0]}:{j[1]}")
                return
            state["base"] &= now
            top.after(50, watch)

        def on_key(e):
            n = state["wait"]
            if n is None:
                return
            if e.keysym == "Escape":
                state["wait"] = None
                show()
            elif e.keycode:
                take(n, f"k:{e.keycode}")
        top.bind("<KeyPress>", on_key)
        for i, (n, label) in enumerate(self.LABELS):
            tk.Label(top, text=tr(label), bg=UI_BG, fg=UI_FG, font=("Segoe UI", 10), anchor="w").grid(row=i + 1, column=0, padx=(14, 8), pady=3, sticky="w")
            b = tk.Label(top, text="", bg=UI_PANEL, fg=UI_FG, width=26, font=("Segoe UI", 10), relief="flat", highlightthickness=1, highlightbackground=UI_BORDER)
            b.grid(row=i + 1, column=1, pady=3, padx=4)
            btns[n] = b
            ttk.Button(top, text=tr("Назначить"), command=lambda n=n: arm(n)).grid(row=i + 1, column=2, padx=(4, 14), pady=3)

        def reset():
            binds.clear()
            state["wait"] = None
            self.cfg["mfd_binds"] = {}
            ETS2.save_cfg(self.cfg)
            show()
        ttk.Button(top, text=tr("Сброс"), command=reset).grid(row=len(self.LABELS) + 1, column=0, padx=14, pady=10, sticky="w")
        ttk.Button(top, text=tr("Готово"), command=top.destroy).grid(row=len(self.LABELS) + 1, column=2, padx=14, pady=10)
        show()
        translate_tree(top)

    # ---- игра и плагин ----
    def browse(self):
        d = filedialog.askdirectory(parent=self.winfo_toplevel(), title=tr("Папка Euro Truck Simulator 2"))
        if d:
            self.dir_var.set(os.path.normpath(d))
            self.save()
            self.refresh_plugin()

    def autodetect(self, quiet=False):
        cur = self.dir_var.get().strip()
        if cur and ETS2.looks_like_game_dir(cur):
            return
        d = ETS2.find_game_dir(steam_libraries())
        if d:
            self.dir_var.set(d)
            self.save()
        elif not quiet:
            mb_info("Euro Truck Simulator 2", "Не нашёл игру в библиотеках Steam. Выберите папку, где лежит bin\\win_x64\\eurotrucks2.exe.")
        self.refresh_plugin()

    def refresh_plugin(self):
        d = self.dir_var.get().strip()
        if not ETS2.looks_like_game_dir(d):
            self.set_plugin(tr("Папка игры не выбрана или в ней нет bin\\win_x64\\eurotrucks2.exe."), UI_DIM)
        elif ETS2.plugin_installed(d):
            self.set_plugin(tr("Плагин телеметрии установлен: ") + ETS2.plugins_dir(d), UI_GREEN)
        else:
            self.set_plugin(tr("Плагин телеметрии не установлен. Нажмите «Установить плагин» — лаунчер скачает его и положит в папку игры."), UI_DIM)
        st = getattr(self.app, "stats_plugin", None)
        if st and ETS2.looks_like_game_dir(d):
            fg0 = getattr(self.plugin_lbl, "cget", lambda k: None)("fg")
            self.set_plugin(self.plugin_text + "\n" + tr("Статистика (dll): ") + tr(st[1]), "#ff6b5e" if st[0] == "error" else (fg0 or UI_DIM))

    def install(self):
        if self.busy:
            return
        self.save()
        d = self.dir_var.get().strip()
        if not ETS2.looks_like_game_dir(d):
            mb_info("Euro Truck Simulator 2", "Сначала выберите папку игры.")
            return
        if not messagebox.askyesno(tr("Установка плагина"), tr("Скачать плагин телеметрии SCS (RenCloud/scs-sdk-plugin с GitHub) и положить scs-telemetry.dll в:") + "\n" + ETS2.plugins_dir(d) + "\n\n" + tr("Продолжить?")):
            return
        self.busy = True
        self.set_plugin(tr("Устанавливаю…"), UI_DIM)

        def work():
            err = ETS2.install_plugin(d, lambda t: self.app.tray_q.put(("ets2_msg", t)))
            self.app.tray_q.put(("ets2_done", err))
        threading.Thread(target=work, daemon=True).start()

    def on_msg(self, text):
        try:
            self.set_plugin(tr(text), UI_DIM)
        except tk.TclError:
            pass

    def on_done(self, err):
        self.busy = False
        self.refresh_plugin()
        if err:
            mb_error("Установка плагина", err)
        else:
            mb_info("Установка плагина", "Плагин установлен. Запустите (или перезапустите) игру: она спросит подтверждение для расширенных функций SDK — ответьте «Да».")

    # ---- оверлей ----
    STATE_FILE = "yassno_ets2.state"

    def state_pid(self):
        """pid оверлея из state-файла: так видим оверлей, запущенный прошлым экземпляром лаунчера."""
        try:
            pid = int(read_json(os.path.join(HERE, self.STATE_FILE)).get("pid", 0))
        except (TypeError, ValueError):
            return 0
        return pid if pid > 0 and pid != os.getpid() and pid_alive(pid) else 0

    def running(self):
        return (self.proc is not None and self.proc.poll() is None) or bool(self.state_pid())

    def start(self, demo):
        if not ETS2:
            return
        if self.running():
            self.stop()
        self._manual_stop = False
        self.save()
        script = os.path.join(HERE, "yassno_ets2.py")
        if not os.path.isfile(script):
            mb_error("Euro Truck Simulator 2", "Нет файла yassno_ets2.py рядом с лаунчером.")
            return
        exe = sys.executable or "python"
        if exe.lower().endswith("python.exe"):
            w = exe[:-10] + "pythonw.exe"
            exe = w if os.path.isfile(w) else exe
        cmd = [exe, script] + (["--demo"] if demo else [])
        for n in ("yassno_ets2.cmd", "yassno_ets2.state"):
            try:
                os.remove(os.path.join(HERE, n))
            except OSError:
                pass
        os.makedirs(LOGS, exist_ok=True)
        log = open(os.path.join(LOGS, "overlay-ets2.log"), "w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, cwd=HERE, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.demo = demo
        self.app.say("Запускаю оверлей ETS2…")

    def run_or_stop(self):
        if self.running():
            self.stop()
        else:
            self.start(False)
        self.sync_run_btn()

    def sync_run_btn(self):
        try:
            txt = tr("Остановить оверлей") if self.running() else tr("Запустить оверлей (ETS2)")
            if str(self.btn_start.cget("text")) != txt:
                self.btn_start.config(text=txt)
        except (tk.TclError, AttributeError):
            pass

    def stop(self):
        self._manual_stop = True
        pid = self.state_pid()
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
        if pid and pid_alive(pid):                       # оверлей от прошлого лаунчера: закрываем по pid, чтобы окна не дублировались
            kill_pid(pid)
            for _ in range(30):
                if not pid_alive(pid):
                    break
                time.sleep(0.1)
        try:
            os.remove(os.path.join(HERE, self.STATE_FILE))
        except OSError:
            pass

    def cmd(self, text):
        try:
            with open(os.path.join(HERE, "yassno_ets2.cmd"), "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass

    def tick(self):
        try:
            if self.running():
                st = read_json(os.path.join(HERE, "yassno_ets2.state"))
                if getattr(self, "demo", False):
                    t = tr("Оверлей запущен в тестовом режиме (без игры).")
                elif st.get("connected"):
                    t = tr("Оверлей запущен, телеметрия идёт.")
                else:
                    t = tr("Оверлей запущен, жду данные игры…")
                self.run_lbl.config(text=t, foreground=UI_GREEN if "идёт" in t else UI_DIM)
            else:
                self.run_lbl.config(text=tr("Оверлей не запущен."), foreground=UI_DIM)
            self.sync_run_btn()
            if time.time() - getattr(self, "_move_t", 0.0) > 3.0:      # сразу после нажатия state-файл ещё старый
                self.set_move_btn(self.move_on())
            bi = getattr(self, "btn_install", None)
            if bi is not None and bi.winfo_exists():
                bi.state(["disabled"] if self.busy else ["!disabled"])
        except tk.TclError:
            pass
        self.after(1500, self.tick)

    def poll_game(self):
        """Автозапуск: следим за процессом игры в фоне (tasklist небыстрый)."""
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if self.cfg.get("autostart") and not self.running() and os.name == "nt":
            def work():
                self.app.tray_q.put(("ets2_proc", ETS2.ETS2_PROCESS in process_names()))
            threading.Thread(target=work, daemon=True).start()
        self.after(6000, self.poll_game)

    def on_proc(self, present):
        if not present:
            self._manual_stop = False
        if present and self.cfg.get("autostart") and not self.running() and not getattr(self, "_manual_stop", False):
            self.start(False)


class GameTile(tk.Canvas):
    """2.12: переключатель игр в шапке — тёмная «пилюля» с названием и точкой: у выбранной игры точка цвета её акцента,
    у запущенной — зелёная. Логотипы-картинки на белом больше не используются."""
    H = 36

    def __init__(self, parent, text, command, blue=False, static=False, game=None, bg=None):
        self.font = tkfont.Font(family="Segoe UI Semibold", size=10)
        self.text, self.command, self.game, self.static = text, command, game, static
        self.selected = self.running = self.hot = False
        self.bgc = bg or UI_PANEL
        w = self.font.measure(tr(text)) + 44
        super().__init__(parent, width=w, height=self.H, bg=self.bgc, highlightthickness=0, borderwidth=0,
                         cursor="arrow" if static else "hand2")
        self._no_tint = True                                # цвета плитки ведёт сама плитка
        if not static:
            self.bind("<Button-1>", lambda e: self.command())
            self.bind("<Enter>", lambda e: self.hover(True))
            self.bind("<Leave>", lambda e: self.hover(False))
        self.draw()

    def accent(self):
        return accent_for(self.game, ACCENT_BY_GAME)[0]

    def hover(self, on):
        if self.static:
            return
        self.hot = bool(on)
        self.draw()

    def set_state(self, selected, running):
        self.selected, self.running = bool(selected), bool(running)
        self.draw()

    def draw(self):
        try:
            self.delete("all")
            w, H = int(self.cget("width")), self.H
            if self.selected:
                fill, fg = mix(UI_FIELD, UI_FG, 0.05), UI_FG
            elif self.hot:
                fill, fg = UI_ACTIVE, UI_FG
            else:
                fill, fg = self.bgc, UI_DIM
            r, x0, y0, x1, y1 = 9, 1, 1, w - 2, H - 2
            pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
                   x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
            self.create_polygon(pts, smooth=True, fill=fill, outline=fill)
            dot = UI_GREEN if self.running else (self.accent() if self.selected else UI_OFF)
            cy = H / 2
            self.create_oval(14, cy - 4, 22, cy + 4, fill=dot, outline="")
            self.create_text(30, cy, text=tr(self.text), anchor="w", font=self.font, fill=fg)
        except tk.TclError:
            pass


class Brand(tk.Frame):
    """Логотип лаунчера: квадрат цвета акцента с «Y» и название."""

    def __init__(self, parent, bg=None):
        bg = bg or UI_BG
        super().__init__(parent, bg=bg)
        self.cv = tk.Canvas(self, width=30, height=30, bg=bg, highlightthickness=0, borderwidth=0)
        self.cv.pack(side="left")
        col = tk.Frame(self, bg=bg)
        col.pack(side="left", padx=(10, 0))
        tk.Label(col, text="Yassno", bg=bg, fg=UI_FG, font=("Segoe UI Semibold", 12), anchor="w", bd=0).pack(anchor="w")
        tk.Label(col, text="Overlay", bg=bg, fg=UI_DIM, font=("Segoe UI", 8), anchor="w", bd=0).pack(anchor="w")
        ACCENT_DRAWN.add(self)
        self.draw()

    def draw(self):
        try:
            c = self.cv
            c.delete("all")
            pts = [8, 0, 22, 0, 30, 0, 30, 8, 30, 22, 30, 30, 22, 30, 8, 30, 0, 30, 0, 22, 0, 8, 0, 0]
            c.create_polygon(pts, smooth=True, fill=UI_ACCENT, outline=UI_ACCENT)
            c.create_text(15, 15, text="Y", font=("Segoe UI", 13, "bold"), fill=UI_ACCENT_FG)
        except tk.TclError:
            pass


# ---------------------------------------------------------------------------
# панель одной игры: слева список панелей, справа выбранная
# ---------------------------------------------------------------------------
class ProfilePanel(ttk.Frame):
    GH = 640                                            # высота общего предпросмотра
    PW, PH = 680, 440                                   # размер предпросмотра
    RW = 520                                            # ширина колонки настроек справа
    NAMES = ["A. FUOCO", "S. BUEMI", "K. ESTRE", "VLADIMIR", "A. LYNN", "F. ALBU", "J. ALOMAR", "P. KUBICA",
             "R. LIETZ", "D. HARPER", "N. CATSB", "N. MOLLER", "J. LOPEZ", "M. CRESS"]
    CLS = ["#ff4d4d", "#ff4d4d", "#ff4d4d", "#2fd27e", "#ff4d4d", "#3a8dff", "#3a8dff", "#3a8dff",
           "#2fd27e", "#2fd27e", "#2fd27e", "#2fd27e", "#2fd27e", "#2fd27e"]
    ROT = ["0°", "90°", "180°", "270°"]

    def __init__(self, parent, app, game):
        super().__init__(parent)
        self.app, self.game = app, game
        self._open, self._cards = {}, []
        st = load_settings(game)
        self.v = {}
        for k, dv in DEFAULTS.items():
            val = st[k]
            if k == "family":
                self.v[k] = tk.StringVar(value=val or "(авто)")
            elif k in MODES:
                self.v[k] = tk.StringVar(value=self.mode_label(k, val))
            elif k in ("radar_range", "map_radius"):
                self.v[k] = tk.StringVar(value=str(int(val)))
            elif k in ("fuel_reserve", "ve_reserve", "fuel_pit_laps"):
                self.v[k] = tk.StringVar(value=f"{float(val):g}")
            elif k == "map_rot":
                self.v[k] = tk.StringVar(value=self.ROT[int(val) % 4])
            elif isinstance(dv, bool):
                self.v[k] = tk.BooleanVar(value=bool(val))
            elif isinstance(dv, int):
                self.v[k] = tk.IntVar(value=int(val))
            else:
                self.v[k] = tk.DoubleVar(value=float(val))
        # группы переключателей «показывать»: True — колонка / карточка видна
        self.cols = {k: tk.BooleanVar(value=k not in st["hide_cols"]) for k, _, _ in STAND_COLS}
        self.relc = {k: tk.BooleanVar(value=k not in st["rel_hide"]) for k, _ in REL_COLS}
        self.wxc = {k: tk.BooleanVar(value=k not in st["wx_hide"]) for k, _ in WX_CARDS}
        self.pedc = {k: tk.BooleanVar(value=k not in st["ped_hide"]) for k, _ in PED_PARTS}
        self.theme = {k: tk.StringVar(value=st["theme"][k]) for k in THEME_DEFAULT}
        self._base = {k: st[k] for k in self.sync_keys() if k in st}      # что было в профиле, когда мы его читали
        self.page = "general"
        self.rows_ui = {}                               # ключ страницы -> виджеты строки списка
        self.swatches = []                              # (ключ цвета, виджет-образец) текущей страницы
        self.value_lbls = []                            # (переменная, подпись, формат) слайдеров текущей страницы
        self.hits = []
        self._pending = False
        self.th = dict(THEME_DEFAULT)
        self.build_ui()
        self.anim_start()
        self.live = None
        self.after(1500, self.ed_live_tick)
        every = (list(self.v.values()) + list(self.theme.values()) + list(self.cols.values()) +
                 list(self.relc.values()) + list(self.wxc.values()) + list(self.pedc.values()))
        for var in every:
            var.trace_add("write", lambda *a: self.changed())
        self._tm = self.mode_val("theme_mode")
        self.v["theme_mode"].trace_add("write", lambda *a: self.on_theme_mode())
        self.show_page("general")
        self.after(1200, lambda: setattr(self, "_armed", True))      # правки при построении окна «несохранёнными» не считаем

    def saved_layouts(self):
        lay = read_json(profile_path(self.game)).get("layouts")
        return sorted(lay) if isinstance(lay, dict) else []

    def download_setups(self):
        """Кнопка «Скачать сетапы»: трасса и машина — из logs\\session.json (пишет оверлей), файлы — из GitHub."""
        info = getattr(self, "setup_info", None)

        def say(t):
            if info is not None:
                try:
                    info.config(text=t)
                except tk.TclError:
                    pass
        sess = setups.read_session(LOGS)
        if not sess or not sess.get("track"):
            say("Не вижу, где вы едете: запустите оверлей, зайдите в игре на трассу и повторите.")
            return
        if sess.get("game") not in (None, "lmu"):
            say("Последняя сессия оверлея была не в Le Mans Ultimate.")
            return
        if time.time() - float(sess.get("t", 0)) > 6 * 3600:
            say("Данные о трассе старые (больше 6 часов): запустите оверлей и зайдите на трассу ещё раз.")
            return
        root_dir = (self.app.cfg.get("lmu_settings") or "") if isinstance(self.app.cfg.get("lmu_settings"), str) else ""
        if not root_dir or not os.path.isdir(root_dir):
            root_dir = find_lmu_settings()
        if not root_dir:
            root_dir = filedialog.askdirectory(parent=self.app.root, title="Папка UserData\\player\\Settings игры Le Mans Ultimate") or ""
            if not root_dir:
                say("Папка Settings не выбрана.")
                return
        self.app.cfg["lmu_settings"] = root_dir
        self.app.save_cfg()
        track = sess.get("track", "")
        car = f"{sess.get('model', '')} {sess.get('vehicle', '')}".strip()
        local_dirs = self.setup_dirs()
        say(f"Ищу сетапы: {track} / {car} …")
        box = []

        def work():
            try:
                box.append(setups.candidates(root_dir, track, car, local_dirs))
            except Exception as e:
                box.append({"items": [], "folder": None, "errors": [f"{type(e).__name__}: {e}"]})

        def poll():
            if not box:
                self.app.root.after(300, poll)
                return
            r = box[0]
            if not r["items"]:
                msg = f"Подходящих сетапов не нашёл. Видел: трасса «{track}», машина «{car}»."
                if r["errors"]:
                    msg += " Ошибки: " + "; ".join(r["errors"])[:160]
                say(msg)
                return
            say(f"Нашёл сетапов: {len(r['items'])}. Отметьте, какие поставить.")
            self.pick_setups_dialog(r["items"], root_dir, track, car, say)
        threading.Thread(target=work, daemon=True).start()
        self.app.root.after(300, poll)

    def pick_setups_dialog(self, items, root_dir, track, car, say):
        """Окно с галочками: какие из найденных сетапов поставить в игру."""
        win = tk.Toplevel(self.app.root)
        win.title(tr("Какие сетапы поставить"))
        win.configure(bg=UI_BG)
        win.transient(self.app.root)
        win.geometry("+%d+%d" % (self.app.root.winfo_rootx() + 120, self.app.root.winfo_rooty() + 80))
        ttk.Label(win, text=f"{track} — {car}", style="Dim.TLabel", wraplength=460, justify="left").pack(anchor="w", padx=14, pady=(12, 4))
        outer = ttk.Frame(win)
        outer.pack(fill="both", expand=True, padx=14)
        cv = tk.Canvas(outer, bg=UI_BG, highlightthickness=0, width=470, height=min(380, 40 + 26 * len(items) + 24 * 3))
        sb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        inner = ttk.Frame(cv)
        cv.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.pack(side="left", fill="both", expand=True)
        if len(items) > 12:
            sb.pack(side="right", fill="y")
        enable_wheel(cv, outer)
        vars_ = []
        row = 0
        for src in ("local", "pack", "net"):
            group = [it for it in items if it["source"] == src]
            if not group:
                continue
            ttk.Label(inner, text=tr(setups.SOURCE_LABELS[src]), style="Dim.TLabel").grid(row=row, column=0, sticky="w", pady=(8 if row else 2, 2))
            row += 1
            for it in group:
                var = tk.BooleanVar(value=not it["exists"])
                cb = ttk.Checkbutton(inner, text=it["name"] + (tr("  — уже установлен") if it["exists"] else ""), variable=var)
                if it["exists"]:
                    cb.state(["disabled"])
                cb.grid(row=row, column=0, sticky="w", padx=(8, 0), pady=1)
                vars_.append((var, it))
                row += 1
        cnt = ttk.Label(win, text="", style="Dim.TLabel")
        cnt.pack(anchor="w", padx=14, pady=(6, 0))

        def recount(*_):
            cnt.config(text=tr("Выбрано: ") + str(sum(1 for v, it in vars_ if v.get() and not it["exists"])))
        for v, _it in vars_:
            v.trace_add("write", recount)
        recount()

        def setall(on):
            for v, it in vars_:
                if not it["exists"]:
                    v.set(on)
        btns = ttk.Frame(win)
        btns.pack(fill="x", padx=14, pady=12)
        ttk.Button(btns, text="Выбрать все", command=lambda: setall(True)).pack(side="left")
        ttk.Button(btns, text="Снять все", command=lambda: setall(False)).pack(side="left", padx=6)
        ttk.Button(btns, text="Отмена", command=win.destroy).pack(side="right")

        def go():
            chosen = [it for v, it in vars_ if v.get() and not it["exists"]]
            win.destroy()
            if not chosen:
                say("Ничего не выбрано — сетапы не ставил.")
                return
            say(f"Ставлю сетапы: {len(chosen)} …")
            out = []

            def work2():
                try:
                    out.append(setups.install_selected(root_dir, track, chosen))
                except Exception as e:
                    out.append({"saved": [], "skipped": [], "failed": [f"{type(e).__name__}: {e}"], "folder": None})

            def poll2():
                if not out:
                    self.app.root.after(300, poll2)
                    return
                r = out[0]
                line = f"Установлено: {len(r['saved'])}"
                if r["skipped"]:
                    line += f", уже были {len(r['skipped'])} (не тронуты)"
                if r["failed"]:
                    line += f", не получилось {len(r['failed'])}"
                if r["saved"]:
                    line += "\nСетапы появятся в меню сетапов этой машины в игре."
                say(line)
            threading.Thread(target=work2, daemon=True).start()
            self.app.root.after(300, poll2)
        ttk.Button(btns, text="Поставить выбранные", style="Accent.TButton", command=go).pack(side="right", padx=(0, 6))
        win.grab_set()

    def setup_dirs(self):
        """Свои папки с сетапами: выбранная в лаунчере и папка setups рядом с лаунчером."""
        out = []
        for d in (self.app.cfg.get("setups_dir") or "", os.path.join(HERE, "setups")):
            if isinstance(d, str) and d and os.path.isdir(d) and d not in out:
                out.append(d)
        return out

    def pick_setups_dir(self):
        d = filedialog.askdirectory(parent=self.app.root, title="Папка с вашими сетапами (.svm)") or ""
        if d:
            self.app.cfg["setups_dir"] = d
            self.app.save_cfg()
            self.show_setups_dir()

    def show_setups_dir(self):
        lab = getattr(self, "setups_dir_lab", None)
        if lab is not None:
            d = self.app.cfg.get("setups_dir") or ""
            lab.config(text=("Своя папка: " + d) if d else "Своя папка не выбрана (можно также класть .svm в папку setups рядом с лаунчером).")

    def refresh_layout_info(self):
        names = [k.replace("cls:", tr("класс") + " ") if k.startswith("cls:") else tr({"practice": "практика", "qualify": "квалификация", "race": "гонка"}.get(k, k))
                 for k in self.saved_layouts()]
        self.lay_info.config(text=tr("Окна, их положение, размеры и виды запоминаются сами: настройте их в режиме перемещения "
                                     "и оверлей подставит нужную раскладку при смене класса или сессии.") + "\n" +
                             tr("Сохранено: ") + (", ".join(names) if names else tr("пока ничего")))

    def reset_layouts(self):
        if not mb_yesno("Сброс", "Удалить все сохранённые раскладки (по сессиям и по классам)? Текущие настройки останутся."):
            return
        pp = profile_path(self.game)
        data = read_json(pp)
        data.pop("layouts", None)
        try:
            write_json(pp, data)
        except OSError as e:
            mb_error("Не удалось сохранить", str(e))
            return
        self.refresh_layout_info()

    @staticmethod
    def mode_label(key, val):
        d = dict(MODES[key])
        return tr(d.get(val, next(iter(d.values()))))

    def mode_val(self, key):
        cur = self.v[key].get()
        return next((v for v, lab in MODES[key] if tr(lab) == cur), MODES[key][0][0])

    # ---------- каркас ----------
    def build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        nav = self.nav = tk.Frame(self.app.navhost, bg=UI_PANEL, width=268)
        nav.pack_propagate(False)
        tk.Label(nav, text="ПАНЕЛИ ОВЕРЛЕЯ", bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Semibold", 9),
                 anchor="w").pack(fill="x", padx=20, pady=(12, 4))
        self.q = tk.StringVar()
        qbox, qe = nav_search(nav, self.q, UI_PANEL)
        qbox.pack(fill="x", padx=12, pady=(0, 6))
        self.q.trace_add("write", lambda *a: self.nav_filter(self.q.get()))

        # «Программа» закреплена внизу, список панелей над ней прокручивается — на низких экранах ничего не пропадает
        mid = tk.Frame(nav, bg=UI_PANEL)
        mid.pack(side="top", fill="both", expand=True)
        ncv = tk.Canvas(mid, bg=UI_PANEL, highlightthickness=0, borderwidth=0)
        nsb = ttk.Scrollbar(mid, orient="vertical", command=ncv.yview)
        ncv.configure(yscrollcommand=nsb.set)
        nsb.pack(side="right", fill="y")
        ncv.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(ncv, bg=UI_PANEL)
        nwin = ncv.create_window(0, 0, window=inner, anchor="nw")
        ncv.bind("<Configure>", lambda e: ncv.itemconfigure(nwin, width=e.width))
        inner.bind("<Configure>", lambda e: ncv.configure(scrollregion=ncv.bbox("all")))
        enable_wheel(ncv, mid)
        tight = self.app.root.winfo_screenheight() < 1000
        rpad = 4 if tight else 8

        def make_row(text, cmd, dot=True, parent=None, icon=""):
            row = tk.Frame(parent or inner, bg=UI_PANEL, cursor="hand2")
            row.pack(fill="x", padx=8)
            strip = tk.Frame(row, bg=UI_PANEL, width=2)
            strip.pack(side="left", fill="y")
            ic = tk.Label(row, text=icon, bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Symbol", 12), width=2, anchor="center",
                          cursor="hand2")
            ic.pack(side="left", padx=(10, 0))
            row._icon = ic
            ic.bind("<Button-1>", lambda e: cmd())
            d = NavSwitch(row, text="●" if dot else "", bg=UI_PANEL)
            d.pack(side="right")
            lbl = tk.Label(row, text=tr(text), bg=UI_PANEL, fg=UI_FG, font=("Segoe UI", 11), anchor="w", padx=8, pady=rpad)
            lbl.pack(side="left", fill="x", expand=True)
            for w in (row, lbl, d, strip):
                w.bind("<Button-1>", lambda e: cmd())

            def hov(on, row=row, lbl=lbl, d=d):
                nav_hover(row, (row, lbl, d, row._icon), lbl, on)
            for w in (row, lbl, d, strip, ic):
                w.bind("<Enter>", lambda e, h=hov: h(True), add="+")
                w.bind("<Leave>", lambda e, h=hov: h(False), add="+")
            return row, lbl, d, strip
        self._navitems = []                               # (ключ страницы, заголовок группы или None, виджет)
        titles = {k: t for k, t, _ in self.pages()}
        for gname, keys in PAGE_GROUPS:
            ks = [k for k in keys if k in titles]
            if not ks:
                continue
            if gname:
                hd = tk.Label(inner, text=tr(gname).upper(), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Semibold", 9), anchor="w", padx=20, pady=6)
                self._navitems.append((None, gname, hd))
            for key in ks:
                self.rows_ui[key] = make_row(titles[key], lambda k=key: self.open_page(k), icon=NAV_ICONS.get(key, "•"))
                self._navitems.append((key, gname, self.rows_ui[key][0]))
                if key in NAV_TIPS:
                    Tip(self.rows_ui[key][1], NAV_TIPS[key])
        self._nav_inner, self._nav_canvas = inner, ncv
        self.nav_filter("")
        self.extra_ui = {}

        center = ttk.Frame(self)
        center.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        center.grid_propagate(False)
        center.columnconfigure(0, weight=1)
        center.rowconfigure(2, weight=1)
        self.title = ttk.Label(center, text="", style="Title.TLabel")
        self.title.grid(row=0, column=0, sticky="ew", padx=(0, 95))
        self.btn_bg = ttk.Button(center, style="Mini.TButton", width=0, command=self.app.toggle_pv_bg,
                                 text=tr("Фон: день") if self.app.cfg.get("pv_bg", "dark") == "light" else tr("Фон: ночь"))
        self.btn_bg.grid(row=0, column=0, sticky="e")
        Tip(self.btn_bg, "Фон предпросмотра: ночная или дневная трасса — проверить, как оверлей читается на тёмной и светлой картинке.")
        self.note = ttk.Label(center, text="", style="Dim.TLabel", wraplength=self.PW)
        self._center = center
        center.bind("<Configure>", lambda e: self.fit_later())
        self.note.grid(row=1, column=0, sticky="w", pady=(2, 10))
        self.ed_bar = tk.Frame(center, bg=UI_BG)                     # 3.1: мониторы и «живые данные» над редактором раскладки
        pbox = RoundBox(center, radius=16, fill=MOCK_BG, border=mix(UI_BORDER, UI_DIM, 0.3), shadow=10, autow=False)
        pbox.configure(width=self.PW + 22 + 2 * pbox.off)
        self._pbox = pbox
        pbox.grid(row=2, column=0, sticky="n")                      # по центру колонки, предпросмотр в скруглённой рамке
        self.canvas = TrCanvas(pbox.inner, width=self.PW, height=self.PH, bg=MOCK_BG, highlightthickness=0)
        self.canvas._no_tint = True                         # цвета предпросмотра — цвета оверлея, акцент лаунчера их не трогает
        self.canvas.pack(padx=11, pady=11)
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<B1-Motion>", lambda e: self.ed_motion(e) if self.page == "general" else None)
        self.canvas.bind("<ButtonRelease-1>", lambda e: self.ed_release(e) if self.page == "general" else None)
        self.canvas.bind("<Double-Button-1>", lambda e: self.ed_double(e) if self.page == "general" else None)
        self.canvas.bind("<Motion>", self.on_hover)
        self.canvas.bind("<Leave>", self.on_leave)

        holder = ttk.Frame(self, width=self.RW)
        self._settings_holder = holder
        self.bind("<Configure>", self.fit_settings_width, add="+")
        holder.grid(row=0, column=1, sticky="nsew")
        holder.grid_propagate(False)
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(1, weight=1)
        self.sq = tk.StringVar()
        sbar = tk.Frame(holder, bg=UI_BG)
        sbar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.sq_entry = tk.Entry(sbar, textvariable=self.sq, bg=UI_FIELD, fg=UI_FG, insertbackground=UI_FG, relief="flat",
                                 highlightthickness=1, highlightbackground=UI_BORDER, highlightcolor=UI_ACCENT, font=("Segoe UI", 10))
        self.sq_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.open_btn = tk.Label(sbar, text="", bg=UI_FIELD, fg=UI_FG, font=("Segoe UI", 10), padx=10, pady=4, cursor="hand2", width=15)
        self.open_btn.pack(side="left", padx=(6, 0), ipady=2)
        self.open_btn.bind("<Button-1>", lambda e: self.toggle_all())
        self.sq_hint = tr("Найти настройку на этой странице…")
        self._sq_ph = True
        self.sq_entry.config(fg=UI_DIM)
        self.sq_entry.insert(0, self.sq_hint)

        def sq_in(e=None):
            if self._sq_ph:
                self._sq_ph = False
                self.sq_entry.delete(0, "end")
                self.sq_entry.config(fg=UI_FG)

        def sq_out(e=None):
            if not self.sq.get().strip():
                self._sq_ph = True
                self.sq_entry.delete(0, "end")
                self.sq_entry.insert(0, self.sq_hint)
                self.sq_entry.config(fg=UI_DIM)
        self.sq_entry.bind("<FocusIn>", sq_in)
        self.sq_entry.bind("<FocusOut>", sq_out)
        self.sq_entry.bind("<Escape>", lambda e: (self.sq.set(""), self.settings_filter()))
        self.sq.trace_add("write", lambda *a: self.settings_filter())
        self.scroll = tk.Canvas(holder, bg=UI_BG, highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(holder, orient="vertical", command=self.scroll.yview)
        self.scroll.configure(yscrollcommand=sb.set)
        self.scroll.grid(row=1, column=0, sticky="nsew")
        sb.grid(row=1, column=1, sticky="ns")
        self.settings = ttk.Frame(self.scroll)
        self.settings.columnconfigure(0, weight=1)
        win = self._swin = self.scroll.create_window(0, 0, window=self.settings, anchor="nw")
        self.scroll.bind("<Configure>", lambda e: self.scroll.itemconfigure(win, width=e.width))
        # область прокрутки — по размеру самих настроек, а не по bbox: иначе въезд страницы сбоку сдвигал бы вид
        self.settings.bind("<Configure>", lambda e: self.scroll.configure(scrollregion=(0, 0, e.width, e.height)))
        enable_wheel(self.scroll, holder)

        # 2.13: нижняя панель — слева статус сохранения, справа тихие действия, затем «Сохранить» и одна главная кнопка
        tk.Frame(self, bg=UI_BORDER, height=1).grid(row=1, column=0, columnspan=2, sticky="new", pady=(10, 0))
        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(21, 0))
        st = tk.Frame(bar, bg=UI_BG)
        st.pack(side="left")
        self.dirty_dot = tk.Label(st, text="●", bg=UI_BG, fg=UI_BG, font=("Segoe UI", 10), bd=0)
        self.dirty_dot.pack(side="left", padx=(2, 6))
        self.dirty_lbl = tk.Label(st, text=tr("Всё сохранено"), bg=UI_BG, fg=UI_DIM, font=("Segoe UI", 10), bd=0)
        self.dirty_lbl.pack(side="left")
        more = ttk.Menubutton(bar, text=tr("Ещё"), style="Ghost.TMenubutton")
        mm = tk.Menu(more, tearoff=0, bg=UI_PANEL, fg=UI_FG, activebackground=UI_ACCENT, activeforeground=UI_ACCENT_FG, bd=0,
                     font=("Segoe UI", 10))
        mm.add_command(label=tr("Демо без игры"), command=lambda: self.launch("demo"))
        mm.add_command(label=tr("Проверить оверлей"), command=self.selftest)
        mm.add_command(label=tr("Журнал"), command=self.show_log)
        mm.add_separator()
        mm.add_command(label=tr("Сбросить положение окон"), command=self.reset_pos)
        mm.add_command(label=tr("Перезапустить оверлей"), command=self.restart_overlay)
        if self.game == "rf2":
            mm.add_command(label=tr("Настроить плагин rF2"), command=self.setup_rf2_plugin)
        more.configure(menu=mm)
        more.pack(side="right")
        ttk.Button(bar, text="Сохранить и применить", style="Accent.TButton", command=self.save_apply).pack(side="right", padx=(0, 8))
        self.btn_save = ttk.Button(bar, text="Сохранить", command=self.save)
        self.btn_save.pack(side="right", padx=(0, 8))
        self.btn_run = ttk.Button(bar, text=f"Запустить оверлей ({GAMES[self.game]})", command=self.run_or_stop, style="Ghost.TButton")
        self.btn_run.pack(side="right", padx=(0, 20))
        self.btn_move = ttk.Button(bar, text="Двигать окна", command=self.toggle_move, style="Ghost.TButton")
        self.btn_move.pack(side="right", padx=(0, 8))
        Tip(self.btn_move, "Окна можно двигать мышью и растягивать за угол. Края экрана и соседние окна притягивают (Shift — без магнита).")
        self.msg = ttk.Label(self, text="", style="Dim.TLabel")
        self.msg.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

    # ---------- страницы ----------
    def open_page(self, key):
        self.app.select_game(self.game)
        self.show_page(key)

    def mark_view(self, view):
        """Подсветка в левом списке: страница оверлея или «Статистика» / «Настройки лаунчера»."""
        in_game = view not in ("stats", "settings", "home", "setups", "apps")
        for k, (row, lbl, dot, strip) in self.rows_ui.items():
            sel = in_game and k == self.page
            bg = UI_FIELD if sel else UI_PANEL
            for w in (row, lbl, dot, getattr(row, "_icon", row)):
                w.config(bg=bg)
            _nav_icon(row, sel)
        for k, (row, lbl, dot, strip) in self.extra_ui.items():
            sel = view == k
            bg = UI_FIELD if sel else UI_PANEL
            for w in (row, lbl, dot, getattr(row, "_icon", row)):
                w.config(bg=bg)
            _nav_icon(row, sel)

    def show_page(self, key):
        self.page = key
        for k, (row, lbl, dot, strip) in self.rows_ui.items():
            sel = k == key
            bg = UI_FIELD if sel else UI_PANEL
            for w in (row, lbl, dot, getattr(row, "_icon", row)):
                w.config(bg=bg)
            _nav_icon(row, sel)
        self.mark_view(self.game)
        try:
            self.app.mark_tabs()
        except Exception:                                # noqa: BLE001
            pass
        self.canvas.config(height=min(190, self.PH) if key == "apps" else self.gen_h() if key == "general" else self.PH)
        self.scroll.yview_moveto(0)
        self.title.config(text=tr(next(t for k, t, _ in PAGES if k == key)))
        try:
            if key == "general" and getattr(self, "editor_on", True):
                self.note.grid_remove()
                self.ed_bar.grid(row=1, column=0, sticky="ew", pady=(4, 10))
                self.ed_bar_sync()
            else:
                self.ed_bar.grid_remove()
                self.note.grid()
        except (tk.TclError, AttributeError):
            pass
        IR_NOTES = {"radar": "Вы в центре. Красная размытая полоса сбоку — машина рядом, её высота показывает, насколько она впереди или позади. "
                             "Жёлтое свечение спереди/сзади — расстояние до машины. Пропадает, когда рядом никого нет."}
        self.note.config(text=tr((IR_NOTES.get(key) if self.game == "iracing" else None) or PAGE_NOTES.get(key, "Все панели оверлея сразу. Клик по панели в предпросмотре включает или выключает её. "
                                                      "Шрифт и цвета общие для всего оверлея.")))
        self.fit_later()
        t_build = time.perf_counter()
        self.scroll.itemconfigure(self._swin, state="hidden")        # страница собирается скрытой: без промежуточных перерисовок, показываем готовой
        for w in self.settings.winfo_children():
            w.destroy()
        self.swatches, self.value_lbls, self._cards = [], [], []
        self.build_settings(key)
        self.finish_cards(key)
        self._sf_hidden = []
        if getattr(self, "sq_entry", None) is not None and not getattr(self, "_sq_ph", True):
            self.sq.set("")
            self.canvas.focus_set()
        self.settings_filter()
        translate_tree(self.settings)
        t_built = time.perf_counter()
        self.scroll.itemconfigure(self._swin, state="normal")
        self.refresh()
        t_ref = time.perf_counter()
        # тяжёлую страницу не анимируем: въезд большой колонки на медленной отрисовке только тормозит (быстрые страницы въезжают как раньше)
        heavy = (t_built - t_build) > 0.11
        slide_in(self.scroll, self._swin, self.title, still=key == "general" or heavy)
        if getattr(self, "_armed", False) and read_json(LAUNCHER_CFG).get("perf_log"):     # замер включён: отдельно меряем раскладку и отрисовку (без замера её не форсируем — иначе окно показывается раньше заставки)
            t_idle = time.perf_counter()
            self.update_idletasks()
            self.log_page_time(key, t_built - t_build, t_ref - t_built, heavy, time.perf_counter() - t_idle)

    def log_page_time(self, key, build, refresh, heavy, paint=0.0):
        """При включённом замере скорости пишет в logs\\perf-launcher.log, сколько уходит на смену страницы."""
        try:
            if not read_json(LAUNCHER_CFG).get("perf_log"):
                return
            os.makedirs(LOGS, exist_ok=True)
            p = os.path.join(LOGS, "perf-launcher.log")
            if os.path.exists(p) and os.path.getsize(p) > 200000:
                return
            with open(p, "a", encoding="utf-8") as f:
                f.write("%s %s: сборка %.0f мс, предпросмотр %.0f мс, отрисовка %.0f мс%s\n" % (
                    time.strftime("%H:%M:%S"), key, build * 1000, refresh * 1000, paint * 1000, ", без въезда" if heavy else ""))
        except Exception:
            pass

    # --- помощники: настройки раскладываются по карточкам, подписи и элементы выровнены по сетке
    def pages(self):
        return [pg for pg in PAGES if not (self.game == "lmu" and pg[0] == "lights")]

    def card(self, title, side):
        """Раздел настроек под спойлером: заголовок со знаком +/−, внутри — сетка элементов."""
        wrap = RoundBox(side, radius=14, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.18), shadow=8)
        wrap.pack(fill="x", pady=(0, 10))
        hdr = tk.Frame(wrap.inner, bg=UI_BG, cursor="hand2")
        hdr.pack(fill="x", padx=2, pady=(2, 0))
        lb = tk.Label(hdr, text=tr(title), bg=UI_BG, fg=UI_FG, font=("Segoe UI Semibold", 11), anchor="w",
                      padx=14, pady=11, cursor="hand2")
        lb.pack(side="left", fill="x", expand=True)
        sign = tk.Label(hdr, text="▸", bg=UI_BG, fg=UI_DIM, font=("Segoe UI", 11), padx=12, cursor="hand2")
        sign.pack(side="right")
        f = ttk.Frame(wrap.inner, padding=(16, 4, 16, 12))
        f.columnconfigure(0, minsize=185)
        f._r = 0
        key = (self.page, title)
        card = {"wrap": wrap, "hdr": hdr, "body": f, "sign": sign, "key": key, "lb": lb, "title": title}
        self._cards.append(card)

        def toggle(e=None, c=card):
            self._open[c["key"]] = not self._open.get(c["key"], False)
            self.apply_card(c)
        for w in (hdr, lb, sign):
            w.bind("<Button-1>", toggle)
        return f

    def apply_card(self, c):
        on = self._open.get(c["key"], False)
        c["sign"].config(text="▾" if on else "▸", fg=UI_ACCENT if on else UI_DIM)
        c["lb"].config(fg=UI_FG)
        self.sync_open_btn()
        if on:
            c["body"].pack(fill="x", padx=2, pady=(0, 2))
        else:
            c["body"].pack_forget()

    def finish_cards(self, page):
        """Одна карточка — без спойлера, иначе первая раскрыта, остальные свёрнуты (как их оставил пользователь)."""
        for i, c in enumerate(self._cards):
            if len(self._cards) == 1:
                c["hdr"].pack_forget()
                c["body"].pack(fill="x", padx=2, pady=2)
                continue
            self._open.setdefault(c["key"], i == 0 or c["key"][1].startswith("Сетапы"))
            self.apply_card(c)

    @staticmethod
    def nr(parent, r=None):
        if r is None:
            r = getattr(parent, "_r", 0)
        parent._r = max(getattr(parent, "_r", 0), r + 1)
        return r

    def lab(self, parent, r, label, c=0):
        r = self.nr(parent, r)
        lb = ttk.Label(parent, text=label)
        lb.grid(row=r, column=c, sticky="w", padx=(0, 12), pady=2)
        if label in TIPS:
            Tip(lb, TIPS[label])
        return r

    def tg(self, parent, r, text, var, c=0, span=3, bg=None):
        r = self.nr(parent, r)
        t_ = Toggle(parent, text, var, bg=bg)
        t_.grid(row=r, column=c, columnspan=span, sticky="w", pady=3, padx=(0, 16))
        if text in TIPS:
            Tip(t_.lbl, TIPS[text])

    def slider(self, parent, r, label, var, lo, hi, fmt, cmd=None):
        r = self.lab(parent, r, label)
        sc = ttk.Scale(parent, from_=lo, to=hi, variable=var, length=150, **({"command": cmd} if cmd else {}))
        sc.grid(row=r, column=1, sticky="w", pady=2)
        try:
            is_size = fmt(1.5).endswith("×")
        except Exception:
            is_size = False
        if is_size:                                   # размер окна: можно вписать число руками (1.00 = обычный)
            sp = ttk.Spinbox(parent, from_=lo, to=hi, increment=0.05, textvariable=var, width=6, format="%.2f")
            sp.grid(row=r, column=2, sticky="w", padx=(8, 0))
            sp.bind("<FocusOut>", lambda e, v=var, a=lo, b=hi: self._clamp_var(v, a, b))
            sp.bind("<Return>", lambda e, v=var, a=lo, b=hi: self._clamp_var(v, a, b))
            return
        lb = ttk.Label(parent, text="", style="Dim.TLabel", width=7)
        lb.grid(row=r, column=2, sticky="w", padx=(8, 0))
        self.value_lbls.append((var, lb, fmt))

    def sync_op_all(self, _=None):
        """Общий ползунок непрозрачности: выставляет её у всех панелей; потом любую можно поправить отдельно."""
        try:
            val = round(max(0.2, min(1.0, float(self.v["op_all"].get()))), 2)
        except (tk.TclError, ValueError):
            return
        for k in OP_DEFAULT:
            if k in ("radar", "lights", "limiter"):          # эти панели общий ползунок не трогает
                continue
            var = self.v.get("op_" + k)
            if var is not None and abs(float(var.get()) - val) > 1e-6:
                var.set(val)

    @staticmethod
    def _clamp_var(var, lo, hi):
        try:
            v = float(str(var.get()).replace(",", "."))
        except (tk.TclError, ValueError):
            v = 1.0
        var.set(round(max(lo, min(hi, v)), 2))

    def spin(self, parent, r, label, key, lo, hi, hint=""):
        r = self.lab(parent, r, label)
        ttk.Spinbox(parent, from_=lo, to=hi, textvariable=self.v[key], width=6).grid(row=r, column=1, sticky="w", pady=2)
        if hint:
            ttk.Label(parent, text=hint, style="Dim.TLabel").grid(row=r, column=2, sticky="w", padx=(8, 0))

    def combo(self, parent, r, label, key, values, width=9):
        r = self.lab(parent, r, label)
        ttk.Combobox(parent, textvariable=self.v[key], values=values, state="readonly", width=width).grid(row=r, column=1, sticky="w", pady=2)

    def mcombo(self, parent, label, key, width=24):
        r = self.lab(parent, None, label)
        ttk.Combobox(parent, textvariable=self.v[key], values=[tr(lab) for _, lab in MODES[key]], state="readonly",
                     width=14).grid(row=r, column=1, columnspan=2, sticky="ew", pady=2)
        parent.columnconfigure(1, weight=1)

    def driver_tags_card(self, parent):
        box = self.card("Теги пилотов", parent)
        name, tag, status = tk.StringVar(), tk.StringVar(), tk.StringVar()
        current, stored = tr("Текущая сессия"), tr("Сохранённые теги")
        source = tk.StringVar(value=current)
        sessions = {}
        choices = {}
        labels = {key: f"{glyph}  {tr(ru)}" for key, (ru, _, glyph, _) in DRIVER_TAG_PRESETS.items()}
        r = self.lab(box, None, "Сессия")
        session_box = ttk.Combobox(box, textvariable=source, values=(current, stored), state="readonly")
        session_box.grid(row=r, column=1, columnspan=2, sticky="ew", pady=2)
        r = self.lab(box, None, "Пилот")
        pilots = ttk.Combobox(box, textvariable=name, state="readonly")
        pilots.grid(row=r, column=1, columnspan=2, sticky="ew", pady=2)
        r = self.lab(box, None, "Тег")
        ttk.Combobox(box, textvariable=tag, values=list(labels.values())).grid(
            row=r, column=1, columnspan=2, sticky="ew", pady=2)
        box.columnconfigure(1, weight=1)

        def refresh_sessions():
            sessions.clear()
            for path, data in load_sessions():
                if data.get("game") != self.game:
                    continue
                label = f"{data.get('started') or os.path.basename(path)} · {data.get('track') or '—'} · {data.get('label') or data.get('kind', '')}"
                if label in sessions:
                    label = f"{label} · {os.path.basename(path)}"
                sessions[label] = data
            session_box.configure(values=(current, stored, *sessions))

        def refresh(_event=None):
            selected_source = source.get()
            if selected_source == current:
                roster = session_tag_drivers(self.game)
            elif selected_source == stored:
                roster = [dict(entry, id=key) for key, entry in saved_driver_tags(self.game).items()]
            else:
                roster = archived_tag_drivers(sessions.get(selected_source, {}))
            current_id = choices.get(name.get(), {}).get("id")
            choices.clear()
            selected = ""
            for entry in sorted(roster, key=lambda item: item["name"].casefold()):
                number = entry.get("number")
                label = f"{entry['name']}  ·  #{number}" if number else entry["name"]
                label_base, suffix = label, 2
                while label in choices:
                    label = f"{label_base} ({suffix})"
                    suffix += 1
                choices[label] = entry
                if entry["id"] == current_id:
                    selected = label
            pilots.configure(values=list(choices))
            name.set(selected)
            if not selected:
                tag.set("")
            status.set("" if roster else tr("Выбери прошлую сессию из статистики." if selected_source == current
                                            else "Пилотов в этой сессии нет."))

        def tag_key(entry, tags):
            key = entry["id"]
            if key in tags:
                return key
            by_name, _ = driver_identity(entry["name"])
            if by_name in tags and sum(driver_identity(x["name"])[0] == by_name for x in choices.values()) == 1:
                return by_name
            return key

        def select(_event):
            entry = choices.get(name.get())
            if entry is None:
                return
            tags = saved_driver_tags(self.game)
            saved = tags.get(tag_key(entry, tags), {})
            tag.set(labels.get(tag_kind(saved), saved.get("tag", "")))
            status.set("")

        def save(remove=False):
            entry = choices.get(name.get())
            if entry is None:
                status.set(tr("Выбери пилота из списка."))
                return
            raw = tag.get()
            kind = next((key for key, label in labels.items() if raw == label), "custom")
            value = DRIVER_TAG_PRESETS[kind][0] if kind in DRIVER_TAG_PRESETS else " ".join(raw.split())
            if not remove and not 1 <= len(value) <= 12:
                status.set(tr("Введи тег до 12 символов."))
                return
            path = profile_path(self.game)
            data = read_json(path)
            tags = data.get("driver_tags")
            if not isinstance(tags, dict):
                tags = {}
            tags.pop(tag_key(entry, tags), None)
            if not remove:
                tags[entry["id"]] = {"name": entry["name"], "tag": value, "kind": kind}
            data["driver_tags"] = tags
            try:
                write_json(path, data)
            except OSError as e:
                mb_error("Не удалось сохранить", str(e))
                return
            if remove:
                tag.set("")
            status.set(tr("Тег удалён." if remove else "Тег сохранён."))

        session_box.configure(postcommand=refresh_sessions)
        session_box.bind("<<ComboboxSelected>>", refresh)
        pilots.configure(postcommand=refresh)
        pilots.bind("<<ComboboxSelected>>", select)
        r = self.nr(box)
        ttk.Button(box, text=tr("Сохранить тег"), command=save).grid(row=r, column=1, sticky="w", pady=4)
        ttk.Button(box, text=tr("Удалить тег"), command=lambda: save(True)).grid(row=r, column=2, sticky="w", padx=(6, 0), pady=4)
        ttk.Label(box, textvariable=status, style="Dim.TLabel", wraplength=390).grid(
            row=self.nr(box), column=0, columnspan=3, sticky="w")
        refresh()

    def toggles(self, box, items, vars_, ncols=2):
        """Сетка переключателей внутри карточки."""
        ncols = min(ncols, 2)
        r0 = self.nr(box)
        for i, (k, name) in enumerate(items):
            Toggle(box, name, vars_[k]).grid(row=r0 + i // ncols, column=i % ncols, sticky="w", padx=(0, 22), pady=2)
        box._r = r0 + (len(items) + ncols - 1) // ncols
        for c in range(ncols):
            box.columnconfigure(c, minsize=185 if c == 0 else 0)

    def colors(self, parent, keys, start_row):
        per = len(keys)
        for i, key in enumerate(keys):
            r = start_row + i % per
            c = (i // per) * 3
            ttk.Label(parent, text=THEME_NAMES[key]).grid(row=r, column=c, sticky="w", padx=(0, 8), pady=2)
            sw = tk.Label(parent, width=4, bg=self.theme[key].get(), relief="solid", bd=1, cursor="hand2")
            sw._no_tint = True
            sw.grid(row=r, column=c + 1, padx=(0, 6))
            sw.bind("<Button-1>", lambda e, k=key: self.pick(k))
            ttk.Button(parent, text="…", width=3, command=lambda k=key: self.pick(k)).grid(row=r, column=c + 2, padx=(0, 22))
            self.swatches.append((key, sw))
        parent._r = start_row + min(per, len(keys))

    def build_settings(self, key):
        p = self.settings
        L = ttk.Frame(p)
        L.grid(row=0, column=0, sticky="nsew", padx=(14, 6))
        R = L                                                    # все настройки — одним столбиком справа
        elem = next((e for k, _, e in PAGES if k == key), None)
        pct = lambda x: f"{x * 100:.0f}%"
        mult = lambda x: f"{x:.2f}×"
        if key == "apps":
            self.build_apps(L, R)
            return

        def main_card(title="Панель"):
            f = self.card(title, L)
            if elem:
                self.tg(f, None, "Показывать эту панель", self.v[elem])
                self.slider(f, None, "Непрозрачность", self.v["op_" + key], 0.2, 1.0, pct)
                if ("hg_" + key) in self.v:
                    self.tg(f, None, "Скрывать, когда машина в гараже", self.v["hg_" + key])
            return f

        if key == "general":
            self.ed_card = self.card("Выбранное окно", L)
            self.ed_inspect()
            f = self.card("Шрифт и вид", L)
            r = self.lab(f, None, "Шрифт")
            fams = ["(авто)"] + sorted({x for x in tkfont.families() if not x.startswith("@")})
            ttk.Combobox(f, textvariable=self.v["family"], values=fams, state="readonly", width=24).grid(row=r, column=1, columnspan=2, sticky="w", pady=4)
            self.spin(f, None, "Размер шрифта", "font", 8, 28)
            self.tg(f, None, "Скрывать оверлей, когда машина в гараже", self.v["hide_garage"])
            if self.game == "lmu":
                self.tg(f, None, "Скрывать оверлей в меню LMU и на паузе (Esc)", self.v["lmu_menu_hide"])
            self.tg(f, None, "Записывать статистику сессий", self.v["stats"])
            sty = tk.Frame(f, bg=UI_BG)
            sty.grid(row=self.nr(f), column=0, columnspan=3, sticky="ew", pady=(0, 6))
            ttk.Label(f, text="Стиль оверлеев — один клик меняет цвета и вид окон. Дальше всё можно подправить ниже.",
                      style="Dim.TLabel", wraplength=440, justify="left").grid(row=self.nr(f), column=0, columnspan=3, sticky="w", pady=(0, 8))
            for i, (pn, pm, pw, pal) in enumerate(STYLE_PRESETS):
                cv = tk.Canvas(sty, width=132, height=54, bg=UI_BG, highlightthickness=0, cursor="hand2")
                cv.grid(row=i // 3, column=i % 3, padx=(0, 6), pady=(0, 6))
                cv.create_rectangle(1, 1, 131, 53, fill=pal["background"], outline=pal["border"])
                cv.create_rectangle(1, 1, 131, 14, fill=pal["panel"], outline="")
                cv.create_rectangle(1, 1, 4, 14, fill=pal["accent"] if pw != "minimal" else pal["panel"], outline="")
                cv.create_text(10, 8, text=tr(pn), fill=pal["text"], anchor="w", font=("Segoe UI", 8, "bold"))
                for j, ck in enumerate(("accent", "me", "throttle", "brake")):
                    cv.create_rectangle(8 + j * 16, 24, 20 + j * 16, 36, fill=pal[ck], outline="")
                cv.create_text(76, 30, text="1:23.4", fill=pal["text"], anchor="w", font=("Segoe UI", 8))
                cv.create_text(8, 45, text=dict(MODES["win_style"])[pw].split(":")[0], fill=pal["dim"], anchor="w", font=("Segoe UI", 7))
                cv.bind("<Button-1>", lambda e, a=(pm, pw, pal): self.apply_style(*a))
            self.mcombo(f, "Тема оверлеев", "theme_mode")
            self.mcombo(f, "Стиль окон", "win_style", width=34)
            self.mcombo(f, "Отрисовка панелей", "panel_renderer", width=27)
            self.slider(f, None, "Непрозрачность всех панелей", self.v["op_all"], 0.2, 1.0, pct, cmd=self.sync_op_all)
            self.mcombo(f, "Режим прозрачности", "opacity_mode")
            self.mcombo(f, "Раскладки окон", "layout_mode", width=34)
            self.lay_info = ttk.Label(f, text="", style="Dim.TLabel", justify="left", wraplength=440)
            self.lay_info.grid(row=self.nr(f), column=0, columnspan=3, sticky="w", pady=(2, 0))
            ttk.Button(f, text="Сбросить сохранённые раскладки", command=self.reset_layouts).grid(row=self.nr(f), column=0, columnspan=3, sticky="w", pady=(6, 0))
            self.refresh_layout_info()
            pf = self.card("Готовые наборы панелей", L)
            for i, (pname, _) in enumerate(PRESETS):
                Tip(ttk.Button(pf, text=pname, command=lambda n=pname: self.apply_preset(n)), "Набор: " + ", ".join(dict(ELEMENTS)[k] for k in PRESETS[i][1])).w.grid(row=self.nr(pf) if i == 0 else pf._r - 1, column=i, sticky="w", padx=(0, 8), pady=2)
            ttk.Label(pf, text="Один клик включает нужные панели и выключает остальные. Положение окон не меняется.",
                      style="Dim.TLabel", wraplength=440, justify="left").grid(row=pf._r, column=0, columnspan=4, sticky="w", pady=(4, 0))
            pf._r += 1
            els = [e for e in ELEMENTS if not (self.game == "lmu" and e[0] == "lights")]
            self.toggles(self.card("Какие панели показывать", L), els, self.v, ncols=2)
            cf = self.card("Цвета", R)
            self.colors(cf, PAGE_COLORS["general"], 0)
            ttk.Button(cf, text="Сбросить цвета", command=self.reset_colors).grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
            return
        if key == "standings":
            f = main_card()
            self.slider(f, None, "Размер таблицы", self.v["scale_standings"], 0.5, 3.0, mult)
            self.mcombo(f, "Вид тайминга", "stand_mode")
            self.spin(f, None, "Строк в таблице", "rows", 4, 60)
            self.tg(f, None, "Только мой класс", self.v["class_only"])
            self.tg(f, None, "Скрывать, когда машина в гараже", self.v["hide_garage"])
            g = self.card("Бегущая строка", L)
            self.spin(g, None, "Ширина, пикселей", "ticker_w", 400, 3000)
            self.spin(g, None, "Скорость, пикселей в секунду", "ticker_speed", 20, 300)
            self.driver_tags_card(L)
            self.toggles(self.card("Колонки таблицы", R), [(k, n) for k, n, _ in STAND_COLS if (k != "irat" or self.game == "iracing") and not (self.game == "iracing" and k in ("fuel", "ve"))], self.cols, ncols=3)
            self.toggles(self.card("Шапка таблицы", R), [("st_session", "Название сессии"), ("st_timer", "Таймер: круг / осталось"),
                                                         ("st_clock", "Локальное время")], self.v, ncols=1)
            self.toggles(self.card("Выделение в таблице", R), [("st_poscol", "Смена позиции: зелёный — выиграл, красный — потерял"),
                                                               ("st_battle", "Борьба (до 0,2 с): жёлтым"),
                                                               ("st_pitinfo", "Пит-стоп у фамилии: круг и время (гонка)")]
                        + ([("st_radio", "Рация: значок у говорящего")] if self.game == "iracing" else []), self.v, ncols=1)
        elif key == "relative":
            f = main_card()
            self.slider(f, None, "Размер", self.v["scale_relative"], 0.5, 2.5, mult)
            self.spin(f, None, "Машин впереди", "rel_ahead", 0, 8)
            self.spin(f, None, "Машин позади", "rel_behind", 0, 8)
            self.toggles(self.card("Колонки релатива", R), [(k, n) for k, n in REL_COLS if k != "irat" or self.game == "iracing"], self.relc, ncols=3)
        elif key == "pedals":
            f = main_card()
            self.slider(f, None, "Размер", self.v["scale_pedals"], 0.5, 2.5, mult)
            self.spin(f, None, "График, секунд", "ped_seconds", 4, 20)
            self.tg(f, None, "Скорость в милях в час (иначе км/ч)", self.v["speed_mph"])
            self.mcombo(f, "Вид руля", "wheel_style", width=26)
            self.toggles(self.card("Что показывать", L), PED_PARTS, self.pedc, ncols=2)
            g = self.card("Шифт-лайт", R)
            self.tg(g, None, "Полоса огней по оборотам", self.v["shiftlight"])
            self.slider(g, None, "Начало", self.v["shift_start"], 50, 95, lambda x: f"{x:.0f}%")
            self.slider(g, None, "Мигание", self.v["shift_flash"], 90, 100, lambda x: f"{x:.0f}%")
        elif key == "trackmap":
            f = main_card()
            self.mcombo(f, "Вид карты", "map_mode", width=26)
            self.mcombo(f, "Отрисовка карты", "map_renderer")
            self.tg(f, None, "Показывать ветер на карте", self.v["map_wind"])
            self.slider(f, None, "Размер карты", self.v["map_scale"], 0.5, 3.0, mult)
            self.spin(f, None, "Размер машин соперников", "map_dot", 4, 20)
            self.spin(f, None, "Размер вашей машины", "map_pdot", 6, 30)
            self.combo(f, None, "Поворот карты", "map_rot", self.ROT)
            self.mcombo(f, "Стиль карты", "map_style", width=30)
            self.tg(f, None, "Подложка под картой", self.v["map_bg"])
            self.tg(f, None, "Один цвет соперников в классическом стиле", self.v["map_one_color"])
            h = self.card("Местная карта", L)
            self.combo(h, None, "Радиус, м", "map_radius", [str(x) for x in MAP_RADII])
            self.tg(h, None, "«Вперёд» всегда вверх (иначе север сверху)", self.v["map_headup"])
            g = self.card("На карте", R)
            self.tg(g, None, "Номера мест на машинах", self.v["map_nums"])
            self.tg(g, None, "Номера поворотов (полная карта)", self.v["map_turns"])
            self.tg(g, None, "Машины на пит-лейне", self.v["map_pit"])
            self.tg(g, None, "Разделение по секторам и линия старта", self.v["map_sectors"])
            self.tg(g, None, "Зеркально отразить карту", self.v["map_mirror"])
            if self.game == "iracing":
                self.tg(g, None, "Схема трассы с сайта iRacing (скачивается сама; нет схемы — карта по вашей траектории)", self.v["map_ir_svg"])
            ttk.Button(g, text="Стереть сохранённые карты трасс", command=self.erase_maps).grid(row=self.nr(g), column=0, columnspan=3, sticky="w", pady=(8, 0))
        elif key == "radar":
            f = main_card()
            self.slider(f, None, "Размер радара", self.v["radar_scale"], 0.5, 3.0, mult)
            self.combo(f, None, "Дальность, м", "radar_range", [str(x) for x in RADAR_RANGES])
            if self.game == "iracing":
                sc = self.card("Как это выглядит", R)
                self.radar_scn = "all"
                for i, (code, lab) in enumerate((("left", "Машина слева"), ("both", "Спереди и сзади"),
                                                 ("none", "Никого рядом"), ("all", "Всё сразу"))):
                    ttk.Button(sc, text=lab, command=lambda n=code: self.radar_scenario(n)).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 8), pady=2)
                ttk.Label(sc, text="Нажми — предпросмотр слева покажет, как радар выглядит в этой ситуации.", style="Dim.TLabel",
                          wraplength=440, justify="left").grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))
            g = self.card("Оформление", R)
            if self.game != "iracing":
                self.tg(g, None, "Красные дуги, когда машина сбоку", self.v["radar_arcs"])
            self.tg(g, None, "Плавное проявление при приближении", self.v["radar_fade"])
        elif key == "weather":
            f = main_card()
            self.slider(f, None, "Размер", self.v["scale_weather"], 0.5, 2.5, mult)
            self.mcombo(f, "Вид", "weather_view", width=28)
            self.toggles(self.card("Карточки погоды", R), WX_CARDS, self.wxc, ncols=2)
        elif key == "lights":
            f = main_card()
            self.slider(f, None, "Размер", self.v["scale_lights"], 0.5, 2.5, mult)
            self.spin(f, None, "Зелёный горит, секунд", "lights_hold", 1, 10)
        elif key == "limiter":
            f = main_card()
            self.slider(f, None, "Размер", self.v["scale_limiter"], 0.5, 2.5, mult)
        elif key == "delta":
            f = main_card()
            self.slider(f, None, "Размер", self.v["scale_delta"], 0.5, 2.5, mult)
            self.mcombo(f, "Тема", "delta_theme", width=26)
            self.mcombo(f, "Сравнивать", "delta_ref", width=22)
            r_sb = self.nr(f)
            sb = Toggle(f, "Полоска дельты внизу", self.v["delta_sec_bar"])
            sb.grid(row=r_sb, column=0, columnspan=3, sticky="w", pady=3, padx=(0, 16))
            cws = []
            for i, (k, nm) in enumerate((("delta_show_session", "Круг «Лучший круг сессии»"), ("delta_show_mine", "Круг «Мой лучший круг»"), ("delta_show_pred", "Круг «Прогноз»"))):
                w_ = Toggle(f, nm, self.v[k])
                w_.grid(row=r_sb + 1 + i, column=0, columnspan=3, sticky="w", pady=3, padx=(0, 16))
                cws.append(w_)
            def _vis(*_a, sb=sb, cws=cws):
                t = self.mode_val("delta_theme")
                try:
                    sb.grid() if t == "sectors" else sb.grid_remove()
                    for w_ in cws:
                        w_.grid() if t not in ("full", "bar", "sectors") else w_.grid_remove()
                except tk.TclError:
                    pass
            self.v["delta_theme"].trace_add("write", _vis)
            _vis()
            f._r = r_sb + 4
            self.slider(f, None, "Шкала, секунд (±)", self.v["delta_range"], 0.3, 3.0, lambda x: f"{x:.1f} с")
        elif key in ("alerts", "tyres", "pitplan", "gaps", "engine", "sesstime", "clock", "speedo", "laplog", "micro", "bestlap"):
            f = main_card()
            self.slider(f, None, "Размер", self.v["scale_" + key], 0.5, 2.5, mult)
            if key == "speedo":
                self.mcombo(f, "Вид", "speedo_view", width=30)
                self.spin(f, None, "Шкала циферблата, км/ч", "speedo_max", 120, 450, "км/ч")
            if key == "laplog":
                self.spin(f, None, "Сколько кругов показывать", "laplog_count", 1, 12)
                self.mcombo(f, "Дельта считается", "laplog_ref")
                self.tg(f, None, "Показывать дельту", self.v["laplog_delta"])
                self.tg(f, None, "Показывать температуру трассы", self.v["laplog_temp"])
                self.tg(f, None, "Показывать строку «Лучший круг»", self.v["laplog_best"])
                self.tg(f, None, "Рекорд машины на этой трассе", self.v["laplog_record"])
                self.tg(f, None, "Новые круги сверху", self.v["laplog_newest"])
            if key == "bestlap":
                self.spin(f, None, "Показывать, секунд", "bestlap_hold", 2, 15)
                self.tg(f, None, "Только мой класс", self.v["bestlap_class"])
                self.tg(f, None, "Плашка под надписью (вместо прозрачного вида)", self.v["bestlap_plate"])
            if key == "micro":
                self.spin(f, None, "Сколько кусков в круге", "micro_n", 5, 40)
                ttk.Label(f, text="Фиолетовый — лучший кусок среди всех в твоём классе,\nзелёный — твой личный лучший, жёлтый — хуже твоего лучшего.\nПервый полный круг без боксов — только зелёный, дальше сравнение.",
                          style="Dim.TLabel", justify="left").grid(row=self.nr(f), column=0, columnspan=3, sticky="w", pady=(2, 0))
            if key == "clock":
                self.tg(f, None, "Показывать секунды", self.v["clock_seconds"])
            if key == "alerts":
                self.combo(f, None, "Пит-стоп: топлива меньше, кругов", "fuel_pit_laps", ["0", "0.5", "1", "1.5", "2"])
                ttk.Label(f, text="0 — выключить. Красная плашка «ПИТ-СТОП»,\nкогда топлива меньше, чем на столько кругов\n(нужен один полный круг — для расхода).",
                          style="Dim.TLabel", justify="left").grid(row=self.nr(f), column=0, columnspan=3, sticky="w", pady=(2, 0))
            if key == "tyres":
                self.mcombo(f, "Вид", "tyres_view", width=28)
            if key == "engine":
                self.mcombo(f, "Вид", "engine_view", width=28)
        elif key == "fuel":
            f = main_card()
            self.slider(f, None, "Размер окна", self.v["fuel_scale"], 0.5, 2.0, mult)
            self.combo(f, None, "Запас, кругов", "fuel_reserve", RESERVES)
            self.spin(f, None, "Средний расход за", "fuel_avg", 1, 10, "кругов")
            if self.game == "lmu":
                g = self.card("Виртуальная энергия (LMU)", R)
                self.tg(g, None, "Показывать блок энергии и её расчёт", self.v["fuel_ve"])
                self.combo(g, None, "Запас энергии, кругов", "ve_reserve", RESERVES)
                ttk.Label(g, text="Остаток в %, расход за круг, среднее и сколько\nэнергии нужно до финиша — как для топлива.",
                          style="Dim.TLabel", justify="left").grid(row=self.nr(g), column=0, columnspan=3, sticky="w", pady=(2, 0))
        keys = PAGE_COLORS.get(key, [])
        if keys:
            cf = self.card("Цвета (общие для всего оверлея)", R)
            self.colors(cf, keys, 0)

    def build_apps(self, L, R):
        app = self.app
        box = self.card("Запускать вместе с оверлеем этой игры", L)
        self.app_status, self.custom_status, self.app_link = {}, {}, {}
        for i, (key, name) in enumerate(companions_for(self.game)):
            r = self.nr(box)
            Toggle(box, name + ("" if companion_runs(key, self.game) else tr(" (запускается только для iRacing)")),
                   self.v["app_" + key]).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
            r = self.nr(box)
            ttk.Entry(box, textvariable=app.app_vars[key], width=34).grid(row=r, column=0, columnspan=2, sticky="ew", pady=(2, 0))
            ttk.Button(box, text="Обзор…", command=lambda k=key: app.browse_app(k)).grid(row=r, column=2, padx=6, pady=(2, 0))
            lb = ttk.Label(box, text="", style="Dim.TLabel", wraplength=420, justify="left")
            lb.grid(row=self.nr(box), column=0, columnspan=3, sticky="w")
            self.app_status[key] = lb
            lk = tk.Label(box, text=tr("Скачать программу"), bg=UI_PANEL, fg=UI_ACCENT, cursor="hand2",
                          font=("Segoe UI", 9, "underline"), anchor="w")
            lk.grid(row=self.nr(box), column=0, columnspan=3, sticky="w", pady=(0, 2))
            lk.bind("<Button-1>", lambda e, k=key: webbrowser.open(APP_DOWNLOAD[k]))
            self.app_link[key] = lk
        cbox = self.card("Свои программы", L)
        self.custom_vars = {}
        for it in app.cfg["custom_apps"]:
            r = self.nr(cbox)
            en = tk.BooleanVar(value=self.game in it["games"])
            pv = tk.StringVar(value=it["path"])
            self.custom_vars[it["id"]] = (en, pv)
            en.trace_add("write", lambda *a, i=it["id"]: self.on_custom(i))
            pv.trace_add("write", lambda *a, i=it["id"]: self.on_custom(i))
            Toggle(cbox, it["name"], en).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
            r = self.nr(cbox)
            ttk.Entry(cbox, textvariable=pv, width=30).grid(row=r, column=0, columnspan=2, sticky="ew", pady=(2, 0))
            ttk.Button(cbox, text="Обзор…", command=lambda i=it["id"]: self.browse_custom(i)).grid(row=r, column=2, padx=6, pady=(2, 0))
            ttk.Button(cbox, text="×", width=3, command=lambda i=it["id"]: app.remove_custom(i)).grid(row=r, column=3, pady=(2, 0))
            lb = ttk.Label(cbox, text="", style="Dim.TLabel", wraplength=420, justify="left")
            lb.grid(row=self.nr(cbox), column=0, columnspan=3, sticky="w")
            self.custom_status[it["id"]] = lb
        if not app.cfg["custom_apps"]:
            ttk.Label(cbox, text="Здесь можно добавить любое приложение или ярлык — оно запустится вместе с оверлеем.",
                      style="Dim.TLabel", wraplength=420, justify="left").grid(row=self.nr(cbox), column=0, columnspan=4, sticky="w", pady=(0, 4))
        ttk.Button(cbox, text="+ Добавить программу…", style="Accent.TButton", command=app.add_custom).grid(
            row=self.nr(cbox), column=0, sticky="w", pady=(10, 0))
        obox = self.card("Параметры", L)
        Toggle(obox, "Закрывать эти программы вместе с оверлеем", app.apps_close_var).grid(
            row=self.nr(obox), column=0, columnspan=4, sticky="w", pady=4)
        ttk.Label(obox, text="Путь можно не указывать, если программа стоит в обычном месте — лаунчер найдёт её сам. "
                  "Уже запущенные программы повторно не открываются.", style="Dim.TLabel", wraplength=440, justify="left").grid(
            row=self.nr(obox), column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.update_app_status()

    def on_custom(self, cid):
        it = next((c for c in self.app.cfg["custom_apps"] if c["id"] == cid), None)
        pair = self.custom_vars.get(cid)
        if not it or not pair:
            return
        en, pv = pair
        try:
            it["path"] = pv.get().strip()
            games = set(it["games"])
            (games.add if en.get() else games.discard)(self.game)
            it["games"] = sorted(games)
        except tk.TclError:
            return
        self.app.save_cfg()
        self.update_app_status()
        self.changed()

    def browse_custom(self, cid):
        path = filedialog.askopenfilename(parent=self.app.root, title=tr("Выберите программу"),
                                          filetypes=[(tr("Программы и ярлыки"), "*.exe *.lnk *.bat *.cmd"), (tr("Все файлы"), "*.*")])
        if path and cid in self.custom_vars:
            self.custom_vars[cid][1].set(os.path.normpath(path))

    def update_app_status(self):
        for key, lb in getattr(self, "app_status", {}).items():
            try:
                path = resolve_app(key, self.app.cfg)
                typed = self.app.app_vars[key].get().strip()
                lk = getattr(self, "app_link", {}).get(key)
                if lk is not None:
                    lk.grid() if not path else lk.grid_remove()          # «Скачать программу» — только если её нет
                if path:
                    lb.config(text=tr("Найдена: ") + path, foreground=UI_GREEN_DK if UI_THEME_NAME == "light" else UI_GREEN)
                    lb.grid()
                elif typed:
                    lb.config(text=tr("Файл не найден — проверьте путь"), foreground="#ff5a4f")
                    lb.grid()
                else:
                    lb.grid_remove()                        # не найдена и путь не задан — подсказка есть в предпросмотре
            except tk.TclError:
                pass
        for cid, lb in getattr(self, "custom_status", {}).items():
            try:
                it = next((c for c in self.app.cfg["custom_apps"] if c["id"] == cid), None)
                ok = bool(it and resolve_app(cid, self.app.cfg))
                lb.config(text=tr("Найдена: ") + it["path"] if ok else tr("Файл не найден — проверьте путь"),
                          foreground=(UI_GREEN_DK if UI_THEME_NAME == "light" else UI_GREEN) if ok else "#ff5a4f")
            except tk.TclError:
                pass

    # ---------- данные ----------
    def num(self, key, default, cast=float):
        try:
            return cast(self.v[key].get())
        except (tk.TclError, ValueError):
            return default

    @staticmethod
    def sync_keys():
        """Настройки, которые оверлей сам меняет в игре (окно режима перемещения, колесо мыши, меню): вкл/выкл панелей, размеры, виды."""
        return [k for k, _ in ELEMENTS] + list(SCALE_DEFAULT) + list(MODES)

    def merge_external(self, st):
        """Если оверлей изменил профиль, пока открыт лаунчер, не затираем это старыми значениями: берём из файла всё,
        что в лаунчере вы не трогали."""
        try:
            disk = read_json(profile_path(self.game))
        except Exception:
            return st
        same = lambda a, b: abs(a - b) < 1e-6 if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) else a == b
        for k in self.sync_keys():
            if k not in st or k not in disk or k not in self._base:
                continue
            if same(st[k], self._base[k]) and not same(disk[k], self._base[k]):
                st[k] = disk[k]
                self._base[k] = disk[k]
                var = self.v.get(k)
                try:
                    if var is None:
                        continue
                    if k in MODES:
                        var.set(self.mode_label(k, disk[k]))
                    else:
                        var.set(disk[k])
                except (tk.TclError, ValueError):
                    pass
        if self.game == "lmu":
            st["lights"] = False
        return st

    def collect(self):
        st = {}
        lim = lambda x, lo, hi: max(lo, min(hi, x))
        for k, dv in DEFAULTS.items():
            if k == "family":
                fam = self.v[k].get()
                st[k] = "" if fam in ("", "(авто)") else fam
            elif k == "map_rot":
                val = self.v[k].get()
                st[k] = self.ROT.index(val) if val in self.ROT else 0
            elif k in MODES:
                st[k] = self.mode_val(k)
            elif k in ("radar_range", "map_radius"):
                st[k] = self.num(k, dv, int)
            elif isinstance(dv, bool):
                st[k] = bool(self.v[k].get())
            elif isinstance(dv, int):
                st[k] = self.num(k, dv, int)
            else:
                st[k] = round(self.num(k, dv), 3)
        st["font"] = lim(st["font"], 8, 28)
        st["rows"] = lim(st["rows"], 4, 60)
        for k in ("rel_ahead", "rel_behind"):
            st[k] = lim(st[k], 0, 8)
        st["ped_seconds"] = lim(st["ped_seconds"], 4, 20)
        st["shift_start"] = lim(st["shift_start"], 50, 95)
        st["shift_flash"] = lim(st["shift_flash"], st["shift_start"] + 2, 100)
        st["map_dot"] = lim(st["map_dot"], 4, 20)
        st["map_pdot"] = lim(st["map_pdot"], 6, 30)
        st["fuel_avg"] = lim(st["fuel_avg"], 1, 10)
        st["ticker_w"] = lim(st["ticker_w"], 400, 3000)
        st["ticker_speed"] = lim(st["ticker_speed"], 20, 300)
        st["map_radius"] = lim(st["map_radius"], 100, 3000)
        st["delta_range"] = round(lim(st["delta_range"], 0.3, 5.0), 2)
        st["speedo_max"] = lim(st["speedo_max"], 120, 450)
        st["lights_hold"] = lim(st["lights_hold"], 1, 10)
        for k in SCALE_DEFAULT:
            st[k] = round(lim(st[k], 0.5, 3.0), 2)
        for k in OP_DEFAULT:
            st["op_" + k] = round(lim(st["op_" + k], 0.2, 1.0), 2)
        st["fuel_reserve"] = self.num("fuel_reserve", 0.0)
        st["ve_reserve"] = self.num("ve_reserve", 0.0)
        st["fuel_pit_laps"] = self.num("fuel_pit_laps", 1.0)
        st["hide_cols"] = [k for k, v in self.cols.items() if not v.get()]
        st["rel_hide"] = [k for k, v in self.relc.items() if not v.get()]
        st["wx_hide"] = [k for k, v in self.wxc.items() if not v.get()]
        st["ped_hide"] = [k for k, v in self.pedc.items() if not v.get()]
        st["theme"] = {k: (v.get() if valid_hex(v.get()) else THEME_DEFAULT[k]) for k, v in self.theme.items()}
        if self.game == "lmu":
            st["lights"] = False
        return st

    def save(self, quiet=False):
        try:
            st = self.merge_external(self.collect())
            save_settings(self.game, st)
            self.ed_write()
            self._base = {k: st[k] for k in self.sync_keys() if k in st}
            self.set_dirty(False)
        except OSError as e:
            mb_error("Не удалось сохранить", str(e))
            return False
        if not quiet:
            self.say(f"Сохранено: {profile_path(self.game)}" + (" — оверлей применит на лету" if self.overlay_here() else ""))
            flash_saved(self.btn_save, self.show_save_btn)
        return True

    def save_apply(self):
        """Сохраняем профиль; запущенный оверлей подхватывает его на лету (команда reload), перезапуск не нужен."""
        if not self.save(quiet=True):
            return
        flash_saved(self.btn_save, self.show_save_btn)
        if self.overlay_here():
            send_cmd(self.game, "reload")
            self.say("Сохранено и применено — оверлей обновился на лету.")
        else:
            self.say("Сохранено. Изменения применятся при следующем запуске оверлея.")
        self.app.refresh_status()

    def restart_overlay(self):
        """Полный перезапуск (на случай, если что-то зависло): настройки на лету его не требуют."""
        if not self.save(quiet=True):
            return
        r = self.app.runner
        if r.running() and r.game == self.game:
            r.start(self.game, r.mode, r.auto)
            self.say("Оверлей перезапущен.")
        else:
            self.launch("")
        self.app.refresh_status()

    def setup_rf2_plugin(self):
        if getattr(self.app, "rf2_plugin_busy", False):
            return
        root = find_rf2_dir()
        if not root:
            root = filedialog.askdirectory(title="Папка rFactor 2 (где лежит Bin64)") or ""
            if not root:
                return
        if not os.path.isfile(os.path.join(root, "Bin64", "rFactor2.exe")):
            mb_error("rFactor 2", "В выбранной папке нет Bin64\\rFactor2.exe.")
            return
        dll, on = rf2_plugin_state(root)
        if dll and on:
            mb_info("rFactor 2", f"Плагин уже установлен и включён.\n\n{root}")
            return
        src = ""
        if not dll:
            src = rf2_find_local_plugin(root)
            if src:
                what = "Плагин из папки программы" if os.path.dirname(src).endswith("plugins") else "Нашёл скачанный плагин"
                if not mb_yesno("rFactor 2", f"Папка игры:\n{root}\n\n{what}:\n{src}\n\nУстановить и включить? Старый CustomPluginVariables.JSON сохранится как .bak."):
                    return
            else:
                if mb_yesno("rFactor 2", f"Папка игры:\n{root}\n\nСкачать, установить и включить плагин телеметрии?"):
                    self.download_rf2_plugin(root)
                    return
                src = filedialog.askopenfilename(title="Файл плагина (rf2_sm_tools zip или rFactor2SharedMemoryMapPlugin64.dll)",
                                                 filetypes=[("Плагин", "*.zip *.dll"), ("Все файлы", "*.*")])
                if not src:
                    return
        elif not mb_yesno("rFactor 2", f"Папка игры:\n{root}\n\nПлагин на месте, но выключен — включу. Старый CustomPluginVariables.JSON сохранится как .bak. Продолжить?"):
            return
        try:
            res = rf2_setup(root, src)
        except Exception as e:
            mb_error("rFactor 2", f"Не получилось: {e}")
            return
        self.rf2_plugin_finished(res)

    def rf2_plugin_finished(self, result):
        self.app.home_page._found = None
        self.app.home_page.fill_cards()
        mb_info("rFactor 2", result + "\n\nЗапустите rFactor 2 — оверлей увидит данные.")

    def download_rf2_plugin(self, root):
        app = self.app
        app.rf2_plugin_busy = True
        result = queue.Queue()

        def work():
            try:
                result.put((rf2_download_and_setup(root), ""))
            except Exception as e:
                result.put(("", str(e)))

        def poll():
            try:
                info, error = result.get_nowait()
            except queue.Empty:
                app.root.after(100, poll)
                return
            app.rf2_plugin_busy = False
            if error:
                app.home_page._found = None
                app.home_page.fill_cards()
                if mb_yesno("rFactor 2", f"Установка не завершена.\n\n{error}\n\nОткрыть архив автора?"):
                    webbrowser.open(RF2_PLUGIN_PAGE)
            else:
                self.rf2_plugin_finished(info)

        threading.Thread(target=work, daemon=True).start()
        app.home_page.fill_cards()
        app.root.after(100, poll)

    def overlay_here(self):
        """Оверлей запущен именно для этой игры (для другой игры кнопка остаётся «Запустить»)."""
        r = self.app.runner
        return bool(r.running() and r.game == self.game)

    def sync_run_btn(self):
        """Нижняя кнопка: «Запустить оверлей (игра)» или, пока он работает, «Остановить оверлей»."""
        try:
            on = self.overlay_here()
            txt = tr("Остановить оверлей") if on else tr(f"Запустить оверлей ({GAMES[self.game]})")
            if str(self.btn_run.cget("text")) != txt:
                self.btn_run.config(text=txt)
        except (tk.TclError, AttributeError):
            pass

    def run_or_stop(self):
        if self.overlay_here():
            self.app.stop_overlay()
        else:
            self.launch("")
        self.sync_run_btn()

    def launch(self, mode):
        if not self.save(quiet=True):
            return
        if not os.path.isfile(OVERLAY):
            mb_error("Нет файла", f"Рядом с лаунчером не найден {os.path.basename(OVERLAY)}")
            return
        self.app.runner.start(self.game, mode, auto=False)
        self.say({"": "Оверлей запущен.", "unlock": "Режим перемещения: двигайте окна мышью, затем Ctrl+Shift+L — закрепить.",
                  "demo": "Демо без игры (закрыть: Ctrl+Shift+Q или «Остановить оверлей»)."}[mode])
        self.app.refresh_status()
        self.sync_run_btn()

    def selftest(self):
        """Прогоняет демо со всеми панелями в фоне и показывает, нашлись ли ошибки."""
        if not os.path.isfile(OVERLAY):
            mb_error("Нет файла", f"Рядом с лаунчером не найден {os.path.basename(OVERLAY)}")
            return
        if not self.save(quiet=True):
            return
        self.say("Проверяю оверлей: на несколько секунд на экране появятся все панели…")
        exe = sys.executable or "python"
        if exe.lower().endswith("pythonw.exe"):
            exe = exe[:-11] + "python.exe"
        cmd = [exe, OVERLAY, "--game", self.game, "--selftest"]

        def work():
            try:
                r = subprocess.run(cmd, cwd=HERE, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                                   creationflags=NO_WINDOW)
                out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
            except Exception as e:
                out = f"SELFTEST FAIL: не удалось запустить проверку: {e!r}"
            lines = out.strip().splitlines()
            start = next((i for i, ln in enumerate(lines) if ln.startswith("SELFTEST")), None)
            report = "\n".join(lines[start:] if start is not None else lines[-12:]) or "нет ответа"
            box.append((report.startswith("SELFTEST OK"), report))

        box = []

        def poll():                                         # результат забираем из главного потока
            if box:
                done(*box[0])
            else:
                self.app.root.after(300, poll)

        def done(ok, report):
            if ok:
                self.say("Проверка пройдена.")
                mb_info("Проверка оверлея", report.replace("SELFTEST OK: ", "Всё в порядке: "))
            else:
                self.say("Проверка нашла ошибки — см. сообщение.")
                mb_error("Проверка оверлея", report[:1800])
        threading.Thread(target=work, daemon=True).start()
        self.app.root.after(300, poll)

    def move_active(self):
        """Включён ли сейчас режим перемещения у работающего оверлея этой игры."""
        r = self.app.runner
        if not (r.running() and r.game == self.game and r.mode != "demo"):
            return False
        locked = read_locked(self.game)
        return (locked is False) if locked is not None else (r.mode == "unlock")

    def toggle_move(self):
        """Первое нажатие включает режим перемещения, второе — закрепляет окна и выходит из него."""
        r = self.app.runner
        if r.running() and r.game == self.game and r.mode != "demo":
            on = self.move_active()
            if send_cmd(self.game, "lock" if on else "unlock"):
                self.say("Окна закреплены, режим перемещения выключен." if on else
                         "Режим перемещения: двигайте окна мышью, затем нажмите эту кнопку ещё раз.")
                self.set_move_btn(not on)
            else:
                mb_error("Не удалось", "Не получилось передать команду оверлею.")
        else:
            self.launch("unlock")
            self.set_move_btn(True)

    def set_move_btn(self, on):
        try:
            self.btn_move.config(style="Active.TButton" if on else "Ghost.TButton",
                                 text=tr("✔ Окна двигаются — закрепить") if on else tr("Двигать окна"))
        except tk.TclError:
            pass

    def nav_filter(self, text):
        """Поиск по списку панелей: название, группа и ключевые слова страницы."""
        q = text.strip().lower()
        for _, _, w in self._navitems:
            w.pack_forget()
        shown = 0
        pending = None
        for key, gname, w in self._navitems:
            if key is None:
                pending = w
                continue
            title = next((t for k, t, _ in self.pages() if k == key), key)
            hay = " ".join((tr(title), title, tr(gname or ""), PAGE_WORDS.get(key, ""))).lower()
            if q and q not in hay:
                continue
            if pending is not None:
                pending.pack(fill="x", pady=(10, 2))
                pending = None
            w.pack(fill="x", padx=8)
            shown += 1
        if not shown and q:
            if not hasattr(self, "_nav_none"):
                self._nav_none = tk.Label(self._nav_inner, text=tr("Ничего не найдено"), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), anchor="w", padx=14, pady=8)
            self._nav_none.pack(fill="x")
        elif hasattr(self, "_nav_none"):
            self._nav_none.pack_forget()

    def apply_preset(self, name):
        on = dict(PRESETS)[name]
        for k, _ in ELEMENTS:
            if k in self.v:
                self.v[k].set(k in on and not (self.game == "lmu" and k == "lights"))
        self.say(tr("Набор «") + tr(name) + tr("» применён — не забудь сохранить."))

    # ---------- живой предпросмотр ----------
    def at(self):
        return time.time() - getattr(self, "_t0", time.time())

    def wave(self, period, lo=0.0, hi=1.0, phase=0.0):
        return lo + (hi - lo) * (0.5 + 0.5 * math.sin((self.at() / period + phase) * 2 * math.pi))

    def rev(self):
        """Обороты «разгон — переключение»: пила 0.35…0.98, в цикле 5 передач."""
        lv = getattr(self, "live", None) or {}
        if isinstance(lv.get("spd"), (int, float)) and isinstance(lv.get("rpm"), (int, float)):
            return max(0.0, min(1.0, lv["rpm"])), lv.get("gear") or "N", int(lv["spd"])      # 3.1: живые данные из оверлея
        k = (self.at() / 2.4) % 1.0
        return 0.35 + 0.63 * k, 1 + int((self.at() / 2.4) % 5), 60 + int(((self.at() / 12.0) % 1.0) * 250)

    def anim_start(self):
        self._t0 = time.time()
        self._anim_tick()

    def _anim_tick(self):
        """Живой предпросмотр: перерисовка раз в ~120 мс. На «Общие и цвета» картинка стоит (все панели сразу — тяжело и отвлекает)."""
        try:
            if not self.winfo_exists():
                return
            if self.winfo_ismapped() and self.page not in ("apps", "general") and getattr(self, "anim_on", True) and not self._pending:
                self.draw_preview()
            try:
                focused = self.focus_displayof() is not None
            except (tk.TclError, KeyError):
                focused = True
            self.after(120 if focused else 1000, self._anim_tick)      # окно в фоне (идёт гонка) — почти не грузим процессор
        except tk.TclError:
            pass

    def on_theme_mode(self):
        m = self.mode_val("theme_mode")
        if m == self._tm:
            return
        self._tm = m
        for k, v in (THEME_LIGHT if m == "light" else THEME_DEFAULT).items():
            self.theme[k].set(v)

    def apply_style(self, mode, win, pal):
        self.v["theme_mode"].set(tr(dict(MODES["theme_mode"])[mode]))
        self._tm = mode
        self.v["win_style"].set(tr(dict(MODES["win_style"])[win]))
        for k, v in pal.items():
            self.theme[k].set(v)
        try:
            self.refresh_swatches()
        except Exception:
            pass

    def reset_colors(self):
        for k, v in (THEME_LIGHT if self.mode_val("theme_mode") == "light" else THEME_DEFAULT).items():
            self.theme[k].set(v)

    def reset_pos(self):
        if mb_yesno("Положение окон", "Вернуть все окна оверлея на стандартные места?"):
            reset_positions(self.game)
            self.say("Положение сброшено — применится при следующем запуске.")

    def erase_maps(self):
        if not mb_yesno("Карты трасс", "Стереть все сохранённые карты трасс?\nОни нарисуются заново за пару кругов."):
            return
        n = 0
        try:
            for name in os.listdir(MAP_DIR):
                if name.lower().endswith(".json"):
                    os.remove(os.path.join(MAP_DIR, name))
                    n += 1
        except OSError:
            pass
        self.say(f"Стёрто карт: {n}.")

    def show_log(self):
        path = os.path.join(LOGS, f"overlay-{self.game}.log")
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()[-4000:] or "(журнал пуст)"
        except OSError:
            text = "Журнала пока нет — оверлей ещё не запускался."
        mb_info("Журнал оверлея", text)

    def say(self, text):
        self.msg.config(text=tr(text))

    def pick(self, key):
        rgb, hexv = colorchooser.askcolor(color=self.theme[key].get(), parent=self, title="Выбор цвета")
        if hexv:
            self.theme[key].set(hexv)

    # ---------- обновление ----------
    def set_dirty(self, on):
        if getattr(self, "_dirty", False) == on:
            return
        self._dirty = on
        self.show_save_btn()

    def show_save_btn(self):
        """Обычный вид кнопки «Сохранить»: с точкой и цветной рамкой, пока есть несохранённые изменения."""
        try:
            b = self.btn_save
            if getattr(b, "_flash", None) is not None:
                if not getattr(self, "_dirty", False):
                    return                                 # ещё показывается «Сохранено ✓»
                b.after_cancel(b._flash)
                b._flash = None
            on = getattr(self, "_dirty", False)
            b.config(text=tr("Сохранить"), style="Dirty.TButton" if on else "TButton")
            self.dirty_dot.config(fg=UI_ACCENT if on else UI_BG)
            self.dirty_lbl.config(text=tr("Не сохранено") if on else tr("Всё сохранено"),
                                  fg=UI_FG if on else UI_DIM)
        except (tk.TclError, AttributeError):
            pass

    def changed(self):
        if getattr(self, "_armed", False):
            self.set_dirty(True)
        if not self._pending:
            self._pending = True
            self.after(50, self.refresh)

    def refresh(self):
        self._pending = False
        for key, sw in self.swatches:
            try:
                sw.config(bg=self.theme[key].get())
            except tk.TclError:
                pass
        for var, lb, fmt in self.value_lbls:
            try:
                lb.config(text=fmt(float(var.get())))
            except (tk.TclError, ValueError):
                pass
        if self.page == "apps":
            self.update_app_status()
        for key, _, elem in self.pages():
            if elem is None:
                continue
            row, lbl, dot, strip = self.rows_ui[key]
            on = bool(self.v[elem].get())
            dot.config(text="●" if on else "○", fg=UI_GREEN if on else UI_DIM)
            lbl.config(fg=UI_FG if on else UI_DIM)
        self.draw_preview()

    def on_click(self, e):
        if self.page != "general":
            return
        if getattr(self, "editor_on", True):
            return self.ed_press(e)
        for key, x0, y0, x1, y1 in self.hits:
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self.v[key].set(not self.v[key].get())
                return

    def fit_settings_width(self, event):
        if event.width > 1:
            width = min(self.RW, max(320, event.width * 51 // 100))
            if width != self._settings_holder.winfo_reqwidth():
                self._settings_holder.configure(width=width)

    def fit_later(self):
        """Дебаунс: при растягивании окна и смене страницы Configure идёт пачкой — перерисовываем один раз."""
        old = getattr(self, "_fit_job", None)
        if old is not None:
            try:
                self.after_cancel(old)
            except (tk.TclError, ValueError):
                pass
        self._fit_job = self.after(80, self.fit_preview)

    def fit_preview(self):
        """Размер холста учитывает фактическую ширину и высоту колонки."""
        self._fit_job = None
        try:
            cw, chh = self._center.winfo_width(), self._center.winfo_height()
            if cw < 100 or chh < 100:
                return
            nw = max(1, min(1180, cw - 2 * (self._pbox.off + 11) - 4))
            self.note.config(wraplength=nw)
            _, _, _, row_h = self._center.grid_bbox(0, 2)
            avail_h = max(1, row_h - 2 * (self._pbox.off + 11) - 4)
            gh = min(980, avail_h)
            ph = min(760, avail_h)
            if (nw, gh, ph) == (self.PW, self.GH, self.PH):
                return
            self.PW, self.GH, self.PH = nw, gh, ph
            self.canvas.config(width=nw, height=min(190, ph) if self.page == "apps" else self.gen_h() if self.page == "general" else ph)
            self._pbox.configure(width=nw + 22 + 2 * self._pbox.off)
            self.draw_preview()
        except tk.TclError:
            pass

    def on_hover(self, e):
        """Подсветка панели под курсором в общем предпросмотре: видно, что по ней можно кликнуть."""
        c = self.canvas
        self._hov_xy = (e.x, e.y)
        c.delete("hov")
        if self.page != "general":
            c.config(cursor="")
            return
        if getattr(self, "editor_on", True):
            key = self.ed_hit(e.x, e.y)
            grip = c.find_withtag("edgrip")
            on_grip = bool(grip) and (lambda q: q[0] - 3 <= e.x <= q[2] + 3 and q[1] - 3 <= e.y <= q[3] + 3)(c.coords(grip[0]))
            c.config(cursor="size_nw_se" if on_grip else ("fleur" if key else ""))
            return
        for key, x0, y0, x1, y1 in self.hits:
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                c.create_rectangle(x0 - 2, y0 - 2, x1 + 2, y1 + 2, outline=UI_ACCENT, width=2, dash=(5, 3), tags="hov")
                c.config(cursor="hand2")
                return
        c.config(cursor="")

    def is_simple(self):
        return False                                    # «простой вид» убран: показываем все разделы

    def is_adv(self, title):
        return any(str(title).startswith(a) for a in ADV_CARDS)

    def visible_cards(self):
        cards = getattr(self, "_cards", [])
        q = "" if getattr(self, "_sq_ph", True) else self.sq.get().strip()
        if q or not self.is_simple() or len(cards) < 2:
            return cards
        return [c for c in cards if not self.is_adv(c["title"])]

    def open_all(self, on):
        for c in self.visible_cards():
            if len(self._cards) > 1:
                self._open[c["key"]] = on
                self.apply_card(c)
        self.sync_open_btn()

    def toggle_all(self):
        cards = self.visible_cards()
        self.open_all(not (cards and all(self._open.get(c["key"], False) for c in cards)))

    def sync_open_btn(self):
        """Одна кнопка: «Развернуть всё», пока есть свёрнутые разделы, и «Свернуть всё», когда раскрыты все."""
        btn = getattr(self, "open_btn", None)
        cards = self.visible_cards()
        if btn is None:
            return
        try:
            if len(cards) < 2:
                btn.pack_forget()
                return
            all_open = all(self._open.get(c["key"], False) for c in cards)
            btn.config(text=tr("▸▸ Свернуть всё") if all_open else tr("▾▾ Развернуть всё"))
            if not btn.winfo_ismapped():
                btn.pack(side="left", padx=(6, 0), ipady=2)
        except tk.TclError:
            pass

    def on_leave(self, e=None):
        self._hov_xy = None
        self.canvas.delete("hov")

    def reapply_hover(self):
        """Предпросмотр перерисовывается по таймеру и стирает рамку: ставим её обратно сразу, без мигания."""
        xy = getattr(self, "_hov_xy", None)
        if xy:
            class _E:
                pass
            e = _E()
            e.x, e.y = xy
            self.on_hover(e)

    # ---------- поиск по настройкам страницы ----------
    @staticmethod
    def _texts(w):
        out = []
        try:
            t = w.cget("text")
            if t:
                out.append(str(t))
        except (tk.TclError, AttributeError):
            pass
        try:
            for ch in w.winfo_children():
                out += ProfilePanel._texts(ch)
        except tk.TclError:
            pass
        return out

    def settings_filter(self):
        q = "" if getattr(self, "_sq_ph", False) else self.sq.get().strip().lower()
        for w in getattr(self, "_sf_hidden", []):
            try:
                w.grid()
            except tk.TclError:
                pass
        self._sf_hidden = []
        cards = getattr(self, "_cards", [])
        if len(cards) > 1:
            for c in cards:
                c["wrap"].pack_forget()
        shown = 0
        simple = self.is_simple() and not q and len(cards) > 1
        for c in cards:
            on = True
            if simple and self.is_adv(c["title"]):
                continue
            if q:
                title_hit = q in tr(c["title"]).lower()
                rows = {}
                for w in c["body"].winfo_children():
                    try:
                        gi = w.grid_info()
                    except tk.TclError:
                        continue
                    if gi:
                        rows.setdefault(int(gi.get("row", 0)), []).append(w)
                hit_rows = 0
                for r, ws in rows.items():
                    txt = " ".join(t for w in ws for t in self._texts(w)).lower()
                    if title_hit or q in txt:
                        hit_rows += 1
                    else:
                        for w in ws:
                            w.grid_remove()
                            self._sf_hidden.append(w)
                on = title_hit or hit_rows > 0
            if on:
                shown += 1
                if len(cards) > 1:
                    c["wrap"].pack(fill="x", pady=(0, 10))
                if q:
                    c["body"].pack(fill="x", padx=2, pady=(0, 2))
                    c["sign"].config(text="▾", fg=UI_ACCENT)
                elif len(cards) > 1:
                    self.apply_card(c)
        if q and not shown and cards:
            self.msg.config(text=tr("Ничего не найдено на этой странице."))
        elif getattr(self, "msg", None) is not None and self.msg.cget("text") == tr("Ничего не найдено на этой странице."):
            self.msg.config(text="")
        self.sync_open_btn()
        self.scroll.yview_moveto(0)

    # ---------- предпросмотр ----------
    OV_H = 640                                          # высота общего предпросмотра в натуральную величину

    def gen_h(self):
        wh = getattr(self.app, "win_h", 1000)
        full = min(self.GH, max(330, wh - 250))
        if getattr(self, "editor_on", True):
            try:
                v = self.ed_view()
                return int(min(full, max(260, (self.PW - 24) * v[3] / float(v[2]) + 52)))     # 3.1: по форме экрана, без пустоты
            except Exception:                            # noqa: BLE001
                return full
        return full

    base_k = 1.0

    def make_fonts(self, k):
        k = k * self.base_k
        fam = self.v["family"].get()
        if fam in ("", "(авто)"):
            try:
                av = set(tkfont.families(self))
            except tk.TclError:
                av = set()
            fam = next((n for n in ("Bahnschrift", "Segoe UI Semibold", "Segoe UI") if n in av), "Segoe UI")      # как в самом оверлее
        fs = int(self.num("font", 13))
        mk = lambda size, bold: tkfont.Font(family=fam, size=max(6, int(round(size * k))), weight="bold" if bold else "normal")
        self.f_s = mk(max(6, fs // 2), True)
        self.f_t = mk(max(7, fs // 2), True)
        self.f_b = mk(max(9, fs * 0.9), True)
        self.f_big = mk(max(14, fs * 1.9), True)

    def compute_theme(self, key="standings"):
        op = max(0.2, min(1.0, self.num("op_" + key, 0.94))) if key in OP_DEFAULT else 0.94
        background = self.mode_val("opacity_mode") == "background"
        whole = not background and key not in ("radar", "lights", "limiter", "alerts", "bestlap")
        if background and key not in ("radar", "lights", "limiter", "alerts", "bestlap"):
            op = min(1.0, op / 0.94)
        th = {}
        for k, v in self.theme.items():
            c = v.get()
            c = c if valid_hex(c) else THEME_DEFAULT[k]
            th[k] = mix(SCENE_BASE[self.pv_light()], c, op) if whole or k in ("panel", "background", "border") else c
        self.th = th

    def ph_col(self, i):
        """Цвет пунктира (0) и подписи (1) у выключенной панели: на дневном фоне темнее, чтобы было видно."""
        return (("#2b3440", "#232b36") if self.pv_light() else ("#4a5260", "#7b8594"))[i]

    def pv_light(self):
        return self.app.cfg.get("pv_bg", "dark") == "light"

    def on_pv_bg(self):
        """Фон предпросмотра переключили (здесь или на странице другой игры)."""
        try:
            self.btn_bg.config(text=tr("Фон: день") if self.pv_light() else tr("Фон: ночь"))
            self.draw_preview()
        except (tk.TclError, AttributeError):
            pass

    def draw_preview(self):
        self._draw_preview_raw()
        self.reapply_hover()

    def _draw_preview_raw(self):
        c = self.canvas
        c.delete("all")
        self.hits = []
        ph = int(float(c.cget("height")))
        if not (self.page == "general" and getattr(self, "editor_on", True)):
            draw_scene(c, self.PW, ph, "track", self.pv_light())     # «экран игры» на заднем плане
        scene = set(c.find_withtag("scene"))
        if self.page == "general" and getattr(self, "editor_on", True):
            self.base_k = 1.0
            self.draw_editor()
        elif self.page == "general":
            kk = max(0.3, min(self.PW / 680.0, ph / self.OV_H, 1.7))
            self.base_k = kk
            self._pk = kk
            self.make_fonts(1.0)
            self.draw_overview()
            if abs(kk - 1.0) > 1e-3:
                for item in c.find_all():
                    if item in scene:
                        continue
                    c.scale(item, 0, 0, kk, kk)
                    c.move(item, (self.PW - 680 * kk) / 2, 0)
                ox = (self.PW - 680 * kk) / 2
                self.hits = [(k_, x0 * kk + ox, y0 * kk, x1 * kk + ox, y1 * kk) for k_, x0, y0, x1, y1 in self.hits]
            self.base_k = 1.0
        else:
            self.compute_theme(self.page)
            self.draw_single(self.page)

    # ---------- 3.1: редактор раскладки на странице «Раскладка и вид» ----------
    ELEM_POS = {"standings": ("x", "y"), "relative": ("rel_x", "rel_y"), "pedals": ("ped_x", "ped_y"), "trackmap": ("map_x", "map_y"),
                "radar": ("radar_x", "radar_y"), "weather": ("wx_x", "wx_y"), "lights": ("lights_x", "lights_y"),
                "limiter": ("lim_x", "lim_y"), "fuel": ("fuel_x", "fuel_y"), "delta": ("delta_x", "delta_y"),
                "alerts": ("alerts_x", "alerts_y"), "tyres": ("tyres_x", "tyres_y"), "pitplan": ("pitplan_x", "pitplan_y"),
                "gaps": ("gaps_x", "gaps_y"), "engine": ("engine_x", "engine_y"), "sesstime": ("sesstime_x", "sesstime_y"),
                "clock": ("clock_x", "clock_y"), "speedo": ("speedo_x", "speedo_y"), "laplog": ("laplog_x", "laplog_y"),
                "micro": ("micro_x", "micro_y"), "bestlap": ("bestlap_x", "bestlap_y")}
    SCALE_KEY = {"trackmap": "map_scale", "radar": "radar_scale", "fuel": "fuel_scale"}

    def tyres_size(self):
        sizes = {"compact": (150, 190), "wear": (260, 92), "zones": TYRE_ZONES_SIZE}
        return sizes.get(self.mode_val("tyres_view"), (200, 160))

    def ed_elems(self):
        """Окна, которые можно двигать: (элемент, подпись, функция рисования, натуральный размер ш×в)."""
        n = max(4, min(14, int(self.num("rows", 12))))
        ra, rb = int(self.num("rel_ahead", 3)), int(self.num("rel_behind", 3))
        nat = {"standings": (330, 52 + n * 20), "relative": (220, 30 + (ra + 1 + rb) * 16), "pedals": (260, 66),
               "trackmap": (190, 190), "radar": (150, 150), "weather": (180, 150), "lights": (220, 54), "limiter": (170, 40),
               "fuel": (140, 200), "delta": (230, 100), "micro": (230, 26), "bestlap": (310, 76), "alerts": (240, 120),
               "tyres": self.tyres_size(), "pitplan": (260, 168),
               "gaps": (270, 130), "engine": {"compact": (360, 34), "gauges": (170, 200)}.get(self.mode_val("engine_view"), (230, 200)),
               "sesstime": (190, 52), "clock": (170, 52), "speedo": self.speedo_size(), "laplog": self.laplog_size(True)}
        fns = {"standings": self.d_standings, "relative": self.d_relative, "pedals": self.d_pedals, "trackmap": self.d_map,
               "radar": self.d_radar, "weather": self.d_weather, "lights": self.d_lights, "limiter": self.d_limiter,
               "fuel": self.d_fuel, "delta": self.d_delta, "micro": self.d_micro, "bestlap": self.d_bestlap, "alerts": self.d_alerts, "tyres": self.d_tyres,
               "pitplan": self.d_pitplan, "gaps": self.d_gaps, "engine": self.d_engine, "sesstime": self.d_sesstime,
               "clock": self.d_clock, "speedo": self.d_speedo, "laplog": self.d_laplog_compact}
        names = {e: t for _, t, e in self.pages() if e}
        out = []
        for e in self.ELEM_POS:
            if e not in names or e not in self.v or (self.game == "lmu" and e == "lights"):
                continue
            out.append((e, names[e], fns[e], nat[e]))
        return out

    def ed_state(self):
        st = read_json(os.path.splitext(profile_path(self.game))[0] + ".state")
        # свежий state значит, что оверлей этой игры жив и пишет данные — даже если его запустил прошлый экземпляр лаунчера
        # (после перезапуска или обновления лаунчера runner его уже не «помнит», и раньше редактор показывал «Демо — игра не запущена»)
        fresh = isinstance(st.get("ts"), (int, float)) and time.time() - st["ts"] < 5
        return st if fresh else {}

    def ed_mons(self, sig):
        """Мониторы набора (x0, y0, x1, y1): из оверлея, из сохранённой раскладки или из плана трипл-скрина."""
        st = self.ed_state()
        if st.get("sig") == sig and isinstance(st.get("mons"), list) and st["mons"]:
            return [tuple(m) for m in st["mons"]]
        ent = (read_json(profile_path(self.game)).get("screen_layouts") or {}).get(sig) or {}
        m = ent.get("m") if isinstance(ent, dict) else None
        return [tuple(r) for r in m] if isinstance(m, list) and m else []

    def ed_screen_label(self, sig, b):
        mons = self.ed_mons(sig)
        if len(mons) >= 3:
            w0 = mons[0][2] - mons[0][0]
            return f"{tr('Трипл')} · 3×{w0}×{b[3]}" + (f" ({tr('план')})" if sig.startswith("plan:") else "")
        pr = self.ed_primary(sig, b)
        if pr:
            return f"{self.aspect_name(pr[2], pr[3])} · {pr[2]}×{pr[3]}"
        return f"{self.aspect_name(b[2], b[3])} · {b[2]}×{b[3]}" + (f" ({tr('план')})" if sig.startswith("plan:") else "")

    TRIPLE_PRESETS = [(1920, 1080), (2560, 1440), (3440, 1440)]

    def ed_add_plan(self, n, w, h):
        """План раскладки заранее: n мониторов (1 или 3) по w×h. Окна текущего экрана переносятся на (центральный) монитор.
        Оверлей возьмёт план, когда впервые запустится на рабочем столе такого размера."""
        sig = f"plan:{n}x{w}x{h}"
        data = read_json(profile_path(self.game))
        sl = data.setdefault("screen_layouts", {})
        if not isinstance(sl, dict):
            sl = data["screen_layouts"] = {}
        if sig not in sl:
            src = self.ed_rects()
            cs, b = self.ed_screen()
            base = self.ed_primary(cs, b) or b
            kx, ky = w / float(base[2]), h / float(base[3])
            off = w if n == 3 else 0
            vals = {}
            for e, r in src.items():
                xk, yk = self.ELEM_POS[e]
                vals[xk] = int(off + (r[0] - base[0]) * kx)
                vals[yk] = int((r[1] - base[1]) * ky)
            sl[sig] = {"b": [0, 0, n * w, h], "v": vals, "m": [[i * w, 0, (i + 1) * w, h] for i in range(n)]}
            write_json(profile_path(self.game), data)
        self.ed_pick_screen(sig)

    def ed_add_triple(self, w, h):
        self.ed_add_plan(3, w, h)

    SINGLE_PRESETS = [(1920, 1080), (2560, 1440), (3440, 1440)]

    def ed_single_menu(self, widget):
        m = tk.Menu(widget, tearoff=0, bg=UI_PANEL, fg=UI_FG, activebackground=UI_ACCENT, activeforeground=UI_ACCENT_FG, bd=0,
                    font=("Segoe UI", 10))
        for w, h in self.SINGLE_PRESETS:
            m.add_command(label=f"{self.aspect_name(w, h)} · {w}×{h}", command=lambda w=w, h=h: self.ed_add_plan(1, w, h))
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            m.grab_release()

    def ed_triple_menu(self, widget):
        m = tk.Menu(widget, tearoff=0, bg=UI_PANEL, fg=UI_FG, activebackground=UI_ACCENT, activeforeground=UI_ACCENT_FG, bd=0,
                    font=("Segoe UI", 10))
        for w, h in self.TRIPLE_PRESETS:
            m.add_command(label=f"{tr('Трипл')} 3 × {w}×{h}  ({3 * w}×{h})", command=lambda w=w, h=h: self.ed_add_plan(3, w, h))
        try:
            m.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            m.grab_release()

    def ed_screens(self):
        """Наборы мониторов, на которых уже запускался оверлей: [(подпись набора, (x0, y0, ш, в))]; текущий — первым."""
        data = read_json(profile_path(self.game))
        sl = data.get("screen_layouts") if isinstance(data.get("screen_layouts"), dict) else {}
        out = []
        st = self.ed_state()
        if st.get("sig") and isinstance(st.get("b"), list) and len(st["b"]) == 4:
            out.append((st["sig"], tuple(st["b"])))
        last = data.get("screen_last")
        for sig in sorted(sl, key=lambda s: s != last):
            b = sl[sig].get("b") if isinstance(sl[sig], dict) else None
            if isinstance(b, list) and len(b) == 4 and b[2] > 0 and b[3] > 0 and sig not in [s for s, _ in out]:
                out.append((sig, tuple(b)))
        if not any(not s.startswith("plan:") for s, _ in out):     # настоящий экран всегда в списке — с него можно вернуться от плана трипл-скрина
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            out.insert(0, (f"{sw}x{sh}@0,0,{sw}x{sh}", (0, 0, sw, sh)))
        return out

    @staticmethod
    def aspect_name(w, h):
        r = w / float(h or 1)
        for name, v in (("48:9", 48 / 9), ("32:9", 32 / 9), ("21:9", 21 / 9), ("16:10", 16 / 10), ("16:9", 16 / 9), ("4:3", 4 / 3)):
            if abs(r - v) < 0.06:
                return name
        return f"{r:.2f}:1"

    def ed_screen(self):
        scr = self.ed_screens()
        cur = getattr(self, "_ed_sig", None)
        return next((s for s in scr if s[0] == cur), scr[0])

    def ed_rects(self):
        """Прямоугольники окон в пикселях экрана: {элемент: [x, y, ш, в]} с учётом несохранённых правок."""
        sig, b = self.ed_screen()
        data = read_json(profile_path(self.game))
        ent = (data.get("screen_layouts") or {}).get(sig) or {}
        vals = dict(data) if sig == data.get("screen_last") else {}
        vals.update(ent.get("v") or {})
        st = self.ed_state()
        sizes = dict(ent.get("wh") or {})
        if st.get("sig") == sig and isinstance(st.get("wins"), dict):
            sizes.update(st["wins"])
        edits = getattr(self, "_ed_edits", {}).get(sig, {})
        k_ = b[3] / 1080.0
        out, fx, fy = {}, b[0] + b[2] * 0.3, b[1] + b[3] * 0.1
        for e, _, _, (dw, dh) in self.ed_elems():
            xk, yk = self.ELEM_POS[e]
            live = sizes.get(e)
            if isinstance(live, list) and len(live) == 4:
                x, y, w, h = live
            else:
                sc = self.num(self.SCALE_KEY.get(e, "scale_" + e), 1.0) if (self.SCALE_KEY.get(e, "scale_" + e) in self.v) else 1.0
                w, h = dw * sc * k_ * float(vals.get("sx_" + e, 1.0) or 1.0), dh * sc * k_ * float(vals.get("sy_" + e, 1.0) or 1.0)
                x, y = vals.get(xk), vals.get(yk)
                if e == "bestlap" and not (isinstance(x, (int, float)) and isinstance(y, (int, float))):
                    pr = self.ed_primary(sig, b) or b                    # как в самом оверлее: по центру сверху основного монитора
                    x, y = pr[0] + (pr[2] - w) / 2, pr[1] + pr[3] * 0.14
                elif not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                    x, y = fx, fy                           # окно ещё ни разу не ставили: раскладываем лесенкой
                    fy += h + 16
                    if fy > b[1] + b[3] * 0.8:
                        fx, fy = fx + 300 * k_, b[1] + b[3] * 0.1
            if xk in edits:
                x = edits[xk]
            if yk in edits:
                y = edits[yk]
            if ("sx_" + e) in edits and isinstance(live, list):
                w = live[2] * edits["sx_" + e] / float(vals.get("sx_" + e, 1.0) or 1.0)
                h = live[3] * edits["sy_" + e] / float(vals.get("sy_" + e, 1.0) or 1.0)
            elif ("ew_" + e) in edits:
                w, h = edits["ew_" + e], edits["eh_" + e]
            out[e] = [float(x), float(y), float(w), float(h)]
        return out

    def ed_primary(self, sig, b):
        """Основной монитор набора (x, y, ш, в) или None, если рабочий стол — один экран / трипл. Второй монитор в редакторе не нужен."""
        mons = self.ed_mons(sig)
        if len(mons) >= 3 or sig.startswith("plan:"):
            return None
        if len(mons) == 2:
            for m_ in mons:
                if m_[0] <= 0 < m_[2] and m_[1] <= 0 < m_[3]:
                    return (m_[0], m_[1], m_[2] - m_[0], m_[3] - m_[1])
        mm = re.match(r"^(\d+)x(\d+)@(-?\d+),(-?\d+),(\d+)x(\d+)$", str(sig))
        if mm:
            w, h = int(mm.group(1)), int(mm.group(2))
            if (w, h) != (b[2], b[3]) and b[0] <= 0 < b[0] + b[2] and b[1] <= 0 < b[1] + b[3] and w <= b[2] and h <= b[3]:
                return (0, 0, w, h)                          # сигнатура начинается с размера основного монитора, он стоит в (0, 0)
        return None

    def ed_view(self):
        """Что показываем: один экран; на трипл-скрине — центральный монитор с краями боковых; второй монитор отбрасываем."""
        sig, b = self.ed_screen()
        mons = self.ed_mons(sig)
        pr = self.ed_primary(sig, b)
        if pr:
            return tuple(pr)
        if len(mons) >= 3 and getattr(self, "_ed_center", True):
            ms = sorted(mons)
            cx0, cy0, cx1, cy1 = ms[len(ms) // 2]
            pad = (cx1 - cx0) * 0.3
            vx0, vx1 = max(b[0], cx0 - pad), min(b[0] + b[2], cx1 + pad)
            return (vx0, cy0, vx1 - vx0, cy1 - cy0)
        return tuple(b)

    def ed_geom(self):
        """Куда на холсте ложится экран: (ox, oy, k, b). ox/oy — где на холсте точка b0, b1 (видимая часть может быть уже)."""
        _, b = self.ed_screen()
        v = self.ed_view()
        c = self.canvas
        cw, ch = self.PW, int(float(c.cget("height")))
        fw = cw - 24
        fh = fw * v[3] / float(v[2])
        if fh > ch - 40:
            fh = ch - 40
            fw = fh * v[2] / float(v[3])
        k = fw / float(v[2])
        fx, fy = (cw - fw) / 2, (ch - 26 - fh) / 2
        return fx - (v[0] - b[0]) * k, fy - (v[1] - b[1]) * k, k, b

    def draw_editor(self):
        c = self.canvas
        ox, oy, k, b = self.ed_geom()
        v = self.ed_view()
        vx, vy = ox + (v[0] - b[0]) * k, oy + (v[1] - b[1]) * k        # видимая часть на холсте
        fw, fh = v[2] * k, v[3] * k
        draw_scene(c, int(fw), int(fh), "track", self.pv_light(), tag="edscene")
        c.move("edscene", vx, vy)
        sig = self.ed_screen()[0]
        mons = self.ed_mons(sig)
        if len(mons) >= 3:                                   # рамки между мониторами — видно, где центральный экран
            for (mx0, my0, mx1, my1) in mons:
                X0, Y0 = ox + (mx0 - b[0]) * k, oy + (my0 - b[1]) * k
                X1, Y1 = ox + (mx1 - b[0]) * k, oy + (my1 - b[1]) * k
                c.create_rectangle(X0, Y0, X1, Y1, outline="#05060a", width=4)
                c.create_rectangle(X0 + 2, Y0 + 2, X1 - 2, Y1 - 2, outline=mix(UI_BORDER, UI_DIM, 0.25), width=1)
        rects = self.ed_rects()
        self._ed_cache = (ox, oy, k, b, rects)
        self._ed_frame = (vx, vy, fw, fh)
        sel = getattr(self, "_ed_sel", None)
        for e, label, fn, (dw, dh) in self.ed_elems():
            x, y, w, h = rects[e]
            X, Y, W, H = ox + (x - b[0]) * k, oy + (y - b[1]) * k, max(8, w * k), max(6, h * k)
            on = bool(self.v[e].get())
            if not on and e != sel:
                c.create_rectangle(X, Y, X + W, Y + H, outline=self.ph_col(0), dash=(3, 3), tags=("w_" + e,))
                if W > 56 and H > 16:                        # подпись в пунктирной рамке выключенного окна, чтобы было понятно, что это
                    c.create_text(X + W / 2, Y + H / 2, text=tr(label), fill=self.ph_col(1), font=("Segoe UI", 8), width=W - 6, justify="center", tags=("w_" + e,))
                self.hits.append((e, X, Y, X + W, Y + H))
                continue
            self.compute_theme(e)
            sx, sy = W / float(dw), H / float(dh)
            if min(sx, sy) < 0.6 and on:                     # мелко — рисуем окно упрощённо: подложка, метка, название, главное число
                self.ed_box(e, label, X, Y, W, H)
                self.hits.append((e, X, Y, X + W, Y + H))
                continue
            self.make_fonts(min(sx, sy))
            self._pk = min(sx, sy)
            pre = set(c.find_all())
            if on:
                fn(0, 0, dw, dh)
            else:
                c.create_rectangle(0, 0, dw, dh, outline=self.ph_col(0), dash=(4, 4))
                c.create_text(dw / 2, dh / 2, text=tr(label), fill=self.ph_col(1), font=self.f_t)
            for it in [i for i in c.find_all() if i not in pre]:
                c.scale(it, 0, 0, sx, sy)
                c.move(it, X, Y)
                c.addtag_withtag("w_" + e, it)
            self.hits.append((e, X, Y, X + W, Y + H))
        self.make_fonts(1.0)
        self.hits = [h_ for h_ in self.hits if h_[3] > vx and h_[1] < vx + fw and h_[4] > vy and h_[2] < vy + fh]   # за краем — не кликается
        cw, chh = self.PW, int(float(c.cget("height")))
        bg = str(c.cget("bg"))
        for x0_, y0_, x1_, y1_ in ((0, 0, vx, chh), (vx + fw, 0, cw, chh), (0, 0, cw, vy), (0, vy + fh, cw, chh)):
            if x1_ > x0_ and y1_ > y0_:                    # окна за краем видимой части не вылезают на рамку
                c.create_rectangle(x0_, y0_, x1_, y1_, fill=bg, outline=bg)
        c.create_rectangle(vx - 1, vy - 1, vx + fw + 1, vy + fh + 1, outline=mix(UI_BORDER, UI_DIM, 0.4), width=2)
        self.ed_draw_sel()
        c.create_text(vx + fw / 2, vy + fh + 14, anchor="center", fill=self.ph_col(1), font=("Segoe UI", 9),
                      text=tr("клик — выбрать · тащи — двигать · угол — размер · Shift — без магнита · двойной клик — настройки окна"))

    def ed_box(self, e, label, X, Y, W, H):
        c, th = self.canvas, self.th
        tg = ("w_" + e,)
        r = min(6, W / 6, H / 4)
        pts = [X + r, Y, X + W - r, Y, X + W, Y, X + W, Y + r, X + W, Y + H - r, X + W, Y + H, X + W - r, Y + H, X + r, Y + H,
               X, Y + H, X, Y + H - r, X, Y + r, X, Y]
        c.create_polygon(pts, smooth=True, fill=th["panel"], outline=th["border"], tags=tg)
        if H > 14:
            c.create_rectangle(X + 4, Y + 4, X + 6, Y + min(14, H - 4), fill=th["accent"], outline="", tags=tg)
        if W > 30 and H > 14:
            ft = getattr(self, "_ed_font", None) or tkfont.Font(family="Segoe UI", size=7, weight="bold")
            self._ed_font = ft
            t = tr(label).upper()
            while len(t) > 2 and ft.measure(t) > W - 14:
                t = t[:-2] + "…" if not t.endswith("…") else t[:-2] + "…"
            c.create_text(X + 10, Y + 9, text=t, anchor="w", fill=th["dim"], font=ft, tags=tg)
        lv = getattr(self, "live", None) or {}
        num = lambda k, f, d: f.format(lv[k]) if isinstance(lv.get(k), (int, float)) else d
        val = {"fuel": num("fuel", "{:.1f} л", "47.3 л"), "delta": num("delta", "{:+.2f}", "+0.35"),
               "speedo": num("spd", "{:.0f}", "247"), "standings": ("P" + str(lv["place"])) if lv.get("place") else "P4",
               "relative": "±3", "sesstime": "1:12:40", "clock": time.strftime("%H:%M"),
               "pedals": (f"{lv.get('gear', 'N')} · {int(lv['spd'])}" if isinstance(lv.get("spd"), (int, float)) else None)}.get(e)
        if val and H > 30 and W > 40:
            col = th["text"]
            if e == "delta":
                col = "#2ee26d" if val.startswith("-") else "#ff5a4f"
            fs = int(max(8, min(22, H * 0.32, W / max(3, len(val)) * 1.4)))
            c.create_text(X + 10, Y + H * 0.62, text=val, anchor="w", fill=col, font=("Segoe UI", fs, "bold"), tags=tg)

    def ed_draw_sel(self):
        c = self.canvas
        c.delete("edsel")
        e = getattr(self, "_ed_sel", None)
        hit = next((h for h in self.hits if h[0] == e), None)
        if not hit:
            return
        _, x0, y0, x1, y1 = hit
        acc = UI_ACCENT
        c.create_rectangle(x0 - 3, y0 - 3, x1 + 3, y1 + 3, outline=acc, width=2, tags="edsel")
        for hx, hy in ((x0, y0), (x1, y0), (x0, y1)):
            c.create_rectangle(hx - 4, hy - 4, hx + 4, hy + 4, fill="#eceef2", outline="", tags="edsel")
        c.create_rectangle(x1 - 6, y1 - 6, x1 + 6, y1 + 6, fill=acc, outline="#eceef2", width=2, tags=("edsel", "edgrip"))
        name = next((t for k, t, el in self.pages() if el == e), e)
        ox, oy, k, b, rects = self._ed_cache
        x, y = rects[e][0], rects[e][1]
        txt = f"{tr(name)} · {(x - b[0]) / b[2] * 100:.1f}% · {(y - b[1]) / b[3] * 100:.1f}%"
        f = ("Segoe UI", 9, "bold")
        tw = tkfont.Font(family="Segoe UI", size=9, weight="bold").measure(txt) + 14
        ty = y0 - 24 if y0 - 24 > 2 else y1 + 6
        lx = max(2, min(x0, self.PW - tw - 4))
        c.create_rectangle(lx, ty, lx + tw, ty + 18, fill=acc, outline="", tags="edsel")
        c.create_text(lx + 7, ty + 9, text=txt, anchor="w", fill=UI_ACCENT_FG, font=f, tags="edsel")

    # --- мышь ---
    def ed_hit(self, x, y):
        for key, x0, y0, x1, y1 in reversed(self.hits):
            if x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2:
                return key
        return None

    def ed_press(self, e):
        c = self.canvas
        sel = getattr(self, "_ed_sel", None)
        grip = c.find_withtag("edgrip")
        if sel and grip:
            gx0, gy0, gx1, gy1 = c.coords(grip[0])
            if gx0 - 3 <= e.x <= gx1 + 3 and gy0 - 3 <= e.y <= gy1 + 3:
                self._ed_drag = {"e": sel, "mode": "size", "x": e.x, "y": e.y, "r": list(self._ed_cache[4][sel])}
                return
        key = self.ed_hit(e.x, e.y)
        if key != sel:
            self._ed_sel = key
            self.ed_inspect()
        self.ed_draw_sel()
        if key:
            self._ed_drag = {"e": key, "mode": "move", "x": e.x, "y": e.y, "r": list(self._ed_cache[4][key]), "dx": 0, "dy": 0}

    def ed_snap(self, e_, x, y, w, h, free):
        """Магнит: к краям экрана и других окон (8 px на экране), иначе — сетка 1% экрана."""
        ox, oy, k, b, rects = self._ed_cache
        if free:
            return x, y
        lim = 8 / max(k, 1e-6)
        mons = self.ed_mons(self.ed_screen()[0])
        xs = [b[0], b[0] + b[2]] + [v for m in mons for v in (m[0], m[2])] + \
            [v for o, r in rects.items() if o != e_ and self.v[o].get() for v in (r[0], r[0] + r[2])]
        ys = [b[1], b[1] + b[3]] + [v for m in mons for v in (m[1], m[3])] + \
            [v for o, r in rects.items() if o != e_ and self.v[o].get() for v in (r[1], r[1] + r[3])]

        def best(p, size, lines, step, base):
            for edge, off in ((p, 0), (p + size, size)):
                for ln in lines:
                    if abs(edge - ln) <= lim:
                        return ln - off
            return base + round((p - base) / step) * step
        return best(x, w, xs, b[2] / 100.0, b[0]), best(y, h, ys, b[3] / 100.0, b[1])

    def ed_motion(self, e):
        d = getattr(self, "_ed_drag", None)
        if not d:
            return self.on_hover(e)
        ox, oy, k, b, rects = self._ed_cache
        x0, y0, w0, h0 = d["r"]
        free = bool(e.state & 0x0001)
        if d["mode"] == "move":
            nx = min(b[0] + b[2] - w0, max(b[0], x0 + (e.x - d["x"]) / k))
            ny = min(b[1] + b[3] - h0, max(b[1], y0 + (e.y - d["y"]) / k))
            nx, ny = self.ed_snap(d["e"], nx, ny, w0, h0, free)
            mdx, mdy = (nx - x0) * k - d["dx"], (ny - y0) * k - d["dy"]
            self.canvas.move("w_" + d["e"], mdx, mdy)
            d["dx"], d["dy"] = d["dx"] + mdx, d["dy"] + mdy
            rects[d["e"]] = [nx, ny, w0, h0]
            self.hits = [(h_[0], h_[1] + mdx, h_[2] + mdy, h_[3] + mdx, h_[4] + mdy) if h_[0] == d["e"] else h_ for h_ in self.hits]
            d["new"] = (nx, ny)
        else:
            nw = max(40, w0 + (e.x - d["x"]) / k)
            nh = nw * h0 / float(h0 and w0 or 1) if not free else max(20, h0 + (e.y - d["y"]) / k)
            if not free:
                nh = h0 * nw / w0                         # без Shift — пропорционально, как растягивание за угол в оверлее
            rects[d["e"]] = [x0, y0, nw, nh]
            X, Y = ox + (x0 - b[0]) * k, oy + (y0 - b[1]) * k
            self.hits = [(h_[0], X, Y, X + nw * k, Y + nh * k) if h_[0] == d["e"] else h_ for h_ in self.hits]
            d["new"] = (nw, nh)
        self.ed_draw_sel()

    def ed_release(self, e=None):
        d = getattr(self, "_ed_drag", None)
        self._ed_drag = None
        if not d or "new" not in d:
            return
        sig, b = self.ed_screen()
        ed = self.__dict__.setdefault("_ed_edits", {}).setdefault(sig, {})
        el = d["e"]
        if d["mode"] == "move":
            xk, yk = self.ELEM_POS[el]
            ed[xk], ed[yk] = int(round(d["new"][0])), int(round(d["new"][1]))
        else:
            data = read_json(profile_path(self.game))
            ent = (data.get("screen_layouts") or {}).get(sig) or {}
            vals = dict(data) if sig == data.get("screen_last") else {}
            vals.update(ent.get("v") or {})
            sx0, sy0 = float(vals.get("sx_" + el, 1.0) or 1.0), float(vals.get("sy_" + el, 1.0) or 1.0)
            w0, h0 = d["r"][2], d["r"][3]
            ed["sx_" + el] = round(max(0.3, min(4.0, sx0 * d["new"][0] / w0)), 3)
            ed["sy_" + el] = round(max(0.3, min(4.0, sy0 * d["new"][1] / h0)), 3)
            ed["ew_" + el], ed["eh_" + el] = d["new"]
        self.set_dirty(True)
        self.draw_preview()
        self.ed_inspect()

    def ed_double(self, e):
        key = self.ed_hit(e.x, e.y)
        pg = next((k for k, _, el in self.pages() if el == key), None)
        if pg:
            self._ed_drag = None
            self.show_page(pg)

    def ed_pick_screen(self, sig):
        self._ed_sig = sig
        self.ed_bar_sync()
        try:
            self.canvas.config(height=self.gen_h())
        except tk.TclError:
            pass
        self.draw_preview()
        self.ed_inspect()

    def ed_del_plan(self, sig):
        data = read_json(profile_path(self.game))
        sl = data.get("screen_layouts")
        if isinstance(sl, dict) and sig in sl:
            del sl[sig]
            write_json(profile_path(self.game), data)
        if getattr(self, "_ed_sig", None) == sig:
            self._ed_sig = None
        self.ed_pick_screen(self.ed_screen()[0])

    def ed_toggle_center(self):
        self._ed_center = not getattr(self, "_ed_center", True)
        self.ed_bar_sync()
        try:
            self.canvas.config(height=self.gen_h())
        except tk.TclError:
            pass
        self.draw_preview()

    def ed_bar_sync(self):
        """Кнопки мониторов и чип «живые данные» над редактором."""
        bar = getattr(self, "ed_bar", None)
        if bar is None:
            return
        for w in bar.winfo_children():
            w.destroy()
        cur = self.ed_screen()[0]
        scr = self.ed_screens()
        for sig, b in scr:
            on = sig == cur
            lb = tk.Label(bar, text=self.ed_screen_label(sig, b), bg=UI_FIELD if on else UI_PANEL,
                          fg=UI_FG if on else UI_DIM, font=("Segoe UI Semibold", 9), padx=10, pady=4, cursor="hand2",
                          highlightthickness=1, highlightbackground=UI_ACCENT if on else UI_BORDER)
            lb.pack(side="left", padx=(0, 6))
            lb.bind("<Button-1>", lambda ev, s=sig: self.ed_pick_screen(s))
            if sig.startswith("plan:"):                       # заготовку трипл-скрина можно убрать
                xb = tk.Label(bar, text="✕", bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9), padx=6, pady=4, cursor="hand2",
                              highlightthickness=1, highlightbackground=UI_BORDER)
                xb.pack(side="left", padx=(0, 6))
                xb.bind("<Button-1>", lambda ev, s=sig: self.ed_del_plan(s))
                Tip(xb, "Убрать заготовку трипл-скрина")
        if len(self.ed_mons(cur)) >= 3:
            cen = getattr(self, "_ed_center", True)
            zb = tk.Label(bar, text=tr("Весь трипл") if cen else tr("Только центр"), bg=UI_BG, fg=UI_DIM,
                          font=("Segoe UI Semibold", 9), padx=8, pady=4, cursor="hand2", highlightthickness=1,
                          highlightbackground=UI_BORDER)
            zb.pack(side="left", padx=(0, 6))
            zb.bind("<Button-1>", lambda ev: self.ed_toggle_center())
        sb = tk.Label(bar, text="+ " + tr("1 монитор"), bg=UI_BG, fg=UI_DIM, font=("Segoe UI Semibold", 9), padx=8, pady=4,
                      cursor="hand2", highlightthickness=1, highlightbackground=UI_BORDER)
        sb.pack(side="left", padx=(0, 6))
        sb.bind("<Button-1>", lambda ev, w_=sb: self.ed_single_menu(w_))
        Tip(sb, "Подготовить раскладку для одного монитора другого размера (например, 16:9 1920×1080) заранее.")
        if not any(len(self.ed_mons(s_)) >= 3 for s_, _ in scr):
            tb = tk.Label(bar, text="+ " + tr("Трипл-скрин"), bg=UI_BG, fg=UI_DIM, font=("Segoe UI Semibold", 9), padx=8, pady=4,
                          cursor="hand2", highlightthickness=1, highlightbackground=UI_BORDER)
            tb.pack(side="left", padx=(0, 6))
            tb.bind("<Button-1>", lambda ev, w_=tb: self.ed_triple_menu(w_))
            Tip(tb, "Подготовить раскладку для трёх мониторов заранее: оверлей возьмёт её, когда запустится на трипл-скрине.")
        live = bool(self.ed_state().get("live"))
        tk.Label(bar, text=("● " + tr("Живые данные")) if live else tr("Демо — игра не запущена"), bg=UI_BG,
                 fg=UI_GREEN if live else UI_DIM, font=("Segoe UI Semibold", 9)).pack(side="right")

    def ed_live_tick(self):
        """Раз в секунду: пока оверлей шлёт живые числа или окна, обновляем редактор (если не тащим окно)."""
        try:
            if not self.winfo_exists():
                return
            if self.winfo_ismapped() and self.page == "general" and not getattr(self, "_ed_drag", None):
                st = self.ed_state()
                key = (st.get("ts") and json.dumps([st.get("live"), st.get("wins"), st.get("sig")], sort_keys=True))
                if key != getattr(self, "_ed_live_key", None):
                    self._ed_live_key = key
                    self.live = st.get("live") or None
                    self.ed_bar_sync()
                    self.draw_preview()
            self.after(1000, self.ed_live_tick)
        except tk.TclError:
            pass

    # --- инспектор выбранного окна ---
    def ed_inspect(self):
        f = getattr(self, "ed_card", None)
        if f is None:
            return
        try:
            if not f.winfo_exists():
                return
        except tk.TclError:
            return
        for w in f.winfo_children():
            w.destroy()
        f._r = 0
        e = getattr(self, "_ed_sel", None)
        if not e or e not in self.v:
            ttk.Label(f, text=tr("Кликни окно на превью: здесь появятся его быстрые настройки. Двойной клик — все настройки окна."),
                      style="Dim.TLabel", wraplength=330, justify="left").grid(row=0, column=0, columnspan=3, sticky="w", pady=4)
            return
        name = next((t for k, t, el in self.pages() if el == e), e)
        r = self.nr(f, None)
        ttk.Label(f, text=tr(name), style="Head.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", pady=(0, 4))
        self.tg(f, None, "Показывать это окно", self.v[e])
        if ("op_" + e) in self.v:
            self.slider(f, None, "Непрозрачность", self.v["op_" + e], 0.2, 1.0, lambda x: f"{x * 100:.0f}%")
        sk = self.SCALE_KEY.get(e, "scale_" + e)
        if sk in self.v:
            self.slider(f, None, "Размер", self.v[sk], 0.5, 3.0, lambda x: f"{x:.2f}×")
        if ("hg_" + e) in self.v:
            self.tg(f, None, "Скрывать, когда машина в гараже", self.v["hg_" + e])
        ox, oy, k, b, rects = getattr(self, "_ed_cache", (0, 0, 1, (0, 0, 1, 1), {}))
        if e in rects:
            x, y = rects[e][0], rects[e][1]
            r = self.nr(f, None)
            ttk.Label(f, text=f"X {(x - b[0]) / b[2] * 100:.1f}%   Y {(y - b[1]) / b[3] * 100:.1f}%   ·   {int(x)}, {int(y)} px",
                      style="Dim.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", pady=(4, 2))
        r = self.nr(f, None)
        bx = ttk.Frame(f)
        bx.grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 2))
        pg = next((k_ for k_, _, el in self.pages() if el == e), None)
        if pg:
            ttk.Button(bx, text="Все настройки окна →", command=lambda: self.show_page(pg)).pack(side="left")
        sig = self.ed_screen()[0]
        if any(k_ in getattr(self, "_ed_edits", {}).get(sig, {}) for k_ in self.ELEM_POS[e] + ("sx_" + e,)):
            ttk.Button(bx, text="Вернуть как было", style="Ghost.TButton", command=lambda: self.ed_revert(e)).pack(side="left", padx=(8, 0))
        translate_tree(f)

    def ed_revert(self, e):
        sig = self.ed_screen()[0]
        ed = getattr(self, "_ed_edits", {}).get(sig, {})
        for k_ in self.ELEM_POS[e] + ("sx_" + e, "sy_" + e, "ew_" + e, "eh_" + e):
            ed.pop(k_, None)
        self.draw_preview()
        self.ed_inspect()

    def ed_write(self):
        """При сохранении: положения и размеры, которые двигали в редакторе, — в профиль (раскладка этого набора мониторов,
        общие ключи, если это последний набор, и все раскладки по классам и сессиям — чтобы окно не прыгало назад)."""
        edits = getattr(self, "_ed_edits", {})
        if not any(edits.values()):
            return
        data = read_json(profile_path(self.game))
        sl = data.setdefault("screen_layouts", {}) if isinstance(data.get("screen_layouts"), dict) else data.setdefault("screen_layouts", {})
        scr = dict(self.ed_screens())
        for sig, ed in edits.items():
            vals = {k_: v for k_, v in ed.items() if not k_.startswith(("ew_", "eh_"))}
            if not vals:
                continue
            ent = sl.get(sig) if isinstance(sl.get(sig), dict) else {"b": list(scr.get(sig, (0, 0, 1920, 1080))), "v": {}}
            ent.setdefault("v", {}).update(vals)
            sl[sig] = ent
            if not sig.startswith("plan:") and (sig == data.get("screen_last") or not data.get("screen_last")):
                data.update(vals)
                for lay in (data.get("layouts") or {}).values():
                    if isinstance(lay, dict):
                        lay.update(vals)
        write_json(profile_path(self.game), data)
        self._ed_edits = {}

    def stand_cols(self):
        """Колонки таблицы в порядке оверлея: (ключ, ширина) только включённые."""
        w = {k: sw for k, _, sw in STAND_COLS}
        out = [("pos", 30)]
        for k in ("delta", "logo"):
            if self.cols[k].get():
                out.append((k, w[k]))
        out.append(("num", 20))
        if self.cols["tyre"].get():
            out.append(("tyre", max(w["tyre"], self.f_t.measure(tr("ШИНЫ")) + 10, self.f_t.measure("M/H") + 16)))
        out.append(("name", 84 + (72 if self.v["st_pitinfo"].get() else 0)))
        if self.game == "iracing" and self.cols["irat"].get():
            out.append(("irat", w["irat"]))
        for k in ("ahead", "lead", "best", "last", "fuel", "ve", "status"):
            if self.game == "iracing" and k in ("fuel", "ve"):
                continue                                    # в таблице iRacing топливо и энергия не показываются
            if self.cols[k].get():
                out.append((k, w[k]))
        return out

    def draw_overview(self):
        c = self.canvas
        n = max(4, min(8, int(self.num("rows", 12))))
        ra, rb = int(self.num("rel_ahead", 3)), int(self.num("rel_behind", 3))
        rel_h = 30 + (ra + 1 + rb) * 12
        sh = 52 + n * 20
        layout = [
            ("standings", "Таблица", 10, 10, 220, sh, self.d_standings),
            ("relative", "Релатив", 240, 10, 140, rel_h, self.d_relative),
            ("radar", "Радар", 390, 10, 110, 110, self.d_radar),
            ("weather", "Погода", 510, 10, 160, 150, self.d_weather),
            ("pedals", "Ввод", 240, 20 + rel_h, 260, 66, self.d_pedals),
            ("trackmap", "Карта", 240, 96 + rel_h, 150, 150, self.d_map),
            ("fuel", "Топливо", 400, 96 + rel_h, 100, 170, self.d_fuel),
            ("delta", "Дельта", 510, 170, 160, {"bar": 38, "sectors": 152 if self.v["delta_sec_bar"].get() else 112}.get(self.mode_val("delta_theme"), 100) if self.mode_val("delta_theme") in ("full", "bar", "sectors") else self.delta_th_h(), self.d_delta),
            ("lights", "Огни", 10, sh + 20, 200, 50, self.d_lights),
            ("limiter", "Лимитер", 10, sh + (80 if self.game != "lmu" else 20), 150, 40, self.d_limiter),
        ]
        dl = next(t for t in layout if t[0] == "delta")
        layout.append(("micro", "Микро-сектора", dl[2], dl[3] + dl[5] + 10, dl[4], 26, self.d_micro))      # под дельтой: в нижних рядах не помещалась
        if self.game == "lmu":
            layout = [t for t in layout if t[0] != "lights"]
        ph = max(int(float(c.cget("height"))), self.OV_H)
        for key, label, x, y, w, h, fn in layout:
            if y + h > ph - 4:
                h = max(30, ph - y - 4)
            self.compute_theme(key)
            if self.v[key].get():
                fn(x, y, w, h)
            else:
                c.create_rectangle(x, y, x + w, y + h, outline=self.ph_col(0), dash=(4, 4))
                c.create_text(x + w / 2, y + h / 2, text=f"{label}\nвыключено", fill=self.ph_col(1), font=self.f_t, justify="center")
            self.hits.append((key, x, y, x + w, y + h))
        # нижние ряды: остальные панели рисуются в натуральную величину и уменьшаются целиком
        yb = max(t[3] + t[5] for t in layout) + 12
        nat = {"tyres": self.tyres_size(), "pitplan": (260, 168),
               "gaps": (270, 130), "engine": {"compact": (360, 34), "gauges": (170, 200)}.get(self.mode_val("engine_view"), (230, 200)),
               "alerts": (240, 120), "sesstime": (190, 52), "clock": (170, 52), "speedo": self.speedo_size(), "laplog": self.laplog_size(True)}
        fns = {"tyres": self.d_tyres, "pitplan": self.d_pitplan, "gaps": self.d_gaps, "engine": self.d_engine, "alerts": self.d_alerts,
               "sesstime": self.d_sesstime, "clock": self.d_clock, "speedo": self.d_speedo, "laplog": self.d_laplog_compact}
        rows = [(("tyres", "pitplan", "gaps", "engine"), 0.656), (("alerts", "sesstime", "clock", "speedo", "laplog"), 0.52)]
        for keys, k in rows:
            x = 10
            rh_ = 0
            for key in keys:
                dw, dh = nat[key]
                if x > 10 and x + dw * k > self.PW - 6:                 # не влезает в ряд — переносим на следующую строку
                    yb += rh_ + 10
                    x, rh_ = 10, 0
                self.compute_theme(key)
                self.make_fonts(k)
                before = set(c.find_all())
                self._pk = k
                if self.v[key].get():
                    fns[key](0, 0, dw, dh)
                else:
                    c.create_rectangle(0, 0, dw, dh, outline=self.ph_col(0), dash=(4, 4))
                    c.create_text(dw / 2, dh / 2, text="выключено", fill=self.ph_col(1), font=self.f_t)
                for item in [i for i in c.find_all() if i not in before]:
                    c.scale(item, 0, 0, k, k)
                    c.move(item, x, yb)
                self.hits.append((key, x, yb, x + dw * k, yb + dh * k))
                x += dw * k + 10
                rh_ = max(rh_, dh * k)
            yb += rh_ + 10
        self.make_fonts(1.0)
        c.create_text(self.PW - 8, ph - 8, text="клик по панели — включить / выключить", fill=self.ph_col(1), anchor="se", font=self.f_t)

    def draw_single(self, key):
        c = self.canvas
        ph = min(190, self.PH) if key == "apps" else self.PH
        n = max(4, min(14, int(self.num("rows", 12))))
        count = int(self.num("rel_ahead", 3)) + 1 + int(self.num("rel_behind", 3))
        ncards = max(1, sum(1 for v in self.wxc.values() if v.get()))
        sw = 8 + sum(w for _, w in self.stand_cols()) + 8
        smode = self.mode_val("stand_mode")
        if smode == "ticker":
            stand_size = (max(sw, 520), 40)
        elif smode == "compact":
            stand_size = (sw, 52 + 8 * 22)
        else:
            stand_size = (sw, 52 + n * 22)
        mmode = self.mode_val("map_mode")
        map_size = {"full": (180, 190), "linear": (320, 150), "local": (190, 200)}[mmode]
        sizes = {"delta": ((190, self.delta_th_h()) if self.mode_val("delta_theme") not in ("full", "bar", "sectors") else {"bar": (190, 38), "sectors": (190, 152 if self.v["delta_sec_bar"].get() else 112)}.get(self.mode_val("delta_theme"), (190, 124))), "alerts": (240, 120),
                 "tyres": self.tyres_size(), "pitplan": (260, 168), "gaps": (270, 130), "sesstime": (190, 52), "clock": (170, 52), "speedo": self.speedo_size(), "laplog": self.laplog_size(), "micro": (260, 30), "bestlap": (310, 76),
                 "engine": {"compact": (360, 34), "gauges": (170, 200)}.get(self.mode_val("engine_view"), (230, 200)),
                 "standings": stand_size, "relative": (176 + (84 if self.game == "iracing" and self.relc["irat"].get() else 0), 26 + count * 18), "pedals": (290, 76),
                 "trackmap": map_size, "radar": (130, 130), "weather": ((70 * ncards + 10, 56) if self.mode_val("weather_view") == "compact" else (180, 6 + ncards * 46)),
                 "lights": (210, 58), "limiter": (160, 46),
                 "fuel": (140, 232 if (self.game == "lmu" and self.v["fuel_ve"].get()) else 176),
                 "apps": (320, 36 + 26 * (len(companions_for(self.game)) + len(self.app.cfg["custom_apps"])))}
        fn = {"apps": self.d_apps, "standings": self.d_standings, "relative": self.d_relative, "pedals": self.d_pedals,
              "trackmap": self.d_map, "radar": self.d_radar, "weather": self.d_weather, "lights": self.d_lights,
              "limiter": self.d_limiter, "fuel": self.d_fuel, "delta": self.d_delta, "alerts": self.d_alerts,
              "tyres": self.d_tyres, "pitplan": self.d_pitplan, "gaps": self.d_gaps, "engine": self.d_engine,
              "sesstime": self.d_sesstime, "clock": self.d_clock, "speedo": self.d_speedo, "laplog": self.d_laplog, "micro": self.d_micro, "bestlap": self.d_bestlap}[key]
        dw, dh = sizes[key]
        user = 1.0
        if key in SCALE_KEYS:
            user = self.num(SCALE_KEYS[key], 1.0) / (0.8 if key == "fuel" else 1.0)
        fit = min(self.PW * 0.92 / dw, ph * 0.92 / dh)
        k = min(fit, 3.2, max(0.4, fit * 0.85 * user))
        self.make_fonts(k)
        before = set(c.find_all())
        self._pk = k
        if key == "apps" or self.v[key].get():
            fn(0, 0, dw, dh)
        else:
            c.create_rectangle(0, 0, dw, dh, outline=self.ph_col(0), dash=(4, 4))
            c.create_text(dw / 2, dh / 2, text="выключено", fill=self.ph_col(1), font=self.f_t)
        for item in [i for i in c.find_all() if i not in before]:
            c.scale(item, 0, 0, k, k)
            c.move(item, (self.PW - dw * k) / 2, (ph - dh * k) / 2)

    STYLE_R = {"classic": 1.0, "square": 0.0, "soft": 1.9, "minimal": 0.6, "accent": 1.0}

    def mark(self, c, x0, y0, x1, y1):
        """Цветная метка у заголовка панели: зависит от стиля окон."""
        st = self.mode_val("win_style")
        if st != "minimal":
            c.create_rectangle(x0, y0, x1, y1, fill=self.th["accent"] if st == "accent" else "#e5322d", outline="")

    def panel(self, x, y, w, h, fill=None, r=10):
        st = self.mode_val("win_style")
        r = max(0, min(int(r * self.STYLE_R.get(st, 1.0)), h // 2, w // 2))
        t = self.th["panel"] if fill is None else fill
        pts = [x + r, y, x + w - r, y, x + w, y, x + w, y + r, x + w, y + h - r, x + w, y + h,
               x + w - r, y + h, x + r, y + h, x, y + h, x, y + h - r, x, y + r, x, y]
        if r:
            self.canvas.create_polygon(pts, smooth=True, fill=t, outline=self.th["accent"] if st == "accent" else self.th["border"])
        else:
            self.canvas.create_rectangle(x, y, x + w, y + h, fill=t, outline=self.th["accent"] if st == "accent" else self.th["border"])

    @staticmethod
    def rr(c, x1, y1, x2, y2, r, fill, outline=""):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return c.create_polygon(pts, smooth=True, fill=fill, outline=outline)

    def d_standings(self, x, y, w, h):
        c, th = self.canvas, self.th
        bg = th["background"]
        self.panel(x, y, w, h, fill=bg)
        self.mark(c, x + 6, y + 8, x + 9, y + 24)
        c.create_text(x + 16, y + 16, text={"lmu": "LMU", "rf2": "rF2"}.get(self.game, "iR"), fill=th["text"], anchor="w", font=self.f_b)
        if self.v["st_timer"].get():
            c.create_text(x + w - 8, y + 16, text="02:41:07", fill=th["accent"], anchor="e", font=self.f_b)
        smode = self.mode_val("stand_mode")
        if smode == "ticker":
            self.d_ticker(x, y, w, h)
            return
        n = max(4, min(14, int(self.num("rows", 12))))
        idxs = [0, 1, 2, 5, 6, 7, 8, 9] if smode == "compact" else list(range(n))
        if smode == "compact":
            n = len(idxs)
        top = 48
        rh = (h - top - 4) / n
        cols, xs, cx = self.stand_cols(), {}, x + 8
        for k, cw in cols:
            if cx + cw > x + w - 6 and k != "name":
                continue
            xs[k] = (cx, cw)
            cx += cw
        for key, title in (("tyre", "ШИНЫ"), ("name", "ПИЛОТ")):
            if key in xs:
                c.create_text(xs[key][0] + 2, y + 36, text=tr(title), fill=th["text"], anchor="w", font=self.f_t)
        tyres = ["#ffd23f", "#ffffff", "#ff4d4d"]
        for r_i in range(n):
            i = idxs[r_i]
            name = self.NAMES[i % len(self.NAMES)]
            yy = y + top + r_i * rh
            mid = yy + rh / 2
            me = i == (7 if smode == "compact" else 3)
            fill = mix(bg, th["me"], 0.30) if me else mix(bg, "#ffffff", 0.035 if i % 2 == 0 else 0.015)
            c.create_rectangle(x + 4, yy, x + w - 4, yy + rh - 1, fill=fill, outline=th["me"] if me else "")
            for k, (kx, cw) in xs.items():
                if k == "pos":
                    pc = "#f2f4f8"
                    if self.v.get("st_poscol") is not None and self.v["st_poscol"].get() and i in (2, 4):
                        pc = "#2ee26d" if i == 2 else "#ff5a4f"      # пример смены позиции
                    elif self.v.get("st_battle") is not None and self.v["st_battle"].get() and i in (5, 6):
                        pc = "#ffd23f"                                # пример борьбы: машина и тот, кто её атакует
                    sq = min(max(self.f_t.measure("00") + 8, rh - 8), cw)
                    ex = kx + cw - 3
                    self.rr(c, ex - sq, mid - (rh - 8) // 2, ex, mid + (rh - 8) // 2, 5, pc)
                    c.create_text(ex - sq / 2, mid, text=str(i + 1), fill="#10141a", font=self.f_t)
                elif k == "delta":
                    d = (0, 1, -1, 0, 2, 0, -1)[i % 7]
                    if d:
                        c.create_text(kx + 2, mid, text=("▲" if d > 0 else "▼") + str(abs(d)), fill="#2ee26d" if d > 0 else "#ff5a4f", anchor="w", font=self.f_t)
                elif k == "logo":
                    ls = max(10, int(rh * 0.62))
                    pic = pv_logo(("ferrari", "porsche", "toyota", "peugeot", "cadillac", "bmw", "alpine")[i % 7], ls)
                    if pic is not None:
                        c.create_image(kx + 2, mid, image=pic, anchor="w")
                    else:
                        c.create_oval(kx + 2, mid - 5, kx + 12, mid + 5, fill=self.CLS[i % len(self.CLS)], outline="")
                elif k == "num":
                    c.create_rectangle(kx, yy + 2, kx + cw - 4, yy + rh - 3, fill=mix(bg, "#ffffff", 0.10), outline="")
                    c.create_rectangle(kx, yy + 3, kx + 2, yy + rh - 4, fill=self.CLS[i % len(self.CLS)], outline="")
                    c.create_text(kx + cw / 2 - 1, mid, text=str(7 + i * 3), fill=th["text"], font=self.f_t)
                elif k == "tyre":
                    compound = ("M/H", "M", "S")[i % 3]
                    color = tyres[i % 3]
                    chip = self.f_t.measure(compound) + 8
                    c.create_rectangle(kx + 2, mid - 5, kx + 2 + chip, mid + 5, outline=color)
                    c.create_text(kx + 2 + chip / 2, mid, text=compound, fill=color, font=self.f_t)
                elif k == "name":
                    c.create_text(kx + 2, mid, text=name, fill=th["text"], anchor="w", font=self.f_t)
                    name_end = self.pv_stand_tag(kx + 2 + self.f_t.measure(name), mid, i)
                    if self.game == "iracing" and self.v["st_radio"].get() and i == 7:
                        rx = kx + 2 + self.f_t.measure(name.upper()) + 22
                        c.create_rectangle(rx - 2, mid - 6, rx + 2, mid + 1, fill=th["accent"], outline="")
                        c.create_arc(rx - 5, mid - 4, rx + 5, mid + 5, start=180, extent=180, style="arc", outline=th["accent"])
                        c.create_line(rx, mid + 5, rx, mid + 8, fill=th["accent"])
                        c.create_line(rx - 3, mid + 8, rx + 3, mid + 8, fill=th["accent"])
                        c.create_arc(rx + 5, mid - 6, rx + 11, mid + 2, start=-50, extent=100, style="arc", outline=th["accent"])
                    if self.v["st_pitinfo"].get() and i in (1, 4, 8, 10):
                        t1, t2 = "L%d" % (18 + i), ("%ds" % (28 + i)) if i != 4 else "7.4s"
                        if i == 4:
                            t1 = "L22"
                        cl, cr, fl, fr = (("#f2c230", "#8c7a26", "#15130a", "#ffffff") if i == 4 else ("#b9952b", "#4d4520", "#15130a", "#f0d060"))
                        w1, w2 = self.f_t.measure(t1) + 10, self.f_t.measure(t2) + 12
                        right = min(kx + cw - 2, x + w - 8)
                        if right - w1 - w2 <= name_end + 4:
                            t2, w2 = "", 0                                 # не влезает целиком — только номер круга
                        pw_ = w1 + w2
                        if right - pw_ > name_end + 4:
                            hh_ = max(rh * 0.30, min(rh / 2 - 0.5, self.f_t.metrics("linespace") / 2 + 1))
                            x0_ = right - pw_
                            if t2:
                                self.rr(c, x0_, mid - hh_, right, mid + hh_, 4, cr)
                            self.rr(c, x0_, mid - hh_, x0_ + w1, mid + hh_, 4, cl)
                            if t2:
                                c.create_rectangle(x0_ + w1 - 4, mid - hh_, x0_ + w1, mid + hh_ + 1, fill=cl, outline="")
                                c.create_text(x0_ + w1 + w2 / 2, mid, text=t2, fill=fr, font=self.f_t)
                            c.create_text(x0_ + w1 / 2, mid, text=t1, fill=fl, font=self.f_t)
                elif k == "irat":
                    self.irat_chips(kx + cw - 2, mid, i, rh, forecast=True)
                elif k in ("ahead", "lead"):
                    fight = k == "ahead" and i == 6 and self.v["st_battle"].get()
                    lead_row = i == 0                    # как в оверлее: у лидера вместо отставания — пройденные круги
                    c.create_text(kx + cw - 2, mid, text=("12 кр." if k == "lead" else "") if lead_row else "+0.1" if fight else "+%.1f" % (i * (3.7 if k == "lead" else 1.1)),
                                  fill="#ffd23f" if fight else th["dim"], anchor="e", font=self.f_b if fight else self.f_t)
                elif k in ("best", "last"):
                    c.create_text(kx + cw - 2, mid, text="1:41.%03d" % (230 + i * 17 + (40 if k == "last" else 0)), fill=th["dim"], anchor="e", font=self.f_t)
                elif k == "fuel":
                    c.create_text(kx + cw - 2, mid, text="%d%%" % (82 - i * 4), fill=th["dim"], anchor="e", font=self.f_t)
                elif k == "status":
                    if i in (2, 5):
                        c.create_text(kx + cw - 2, mid, text="1 PIT" if i == 2 else "PIT", fill=th["dim"], anchor="e", font=self.f_t)
                elif k == "ve":
                    ve, bw = 0.874 - i * 0.047, cw * 0.40
                    c.create_rectangle(kx + 2, mid - 2, kx + 2 + bw, mid + 2, fill="#262d38", outline="")
                    c.create_rectangle(kx + 2, mid - 2, kx + 2 + bw * ve, mid + 2, fill="#4a90ff", outline="")
                    c.create_text(kx + cw - 2, mid, text="%.1f%%" % (ve * 100), fill="#4a90ff", anchor="e", font=self.f_t)

    def pv_stand_tag(self, x, y, i):
        if i not in (0, 1):
            return x
        _, _, glyph, color = DRIVER_TAG_PRESETS["clean" if i == 0 else "ace"]
        self.canvas.create_text(x + 4, y, text=glyph, fill=color, anchor="w", font=self.f_t)
        return x + 4 + self.f_t.measure(glyph)

    LIC = (("A 4.12", "#0153db", "#ffffff"), ("B 3.40", "#00c702", "#ffffff"), ("C 2.75", "#feec04", "#10151c"),
           ("D 2.10", "#fc8a27", "#ffffff"), ("R 0.95", "#fc0706", "#ffffff"))

    def irat_chips(self, right, mid, i, rh, forecast=False):
        """Плашки как в iRacing: лицензия в своём цвете и светлая плашка с iRating одного размера; в таблице справа — прогноз."""
        c = self.canvas
        hh = max(5, rh * 0.30)
        pw = 6 * 5 + 10
        if forecast:
            d = (34, 18, -12, 6, -27, 0)[i % 6]
            c.create_text(right, mid, text=("+%d" % d) if d > 0 else ("\u2212%d" % -d) if d < 0 else "0", anchor="e", font=self.f_t,
                          fill="#2ee26d" if d > 0 else "#ff5a4f" if d < 0 else "#8791a0")
            right -= 26
        t = "%.1fk" % (1.2 + (i * 0.7) % 5)
        c.create_rectangle(right - pw, mid - hh, right, mid + hh, fill="#e9edf2", outline="")
        c.create_text(right - pw / 2, mid, text=t, fill="#10151c", font=self.f_t)
        lic, bg, fg = self.LIC[i % len(self.LIC)]
        x = right - pw - 4
        c.create_rectangle(x - pw, mid - hh, x, mid + hh, fill=bg, outline="")
        c.create_text(x - pw / 2, mid, text=lic, fill=fg, font=self.f_t)

    def d_ticker(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h, fill=th["background"], r=8)
        capw = 66
        c.create_text(x + 8, y + h / 2, text="P4/14", fill=th["text"], anchor="w", font=self.f_s)
        c.create_line(x + capw, y + 5, x + capw, y + h - 5, fill=th["accent"])
        xx = x + capw + 12
        for i in range(12):
            if xx > x + w - 90:
                break
            col = self.CLS[i % len(self.CLS)]
            me = i == 3
            name = f"{i + 1}  #{7 + i * 3}  {self.NAMES[i % len(self.NAMES)][:9]}"
            gap = f"+{i * 1.1:.1f}"
            text_color = th["text"] if me else th["dim"]
            if me:
                c.create_rectangle(xx - 4, y + 4, xx + 112, y + h - 4, fill=mix(th["background"], th["me"], 0.3), outline=th["me"])
            c.create_rectangle(xx, y + 7, xx + 3, y + h - 7, fill=col, outline="")
            mid = y + h / 2
            c.create_text(xx + 8, mid, text=name, fill=text_color, anchor="w", font=self.f_t)
            end = self.pv_stand_tag(xx + 8 + self.f_t.measure(name), mid, i)
            c.create_text(end + 8, mid, text=gap, fill=text_color, anchor="w", font=self.f_t)
            xx = max(xx + 128, end + 16 + self.f_t.measure(gap))
        c.create_text(x + w - 6, y + h - 5, text="→ едет справа налево", fill=th["dim"], anchor="se", font=self.f_t)

    def d_relative(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h, fill=th["background"])
        c.create_text(x + 10, y + 12, text="RELATIVE", fill=th["accent"], anchor="w", font=self.f_t)
        ra, rb = int(self.num("rel_ahead", 3)), int(self.num("rel_behind", 3))
        rows = [(f"-{i}", f"-{i * 1.4:.1f}") for i in range(ra, 0, -1)] + [("ВЫ", "")] + \
               [(f"+{i}", f"+{i * 1.5:.1f}") for i in range(1, rb + 1)]
        rh = (h - 24) / len(rows)
        show_pos, show_num, show_tag = (self.relc[k].get() for k in ("pos", "num", "tag"))
        for i, (p, g) in enumerate(rows):
            yy = y + 22 + i * rh
            mid = yy + rh / 2
            if p == "ВЫ":
                c.create_rectangle(x + 4, yy, x + w - 4, yy + rh - 1, fill=mix(th["background"], th["me"], 0.3), outline=th["me"])
            cx = x + 8
            if show_pos:
                c.create_text(cx, mid, text=p, fill=th["text"], anchor="w", font=self.f_t)
                cx += 22
            if show_num:
                c.create_rectangle(cx, yy + 2, cx + 18, yy + rh - 3, fill=mix(th["background"], "#ffffff", 0.10), outline="")
                c.create_text(cx + 9, mid, text=str(10 + i * 4), fill=th["text"], font=self.f_t)
                cx += 22
            c.create_text(cx, mid, text=self.NAMES[(i + 1) % len(self.NAMES)], fill=th["text"], anchor="w", font=self.f_t)
            gx = x + w - (30 if show_tag else 8)
            if self.game == "iracing" and self.relc["irat"].get() and w >= 220:
                self.irat_chips(gx - 26, mid, i, rh)
            c.create_text(gx, mid, text=g, fill=th["text"], anchor="e", font=self.f_t)
            if show_tag and i == ra + 2:
                c.create_text(x + w - 8, mid, text="PIT", fill=th["accent"], anchor="e", font=self.f_t)

    def d_radar_ir(self, x, y, w, h):
        """Радар iRacing: красные размытые полосы сбоку и жёлтое свечение спереди/сзади (картинка с настоящим размытием)."""
        c, th = self.canvas, self.th
        bg = "#10151d"
        pk = getattr(self, "_pk", None) or 1.0
        W, H = int(w * pk), int(h * pk)
        cx, cy = W / 2, H / 2
        ch, cw = H * 0.19, W * 0.09
        scn = getattr(self, "radar_scn", "all")
        sw_ = self.wave(3.0, -1.0, 1.0)
        items = {"all": [{"kind": "L", "dy": 1.5 + 3 * sw_, "d": 0.0}, {"kind": "R", "dy": -2.5 - 3 * sw_, "d": 0.0},
                         {"kind": "F", "dy": 26.0 + 5 * sw_, "d": 21.0 + 5 * sw_}, {"kind": "B", "dy": -30.0 + 5 * sw_, "d": 25.0 - 5 * sw_}],
                 "left": [{"kind": "L", "dy": 1.5 + 4 * sw_, "d": 0.0}],
                 "both": [{"kind": "F", "dy": 18.0 + 4 * sw_, "d": 13.0 + 4 * sw_}, {"kind": "B", "dy": -24.0 + 4 * sw_, "d": 19.0 - 4 * sw_}],
                 "none": []}.get(scn, [])
        img = glow_image(c, W, H, bg, ir_radar_blobs(W, H, cx, cy, ch, cw, items, 40.0), 2 if W > 120 else 1)
        self._rimgs = getattr(self, "_rimgs", [])[-6:] + [img]
        c.create_image(x, y, image=img, anchor="nw")
        sc = 1.0 / pk
        c.create_rectangle(x + 1, y + 1, x + w - 1, y + h - 1, fill="", outline="#2a3240", width=2)
        mx = x + w / 2
        c.create_line(mx, y + 5, mx, y + h - 5, fill="#aab4c2")
        c.create_rectangle(mx - cw * sc / 2, y + h / 2 - ch * sc / 2, mx + cw * sc / 2, y + h / 2 + ch * sc / 2, fill="#ffffff", outline="")
        c.create_text(mx, y + h - 3, text=f"{self.v['radar_range'].get()} м", fill=th["dim"], font=self.f_t)

    def radar_scenario(self, name):
        self.radar_scn = name
        self.draw_preview()

    def d_radar(self, x, y, w, h):
        if self.game == "iracing":
            return self.d_radar_ir(x, y, w, h)
        c, th = self.canvas, self.th
        cx, cy, r = x + w / 2, y + h / 2, min(w, h) / 2 - 3
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#7c8696", width=2)
        for f in (0.33, 0.66):
            c.create_oval(cx - r * f, cy - r * f, cx + r * f, cy + r * f, outline="#3b4350", dash=(2, 4))
        c.create_line(cx - r, cy, cx + r, cy, fill="#3b4350", dash=(2, 4))
        c.create_line(cx, cy - r, cx, cy + r, fill="#3b4350", dash=(2, 4))
        c.create_rectangle(cx - 4, cy - 9, cx + 4, cy + 9, fill="#ffffff", outline=th["accent"])
        c.create_rectangle(cx - 22, cy - 26, cx - 14, cy - 8, fill="#ff3b30", outline="#0d1117")
        c.create_rectangle(cx + 16, cy + 30, cx + 24, cy + 48, fill="#2ee26d", outline="#0d1117")
        if self.v["radar_arcs"].get():
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=142, extent=76, style="arc", outline="#ff3b30", width=4)
        c.create_text(cx, y + h - 4, text=f"{self.v['radar_range'].get()} м", fill=th["dim"], font=self.f_t)

    def d_weather(self, x, y, w, h):
        c, th = self.canvas, self.th
        card = mix(th["panel"], "#000000", 0.12)
        allc = {"track": ("TRACK TEMP", "34 °C"), "air": ("AIR TEMP", "22 °C"), "wet": ("TRACK WETNESS", "lightly wet"),
                "rain": ("PRECIPITATION", "4 %")}
        on = [k for k, _ in WX_CARDS if self.wxc[k].get()] or ["track"]
        if self.mode_val("weather_view") == "compact":
            short = {"track": ("ТРАССА", "34°"), "air": ("ВОЗДУХ", "22°"), "wet": ("ВЛАЖН.", "лёгк."), "rain": ("ДОЖДЬ", "4%")}
            cw_ = (w - (len(on) + 1) * 6) / len(on)
            for i, k in enumerate(on):
                xx = x + 6 + i * (cw_ + 6)
                self.panel(xx, y + 6, cw_, h - 12, fill=card, r=6)
                c.create_text(xx + cw_ / 2, y + 17, text=short[k][0], fill=th["dim"], font=self.f_t)
                c.create_text(xx + cw_ / 2, y + h - 18, text=short[k][1], fill=th["text"], font=self.f_s)
            return
        ch = (h - (len(on) + 1) * 6) / len(on)
        for i, k in enumerate(on):
            tt, val = allc[k]
            yy = y + 6 + i * (ch + 6)
            self.panel(x, yy, w, ch, fill=card, r=6)
            c.create_text(x + 8, yy + 9, text=tt, fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + 8, yy + ch - 10, text=val, fill=th["text"], anchor="w", font=self.f_s)
            if k == "wet":
                c.create_rectangle(x + w - 60, yy + ch - 14, x + w - 8, yy + ch - 8, fill="#262d38", outline="")
                c.create_rectangle(x + w - 60, yy + ch - 14, x + w - 38, yy + ch - 8, fill="#3aa0ff", outline="")

    def d_pedals(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        top = y + 4
        if self.v["shiftlight"].get():
            n = 15
            s0 = self.num("shift_start", 82.0) / 100.0
            f0 = max(self.num("shift_flash", 98.0) / 100.0, s0 + 0.02)
            frac = self.rev()[0]
            lw = (w - 16 - 2 * (n - 1)) / n
            for i in range(n):
                col = "#2ee26d" if i < 5 else "#ff3b30" if i < 10 else "#4a90ff"
                lit = frac >= s0 + (f0 - 0.005 - s0) * i / (n - 1)
                c.create_rectangle(x + 8 + i * (lw + 2), y + 5, x + 8 + i * (lw + 2) + lw, y + 11,
                                   fill=col if lit else "#262d38", outline="")
            top = y + 14
        mid = (top + y + h) / 2
        mph = bool(self.v["speed_mph"].get())
        show = {k: v.get() for k, v in self.pedc.items()}
        if show["gear"]:
            c.create_text(x + 14, mid, text=str(self.rev()[1]), fill=th["accent"], anchor="w", font=self.f_b)
        if show["speed"]:
            _sp = self.rev()[2]
            c.create_text(x + 40, mid - 6, text=str(int(_sp * 0.62)) if mph else str(_sp), fill=th["text"], anchor="w", font=self.f_b)
            c.create_text(x + 40, mid + 9, text="MPH" if mph else "KPH", fill=th["dim"], anchor="w", font=self.f_t)
        wx = x + 114
        style = self.mode_val("wheel_style")
        wpic = None
        if show["wheel"] and wheels is not None and style in wheels.STYLES:
            try:
                from PIL import ImageTk
                wk = (style, 45)
                cache = self.__dict__.setdefault("_wpv", {})
                wpic = cache.get(wk)
                if wpic is None:
                    wpic = cache[wk] = ImageTk.PhotoImage(wheels.render(style, 45, 12))
                c.create_image(wx, mid, image=wpic)
            except Exception:
                wpic = None
        if show["wheel"] and wpic is None:
            g = "#b9bcc2"
            if style == "bar":
                c.create_rectangle(wx - 16, mid - 3, wx + 16, mid + 3, fill="#262d38", outline="")
                c.create_rectangle(wx, mid - 3, wx + 9, mid + 3, fill=g, outline="")
            elif style == "formula":
                c.create_rectangle(wx - 15, mid - 9, wx + 15, mid + 9, outline=g, width=3)
                c.create_rectangle(wx - 15, mid - 9, wx - 9, mid + 9, fill=g, outline="")
                c.create_rectangle(wx + 9, mid - 9, wx + 15, mid + 9, fill=g, outline="")
            elif style == "gt":
                c.create_arc(wx - 14, mid - 14, wx + 14, mid + 14, start=-60, extent=300, style="arc", outline=g, width=3)
                c.create_line(wx - 7, mid + 12, wx + 7, mid + 12, fill=g, width=3)
                c.create_line(wx - 14, mid, wx + 14, mid, fill=g, width=2)
            elif style == "rally":
                c.create_oval(wx - 14, mid - 14, wx + 14, mid + 14, outline=g, width=5)
                c.create_line(wx - 14, mid, wx + 14, mid, fill=g, width=2)
            else:
                c.create_oval(wx - 14, mid - 14, wx + 14, mid + 14, outline=g, width=3)
                c.create_line(wx - 14, mid, wx + 14, mid, fill=g, width=2)
        gx0, gx1 = x + 146, x + w - 40
        hh = y + h - top - 11
        if show["graph"]:
            c.create_rectangle(gx0, top, gx1, y + h - 5, fill=th["background"], outline=th["border"])
            xs = [gx0 + (gx1 - gx0) * i / 12 for i in range(13)]
            _ph = self.at() * 2.0
            thr = [top + 3 + hh * (1 - max(0, math.sin(i * 0.7 + 1 + _ph))) for i in range(13)]
            brk = [top + 3 + hh * (1 - max(0, -math.sin(i * 0.7 + 1.8 + _ph))) for i in range(13)]
            c.create_line(*[v for p in zip(xs, thr) for v in p], fill=th["throttle"], width=2)
            c.create_line(*[v for p in zip(xs, brk) for v in p], fill=th["brake"], width=2)
        if show["bars"]:
            _pv = math.sin(self.at() * 2.0 + 1 + 12 * 0.7 * 0)
            for i, (col, lvl) in enumerate([(th["clutch"], 0.0), (th["brake"], max(0.0, -math.sin(self.at() * 2.0 + 1.8))), (th["throttle"], max(0.0, _pv))]):
                bx = x + w - 32 + i * 9
                c.create_rectangle(bx, top + 2, bx + 6, y + h - 5, fill="#262d38", outline="")
                c.create_rectangle(bx, y + h - 5 - (y + h - 7 - top) * lvl, bx + 6, y + h - 5, fill=col, outline="")

    def pv_car(self, px, py, r, col, pl, nums, player=False, blk=False, white=False):
        """Цветная метка с номером. Своя машина отмечена зелёным и внешним кольцом."""
        c = self.canvas
        font = self.f_t
        if blk:
            font = self.pv_num_font()
        if player:
            c.create_oval(px - r - 2.5, py - r - 2.5, px + r + 2.5, py + r + 2.5, outline="#22c55e", width=1)
            c.create_oval(px - r, py - r, px + r, py + r, fill="#22c55e", outline="#15803d", width=2)
            tc = "#000000"
        else:
            if blk or white:
                col = "#facc15"
            c.create_oval(px - r, py - r, px + r, py + r, fill=col, outline="#0b0e13", width=1.5)
            tc = "#000000" if blk or white or col in ("#ffffff", "#e8eaee") else "#ffffff"
        if nums and pl:
            c.create_text(px, py, text=str(pl), fill=tc, font=font)

    def pv_num_font(self):
        base = tkfont.Font(font=self.f_t)
        fam, size = base.actual("family"), base.actual("size")
        cache = self.__dict__.setdefault("_pv_numf", {})
        key = (fam, size)
        if key not in cache:
            cache[key] = tkfont.Font(family=fam, size=size - 1 if size < 0 else size + 1, weight="bold")
        return cache[key]

    def pv_sizes(self, nums):
        k = 0.62
        r = max(3.0, min(20, self.num("map_dot", 10))) * k
        rp = max(4.0, min(30, self.num("map_pdot", 14))) * k
        if nums:
            r, rp = max(r, 6.0), max(rp, 7.5)
        return r, rp

    def pv_wind(self, x, y, w):
        c, th = self.canvas, self.th
        wx, wy = x + w - 20, y + 20
        c.create_oval(wx - 13, wy - 13, wx + 13, wy + 13, fill="#0e1218", outline="#2a3140")
        c.create_polygon(wx + 8, wy - 9, wx + 1, wy - 1, wx + 4, wy - 1, wx - 6, wy + 9, wx - 2, wy + 1, wx - 4, wy + 1, fill="#6cb8ff", outline="")

    def pv_plate_col(self):
        op = max(0.2, min(1.0, self.num("op_trackmap", 0.6)))
        return mix(UI_BG, "#0b0e13", op)

    def d_map(self, x, y, w, h):
        c, th = self.canvas, self.th
        mmode = self.mode_val("map_mode")
        if mmode == "linear":
            self.d_map_linear(x, y, w, h)
            return
        if mmode == "local":
            self.d_map_local(x, y, w, h)
            return
        rot = self.ROT.index(self.v["map_rot"].get()) if self.v["map_rot"].get() in self.ROT else 0
        mirror = bool(self.v["map_mirror"].get())
        ccx, ccy = x + w / 2, y + h / 2

        def tf(px, py):                                     # поворот и зеркало вокруг центра карты
            dx, dy = px - ccx, py - ccy
            for _ in range(rot):
                dx, dy = -dy, dx
            return ccx + (-dx if mirror else dx), ccy + dy
        pts = []
        real = pv_track(60)
        if real:
            rr_ = max(20, min(w, h) / 2 - 18)
            for px_, py_ in real[1]:
                pts += list(tf(ccx + px_ * rr_, ccy + py_ * rr_))
        else:
            for i in range(60):
                a = 2 * math.pi * i / 60
                pts += list(tf(ccx + 50 * math.cos(a) + 14 * math.cos(2 * a + .7), ccy + 38 * math.sin(a) + 12 * math.sin(2 * a)))
        style = self.mode_val("map_style")
        blk, white = style == "black", style == "white"
        sec_on = bool(self.v["map_sectors"].get())
        nums = bool(self.v["map_nums"].get())
        cols = ("#ffd400", "#3da9ff", "#ff5ad1")
        if self.v["map_bg"].get():                                            # подложка только внутри нарисованной карты
            c.create_polygon(*pts, fill=self.pv_plate_col(), outline="", smooth=True)
        tw = max(6.0, min(w, h) * 0.055)                                       # лента трассы, как в оверлее
        if white:
            tw *= .85
        ew = 5 if blk else 3
        closed = pts + pts[:2]
        kw = dict(smooth=True, capstyle="round", joinstyle="round")
        if sec_on and not (blk or white):
            for j, (i0, i1) in enumerate(((0, 20), (20, 40), (40, 60))):
                seg = pts[i0 * 2:i1 * 2 + 2] if j < 2 else pts[i0 * 2:] + pts[:2]
                c.create_line(*seg, fill=cols[j], width=tw + ew, **kw)
        else:
            c.create_line(*closed, fill="#1b1d22" if white else "#f2f4f8", width=tw + ew, **kw)
        c.create_line(*closed, fill="#ffffff" if white else "#050607" if blk else "#1b1d22", width=tw, **kw)
        self.pv_yellow_zone(pts[100:108], tw, smooth=True)

        def tang(idx):
            ax_, ay_ = pts[((idx - 1) % 60) * 2], pts[((idx - 1) % 60) * 2 + 1]
            bx_, by_ = pts[((idx + 1) % 60) * 2], pts[((idx + 1) % 60) * 2 + 1]
            dn_ = math.hypot(bx_ - ax_, by_ - ay_) or 1.0
            return (bx_ - ax_) / dn_, (by_ - ay_) / dn_
        half = tw / 2 + 3.5
        if sec_on:
            for j, idx in enumerate((20, 40)):
                px, py = pts[idx * 2], pts[idx * 2 + 1]
                ux_, uy_ = tang(idx)
                c.create_line(px + uy_ * half, py - ux_ * half, px - uy_ * half, py + ux_ * half, fill=cols[j + 1], width=2, capstyle="round")
                c.create_text(px - uy_ * (half + 7), py + ux_ * (half + 7), text=f"S{j + 2}", fill=cols[j + 1], font=self.f_t)
        px, py = pts[0], pts[1]                                              # двойная линия старта/финиша
        ux_, uy_ = tang(0)
        for off in (-1.8, 1.8):
            qx, qy = px + ux_ * off, py + uy_ * off
            c.create_line(qx + uy_ * half, qy - ux_ * half, qx - uy_ * half, qy + ux_ * half, fill="#05070a" if white else "#ffffff", width=1.5)

        def outward(idx, dist):                                # точка снаружи от трассы в вершине idx
            px, py = pts[idx * 2], pts[idx * 2 + 1]
            dx, dy = px - ccx, py - ccy
            n_ = math.hypot(dx, dy) or 1.0
            return px + dx / n_ * dist, py + dy / n_ * dist
        if self.v["map_turns"].get():                          # номера поворотов
            for num_, idx in enumerate((6, 14, 24, 32, 42, 52), 1):
                tx_, ty_ = outward(idx, tw / 2 + 7)
                c.create_text(tx_, ty_, text=str(num_), fill="#ffffff", font=self.f_t)
        r, rp = self.pv_sizes(nums)
        one = bool(self.v["map_one_color"].get())
        for idx, col, pl in ((10, "#ff4d4d", 1), (24, "#2fd27e", 3), (44, "#3a8dff", 5)):
            if one or blk:
                col = "#ffffff"
            self.pv_car(pts[idx * 2], pts[idx * 2 + 1], r, col, pl, nums, blk=blk, white=white)
        self.pv_car(pts[60], pts[61], rp, "#ffffff", 2, nums, player=True, blk=blk)
        if self.v["map_wind"].get():
            self.pv_wind(x, y, w)

    def pv_yellow_zone(self, points, width, smooth=False):
        for color, extra in (("#382b13", 6), ("#ffca3a", 3)):
            self.canvas.create_line(*points, fill=color, width=width + extra, smooth=smooth,
                                    capstyle="round", joinstyle="round")

    def d_map_linear(self, x, y, w, h):
        c = self.canvas
        cols = ("#ffd400", "#3da9ff", "#ff5ad1")
        style = self.mode_val("map_style")
        white = style == "white"
        sectors = self.v["map_sectors"].get()
        x0, x1, by = x + 12, x + w - 12, y + 22
        bh = 4 if white else 5
        c.create_rectangle(x0 - 1, by - 1, x1 + 1, by + bh + 1, fill="#1b1d22" if white else "#f2f4f8", outline="")
        for j, (a, b) in enumerate(((0, .31), (.31, .67), (.67, 1))):
            col = "#ffffff" if white else cols[j] if sectors else "#1b1d22"
            c.create_rectangle(x0 + (x1 - x0) * a, by, x0 + (x1 - x0) * b, by + bh, fill=col, outline="")
            if sectors:
                c.create_text(x0 + (x1 - x0) * (a + b) / 2, by - 8, text=f"S{j + 1}", fill=cols[j], font=self.f_t)
                if white and j:
                    xx = x0 + (x1 - x0) * a
                    c.create_line(xx, by - 2, xx, by + 7, fill=cols[j], width=2)
        mid = by + bh / 2
        self.pv_yellow_zone((x0 + (x1 - x0) * .71, mid, x0 + (x1 - x0) * .76, mid), bh)
        for xx in (x0, x1):
            c.create_rectangle(xx - 1, by - 4, xx + 1, by + 9, fill="#05070a" if white else "#ffffff", outline="")
        nums = bool(self.v["map_nums"].get())
        blk = style == "black"
        r, rp = self.pv_sizes(nums)
        for ln, items in enumerate((((.40, 1, "#ff4d4d"), (.43, 2, "#ff4d4d")), ((.55, 5, "#3a8dff"), (.30, 6, "#3a8dff")),
                                    ((.50, 4, "#2fd27e"), (.80, 7, "#2fd27e")))):
            yy = by + 24 + ln * 22
            c.create_line(x0, yy, x1, yy, fill="#232a36", dash=(2, 4))
            for f, pl, col in items:
                self.pv_car(x0 + (x1 - x0) * f, yy, r, "#ffffff" if self.v["map_one_color"].get() else col, pl, nums, blk=blk, white=white)
        px = x0 + (x1 - x0) * 0.5
        c.create_line(px, by + 8, px, by + 92, fill="#22c55e")
        self.pv_car(px, by + 66, rp, "#ffffff", 3, nums, player=True, blk=blk)

    def d_map_local(self, x, y, w, h):
        c = self.canvas
        cx, cy = x + w / 2, y + h / 2
        r = min(w, h) / 2 - 8
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=self.pv_plate_col() if self.v["map_bg"].get() else "", outline="#2a3140", width=1)
        pts = [cx - 4, cy + r - 4, cx - 2, cy + r * .5, cx, cy, cx + r * .2, cy - r * .35, cx + r * .55, cy - r * .55, cx + r * .8, cy - r * .5]
        style = self.mode_val("map_style")
        blk, white = style == "black", style == "white"
        tw = max(6.0, min(w, h) * 0.055)
        if white:
            tw *= .85
        kw = dict(smooth=True, capstyle="round", joinstyle="round")
        sec_on = bool(self.v["map_sectors"].get())
        edge = "#1b1d22" if white else "#f2f4f8" if (blk or not sec_on) else "#ffd400"
        c.create_line(*pts, fill=edge, width=tw + (5 if blk else 3), **kw)
        c.create_line(*pts, fill="#ffffff" if white else "#050607" if blk else "#1b1d22", width=tw, **kw)
        self.pv_yellow_zone(pts[-4:], tw)
        if sec_on:
            half = tw / 2 + 3.5
            px, py = cx + r * .2, cy - r * .35
            c.create_line(px - half * .7, py - half * .7, px + half * .7, py + half * .7, fill="#3da9ff", width=2, capstyle="round")
        nums = bool(self.v["map_nums"].get())
        rr, rp = self.pv_sizes(nums)
        for px, py, col, pl in ((cx + r * .55, cy - r * .55, "#ff4d4d", 2), (cx - 3, cy + r * .62, "#2fd27e", 4)):
            self.pv_car(px, py, rr, "#ffffff" if (blk or self.v["map_one_color"].get()) else col, pl, nums, blk=blk, white=white)
        self.pv_car(cx, cy, rp, "#ffffff", 3, nums, player=True, blk=blk)
        if self.v["map_headup"].get():
            c.create_polygon(cx, cy - rp - 11, cx - 4, cy - rp - 4, cx + 4, cy - rp - 4, fill="#22c55e", outline="")
        if self.v["map_wind"].get():
            self.pv_wind(x, y, w)

    def delta_th_h(self):
        n = any(self.v[k].get() for k in ("delta_show_session", "delta_show_mine", "delta_show_pred"))
        t = self.mode_val("delta_theme")
        return 100 if t == "ring" else (74 if n else 34)

    def d_delta_theme(self, x, y, w, h, t):
        c = self.canvas
        G, R, D = "#24e84e", "#ff4a40", "#060708"
        names = [(k, n) for k, n in (("delta_show_session", "ЛУЧШИЙ СЕССИИ"), ("delta_show_mine", "МОЙ ЛУЧШИЙ"), ("delta_show_pred", "ПРОГНОЗ")) if self.v[k].get()]
        def cards(x0, y0, ww, hh):
            if not names:
                return
            gap = 4
            cw = (ww - gap * (len(names) - 1)) / len(names)
            for i, (k, n) in enumerate(names):
                cx = x0 + i * (cw + gap)
                c.create_rectangle(cx, y0, cx + cw, y0 + hh, fill=D, outline="")
                c.create_text(cx + cw / 2, y0 + hh * 0.38, text="01:38.12", fill=G if k.endswith("pred") else "#fff", font=self.f_t)
                c.create_text(cx + cw / 2, y0 + hh * 0.75, text=n, fill="#aab", font=("Segoe UI", 5, "bold"))
        if t == "ring":
            d = min(h - 4, 92)
            x0, y0 = x + 4, y + 2
            c.create_oval(x0, y0, x0 + d, y0 + d, fill=D, outline="")
            c.create_arc(x0 + 6, y0 + 6, x0 + d - 6, y0 + d - 6, start=0, extent=359.9, style="arc", outline="#2a2d31", width=7)
            c.create_arc(x0 + 6, y0 + 6, x0 + d - 6, y0 + d - 6, start=90, extent=95, style="arc", outline=G, width=7)
            c.create_rectangle(x0 + d * .15, y0 + d * .38, x0 + d * .85, y0 + d * .66, fill="#000", outline="")
            c.create_text(x0 + d / 2, y0 + d / 2 + 2, text="-0.85", fill=G, font=self.f_b)
            if names:
                ch = 50
                cards(x0 + d + 6, y0 + (d - ch) / 2, w - d - 14, ch)
            return
        top = 16 if t in ("tick", "pill") else 0
        bh = {"wide": 24, "pill": 8, "tick": 6, "segments": 24, "chevrons": 24}[t]
        bx0, bx1 = x + 6, x + w - 6
        y0 = y + 4 + top
        cy = y0 + bh / 2
        mid = (bx0 + bx1) / 2
        if t in ("wide", "segments", "chevrons"):
            c.create_rectangle(bx0, y0, bx1, y0 + bh, fill=D, outline="")
        elif t == "tick":
            c.create_rectangle(bx0, y0, bx1, y0 + bh, fill=D, outline="")
        else:
            c.create_line(bx0, cy, bx1, cy, fill="#101214", width=8, capstyle="round")
        if t == "wide":
            c.create_rectangle(mid, y0 + 5, mid + 50, y0 + bh - 5, fill=G, outline="")
            c.create_text(bx1 - 4, cy, text="-0.85", fill=G, anchor="e", font=self.f_s)
        elif t == "segments":
            for i in range(30):
                xx = bx0 + 6 + (bx1 - bx0 - 50) * i / 29
                c.create_line(xx, y0 + 5, xx, y0 + bh - 5, fill=G if 10 <= i <= 17 else "#3a3d42", width=2)
            c.create_text(bx1 - 4, cy, text="-0.85", fill=G, anchor="e", font=self.f_s)
        elif t == "chevrons":
            for i in range(4):
                xx = mid + 8 + i * 12
                c.create_line(xx, cy - 6, xx + 6, cy, xx, cy + 6, fill=G, width=2)
            c.create_text(mid - 10, cy, text="-0.85", fill=G, anchor="e", font=self.f_s)
        elif t == "tick":
            c.create_line(mid, cy, mid + 50, cy, fill=G, width=3)
            c.create_rectangle(mid - 22, y + 2, mid + 22, y + 15, fill=D, outline="")
            c.create_text(mid, y + 8, text="-0.85", fill=G, font=self.f_s)
        else:
            c.create_rectangle(mid + 24, y + 2, mid + 66, y + 16, fill=G, outline="")
            c.create_text(mid + 45, y + 9, text="-0.85", fill="#04210b", font=self.f_s)
            c.create_oval(mid + 45 - 3, cy - 3, mid + 45 + 3, cy + 3, fill=G, outline="")
        cards(bx0, y0 + bh + 6, bx1 - bx0, 36)

    def d_delta(self, x, y, w, h):
        c, th = self.canvas, self.th
        if self.mode_val("delta_theme") not in ("full", "bar", "sectors"):
            return self.d_delta_theme(x, y, w, h, self.mode_val("delta_theme"))
        self.panel(x, y, w, h)
        lv = getattr(self, "live", None) or {}
        dv = lv["delta"] if isinstance(lv.get("delta"), (int, float)) else math.sin(self.at() * 1.3) * 0.8
        dcol = "#2ee26d" if dv <= 0 else "#ff5a4f"
        dtxt = f"{dv:+.2f}"
        dfrac = min(1.0, abs(dv) / 1.0)
        def dbar(bx0, bx1, by, hh):
            m_ = (bx0 + bx1) / 2
            c.create_rectangle(bx0, by, bx1, by + hh, fill="#262d38", outline="")
            if dv <= 0:
                c.create_rectangle(m_ - (m_ - bx0) * dfrac, by, m_, by + hh, fill=dcol, outline="")
            else:
                c.create_rectangle(m_, by, m_ + (bx1 - m_) * dfrac, by + hh, fill=dcol, outline="")
            c.create_line(m_, by - 2, m_, by + hh + 2, fill=th["text"], width=2)
        if self.mode_val("delta_theme") == "sectors":
            self.mark(c, x + 6, y + 6, x + 9, y + 18)
            c.create_text(x + 14, y + 12, text="ДЕЛЬТА", fill=th["text"], anchor="w", font=self.f_t)
            c.create_text(x + w - 8, y + 12, text="к лучшему", fill=th["dim"], anchor="e", font=self.f_t)
            c.create_text(x + 10, y + 30, text="КРУГ", fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + 10, y + 46, text="1:41.37", fill=th["text"], anchor="w", font=self.f_b)
            c.create_text(x + w - 8, y + 30, text="ПРОГНОЗ", fill=th["dim"], anchor="e", font=self.f_t)
            c.create_text(x + w - 8, y + 46, text="1:40.55", fill=th["text"], anchor="e", font=self.f_s)
            cell = (w - 20) / 3
            for i, (v, dd) in enumerate((("28.900", "-0.200"), ("31.800", "-0.100"), ("29.100", "+0.100"))):
                mx = x + 10 + i * cell + cell / 2
                c.create_text(mx, y + 70, text="S%d" % (i + 1), fill=th["dim"], font=self.f_t)
                c.create_text(mx, y + 84, text=v, fill=th["text"], font=self.f_t)
                c.create_text(mx, y + 99, text=dd, fill="#2ee26d" if dd[0] == "-" else "#ff5a4f", font=self.f_s)
            if self.v["delta_sec_bar"].get():
                c.create_text(x + w / 2, y + 122, text=dtxt, fill=dcol, font=self.f_s)
                dbar(x + 10, x + w - 10, y + 134, 7)
            return
        if self.mode_val("delta_theme") == "bar":
            c.create_text(x + 10, y + h / 2, text=dtxt, fill=dcol, anchor="w", font=self.f_s)
            dbar(x + 52, x + w - 10, y + h / 2 - 4, 8)
            return
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="ДЕЛЬТА", fill=th["text"], anchor="w", font=self.f_t)
        c.create_text(x + w - 8, y + 12, text="к лучшему" if self.mode_val("delta_ref") == "best" else "к прошлому", fill=th["dim"], anchor="e", font=self.f_t)
        c.create_text(x + w / 2, y + 40, text=dtxt, fill=dcol, font=self.f_b)
        bx0, bx1, by = x + 10, x + w - 10, y + 60
        dbar(bx0, bx1, by, 7)
        pts = []
        for i in range(30):
            pts += [bx0 + (bx1 - bx0) * i / 29, y + 86 - math.sin(i / 4.0 - self.at() * 1.5) * 8]
        c.create_line(*pts, fill=dcol, width=2)
        c.create_text(x + 10, y + h - 8, text="эталон 1:41.230", fill=th["dim"], anchor="w", font=self.f_t)

    def d_alerts(self, x, y, w, h):
        c, th = self.canvas, self.th
        for i, (bg, fg, tx) in enumerate((("#c62828", "#ffffff", "ШТРАФ  (1)"), ("#c62828", "#ffffff", "ПИТ-СТОП: ТОПЛИВА МЕНЬШЕ КРУГА"), ("#1e5aa8", "#ffffff", "ПОСЛЕДНИЙ КРУГ"))):
            hh = (h - 8) / 3
            yy = y + i * (hh + 4)
            self.panel(x, yy, w, hh, fill=bg, r=6)
            c.create_text(x + w / 2, yy + hh / 2, text=tx, fill=fg, font=self.f_s)

    def d_tyres(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        view = self.mode_val("tyres_view")
        if view == "zones":
            self.mark(c, x + 6, y + 6, x + 9, y + 18)
            c.create_text(x + 14, y + 12, text=tr("ТЕМПЕРАТУРА И ОСТАТОК"), fill=th["text"], anchor="w", font=self.f_t)
            sample = [{"temps": temps, "wear": wear} for temps, wear in (
                ((82, 88, 94), 1.0), ((97, 91, 87), .75), ((87, 94, 102), .48), ((104, 96, 91), .23))]
            labels = ("FL", "FR", "RL", "RR") if LANG == "en" else ("ПЛ", "ПП", "ЗЛ", "ЗП")
            draw_tyre_zones(c, x + 12, y + 25, w - 24, h - 29, sample, self.f_t, th["text"], labels)
            return
        if view == "wear":
            self.mark(c, x + 6, y + 6, x + 9, y + 18)
            c.create_text(x + 14, y + 12, text="ИЗНОС ШИН", fill=th["text"], anchor="w", font=self.f_t)
            c.create_text(x + w - 8, y + 12, text="M/M", fill=th["dim"], anchor="e", font=self.f_t)
            cell = (w - 24) / 2
            for i, (rem, lap, lc) in enumerate(((94.4, "1.6", "#ff5a4f"), (93.2, "0.8", "#2ee26d"), (92.2, "1.2", "#ffc107"), (91.2, "1.1", "#ffc107"))):
                x0 = x + 8 + (i % 2) * (cell + 8)
                cy = y + 36 + (i // 2) * 28
                c.create_text(x0, cy, text=f"{rem:.1f}", fill="#2ee26d", anchor="w", font=self.f_s)
                bx0, bx1 = x0 + 34, x0 + cell - 38
                c.create_rectangle(bx0, cy - 5, bx1, cy + 5, fill="#262d38", outline="")
                c.create_rectangle(bx0, cy - 5, bx0 + (bx1 - bx0) * rem / 100, cy + 5, fill="#2ee26d", outline="")
                c.create_rectangle(x0 + cell - 34, cy - 4, x0 + cell - 26, cy + 4, fill=lc, outline="")
                c.create_text(x0 + cell - 22, cy, text=lap, fill=th["text"], anchor="w", font=self.f_t)
            c.create_text(x + w - 8, y + h - 8, text="остаток % и износ за круг", fill=th["dim"], anchor="e", font=self.f_t)
            return
        if view == "compact":
            self.mark(c, x + 6, y + 6, x + 9, y + 18)
            c.create_text(x + 14, y + 12, text="ШИНЫ", fill=th["text"], anchor="w", font=self.f_t)
            c.create_text(x + w - 8, y + 12, text="M/M", fill=th["dim"], anchor="e", font=self.f_t)
            tw, thh = (w - 24) * 0.40, (h - 40) / 2
            c.create_rectangle(x + w / 2 - tw * 0.3, y + 34, x + w / 2 + tw * 0.3, y + 34 + 2 * thh, fill="#161d27", outline=th["border"] if "border" in th else "#2a3340")
            for i, (t, wear, pr, br) in enumerate(((92, .93, "1.68", 498), (96, .91, "1.71", 509), (88, .92, "1.73", 668), (101, .9, "1.75", 829))):
                x0 = x + 8 if i % 2 == 0 else x + w - 8 - tw
                y0 = y + 30 + (i // 2) * (thh + 6)
                col = "#2ee26d" if t < 105 else "#ffc107"
                c.create_rectangle(x0, y0, x0 + tw, y0 + thh, fill="#0e131a", outline=col, width=2)
                c.create_rectangle(x0 + 4, y0 + 4, x0 + 7, y0 + thh - 4, fill="#262d38", outline="")
                c.create_rectangle(x0 + 4, y0 + thh - 4 - (thh - 8) * wear, x0 + 7, y0 + thh - 4, fill="#2ee26d", outline="")
                cx = x0 + tw / 2 + 3
                c.create_text(cx, y0 + thh * 0.22, text=f"{t}°", fill=col, font=self.f_s)
                c.create_text(cx, y0 + thh * 0.48, text=pr, fill=th["text"], font=self.f_t)
                c.create_text(cx, y0 + thh * 0.68, text=f"{wear * 100:.0f}%", fill="#2ee26d", font=self.f_t)
                c.create_text(cx, y0 + thh * 0.86, text=f"т{br}", fill=th["dim"], font=self.f_t)
            return
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="ШИНЫ И ТОРМОЗА", fill=th["text"], anchor="w", font=self.f_t)
        c.create_text(x + w - 8, y + 12, text="M/M", fill=th["dim"], anchor="e", font=self.f_t)
        for i, (t, wear, br) in enumerate(((92, .93, 498), (96, .91, 509), (88, .92, 668), (101, .9, 829))):
            cx0 = x + 8 + (i % 2) * (w / 2 - 4)
            cy0 = y + 34 + (i // 2) * 60
            col = "#2ee26d" if t < 105 else "#ffc107"
            c.create_text(cx0, cy0, text=f"{t}°", fill=col, anchor="w", font=self.f_b)
            c.create_text(cx0 + w / 2 - 14, cy0, text="1.68 бар", fill=th["text"], anchor="e", font=self.f_t)
            c.create_rectangle(cx0, cy0 + 14, cx0 + w / 2 - 14, cy0 + 19, fill="#262d38", outline="")
            c.create_rectangle(cx0, cy0 + 14, cx0 + (w / 2 - 14) * wear, cy0 + 19, fill="#2ee26d", outline="")
            c.create_text(cx0, cy0 + 28, text=f"тормоз {br}°", fill=th["dim"], anchor="w", font=self.f_t)

    def d_pitplan(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="ПИТ-СТОП И СТИНТ", fill=th["text"], anchor="w", font=self.f_t)
        rows = [("Стинт", "42:10 • 18 кр."), ("Темп, последние 5 кр.", "1:42.318"), ("Лучший круг стинта", "1:41.870"),
                ("Топлива хватит на", "6.2 кр."), ("Заезд в боксы", "через 4 кр."), ("Последний стоп", "48.2 с"),
                ("За рулём ZINOVIEV", "1:42:10")]
        for i, (a, b) in enumerate(rows):
            yy = y + 32 + i * 18
            c.create_text(x + 10, yy, text=a, fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + w - 10, yy, text=b, fill=th["accent"] if i == 4 else th["text"], anchor="e", font=self.f_t)

    def d_engine(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        view = self.mode_val("engine_view")
        wc = lambda p: "#2ee26d" if p > 0.5 else "#ffc107" if p > 0.25 else "#ff3b30"
        wear = (0.95, 0.94, 0.93, 0.92)
        if view == "compact":
            mid = y + h / 2
            c.create_text(x + 10, mid, text="В", fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + 22, mid, text="93°", fill="#2ee26d", anchor="w", font=self.f_s)
            c.create_text(x + 62, mid, text="М", fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + 74, mid, text="111°", fill="#2ee26d", anchor="w", font=self.f_s)
            c.create_text(x + 122, mid, text="31.4 л  3.69/кр  ~8 кр", fill=th["text"], anchor="w", font=self.f_t)
            c.create_text(x + 262, mid, text="ШИНЫ", fill=th["dim"], anchor="w", font=self.f_t)
            for i, v in enumerate(wear):
                c.create_text(x + 300 + i * 14, mid, text=f"{v * 100:.0f}", fill=wc(v), anchor="w", font=self.f_t)
            return
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="ДВИГАТЕЛЬ" if view == "gauges" else "ДВИГАТЕЛЬ И РАСХОД", fill=th["text"], anchor="w", font=self.f_t)
        if view == "gauges":
            for cx, val, name, fr in ((x + w * 0.27, "93°", "ВОДА", 0.55), (x + w * 0.73, "111°", "МАСЛО", 0.65)):
                r = 30
                c.create_arc(cx - r, y + 62 - r, cx + r, y + 62 + r, start=-45, extent=270, style="arc", outline="#262d38", width=6)
                c.create_arc(cx - r, y + 62 - r, cx + r, y + 62 + r, start=225, extent=-270 * fr, style="arc", outline="#2ee26d", width=6)
                c.create_text(cx, y + 60, text=val, fill="#2ee26d", font=self.f_s)
                c.create_text(cx, y + 80, text=name, fill=th["dim"], font=self.f_t)
            c.create_text(x + 10, y + 114, text="31.4 л", fill=th["text"], anchor="w", font=self.f_s)
            c.create_text(x + w - 10, y + 114, text="3.69 л/кр  ~8 кр", fill=th["dim"], anchor="e", font=self.f_t)
            top = y + 134
        else:
            for i, (nm, val, fr) in enumerate((("ВОДА", "93°", 0.55), ("МАСЛО", "111°", 0.65))):
                yy = y + 34 + i * 22
                c.create_text(x + 10, yy, text=nm, fill=th["dim"], anchor="w", font=self.f_t)
                c.create_rectangle(x + 56, yy - 4, x + w - 46, yy + 4, fill="#262d38", outline="")
                c.create_rectangle(x + 56, yy - 4, x + 56 + (w - 102) * fr, yy + 4, fill="#2ee26d", outline="")
                c.create_text(x + w - 10, yy, text=val, fill="#2ee26d", anchor="e", font=self.f_s)
            c.create_text(x + 10, y + 86, text="ТОПЛИВО", fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + w - 10, y + 86, text="31.4 л", fill=th["text"], anchor="e", font=self.f_s)
            c.create_text(x + 10, y + 102, text="расход 3.69 л/кр  •  хватит на 8.5 кр.", fill=th["text"], anchor="w", font=self.f_t)
            c.create_text(x + 10, y + 128, text="ОСТАТОК РЕЗИНЫ", fill=th["dim"], anchor="w", font=self.f_t)
            top = y + 146
        cell = (w - 28) / 2
        for i, v in enumerate(wear):
            bx = x + 10 + (i % 2) * (cell + 8)
            by = top + 8 + (i // 2) * 20
            c.create_text(bx, by, text=f"{v * 100:.1f}", fill=wc(v), anchor="w", font=self.f_t)
            c.create_rectangle(bx + 30, by - 3, bx + cell, by + 3, fill="#262d38", outline="")
            c.create_rectangle(bx + 30, by - 3, bx + 30 + (cell - 30) * v, by + 3, fill=wc(v), outline="")

    def d_gaps(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="СОПЕРНИКИ", fill=th["text"], anchor="w", font=self.f_t)
        c.create_text(x + w - 8, y + 12, text="P4/9", fill=th["dim"], anchor="e", font=self.f_t)
        for i, (t, name, g, tr_, col) in enumerate((("ВПЕРЕДИ", "#12 LYNN", "+2.4", "▼ 0.35 с/кр.  догоните через ~7 кр.", "#2ee26d"),
                                                     ("ПОЗАДИ", "#92 LIETZ", "+1.1", "▼ 0.20 с/кр.  догонит через ~5 кр.", "#ff5a4f"))):
            yy = y + 34 + i * 46
            c.create_text(x + 10, yy, text=t, fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + 10, yy + 14, text=name, fill=th["text"], anchor="w", font=self.f_s)
            c.create_text(x + w - 10, yy + 12, text=g, fill=th["text"], anchor="e", font=self.f_b)
            c.create_text(x + 10, yy + 30, text=tr_, fill=col, anchor="w", font=self.f_t)

    def speedo_size(self):
        return {"arc": (170, 170), "dial": (170, 170), "tacho": (170, 170), "led": (260, 70),
                "digital": (170, 100), "minimal": (110, 48)}.get(self.mode_val("speedo_view"), (170, 170))

    def d_speedo(self, x, y, w, h):
        c, th = self.canvas, self.th
        v = self.mode_val("speedo_view")
        acc = th.get("accent", "#f2b705")
        G, R_, D = "#2ee26d", "#ff3b30", "#b3b8bf"
        INK, INK2, AMB = "#17191c", "#4b5157", "#a86b00"
        LB = "#dde0e4"
        if self.mode_val("theme_mode") == "dark" and v not in ("dial", "tacho"):      # как в оверлее: тёмная тема красит дугу, ленту и цифры
            INK, INK2, AMB, D, LB = th["text"], th["dim"], acc, mix(th["border"], th["background"], 0.2), th["background"]
        if v != "minimal":
            self.panel(x, y, w, h, fill=LB)
        cx, cy = x + w / 2, y + h / 2
        rv, gr, sp = self.rev()
        def pt(r, a):
            return cx + r * math.cos(math.radians(a)), cy - r * math.sin(math.radians(a))
        if v == "arc":
            r = w * 0.43
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=225, extent=-270, style="arc", outline=D, width=9)
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=225, extent=-270 * rv, style="arc", outline=G if rv < 0.9 else R_, width=9)
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=35, extent=-0, style="arc", outline=R_, width=9)
            r2 = r - 13
            c.create_arc(cx - r2, cy - r2, cx + r2, cy + r2, start=245, extent=-80, style="arc", outline=G, width=4)
            c.create_arc(cx - r2, cy - r2, cx + r2, cy + r2, start=295, extent=30, style="arc", outline=R_, width=4)
            c.create_text(cx, cy - h * 0.2, text=str(gr), fill=INK, font=self.f_b)
            c.create_text(cx, cy + h * 0.05, text=str(sp), fill=INK, font=self.f_s)
            c.create_text(cx, cy + h * 0.18, text="KPH", fill=INK2, font=self.f_t)
        elif v in ("dial", "tacho"):
            r = w * 0.46
            for k, col in enumerate(("#5d6065", "#8e9298", "#c8cbd0", "#9a9ea4", "#6f7378")):      # ободок
                rr = r * (1.0 - k * 0.012)
                c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=col, outline="")
            for k in range(10):                                                                   # светлая панель
                rr = r * 0.94 * (1.0 - k / 9 * 0.55)
                c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=mix("#b7babf", "#e9ebed", k / 9), outline="")
            ink, ink2, ndl = "#17191c", "#4b5157", "#e5281d"
            n = 12 if v == "dial" else 9
            for i in range(n + 1):
                a = 225 - 270 * i / n
                x0, y0 = pt(r * 0.78, a)
                x1, y1 = pt(r * 0.88, a)
                c.create_line(x0, y0, x1, y1, fill=ink, width=2)
                tx, ty = pt(r * 0.62, a)
                c.create_text(tx, ty, text=str(i * 30 if v == "dial" else i), fill=ink, font=self.f_t)
            xa, ya = pt(r * 0.84, 225 - 270 * (sp / 360.0 if v == "dial" else rv))
            if v == "dial":
                self.panel(cx - r * 0.34, cy + r * 0.34, r * 0.68, r * 0.28, fill="#0b0c0e", r=5)
                c.create_text(cx, cy + r * 0.48, text=str(sp), fill="#ffffff", font=self.f_s)
                c.create_text(cx, cy + r * 0.78, text="km/h", fill=ink2, font=self.f_t)
                c.create_line(cx, cy, xa, ya, fill=ndl, width=3, capstyle="round")
                c.create_oval(cx - 6, cy - 6, cx + 6, cy + 6, fill="#050607", outline="#7b8794")
            else:
                c.create_line(cx + (xa - cx) * 0.35, cy + (ya - cy) * 0.35, xa, ya, fill=ndl, width=3, capstyle="round")
                c.create_oval(cx - r * 0.27, cy - r * 0.27, cx + r * 0.27, cy + r * 0.27, fill="#7b8794", outline="")
                c.create_oval(cx - r * 0.22, cy - r * 0.22, cx + r * 0.22, cy + r * 0.22, fill="#050607", outline="")
                c.create_text(cx, cy, text=str(gr), fill="#ffffff", font=self.f_b)
                c.create_text(cx, cy + r * 0.55, text=str(sp), fill=ink, font=self.f_s)
        elif v == "led":
            n = 22
            lw = (w - 20 - 3 * (n - 1)) / n
            for i in range(n):
                col = G if i < 10 else R_ if i < 17 else "#4a90ff"
                lx = x + 10 + i * (lw + 3)
                c.create_rectangle(lx, y + 8, lx + lw, y + 22, fill=col if i < rv * n else D, outline="")
            c.create_text(x + w * 0.09, y + h * 0.66, text=str(gr), fill=AMB, font=self.f_b)
            c.create_text(x + w * 0.5, y + h * 0.64, text=str(sp), fill=INK, font=self.f_b)
            c.create_text(x + w * 0.5 + 32, y + h * 0.8, text="KPH", fill=INK2, anchor="w", font=self.f_t)
            c.create_rectangle(x + w - 28, y + h * 0.45, x + w - 18, y + h - 8, fill=G, outline="")
            c.create_rectangle(x + w - 14, y + h * 0.8, x + w - 6, y + h - 8, fill=R_, outline="")
            c.create_rectangle(x + 10, y + h - 7, x + w - 10, y + h - 4, fill=D, outline="")
            c.create_rectangle(x + 10, y + h - 7, x + 10 + (w - 20) * 0.55, y + h - 4, fill=acc, outline="")
        elif v == "digital":
            self.panel(x, y, w, h, fill=LB)
            self.canvas.create_rectangle(x + 8, y + 8, x + w * 0.28, y + h * 0.6, fill=acc, outline="")
            c.create_text(x + w * 0.14 + 4, y + h * 0.34, text=str(gr), fill="#111", font=self.f_b)
            c.create_text(x + w - 10, y + h * 0.3, text=str(sp), fill=INK, anchor="e", font=self.f_b)
            c.create_text(x + w - 10, y + h * 0.52, text="KPH", fill=INK2, anchor="e", font=self.f_t)
            c.create_rectangle(x + 8, y + h * 0.72, x + w - 8, y + h * 0.8, fill=D, outline="")
            c.create_rectangle(x + 8, y + h * 0.72, x + 8 + (w - 16) * rv, y + h * 0.8, fill=acc, outline="")
            c.create_rectangle(x + 8, y + h * 0.86, x + w * 0.8, y + h * 0.9, fill=G, outline="")
            c.create_rectangle(x + 8, y + h * 0.92, x + w * 0.3, y + h * 0.96, fill=R_, outline="")
        else:
            self.panel(x, y, w, h, fill=LB)
            c.create_text(x + w * 0.16, cy, text=str(gr), fill=AMB, font=self.f_b)
            c.create_text(x + w * 0.72, cy - 4, text=str(sp), fill=INK, anchor="e", font=self.f_b)
            c.create_text(x + w * 0.76, cy + 8, text="KPH", fill=INK2, anchor="w", font=self.f_t)

    def laplog_size(self, cp=False):
        n = max(1, min(12, int(self.num("laplog_count", 5))))
        show_record = self.v["laplog_record"].get()
        show_best = self.v["laplog_best"].get()
        footer = 18 if show_record else 0
        if cp:                                                  # общий предпросмотр: три строки крупным планом, без температуры
            return (int(28 + (15 + (9.5 if self.v["laplog_delta"].get() else 0)) * 13), 66 + min(n, 3) * 34 + (34 if show_best else 8) + footer)
        cols = 5.5 + 9.5 + (9.5 if self.v["laplog_delta"].get() else 0) + (8.5 if self.v["laplog_temp"].get() else 0)
        return (int(28 + cols * 7.2), 52 + n * 21 + (28 if show_best else 10 if show_record else 6) + footer)

    def d_laplog_compact(self, x, y, w, h):
        self.d_laplog(x, y, w, h, cp=True)

    def d_laplog(self, x, y, w, h, cp=False):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        self.mark(c, x + 6, y + 8, x + 9, y + 24)
        scale = self._pk
        fitted = {}

        def draw_text(px, py, value, fill, font, width, height, anchor="w"):
            # Canvas.scale moves the anchor, while fonts are already in screen pixels.
            width, height = width * scale - 4, height * scale - 2
            key = (value, str(font), width, height)
            if key not in fitted:
                actual = font.actual()
                size = actual["size"]
                if font.measure(value) > width or font.metrics("linespace") > height:
                    size = max(1, round(float(c.winfo_fpixels(f"{size}p")))) if size > 0 else -size
                    probe = font.copy()
                    while size > 1:
                        size -= 1
                        probe.configure(size=-size)
                        if probe.measure(value) <= width and probe.metrics("linespace") <= height:
                            break
                    size = -size
                fitted[key] = (actual["family"], size, actual["weight"])
            c.create_text(px, py, text=value, fill=fill, anchor=anchor, font=fitted[key])

        draw_text(x + 16, y + 16, "ЖУРНАЛ КРУГОВ", th["text"], self.f_b, w - 24, 24)
        n = max(1, min(12 if not cp else 3, int(self.num("laplog_count", 5))))
        show_d, show_t, show_b = self.v["laplog_delta"].get(), self.v["laplog_temp"].get() and not cp, self.v["laplog_best"].get()
        cols = [("n", "КРУГ", 5.5), ("t", "ВРЕМЯ", 9.5)] + ([("d", "ДЕЛЬТА", 9.5)] if show_d else []) + ([("tmp", "ТРАССА", 8.5)] if show_t else [])
        u = 13.0 if cp else 7.2
        xs, cx = {}, x + 14
        for k, title, cw_ in cols:
            xs[k] = (cx, cx + cw_ * u)
            draw_text(cx + 4 if k == "n" else cx + cw_ * u - 6, y + (48 if cp else 42), title, th["accent"], self.f_t, cw_ * u - 10, 20, "w" if k == "n" else "e")
            cx += cw_ * u
        rows = [(20 - n + i, 136.9 + (0.2, 0.55, -0.15, 0.3, 0.45, -0.1, 0.25, 0.6, 0.05, 0.35, 0.4, 0.15)[i % 12]) for i in range(n)]
        base = 136.75
        # «живой» предпросмотр: самый новый круг каждые несколько секунд меняет время
        rows[-1] = (rows[-1][0], rows[-1][1] + 0.4 * math.sin(self.at() * 0.9))
        order = list(range(n))[::-1] if self.v["laplog_newest"].get() else list(range(n))
        by_ref = self.mode_val("laplog_ref") == "best"
        ytop = y + (62 if cp else 52)
        rh_ = 34 if cp else 21
        for i, idx in enumerate(order):
            yy = ytop + i * rh_
            c.create_rectangle(x + 4, yy, x + w - 4, yy + rh_, fill=mix(th["background"], "#ffffff", 0.045 if i % 2 == 0 else 0.02), outline="")
            lap, t = rows[idx]
            ref = (min(r[1] for r in rows[:idx]) if idx else None) if by_ref else (rows[idx - 1][1] if idx else None)
            d = None if ref is None else t - ref
            mid = yy + rh_ / 2
            for key, value, color, font in (
                ("n", str(lap), th["text"], self.f_b),
                ("t", f"{int(t // 60)}:{t % 60:06.3f}", "#c77dff" if t <= base else th["text"], self.f_b),
                ("d", "—" if d is None else f"{d:+.3f}", th["dim"] if d is None else "#2ee26d" if d < 0 else "#ff5a4f", self.f_b),
                ("tmp", "23.4 °C", th["text"], self.f_t),
            ):
                if key in xs:
                    left, right = xs[key]
                    draw_text(left + 4 if key == "n" else right - 6, mid, value, color, font,
                              right - left - 10, rh_, "w" if key == "n" else "e")
        show_record = self.v["laplog_record"].get()
        if show_b or show_record:
            yb = ytop + n * rh_ + 4
            c.create_line(x + 14, yb, x + w - 14, yb, fill=th["border"])
            time_width = (w - 36) * 0.48
            label_width = w - 36 - time_width
            summaries = []
            if show_b:
                summaries.append(("ЛУЧШИЙ  (круг 11)", f"{int(base // 60)}:{base % 60:06.3f}", "#c77dff"))
            if show_record:
                summaries.append(("РЕКОРД", "2:15.820", th["accent"]))
            for i, (label, value, color) in enumerate(summaries):
                yy = yb + 12 + i * 18
                draw_text(x + 14, yy, label, color, self.f_t, label_width, 18)
                draw_text(x + w - 14, yy, value, color, self.f_b, time_width, 18, "e")

    def d_sesstime(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="RACE 1", fill=th["text"], anchor="w", font=self.f_t)
        c.create_text(x + w / 2, y + h * 0.68, text="1:23:45", fill=th["text"], font=self.f_b)

    def d_micro(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        n = max(5, min(40, int(self.num("micro_n", 20))))
        pad, gap = 10, 2
        bw = (w - 2 * pad - gap * (n - 1)) / n
        top, bot = y + h * 0.30, y + h * 0.82
        done = n * 3 // 5
        cols = {"P": "#b84dff", "G": "#2ee26d", "Y": "#ffd23f"}
        for i in range(n):
            v = ("G", "P", "G", "Y", "Y", "G", "P", "P", "Y", "G")[i % 10]
            col = mix("#2a3140", cols[v], 1.0 if i < done else 0.45)
            x0 = x + pad + i * (bw + gap)
            c.create_rectangle(x0, top, x0 + bw, bot, fill=col, outline="")
        mx = x + pad + done * (bw + gap) + bw / 2
        c.create_polygon(mx - 4, y + 2, mx + 4, y + 2, mx, y + 2 + h * 0.2, fill=th["text"], outline="")

    def d_bestlap(self, x, y, w, h):
        c, th = self.canvas, self.th
        # без подложки: надпись «висит» над картинкой игры; тень вместо плашки
        plate = bool(self.v["bestlap_plate"].get())
        if plate:
            self.panel(x, y, w, h)
        def sh(px, py, text, fill, font, anchor="w"):
            for dx, dy in (() if plate else ((2, 2), (-1, 2), (2, -1), (-1, -1))):
                c.create_text(px + dx, py + dy, text=text, fill="#000000", anchor=anchor, font=font)
            c.create_text(px, py, text=text, fill=fill, anchor=anchor, font=font)
        k = 0.5 + 0.5 * math.sin(self.at() * 0.8)
        t = 98.421 - 0.3 * k
        if not plate:
            c.create_rectangle(x + 1, y + 3, x + 6, y + h - 3, fill="#000000", outline="")
        c.create_rectangle(x + (7 if plate else 2), y + (8 if plate else 4), x + (10 if plate else 5), y + h - (8 if plate else 4), fill="#e53935", outline="")
        sh(x + 14, y + h * 0.14, "ЛУЧШИЙ КРУГ ГОНКИ", th["dim"], self.f_t)
        sh(x + w - 6, y + h * 0.14, f"{t - 98.733:+.3f}", "#2ee26d", self.f_t, "e")
        sh(x + 14, y + h * 0.47, f"{int(t // 60)}:{t - 60 * int(t // 60):06.3f}", "#c77dff", self.f_big)
        sh(x + 14, y + h * 0.82, "#50  A. FUOCO", th["text"], self.f_t)
        sh(x + w - 6, y + h * 0.82, "HYPERCAR · круг 12", th["dim"], self.f_t, "e")

    def d_clock(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="ВРЕМЯ", fill=th["text"], anchor="w", font=self.f_t)
        c.create_text(x + w - 8, y + 12, text=time.strftime("%d.%m"), fill=th["dim"], anchor="e", font=self.f_t)
        c.create_text(x + w / 2, y + h * 0.68, text=time.strftime("%H:%M:%S" if self.v["clock_seconds"].get() else "%H:%M"),
                      fill=th["text"], font=self.f_b)

    def d_fuel(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        self.mark(c, x + 6, y + 6, x + 9, y + 18)
        c.create_text(x + 14, y + 12, text="ТОПЛИВО", fill=th["text"], anchor="w", font=self.f_t)
        try:
            reserve = float(self.v["fuel_reserve"].get())
        except (tk.TclError, ValueError):
            reserve = 0.0
        if reserve:
            c.create_text(x + w - 8, y + 12, text=f"+{reserve:g} кр.", fill=th["dim"], anchor="e", font=self.f_t)
        avg = int(self.num("fuel_avg", 5, int))
        lv = getattr(self, "live", None) or {}
        c.create_text(x + 8, y + 36, text=f"{lv['fuel']:.1f} л" if isinstance(lv.get("fuel"), (int, float)) else "47.3 л",
                      fill=th["text"], anchor="w", font=self.f_b)
        c.create_rectangle(x + 8, y + 52, x + w - 8, y + 58, fill="#262d38", outline="")
        c.create_rectangle(x + 8, y + 52, x + 8 + (w - 16) * 0.55, y + 58, fill="#2ee26d", outline="")
        add = 12 + reserve * 2.8
        for i, (a, b) in enumerate([("2.84 л", "последний круг"), ("2.81 л", f"среднее ({avg} кр.)"), (f"+{add:.0f} л", "добавить")]):
            yy = y + 80 + i * 28
            c.create_text(x + 8, yy, text=a, fill=th["text"] if i < 2 else "#ff5a4f", anchor="w", font=self.f_s)
            c.create_text(x + 8, yy + 12, text=b, fill=th["dim"], anchor="w", font=self.f_t)
        if self.game == "lmu" and self.v["fuel_ve"].get() and h >= 200:
            yv = y + 160
            c.create_line(x + 8, yv - 6, x + w - 8, yv - 6, fill=th["border"])
            c.create_text(x + 8, yv + 4, text="ВИРТ. ЭНЕРГИЯ", fill=th["dim"], anchor="w", font=self.f_t)
            c.create_text(x + 8, yv + 20, text="61.4%", fill=th["text"], anchor="w", font=self.f_s)
            c.create_text(x + w - 8, yv + 20, text="9.8 кр.", fill=th["accent"], anchor="e", font=self.f_s)
            c.create_rectangle(x + 8, yv + 32, x + w - 8, yv + 37, fill="#262d38", outline="")
            c.create_rectangle(x + 8, yv + 32, x + 8 + (w - 16) * 0.61, yv + 37, fill="#2ee26d", outline="")
            c.create_text(x + 8, yv + 50, text="за круг 6.2%", fill=th["dim"], anchor="w", font=self.f_t)

    def d_lights(self, x, y, w, h):
        c = self.canvas
        n = 5
        step = w / n
        k = int(self.at() * 1.5) % 9                     # 0..5 — гаснут по одному красные, 6 — зелёный, 7–8 — пауза
        for i in range(n):
            cx, cy, r = x + step * (i + 0.5), y + h / 2, h * 0.38
            c.create_oval(cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2, fill="#1a1f29", outline="#05070a")
            col = "#2ee26d" if k == 6 else "#ff2a22" if (k < 6 and i < k) else "#2a2f39"
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")

    def d_apps(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h)
        c.create_text(x + 12, y + 14, text=f"{GAMES[self.game]} + оверлей", fill=th["accent"], anchor="w", font=self.f_b)
        items = companions_for(self.game) + [(c["id"], c["name"]) for c in self.app.cfg["custom_apps"]]
        rh = (h - 34) / len(items)
        for i, (key, name) in enumerate(items):
            yy = y + 30 + i * rh
            on = (bool(self.v["app_" + key].get()) and companion_runs(key, self.game)) if key.startswith("c_") is False else self.game in next(
                (c["games"] for c in self.app.cfg["custom_apps"] if c["id"] == key), [])
            found = bool(resolve_app(key, self.app.cfg))
            c.create_rectangle(x + 8, yy, x + w - 8, yy + rh - 4, fill=mix(th["panel"], "#ffffff", 0.05), outline="")
            c.create_oval(x + 16, yy + rh / 2 - 6, x + 28, yy + rh / 2 + 4, fill="#2ee26d" if on else "#4a5260", outline="")
            c.create_text(x + 36, yy + rh / 2 - 2, text=name, fill=th["text"] if on else th["dim"], anchor="w", font=self.f_s)
            c.create_text(x + w - 14, yy + rh / 2 - 2, text=("запустится" if on else ("только для iRacing" if key.startswith("c_") is False and not companion_runs(key, self.game) else "не запускается")) if (found or not on) else "не найдена",
                          fill=th["dim"] if (found or not on) else "#ff5a4f", anchor="e", font=self.f_t)

    def d_limiter(self, x, y, w, h):
        c, th = self.canvas, self.th
        self.panel(x, y, w, h, fill="#0d1015", r=14)
        c.create_oval(x + 10, y + h / 2 - 9, x + 28, y + h / 2 + 9, fill="#2ee26d" if int(self.at() * 2) % 2 == 0 else "#17803f", outline="#17803f", width=2)
        c.create_text(x + 38, y + 12, text="PIT LIMITER", fill=th["dim"], anchor="w", font=self.f_t)
        c.create_text(x + 38, y + h - 12, text="ON", fill="#2ee26d", anchor="w", font=self.f_s)


# ---------------------------------------------------------------------------
# статистика сессий
# ---------------------------------------------------------------------------
STATS_DIR = os.path.join(HERE, "stats")


def fmt_time(t, short=False):
    """72.345 -> 1:12.345 (пусто, если данных нет)."""
    if not isinstance(t, (int, float)) or t <= 0:
        return "—"
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:06.3f}" if m or not short else f"{s:.3f}"


def fmt_num(v, nd=1, suffix=""):
    return "—" if not isinstance(v, (int, float)) else f"{v:.{nd}f}{suffix}"


_SESS_CACHE = {}


def load_sessions():
    """Список сохранённых сессий: [(путь, данные)] от новых к старым."""
    out = []
    try:
        names = [n for n in os.listdir(STATS_DIR) if n.lower().endswith(".json")]
    except OSError:
        return out
    cache, fresh = _SESS_CACHE, {}
    for n in names:
        path = os.path.join(STATS_DIR, n)
        try:
            st = os.stat(path)
        except OSError:
            continue
        stamp = (st.st_mtime, st.st_size)
        hit = cache.get(path)
        if hit and hit[0] == stamp:                      # файл не менялся — не разбираем заново (в гонке 20+ машин файл большой)
            d = hit[1]
        else:
            d = read_json(path)
        fresh[path] = (stamp, d)
        if isinstance(d.get("laps"), list):
            out.append((path, d, st.st_mtime))
    cache.clear()
    cache.update(fresh)
    out.sort(key=lambda x: -x[2])
    return [(p, d) for p, d, _ in out]


def session_title(d):
    game = {"lmu": "LMU", "rf2": "rF2", "iracing": "iRacing"}.get(d.get("game"), str(d.get("game", "")).upper())
    return f"{game} · {d.get('track') or '?'} · {d.get('label') or d.get('kind', '')}"


def summarize(d):
    """Итоги по сессии для карточек сверху."""
    laps = [x for x in d.get("laps", []) if isinstance(x, dict)]
    timed = [x for x in laps if x.get("time")]
    clean = [x for x in timed if not x.get("pit")]
    avg = lambda vals: (sum(vals) / len(vals)) if vals else None
    fuel = [x["fuel_used"] for x in laps if isinstance(x.get("fuel_used"), (int, float)) and x["fuel_used"] > 0]
    wear = [sum(x["tyre_used"]) / len(x["tyre_used"]) * 100 for x in laps if x.get("tyre_used")]
    vmax = [x["vmax"] for x in laps if x.get("vmax")]
    vmin = [x["vmin"] for x in laps if x.get("vmin")]
    return {"laps": len(laps), "best": min((x["time"] for x in timed), default=None), "avg": avg([x["time"] for x in clean]),
            "fuel": avg(fuel), "wear": avg(wear), "vmax": max(vmax, default=None), "vmin": min(vmin, default=None),
            "best_s": [min((x[k] for x in laps if x.get(k)), default=None) for k in ("s1", "s2", "s3")]}


def driver_view(d, key):
    """Сессия «глазами» другого пилота: те же поля кругов, что у игрока, там где они есть в записи."""
    ent = (d.get("drivers") or {}).get(str(key))
    if not ent:
        return None
    rows = sorted((r for r in ent.get("laps", []) if isinstance(r, list) and len(r) >= 6), key=lambda r: r[0])
    laps, prev = [], None
    for r in rows:
        no, t, s1, s2, s3, pit = r[:6]
        fuel = r[6] if len(r) > 6 else None
        w = r[7] if len(r) > 7 and isinstance(r[7], list) and len(r[7]) == 4 else None
        used = fuel_used = None
        if prev and not pit and not prev["pit"]:
            if isinstance(fuel, (int, float)) and isinstance(prev["fuel"], (int, float)) and 0 < prev["fuel"] - fuel < 20:
                fuel_used = prev["fuel"] - fuel
            if w and prev["w"]:
                dd = [a - b for a, b in zip(prev["w"], w)]
                if all(-0.02 < v < 0.15 for v in dd):
                    used = [max(0.0, v) for v in dd]
        laps.append({"lap": no, "time": t, "s1": s1, "s2": s2, "s3": s3, "fuel_used": fuel_used, "fuel_left": fuel,
                     "tyres": w, "tyre_used": used, "vmax": None, "vmin": None, "pit": bool(pit), "at": ""})
        prev = {"pit": bool(pit), "fuel": fuel, "w": w}
    out = dict(d)
    out.update(laps=laps, driver=ent.get("driver", ""), car=ent.get("car", ""), cls=ent.get("cls", ""))
    return out


STAT_COLS = [("lap", "Круг", 44, "center"), ("time", "Время", 82, "e"), ("s1", "S1", 66, "e"), ("s2", "S2", 66, "e"),
             ("s3", "S3", 66, "e"), ("fuel", "Топливо, л", 76, "e"), ("left", "Остаток, л", 76, "e"),
             ("tyres", "Остаток шин, % (ЛП ПП ЛЗ ПЗ)", 190, "center"), ("wear", "Износ за круг, %", 170, "center"), ("vmax", "Vmax", 58, "e"), ("vmin", "Vmin", 58, "e"), ("pit", "Пит", 34, "center")]


def lap_row(x):
    ty = x.get("tyres") or [None] * 4
    used = x.get("tyre_used")
    return [x.get("lap", ""), fmt_time(x.get("time")), fmt_time(x.get("s1"), True), fmt_time(x.get("s2"), True),
            fmt_time(x.get("s3"), True), fmt_num(x.get("fuel_used"), 2), fmt_num(x.get("fuel_left"), 1)] + \
           [" ".join(f"{v * 100:.0f}" for v in ty) if all(isinstance(v, (int, float)) for v in ty) else "—",
            " ".join(f"{v * 100:.1f}" for v in used) if used and len(used) == 4 else "—",
            fmt_num(x.get("vmax"), 0), fmt_num(x.get("vmin"), 0),
            "●" if x.get("pit") else ""]


def _ru(v):
    """Для CSV: десятичная запятая, чтобы Google Таблицы и Excel с русской локалью сразу видели числа."""
    return str(v).replace(".", ",") if isinstance(v, (int, float, str)) else v


def export_csv(path, d):
    import csv
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow([session_title(d), d.get("car", ""), d.get("started", "")])
        w.writerow([n for _, n, _, _ in STAT_COLS])
        for x in d.get("laps", []):
            w.writerow([_ru(v) for v in lap_row(x)])


def export_all_csv(path, sessions):
    """Все сохранённые сессии в одной плоской таблице (удобно для сводных таблиц и графиков)."""
    import csv
    head = ["Начало", "Игра", "Трасса", "Сессия", "Машина", "Класс"] + [n for _, n, _, _ in STAT_COLS]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(head)
        for _, d in sessions:
            pre = [d.get("started", ""), d.get("game", ""), d.get("track", ""), d.get("label") or d.get("kind", ""),
                   d.get("car", ""), d.get("cls", "")]
            for x in d.get("laps", []):
                if isinstance(x, dict):
                    w.writerow(pre + [_ru(v) for v in lap_row(x)])


# ---------------------------------------------------------------------------
# телеметрия: чтение кругов, экспорт в MoTeC .ld и CSV, просмотр графиков
# ---------------------------------------------------------------------------
TEL_DIR = os.path.join(STATS_DIR, "tel")
TEL_COLS = ("t", "d", "spd", "thr", "brk", "clu", "str", "gear", "rpm", "x", "z", "fuel", "wat", "oil",
            "tt0", "tt1", "tt2", "tt3", "tp0", "tp1", "tp2", "tp3", "bt0", "bt1", "bt2", "bt3")
WHEELS_ = ("FL", "FR", "RL", "RR")
LD_CHANNELS = [("spd", "Ground Speed", "Speed", "km/h", 1.0), ("thr", "Throttle Pos", "Throttle", "%", 100.0),
               ("brk", "Brake Pos", "Brake", "%", 100.0), ("clu", "Clutch Pos", "Clutch", "%", 100.0),
               ("str", "Steering Pos", "Steer", "%", 100.0), ("gear", "Gear", "Gear", "", 1.0),
               ("rpm", "Engine RPM", "RPM", "rpm", 1.0), ("fuel", "Fuel Level", "Fuel", "l", 1.0),
               ("wat", "Water Temp", "WaterT", "C", 1.0), ("oil", "Oil Temp", "OilT", "C", 1.0),
               ("x", "Pos X", "PosX", "m", 1.0), ("z", "Pos Z", "PosZ", "m", 1.0), ("d", "Lap Distance", "LapDist", "m", 1.0)]
for _i, _w in enumerate(WHEELS_):
    LD_CHANNELS += [(f"tt{_i}", f"Tyre Temp {_w}", f"TT {_w}", "C", 1.0), (f"tp{_i}", f"Tyre Press {_w}", f"TP {_w}", "kPa", 1.0),
                    (f"bt{_i}", f"Brake Temp {_w}", f"BT {_w}", "C", 1.0)]


def tel_folder(session_path):
    return os.path.join(TEL_DIR, os.path.splitext(os.path.basename(session_path))[0])


def tel_files(session_path):
    """[(номер круга, путь)] записанных кругов сессии."""
    out = []
    try:
        for n in os.listdir(tel_folder(session_path)):
            m = re.match(r"lap(\d+)\.json\.gz$", n)
            if m:
                out.append((int(m.group(1)), os.path.join(tel_folder(session_path), n)))
    except OSError:
        pass
    return sorted(out)


_ROAD_LAPS = {}
SEC_COLORS = ("#ffffff", "#f5b921", "#5fd37a")
GRASS_A, GRASS_B, GRASS_FAR = "#3f7a35", "#386f2f", "#2b5426"       # газон вдоль трассы (две полосы покоса) и дальний фон
ASPHALT, ASPHALT_LT = "#2b2f36", "#3a3f48"


def lap_sector_dists(fp, lap=None):
    """Дистанции границ S1|S2 и S2|S3 для круга: время секторов из записи сессии переводим в метры по телеметрии. None — секторов нет."""
    lap = lap or load_tlap(fp)
    if not lap or lap.n < 10 or not fp:
        return None
    try:
        data = read_json(os.path.join(STATS_DIR, os.path.basename(os.path.dirname(fp)) + ".json"))
    except Exception:
        return None
    rec = next((x for x in data.get("laps", []) if x.get("lap") == lap.lap), None)
    if not rec or not rec.get("s1") or not rec.get("s2"):
        return None
    ts, m = [], 0.0
    for v in lap.c["t"]:
        m = max(m, v)
        ts.append(m)
    ds = lap.c["d"]

    def d_at(t):
        i = bisect.bisect_right(ts, t)
        if i <= 0 or i >= len(ts):
            return None
        t0, t1 = ts[i - 1], ts[i]
        return ds[i - 1] + (ds[i] - ds[i - 1]) * ((t - t0) / (t1 - t0) if t1 > t0 else 0.0)
    d1, d2 = d_at(rec["s1"]), d_at(rec["s1"] + rec["s2"])
    if d1 is None or d2 is None or not (0 < d1 < d2 < lap.length):
        return None
    return d1, d2


def sector_marks(sec):
    """Отметки на карте: (дистанция, подпись, цвет); старт/финиш всегда, границы секторов — если известны."""
    out = [(0.0, "S/F", SEC_COLORS[0])]
    if sec:
        out += [(sec[0], "S1|S2", SEC_COLORS[1]), (sec[1], "S2|S3", SEC_COLORS[2])]
    return out


def session_short(d, path=""):
    """Короткая подпись сессии для списка сравнения: дата, трасса, машина."""
    st = str(d.get("started", ""))
    when = f"{st[8:10]}.{st[5:7]} {st[11:16]}" if len(st) >= 16 else os.path.splitext(os.path.basename(path))[0][:14]
    return " · ".join(x for x in (when, str(d.get("track", "")), str(d.get("car", "") or d.get("model", ""))) if x)


def compare_sessions(track=None, skip=None):
    """Сессии, у которых есть записанная телеметрия: [(путь, подпись, данные)], новые первыми. track — только эта трасса."""
    out = []
    for item in load_sessions():
        path, d = item[0], item[1]
        if path == skip or (track and d.get("track") != track) or not tel_files(path):
            continue
        out.append((path, session_short(d, path), d))
    return out


def session_laps(path):
    """Записанные круги сессии: [(номер, файл, время или None, признак пит/неполный)]."""
    out = []
    for no, fp in tel_files(path):
        lap = load_tlap(fp)
        if lap and lap.n >= 10:
            out.append((no, fp, lap.time, bool(lap.pit or lap.partial)))
    return out


def other_track_laps(session_path, limit=12):
    """Круги из других сессий на той же трассе (по 3 с сессии): чем больше кругов, тем точнее оценка ширины дороги."""
    try:
        me = read_json(session_path) if session_path else {}
    except Exception:
        return []
    track, game = me.get("track"), me.get("game")
    if not track or game in (None, "import"):
        return []
    key = (game, track)
    if key in _ROAD_LAPS:
        return _ROAD_LAPS[key]
    out = []
    try:
        for item in load_sessions():
            path, d = item[0], item[1]
            if path == session_path or d.get("track") != track or d.get("game") != game:
                continue
            files = tel_files(path)
            for no, fp in files[::max(1, len(files) // 3)][:3]:
                try:
                    with gzip.open(fp, "rt", encoding="utf-8") as f:
                        lap = TLap(json.load(f))
                except (OSError, ValueError, EOFError):
                    continue
                if lap.n >= 10 and not lap.partial and not lap.pit and lap.length > 50:
                    out.append(lap)
            if len(out) >= limit:
                break
    except Exception:
        pass
    _ROAD_LAPS[key] = out
    return out


class TLap:
    """Один круг телеметрии: ряды по дистанции, значение в любой точке — линейной интерполяцией."""

    def __init__(self, raw):
        self.lap = raw.get("lap")
        self.time = raw.get("time")
        self.pit = bool(raw.get("pit"))
        self.partial = bool(raw.get("partial"))
        cols = raw.get("cols", {})
        n = min((len(cols.get(k, [])) for k in TEL_COLS), default=0)
        self.n = n
        self.c = {k: list(cols.get(k, []))[:n] for k in TEL_COLS}
        m, mono = -1.0, []
        for v in self.c["d"]:
            m = max(m, v)
            mono.append(m)
        self.c["d"] = mono
        self.c["t"] = [max(0.0, v) for v in self.c["t"]]
        self.length = mono[-1] if mono else 0.0

    def at(self, col, d):
        ds = self.c["d"]
        if not ds:
            return None
        i = bisect.bisect_right(ds, d)
        ys = self.c[col]
        if i <= 0:
            return ys[0]
        if i >= self.n:
            return ys[-1]
        if col == "gear":
            return ys[i - 1]
        d0, d1 = ds[i - 1], ds[i]
        if d1 - d0 < 1e-6:
            return ys[i]
        k = (d - d0) / (d1 - d0)
        return ys[i - 1] + (ys[i] - ys[i - 1]) * k


_tel_cache = {}


def load_tlap(fp):
    try:
        mt = os.path.getmtime(fp)
    except OSError:
        return None
    hit = _tel_cache.get(fp)
    if hit and hit[0] == mt:
        return hit[1]
    try:
        with gzip.open(fp, "rt", encoding="utf-8") as f:
            lap = TLap(json.load(f))
    except (OSError, ValueError, EOFError):
        return None
    if len(_tel_cache) > 12:
        _tel_cache.pop(next(iter(_tel_cache)))
    _tel_cache[fp] = (mt, lap)
    return lap


def tel_lap_info(fp):
    """Время круга и признаки без разбора всех рядов (читаем заголовок: json небольшой)."""
    lap = load_tlap(fp)
    return lap


def resample_session(session_path, hz=20.0, progress=None):
    """Склеивает круги сессии в непрерывные ряды с равным шагом: {имя: [значения]}, число точек."""
    files = tel_files(session_path)
    out = {k: [] for k in [c[0] for c in LD_CHANNELS] + ["lapno"]}
    dt = 1.0 / hz
    for fi, (no, fp) in enumerate(files):
        lap = load_tlap(fp)
        if progress:
            progress(fi, len(files))
        if lap is None or lap.n < 10 or lap.partial:
            continue
        ts = lap.c["t"]
        total = ts[-1]
        j, k = 0, 0.0
        steps = int(total / dt)
        for s in range(steps):
            t = s * dt
            while j + 1 < lap.n and ts[j + 1] <= t:
                j += 1
            if j + 1 < lap.n and ts[j + 1] > ts[j]:
                f = (t - ts[j]) / (ts[j + 1] - ts[j])
            else:
                f = 0.0
            for key, _, _, _, _ in LD_CHANNELS:
                ys = lap.c[key]
                out[key].append(ys[j] if key == "gear" or j + 1 >= lap.n else ys[j] + (ys[j + 1] - ys[j]) * f)
            out["lapno"].append(float(no))
    return out


def write_ld(path, data, hz, driver="", vehicle="", venue="", comment="Yassno overlay", when=None):
    """Файл MoTeC .ld (формат по данным открытого разбора ldparser): все каналы float32 с одной частотой."""
    import datetime
    when = when or datetime.datetime.now()
    head_fmt = "<" + ("I4x" "II" "20x" "I" "24x" "HHH" "I" "8s" "H" "H" "I" "4x" "16s" "16x" "16s" "16x" "64s" "64s" "64x" "64s" "64x" "1024x" "I" "66x" "64s" "126x")
    ev_fmt = "<64s64s1024sH"
    ch_fmt = "<" + ("IIII" "H" "HHH" "hhhh" "32s" "8s" "12s" "40x")
    chans = [(nm, sh, un, data[key], sc) for key, nm, sh, un, sc in LD_CHANNELS if data.get(key)]
    chans.append(("Lap Number", "Lap", "", data["lapno"], 1.0))
    head_sz, ev_sz, ch_sz = struct.calcsize(head_fmt), struct.calcsize(ev_fmt), struct.calcsize(ch_fmt)
    meta_ptr = head_sz + ev_sz
    data_ptr = meta_ptr + len(chans) * ch_sz
    enc = lambda s, n: str(s).encode("ascii", "replace")[:n]
    with open(path, "wb") as f:
        f.write(struct.pack(head_fmt, 0x40, meta_ptr, data_ptr, head_sz, 1, 0x4240, 0xf, 0x1f44, b"ADL", 420, 0xadb0, len(chans),
                            when.strftime("%d/%m/%Y").encode(), when.strftime("%H:%M:%S").encode(),
                            enc(driver, 63), enc(vehicle, 63), enc(venue, 63), 0xc81a4, enc(comment, 63)))
        f.write(struct.pack(ev_fmt, enc(venue, 63), enc("session", 63), enc(comment, 1023), 0))
        ptr, prev = data_ptr, 0
        for i, (nm, sh, un, vals, sc) in enumerate(chans):
            nxt = meta_ptr + (i + 1) * ch_sz if i < len(chans) - 1 else 0
            f.write(struct.pack(ch_fmt, prev, nxt, ptr, len(vals), 0x2ee1 + i, 0x07, 4, int(hz), 0, 1, 1, 0,
                                enc(nm, 31), enc(sh, 7), enc(un, 11)))
            prev = meta_ptr + i * ch_sz
            ptr += 4 * len(vals)
        for nm, sh, un, vals, sc in chans:
            arr = array.array("f", [v * sc for v in vals])
            if sys.byteorder == "big":
                arr.byteswap()
            arr.tofile(f)


def export_lap_csv(path, lap):
    import csv
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(TEL_COLS)
        for i in range(lap.n):
            w.writerow([lap.c[k][i] for k in TEL_COLS])


STRIPS = [("spd", "Скорость, км/ч", [("spd", "", None, 1.0)], None),
          ("pedals", "Газ, тормоз и сцепление, %", [("thr", "газ", "#2ee26d", 100.0), ("brk", "тормоз", "#ff3b30", 100.0), ("clu", "сцепление", "#4a90ff", 100.0)], (0.0, 100.0)),
          ("steer", "Руль, %", [("str", "", None, 100.0)], (-100.0, 100.0)),
          ("gear", "Передача", [("gear", "", None, 1.0)], None),
          ("rpm", "Обороты, rpm", [("rpm", "", None, 1.0)], None),
          ("delta", "Дельта B − A, с", [], None),
          ("dpedals", "Разница газа и тормоза B − A, %", [], (-100.0, 100.0)),
          ("dstr", "Разница руля B − A, %", [], (-100.0, 100.0)),
          ("dspd", "Разница скорости B − A, км/ч", [], None),
          ("tyret", "Температура шин, °C", [(f"tt{i}", w, c, 1.0) for i, (w, c) in enumerate(zip(WHEELS_, ("#ff5a4f", "#4da3ff", "#ffc107", "#2ee26d")))], None),
          ("tyrep", "Давление шин, кПа", [(f"tp{i}", w, c, 1.0) for i, (w, c) in enumerate(zip(WHEELS_, ("#ff5a4f", "#4da3ff", "#ffc107", "#2ee26d")))], None),
          ("braket", "Температура тормозов, °C", [(f"bt{i}", w, c, 1.0) for i, (w, c) in enumerate(zip(WHEELS_, ("#ff5a4f", "#4da3ff", "#ffc107", "#2ee26d")))], None),
          ("fuel", "Топливо, л", [("fuel", "", None, 1.0)], None),
          ("temps", "Вода и масло, °C", [("wat", "вода", "#4da3ff", 1.0), ("oil", "масло", "#ffc107", 1.0)], None)]
STRIP_DEFAULT = ["spd", "pedals", "steer", "gear", "rpm", "delta"]
COL_A, COL_B = "#4da3ff", "#ff9f1a"
# каналы-разницы: что вычитаем (колонка, цвет, множитель); работают, когда выбраны оба круга
DIFF_STRIPS = {"dpedals": [("thr", "#2ee26d", 100.0), ("brk", "#ff3b30", 100.0)], "dstr": [("str", "#ffc107", 100.0)], "dspd": [("spd", "#ff5a4f", 1.0)]}


def nice_step(span, target=8):
    raw = span / max(1, target)
    for s in (10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000):
        if s >= raw:
            return s
    return 10000


def speed_color(v, lo, hi):
    f = 0.0 if hi <= lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))
    stops = [(0.0, (60, 90, 255)), (0.35, (40, 200, 120)), (0.7, (255, 200, 40)), (1.0, (255, 70, 60))]
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if f <= b:
            k = (f - a) / (b - a)
            return "#%02x%02x%02x" % tuple(int(ca[i] + (cb[i] - ca[i]) * k) for i in range(3))
    return "#ff463c"


# ---- загрузка файлов телеметрии с компьютера ------------------------------------------------
def read_ld(path):
    """Читает .ld MoTeC (формат по описанию ldparser): (шапка, [(имя, единицы, частота, значения)])."""
    with open(path, "rb") as f:
        buf = f.read()
    head_fmt = "<" + ("I4x" "II" "20x" "I" "24x" "HHH" "I" "8s" "H" "H" "I" "4x" "16s" "16x" "16s" "16x" "64s" "64s" "64x" "64s" "64x" "1024x" "I" "66x" "64s" "126x")
    h = struct.unpack_from(head_fmt, buf, 0)
    dec = lambda b: b.split(b"\0")[0].decode("latin-1", "replace").strip()
    info = {"date": dec(h[12]), "time": dec(h[13]), "driver": dec(h[14]), "vehicle": dec(h[15]), "venue": dec(h[16])}
    ch_fmt = "<" + ("IIII" "H" "HHH" "hhhh" "32s" "8s" "12s" "40x")
    ptr, out, guard = h[1], [], 0
    while ptr and guard < 2000 and ptr + struct.calcsize(ch_fmt) <= len(buf):
        guard += 1
        _, nxt, dptr, dlen, _, dta, dtb, freq, shift, mul, scale, dp, name, short, unit = struct.unpack_from(ch_fmt, buf, ptr)
        code = {(7, 2): "e", (7, 4): "f", (0, 2): "h", (3, 2): "h", (5, 4): "i", (3, 4): "i", (0, 4): "i", (8, 8): "d"}.get((dta, dtb))
        if code and freq > 0 and 0 < dlen < 50_000_000 and dptr + dlen * struct.calcsize(code) <= len(buf):
            raw = struct.unpack_from("<%d%s" % (dlen, code), buf, dptr)
            k = 10.0 ** (-dp)
            sc = scale if scale else 1
            vals = [(v / sc * k + shift) * mul for v in raw]
            out.append((dec(name), dec(unit), int(freq), vals))
        ptr = nxt
    return info, out


def _guess_channels(chans):
    """Сопоставляет каналы файла с нашими: {наш ключ: (единицы, частота, значения, имя)}."""
    found = {}
    wheel_of = lambda n: next((i for i, keys in enumerate((("fl", "lf", "front left"), ("fr", "rf", "front right"),
                                                           ("rl", "lr", "rear left"), ("rr", "rear right"))) if any(re.search(r"\b" + k + r"\b|_" + k + r"\b|\b" + k + "_", n) for k in keys)), None)
    for name, unit, hz, vals in chans:
        n = name.lower()
        key = None
        if re.search(r"gps|latitude|longitude", n):
            key = "lat" if "lat" in n else "lon" if "lon" in n else None
        elif re.search(r"tyre|tire", n) and "temp" in n and wheel_of(n) is not None:
            key = f"tt{wheel_of(n)}"
        elif re.search(r"tyre|tire", n) and "press" in n and wheel_of(n) is not None:
            key = f"tp{wheel_of(n)}"
        elif "brake" in n and "temp" in n and wheel_of(n) is not None:
            key = f"bt{wheel_of(n)}"
        elif "lap" in n and ("dist" in n):
            key = "d"
        elif re.fullmatch(r"(lap|lap number|lap count|laps)", n):
            key = "lapno"
        elif "speed" in n and "wheel" not in n and "engine" not in n:
            key = "spd"
        elif "throttle" in n:
            key = "thr"
        elif "brake" in n and "temp" not in n:
            key = "brk"
        elif "clutch" in n:
            key = "clu"
        elif "steer" in n:
            key = "str"
        elif n in ("gear", "gear pos", "gear position") or n.startswith("gear"):
            key = "gear"
        elif "rpm" in n or "engine speed" in n:
            key = "rpm"
        elif "fuel" in n and ("level" in n or "load" in n):
            key = "fuel"
        elif "water" in n and "temp" in n:
            key = "wat"
        elif "oil" in n and "temp" in n:
            key = "oil"
        elif re.search(r"pos(ition)? ?x", n) or n in ("x", "world x"):
            key = "x"
        elif re.search(r"pos(ition)? ?[zy]", n) or n in ("z", "world z"):
            key = "z"
        if key and key not in found:
            found[key] = (unit, hz, vals, name)
    return found


def _resample(vals, hz, n_out, hz_out, nearest=False):
    out = []
    for i in range(n_out):
        t = i / hz_out * hz
        j = int(t)
        if j >= len(vals) - 1:
            out.append(vals[-1])
        elif nearest:
            out.append(vals[j])
        else:
            out.append(vals[j] + (vals[j + 1] - vals[j]) * (t - j))
    return out


def import_ld_file(path, stats_dir=None, tel_dir=None):
    """Файл .ld -> новая сессия в статистике: делит на круги по каналу номера круга, дистанцию считает сама при необходимости."""
    import datetime
    stats_dir, tel_dir = stats_dir or STATS_DIR, tel_dir or TEL_DIR
    info, chans = read_ld(path)
    found = _guess_channels(chans)
    if "spd" not in found and not found:
        raise ValueError("В файле нет знакомых каналов (скорость, педали, обороты).")
    hz_out = 20.0
    dur = max(len(v[2]) / v[1] for v in found.values())
    n = int(dur * hz_out)
    if n < 40:
        raise ValueError("Файл слишком короткий.")
    cols = {k: [0.0] * n for k in TEL_COLS}
    cols["t"] = [i / hz_out for i in range(n)]
    for key, (unit, hz, vals, name) in found.items():
        if key in ("lapno", "lat", "lon"):
            continue
        rs = _resample(vals, hz, n, hz_out, nearest=(key == "gear"))
        u = unit.lower()
        if key == "spd":
            mx = max(rs) if rs else 0
            rs = [v * 3.6 for v in rs] if ("m/s" in u or (u == "" and mx < 120 and False)) else [v * 1.609344 for v in rs] if "mph" in u else rs
        elif key in ("thr", "brk", "clu"):
            mx = max(rs) if rs else 0
            rs = [v / (100.0 if mx > 1.5 else 1.0) for v in rs]
        elif key == "str":
            mx = max((abs(v) for v in rs), default=1.0) or 1.0
            rs = [v / mx for v in rs]
        elif key in ("tt0", "tt1", "tt2", "tt3", "bt0", "bt1", "bt2", "bt3", "wat", "oil") and "k" == u:
            rs = [v - 273.15 for v in rs]
        cols[key] = rs
    if "lat" in found and "lon" in found and not any(cols["x"]):
        la = _resample(found["lat"][2], found["lat"][1], n, hz_out)
        lo = _resample(found["lon"][2], found["lon"][1], n, hz_out)
        cols["x"] = [(b - lo[0]) * 111320.0 * math.cos(math.radians(la[0])) for b in lo]
        cols["z"] = [(a - la[0]) * 110540.0 for a in la]
    laps = [(0, n)]
    if "lapno" in found:
        ln = _resample(found["lapno"][2], found["lapno"][1], n, hz_out, nearest=True)
        laps, st = [], 0
        for i in range(1, n):
            if int(ln[i]) != int(ln[i - 1]):
                laps.append((st, i))
                st = i
        laps.append((st, n))
        laps = [(a, b) for a, b in laps if b - a >= 40]
        if not laps:
            laps = [(0, n)]
    base = os.path.splitext(os.path.basename(path))[0]
    slug = "".join(ch if ch.isalnum() else "_" for ch in base)[:40].strip("_") or "import"
    now = datetime.datetime.now()
    stem = f"import_{now.strftime('%Y%m%d-%H%M%S')}_{slug}"
    folder = os.path.join(tel_dir, stem)
    os.makedirs(folder, exist_ok=True)
    recs = []
    for li, (a, b) in enumerate(laps, 1):
        seg = {k: cols[k][a:b] for k in TEL_COLS}
        t0 = seg["t"][0]
        seg["t"] = [round(v - t0, 2) for v in seg["t"]]
        if "d" in found and any(cols["d"][a:b]):
            seg["d"] = [round(v, 1) for v in seg["d"]]
        else:
            dist, acc = [], 0.0
            for v in seg["spd"]:
                dist.append(round(acc, 1))
                acc += v / 3.6 / hz_out
            seg["d"] = dist
        for k in TEL_COLS:
            if k not in ("t", "d"):
                seg[k] = [round(v, 3) for v in seg[k]]
        dt_ = seg["t"][-1]
        with gzip.open(os.path.join(folder, f"lap{li:03d}.json.gz"), "wt", encoding="utf-8") as f:
            json.dump({"v": 1, "lap": li, "time": round(dt_, 3), "pit": False, "partial": False, "hz": hz_out, "cols": seg}, f, separators=(",", ":"))
        recs.append({"lap": li, "time": round(dt_, 3), "s1": None, "s2": None, "s3": None, "fuel_used": None, "fuel_left": None,
                     "tyres": None, "tyre_used": None, "vmax": max(seg["spd"]) or None, "vmin": None, "pit": False, "at": ""})
    data = {"version": 1, "game": "import", "track": info.get("venue") or base, "kind": "IMPORT", "label": tr("Импорт"), "car": info.get("vehicle", ""),
            "model": "", "cls": "", "driver": info.get("driver", ""), "track_len": 0.0, "started": now.strftime("%Y-%m-%d %H:%M:%S"),
            "laps": recs, "results": [], "imported": base}
    os.makedirs(stats_dir, exist_ok=True)
    spath = os.path.join(stats_dir, stem + ".json")
    write_json(spath, data)
    return spath


def import_lap_files(paths, stats_dir=None, tel_dir=None):
    """Файлы кругов нашего формата (.json.gz) или CSV-экспорт круга -> новая сессия."""
    import csv
    import datetime
    stats_dir, tel_dir = stats_dir or STATS_DIR, tel_dir or TEL_DIR
    laps = []
    for p in paths:
        if p.lower().endswith(".gz"):
            with gzip.open(p, "rt", encoding="utf-8") as f:
                laps.append(json.load(f))
        else:
            with open(p, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f, delimiter=";"))
            names, body = rows[0], rows[1:]
            cols = {k: [] for k in TEL_COLS}
            for r in body:
                for k, v in zip(names, r):
                    if k in cols:
                        try:
                            cols[k].append(float(v.replace(",", ".")))
                        except ValueError:
                            cols[k].append(0.0)
            m = re.search(r"(\d+)", os.path.basename(p))
            laps.append({"v": 1, "lap": int(m.group(1)) if m else len(laps) + 1, "time": (cols["t"][-1] if cols["t"] else None),
                         "pit": False, "partial": False, "hz": 20.0, "cols": cols})
    laps = [x for x in laps if isinstance(x, dict) and isinstance(x.get("cols"), dict) and x["cols"].get("t")]
    if not laps:
        raise ValueError("В выбранных файлах нет данных телеметрии.")
    laps.sort(key=lambda x: x.get("lap") or 0)
    now = datetime.datetime.now()
    stem = f"import_{now.strftime('%Y%m%d-%H%M%S')}_laps"
    folder = os.path.join(tel_dir, stem)
    os.makedirs(folder, exist_ok=True)
    recs = []
    for x in laps:
        no = int(x.get("lap") or len(recs) + 1)
        with gzip.open(os.path.join(folder, f"lap{no:03d}.json.gz"), "wt", encoding="utf-8") as f:
            json.dump(x, f, separators=(",", ":"))
        recs.append({"lap": no, "time": x.get("time"), "s1": None, "s2": None, "s3": None, "fuel_used": None, "fuel_left": None,
                     "tyres": None, "tyre_used": None, "vmax": max(x["cols"].get("spd") or [0]) or None, "vmin": None,
                     "pit": bool(x.get("pit")), "at": ""})
    data = {"version": 1, "game": "import", "track": tr("Загруженные круги"), "kind": "IMPORT", "label": tr("Импорт"), "car": "", "model": "",
            "cls": "", "driver": "", "track_len": 0.0, "started": now.strftime("%Y-%m-%d %H:%M:%S"), "laps": recs, "results": [], "imported": True}
    os.makedirs(stats_dir, exist_ok=True)
    spath = os.path.join(stats_dir, stem + ".json")
    write_json(spath, data)
    return spath



# ---- окно «Трасса»: машины A и B едут по времени, 3 вида ------------------------------------
def _shade(col, k):
    r, g, b = (int(col[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % (min(255, int(r * k)), min(255, int(g * k)), min(255, int(b * k)))


class Cam3:
    """Простая перспективная камера: мир (x, высота, z), курс (fx, fz), наклон вниз pitch."""

    NEAR = 0.15

    def __init__(self, px, py, pz, fx, fz, pitch, W, H, focal):
        n = math.hypot(fx, fz) or 1.0
        self.p, self.f, self.r = (px, py, pz), (fx / n, fz / n), (fz / n, -fx / n)
        self.cp, self.sp = math.cos(pitch), math.sin(pitch)
        self.W, self.H, self.F = W, H, focal
        self.horizon = H / 2 - focal * math.tan(pitch)

    def to(self, x, y, z):
        dx, dy, dz = x - self.p[0], y - self.p[1], z - self.p[2]
        a = dx * self.r[0] + dz * self.r[1]
        b = dx * self.f[0] + dz * self.f[1]
        return (a, b * self.sp + dy * self.cp, b * self.cp - dy * self.sp)

    def scr(self, v):
        return (self.W / 2 + self.F * v[0] / v[2], self.H / 2 - self.F * v[1] / v[2])

    def clip(self, vs):
        out, n = [], len(vs)
        for i in range(n):
            p, q = vs[i], vs[(i + 1) % n]
            pin, qin = p[2] >= self.NEAR, q[2] >= self.NEAR
            if pin != qin:
                k = (self.NEAR - p[2]) / (q[2] - p[2])
                if qin:
                    out.append(tuple(p[j] + (q[j] - p[j]) * k for j in range(3)))
                    out.append(q)
                else:
                    out.append(tuple(p[j] + (q[j] - p[j]) * k for j in range(3)))
            elif qin:
                out.append(q)
        return out

    def poly(self, pts):
        """Многоугольник из мировых точек -> (плоский список экранных координат, глубина) или None."""
        vs = self.clip([self.to(*p) for p in pts])
        if len(vs) < 3:
            return None
        flat = []
        for v in vs:
            flat += self.scr(v)
        return flat, sum(v[2] for v in vs) / len(vs)

    def line(self, p, q):
        vs = [self.to(*p), self.to(*q)]
        if vs[0][2] < self.NEAR and vs[1][2] < self.NEAR:
            return None
        for i in (0, 1):
            if vs[i][2] < self.NEAR:
                o = vs[1 - i]
                k = (self.NEAR - vs[i][2]) / (o[2] - vs[i][2])
                vs[i] = tuple(vs[i][j] + (o[j] - vs[i][j]) * k for j in range(3))
        return self.scr(vs[0]) + self.scr(vs[1]), min(vs[0][2], vs[1][2])


class TrackPanel(ttk.Frame):
    """Панель трассы: встраивается в страницу статистики на место списка сессий."""
    MODES = (("top", "Сверху"), ("chase", "От третьего лица"), ("orbit", "Обзор 3D"))
    SPEEDS = ("0.25", "0.5", "1", "2", "4")
    ROAD = 13.0

    def __init__(self, parent, tv):
        super().__init__(parent)
        self.tv = tv
        self.mode = tk.StringVar(value=tv.app.cfg.get("tel_track_mode", "chase"))
        self.follow = tk.StringVar(value="A")
        self.spd = tk.StringVar(value="1")
        self.t, self.tmax, self.playing, self._last, self._job = 0.0, 1.0, False, 0.0, None
        self.oy, self.op, self.od = math.pi / 2, 0.7, 0.85
        self._drag = self._pan = None
        self.pan = [0.0, 0.0]
        self._wpp = 1.0
        self._tk = 1.0
        self._cs = 3.0                                  # масштаб машин на обзорном виде (вблизи — реальный размер)
        self.tw, self.tz, self.tpan = 70.0, 1.0, [0.0, 0.0]   # вид сверху: ширина кадра в метрах / зум всей карты / сдвиг
        self.fv = {"top": True, "orbit": False}
        self.fol_var = tk.BooleanVar(value=True)
        self.data = {}
        self.rib = None
        head = ttk.Frame(self)
        head.pack(fill="x", pady=(0, 2))
        ttk.Label(head, text=tr("Трасса"), style="Head.TLabel").pack(side="left")
        ttk.Button(head, text=tr("← Сессии"), command=tv.close_track).pack(side="right")
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(2, 2))
        for k, name in self.MODES:
            ttk.Radiobutton(top, text=tr(name), value=k, variable=self.mode, command=self.on_mode).pack(side="left", padx=(0, 10))
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 4))
        ttk.Label(top, text=tr("Камера за:"), style="Dim.TLabel").pack(side="left", padx=(0, 4))
        self.fol = ttk.Combobox(top, width=3, state="readonly", values=("A", "B"), textvariable=self.follow)
        self.fol.pack(side="left")
        self.fol.bind("<<ComboboxSelected>>", lambda e: self.draw())
        ttk.Label(top, text=tr("Модель:"), style="Dim.TLabel").pack(side="left", padx=(10, 4))
        self.model = tk.StringVar(value=tv.app.cfg.get("tel_track_model", "Авто"))
        mc = ttk.Combobox(top, width=5, state="readonly", values=("Авто", "GT3", "F1", "Квадрат"), textvariable=self.model)
        mc.pack(side="left")
        mc.bind("<<ComboboxSelected>>", lambda e: (tv.app.cfg.__setitem__("tel_track_model", self.model.get()), tv.app.save_cfg(), self.draw()))
        ttk.Checkbutton(top, text=tr("Следить за машиной"), variable=self.fol_var, command=self.on_follow).pack(side="left", padx=(10, 0))
        self.cv = tk.Canvas(self, bg="#14191f", highlightthickness=1, highlightbackground=UI_BORDER, width=560, height=400)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<ButtonPress-3>", self.on_pan_press)
        self.cv.bind("<B3-Motion>", self.on_pan)
        self.cv.bind("<Double-Button-1>", self.reset_view)
        ttk.Label(self, text=tr("Колесо — приближение (в «Обзоре 3D» до самых машин), правая кнопка — двигать вид, левая в «Обзоре 3D» — вращать, двойной щелчок — сброс"),
                  style="Dim.TLabel", wraplength=560, justify="left").pack(anchor="w", pady=(3, 0))
        self.cv.bind("<MouseWheel>", lambda e: self.on_wheel(1 if e.delta > 0 else -1))
        self.cv.bind("<Button-4>", lambda e: self.on_wheel(1))
        self.cv.bind("<Button-5>", lambda e: self.on_wheel(-1))
        bot = ttk.Frame(self)
        bot.pack(fill="x", pady=(6, 0))
        self.btn = ttk.Button(bot, text="▶", width=3, command=self.toggle)
        self.btn.pack(side="left")
        ttk.Button(bot, text="⏮", width=3, command=lambda: self.seek(0.0)).pack(side="left", padx=(4, 8))
        self.sl = ttk.Scale(bot, from_=0.0, to=1.0, orient="horizontal", command=self.on_slider)
        self.sl.pack(side="left", fill="x", expand=True)
        self.lbl = ttk.Label(bot, text="0.0 с", width=15, anchor="e")
        self.lbl.pack(side="left", padx=8)
        ttk.Label(bot, text=tr("Скорость ×"), style="Dim.TLabel").pack(side="left")
        cb = ttk.Combobox(bot, width=5, state="readonly", values=self.SPEEDS, textvariable=self.spd)
        cb.pack(side="left", padx=(4, 0))
        self.fol_var.set(self.fv.get(self.mode.get(), False))
        self.reload()

    # ---- данные
    def laps(self):
        return self.tv.lap(self.tv.A), self.tv.lap(self.tv.B)

    HZ = 30.0

    def prep(self, lap):
        """Круг -> ряды с равным шагом по времени, сглаженные: машины не дёргаются от шума позиции и неровных отметок времени."""
        if not lap or lap.n < 10:
            return None
        T, X, Z = lap.c["t"], lap.c["x"], lap.c["z"]
        idx, last = [], -1.0
        for i in range(lap.n):
            if T[i] > last + 1e-4 and (X[i] or Z[i]):
                idx.append(i)
                last = T[i]
        if len(idx) < 10:
            return {"lap": lap, "ok": False, "end": T[-1] if T else 0.0}
        ts = [T[i] for i in idx]
        dt = 1.0 / self.HZ
        t0 = ts[0]
        N = int((ts[-1] - t0) / dt) + 1
        cols = {k: [lap.c[k][i] for i in idx] for k in ("x", "z", "d", "spd", "thr", "brk", "gear")}
        out = {k: [] for k in cols}
        j = 0
        for n in range(N):
            t = t0 + n * dt
            while j < len(ts) - 2 and ts[j + 1] < t:
                j += 1
            u = 0.0 if ts[j + 1] <= ts[j] else min(1.0, max(0.0, (t - ts[j]) / (ts[j + 1] - ts[j])))
            for k, v in cols.items():
                out[k].append(v[j] if k == "gear" else v[j] + (v[j + 1] - v[j]) * u)

        def sm(v, k):
            pre = [0.0]
            for a in v:
                pre.append(pre[-1] + a)
            return [(pre[min(len(v), i + k + 1)] - pre[max(0, i - k)]) / (min(len(v), i + k + 1) - max(0, i - k)) for i in range(len(v))]
        X2, Z2 = sm(sm(out["x"], 3), 3), sm(sm(out["z"], 3), 3)
        dm, top = sm(sm(out["d"], 4), 4), -1.0
        for i in range(N):                                   # дистанция только растёт: без «стоп-вперёд» на неровных отметках
            top = max(top, dm[i])
            dm[i] = top
        out["d"] = dm
        hx, hz, px, pz = [], [], 0.0, 1.0
        for i in range(N):
            a, b = min(N - 1, i + 4), max(0, i - 4)
            dx, dz = X2[a] - X2[b], Z2[a] - Z2[b]
            h = math.hypot(dx, dz)
            if h > 0.2:
                px, pz = dx / h, dz / h
            hx.append(px)
            hz.append(pz)
        hx, hz = sm(hx, 5), sm(hz, 5)
        cpre_x, cpre_z = [0.0], [0.0]
        for i in range(N):
            cpre_x.append(cpre_x[-1] + hx[i])
            cpre_z.append(cpre_z[-1] + hz[i])
        cx, cz = [], []
        for i in range(N):                                   # курс камеры — средний курс на секунду вперёд: без рывков в поворотах
            e = min(N, i + 31)
            cx.append((cpre_x[e] - cpre_x[i]) / max(1, e - i))
            cz.append((cpre_z[e] - cpre_z[i]) / max(1, e - i))
        return {"lap": lap, "ok": True, "t0": t0, "dt": dt, "n": N, "end": t0 + (N - 1) * dt,
                "X": X2, "Z": Z2, "HX": hx, "HZ": hz, "CX": cx, "CZ": cz, "D": out["d"], "V": out["spd"],
                "THR": out["thr"], "BRK": out["brk"], "GEAR": out["gear"]}

    def reload(self):
        a, b = self.laps()
        self.data = {"A": self.prep(a), "B": self.prep(b)}
        base = next((self.data[k] for k in ("A", "B") if self.data[k] and self.data[k]["ok"]), None)
        self.rib = None
        self._rib_new = None
        self.sec = []
        if base:
            self.rib = self.build_ribbon(base["lap"])
            self.road_more(base["lap"])
            fp = self.tv.A if (self.data["A"] and self.data["A"]["ok"]) else self.tv.B
            sd = lap_sector_dists(fp, base["lap"])
            self.sec = list(sd) if sd else []
        self.tmax = max([v["end"] for v in self.data.values() if v] or [1.0])
        self.sl.configure(to=max(1.0, self.tmax))
        if self.follow.get() == "A" and not self.data["A"] and self.data["B"]:
            self.follow.set("B")
        self.t = min(self.t, self.tmax)
        self.draw()

    def build_ribbon(self, lap, extra=()):
        """Дорога: осевая по кругу-основе, ширина и сдвиг — по тому, где реально ездили все круги сессии."""
        ds, xs, zs, vs = lap.c["d"], lap.c["x"], lap.c["z"], lap.c["spd"]
        idx, last = [], -1e9
        for i in range(lap.n):
            if (xs[i] or zs[i]) and ds[i] - last >= 3.0:
                idx.append(i)
                last = ds[i]
        if len(idx) < 8:
            return None
        c = [(xs[i], zs[i]) for i in idx]
        n = len(c)
        rn = []
        for j in range(n):
            p, q = c[max(0, j - 1)], c[min(n - 1, j + 1)]
            fx, fz = q[0] - p[0], q[1] - p[1]
            h = math.hypot(fx, fz) or 1.0
            rn.append((-fz / h, fx / h))
        rd = [ds[i] for i in idx]
        lo, hi = [1e9] * n, [-1e9] * n
        others = ([l for _, _, l in getattr(self.tv, "items", []) if l and not l.partial and l.n >= 10 and l.length > 50][:14]
                  + [l for l in extra if abs(l.length - lap.length) < 0.15 * lap.length])
        for lp in [lap] + [l for l in others if l is not lap]:
            sc = lp.length / lap.length if lap.length > 50 else 1.0
            for j in range(n):
                dd = rd[j] * sc
                x, z = lp.at("x", dd), lp.at("z", dd)
                if not (x or z):
                    continue
                o = (x - c[j][0]) * rn[j][0] + (z - c[j][1]) * rn[j][1]
                if abs(o) < 40:
                    lo[j], hi[j] = min(lo[j], o), max(hi[j], o)
        mid = [(a + b) / 2 if b >= a else 0.0 for a, b in zip(lo, hi)]
        hw = [max(self.ROAD / 2, (b - a) / 2 + 3.0) if b >= a else self.ROAD / 2 for a, b in zip(lo, hi)]

        def smooth(v, k=5):
            return [sum(v[max(0, i - k):i + k + 1]) / len(v[max(0, i - k):i + k + 1]) for i in range(len(v))]
        mid, hw = smooth(mid), smooth(hw)
        cc = [(c[j][0] + rn[j][0] * mid[j], c[j][1] + rn[j][1] * mid[j]) for j in range(n)]
        L = [(cc[j][0] - rn[j][0] * hw[j], cc[j][1] - rn[j][1] * hw[j]) for j in range(n)]
        R = [(cc[j][0] + rn[j][0] * hw[j], cc[j][1] + rn[j][1] * hw[j]) for j in range(n)]
        sp = [vs[i] for i in idx]
        return {"d": rd, "c": cc, "L": L, "R": R, "v": sp, "vlo": min(sp), "vhi": max(sp)}

    def road_more(self, lap):
        """Уточняем дорогу по кругам из других сессий на этой трассе — в фоне, чтобы окно не подвисало."""
        sess = getattr(self.tv, "session", None)

        def work():
            try:
                extra = other_track_laps(sess)
                if extra:
                    self._rib_new = self.build_ribbon(lap, extra)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()
        self.after(700, self.road_poll)

    def road_poll(self):
        if getattr(self, "_rib_new", None):
            self.rib, self._rib_new = self._rib_new, None
            self.draw()
        else:
            try:
                self._poll_n = getattr(self, "_poll_n", 0) + 1
                if self._poll_n < 40 and self.winfo_exists():
                    self.after(700, self.road_poll)
            except tk.TclError:
                pass

    def car(self, key):
        dd = self.data.get(key)
        if not dd or not dd["ok"]:
            return None
        f = max(0.0, min(dd["n"] - 1.0, (self.t - dd["t0"]) / dd["dt"]))
        i = min(dd["n"] - 2, int(f)) if dd["n"] > 1 else 0
        u = f - i
        j = min(dd["n"] - 1, i + 1)

        def g(k):
            return dd[k][i] + (dd[k][j] - dd[k][i]) * u

        def unit(a, b):
            h = math.hypot(a, b) or 1.0
            return a / h, b / h
        hx, hz = unit(g("HX"), g("HZ"))
        cx, cz = unit(g("CX"), g("CZ"))
        return {"key": key, "lap": dd["lap"], "d": g("D"), "x": g("X"), "z": g("Z"), "hx": hx, "hz": hz, "cx": cx, "cz": cz,
                "spd": g("V"), "thr": g("THR"), "brk": g("BRK"), "gear": int(round(dd["GEAR"][i])),
                "col": COL_A if key == "A" else COL_B}

    # ---- управление
    def on_follow(self):
        self.fv[self.mode.get()] = self.fol_var.get()
        self.draw()

    def on_mode(self):
        self.fol_var.set(self.fv.get(self.mode.get(), False))
        self.tv.app.cfg["tel_track_mode"] = self.mode.get()
        self.tv.app.save_cfg()
        self.draw()

    def toggle(self):
        self.playing = not self.playing
        self.btn.configure(text="⏸" if self.playing else "▶")
        if self.playing:
            if self.t >= self.tmax - 0.05:
                self.t = 0.0
            self._last = time.time()
            self.tick()

    def seek(self, t):
        self.t = max(0.0, min(self.tmax, t))
        self.draw()
        self.sync_chart()

    def on_slider(self, v):
        if getattr(self, "_set", False):
            return
        self.t = float(v)
        self.draw()
        self.sync_chart()

    def tick(self):
        self._job = None
        if not self.playing:
            return
        now = time.time()
        self.t += (now - self._last) * float(self.spd.get() or 1)
        self._last = now
        if self.t >= self.tmax:
            self.t = self.tmax
            self.playing = False
            self.btn.configure(text="▶")
        self.draw()
        self._n = getattr(self, "_n", 0) + 1
        if self._n % 3 == 0 or not self.playing:
            self.sync_chart()
        if self.playing:
            self._job = self.after(25, self.tick)

    def sync_chart(self):
        c = self.car("A") or self.car("B")
        if c:
            self.tv.cur_d = c["d"]
            self.tv.draw_cursor()

    def on_chart(self, d):
        """Курсор на графике сдвинули — ставим время по кругу A (или B)."""
        if self.playing:
            return
        dd = self.data.get("A") or self.data.get("B")
        if not dd:
            return
        t = dd["lap"].at("t", d)
        if t is not None:
            self.t = max(0.0, min(self.tmax, t))
            self.draw()

    def on_press(self, e):
        self._drag = (e.x, e.y, self.oy, self.op)

    def on_drag(self, e):
        if not self._drag or self.mode.get() != "orbit":
            return
        x0, y0, oy, op = self._drag
        self.oy = oy - (e.x - x0) * 0.008
        self.op = max(0.25, min(1.5, op + (e.y - y0) * 0.006))
        self.draw()

    def on_wheel(self, k):
        f = 0.82 if k > 0 else 1.22
        m = self.mode.get()
        if m == "orbit":
            self.od = max(0.012, min(3.0, self.od * f))
        elif m == "top":
            if self.fv["top"]:
                self.tw = max(12.0, min(3000.0, self.tw * f))
            else:
                self.tz = max(1.0, min(60.0, self.tz / f))
        self.draw()

    def shutdown(self):
        self.playing = False
        if self._job:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None

    def on_pan_press(self, e):
        self._pan = (e.x, e.y, self.pan[0], self.pan[1], self.tpan[0], self.tpan[1])

    def on_pan(self, e):
        if not self._pan:
            return
        x0, y0, px, py, tx, tz_ = self._pan
        m = self.mode.get()
        if m == "orbit":
            k = self._wpp
            self.pan[0] = px - (e.x - x0) * k                         # вдоль экрана (влево/вправо)
            self.pan[1] = py + (e.y - y0) * k / max(0.35, math.sin(self.op))   # вглубь
        elif m == "top":
            k = max(1e-6, self._tk)
            self.tpan[0] = tx - (e.x - x0) / k
            self.tpan[1] = tz_ + (e.y - y0) / k
        else:
            return
        self.draw()

    def reset_view(self, e=None):
        m = self.mode.get()
        if m == "orbit":
            self.oy, self.op, self.od, self.pan = math.pi / 2, 0.7, 0.85, [0.0, 0.0]
        elif m == "top":
            self.tw, self.tz, self.tpan = 70.0, 1.0, [0.0, 0.0]
        else:
            return
        self.draw()

    # ---- рисование
    def draw(self):
        c = self.cv
        c.delete("all")
        W, H = max(200, c.winfo_width()), max(150, c.winfo_height())
        self._set = True
        try:
            self.sl.set(self.t)
        finally:
            self._set = False
        self.lbl.configure(text=f"{self.t:6.2f} / {self.tmax:.2f} с")
        if not self.rib:
            c.create_text(W / 2, H / 2, text=tr("В этом круге нет координат трассы"), fill=UI_DIM)
            return
        cars = [x for x in (self.car("A"), self.car("B")) if x]
        m = self.mode.get()
        if m == "top":
            self.draw_top(W, H, cars)
        else:
            self.draw_3d(W, H, cars, m)
        self.draw_hud(W, H, cars)

    def hud_text(self, cars):
        a = next((x for x in cars if x["key"] == "A"), None)
        b = next((x for x in cars if x["key"] == "B"), None)
        gap = ""
        if a and b:
            tb = b["lap"].at("t", a["d"])
            ta = a["lap"].at("t", a["d"])
            if tb is not None and ta is not None:
                g = tb - ta
                gap = (tr("B позади на ") if g > 0 else tr("B впереди на ")) + f"{abs(g):.3f} с"
        return gap

    def draw_hud(self, W, H, cars):
        c = self.cv
        y = 10
        for car in cars:
            txt = f"{car['key']}   {car['spd']:.0f} км/ч   {car['gear']}-я   газ {car['thr'] * 100:.0f}%   тормоз {car['brk'] * 100:.0f}%"
            c.create_rectangle(10, y, 22, y + 12, fill=car["col"], outline="")
            c.create_text(30, y + 6, text=txt, fill=UI_FG, anchor="w", font=("Segoe UI Semibold", 10))
            y += 20
        gap = self.hud_text(cars)
        if gap:
            c.create_text(10, y + 4, text=gap, fill=UI_ACCENT, anchor="w", font=("Segoe UI Semibold", 10))

    def top_xf(self, W, H, cars):
        """Вид сверху: пока включено «Следить» — крупно вокруг машин; иначе вся трасса с зумом и сдвигом."""
        rib = self.rib
        if self.fv["top"] and cars:
            tgt = next((x for x in cars if x["key"] == self.follow.get()), cars[0])
            cx, cz = tgt["x"], tgt["z"]
            if len(cars) == 2 and math.hypot(cars[0]["x"] - cars[1]["x"], cars[0]["z"] - cars[1]["z"]) < self.tw * 0.55:
                cx, cz = (cars[0]["x"] + cars[1]["x"]) / 2, (cars[0]["z"] + cars[1]["z"]) / 2
            k = W / self.tw
        else:
            xs = [p[0] for p in rib["c"]]
            zs = [p[1] for p in rib["c"]]
            x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
            pad = 50
            k0 = min((W - 2 * pad) / max(1.0, x1 - x0), (H - 2 * pad) / max(1.0, z1 - z0))
            k = k0 * self.tz
            cx, cz = (x0 + x1) / 2 + self.tpan[0], (z0 + z1) / 2 + self.tpan[1]
        self._tk = k
        return k, (lambda x, z: (W / 2 + (x - cx) * k, H / 2 - (z - cz) * k))

    def draw_top(self, W, H, cars):
        c, rib = self.cv, self.rib
        k, xf = self.top_xf(W, H, cars)
        n = len(rib["c"])
        pts = [xf(*p) for p in rib["c"]]
        Lp, Rp = [xf(*p) for p in rib["L"]], [xf(*p) for p in rib["R"]]
        m = 40

        def vis(*ps):
            xs_ = [q[0] for q in ps]
            ys_ = [q[1] for q in ps]
            return max(xs_) > -m and min(xs_) < W + m and max(ys_) > -m and min(ys_) < H + m
        on = [vis(Lp[i], Rp[i], Rp[i + 1], Lp[i + 1]) for i in range(n - 1)]
        c.create_rectangle(0, 0, W, H, fill=GRASS_FAR, outline="")
        gpx = 26.0 * k                                      # газон вдоль дороги, метры -> пиксели

        def out_pt(P, C):
            vx, vy = P[0] - C[0], P[1] - C[1]
            h_ = math.hypot(vx, vy) or 1.0
            return (P[0] + vx / h_ * gpx, P[1] + vy / h_ * gpx)
        Lo, Ro = [out_pt(Lp[i], pts[i]) for i in range(n)], [out_pt(Rp[i], pts[i]) for i in range(n)]
        for i in range(n - 1):
            if on[i]:
                gcol = GRASS_A if (i // 6) % 2 else GRASS_B
                c.create_polygon(*Lp[i], *Lo[i], *Lo[i + 1], *Lp[i + 1], fill=gcol, outline=gcol)
                c.create_polygon(*Rp[i], *Ro[i], *Ro[i + 1], *Rp[i + 1], fill=gcol, outline=gcol)
        for i in range(n - 1):
            if on[i]:
                acol = mix(ASPHALT, ASPHALT_LT, ((i * 37) % 7) / 6.0 * 0.55 + (0.25 if (i // 3) % 2 else 0.0))
                c.create_polygon(*Lp[i], *Rp[i], *Rp[i + 1], *Lp[i + 1], fill=acol, outline=acol)
        lw = 1 if k < 1.5 else 2
        for i in range(n - 1):
            if on[i]:
                c.create_line(*Lp[i], *Lp[i + 1], fill="#cfd3da" if (i // 2) % 2 else "#d93a32", width=lw)
                c.create_line(*Rp[i], *Rp[i + 1], fill="#cfd3da" if (i // 2) % 2 else "#d93a32", width=lw)
        self.marks_top(xf, W, H)
        for key in ("A", "B"):
            dd = self.data.get(key)
            if dd and dd["ok"]:
                self.trail_top(dd, xf, COL_A if key == "A" else COL_B, W, H, 2 if k > 3 else 1)
        for car in cars:
            self.car_top(car, k, xf)

    def mark_pos(self, d):
        rib = self.rib
        j = max(0, min(len(rib["d"]) - 2, bisect.bisect_left(rib["d"], d)))
        return j

    def marks_top(self, xf, W, H):
        rib = self.rib
        for d, label, col in sector_marks(getattr(self, "sec", [])):
            j = self.mark_pos(d)
            a, b = xf(*rib["L"][j]), xf(*rib["R"][j])
            if max(a[0], b[0]) < -30 or min(a[0], b[0]) > W + 30 or max(a[1], b[1]) < -30 or min(a[1], b[1]) > H + 30:
                continue
            self.cv.create_line(*a, *b, fill=col, width=4)
            vx, vy = b[0] - a[0], b[1] - a[1]
            h = math.hypot(vx, vy) or 1.0
            tx, ty = b[0] + vx / h * 22, b[1] + vy / h * 12
            self.cv.create_text(tx, ty, text=label, fill=col, font=("Segoe UI Semibold", 10))

    def trail_top(self, dd, xf, col, W=10**6, H=10**6, width=1):
        step = max(1, dd["n"] // (1500 if width > 1 else 500))
        xs, zs, br = dd["X"], dd["Z"], dd["BRK"]
        for i in range(0, dd["n"] - step, step):
            a, b = xf(xs[i], zs[i]), xf(xs[i + step], zs[i + step])
            if max(a[0], b[0]) < -20 or min(a[0], b[0]) > W + 20 or max(a[1], b[1]) < -20 or min(a[1], b[1]) > H + 20:
                continue
            self.cv.create_line(*a, *b, fill="#ff3b30" if br[i] > 0.1 else col, width=width)

    def car_top(self, car, k, xf):
        sx, sy = xf(car["x"], car["z"])
        fx, fz = car["hx"], -car["hz"]                       # мир (x, z вверх) -> экран (y вниз)
        rx, rz = -fz, fx
        ms = max(1.0, 24.0 / (4.8 * k))                      # на мелком масштабе машины не меньше ~24 px
        for pt_ in sorted(self.parts(self.model_kind()), key=lambda q: max(q["secs"][i][4] for i in range(len(q["secs"])))):
            sec = pt_["secs"]
            left = [(q[0], pt_["off"] + q[1]) for q in sec]
            right = [(q[0], pt_["off"] - q[1]) for q in reversed(sec)]
            poly = []
            for lf, lr in left + right:
                lf, lr = lf * ms, lr * ms
                poly += [sx + (fx * lf + rx * lr) * k, sy + (fz * lf + rz * lr) * k]
            self.cv.create_polygon(*poly, fill=pt_["col"] or car["col"], outline="#0e1116")
        self.cv.create_text(sx - fx * 4.5 * ms * k, sy - fz * 4.5 * ms * k, text=car["key"], fill=car["col"], font=("Segoe UI Semibold", 11))

    def make_cam(self, W, H, cars, mode):
        if mode == "chase":
            tgt = next((x for x in cars if x["key"] == self.follow.get()), None) or (cars[0] if cars else None)
            if not tgt:
                return None
            fx, fz = tgt["cx"], tgt["cz"]
            return Cam3(tgt["x"] - fx * 15.0, 5.0, tgt["z"] - fz * 15.0, fx, fz, 0.2, W, H, W * 0.95)
        xs = [p[0] for p in self.rib["c"]]
        zs = [p[1] for p in self.rib["c"]]
        cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
        if self.fv["orbit"] and cars:
            tgt = next((x for x in cars if x["key"] == self.follow.get()), cars[0])
            cx, cz = tgt["x"], tgt["z"]
        R = max(max(xs) - min(xs), max(zs) - min(zs), 200.0) * self.od
        fx, fz = math.cos(self.oy), math.sin(self.oy)
        cx, cz = cx + fz * self.pan[0] + fx * self.pan[1], cz - fx * self.pan[0] + fz * self.pan[1]
        dist = R * 1.25
        self._wpp = dist / (min(W, H * 1.4) * 0.95)
        self._cs = max(1.0, min(3.0, dist / 60.0))
        hz_ = dist * math.cos(self.op)
        return Cam3(cx - fx * hz_, dist * math.sin(self.op), cz - fz * hz_, fx, fz, self.op, W, H, min(W, H * 1.4) * 0.95)

    def draw_3d(self, W, H, cars, mode):
        c, rib = self.cv, self.rib
        cam = self.make_cam(W, H, cars, mode)
        if not cam:
            return
        hy = max(0, min(H, cam.horizon))
        bands = 28                                          # небо: градиент от тёмно-синего к светлому у горизонта
        for b_ in range(bands):
            y0, y1 = hy * b_ / bands, hy * (b_ + 1) / bands
            c.create_rectangle(0, y0, W, y1 + 1, fill=mix("#2d5a8e", "#b4d3ea", (b_ / (bands - 1)) ** 1.3), outline="")
        c.create_rectangle(0, hy, W, H, fill=GRASS_FAR, outline="")
        n = len(rib["c"])
        i0, i1 = 0, n - 1
        if mode == "chase":
            tgt = next((x for x in cars if x["key"] == self.follow.get()), None) or cars[0]
            i0 = max(0, bisect.bisect_left(rib["d"], tgt["d"] - 70))
            i1 = min(n - 1, bisect.bisect_right(rib["d"], tgt["d"] + 420))
            step = 1
        else:
            step = 2 if n > 700 else 1
        wide = 1.0 if mode == "chase" else 1.0 + 1.4 * (self._cs - 1.0) / 2.0      # издали дорога шире, вблизи — как есть
        gw = 34.0 if mode == "chase" else 22.0 * wide               # ширина газона по обе стороны дороги

        def edge(E, i):
            cx, cz = rib["c"][i]
            return (cx + (E[i][0] - cx) * wide, cz + (E[i][1] - cz) * wide)

        def outer(E, i):
            (ex, ez), (cx, cz) = edge(E, i), rib["c"][i]
            vx, vz = ex - cx, ez - cz
            h_ = math.hypot(vx, vz) or 1.0
            return (ex + vx / h_ * gw, ez + vz / h_ * gw)

        CA = 3 if mode == "chase" else 6 * step              # длина куска асфальта в точках: длиннее кусок — меньше фигур и швов
        CG = 6 if mode == "chase" else 12 * step             # кусок газона = одна полоса покоса
        CK = 2 if mode == "chase" else 6 * step              # кусок поребрика (красный/белый)

        def strip(i, j, E1, E2, o1=None, o2=None):
            """Полоса между двумя границами на участке точек i..j (по земле) -> (плоский список, глубина) или None."""
            f1 = (lambda k: edge(E1, k)) if o1 is None else (lambda k: o1(E1, k))
            f2 = (lambda k: edge(E2, k)) if o2 is None else (lambda k: o2(E2, k))
            ids = list(range(i, j + 1, step))
            if ids[-1] != j:
                ids.append(j)
            pts = [(f1(k)[0], 0.0, f1(k)[1]) for k in ids] + [(f2(k)[0], 0.0, f2(k)[1]) for k in reversed(ids)]
            return cam.poly(pts)

        quads, grass = [], []
        for i in range(i0, i1, CA):
            q = strip(i, min(n - 1, i + CA), rib["L"], rib["R"])
            if q:
                quads.append((q[1], q[0], i))
        for i in range(i0, i1, CG):
            j = min(n - 1, i + CG)
            for E in (rib["L"], rib["R"]):
                g = strip(i, j, E, E, None, lambda E_, k: outer(E_, k))
                if g:
                    grass.append((g[1], g[0], i))
        grass.sort(key=lambda x: -x[0])
        for dep, flat, i in grass:                          # газон вдоль трассы: полосы скошенной травы
            col = GRASS_A if (i // CG) % 2 else GRASS_B
            c.create_polygon(*flat, fill=col, outline=col)
        quads.sort(key=lambda x: -x[0])
        for dep, flat, i in quads:                          # асфальт: чуть «зернистый», тон слегка гуляет от куска к куску
            col = mix(ASPHALT, ASPHALT_LT, ((i * 37) % 7) / 6.0 * 0.55 + (0.25 if (i // CA) % 2 else 0.0))
            c.create_polygon(*flat, fill=col, outline=col)
        for E in (rib["L"], rib["R"]):                      # поребрик: цельные ломаные кусками по цвету, поверх — белая линия по краю асфальта
            for i in range(i0, i1, CK):
                j = min(n - 1, i + CK)
                kerb = "#d93a32" if (i // CK) % 2 else "#e8e8e8"
                pts = []
                for k in range(i, j + 1, step):
                    ex, ez = edge(E, k)
                    pts.append((ex, 0.0, ez))
                self.polyline(cam, pts, kerb, 2)
            ln = []
            for k in range(i0, i1 + 1, step):
                ex, ez = edge(E, k)
                cx, cz = rib["c"][min(k, n - 1)]
                ln.append((ex + (cx - ex) * 0.05, 0.0, ez + (cz - ez) * 0.05))
            self.polyline(cam, ln, "#aeb4bd", 1)
        # старт/финиш
        for dd in (0.0,):
            j = bisect.bisect_left(rib["d"], dd)
            if i0 <= j < i1 or mode != "chase":
                if j < n - 1:
                    q = cam.poly([(rib["L"][j][0], 0.01, rib["L"][j][1]), (rib["R"][j][0], 0.01, rib["R"][j][1]),
                                  (rib["R"][j + 1][0], 0.01, rib["R"][j + 1][1]), (rib["L"][j + 1][0], 0.01, rib["L"][j + 1][1])])
                    if q:
                        c.create_polygon(*q[0], fill="#ffffff", outline="")
        # траектории
        for key in ("A", "B"):
            dd = self.data.get(key)
            if not (dd and dd["ok"]):
                continue
            xs, zs, br, ds = dd["X"], dd["Z"], dd["BRK"], dd["D"]
            nn = dd["n"]
            col = COL_A if key == "A" else COL_B
            if mode == "chase":
                ref = next((x for x in cars if x["key"] == key), None)
                dref = ref["d"] if ref else 0.0
                lo, hi = bisect.bisect_left(ds, dref - 60), bisect.bisect_right(ds, dref + 300)
                st = max(1, (hi - lo) // 120)
            elif self._cs < 1.9:                       # вблизи рисуем только участок вокруг машины, но подробно
                ref = next((x for x in cars if x["key"] == key), None)
                dref = ref["d"] if ref else 0.0
                lo, hi, st = bisect.bisect_left(ds, dref - 150), bisect.bisect_right(ds, dref + 250), 1
            else:
                lo, hi, st = 0, nn - 1, max(1, nn // 700)
            tw = 3 if (mode == "chase" or self._cs < 1.9) else 2
            i = lo
            while i < hi - st:                             # траектория одной ломаной на участок с одинаковым торможением
                bk = br[i] > 0.1
                j = i
                while j < hi - st and (br[j] > 0.1) == bk:
                    j += st
                self.polyline(cam, [(xs[k], 0.03, zs[k]) for k in list(range(i, min(j + st, nn - 1) + 1, st))], "#ff3b30" if bk else col, tw)
                i = j
        self.marks_3d(cam, mode)
        for car in sorted(cars, key=lambda x: -cam.to(x["x"], 0, x["z"])[2]):
            self.car_3d(cam, car, mode)

    def polyline(self, cam, pts3, fill, width):
        """Ломаная из мировых точек одним объектом: обрезка по ближней плоскости, скруглённые концы и стыки."""
        run = []

        def flush():
            if len(run) >= 2:
                self.cv.create_line(*run, fill=fill, width=width, capstyle="round", joinstyle="round")
            run.clear()
        for k in range(len(pts3) - 1):
            seg = cam.line(pts3[k], pts3[k + 1])
            if not seg:
                flush()
                continue
            xy = seg[0]
            if run and abs(run[-2] - xy[0]) < 0.5 and abs(run[-1] - xy[1]) < 0.5:
                run.extend(xy[2:])
            else:
                flush()
                run.extend(xy)
        flush()

    def marks_3d(self, cam, mode):
        """Ворота на границах секторов: полоса поперёк дороги, две стойки и перекладина с подписью."""
        c, rib = self.cv, self.rib
        hgt = 6.0 if mode == "chase" else 6.0 * self._cs
        for d, label, col in sector_marks(getattr(self, "sec", [])):
            j = self.mark_pos(d)
            Lj, Rj = rib["L"][j], rib["R"][j]
            Lk, Rk = rib["L"][j + 1], rib["R"][j + 1]
            q = cam.poly([(Lj[0], 0.02, Lj[1]), (Rj[0], 0.02, Rj[1]), (Rk[0], 0.02, Rk[1]), (Lk[0], 0.02, Lk[1])])
            if q:
                c.create_polygon(*q[0], fill=col, outline=col)
            for E in (Lj, Rj):
                s_ = cam.line((E[0], 0.0, E[1]), (E[0], hgt, E[1]))
                if s_:
                    c.create_line(*s_[0], fill=col, width=3)
            s_ = cam.line((Lj[0], hgt, Lj[1]), (Rj[0], hgt, Rj[1]))
            if s_:
                c.create_line(*s_[0], fill=col, width=4)
            mid = cam.to((Lj[0] + Rj[0]) / 2, hgt, (Lj[1] + Rj[1]) / 2)
            if mid[2] > cam.NEAR:
                sx, sy = cam.scr(mid)
                for dx, dy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):          # тень, чтобы надпись читалась на светлом небе
                    c.create_text(sx + dx, sy - 10 + dy, text=label, fill="#0b0e13", font=("Segoe UI Semibold", 11))
                c.create_text(sx, sy - 10, text=label, fill=col, font=("Segoe UI Semibold", 11))

    def model_kind(self):
        v = self.model.get()
        if v in ("F1", "GT3"):
            return v
        if v == "Квадрат":
            return "BOX"
        try:
            g = read_json(self.tv.session).get("game") if self.tv.session else None
        except Exception:
            g = None
        return "F1" if g == "rf2" else "GT3"

    @staticmethod
    def box(l0, l1, w0, w1, h0, hb, hf, col=None, off=0.0):
        return {"secs": [(l0, w0, h0, hb, hb, w0), (l1, w1, h0, hf, hf, w1)], "off": off, "col": col, "kind": "box"}

    @staticmethod
    def wheel(lc, r, w, off, col="#262a31"):
        secs = []
        for q in (-1.0, -0.82, -0.5, 0.0, 0.5, 0.82, 1.0):
            sq = math.sqrt(max(0.0, 1 - q * q)) * r
            secs.append((lc + q * r, w, r - sq + 0.02, r + sq * 0.98, r + sq, w * 0.92))
        return {"secs": secs, "off": off, "col": col, "kind": "wheel"}

    @classmethod
    def parts(cls, kind):
        """Модели из сечений: (l — вдоль машины, w — полуширина по плечу, h_низ, h_плечо, h_крыша, w_крыши). Цвет None — цвет круга."""
        D, W, G = "#262a31", "#3b414c", "#1c2430"
        if kind == "BOX":
            return [cls.box(-2.3, 2.3, 0.95, 0.95, 0.15, 0.7, 0.7), cls.box(-1.0, 0.6, 0.6, 0.6, 0.7, 1.15, 1.15, G)]
        if kind == "F1":
            out = [
                {"secs": [(-2.2, .10, .38, .52, .60, .08), (-1.5, .22, .22, .55, .88, .12), (-0.8, .30, .14, .50, .62, .16), (-0.2, .34, .12, .46, .56, .20),
                          (0.6, .32, .12, .40, .48, .18), (1.5, .26, .12, .34, .40, .16), (2.3, .16, .14, .28, .32, .10), (3.1, .08, .14, .20, .24, .06)],
                 "off": 0.0, "col": None, "kind": "hull"},
                {"secs": [(-1.4, .20, .14, .44, .50, .14), (-0.6, .26, .12, .50, .56, .18), (0.1, .24, .12, .44, .48, .16), (0.6, .12, .12, .30, .32, .08)],
                 "off": 0.5, "col": None, "kind": "hull"},
                {"secs": [(-1.4, .20, .14, .44, .50, .14), (-0.6, .26, .12, .50, .56, .18), (0.1, .24, .12, .44, .48, .16), (0.6, .12, .12, .30, .32, .08)],
                 "off": -0.5, "col": None, "kind": "hull"},
                {"secs": [(-0.3, .10, .56, .74, .84, .07), (0.0, .13, .54, .80, .95, .09), (0.28, .10, .56, .76, .84, .07)], "off": 0.0, "col": "#f2f2f2", "kind": "hull"},
                cls.box(2.7, 3.15, 1.0, 1.0, 0.1, 0.15, 0.15, W),
                cls.box(2.7, 3.15, 0.04, 0.04, 0.1, 0.3, 0.3, W, 1.0), cls.box(2.7, 3.15, 0.04, 0.04, 0.1, 0.3, 0.3, W, -1.0),
                cls.box(-2.8, -2.25, 0.85, 0.85, 0.9, 1.1, 1.1, W),
                cls.box(-2.8, -2.25, 0.04, 0.04, 0.5, 1.15, 1.15, W, 0.85), cls.box(-2.8, -2.25, 0.04, 0.04, 0.5, 1.15, 1.15, W, -0.85),
            ]
            for sd in (-1, 1):
                out.append(cls.wheel(2.05, 0.33, 0.17, sd * 0.93))
                out.append(cls.wheel(-1.6, 0.36, 0.25, sd * 0.9))
            return out
        out = [
            {"secs": [(-2.3, .88, .24, .58, .66, .74), (-1.9, .97, .20, .62, .72, .82), (-1.0, 1.0, .18, .66, .74, .88), (0.0, 1.0, .16, .66, .72, .88),
                      (1.0, .99, .14, .62, .66, .84), (1.8, .92, .12, .52, .58, .72), (2.25, .78, .12, .40, .44, .55), (2.4, .55, .12, .30, .32, .40)],
             "off": 0.0, "col": None, "kind": "hull"},
            {"secs": [(-1.15, .66, .66, .78, 1.06, .52), (-0.6, .70, .66, .80, 1.17, .52), (0.2, .70, .66, .78, 1.12, .50), (0.95, .74, .66, .72, .84, .62)],
             "off": 0.0, "col": G, "kind": "hull"},
            cls.box(2.3, 2.6, 0.95, 0.9, 0.1, 0.18, 0.18, D),
            cls.box(-2.5, -2.05, 0.95, 0.95, 1.0, 1.07, 1.07, D),
            cls.box(-2.5, -2.05, 0.03, 0.03, 0.62, 1.05, 1.05, D, 0.7), cls.box(-2.5, -2.05, 0.03, 0.03, 0.62, 1.05, 1.05, D, -0.7),
        ]
        for sd in (-1, 1):
            out.append(cls.wheel(1.45, 0.34, 0.17, sd * 0.93))
            out.append(cls.wheel(-1.4, 0.36, 0.2, sd * 0.93))
        return out

    def car_3d(self, cam, car, mode):
        c = self.cv
        fx, fz = car["hx"], car["hz"]
        rx, rz = fz, -fx
        s = 1.0 if mode == "chase" else self._cs   # издали машины крупнее, иначе их не видно; вблизи — реальный размер
        col = car["col"]
        braking = car["brk"] > 0.1
        groups = []
        for part in self.parts(self.model_kind()):
            base = part["col"] or col
            off, secs = part["off"], part["secs"]

            def pt(lf, lr, h, _o=off):
                return (car["x"] + (fx * lf + rx * (lr + _o)) * s, h * s, car["z"] + (fz * lf + rz * (lr + _o)) * s)

            rings = []
            for lf, w, hb, hs, ht, wt in secs:
                rings.append([pt(lf, -w, hb), pt(lf, -w, hs), pt(lf, -wt, ht), pt(lf, wt, ht), pt(lf, w, hs), pt(lf, w, hb)])
            faces = []
            shades = (0.62, 0.8, 1.0, 0.8, 0.62)
            for i in range(len(rings) - 1):
                a, b = rings[i], rings[i + 1]
                lit = 0.92 + 0.12 * i / max(1, len(rings) - 2)
                for e in range(5):
                    faces.append(([a[e], a[e + 1], b[e + 1], b[e]], _shade(base, shades[e] * lit)))
            rear_col = "#ff2b2b" if (braking and part["kind"] == "hull" and part["col"] is None) else _shade(base, 0.5)
            faces.append((rings[0], rear_col))
            faces.append((rings[-1], _shade(base, 0.9)))
            xs_ = [q[0] for q in secs]
            cd = cam.to(car["x"] + fx * (min(xs_) + max(xs_)) / 2 * s + rx * off * s, 0.5 * s, car["z"] + fz * (min(xs_) + max(xs_)) / 2 * s + rz * off * s)[2]
            out = []
            for pts, fill in faces:
                q = cam.poly(pts)
                if q:
                    out.append((q[1], q[0], fill))
            out.sort(key=lambda x: -x[0])
            groups.append((cd, out))
        groups.sort(key=lambda g: -g[0])
        for cd, out in groups:
            for dep, flat, fill in out:
                c.create_polygon(*flat, fill=fill, outline=fill)
        top = cam.to(car["x"], 1.3 * s + 0.9, car["z"])
        if top[2] > cam.NEAR:
            sx, sy = cam.scr(top)
            c.create_text(sx, sy - 6, text=car["key"], fill=col, font=("Segoe UI Semibold", 11))


class TelemetryView(ttk.Frame):
    """Просмотр телеметрии как в MoTeC: ряды по дистанции с общим курсором, масштаб колесом, сравнение двух кругов."""

    def __init__(self, parent, stats):
        super().__init__(parent)
        self.stats, self.app = stats, stats.app
        self.session = None
        self.files = {}
        self.ext = {}                                  # чужие круги (из других сессий): путь -> подпись
        self.A = self.B = None
        self.view, self.full, self.cur_d, self._drag = (0.0, 1.0), (0.0, 1.0), None, None
        self.on = [k for k in (self.app.cfg.get("tel_strips") or STRIP_DEFAULT) if k in dict((s[0], 1) for s in STRIPS)] or list(STRIP_DEFAULT)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 8))
        ttk.Label(left, text="Круги", style="Head.TLabel").pack(anchor="w")
        self.tree = ttk.Treeview(left, columns=("lap", "time", "mark"), show="headings", height=10, selectmode="browse")
        for k, name, w in (("lap", "Круг", 70), ("time", "Время", 80), ("mark", "", 40)):
            self.tree.heading(k, text=tr(name))
            self.tree.column(k, width=w, minwidth=w, anchor="center" if k != "time" else "e", stretch=False)
        self.tree.pack(fill="y", expand=True, pady=(2, 4))
        self.tree.tag_configure("A", foreground=COL_A)
        self.tree.tag_configure("B", foreground=COL_B)
        self.tree.tag_configure("pit", foreground=UI_DIM)
        self.tree.tag_configure("best", foreground="#b04dff")
        self.tree.tag_configure("ext", foreground=UI_FG)
        self.tree.bind("<ButtonRelease-1>", lambda e: self.pick("A"))
        self.tree.bind("<Button-3>", self.right_pick)
        ttk.Label(left, text=tr("Левая кнопка — круг A,\nправая — круг B для сравнения"), style="Dim.TLabel", justify="left").pack(anchor="w")
        bb = ttk.Frame(left)
        bb.pack(fill="x", pady=(4, 0))
        ttk.Button(bb, text=tr("Лучший → A"), command=self.best_to_a).pack(side="left", padx=(0, 4))
        ttk.Button(bb, text=tr("Без B"), command=self.clear_b).pack(side="left")
        bb2 = ttk.Frame(left)
        bb2.pack(fill="x", pady=(4, 0))
        ttk.Button(bb2, text=tr("Круг из другой сессии…"), command=self.pick_other).pack(side="left", padx=(0, 4))
        ttk.Button(bb2, text=tr("Убрать чужие"), command=self.clear_ext).pack(side="left")
        self.cmp_lbl = ttk.Label(left, text="", style="Dim.TLabel", justify="left", wraplength=230)
        self.cmp_lbl.pack(anchor="w", pady=(3, 0))
        self.map = tk.Canvas(left, width=230, height=190, bg=UI_FIELD, highlightthickness=1, highlightbackground=UI_BORDER)
        self.map.pack(pady=(6, 0))

        right = ttk.Frame(self)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        bar = ttk.Frame(right)
        bar.grid(row=0, column=0, sticky="ew")
        self.strip_vars = {}
        mb = ttk.Menubutton(bar, text=tr("Каналы ▾"))
        menu = tk.Menu(mb, tearoff=0)
        mb["menu"] = menu
        for k, name, _, _ in STRIPS:
            v = tk.BooleanVar(value=k in self.on)
            self.strip_vars[k] = v
            menu.add_checkbutton(label=tr(", ".join(name.split(", ")[:-1]) or name), variable=v, command=self.strips_changed)
        mb.pack(side="left")
        self.track = None
        self.track_btn = ttk.Button(bar, text=tr("Трасса 3D ▸"), command=self.open_track)
        self.track_btn.pack(side="left", padx=(8, 0))
        self.legend = ttk.Label(bar, text=tr("Колесо — масштаб, перетаскивание — сдвиг, двойной щелчок — весь круг"), style="Dim.TLabel")
        self.legend.pack(side="left", padx=12)
        self.cv = tk.Canvas(right, bg=UI_FIELD, highlightthickness=1, highlightbackground=UI_BORDER, height=420)
        self.cv.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        self.cv.bind("<Configure>", lambda e: self.redraw())
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<Leave>", lambda e: self.clear_cursor())
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.cv.bind("<Button-4>", lambda e: self.on_wheel(e, 1))
        self.cv.bind("<Button-5>", lambda e: self.on_wheel(e, -1))
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<Double-Button-1>", lambda e: self.reset_view())
        bot = ttk.Frame(right)
        bot.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.msg = ttk.Label(bot, text="", style="Dim.TLabel")
        self.msg.pack(side="left")
        ttk.Button(bot, text=tr("Загрузить файл…"), command=self.load_files).pack(side="left", padx=(0, 10))
        ttk.Button(bot, text=tr("Открыть в i2 Pro"), command=self.open_i2).pack(side="right")
        ttk.Button(bot, text=tr("Экспорт сессии в .ld…"), command=self.export_ld).pack(side="right", padx=4)
        ttk.Button(bot, text=tr("CSV круга A…"), command=self.export_csv).pack(side="right")

    # ---- данные
    def set_session(self, path, d):
        if path == self.session and path is not None:
            n = len(self.items)
            self.refresh_list()
            if len(self.items) != n:
                self.fill_tree()
            if self.A is None and self.items:
                self.set_default_a()
                self.after_select()
            return
        self.session = path
        self.A = self.B = None
        self.refresh_list()
        self.set_default_a()
        self.fill_tree()
        self.after_select()

    def set_default_a(self):
        best = None
        for no, fp, lap in self.items:
            if lap and lap.time and not lap.pit and not lap.partial and (best is None or lap.time < best[1].time):
                best = (fp, lap)
        first = next(((fp, lap) for no, fp, lap in self.items if lap and not lap.partial), None)
        pick = best or first
        if pick:
            self.A = pick[0]

    def refresh_list(self):
        self.items = []
        for no, fp in (tel_files(self.session) if self.session else []):
            self.items.append((no, fp, load_tlap(fp)))
        self.files = {fp: no for no, fp, _ in self.items}
        self.fill_tree()

    def fill_tree(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        times = [l.time for _, _, l in self.items if l and l.time and not l.pit and not l.partial]
        best = min(times) if times else None
        for no, fp, lap in self.items:
            tags = []
            if fp == self.A:
                tags.append("A")
            elif fp == self.B:
                tags.append("B")
            elif lap and lap.pit:
                tags.append("pit")
            elif lap and lap.time and lap.time == best:
                tags.append("best")
            mark = "A" if fp == self.A else "B" if fp == self.B else (tr("пит") if lap and lap.pit else tr("часть") if lap and lap.partial else "")
            self.tree.insert("", "end", iid=fp, values=(no, fmt_time(lap.time) if lap and lap.time else "-", mark), tags=tags)
        for fp, (short, _full) in self.ext.items():
            lap = self.lap(fp)
            tag = ("A",) if fp == self.A else ("B",) if fp == self.B else ("ext",)
            mark = "A" if fp == self.A else "B" if fp == self.B else "↗"
            self.tree.insert("", "end", iid=fp, values=(short, fmt_time(lap.time) if lap and lap.time else "-", mark), tags=tag)
        self.show_cmp()

    def pick(self, which):
        sel = self.tree.selection()
        if not sel:
            return
        if which == "A":
            self.A = sel[0]
            if self.B == self.A:
                self.B = None
        else:
            self.B = None if sel[0] == self.A else sel[0]
        self.fill_tree()
        self.after_select()

    def right_pick(self, e):
        iid = self.tree.identify_row(e.y)
        if iid:
            self.tree.selection_set(iid)
            self.pick("B")

    def show_cmp(self):
        parts = []
        for tag, fp in (("A", self.A), ("B", self.B)):
            if fp in self.ext:
                parts.append(f"{tag}: {self.ext[fp][1]}")
        self.cmp_lbl.configure(text="\n".join(parts))

    def clear_ext(self):
        self.ext = {}
        if self.A not in self.files:
            self.A = None
            self.set_default_a()
        if self.B not in self.files:
            self.B = None
        self.fill_tree()
        self.after_select()

    def pick_other(self):
        """Окно выбора круга из другой сессии (по умолчанию — той же трассы): круг становится A или B."""
        cur = read_json(self.session).get("track") if self.session else None
        win = tk.Toplevel(self)
        win.title(tr("Круг из другой сессии"))
        win.configure(bg=UI_BG)
        win.geometry("760x420")
        win.transient(self.winfo_toplevel())
        same = tk.BooleanVar(value=bool(cur))
        top = ttk.Frame(win)
        top.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Checkbutton(top, text=tr("Только эта трасса") + (f" ({cur})" if cur else ""), variable=same, command=lambda: fill_sess()).pack(side="left")
        body = ttk.Frame(win)
        body.pack(fill="both", expand=True, padx=10, pady=4)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)
        sl = tk.Listbox(body, bg=UI_FIELD, fg=UI_FG, selectbackground=UI_ACCENT, selectforeground=UI_ACCENT_FG, highlightthickness=0,
                        relief="flat", activestyle="none", exportselection=False, font=("Segoe UI", 10))
        sl.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        lt = ttk.Treeview(body, columns=("lap", "time"), show="headings", selectmode="browse")
        lt.heading("lap", text=tr("Круг"))
        lt.heading("time", text=tr("Время"))
        lt.column("lap", width=60, anchor="center", stretch=False)
        lt.column("time", width=100, anchor="e")
        lt.grid(row=0, column=1, sticky="nsew")
        state = {"sess": [], "laps": {}}

        def fill_sess():
            sl.delete(0, "end")
            state["sess"] = compare_sessions(cur if same.get() else None, skip=self.session)
            for _, label, _ in state["sess"]:
                sl.insert("end", label)
            lt.delete(*lt.get_children())
            if not state["sess"]:
                sl.insert("end", tr("Нет других сессий с телеметрией"))

        def on_sess(e=None):
            sel = sl.curselection()
            lt.delete(*lt.get_children())
            if not sel or sel[0] >= len(state["sess"]):
                return
            path, label, d = state["sess"][sel[0]]
            laps = session_laps(path)
            best = min((t for _, _, t, bad in laps if t and not bad), default=None)
            state["laps"] = {}
            for no, fp, t, bad in laps:
                state["laps"][fp] = (no, label, path)
                lt.insert("", "end", iid=fp, values=(no, (fmt_time(t) if t else "-") + (" ★" if t and t == best and not bad else "")))

        def choose(which):
            sel = lt.selection()
            if not sel:
                return
            fp = sel[0]
            no, label, path = state["laps"][fp]
            st = label.split(" · ")[0]
            self.ext[fp] = (f"{st[:5]}·{no}", f"{label} · круг {no}")
            if which == "A":
                self.A = fp
                if self.B == fp:
                    self.B = None
            else:
                self.B = fp
                if self.A == fp:
                    self.A = None
            self.fill_tree()
            self.after_select()
            win.destroy()

        sl.bind("<<ListboxSelect>>", on_sess)
        lt.bind("<Double-1>", lambda e: choose("B"))
        bot = ttk.Frame(win)
        bot.pack(fill="x", padx=10, pady=10)
        ttk.Button(bot, text=tr("Закрыть"), command=win.destroy).pack(side="right")
        ttk.Button(bot, text=tr("Взять как B"), command=lambda: choose("B"), style="Accent.TButton").pack(side="right", padx=6)
        ttk.Button(bot, text=tr("Взять как A"), command=lambda: choose("A")).pack(side="right")
        fill_sess()

    def best_to_a(self):
        cand = [(l.time, fp) for _, fp, l in self.items if l and l.time and not l.pit and not l.partial]
        if cand:
            self.A = min(cand)[1]
            if self.B == self.A:
                self.B = None
            self.fill_tree()
            self.after_select()

    def clear_b(self):
        self.B = None
        self.fill_tree()
        self.after_select()

    def lap(self, fp):
        return load_tlap(fp) if fp else None

    def after_select(self):
        a = self.lap(self.A)
        b = self.lap(self.B)
        ln = max((x.length for x in (a, b) if x), default=0.0)
        self.full = (0.0, max(100.0, ln))
        self.view = self.full
        self.cur_d = None
        self.draw_map()
        self.redraw()
        if getattr(self, "track", None) is not None:
            self.track.reload()

    def open_track(self):
        if getattr(self, "track", None) is not None:
            self.close_track()
            return
        host = self.stats.track_host
        self.track = TrackPanel(host, self)
        self.track.pack(fill="both", expand=True)
        self.stats.show_track(True)
        self.track_btn.configure(text=tr("◂ Сессии"))

    def close_track(self):
        tp = getattr(self, "track", None)
        if tp is None:
            return
        self.track = None
        tp.shutdown()
        tp.destroy()
        self.stats.show_track(False)
        self.track_btn.configure(text=tr("Трасса 3D ▸"))

    def strips_changed(self):
        self.on = [k for k, _, _, _ in STRIPS if self.strip_vars[k].get()] or ["spd"]
        self.app.cfg["tel_strips"] = list(self.on)
        self.app.save_cfg()
        self.redraw()

    # ---- карта
    def draw_map(self):
        m = self.map
        m.delete("all")
        a = self.lap(self.A)
        self.mapxf = None
        if not a or a.n < 10:
            m.create_text(115, 95, text=tr("Нет данных"), fill=UI_DIM)
            return
        xs, zs = a.c["x"], a.c["z"]
        pts = [(x, z, v) for x, z, v in zip(xs, zs, a.c["spd"]) if x or z]
        if len(pts) < 5:
            return
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        z0, z1 = min(p[1] for p in pts), max(p[1] for p in pts)
        W, H, pad = 230, 190, 12
        k = min((W - 2 * pad) / max(1.0, x1 - x0), (H - 2 * pad) / max(1.0, z1 - z0))
        ox, oy = (W - (x1 - x0) * k) / 2, (H - (z1 - z0) * k) / 2
        self.mapxf = lambda x, z: (ox + (x - x0) * k, oy + (z1 - z) * k)
        vlo, vhi = min(p[2] for p in pts), max(p[2] for p in pts)
        step = max(1, len(pts) // 400)
        for i in range(0, len(pts) - step, step):
            p, q = pts[i], pts[i + step]
            ax, ay = self.mapxf(p[0], p[1])
            bx, by = self.mapxf(q[0], q[1])
            m.create_line(ax, ay, bx, by, fill=speed_color(p[2], vlo, vhi), width=3, capstyle="round")
        sd = lap_sector_dists(self.A, a)
        for d, label, col in sector_marks(sd):
            x1, z1 = a.at("x", d - 6), a.at("z", d - 6)
            x2, z2 = a.at("x", d + 6), a.at("z", d + 6)
            px_, py_ = self.mapxf(a.at("x", d), a.at("z", d))
            u, v = self.mapxf(x2, z2)[0] - self.mapxf(x1, z1)[0], self.mapxf(x2, z2)[1] - self.mapxf(x1, z1)[1]
            h = math.hypot(u, v) or 1.0
            nx, ny = -v / h, u / h
            m.create_line(px_ - nx * 7, py_ - ny * 7, px_ + nx * 7, py_ + ny * 7, fill=col, width=3)
            m.create_text(px_ + nx * 17, py_ + ny * 17, text=label, fill=col, font=("Segoe UI", 8, "bold"))

    # ---- график
    def active_strips(self):
        return [s for s in STRIPS if s[0] in self.on and (not (s[0] == "delta" or s[0] in DIFF_STRIPS) or (self.A and self.B))]

    def redraw(self):
        c = self.cv
        c.delete("all")
        W, H = max(300, c.winfo_width()), max(160, c.winfo_height())
        a, b = self.lap(self.A), self.lap(self.B)
        self.geom = None
        if not a or a.n < 10:
            msg = tr("Телеметрии этой сессии пока нет.") if not self.items else tr("Выберите круг слева.")
            c.create_text(W / 2, H / 2 - 12, text=msg, fill=UI_FG, font=("Segoe UI", 11))
            if not self.items:
                c.create_text(W / 2, H / 2 + 14, text=tr("Она пишется оверлеем в папку stats/tel, пока включён переключатель в настройках лаунчера."),
                              fill=UI_DIM, font=("Segoe UI", 9))
            return
        strips = self.active_strips()
        L, R, T, Bm = 64, 12, 20, 22
        sh = (H - T - Bm) / max(1, len(strips))
        x0, x1 = self.view
        px = lambda d: L + (W - L - R) * (d - x0) / max(1e-6, x1 - x0)
        self.geom = (L, R, T, Bm, sh, strips, W, H, px)
        step = nice_step(x1 - x0)
        d = math.ceil(x0 / step) * step
        grid_x = []
        while d <= x1:
            grid_x.append(d)
            d += step
        ndraw = int(W * 1.2)
        for i, (key, title, series, fixed) in enumerate(strips):
            y0, y1 = T + i * sh, T + (i + 1) * sh - 4
            c.create_rectangle(L, y0, W - R, y1, fill=UI_BG, outline=UI_BORDER)
            for gx in grid_x:
                c.create_line(px(gx), y0, px(gx), y1, fill=UI_BORDER)
            curves = self.strip_curves(key, series, a, b)
            vals = [v for cv_ in curves for v in cv_[3]]
            if fixed:
                lo, hi = fixed
            elif vals:
                lo, hi = min(vals), max(vals)
                if key == "gear":
                    lo, hi = 0, max(hi, 1) + 0.5
                elif key == "delta" or key == "dspd":
                    m = max(abs(lo), abs(hi), 0.05)
                    lo, hi = -m, m
                else:
                    pad = max((hi - lo) * 0.08, 0.5)
                    lo, hi = lo - pad, hi + pad
            else:
                lo, hi = 0.0, 1.0
            self.strip_range = getattr(self, "strip_range", {})
            self.strip_range[key] = (lo, hi)
            py = lambda v, y0=y0, y1=y1, lo=lo, hi=hi: y1 - (y1 - y0) * (v - lo) / max(1e-9, hi - lo)
            mid = (lo + hi) / 2
            c.create_line(L, py(mid), W - R, py(mid), fill=UI_BORDER, dash=(2, 4))
            for v, yy, an in ((hi, y0 + 7, "e"), (lo, y1 - 7, "e")):
                c.create_text(L - 5, yy, text=f"{v:.0f}" if abs(hi - lo) > 8 else f"{v:.2f}", fill=UI_DIM, anchor=an, font=("Segoe UI", 8))
            if key == "delta" or key in DIFF_STRIPS:
                c.create_line(L, py(0), W - R, py(0), fill=UI_DIM)
            for dist, ys, col, vv, dashed in [(cv_[0], cv_[1], cv_[2], cv_[3], cv_[4]) for cv_ in curves]:
                self.poly(c, dist, ys, px, py, x0, x1, ndraw, col, dashed)
        for gx in grid_x:
            c.create_text(px(gx), H - 9, text=f"{gx:.0f}", fill=UI_DIM, font=("Segoe UI", 8))
        c.create_text(W - R, H - 9, text="м", fill=UI_DIM, anchor="e", font=("Segoe UI", 8))
        self.draw_cursor()

    def strip_curves(self, key, series, a, b):
        """[(дистанции, значения (экранные), цвет, значения для масштаба, штрих)]"""
        out = []
        if key in DIFF_STRIPS:
            if a and b:
                for col, color, sc in DIFF_STRIPS[key]:
                    ds, ys = [], []
                    for i in range(0, a.n, max(1, a.n // 800)):
                        dd = a.c["d"][i]
                        vb = b.at(col, dd)
                        if vb is not None:
                            ds.append(dd)
                            ys.append((vb - a.c[col][i]) * sc)
                    out.append((ds, ys, color, ys, False))
            return out
        if key == "delta":
            if a and b:
                ds, ys = [], []
                for i in range(0, a.n, max(1, a.n // 800)):
                    dd = a.c["d"][i]
                    tb = b.at("t", dd)
                    if tb is not None:
                        ds.append(dd)
                        ys.append(tb - a.c["t"][i])
                out.append((ds, ys, "#ff5a4f", ys, False))
            return out
        for col, label, color, sc in series:
            for lap, dashed, defcol in ((a, False, COL_A), (b, True, COL_B)):
                if not lap:
                    continue
                if len(series) == 1:
                    ccol, dashed_ = defcol, False
                else:
                    ccol, dashed_ = color, dashed
                ys = [v * sc for v in lap.c[col]]
                out.append((lap.c["d"], ys, ccol, ys, dashed_))
        return out

    def poly(self, c, ds, ys, px, py, x0, x1, ndraw, col, dashed):
        if not ds:
            return
        i0 = max(0, bisect.bisect_left(ds, x0) - 1)
        i1 = min(len(ds), bisect.bisect_right(ds, x1) + 1)
        step = max(1, (i1 - i0) // ndraw)
        pts = []
        for i in range(i0, i1, step):
            pts += [px(ds[i]), py(ys[i])]
        if len(pts) >= 4:
            c.create_line(*pts, fill=col, width=1.6, dash=(4, 3) if dashed else ())

    # ---- курсор, масштаб, сдвиг
    def clear_cursor(self):
        self.cur_d = None
        self.draw_cursor()

    def draw_cursor(self):
        c = self.cv
        c.delete("cur")
        self.map.delete("mapcur")
        if self.geom is None:
            return
        L, R, T, Bm, sh, strips, W, H, px = self.geom
        a, b = self.lap(self.A), self.lap(self.B)
        d = self.cur_d
        x = px(d) if d is not None else -1
        if d is None or not (L <= x <= W - R):
            for i, (key, title, series, fixed) in enumerate(strips):
                c.create_text(L + 8, T + i * sh + 8, text=tr(title), fill=UI_DIM, anchor="w", font=("Segoe UI", 8), tags="cur")
            return
        c.create_line(x, T, x, H - Bm, fill=UI_FG, tags="cur")
        if getattr(self, "track", None) is not None:
            self.track.on_chart(d)
        for i, (key, title, series, fixed) in enumerate(strips):
            y0 = T + i * sh
            parts = []
            if key in DIFF_STRIPS:
                for col, color, sc in DIFF_STRIPS[key]:
                    va, vb = (a.at(col, d) if a else None), (b.at(col, d) if b else None)
                    if va is not None and vb is not None:
                        lab = {"thr": "газ ", "brk": "тормоз "}.get(col, "")
                        parts.append(f"{lab}{(vb - va) * sc:+.0f}")
            elif key == "delta":
                tb = b.at("t", d) if b else None
                ta = a.at("t", d) if a else None
                if tb is not None and ta is not None:
                    parts.append(f"{tb - ta:+.3f}")
            else:
                for col, label, color, sc in series:
                    for lap, tag in ((a, "A"), (b, "B")):
                        if lap:
                            v = lap.at(col, d)
                            if v is not None:
                                s = f"{v * sc:.0f}" if col in ("spd", "rpm", "gear", "thr", "brk", "clu", "str") or abs(v * sc) >= 100 else f"{v * sc:.1f}"
                                parts.append((label + " " if label else "") + s + (tag.lower() if False else ""))
            txt = tr(title.split(",")[0]) + ":  " + "  |  ".join(parts)
            c.create_text(L + 8, y0 + 8, text=txt, fill=UI_FG, anchor="w", font=("Segoe UI Semibold", 9), tags="cur")
        ta = a.at("t", d) if a else None
        tb = b.at("t", d) if b else None
        info = f"{d:.0f} м"
        if ta is not None:
            info += f"   A {ta:.2f} с"
        if tb is not None:
            info += f"   B {tb:.2f} с"
        c.create_text(L, 9, text=info, fill=UI_ACCENT, anchor="w", font=("Segoe UI Semibold", 9), tags="cur")
        if self.mapxf:
            for lap, col in ((a, COL_A), (b, COL_B)):
                if lap:
                    mx, mz = lap.at("x", d), lap.at("z", d)
                    if mx is not None:
                        qx, qy = self.mapxf(mx, mz)
                        self.map.create_oval(qx - 5, qy - 5, qx + 5, qy + 5, fill=col, outline="#ffffff", tags="mapcur")

    def on_motion(self, e):
        if self.geom is None or self._drag:
            return
        L, R, T, Bm, sh, strips, W, H, px = self.geom
        x0, x1 = self.view
        if e.x < L or e.x > W - R:
            return
        self.cur_d = x0 + (x1 - x0) * (e.x - L) / max(1, W - L - R)
        self.draw_cursor()

    def on_wheel(self, e, direction=None):
        if self.geom is None:
            return
        up = (direction > 0) if direction is not None else e.delta > 0
        L, R, T, Bm, sh, strips, W, H, px = self.geom
        x0, x1 = self.view
        f = min(1.0, max(0.0, (e.x - L) / max(1, W - L - R)))
        pivot = x0 + (x1 - x0) * f
        k = 0.8 if up else 1.25
        n0, n1 = pivot - (pivot - x0) * k, pivot + (x1 - pivot) * k
        lo, hi = self.full
        if n1 - n0 >= hi - lo:
            n0, n1 = lo, hi
        elif n1 - n0 < 40:
            return
        else:
            if n0 < lo:
                n0, n1 = lo, lo + (n1 - n0)
            if n1 > hi:
                n0, n1 = hi - (n1 - n0), hi
        self.view = (n0, n1)
        self.redraw()

    def on_press(self, e):
        self._drag = (e.x, self.view)

    def on_drag(self, e):
        if not self._drag or self.geom is None:
            return
        L, R, T, Bm, sh, strips, W, H, px = self.geom
        sx, (v0, v1) = self._drag
        span = v1 - v0
        dd = -(e.x - sx) * span / max(1, W - L - R)
        lo, hi = self.full
        n0, n1 = v0 + dd, v1 + dd
        if n0 < lo:
            n0, n1 = lo, lo + span
        if n1 > hi:
            n0, n1 = hi - span, hi
        self.view = (n0, n1)
        self.redraw()

    def reset_view(self):
        self._drag = None
        self.view = self.full
        self.redraw()

    # ---- экспорт и i2 Pro
    def load_files(self):
        paths = filedialog.askopenfilenames(parent=self, title=tr("Файлы телеметрии"),
                                            filetypes=[(tr("Телеметрия"), "*.ld *.gz *.csv"), ("MoTeC .ld", "*.ld"),
                                                       (tr("Круги оверлея"), "*.gz *.csv"), (tr("Все файлы"), "*.*")])
        if not paths:
            return
        try:
            lds = [p for p in paths if p.lower().endswith(".ld")]
            made = [import_ld_file(p) for p in lds]
            others = [p for p in paths if not p.lower().endswith(".ld")]
            if others:
                made.append(import_lap_files(others))
        except Exception as e:
            mb_error("Не удалось загрузить", str(e))
            return
        self.stats.reload(keep=False)
        if made:
            idx = next((i for i, (pp, _) in enumerate(self.stats.sessions) if pp == made[-1]), 0)
            self.stats.lst.selection_clear(0, "end")
            self.stats.lst.selection_set(idx)
            self.stats.on_select()
        self.msg.config(text=tr("Загружено сессий: ") + str(len(made)))

    def export_csv(self):
        a = self.lap(self.A)
        if not a:
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialdir=tel_folder(self.session),
                                            initialfile=f"lap{a.lap:03d}.csv", filetypes=[("CSV", "*.csv")])
        if path:
            try:
                export_lap_csv(path, a)
                self.msg.config(text=tr("Сохранено: ") + path)
            except OSError as e:
                mb_error("Не удалось сохранить", str(e))

    def build_ld(self, path, done):
        sess = self.stats.current[1] if self.stats.current else {}
        sp = self.session

        def work():
            try:
                data = resample_session(sp, 20.0)
                if not data["lapno"]:
                    raise ValueError(tr("Нет целых кругов с телеметрией."))
                write_ld(path, data, 20.0, driver=sess.get("driver", ""), vehicle=sess.get("car", ""), venue=sess.get("track", ""),
                         comment=session_title(sess) if sess else "")
                err = ""
            except Exception as ex:
                err = str(ex)
            try:
                self.after(0, lambda: done(err))
            except (RuntimeError, tk.TclError):
                pass
        self.msg.config(text=tr("Собираю файл .ld…"))
        threading.Thread(target=work, daemon=True).start()

    def export_ld(self):
        if not self.session or not self.items:
            mb_info("Экспорт", "В этой сессии нет телеметрии.")
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".ld", initialdir=tel_folder(self.session),
                                            initialfile=os.path.splitext(os.path.basename(self.session))[0] + ".ld", filetypes=[("MoTeC", "*.ld")])
        if not path:
            return

        def done(err):
            self.msg.config(text=(tr("Сохранено: ") + path) if not err else tr("Ошибка: ") + err)
        self.build_ld(path, done)

    def open_i2(self):
        exe = str(self.app.cfg.get("i2_path", "")).strip()
        if not exe or not os.path.isfile(exe):
            mb_info("MoTeC i2 Pro", "Укажите путь к i2.exe в «Настройки лаунчера» → «Телеметрия».")
            return
        if not self.session or not self.items:
            mb_info("MoTeC i2 Pro", "В этой сессии нет телеметрии.")
            return
        path = os.path.join(tel_folder(self.session), os.path.splitext(os.path.basename(self.session))[0] + ".ld")

        def done(err):
            if err:
                self.msg.config(text=tr("Ошибка: ") + err)
                return
            try:
                subprocess.Popen([exe, path], creationflags=NO_WINDOW)
                self.msg.config(text=tr("Открыто в i2 Pro: ") + path)
            except OSError as e:
                mb_error("Не удалось запустить", str(e))
        self.build_ld(path, done)


class StatsPage(ttk.Frame):
    """Вкладка «Статистика»: сохранённые сессии, круги, сектора, топливо, шины, скорость."""

    def __init__(self, parent, app):
        super().__init__(parent, padding=12)
        self.app = app
        self.sessions, self.current, self._mtime = [], None, 0.0
        self.subject, self.shown, self._rrows = None, None, []
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        left = self.left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 14))
        self.track_host = ttk.Frame(self)
        ttk.Label(left, text="Сессии", style="Head.TLabel").pack(anchor="w")
        lbox = RoundBox(left, radius=12, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.35), fillh=True)
        lbox.pack(fill="both", expand=True, pady=(4, 8))
        self.lst = tk.Listbox(lbox.inner, width=40, height=24, bg=UI_BG, fg=UI_FG, selectbackground=UI_ACCENT,
                              selectforeground=UI_ACCENT_FG, highlightthickness=0,
                              relief="flat", activestyle="none", exportselection=False, font=("Segoe UI", 10))
        self.lst.pack(fill="both", expand=True, padx=4, pady=4)
        self.lst.bind("<<ListboxSelect>>", lambda e: self.on_select())
        ttk.Button(left, text="Обновить", command=self.reload).pack(fill="x", pady=2)
        ttk.Button(left, text="Экспорт в CSV…", command=self.export).pack(fill="x", pady=2)
        ttk.Button(left, text="Все сессии в один CSV…", command=self.export_all).pack(fill="x", pady=2)
        ttk.Button(left, text="Удалить сессию", command=self.delete).pack(fill="x", pady=2)
        ttk.Button(left, text="Открыть папку статистики", command=self.open_dir).pack(fill="x", pady=2)
        ttk.Button(left, text="Очистить папку статистики", command=self.clear_all).pack(fill="x", pady=2)

        right = ttk.Frame(self)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)
        self.title = ttk.Label(right, text="Статистика сессий", style="Title.TLabel")
        self.title.grid(row=0, column=0, sticky="w")
        ibar = ttk.Frame(right)
        ibar.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        self.info = ttk.Label(ibar, text="", style="Dim.TLabel")
        self.info.pack(side="left")
        self.back_btn = ttk.Button(ibar, text=tr("← Мои круги"), command=lambda: self.pick_subject(None))
        self.view_btns = {}
        for k, name in (("tel", "Телеметрия"), ("res", "Результаты"), ("laps", "Круги")):
            self.view_btns[k] = ttk.Button(ibar, text=tr(name), command=lambda k=k: self.set_view(k))
            self.view_btns[k].pack(side="right", padx=(4, 0))
        self.vmode = "laps"
        tbox = RoundBox(right, radius=12, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.35), fillh=True)
        tbox.grid(row=2, column=0, sticky="nsew")
        wrap = ttk.Frame(tbox.inner)
        wrap.pack(fill="both", expand=True, padx=2, pady=2)
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(wrap, columns=[k for k, _, _, _ in STAT_COLS], show="headings", height=8)
        for k, name, w, anchor in STAT_COLS:
            self.tree.heading(k, text=tr(name))
            self.tree.column(k, width=w, minwidth=w, anchor=anchor, stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = self.sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        sbx = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        sbx.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=sbx.set)
        self.rtree = ttk.Treeview(wrap, columns=[k for k, _, _, _ in self.RES_COLS], show="headings", height=8)
        for k, name, w, anchor in self.RES_COLS:
            self.rtree.heading(k, text=tr(name))
            grow = k in ("driver", "cls", "car", "state")
            self.rtree.column(k, width=w, minwidth=(40 if grow else min(w, 44)), anchor=anchor, stretch=grow)
        self.rtree.bind("<<TreeviewSelect>>", self.on_result_pick)
        self.rtree.tag_configure("me", foreground=UI_ACCENT)
        self.rtree.tag_configure("gone", foreground=UI_DIM)
        self.rtree.tag_configure("bestlap", foreground="#b04dff")
        self.rtree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("best", foreground="#b04dff")
        self.tree.tag_configure("pit", foreground=UI_DIM)
        self.tree.tag_configure("sum", foreground=UI_ACCENT)
        self.wrap = tbox
        self.tel = TelemetryView(right, self)
        self.cards = ttk.Frame(right)
        self.cards.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        tabs = ttk.Frame(right)
        tabs.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.ctab, self.tab_btns, self._plot = "time", {}, None
        for k, name in self.CHART_TABS:
            self.tab_btns[k] = ttk.Button(tabs, text=name, command=lambda k=k: self.set_tab(k))
            self.tab_btns[k].pack(side="left", padx=(0, 4))
        self.tabs = tabs
        self.chart = tk.Canvas(right, height=230, bg=UI_FIELD, highlightthickness=1, highlightbackground=UI_BORDER)
        self.chart.grid(row=5, column=0, sticky="ew", pady=(4, 0))
        self.chart.bind("<Configure>", lambda e: self.draw_chart())
        self.chart.bind("<Motion>", self.chart_hover)
        self.chart.bind("<Leave>", lambda e: self.chart.delete("hover"))
        self.msg = ttk.Label(right, text="", style="Dim.TLabel")
        self.msg.grid(row=6, column=0, sticky="w", pady=(4, 0))
        self.reload()

    # ---- данные
    def reload(self, keep=True, session_path=None):
        previous = self.current[0] if self.current else None
        sel = session_path if session_path is not None else (previous if keep else None)
        self.sessions = load_sessions()
        self.lst.delete(0, "end")
        for path, d in self.sessions:
            n = len(d.get("laps", []))
            self.lst.insert("end", f"{d.get('started', '')[5:16]}  {session_title(d)}  ({n})")
        if not self.sessions:
            self.current = None
            self.show(None)
            return
        idx = next((i for i, (p, _) in enumerate(self.sessions) if p == sel), 0)
        self.lst.selection_clear(0, "end")
        self.lst.selection_set(idx)
        self.lst.see(idx)
        self.current = self.sessions[idx]
        if session_path is not None or self.current[0] != previous:
            self.subject = None
        if session_path is not None:
            self.vmode = "laps"
        self.show(self.current[1])

    RES_COLS = [("pos", "Поз", 40, "center"), ("cpos", "В классе", 66, "center"), ("number", "№", 40, "center"),
                ("driver", "Пилот", 150, "w"), ("cls", "Класс", 70, "w"), ("car", "Машина", 170, "w"),
                ("laps", "Круги", 50, "center"), ("best", "Лучший", 78, "e"), ("last", "Последний", 78, "e"),
                ("state", "Статус", 70, "w")]

    def show_track(self, on):
        """Панель трассы занимает место списка сессий; список возвращается при закрытии панели."""
        if on:
            self.left.grid_remove()
            self.track_host.grid(row=0, column=0, sticky="ns", padx=(0, 14))
        else:
            self.track_host.grid_remove()
            self.left.grid(row=0, column=0, sticky="ns", padx=(0, 14))

    def set_view(self, k):
        self.vmode = k
        self.apply_view()

    def apply_view(self):
        res = self.vmode == "res"
        tel = self.vmode == "tel"
        if tel:
            for w in (self.wrap, self.cards, self.tabs, self.chart):
                w.grid_remove()
            self.tel.grid(row=2, column=0, rowspan=4, sticky="nsew")
            if self.current:
                self.tel.set_session(self.current[0], self.current[1])
            else:
                self.tel.set_session(None, None)
        else:
            self.tel.close_track()
            self.tel.grid_remove()
            for w in (self.wrap, self.cards, self.tabs, self.chart):
                w.grid()
        for k, b in self.view_btns.items():
            b.configure(style="Accent.TButton" if k == self.vmode else "TButton")
        if tel:
            return
        if res:
            self.tree.grid_remove()
            self.rtree.grid(row=0, column=0, sticky="nsew")
            self.sb.configure(command=self.rtree.yview)
        else:
            self.rtree.grid_remove()
            self.tree.grid(row=0, column=0, sticky="nsew")
            self.sb.configure(command=self.tree.yview)
        for k, b in self.view_btns.items():
            b.configure(style="Accent.TButton" if k == self.vmode else "TButton")

    def fill_results(self, d):
        for i in self.rtree.get_children():
            self.rtree.delete(i)
        rows = [r for r in (d.get("results") or []) if isinstance(r, dict)] if d else []
        self._rrows = rows
        bests = [r["best"] for r in rows if isinstance(r.get("best"), (int, float)) and r["best"] > 0]
        top = min(bests) if bests else None
        for r in rows:
            tags = []
            if r.get("player"):
                tags.append("me")
            elif r.get("present") is False:
                tags.append("gone")
            if top and r.get("best") == top:
                tags.append("bestlap")
            state = tr("в боксах") if r.get("pit") and r.get("present", True) else (tr("уехал") if r.get("present") is False else tr("на трассе"))
            self.rtree.insert("", "end", iid=str(rows.index(r)), tags=tags, values=[
                r.get("pos", ""), r.get("cpos", ""), r.get("number", ""), r.get("driver", ""), r.get("cls", ""),
                r.get("car", ""), r.get("laps", ""), fmt_time(r.get("best")) if r.get("best") else "-",
                fmt_time(r.get("last")) if r.get("last") else "-", state])
        if not rows and d is not None:
            self.rtree.insert("", "end", values=["", "", "", tr("Результаты появятся, когда оверлей запишет эту сессию"), "", "", "", "", "", ""])

    def on_result_pick(self, e=None):
        sel = self.rtree.selection()
        if not sel or not sel[0].isdigit() or int(sel[0]) >= len(self._rrows) or not self.current:
            return
        r = self._rrows[int(sel[0])]
        d = self.current[1]
        if r.get("player") or not r.get("key"):
            self.pick_subject(None)
            return
        if driver_view(d, r["key"]) is None:
            self.msg.config(text=tr("Для этого пилота нет записи кругов: она ведётся в сессиях, записанных версией 2.5.2 и новее."))
            return
        self.pick_subject(r["key"])

    def pick_subject(self, key):
        self.subject = key
        self.vmode = "laps"
        if self.current:
            self.show(self.current[1])

    def set_tab(self, k):
        self.ctab = k
        self.draw_chart()

    def on_select(self):
        sel = self.lst.curselection()
        if sel and sel[0] < len(self.sessions):
            if self.current is None or self.sessions[sel[0]][0] != self.current[0]:
                self.subject = None
            self.current = self.sessions[sel[0]]
            self.show(self.current[1])

    def auto_refresh(self):
        """Дёргается лаунчером: подхватывает новые круги, пока открыта вкладка."""
        try:
            files = [os.path.join(STATS_DIR, n) for n in os.listdir(STATS_DIR) if n.lower().endswith(".json")]
            newest = max((os.path.getmtime(f) for f in files), default=0.0)
        except OSError:
            newest = 0.0
        if newest != self._mtime:
            self._mtime = newest
            self.reload()

    def show(self, d):
        for i in self.tree.get_children():
            self.tree.delete(i)
        for w in self.cards.winfo_children():
            w.destroy()
        self.fill_results(d)
        base = d
        d = driver_view(d, self.subject) if (d is not None and self.subject) else d
        if d is None and base is not None:
            self.subject = None
            d = base
        self.shown = d
        if self.subject:
            self.back_btn.pack(side="right", padx=(4, 0))
        else:
            self.back_btn.pack_forget()
        self.apply_view()
        if d is None:
            self.title.config(text=tr("Статистика сессий"))
            self.info.config(text=tr("Пока пусто. Статистика пишется, пока работает оверлей: каждый круг сохраняется в папку stats."))
            self.draw_chart()
            return
        self.title.config(text=session_title(d) + (f" — {d.get('driver', '')}" if self.subject else ""))
        self.info.config(text=f"{d.get('car', '')}   {d.get('cls', '')}   {tr('начало')}: {d.get('started', '')}")
        sm = summarize(d)
        laps = [x for x in d["laps"] if isinstance(x, dict)]
        for x in laps:
            tags = []
            if x.get("time") and x["time"] == sm["best"]:
                tags.append("best")
            if x.get("pit"):
                tags.append("pit")
            self.tree.insert("", "end", values=lap_row(x), tags=tags)
        if laps:
            self.tree.see(self.tree.get_children()[-1])
        bs = sm["best_s"]
        self.tree.insert("", "end", values=["", tr("лучшее"), fmt_time(bs[0], True), fmt_time(bs[1], True), fmt_time(bs[2], True)] + [""] * (len(STAT_COLS) - 5), tags=["sum"])
        cards = [("Круги", str(sm["laps"])), ("Лучший круг", fmt_time(sm["best"])), ("Средний (без пит)", fmt_time(sm["avg"])),
                 ("Топливо, л/круг", fmt_num(sm["fuel"], 2)), ("Износ шин, %/круг", fmt_num(sm["wear"], 2)),
                 ("Макс. скорость", fmt_num(sm["vmax"], 0, " км/ч")), ("Мин. скорость", fmt_num(sm["vmin"], 0, " км/ч"))]
        for i, (name, val) in enumerate(cards):
            box = tk.Frame(self.cards, bg=UI_PANEL, padx=10, pady=5, highlightthickness=1, highlightbackground=UI_BORDER)
            box.grid(row=0, column=i, padx=(0, 6), sticky="w")
            tk.Label(box, text=tr(name), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 8)).pack(anchor="w")
            tk.Label(box, text=tr(val) if val.endswith("км/ч") else val, bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 12)).pack(anchor="w")
        self.draw_chart()

    CHART_TABS = [("time", "Время круга"), ("sect", "Сектора"), ("fuel", "Топливо"), ("tyres", "Остаток шин"),
                  ("wear", "Износ за круг"), ("speed", "Скорость")]

    def chart_series(self, d, tab):
        """Ряды для графика: [(имя, цвет, [(круг, значение|None)])], форматтер значений, подпись оси."""
        laps = [x for x in (d["laps"] if d else []) if isinstance(x, dict)]
        num = lambda v: v if isinstance(v, (int, float)) and v > 0 else None
        if tab == "time":
            return [("время круга", UI_ACCENT, [(x.get("lap"), None if x.get("pit") else num(x.get("time"))) for x in laps])], fmt_time
        if tab == "sect":
            cols = {"s1": "#ff5a4f", "s2": "#4da3ff", "s3": "#ffc107"}
            out = []
            for k in ("s1", "s2", "s3"):
                vals = [None if x.get("pit") else num(x.get(k)) for x in laps]
                best = min((v for v in vals if v), default=None)
                out.append((k.upper() + " к лучшему", cols[k], [(x.get("lap"), (v - best) if (v and best) else None) for x, v in zip(laps, vals)]))
            return out, lambda v: f"+{v:.2f}"
        if tab == "fuel":
            return [("расход за круг, л", "#2ee26d", [(x.get("lap"), None if x.get("pit") else num(x.get("fuel_used"))) for x in laps])], lambda v: f"{v:.2f}"
        if tab == "tyres":
            cols = ["#ff5a4f", "#4da3ff", "#ffc107", "#2ee26d"]
            out = []
            for i, n in enumerate(("FL", "FR", "RL", "RR")):
                out.append((n, cols[i], [(x.get("lap"), (x["tyres"][i] * 100) if isinstance(x.get("tyres"), list) and len(x["tyres"]) > i and isinstance(x["tyres"][i], (int, float)) else None) for x in laps]))
            return out, lambda v: f"{v:.0f}%"
        if tab == "wear":
            cols = ["#ff5a4f", "#4da3ff", "#ffc107", "#2ee26d"]
            out = []
            for i, n in enumerate(("FL", "FR", "RL", "RR")):
                out.append((n, cols[i], [(x.get("lap"), (x["tyre_used"][i] * 100) if isinstance(x.get("tyre_used"), list) and len(x["tyre_used"]) > i
                                          and isinstance(x["tyre_used"][i], (int, float)) and not x.get("pit") else None) for x in laps]))
            return out, lambda v: f"{v:.2f}%"
        return [("Vmax", "#ff5a4f", [(x.get("lap"), num(x.get("vmax"))) for x in laps]),
                ("Vmin", "#4da3ff", [(x.get("lap"), num(x.get("vmin"))) for x in laps])], lambda v: f"{v:.0f}"

    def draw_chart(self):
        c = self.chart
        c.delete("all")
        for i, (k, name) in enumerate(self.CHART_TABS):
            self.tab_btns[k].configure(style="Accent.TButton" if k == self.ctab else "TButton")
        d = self.shown
        W, H = max(300, c.winfo_width()), max(120, c.winfo_height())
        series, fmt = self.chart_series(d, self.ctab)
        laps = [x.get("lap") for x in (d["laps"] if d else []) if isinstance(x, dict)]
        vals = [v for _, _, pts in series for _, v in pts if v is not None]
        self._plot = None
        if len(laps) < 2 or len(vals) < 2:
            c.create_text(W / 2, H / 2, text=tr("График появится после двух кругов"), fill=UI_DIM)
            return
        lo, hi = min(vals), max(vals)
        if self.ctab == "sect":
            lo = 0.0
        pad = max((hi - lo) * 0.1, 0.05 if self.ctab in ("time", "sect", "fuel", "wear") else 1.0)
        lo, hi = (lo if self.ctab == "sect" else lo - pad), hi + pad
        if self.ctab == "tyres":
            hi = min(hi, 100.0)
        L, R, T, B = 58, 14, 24, 20
        px = lambda i: L + (W - L - R) * i / max(1, len(laps) - 1)
        py = lambda v: T + (H - T - B) * (1 - (v - lo) / (hi - lo))
        for g in range(5):                                           # сетка и подписи оси
            v = lo + (hi - lo) * g / 4
            y = py(v)
            c.create_line(L, y, W - R, y, fill=UI_BORDER)
            c.create_text(L - 6, y, text=fmt(v), fill=UI_DIM, anchor="e", font=("Segoe UI", 8))
        step = max(1, len(laps) // 12)
        for i, lap in enumerate(laps):
            if i % step == 0:
                c.create_text(px(i), H - 8, text=str(lap), fill=UI_DIM, font=("Segoe UI", 8))
        for i, x in enumerate([x for x in d["laps"] if isinstance(x, dict)]):   # пит-круги — пунктирные линии
            if x.get("pit"):
                c.create_line(px(i), T, px(i), H - B, fill=UI_DIM, dash=(3, 3))
                c.create_text(px(i), T - 8, text="PIT", fill=UI_DIM, font=("Segoe UI", 7))
        lx = L
        for name, col, pts in series:
            seg = []
            for i, (lap, v) in enumerate(pts):
                if v is None:
                    if len(seg) >= 4:
                        c.create_line(*seg, fill=col, width=2)
                    seg = []
                    continue
                seg += [px(i), py(v)]
                c.create_oval(px(i) - 3, py(v) - 3, px(i) + 3, py(v) + 3, fill=col, outline="")
            if len(seg) >= 4:
                c.create_line(*seg, fill=col, width=2)
            c.create_rectangle(lx, 6, lx + 10, 14, fill=col, outline="")
            c.create_text(lx + 14, 10, text=tr(name), fill=UI_FG, anchor="w", font=("Segoe UI", 8))
            lx += 40 + 7 * len(tr(name))
        if self.ctab == "time":                                       # линия лучшего круга
            best = min((v for _, v in series[0][2] if v), default=None)
            if best:
                c.create_line(L, py(best), W - R, py(best), fill="#b04dff", dash=(5, 3))
                c.create_text(W - R - 2, py(best) - 7, text=tr("лучший ") + fmt_time(best), fill="#b04dff", anchor="e", font=("Segoe UI", 8))
        self._plot = (series, fmt, laps, px, L, R, T, H - B)

    def chart_hover(self, e):
        c = self.chart
        c.delete("hover")
        if not self._plot:
            return
        series, fmt, laps, px, L, R, T, yb = self._plot
        if not (L <= e.x <= c.winfo_width() - R):
            return
        i = min(range(len(laps)), key=lambda k: abs(px(k) - e.x))
        x = px(i)
        c.create_line(x, T, x, yb, fill=UI_FG, tags="hover")
        lines = [f"{tr('Круг')} {laps[i]}"] + [f"{tr(n)}: {fmt(pts[i][1])}" for n, _, pts in series if pts[i][1] is not None]
        w = 14 + 7 * max(len(t) for t in lines)
        bx = x + 10 if x + 10 + w < c.winfo_width() else x - 10 - w
        c.create_rectangle(bx, T + 4, bx + w, T + 8 + 14 * len(lines), fill=UI_PANEL, outline=UI_BORDER, tags="hover")
        for k, t in enumerate(lines):
            c.create_text(bx + 6, T + 12 + 14 * k, text=t, fill=UI_FG, anchor="w", font=("Segoe UI", 8), tags="hover")

    # ---- действия
    def export(self):
        if not self.current:
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialdir=STATS_DIR,
                                            initialfile=os.path.splitext(os.path.basename(self.current[0]))[0] + ".csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            try:
                export_csv(path, self.shown or self.current[1])
                self.msg.config(text=tr("Сохранено: ") + path)
            except OSError as e:
                mb_error("Не удалось сохранить", str(e))

    def export_all(self):
        if not self.sessions:
            mb_info("Экспорт", "Пока нет сохранённых сессий.")
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialdir=STATS_DIR, initialfile="yassno-all-sessions.csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            try:
                export_all_csv(path, self.sessions)
                self.msg.config(text=tr("Сохранено: ") + path + "  —  " + tr("в Google Таблицах: Файл → Импортировать → Загрузка"))
            except OSError as e:
                mb_error("Не удалось сохранить", str(e))

    def delete(self):
        if not self.current:
            return
        if not mb_yesno("Удалить сессию", "Удалить выбранную сессию из статистики? Это нельзя отменить."):
            return
        try:
            os.remove(self.current[0])
        except OSError as e:
            mb_error("Не удалось удалить", str(e))
        self.current = None
        self.reload(keep=False)

    def clear_all(self):
        """Удаляет все сохранённые сессии и телеметрию из папки stats (сама папка остаётся)."""
        n, size = stats_dir_usage(STATS_DIR)
        if not n:
            mb_info("Статистика", "Папка статистики уже пуста.")
            return
        if not mb_yesno("Очистить статистику", f"Удалить все сохранённые сессии и телеметрию: {n} файлов, {size / 1048576:.1f} МБ?\n"
                                              "Это нельзя отменить."):
            return
        left = clear_stats_dir(STATS_DIR)
        self.current = None
        self.reload(keep=False)
        if left:
            mb_error("Очистка", f"Не удалось удалить файлов: {left}. Возможно, они открыты в другой программе.")

    def open_dir(self):
        try:
            os.makedirs(STATS_DIR, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(STATS_DIR)
        except OSError as e:
            mb_error("Не удалось открыть", str(e))


# ---------------------------------------------------------------------------
# главное окно
# ---------------------------------------------------------------------------
class SettingsPage(ttk.Frame):
    """Настройки самого лаунчера: тема, язык, запуск с Windows, трей и т.п."""
    THEMES = [("dark", "Тёмная"), ("light", "Светлая"), ("system", "Как в Windows"),
              ("pitwall", "Пит-уолл"), ("midnight", "Полночь"), ("copper", "Медь")]
    LANGS = [("ru", "Русский"), ("en", "English")]

    def __init__(self, parent, app):
        super().__init__(parent, padding=12)
        self.app = app
        cfg = app.cfg
        self.v = {
            "win_start": tk.BooleanVar(value=bool(cfg["win_start"])),
            "start_min": tk.BooleanVar(value=bool(cfg["start_min"])),
            "min_tray": tk.BooleanVar(value=bool(cfg["min_tray"])),
            "close_tray": tk.BooleanVar(value=bool(cfg["close_tray"])),
            "autostart": app.auto_var, "close_with_game": app.close_var, "launch_with_game": app.launch_var,
            "stop_on_exit": tk.BooleanVar(value=bool(cfg["stop_on_exit"])),
            "poll_sec": tk.DoubleVar(value=float(cfg["poll_sec"])),
            "telemetry": tk.BooleanVar(value=bool(cfg.get("telemetry", True))),
            "auto_update": tk.BooleanVar(value=bool(cfg.get("auto_update", True))),
            "intro_anim": tk.BooleanVar(value=bool(cfg.get("intro_anim", True))),
            "ui_anim": tk.BooleanVar(value=bool(cfg.get("ui_anim", True))),
            "perf_log": tk.BooleanVar(value=bool(cfg.get("perf_log", False))),
            "accent_by_game": tk.BooleanVar(value=bool(cfg.get("accent_by_game", True))),
            "shadows": tk.BooleanVar(value=bool(cfg.get("shadows", True))),
        }
        self.i2_var = tk.StringVar(value=str(cfg.get("i2_path", "")))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.ver_foot = ttk.Label(self, text="", style="Dim.TLabel")
        self.ver_foot.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.theme_var = tk.StringVar(value=tr(dict(self.THEMES)[cfg["theme"]]))
        self.lang_var = tk.StringVar(value=dict(self.LANGS)[cfg["lang"]])
        P = self.build_frame()                           # P[категория] — рамка, куда складываются разделы этой категории

        look = P["look"]
        look.columnconfigure(0, weight=3, uniform="appearance")
        look.columnconfigure(1, weight=2, uniform="appearance")
        appearance = ttk.Frame(look)
        appearance.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        box = section(appearance, "Внешний вид лаунчера")
        box.pack(fill="x", pady=(0, 10))
        ttk.Label(box, text="Тема лаунчера").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=4)
        cb = ttk.Combobox(box, textvariable=self.theme_var, values=[tr(n) for _, n in self.THEMES], state="readonly", width=24)
        cb.grid(row=0, column=1, sticky="w")
        cb.bind("<<ComboboxSelected>>", self.on_theme)
        ttk.Label(box, text="Язык").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=4)
        cb2 = ttk.Combobox(box, textvariable=self.lang_var, values=[n for _, n in self.LANGS], state="readonly", width=16)
        cb2.grid(row=1, column=1, sticky="w")
        cb2.bind("<<ComboboxSelected>>", self.on_lang)

        box = section(appearance, "Анимации и оформление")
        box.pack(fill="x", pady=(0, 10))
        self.tg(box, 0, "Анимация заставки при запуске лаунчера", "intro_anim")
        self.tg(box, 1, "Анимации интерфейса (плавные переходы, подсветка, статус)", "ui_anim")
        self.tg(box, 2, "Цвет интерфейса под выбранную игру", "accent_by_game")
        self.tg(box, 3, "Тени у карточек (со следующего запуска лаунчера)", "shadows")
        preview = section(look, "Предпросмотр заставки")
        preview.grid(row=0, column=1, sticky="new")
        ttk.Button(preview, text=tr("Воспроизвести"), command=self.app.preview_intro).pack(anchor="w")

        box = section(P["start"], "Запуск")
        box.pack(fill="x", pady=(0, 10))
        self.tg(box, 0, "Запускать лаунчер вместе с Windows", "win_start")
        self.tg(box, 1, "Запускать свёрнутым", "start_min")

        box = section(P["start"], "Трей (значок у часов)")
        box.pack(fill="x", pady=(0, 10))
        self.tg(box, 0, "Сворачивать в трей (значок у часов)", "min_tray")
        self.tg(box, 1, "Крестик окна сворачивает в трей, а не закрывает", "close_tray")
        self.tray_lbl = ttk.Label(box, text="", style="Dim.TLabel", wraplength=480, justify="left")
        self.tray_lbl.grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.tray_btn = ttk.Button(box, text="Установить поддержку трея", command=self.install_tray)
        self.tray_btn.grid(row=3, column=0, sticky="w", pady=(6, 0))

        box = section(P["games"], "Оверлей и игра")
        box.pack(fill="x", pady=(0, 10))
        self.tg(box, 0, "Запускать оверлей вместе с игрой (кнопка «Запустить игру»)", "launch_with_game")
        self.tg(box, 1, "Сам определять игру и запускать оверлей", "autostart")
        self.tg(box, 2, "Закрывать оверлей вместе с игрой", "close_with_game")
        self.tg(box, 3, "Останавливать оверлей при выходе из лаунчера", "stop_on_exit")
        r = ttk.Frame(box)
        r.grid(row=4, column=0, sticky="w", pady=(6, 0))
        ttk.Label(r, text="Проверять запущенную игру каждые").pack(side="left")
        ttk.Spinbox(r, from_=1, to=10, increment=1, textvariable=self.v["poll_sec"], width=4, command=self.on_poll).pack(side="left", padx=6)
        ttk.Label(r, text="сек.").pack(side="left")
        ttk.Button(box, text="Процессы игр…", command=app.edit_procs).grid(row=5, column=0, sticky="w", pady=(8, 0))
        if os.name == "nt":
            ttk.Button(box, text="Ярлык на рабочем столе", command=app.make_shortcut).grid(row=6, column=0, sticky="w", pady=(6, 0))

        box = section(P["games"], "Запуск игр")
        box.pack(fill="x", pady=(0, 10))
        for i, (g, name) in enumerate(GAMES.items()):
            ttk.Label(box, text=name).grid(row=i, column=0, sticky="w", padx=(0, 8), pady=3)
            ttk.Entry(box, textvariable=app.game_vars[g], width=34).grid(row=i, column=1, pady=3)
            ttk.Button(box, text="Обзор…", command=lambda g=g: app.browse_game(g)).grid(row=i, column=2, padx=(6, 0))
        ttk.Label(box, text="Пусто — игра запускается через Steam.", style="Dim.TLabel").grid(row=len(GAMES), column=0, columnspan=3, sticky="w", pady=(4, 0))

        box = section(P["keys"], "Горячие клавиши оверлея")
        box.pack(fill="x", pady=(0, 10))
        hk = read_json(profile_path("lmu")).get("hotkeys") if isinstance(read_json(profile_path("lmu")), dict) else None
        hk = hk if isinstance(hk, dict) else {}
        self.hk_vars = {}
        for i, (name, label) in enumerate(HOTKEYS):
            cur = str(hk.get(name) or HOTKEY_DEFAULTS[name])
            parts = cur.split("+")
            mod, key = ("+".join(parts[:-1]), parts[-1]) if len(parts) > 1 else ("Ctrl+Shift", parts[0])
            if mod not in HK_MODS:
                mod = "Ctrl+Shift"
            mv, kv = tk.StringVar(value=mod), tk.StringVar(value=key.upper())
            self.hk_vars[name] = (mv, kv)
            ttk.Label(box, text=label).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=3)
            c1 = ttk.Combobox(box, textvariable=mv, values=HK_MODS, state="readonly", width=11)
            c1.grid(row=i, column=1, padx=(0, 4))
            c2 = ttk.Combobox(box, textvariable=kv, values=HK_KEYS, state="readonly", width=5)
            c2.grid(row=i, column=2)
            c1.bind("<<ComboboxSelected>>", lambda e: self.save_hotkeys())
            c2.bind("<<ComboboxSelected>>", lambda e: self.save_hotkeys())
        ttk.Button(box, text="Стандартные", command=self.reset_hotkeys).grid(row=len(HOTKEYS), column=0, sticky="w", pady=(6, 0))
        self.hk_msg = ttk.Label(box, text="Применяются при следующем запуске оверлея.", style="Dim.TLabel")
        self.hk_msg.grid(row=len(HOTKEYS) + 1, column=0, columnspan=3, sticky="w", pady=(4, 0))

        box = section(P["tele"], "Запись телеметрии")
        box.pack(fill="x", pady=(0, 10))
        self.tg(box, 0, "Записывать телеметрию (скорость, педали, шины…)", "telemetry")
        ttk.Label(box, text="20 записей в секунду, около 50 КБ на круг.\nЕсли оверлей нагружает компьютер — выключите.\nПрименяется сразу, перезапуск не нужен.",
                  style="Dim.TLabel", justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 6))
        box = section(P["tele"], "MoTeC i2 Pro")
        box.pack(fill="x", pady=(0, 10))
        ttk.Label(box, text="Путь к i2.exe").grid(row=0, column=0, sticky="w")
        r2 = ttk.Frame(box)
        r2.grid(row=1, column=0, sticky="w", pady=(2, 0))
        ttk.Entry(r2, textvariable=self.i2_var, width=40).pack(side="left")
        ttk.Button(r2, text="Обзор…", command=self.browse_i2).pack(side="left", padx=(6, 0))
        self.i2_var.trace_add("write", lambda *a: (self.app.cfg.__setitem__("i2_path", self.i2_var.get().strip()), self.app.save_cfg()))

        box = section(P["upd"], "Обновление программы")
        box.pack(fill="x", pady=(0, 10))
        self.ver_lbl = ttk.Label(box, text="", style="Dim.TLabel", justify="left")
        self.ver_lbl.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        ttk.Button(box, text="Установить из zip…", command=self.install_update).grid(row=1, column=0, sticky="w", padx=(0, 8))
        ttk.Button(box, text="Откатить", command=self.rollback).grid(row=1, column=1, sticky="w")
        ttk.Button(box, text="Проверить обновления", command=lambda: self.app.check_update(True)).grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        Toggle(box, "Проверять при запуске лаунчера", self.v["auto_update"]).grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.refresh_version()

        box = section(P["data"], "Папки")
        box.pack(fill="x", pady=(0, 10))
        for i, (name, path) in enumerate((("Открыть папку профилей", PROFILES), ("Открыть папку журналов", LOGS),
                                          ("Открыть папку карт трасс", MAP_DIR), ("Открыть папку лаунчера", HERE))):
            ttk.Button(box, text=name, command=lambda p=path: self.open_dir(p)).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 8), pady=3)

        box = section(P["data"], "Перенос настроек")
        box.pack(fill="x", pady=(0, 10))
        ttk.Button(box, text="Экспорт настроек…", command=self.export_all).grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Button(box, text="Импорт настроек…", command=self.import_all).grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(box, text="Один файл: профили LMU и rFactor 2 (раскладка окон, виды, цвета)\nи ваши программы. Удобно для копии или другого ПК.",
                  style="Dim.TLabel", justify="left").grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

        box = section(P["data"], "Сброс")
        box.pack(fill="x", pady=(0, 10))
        ttk.Button(box, text="Сбросить настройки лаунчера", command=self.reset).pack(anchor="w")
        ttk.Label(box, text="Профили оверлея (LMU и rFactor 2) не затрагиваются.", style="Dim.TLabel").pack(anchor="w", pady=(4, 0))

        box = section(P["diag"], "Диагностика")
        box.pack(fill="x", pady=(0, 10))
        ttk.Button(box, text="Проверить систему…", command=self.diagnose).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Label(box, text="Покажет, запущена ли игра, виден ли оверлею\nеё поток данных и что писал оверлей в журнал.",
                  style="Dim.TLabel", justify="left").grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.tg(box, 2, "Замер скорости оверлея (после перезапуска пишет logs/perf-*.log)", "perf_log")

        for key in ("win_start", "start_min", "min_tray", "close_tray", "stop_on_exit", "telemetry", "auto_update", "intro_anim", "ui_anim", "accent_by_game", "shadows", "perf_log"):
            self.v[key].trace_add("write", lambda *a: self.apply())
        self.refresh_tray()

    CATS = [("look", "◐", "Внешний вид", "Тема, язык, анимации и оформление"),
            ("start", "↗", "Запуск и трей", "Автозапуск с Windows и сворачивание в трей"),
            ("games", "▶", "Игры и оверлей", "Как лаунчер запускает игры и оверлей"),
            ("keys", "⌨", "Горячие клавиши", "Сочетания клавиш оверлея в игре"),
            ("tele", "∿", "Телеметрия", "Запись данных и MoTeC i2 Pro"),
            ("upd", "⟳", "Обновления", "Версия, проверка, откат"),
            ("data", "▤", "Данные и сброс", "Папки, экспорт/импорт, сброс"),
            ("diag", "✚", "Диагностика", "Проверка системы и замер скорости")]
    MAXW = 780

    def scroller(self, parent, maxw, center=True):
        """Прокручиваемая область; содержимое по центру, шириной не больше maxw."""
        sc = tk.Canvas(parent, bg=UI_BG, highlightthickness=0, borderwidth=0)
        sbar = ttk.Scrollbar(parent, orient="vertical", command=sc.yview)
        sc.configure(yscrollcommand=sbar.set)
        body = ttk.Frame(sc)
        win = sc.create_window(0, 0, window=body, anchor="nw")

        def fit(e):
            w = min(e.width, maxw)
            sc.itemconfigure(win, width=w)
            sc.coords(win, max(0, (e.width - w) // 2) if center else 0, 0)
        sc.bind("<Configure>", fit)
        body.bind("<Configure>", lambda e: sc.configure(scrollregion=sc.bbox("all")))
        enable_wheel(sc, parent)
        return sc, sbar, body

    def build_frame(self):
        """Вкладки настроек и прокручиваемая область выбранной категории."""
        self.cat_rows, self.cat_key = {}, "look"
        wrap = ttk.Frame(self)
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(2, weight=1)
        heading = ttk.Label(wrap, text=tr("Настройки лаунчера"), style="Title.TLabel")
        heading.grid(row=0, column=0, sticky="w", pady=(0, 10))
        nav = tk.Frame(wrap, bg=UI_PANEL)
        nav.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        for key, _, title, _ in self.CATS:
            tab = tk.Button(nav, text=tr(title), command=lambda k=key: self.show_cat(k),
                            bg=UI_PANEL, fg=UI_DIM, activebackground=UI_ACTIVE, activeforeground=UI_FG,
                            relief="flat", bd=0, font=("Segoe UI", 11), padx=8, pady=9)
            tab.pack(side="left", padx=(0, 2))
            self.cat_rows[key] = tab
        right = ttk.Frame(wrap)
        right.grid(row=2, column=0, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        self.sc, sbar, body = self.scroller(right, self.MAXW, center=False)
        self.sc.grid(row=0, column=0, sticky="nsew")
        sbar.grid(row=0, column=1, sticky="ns")
        self.head_t = ttk.Label(body, text="", style="Title.TLabel")
        self.head_t.pack(anchor="w", pady=(4, 0))
        self.head_d = ttk.Label(body, text="", style="Dim.TLabel")
        self.head_d.pack(anchor="w", pady=(2, 12))
        self.P = {key: ttk.Frame(body) for key, *_ in self.CATS}
        self.after_idle(lambda: self.show_cat("look"))
        return self.P

    def show_cat(self, key):
        self.cat_key = key
        for k, fr in self.P.items():
            fr.pack_forget()
        self.P[key].pack(fill="x")
        for k, icon, title, desc in self.CATS:
            if k == key:
                self.head_t.config(text=tr(title))
                self.head_d.config(text=tr(desc))
        for k, tab in self.cat_rows.items():
            tab.config(bg=UI_ACTIVE if k == key else UI_PANEL,
                       fg=UI_ACCENT if k == key else UI_DIM)
        self.sc.yview_moveto(0)

    def tg(self, parent, r, text, key):
        Toggle(parent, text, self.v[key]).grid(row=r, column=0, sticky="w", pady=4)

    def refresh_tray(self):
        ok = tray_supported()
        if ok:
            self.tray_lbl.config(text=tr("Поддержка трея установлена."))
            self.tray_btn.grid_remove()
        else:
            self.tray_lbl.config(text=tr("Для трея нужны пакеты pystray и pillow. Без них окно просто сворачивается на панель задач."))
            self.tray_btn.grid()

    def install_tray(self):
        self.tray_lbl.config(text=tr("Устанавливаю…"))
        self.update_idletasks()

        def work():
            try:
                subprocess.run([sys.executable, "-m", "pip", "install", "pystray", "pillow"], capture_output=True,
                               timeout=240, creationflags=NO_WINDOW)
            except Exception:
                pass
            try:
                self.after(0, self.refresh_tray)
            except (RuntimeError, tk.TclError):
                pass
        threading.Thread(target=work, daemon=True).start()

    def open_dir(self, path):
        try:
            os.makedirs(path, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(path)
        except OSError as e:
            mb_error("Не удалось открыть", str(e))

    def on_poll(self):
        self.apply()

    def apply(self):
        cfg = self.app.cfg
        for k in ("win_start", "start_min", "min_tray", "close_tray", "stop_on_exit", "telemetry", "auto_update", "intro_anim", "ui_anim", "accent_by_game", "shadows", "perf_log"):
            cfg[k] = bool(self.v[k].get())
        global UI_ANIM, ACCENT_BY_GAME
        UI_ANIM = cfg["ui_anim"]
        if ACCENT_BY_GAME != cfg["accent_by_game"]:
            ACCENT_BY_GAME = cfg["accent_by_game"]
            self.app._tiles_key = None
            self.app.update_tiles()
        cfg["i2_path"] = self.i2_var.get().strip()
        try:
            cfg["poll_sec"] = max(1.0, min(10.0, float(self.v["poll_sec"].get())))
        except (tk.TclError, ValueError):
            pass
        set_win_start(cfg["win_start"], cfg["start_min"])
        self.app.save_cfg()

    def browse_i2(self):
        path = filedialog.askopenfilename(parent=self, title=tr("Выберите i2.exe"), filetypes=[(tr("Программы"), "*.exe"), (tr("Все файлы"), "*.*")])
        if path:
            self.i2_var.set(path.replace("/", "\\") if os.name == "nt" else path)

    def on_theme(self, e=None):
        name = self.theme_var.get()
        for code, n in self.THEMES:
            if tr(n) == name:
                self.app.cfg["theme"] = code
        self.app.save_cfg()
        self.app.root.after(30, self.app.rebuild)

    def on_lang(self, e=None):
        name = self.lang_var.get()
        for code, n in self.LANGS:
            if n == name:
                self.app.cfg["lang"] = code
        self.app.save_cfg()
        self.app.root.after(30, self.app.rebuild)

    @staticmethod
    def overlay_version():
        try:
            with open(OVERLAY, encoding="utf-8") as f:
                head = f.read(12000)
            m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', head)
            return m.group(1) if m else "?"
        except OSError:
            return "—"

    def refresh_version(self):
        self.ver_foot.config(text=f"Yassno Overlay  ·  {APP_VERSION}")
        def when(f):
            try:
                return time.strftime("%d.%m.%Y %H:%M", time.localtime(os.path.getmtime(os.path.join(HERE, f))))
            except OSError:
                return "—"
        self.ver_lbl.config(text=f"{tr('Оверлей')}: {when('yassno_overlay.py')}\n{tr('Лаунчер')}: {when('yassno_launcher.py')}")

    def install_update(self):
        path = filedialog.askopenfilename(title=tr("Архив с обновлением"), filetypes=[("ZIP", "*.zip")])
        if not path:
            return
        try:
            zf = zipfile.ZipFile(path)
            found = {}
            for n in zf.namelist():
                base = n.replace("\\", "/").split("/")
                if base[-1] in UPDATE_FILES and ".." not in base:
                    found.setdefault(base[-1], n)
            if "yassno_overlay.py" not in found or "yassno_launcher.py" not in found:
                mb_error("Не подходит", "В архиве нет yassno_overlay.py и yassno_launcher.py.")
                return
            for name in ("yassno_overlay.py", "yassno_launcher.py"):          # не ставим то, что не компилируется
                compile(zf.read(found[name]), name, "exec")
        except Exception as e:
            mb_error("Не удалось прочитать архив", str(e))
            return
        if not mb_yesno("Обновление", "Установить обновление? Текущие файлы сохранятся в папке backup. Настройки, карты и статистика не меняются."):
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bdir = os.path.join(BACKUP_DIR, stamp)
        try:
            os.makedirs(bdir, exist_ok=True)
            for name in found:
                dst = os.path.join(HERE, name)
                if os.path.isfile(dst):
                    shutil.copyfile(dst, os.path.join(bdir, name))
                with open(dst + ".new", "wb") as f:
                    f.write(zf.read(found[name]))
                os.replace(dst + ".new", dst)
        except OSError as e:
            mb_error("Не удалось сохранить", str(e))
            return
        self.refresh_version()
        mb_info("Готово", "Обновление установлено. Закройте и снова откройте лаунчер, затем перезапустите оверлей.")

    def rollback(self):
        try:
            last = sorted(d for d in os.listdir(BACKUP_DIR) if os.path.isdir(os.path.join(BACKUP_DIR, d)))[-1]
        except (OSError, IndexError):
            mb_info("Откат", "Резервных копий пока нет.")
            return
        if not mb_yesno("Откат", f"Вернуть файлы программы из копии {last}?"):
            return
        bdir = os.path.join(BACKUP_DIR, last)
        try:
            for name in os.listdir(bdir):
                shutil.copyfile(os.path.join(bdir, name), os.path.join(HERE, name))
            shutil.rmtree(bdir)
        except OSError as e:
            mb_error("Не удалось сохранить", str(e))
            return
        self.refresh_version()
        mb_info("Готово", "Файлы возвращены. Закройте и снова откройте лаунчер.")

    def save_hotkeys(self):
        combo = {n: f"{m.get()}+{k.get()}" for n, (m, k) in self.hk_vars.items()}
        seen = {}
        for n, c in combo.items():
            if c in seen:
                self.hk_msg.config(text=tr("Одинаковое сочетание у двух действий — не сохранено."), foreground="#ff5a4f")
                return
            seen[c] = n
        for g in GAMES:
            pp = profile_path(g)
            data = read_json(pp)
            data = data if isinstance(data, dict) else load_settings(g)
            data["hotkeys"] = combo
            try:
                write_json(pp, data)
            except OSError as e:
                mb_error("Не удалось сохранить", str(e))
                return
        self.hk_msg.config(text=tr("Сохранено. Применится при следующем запуске оверлея."), foreground="")

    def reset_hotkeys(self):
        for n, (m, k) in self.hk_vars.items():
            parts = HOTKEY_DEFAULTS[n].split("+")
            m.set("+".join(parts[:-1]))
            k.set(parts[-1])
        self.save_hotkeys()

    def export_all(self):
        path = filedialog.asksaveasfilename(title=tr("Экспорт настроек"), defaultextension=".json", initialfile="yassno-settings.json",
                                            filetypes=[("JSON", "*.json")])
        if not path:
            return
        data = {"format": "yassno-settings", "version": 1, "saved": time.strftime("%Y-%m-%d %H:%M"),
                "profiles": {g: read_json(profile_path(g)) or load_settings(g) for g in GAMES},
                "custom_apps": self.app.cfg.get("custom_apps", [])}
        try:
            write_json(path, data)
        except OSError as e:
            mb_error("Не удалось сохранить", str(e))
            return
        mb_info("Готово", f"Настройки сохранены:\n{path}")

    def import_all(self):
        path = filedialog.askopenfilename(title=tr("Импорт настроек"), filetypes=[("JSON", "*.json")])
        if not path:
            return
        data = read_json(path)
        if not isinstance(data, dict) or data.get("format") != "yassno-settings" or not isinstance(data.get("profiles"), dict):
            mb_error("Не подходит", "Это не файл настроек Yassno Overlay.")
            return
        if not mb_yesno("Импорт", "Заменить текущие профили настроек (LMU и rFactor 2) данными из файла? Старые сохранятся рядом как .bak."):
            return
        n = 0
        for g in GAMES:
            prof = data["profiles"].get(g)
            if not isinstance(prof, dict):
                continue
            pp = profile_path(g)
            try:
                if os.path.isfile(pp):
                    shutil.copyfile(pp, pp + ".bak")
                write_json(pp, prof)
                n += 1
            except OSError as e:
                mb_error("Не удалось сохранить", str(e))
                return
        apps = data.get("custom_apps")
        if isinstance(apps, list):
            self.app.cfg["custom_apps"] = [a for a in apps if isinstance(a, dict)]
            self.app.save_cfg()
        mb_info("Готово", f"Загружено профилей: {n}. Перезапустите оверлей, чтобы применить.")
        self.app.root.after(30, self.app.rebuild)

    def diagnose(self):
        win = tk.Toplevel(self.app.root)
        win.title(tr("Диагностика"))
        win.geometry("760x560")
        txt = tk.Text(win, wrap="word", font=("Consolas", 10), padx=10, pady=8)
        txt.pack(fill="both", expand=True)
        txt.insert("end", tr("Проверяю…") + "\n")
        txt.config(state="disabled")

        def out(line=""):
            def put():
                try:
                    txt.config(state="normal")
                    txt.insert("end", line + "\n")
                    txt.config(state="disabled")
                except tk.TclError:
                    pass
            self.app.root.after(0, put)

        def work():
            out(f"Python {sys.version.split()[0]}   Tk {tk.TkVersion}   {sys.platform}")
            out(f"Оверлей: {'есть, ' + str(os.path.getsize(OVERLAY)) + ' байт' if os.path.isfile(OVERLAY) else 'НЕ НАЙДЕН'}")
            out(f"Логотипов: {len(glob.glob(os.path.join(HERE, 'logos', '*.png')))}    карт трасс: {len(glob.glob(os.path.join(MAP_DIR, '*.json')))}")
            procs = process_names()
            for g, name in GAMES.items():
                names = [x.strip().lower() for x in str(self.app.cfg["procs"].get(g, "")).split(",") if x.strip()]
                out("")
                out(f"=== {name} ===")
                out(f"Игра запущена: {'да' if any(n in procs for n in names) else 'нет'}   (ищу процесс: {', '.join(names) or '—'})")
                out(f"Профиль: {'есть' if os.path.isfile(profile_path(g)) else 'ещё не создан'}")
                if os.path.isfile(OVERLAY) and os.name == "nt":
                    try:
                        r = subprocess.run([sys.executable, OVERLAY, "--game", g, "--diagnose"], capture_output=True, timeout=12,
                                           creationflags=NO_WINDOW, cwd=HERE)
                        out("Что видит оверлей в памяти игры:")
                        out((r.stdout.decode("utf-8", "replace") or "—").strip()[-1500:])
                    except Exception as e:
                        out(f"Проверка памяти не удалась: {e}")
                lp = os.path.join(LOGS, f"overlay-{g}.log")
                try:
                    with open(lp, encoding="utf-8", errors="replace") as f:
                        tail = f.read().strip().splitlines()[-8:]
                    out("Журнал оверлея (последние строки):")
                    for ln in tail:
                        out("   " + ln)
                except OSError:
                    out("Журнала пока нет.")
            out("")
            out("Готово. Если игра запущена, а оверлей ничего не видит — проверьте плагин общей памяти и режим игры «Окно без рамки».")

        threading.Thread(target=work, daemon=True).start()

    def reset(self):
        if not mb_yesno("Сброс", "Вернуть настройки лаунчера к стандартным? Автозапуск с Windows будет выключен."):
            return
        procs = self.app.cfg["procs"]
        self.app.cfg.update(default_launcher())
        self.app.cfg["procs"] = {g: DEFAULT_PROCS[g] for g in GAMES} if procs else self.app.cfg["procs"]
        set_win_start(False)
        self.app.save_cfg()
        self.app.root.after(30, self.app.rebuild)


TRACK_SHAPE = [(80, 250), (66, 185), (120, 138), (220, 140), (300, 112), (400, 70), (488, 104), (508, 196),
               (420, 258), (300, 250), (170, 286)]                 # условная трасса для карточки игры (в рамке 560×316)


def _catmull(pts, n=14):
    """Замкнутая гладкая кривая через точки (Catmull-Rom)."""
    out, k = [], len(pts)
    for i in range(k):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[(i + 1) % k], pts[(i + 2) % k]
        for j in range(n):
            t = j / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * ((2 * p1[c]) + (-p0[c] + p2[c]) * t + (2 * p0[c] - 5 * p1[c] + 4 * p2[c] - p3[c]) * t2 +
                                    (-p0[c] + 3 * p1[c] - 3 * p2[c] + p3[c]) * t3) for c in (0, 1)))
    return out


def hero_image(master, w, h, acc, panel, border, outer, r=18, *, show_track=True, border_width=1):
    """Скруглённый фон карточки на «Главной» со свечением цвета игры."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:                                    # noqa: BLE001
        return None
    try:
        S = 2
        W, H = w * S, h * S
        rgb = lambda c: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
        a_, p_ = rgb(acc), rgb(panel)
        gw, gh = 64, 36                                  # свечение считаем на маленькой картинке и растягиваем
        g = Image.new("RGB", (gw, gh))
        px = g.load()
        for y in range(gh):
            for x in range(gw):
                dx, dy = (x / gw - 0.82) / 0.75, (y / gh - 0.35) / 0.95
                k = max(0.0, 1.0 - (dx * dx + dy * dy) ** 0.5) ** 1.6 * 0.38
                px[x, y] = tuple(int(p_[c] + (a_[c] - p_[c]) * k) for c in range(3))
        g = g.resize((W, H), Image.BICUBIC)
        img = Image.new("RGB", (W, H), outer)
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=r * S, fill=255)
        img.paste(g, (0, 0), mask)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, W - 1, H - 1), radius=r * S, outline=border, width=border_width * S)
        # трасса — справа, по высоте карточки
        th = h * 0.78
        sc = th / 316.0
        sc = min(sc, w * 0.42 / 560)
        ox, oy = w - 560 * sc - w * 0.04, (h - 316 * sc) / 2
        if show_track and ox > w * 0.42:
            pts = [((ox + x * sc) * S, (oy + y * sc) * S) for x, y in _catmull(TRACK_SHAPE)]
            pts.append(pts[0])
            d.line(pts, fill=acc, width=int(10 * sc * S) or 2, joint="curve")
            dark = "#%02x%02x%02x" % tuple(int(v * 0.35) for v in a_)
            for i in range(0, len(pts) - 1, 3):
                x, y = pts[i]
                d.ellipse((x - 1.6 * S, y - 1.6 * S, x + 1.6 * S, y + 1.6 * S), fill=dark)
            hx, hy = (ox + 400 * sc) * S, (oy + 70 * sc) * S
            rr = 9 * sc * S
            d.ellipse((hx - rr, hy - rr, hx + rr, hy + rr), fill="#eceef2")
        return ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS), master=master)
    except Exception:                                    # noqa: BLE001
        return None


class GameCard(tk.Canvas):
    """Карточка игры в ряду на «Главной»: название, подпись о состоянии, точка; выбранная — в рамке цвета игры."""
    H = 68

    def __init__(self, parent, game, name, command):
        super().__init__(parent, height=self.H, bg=UI_BG, highlightthickness=0, borderwidth=0, cursor="hand2")
        self.game, self.name, self.command = game, name, command
        self.sub, self.selected, self.hot, self.ok = "", False, False, True
        self._gradient_key = self._gradient = None
        self.f1 = tkfont.Font(family="Segoe UI Semibold", size=11)
        self.f2 = tkfont.Font(family="Segoe UI", size=9)
        self._no_tint = True
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Enter>", lambda e: self.set_hot(True))
        self.bind("<Leave>", lambda e: self.set_hot(False))

    def set_hot(self, on):
        self.hot = on
        self.draw()

    def set(self, selected, sub, ok=True):
        self.selected, self.sub, self.ok = selected, sub, ok
        self.draw()

    def draw(self):
        try:
            self.delete("all")
            w, H = self.winfo_width(), self.H
            if w < 20:
                return
            acc = accent_for(self.game, ACCENT_BY_GAME)[0]
            fill = mix(UI_PANEL, UI_FG, 0.03) if (self.selected or self.hot) else UI_PANEL
            edge = acc if self.selected else (mix(UI_BORDER, UI_DIM, 0.3) if self.hot else UI_BORDER)
            r, x0, y0, x1, y1 = 12, 1, 1, w - 2, H - 2
            pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
                   x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
            if self.selected:
                key = (w, H, acc, UI_PANEL, UI_BG)
                if key != self._gradient_key:
                    self._gradient_key = key
                    self._gradient = hero_image(self, w - 2, H - 2, acc, UI_PANEL, edge, UI_BG,
                                                r=r, show_track=False, border_width=2)
            if self.selected and self._gradient is not None:
                self.create_image(1, 1, image=self._gradient, anchor="nw")
            else:
                self.create_polygon(pts, smooth=True, fill=fill, outline=edge, width=2 if self.selected else 1)
            self.create_text(16, 24, text=tr(self.name), anchor="w", font=self.f1, fill=UI_FG)
            self.create_text(16, 46, text=self.sub, anchor="w", font=self.f2, fill=UI_DIM if self.ok else mix(UI_DIM, UI_BG, 0.3))
            dot = acc if self.selected else (UI_GREEN if self.sub == tr("Запущена") else UI_OFF)
            self.create_oval(w - 22, 20, w - 14, 28, fill=dot, outline="")
        except tk.TclError:
            pass


class ScrollPage(ttk.Frame):
    """3.1: экран на всю ширину с прокруткой, заголовком и подписью — основа для «Сетапы» и «Программы»."""
    TITLE, SUB = "", ""

    def __init__(self, parent, app):
        super().__init__(parent, padding=12)
        self.app = app
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        sc = tk.Canvas(self, bg=UI_BG, highlightthickness=0, borderwidth=0)
        sbar = ttk.Scrollbar(self, orient="vertical", command=sc.yview)
        sc.configure(yscrollcommand=sbar.set)
        sc.grid(row=0, column=0, sticky="nsew")
        sbar.grid(row=0, column=1, sticky="ns")
        self.holder = ttk.Frame(sc)
        win = sc.create_window(0, 0, window=self.holder, anchor="nw")
        sc.bind("<Configure>", lambda e: sc.itemconfigure(win, width=e.width))
        self.holder.bind("<Configure>", lambda e: sc.configure(scrollregion=sc.bbox("all")))
        self.sc = sc
        enable_wheel(sc, self)

    def rebuild(self):
        for w in self.holder.winfo_children():
            w.destroy()
        ttk.Label(self.holder, text=self.TITLE, style="Title.TLabel").pack(anchor="w")
        ttk.Label(self.holder, text=self.SUB_text(), style="Dim.TLabel", justify="left", wraplength=900).pack(anchor="w", pady=(2, 12))
        try:
            self.fill(self.holder)
        except Exception as e:                           # noqa: BLE001
            log_error(f"{self.TITLE}: {e}")
        translate_tree(self.holder)
        self.sc.yview_moveto(0)

    def SUB_text(self):
        return tr(self.SUB)

    def fill(self, body):
        pass


class Ets2StatsPage(ScrollPage):
    """Статистика ETS 2: всё, что пишет плагин yassno_ets2_stats.dll. Плагин работает внутри игры и пишет файлы всегда,
    даже когда лаунчер закрыт; лаунчер при открытии подхватывает их (yassno_ets2_stats.py) и показывает."""
    TITLE = "Статистика ETS 2"
    TABS = (("over", "Обзор"), ("jobs", "Рейсы"), ("sess", "Сессии"), ("drive", "Вождение"), ("ev", "События"))
    PERIODS = (("all", "Всё время"), ("last", "Последняя сессия"), ("d30", "30 дней"), ("d7", "7 дней"))
    EV_NAMES = {"fine": "Штраф", "toll": "Дорожный сбор", "refuel": "Заправка", "damage": "Удар", "repair": "Ремонт", "ferry": "Паром",
                "train": "Поезд", "rest": "Отдых", "job_start": "Рейс взят", "job_delivered": "Рейс доставлен", "job_end": "Рейс закрыт",
                "trailer_attach": "Прицеп подцеплен", "trailer_detach": "Прицеп отцеплен", "truck": "Смена грузовика",
                "session_start": "Запуск игры", "session_end": "Выход из игры"}
    EV_FILTERS = (("all", "Все события"), ("fine", "Штрафы"), ("money", "Сборы, паромы, заправки"), ("damage", "Удары и ремонт"), ("jobs", "Рейсы"))
    EV_GROUPS = {"fine": ("fine",), "money": ("toll", "ferry", "train", "refuel"), "damage": ("damage", "repair"),
                 "jobs": ("job_start", "job_delivered", "job_end")}
    OFFENCE = {"crash": "Авария", "avoid_sleeping": "Усталость за рулём", "wrong_way": "Встречное движение", "speeding_camera": "Превышение (камера)",
               "speeding": "Превышение скорости", "no_lights": "Без света", "red_signal": "Красный свет", "avoid_weighing": "Проезд мимо весов",
               "illegal_trailer": "Неразрешённый прицеп", "avoid_inspection": "Проезд мимо инспекции", "illegal_border_crossing": "Незаконный переезд границы",
               "hard_shoulder_violation": "Обочина", "damaged_vehicle_usage": "Езда на повреждённом", "generic": "Нарушение"}

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.tab, self.period, self.evf = "over", "all", "all"
        self.snap = {"sessions": [], "jobs": [], "sig": None}
        self._sig, self._t_render = None, 0.0
        self.sel = {"jobs": 0, "sess": 0}
        self.sv, self._sv_busy, self._sv_t = None, False, 0.0
        self.load_save()
        self.render()

    def load_save(self):
        """Общая статистика профиля из сохранений игры (за всё время, в т.ч. до плагина): читается в фоне, дальше кэш."""
        if ETS2SAVE is None or self._sv_busy or time.time() - self._sv_t < 60:
            return
        self._sv_busy, self._sv_t = True, time.time()

        def work():
            try:
                self.sv = ETS2SAVE.load_stats()
            except Exception as e:                           # noqa: BLE001
                log_error(f"Статистика ETS 2: сохранения: {e}")
            self._sv_busy = False
            try:
                self.after(0, self.sv_ready)
            except Exception:                                # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def sv_ready(self):
        try:
            if self.winfo_exists() and self.tab == "over":
                self.render()
        except tk.TclError:
            pass

    def save_card(self, g, row, col, span=1):
        sv = self.sv
        if not sv:
            return
        body = self.card(g, "За всё время (из сохранений)", row, col, span, sub=tr("весь профиль"))
        rows = [("Всего за рулём", f"{self.n0(sv.get('km') or 0)} {tr('км')}"), ("Опыт", f"{self.n0(sv.get('xp') or 0)} XP"),
                ("Баланс", self.money(sv.get("money") or 0) + (f" · {tr('кредиты')} {self.money(sv['debt'])}" if sv.get("debt") else "")),
                ("Городов посещено", str(sv.get("cities") or 0)),
                ("Отменено рейсов", str(sv["cancelled"]) if sv.get("cancelled") is not None else ""),
                ("Топлива всего", f"{self.n0(sv['fuel'])} {tr('л')}" if sv.get("fuel") else "")]
        if sv.get("mtime"):
            rows.append(("Сохранение", f"{sv.get('save') or ''} · {self.when(sv['mtime'])}" + (" · .bak" if sv.get("stale") else "")))
        self.kv(body, rows)

    # ---- данные
    def data(self):
        snap = ETS2STATS.snapshot()
        self.snap = snap
        ss, js = snap["sessions"], snap["jobs"]
        now = time.time()
        if self.period == "last" and ss:
            sid = ss[0].get("id")
            ss, js = ss[:1], [j for j in js if j.get("session") == sid]
        elif self.period in ("d30", "d7"):
            t0 = now - (30 if self.period == "d30" else 7) * 86400
            ss = [s for s in ss if float(s.get("start") or 0) >= t0]
            js = [j for j in js if float(j.get("t1") or 0) >= t0]
        return ss, js

    def reload(self, force=False):
        if force:
            self._sig = None
        self.render()

    def auto_refresh(self):
        """Вызывается лаунчером раз в 1,5 с, пока страница открыта: перерисовывает, только если плагин записал новое."""
        try:
            snap = ETS2STATS.snapshot()
        except Exception:                                # noqa: BLE001
            return
        self.load_save()
        live = ETS2STATS.live_session(snap["sessions"])
        if snap["sig"] != self._sig or (live and time.time() - self._t_render > 5):
            self.render()

    def open_dir(self):
        d = ETS2STATS.stats_dir()
        try:
            os.makedirs(d, exist_ok=True)
            os.startfile(d)
        except Exception as e:                           # noqa: BLE001
            mb_error("Статистика ETS 2", f"Не удалось открыть папку: {e}")

    # ---- форматирование
    @staticmethod
    def n0(v):
        return f"{float(v):,.0f}".replace(",", " ")

    @staticmethod
    def n1(v):
        return f"{float(v):,.1f}".replace(",", " ")

    @staticmethod
    def dur(sec):
        sec = max(0, int(sec))
        h, m = sec // 3600, sec % 3600 // 60
        return f"{h} {tr('ч')} {m:02d} {tr('мин')}" if h else f"{m} {tr('мин')}"

    @staticmethod
    def when(ts):
        return time.strftime("%d.%m.%Y %H:%M", time.localtime(float(ts))) if ts else "—"

    def money(self, v):
        return f"{self.n0(v)} €"

    def km(self, v):
        return f"{self.n1(v)} {tr('км')}"

    @staticmethod
    def pct(v):
        return f"{float(v) * 100:.0f}%"

    # ---- элементы
    def card(self, parent, title, row, col, colspan=1, sub="", rowspan=1):
        box = RoundBox(parent, radius=14, fill=UI_PANEL, border=UI_BORDER, outer=UI_BG, autow=False, fillh=True)
        box.grid(row=row, column=col, columnspan=colspan, rowspan=rowspan, sticky="nsew", padx=6, pady=6)
        f = tk.Frame(box.inner, bg=UI_PANEL)
        f.pack(fill="both", expand=True, padx=14, pady=10)
        hd = tk.Frame(f, bg=UI_PANEL)
        hd.pack(fill="x", pady=(0, 6))
        tk.Label(hd, text=tr(title), bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 11), anchor="w").pack(side="left")
        if sub:
            tk.Label(hd, text=sub, bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9), anchor="e").pack(side="right")
        body = tk.Frame(f, bg=UI_PANEL)
        body.pack(fill="both", expand=True)
        return body

    @staticmethod
    def kv(body, rows):
        for cap, val in rows:
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x")
            tk.Label(r, text=tr(cap), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), pady=6).pack(side="left")
            tk.Label(r, text=val if val not in (None, "") else "—", bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 10), anchor="e",
                     justify="right", wraplength=230).pack(side="right")
            tk.Frame(body, bg=UI_BORDER, height=1).pack(fill="x")

    def seg(self, parent, items, cur, cmd):
        """Переключатель из подписей с подчёркиванием выбранной."""
        row = tk.Frame(parent, bg=UI_BG)
        for key, text in items:
            col = tk.Frame(row, bg=UI_BG)
            col.pack(side="left", padx=(0, 4))
            lb = tk.Label(col, text=tr(text), bg=UI_BG, fg=UI_FG if key == cur else UI_DIM, font=("Segoe UI Semibold", 10), padx=10, pady=6,
                          cursor="arrow" if key == cur else "hand2")
            lb.pack()
            tk.Frame(col, bg=UI_ACCENT if key == cur else UI_BG, height=2).pack(fill="x")
            if key != cur:
                lb.bind("<Button-1>", lambda e, k=key: cmd(k))
                lb.bind("<Enter>", lambda e, w=lb: w.config(fg=UI_FG))
                lb.bind("<Leave>", lambda e, w=lb: w.config(fg=UI_DIM))
        return row

    def set_tab(self, k):
        self.tab = k
        self.render()

    def set_period(self, k):
        self.period = k
        self.render()

    def set_evf(self, k):
        self.evf = k
        self.render()

    # ---- построение
    def render(self):
        try:
            y = self.sc.yview()[0]
        except tk.TclError:
            y = 0
        for w in self.holder.winfo_children():
            w.destroy()
        try:
            self.build(self.holder)
        except Exception as e:                           # noqa: BLE001
            log_error(f"Статистика ETS 2: {e}")
            tk.Label(self.holder, text=tr("Не удалось показать статистику: ") + str(e), bg=UI_BG, fg=UI_DIM, wraplength=800, justify="left").pack(anchor="w")
        self._sig = self.snap.get("sig")
        self._t_render = time.time()
        try:
            self.holder.update_idletasks()
            self.sc.yview_moveto(y)
        except tk.TclError:
            pass

    def build(self, body):
        ss, js = self.data()
        allss = self.snap["sessions"]
        top = tk.Frame(body, bg=UI_BG)
        top.pack(fill="x")
        tk.Label(top, text=tr(self.TITLE), bg=UI_BG, fg=UI_FG, font=("Segoe UI Semibold", 20), anchor="w").pack(side="left")
        ttk.Button(top, text=tr("Открыть папку"), command=self.open_dir).pack(side="right")
        ttk.Button(top, text=tr("Обновить"), command=lambda: self.reload(True)).pack(side="right", padx=(0, 6))
        live = ETS2STATS.live_session(allss)
        if live:
            nw = live.get("now") or {}
            jb = live.get("job") or {}
            text = "● " + tr("Игра запущена") + f" · {nw.get('speed', 0):.0f} {tr('км/ч')}"
            tk_ = live.get("truck") or {}
            if tk_.get("name"):
                text += f" · {tk_.get('brand', '')} {tk_.get('name', '')}".rstrip()
            if jb.get("cargo"):
                text += f" · {tr('рейс')}: {jb['cargo']} {jb.get('src_city', '')} → {jb.get('dst_city', '')}"
                if jb.get("left_km"):
                    text += f" ({tr('осталось')} {self.n0(jb['left_km'])} {tr('км')})"
            fg = UI_GREEN
        elif allss:
            s0 = allss[0]
            text = tr("Последняя сессия") + f": {self.when(s0.get('start'))} · {self.km(s0['acc'].get('km', 0))} · {self.dur(s0['acc'].get('play_s', 0))}"
            fg = UI_DIM
        else:
            text = tr("Данных пока нет: плагин статистики начнёт писать, когда вы запустите ETS 2 и въедете в игру. Лаунчер для этого запускать не нужно.")
            fg = UI_DIM
        tk.Label(body, text=text, bg=UI_BG, fg=fg, font=("Segoe UI", 10), anchor="w", justify="left", wraplength=1000).pack(fill="x", pady=(2, 8))
        bar = tk.Frame(body, bg=UI_BG)
        bar.pack(fill="x")
        self.seg(bar, self.TABS, self.tab, self.set_tab).pack(side="left")
        if self.tab in ("over", "drive", "jobs"):
            self.seg(bar, self.PERIODS, self.period, self.set_period).pack(side="right")
        tk.Frame(body, bg=UI_BORDER, height=1).pack(fill="x", pady=(0, 6))
        grid = tk.Frame(body, bg=UI_BG)
        grid.pack(fill="both", expand=True)
        for c in range(3):
            grid.columnconfigure(c, weight=1, uniform="es")
        if not allss and not self.snap["jobs"]:
            if self.tab == "over":
                self.save_card(grid, 0, 0)
            return
        {"over": self.tab_over, "jobs": self.tab_jobs, "sess": self.tab_sess, "drive": self.tab_drive, "ev": self.tab_events}[self.tab](grid, ss, js)

    # ---- вкладка «Обзор»
    def tab_over(self, g, ss, js):
        sm = ETS2STATS.summarize(ss, js)
        a, d, rec = sm["acc"], sm["derived"], sm["records"]
        per = dict(self.PERIODS)[self.period]
        self.kv(self.card(g, "Итого", 0, 0, sub=tr(per)), [
            ("Проехано", self.km(a.get("km", 0))), ("За рулём", self.dur(a.get("drive_s", 0))), ("В игре", self.dur(a.get("play_s", 0))),
            ("Сессий", str(sm["sessions"])), ("Рейсов доставлено", f"{sm['jobs_done']}" + (f" · {tr('отменено')} {sm['jobs_cancelled']}" if sm["jobs_cancelled"] else "")),
            ("Доход с рейсов", self.money(sm["income"])), ("Опыт", f"{self.n0(sm['xp'])} XP"),
            ("Вовремя / с опозданием", f"{sm['on_time']} / {sm['late']}" if sm["on_time"] + sm["late"] else ""),
            ("Средняя скорость", f"{self.n0(d['avg_kmh'])} {tr('км/ч')}" if a.get("km") else ""),
            ("Расход", f"{self.n1(d['l100'])} {tr('л/100 км')}" if d["l100"] else ""),
            ("Заправлено", f"{self.n0(a.get('refuel_l', 0))} {tr('л')} · {int(a.get('refuels', 0))} {tr('раз')}" if a.get("refuels") else ""),
            ("Штрафы", f"{int(a.get('fines', 0))} · {self.money(a.get('fine_total', 0))}"),
            ("Дорожные сборы", f"{int(a.get('tolls', 0))} · {self.money(a.get('toll_total', 0))}")])
        rows = [("Макс. скорость", f"{self.n0(a.get('v_max', 0))} {tr('км/ч')}" if a.get("v_max") else "")]
        if "best_income" in rec:
            r = rec["best_income"]
            rows.append(("Самый дорогой рейс", f"{self.money(r['income'])} · {r['src']} → {r['dst']}"))
        if "longest_job" in rec:
            r = rec["longest_job"]
            rows.append(("Самый длинный рейс", f"{self.km(r['km'])} · {r['src']} → {r['dst']}"))
        if "heaviest" in rec:
            r = rec["heaviest"]
            rows.append(("Самый тяжёлый груз", f"{r['mass_t']:.1f} {tr('т')} · {r['cargo']}"))
        if "best_clean" in rec:
            r = rec["best_clean"]
            rows.append(("Длинный рейс без повреждений", f"{self.km(r['km'])} · {r['cargo']}"))
        if "best_style" in rec:
            r = rec["best_style"]
            rows.append(("Лучший стиль вождения", f"{r['style']:.0f} / 100 · {r['src']} → {r['dst']}"))
        if "longest_session" in rec:
            rows.append(("Самая долгая сессия", self.dur(rec["longest_session"]["acc"].get("play_s", 0))))
        if "longest_drive" in rec:
            rows.append(("Самый длинный пробег за сессию", self.km(rec["longest_drive"]["acc"].get("km", 0))))
        rows.append(("Высота: макс. / мин.", f"{self.n0(a.get('alt_max', 0))} / {self.n0(a.get('alt_min', 0))} {tr('м')}" if a.get("alt_max") else ""))
        self.kv(self.card(g, "Рекорды", 0, 1), rows)
        top = []
        top.append(("Грузы", ", ".join(f"{n} ×{c}" for n, c in sm["cargos"][:5])))
        top.append(("Куда возил", ", ".join(f"{n} ×{c}" for n, c in sm["dests"][:5])))
        top.append(("Откуда", ", ".join(f"{n} ×{c}" for n, c in sm["srcs"][:5])))
        top.append(("Городов в рейсах", str(len(sm["cities"]))))
        for nm, km in sm["trucks"][:4]:
            top.append((nm, self.km(km)))
        self.kv(self.card(g, "Любимое", 0, 2), top)
        self.hist_card(g, a, 1, 0, 2)
        self.gears_card(g, a, 1, 2)
        self.save_card(g, 2, 0)

    def hist_card(self, g, a, row, col, span):
        body = self.card(g, "Скорость: время на каждой", row, col, span, sub=tr("шаг 10 км/ч"))
        hs = a.get("hist_s") or []
        cv = tk.Canvas(body, height=150, bg=UI_PANEL, highlightthickness=0)
        cv.pack(fill="x")

        def draw(e=None):
            cv.delete("all")
            w = max(200, cv.winfo_width())
            mx = max(hs) if hs and max(hs) > 0 else 1
            n = len(hs) or 1
            bw = (w - 20) / n
            for i, v in enumerate(hs):
                x0 = 10 + i * bw
                h = 105 * v / mx
                cv.create_rectangle(x0 + 3, 118 - h, x0 + bw - 3, 118, fill=UI_ACCENT if v else UI_BORDER, outline="")
                cv.create_text(x0 + bw / 2, 132, text=(f"{i * 10}+" if i == n - 1 else f"{i * 10}"), fill=UI_DIM, font=("Segoe UI", 8))
                if v >= mx * 0.08:
                    cv.create_text(x0 + bw / 2, 118 - h - 8, text=self.dur(v) if v >= 60 else f"{v:.0f}{tr('с')}", fill=UI_FG, font=("Segoe UI", 8))
        cv.bind("<Configure>", draw)
        draw()

    def gears_card(self, g, a, row, col):
        body = self.card(g, "Передачи", row, col)
        tab = ETS2STATS.gear_table(a, 7)
        if not tab:
            tk.Label(body, text="—", bg=UI_PANEL, fg=UI_DIM).pack(anchor="w")
            return
        mx = tab[0][1]
        tot = sum(x[1] for x in tab) or 1
        for name, sec in tab:
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=name, bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 10), width=4, anchor="w").pack(side="left")
            bar = tk.Canvas(r, height=12, bg=UI_PANEL, highlightthickness=0)
            bar.pack(side="left", fill="x", expand=True)
            bar.bind("<Configure>", lambda e, b=bar, s=sec: (b.delete("all"), b.create_rectangle(0, 2, max(2, (b.winfo_width() - 2) * s / mx), 10, fill=UI_ACCENT, outline="")))
            tk.Label(r, text=f"{sec / tot * 100:.0f}%", bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9), width=5, anchor="e").pack(side="left")

    # ---- вкладка «Рейсы»
    JOB_COLS = (("when", "Когда", 120, "w"), ("cargo", "Груз", 130, "w"), ("route", "Маршрут", 230, "w"), ("km", "Км", 60, "e"),
                ("income", "Доход", 80, "e"), ("time", "Время", 80, "e"), ("avg", "Ср. км/ч", 64, "e"), ("l100", "л/100", 56, "e"),
                ("dmg", "Груз", 54, "e"), ("state", "Итог", 100, "w"))

    def tab_jobs(self, g, ss, js):
        views = [ETS2STATS.job_view(j) for j in js]
        if not views:
            tk.Label(g, text=tr("Рейсов в выбранном периоде нет."), bg=UI_BG, fg=UI_DIM).grid(row=0, column=0, columnspan=3, sticky="w")
            return
        box = RoundBox(g, radius=12, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.35))
        box.grid(row=0, column=0, columnspan=3, sticky="ew", padx=6, pady=6)
        tree = ttk.Treeview(box.inner, columns=[c[0] for c in self.JOB_COLS], show="headings", height=min(12, max(4, len(views))), selectmode="browse")
        for k, name, w, an in self.JOB_COLS:
            tree.heading(k, text=tr(name))
            tree.column(k, width=w, minwidth=w, anchor=an, stretch=(k == "route"))
        sb = ttk.Scrollbar(box.inner, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        sb.pack(side="right", fill="y", pady=4)
        tree.tag_configure("bad", foreground="#ff6b5e")
        tree.tag_configure("dim", foreground=UI_DIM)
        st_names = {"delivered": "доставлен", "cancelled": "отменён", "ended": "закрыт"}
        for i, v in enumerate(views):
            state = tr(st_names.get(v["status"], v["status"]))
            if v["on_time"] is False:
                state += " · " + tr("опоздал")
            if v["partial"]:
                state += " *"
            tags = ("bad",) if v["status"] == "cancelled" or v["on_time"] is False else (("dim",) if v["status"] == "ended" else ())
            tree.insert("", "end", iid=str(i), tags=tags, values=(
                self.when(v["t1"]), v["cargo"], f"{v['src']} → {v['dst']}", self.n0(v["km"]), self.n0(v["income"]) if v["status"] == "delivered" else "—",
                self.dur(v["real_s"]), self.n0(v["avg_kmh"]) if v["avg_kmh"] else "—", self.n1(v["l100"]) if v["l100"] else "—",
                f"{v['cargo_damage'] * 100:.1f}%", state))
        det = tk.Frame(g, bg=UI_BG)
        det.grid(row=1, column=0, columnspan=3, sticky="nsew")
        for c in range(3):
            det.columnconfigure(c, weight=1, uniform="jd")
        tk.Label(g, text=tr("* рейс уже шёл до запуска плагина: показаны только километры и время после запуска"), bg=UI_BG, fg=UI_DIM,
                 font=("Segoe UI", 9)).grid(row=2, column=0, columnspan=3, sticky="w", padx=8)

        def show(e=None):
            for w in det.winfo_children():
                w.destroy()
            cur = tree.selection()
            if not cur:
                return
            idx = int(cur[0])
            self.sel["jobs"] = idx
            v = views[idx]
            self.kv(self.card(det, "Рейс", 0, 0), [
                ("Груз", f"{v['cargo']} · {v['mass_t']:.1f} {tr('т')}" if v["mass_t"] else v["cargo"]),
                ("Откуда", f"{v['src']} · {v['src_comp']}" if v["src_comp"] else v["src"]), ("Куда", f"{v['dst']} · {v['dst_comp']}" if v["dst_comp"] else v["dst"]),
                ("Итог", tr(st_names.get(v["status"], v["status"]))),
                ("Доход", self.money(v["income"]) + (f" · +{self.n0(v['xp'])} XP" if v["xp"] else "")),
                ("Штраф за отмену", self.money(v["penalty"]) if v["penalty"] else ""),
                ("Вовремя", "" if v["on_time"] is None else (tr("да") if v["on_time"] else tr("нет")))])
            self.kv(self.card(det, "Дорога", 0, 1), [
                ("Дистанция", f"{self.n0(v['km'])} {tr('км')}" + (f" ({tr('план')} {self.n0(v['planned_km'])})" if v["planned_km"] else "")),
                ("Реальное время", self.dur(v["real_s"])), ("Время в игре", self.dur(v["game_min"] * 60)),
                ("Средняя скорость", f"{self.n0(v['avg_kmh'])} {tr('км/ч')}" if v["avg_kmh"] else ""),
                ("Топливо", f"{self.n0(v['fuel_l'])} {tr('л')} · {self.n1(v['l100'])} {tr('л/100 км')}" if v["fuel_l"] else ""),
                ("Грузовик", f"{v['truck']} {v['plate']}".strip()), ("Прицеп", v["trailer"])])
            self.kv(self.card(det, "Качество", 1, 0), [
                ("Повреждение груза", f"{v['cargo_damage'] * 100:.1f}%"), ("Удары", str(v["collisions"])),
                ("Резких торможений", str(v["hard_brakes"])), ("Штрафы", f"{v['fines']} · {self.money(v['fine_total'])}" if v["fines"] else "0"),
                ("Дорожные сборы", self.money(v["tolls"]) if v["tolls"] else ""),
                ("Стиль вождения", f"{v['style']:.0f} / 100" if v["style"] is not None else ""),
                ("Автопарковка / автозагрузка", f"{tr('да') if v['auto_park'] else tr('нет')} / {tr('да') if v['auto_load'] else tr('нет')}")])
            self.route_view(det, v, js[idx])
        tree.bind("<<TreeviewSelect>>", show)
        first = str(min(self.sel["jobs"], len(views) - 1))
        tree.selection_set(first)
        tree.see(first)
        show()

    # ---- карта рейса: маршрут, города по пути, расход
    def route_data(self, j):
        """Трек рейса и города по пути (кэш на последние рейсы)."""
        cache = self.__dict__.setdefault("_route_cache", {})
        key = (j.get("session"), j.get("t0"), j.get("t1"))
        if key not in cache:
            pts = ETS2STATS.job_track(j, self.snap.get("folder"))
            cities = ETS2STATS.route_cities(pts, j.get("src_city", ""), j.get("dst_city", "")) if pts else []
            if len(cache) > 12:
                cache.pop(next(iter(cache)))
            cache[key] = (pts, cities)
        return cache[key]

    def route_view(self, det, v, j):
        pts, cities = self.route_data(j)
        # список городов под таблицей
        body = self.card(det, "Города по пути", 1, 1, sub=str(len(cities)) if cities else "")
        if cities:
            tk.Label(body, text="  →  ".join(c[0] for c in cities), bg=UI_PANEL, fg=UI_FG, font=("Segoe UI", 10), justify="left", anchor="nw",
                     wraplength=250).pack(fill="x", anchor="w")
            if v["fuel_l"]:
                tk.Label(body, text=f"{tr('Топливо')}: {self.n0(v['fuel_l'])} {tr('л')}" + (f" · {self.n1(v['l100'])} {tr('л/100 км')}" if v["l100"] else ""),
                         bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9)).pack(anchor="w", pady=(8, 0))
        else:
            tk.Label(body, text=tr("Для этого рейса нет записанного трека.") if not pts else tr("Рядом с трассой нет известных городов."),
                     bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), wraplength=250, justify="left").pack(anchor="w")
        # карта справа
        mb = self.card(det, "Маршрут", 0, 2, rowspan=2, sub=f"{self.n0(v['km'])} {tr('км')}" if v["km"] else "")
        cv = tk.Canvas(mb, width=300, height=330, bg=MOCK_BG, highlightthickness=0)
        cv.pack(fill="both", expand=True)
        st = {"w": 0, "h": 0, "job": None}
        if ETS2 is not None and ETS2.HAVE_PIL and getattr(self, "_route_tm", None) is None:
            self._route_tm = ETS2.TileMap()

        def draw(e=None):
            try:
                if not cv.winfo_exists():
                    return
                w, h = max(160, cv.winfo_width()), max(160, cv.winfo_height())
                if e is not None and (w, h) == (st["w"], st["h"]):
                    return
                st["w"], st["h"] = w, h
                self.draw_route(cv, pts, cities, getattr(self, "_route_tm", None), st)
            except tk.TclError:
                pass

        def poll():                                      # докачались тайлы — перерисовать
            try:
                if not cv.winfo_exists():
                    return
                tm = getattr(self, "_route_tm", None)
                if tm is not None and tm.dirty:
                    tm.dirty = False
                    draw()
                cv.after(900, poll)
            except tk.TclError:
                pass
        cv.bind("<Configure>", draw)
        cv.after(60, draw)
        cv.after(900, poll)

    @staticmethod
    def route_box(pts, cities, w, h):
        """Центр и размах (игровые метры в ширину) так, чтобы маршрут и города целиком влезли."""
        xs = [p[1] for p in pts] + [c[1] for c in cities]
        zs = [p[2] for p in pts] + [c[2] for c in cities]
        cx, cz = (min(xs) + max(xs)) / 2.0, (min(zs) + max(zs)) / 2.0
        dx, dz = max(max(xs) - min(xs), 1500.0), max(max(zs) - min(zs), 1500.0)
        span = max(dx, dz * w / float(h)) * 1.28
        return cx, cz, span

    def draw_route(self, cv, pts, cities, tm, st):
        w, h = st["w"], st["h"]
        cv.delete("all")
        if len(pts) < 2:
            cv.create_text(w / 2, h / 2, text=tr("Трека нет"), fill=UI_DIM)
            return
        cx, cz, span = self.route_box(pts, cities, w, h)
        sc = w / span
        if tm is not None:
            try:
                img = tm.render(cx, cz, span, w, h)
                from PIL import ImageEnhance
                img = ImageEnhance.Brightness(img).enhance(0.62)         # карту приглушаем, чтобы маршрут читался
                st["photo"] = ETS2.ImageTk.PhotoImage(img, master=cv)
                cv.create_image(0, 0, image=st["photo"], anchor="nw")
            except Exception:                            # noqa: BLE001
                pass

        def P(x, z):
            return w / 2 + (x - cx) * sc, h / 2 + (z - cz) * sc
        if len(pts) > 1500:
            pts = pts[::len(pts) // 1500 + 1] + [pts[-1]]
        segs = []
        for a, b in zip(pts, pts[1:]):
            if b[0] - a[0] > 60 or abs(b[1] - a[1]) > 1500 or abs(b[2] - a[2]) > 1500:      # пауза/телепорт — линию не тянем
                continue
            segs.append((P(a[1], a[2]), P(b[1], b[2]), a[4]))
        for (xa, ya), (xb, yb), _ in segs:                              # тёмная подложка
            cv.create_line(xa, ya, xb, yb, fill="#0b0f14", width=6, capstyle="round")
        for (xa, ya), (xb, yb), kmh in segs:
            cv.create_line(xa, ya, xb, yb, fill=mix("#2ee26d", "#ff3b30", max(0.0, min(1.0, (kmh - 30) / 70.0))), width=3, capstyle="round")
        placed = []
        for i, (nm, x, z) in enumerate(cities):
            X, Y = P(x, z)
            end = i in (0, len(cities) - 1)
            r = 4 if end else 3
            cv.create_oval(X - r, Y - r, X + r, Y + r, fill=UI_FG, outline="#0b0f14", width=1)
            left = X > w - 8 - 7 * len(nm)                                  # у правого края подпись уходит влево от точки
            tx, ty = (X - 7 if left else X + 7), Y - 8
            if any(abs(tx - px) < 60 and abs(ty - py) < 12 for px, py in placed):     # метки не должны слипаться
                continue
            placed.append((tx, ty))
            an = "e" if left else "w"
            cv.create_text(tx + 1, ty + 1, text=nm, fill="#0b0f14", anchor=an, font=("Segoe UI Semibold", 9))
            cv.create_text(tx, ty, text=nm, fill="#ffffff", anchor=an, font=("Segoe UI Semibold", 9))
        sx, sy = P(pts[0][1], pts[0][2])
        ex, ey = P(pts[-1][1], pts[-1][2])
        cv.create_oval(sx - 6, sy - 6, sx + 6, sy + 6, fill="#ffffff", outline="#0b0f14", width=2)
        cv.create_oval(ex - 7, ey - 7, ex + 7, ey + 7, fill=UI_ACCENT, outline="#ffffff", width=2)

    # ---- вкладка «Сессии»
    SESS_COLS = (("when", "Запуск игры", 120, "w"), ("dur", "В игре", 80, "e"), ("km", "Км", 64, "e"), ("avg", "Ср. км/ч", 64, "e"),
                 ("l100", "л/100", 56, "e"), ("truck", "Грузовик", 140, "w"), ("fines", "Штр.", 44, "e"), ("hits", "Удары", 50, "e"))

    def tab_sess(self, g, ss, js):
        ss = self.snap["sessions"]
        if not ss:
            return
        box = RoundBox(g, radius=12, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.35))
        box.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=6, pady=6)
        tree = ttk.Treeview(box.inner, columns=[c[0] for c in self.SESS_COLS], show="headings", height=16, selectmode="browse")
        for k, name, w, an in self.SESS_COLS:
            tree.heading(k, text=tr(name))
            tree.column(k, width=w, minwidth=w, anchor=an, stretch=(k == "truck"))
        sb = ttk.Scrollbar(box.inner, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        sb.pack(side="right", fill="y", pady=4)
        for i, s in enumerate(ss):
            a = s["acc"]
            d = ETS2STATS.derived(a)
            t = s.get("truck") or {}
            tree.insert("", "end", iid=str(i), values=(
                ("● " if s.get("live") else "") + self.when(s.get("start")), self.dur(a.get("play_s", 0)), self.n1(a.get("km", 0)),
                self.n0(d["avg_kmh"]) if a.get("km") else "—", self.n1(d["l100"]) if d["l100"] else "—",
                f"{t.get('brand', '')} {t.get('name', '')}".strip(), int(a.get("fines", 0)), int(a.get("collisions", 0))))
        right = tk.Frame(g, bg=UI_BG)
        right.grid(row=0, column=2, sticky="nsew")
        right.columnconfigure(0, weight=1)

        def show(e=None):
            for w in right.winfo_children():
                w.destroy()
            cur = tree.selection()
            if not cur:
                return
            idx = int(cur[0])
            self.sel["sess"] = idx
            s = ss[idx]
            a = s["acc"]
            body = self.card(right, "Маршрут сессии", 0, 0)
            cv = tk.Canvas(body, height=250, bg=UI_FIELD, highlightthickness=0)
            cv.pack(fill="x")
            pts = ETS2STATS.load_track(s.get("id"), self.snap.get("folder"))
            cv.bind("<Configure>", lambda e, c=cv, p=pts: self.draw_track(c, p))
            self.draw_track(cv, pts)
            w0, w1 = s.get("wear0") or {}, s.get("wear") or {}
            wear = ", ".join(f"{n} +{(w1.get(k, 0) - w0.get(k, 0)) * 100:.1f}%" for k, n in (("cabin", "кабина"), ("chassis", "шасси"), ("engine", "двигатель"), ("wheels", "колёса"), ("trans", "коробка")) if w1.get(k, 0) - w0.get(k, 0) > 0.0005)
            rows = [("Километры", self.km(a.get("km", 0))), ("За рулём / в игре", f"{self.dur(a.get('drive_s', 0))} / {self.dur(a.get('play_s', 0))}"),
                    ("Макс. скорость", f"{self.n0(a.get('v_max', 0))} {tr('км/ч')}"), ("Игровое время", self.dur((s.get("game_min", 0) - s.get("game_min0", 0)) * 60)),
                    ("Одометр", f"{self.n0(s.get('odo0', 0))} → {self.n0(s.get('odo', 0))} {tr('км')}"), ("Плагин", f"v{s.get('plugin', '')}")]
            if wear:
                rows.append(("Износ за сессию", wear))
            self.kv(self.card(right, "Сессия", 1, 0), rows)
        tree.bind("<<TreeviewSelect>>", show)
        first = str(min(self.sel["sess"], len(ss) - 1))
        tree.selection_set(first)
        tree.see(first)
        show()

    @staticmethod
    def draw_track(cv, pts):
        cv.delete("all")
        w, h = max(120, cv.winfo_width()), int(cv.cget("height"))
        if len(pts) < 2:
            cv.create_text(w / 2, h / 2, text=tr("Трека нет"), fill=UI_DIM)
            return
        if len(pts) > 2500:
            pts = pts[::len(pts) // 2500 + 1]
        xs, zs = [p[1] for p in pts], [p[2] for p in pts]
        x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
        pad = 14
        sc = min((w - 2 * pad) / max(x1 - x0, 1.0), (h - 2 * pad) / max(z1 - z0, 1.0))
        ox, oz = (w - (x1 - x0) * sc) / 2, (h - (z1 - z0) * sc) / 2
        def P(p):
            return ox + (p[1] - x0) * sc, oz + (p[2] - z0) * sc
        for a, b in zip(pts, pts[1:]):
            if b[0] - a[0] > 30 or abs(b[1] - a[1]) > 400 or abs(b[2] - a[2]) > 400:      # пауза/телепорт — линию не тянем
                continue
            col = mix("#2ee26d", "#ff3b30", max(0.0, min(1.0, (a[4] - 30) / 70.0)))
            (xa, ya), (xb, yb) = P(a), P(b)
            cv.create_line(xa, ya, xb, yb, fill=col, width=2, capstyle="round")
        sx, sy = P(pts[0])
        ex, ey = P(pts[-1])
        cv.create_oval(sx - 4, sy - 4, sx + 4, sy + 4, fill=UI_FG, outline="")
        cv.create_oval(ex - 5, ey - 5, ex + 5, ey + 5, fill=UI_ACCENT, outline=UI_FG)

    # ---- вкладка «Вождение»
    def tab_drive(self, g, ss, js):
        a = ETS2STATS.sum_acc([s["acc"] for s in ss])
        d = ETS2STATS.derived(a)
        km = a.get("km", 0)
        if not km:
            tk.Label(g, text=tr("В выбранном периоде нет данных о поездках."), bg=UI_BG, fg=UI_DIM).grid(row=0, column=0, columnspan=3, sticky="w")
            return
        sty = d["style"]
        self.kv(self.card(g, "Стиль вождения", 0, 0, sub=tr("условная оценка")), [
            ("Оценка", f"{sty:.0f} / 100" if sty is not None else "—"),
            ("Резких торможений на 100 км", self.n1(d["hard_brakes_100"])), ("Экстренных торможений", str(int(a.get("emergency_brakes", 0)))),
            ("Ударов на 1000 км", self.n1(d["collisions_1000"])), ("Ударов всего", str(int(a.get("collisions", 0)))),
            ("Резкие повороты", self.dur(a.get("hard_corner_s", 0))), ("Ремонтов", str(int(a.get("repairs", 0))))])
        self.kv(self.card(g, "Скорость и лимит", 0, 1), [
            ("Максимальная", f"{self.n0(a.get('v_max', 0))} {tr('км/ч')}"), ("Средняя в движении", f"{self.n0(d['avg_kmh'])} {tr('км/ч')}"),
            ("Над лимитом", f"{self.pct(d['over_share'])} · {self.dur(a.get('over_s', 0))}" if a.get("limit_s") else ""),
            ("Больше лимита на 10+ км/ч", self.pct(d["over10_share"]) if a.get("limit_s") else ""),
            ("Макс. превышение", f"{self.n0(a.get('over_max', 0))} {tr('км/ч')}" if a.get("over_max") else ""),
            ("Круиз-контроль", f"{self.pct(d['cruise_share'])} {tr('пути')}"), ("Задним ходом", self.km(a.get("km_reverse", 0)))])
        self.kv(self.card(g, "Двигатель и коробка", 0, 2), [
            ("Средние обороты", f"{self.n0(d['avg_rpm'])} {tr('об/мин')}"), ("Максимум оборотов", f"{self.n0(a.get('rpm_max', 0))}"),
            ("У красной зоны", self.dur(a.get("redline_s", 0))), ("Переключений", self.n0(a.get("shifts", 0))),
            ("Моторный тормоз", self.dur(a.get("motor_brake_s", 0))), ("Замедлитель", self.dur(a.get("retarder_s", 0))),
            ("Температура: масло / вода", f"{self.n0(a.get('oil_temp_max', 0))} / {self.n0(a.get('water_temp_max', 0))} °C")])
        self.kv(self.card(g, "Топливо", 1, 0), [
            ("Расход", f"{self.n1(d['l100'])} {tr('л/100 км')}" if d["l100"] else ""), ("Сожжено всего", f"{self.n0(a.get('fuel_used', 0))} {tr('л')}"),
            ("На холостом", f"{self.n1(d['idle_l_h'])} {tr('л/ч')}" if d["idle_l_h"] else ""),
            ("Заправок", f"{int(a.get('refuels', 0))} · {self.n0(a.get('refuel_l', 0))} {tr('л')}"),
            ("AdBlue", f"{self.n1(d['adblue_l100'])} {tr('л/100 км')}" if d["adblue_l100"] else ""),
            ("Лампа «мало топлива»", self.dur(a.get("fuel_warn_s", 0)))])
        self.kv(self.card(g, "Педали и перегрузки", 1, 1), [
            ("Газ в среднем", self.pct(d["avg_throttle"])), ("Тормоз в среднем", self.pct(d["avg_brake"])),
            ("Газ в пол", self.dur(a.get("full_thr_s", 0))), ("На тормозе", self.dur(a.get("brake_s", 0))),
            ("Макс. торможение", f"{a.get('max_decel', 0):.1f} {tr('м/с²')}"), ("Макс. разгон", f"{a.get('max_accel', 0):.1f} {tr('м/с²')}"),
            ("Макс. боковая", f"{a.get('max_lat', 0):.1f} {tr('м/с²')}"), ("Температура тормозов", f"{self.n0(a.get('brake_temp_max', 0))} °C")])
        self.kv(self.card(g, "Свет и время суток", 1, 2), [
            ("Ночью", f"{self.pct(d['night_share'])} {tr('пути')} · {self.dur(a.get('night_s', 0))}"),
            ("Ближний свет", self.dur(a.get("low_s", 0))), ("Дальний свет", self.dur(a.get("high_s", 0))), ("Дворники", self.dur(a.get("wipers_s", 0))),
            ("Поворотники включал", self.n0(a.get("blink_toggles", 0))), ("Аварийка", self.dur(a.get("hazard_s", 0))),
            ("Маячок / доп. свет", f"{self.dur(a.get('beacon_s', 0))} / {self.dur(a.get('aux_s', 0))}"), ("Ручник включал", self.n0(a.get("park_engages", 0)))])
        dm = [("Двигатель", a.get("dmg_engine", 0)), ("Коробка", a.get("dmg_trans", 0)), ("Кабина", a.get("dmg_cabin", 0)), ("Шасси", a.get("dmg_chassis", 0)),
              ("Колёса", a.get("dmg_wheels", 0)), ("Прицеп", a.get("dmg_trailer", 0))]
        self.kv(self.card(g, "Повреждения за период", 2, 0, sub=tr("сумма ударов")), [(n, f"{v * 100:.1f}%") for n, v in dm])
        self.kv(self.card(g, "Рельеф и дорога", 2, 1), [
            ("Набор высоты", f"{self.n0(a.get('climb_m', 0))} {tr('м')}"), ("Спуск", f"{self.n0(a.get('descend_m', 0))} {tr('м')}"),
            ("С грузом", f"{self.pct(d['loaded_share'])} {tr('пути')}"), ("С прицепом", self.km(a.get("km_trailer", 0))),
            ("Отдыхов", str(int(a.get("rests", 0)))), ("Запас до отдыха, мин", self.n0(a["rest_min"]) if a.get("rest_min", -1) >= 0 else "")])
        self.hist_card(g, a, 2, 2, 1)

    # ---- вкладка «События»
    def tab_events(self, g, ss, js):
        kinds = self.EV_GROUPS.get(self.evf)
        ev = ETS2STATS.load_events(self.snap.get("folder"), kinds, 600)
        row = tk.Frame(g, bg=UI_BG)
        row.grid(row=0, column=0, columnspan=3, sticky="w", padx=6)
        self.seg(row, self.EV_FILTERS, self.evf, self.set_evf).pack(side="left")
        if not ev:
            tk.Label(g, text=tr("Событий нет."), bg=UI_BG, fg=UI_DIM).grid(row=1, column=0, columnspan=3, sticky="w", padx=8, pady=8)
            return
        box = RoundBox(g, radius=12, fill=UI_BG, border=mix(UI_BORDER, UI_DIM, 0.35))
        box.grid(row=1, column=0, columnspan=3, sticky="ew", padx=6, pady=6)
        cols = (("when", "Когда", 130, "w"), ("kind", "Событие", 150, "w"), ("what", "Подробности", 560, "w"), ("speed", "Км/ч", 54, "e"))
        tree = ttk.Treeview(box.inner, columns=[c[0] for c in cols], show="headings", height=18, selectmode="browse")
        for k, name, w, an in cols:
            tree.heading(k, text=tr(name))
            tree.column(k, width=w, minwidth=w, anchor=an, stretch=(k == "what"))
        sb = ttk.Scrollbar(box.inner, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        sb.pack(side="right", fill="y", pady=4)
        tree.tag_configure("bad", foreground="#ff6b5e")
        tree.tag_configure("dim", foreground=UI_DIM)
        for i, e in enumerate(ev):
            kind = e.get("e", "")
            tags = ("bad",) if kind in ("fine", "damage") else (("dim",) if kind in ("session_start", "session_end") else ())
            tree.insert("", "end", iid=str(i), tags=tags, values=(self.when(e.get("t")), tr(self.EV_NAMES.get(kind, kind)), self.ev_text(e), self.n0(e.get("speed", 0))))

    def ev_text(self, e):
        k = e.get("e")
        if k == "fine":
            return f"{tr(self.OFFENCE.get(e.get('offence', ''), e.get('offence', '')))} · {self.money(e.get('amount', 0))}"
        if k == "toll":
            return self.money(e.get("amount", 0))
        if k in ("ferry", "train"):
            return f"{e.get('from', '')} → {e.get('to', '')} · {self.money(e.get('amount', 0))}"
        if k == "refuel":
            return f"+{self.n0(e.get('liters', 0))} {tr('л')} ({tr('в баке')} {self.n0(e.get('fuel', 0))})"
        if k == "damage":
            parts = [f"{n} {e[key] * 100:.1f}%" for key, n in (("cabin", "кабина"), ("chassis", "шасси"), ("trailer", "прицеп"), ("engine", "двигатель"), ("wheels", "колёса"), ("trans", "коробка")) if e.get(key, 0) > 0.0004]
            return f"{tr('на скорости')} {self.n0(e.get('speed_hit', 0))} {tr('км/ч')} · " + ", ".join(tr(p.split(' ')[0]) + " " + p.split(' ')[1] for p in parts)
        if k == "job_start":
            return f"{e.get('cargo', '')}: {e.get('src', '')} → {e.get('dst', '')} · {self.money(e.get('income', 0))}"
        if k in ("job_delivered", "job_end"):
            return f"{e.get('cargo', '')}: {e.get('src', '')} → {e.get('dst', '')}"
        if k == "rest":
            return tr("Выспался: запас до отдыха восстановлен")
        return ""


def lap_str(t):
    """время круга для таблиц: 1:23.456, пусто — «—»"""
    return fmt_time(t) if isinstance(t, (int, float)) and t > 0 else "—"


class ReplayEditor:
    """rF2: редактор повторов. Открываем .Vcr, видим круги всех пилотов, отмечаем нужные — лаунчер собирает новый повтор
    (каждый круг — отдельная машина, все стартуют вместе), который можно открыть в игре. Как rF2 Replay Office."""
    LAP_COLS = (("name", "Пилот", 170, "w"), ("veh", "Машина", 150, "w"), ("num", "Круг", 46, "e"), ("time", "Время", 82, "e"),
                ("s1", "S1", 72, "e"), ("s2", "S2", 72, "e"), ("s3", "S3", 72, "e"))
    ALL = "Все"

    def __init__(self, body, app):
        self.app, self.body = app, body
        self.rep = None
        self.path = ""
        self.laps = []
        self.picks = []
        self._rows = {}
        self.busy = False
        self._q = queue.Queue()
        self._sort = ("name", False)
        self.after_id = None
        self.build()

    # --- интерфейс -------------------------------------------------------------------------------------------
    def replays_dir(self, ask=False):
        """UserData\\Replays игры: папка rFactor 2 берётся из библиотек Steam или из того, что вы указали раньше."""
        root = self.app.cfg.get("rf2_dir") or find_rf2_dir()
        if not root and ask:
            root = filedialog.askdirectory(parent=self.app.root, title=tr("Папка rFactor 2 (где лежат Bin64 и UserData)")) or ""
            if root:
                self.app.cfg["rf2_dir"] = root
                try:
                    write_json(LAUNCHER_CFG, self.app.cfg)
                except Exception:                        # noqa: BLE001
                    pass
        if not root or not os.path.isdir(os.path.join(root, "UserData")):
            return ""
        d = os.path.join(root, "UserData", "Replays")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            return ""
        return d

    def build(self):
        body = self.body
        src = section(body, "Исходный повтор")
        src.pack(fill="x", pady=(0, 10))
        r = ttk.Frame(src)
        r.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Button(r, text="Открыть повтор…", style="Accent.TButton", command=self.pick).pack(side="left")
        self.files = ttk.Combobox(r, state="readonly", width=44)
        self.files.pack(side="left", padx=(10, 0))
        self.files.bind("<<ComboboxSelected>>", lambda e: self.open_listed())
        self._listed = []
        self.fill_files()
        self.info = ttk.Label(src, text="Выберите повтор .Vcr из UserData\\Replays (он появляется там после гонки или сохранения повтора в игре).",
                              style="Dim.TLabel", justify="left", wraplength=820)
        self.info.pack(anchor="w", padx=6, pady=(2, 4))

        cols = ttk.Frame(body)
        cols.pack(fill="both", expand=True)
        cols.columnconfigure(0, weight=3)
        cols.columnconfigure(1, weight=2)
        left = section(cols, "Круги в повторе")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = section(cols, "Новый повтор")
        right.grid(row=0, column=1, sticky="nsew")
        # левая часть: фильтры и таблица кругов
        fl = ttk.Frame(left)
        fl.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Label(fl, text="Пилот:", style="Dim.TLabel").pack(side="left")
        self.f_name = ttk.Combobox(fl, state="readonly", width=24, values=[tr(self.ALL)])
        self.f_name.set(tr(self.ALL))
        self.f_name.pack(side="left", padx=(6, 12))
        self.f_name.bind("<<ComboboxSelected>>", lambda e: self.refresh_laps())
        self.f_valid = tk.BooleanVar(value=True)
        ttk.Checkbutton(fl, text="только с временем", variable=self.f_valid, command=self.refresh_laps).pack(side="left")
        tf = ttk.Frame(left)
        tf.pack(fill="both", expand=True, padx=6)
        self.tree = ttk.Treeview(tf, columns=[c[0] for c in self.LAP_COLS], show="headings", selectmode="extended", height=14)
        for k, name, w, an in self.LAP_COLS:
            self.tree.heading(k, text=tr(name), command=lambda k=k: self.sort_by(k))
            self.tree.column(k, width=w, minwidth=40, anchor=an, stretch=(k == "name"))
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("best", foreground="#b57bff")
        self.tree.bind("<Double-1>", lambda e: self.add_selected())
        bl = ttk.Frame(left)
        bl.pack(fill="x", padx=6, pady=(6, 4))
        ttk.Button(bl, text="Добавить выбранные →", command=self.add_selected).pack(side="left")
        ttk.Button(bl, text="Лучшие круги всех пилотов", command=self.add_best).pack(side="left", padx=(8, 0))
        # правая часть: что попадёт в новый повтор
        tf2 = ttk.Frame(right)
        tf2.pack(fill="both", expand=True, padx=6)
        self.out = ttk.Treeview(tf2, columns=("n", "name", "num", "time"), show="headings", selectmode="extended", height=14)
        for k, name, w, an in (("n", "№", 30, "e"), ("name", "Пилот", 150, "w"), ("num", "Круг", 44, "e"), ("time", "Время", 80, "e")):
            self.out.heading(k, text=tr(name))
            self.out.column(k, width=w, minwidth=30, anchor=an, stretch=(k == "name"))
        sb2 = ttk.Scrollbar(tf2, orient="vertical", command=self.out.yview)
        self.out.configure(yscrollcommand=sb2.set)
        self.out.pack(side="left", fill="both", expand=True)
        sb2.pack(side="right", fill="y")
        br = ttk.Frame(right)
        br.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Button(br, text="▲", width=3, command=lambda: self.move(-1)).pack(side="left")
        ttk.Button(br, text="▼", width=3, command=lambda: self.move(1)).pack(side="left", padx=(4, 0))
        ttk.Button(br, text="Убрать", command=self.remove).pack(side="left", padx=(8, 0))
        ttk.Button(br, text="Очистить", command=self.clear).pack(side="left", padx=(4, 0))
        self.save_btn = ttk.Button(right, text="Сохранить новый повтор…", style="Accent.TButton", command=self.save)
        self.save_btn.pack(anchor="w", padx=6, pady=(6, 2))
        self.status = ttk.Label(right, text="", style="Dim.TLabel", justify="left", wraplength=330)
        self.status.pack(anchor="w", padx=6, pady=(2, 6))
        self.refresh_out()

    def fill_files(self):
        d = self.replays_dir()
        items = []
        if d:
            try:
                for fn in os.listdir(d):
                    if fn.lower().endswith(".vcr"):
                        fp = os.path.join(d, fn)
                        items.append((os.path.getmtime(fp), fp))
            except OSError:
                pass
        items.sort(reverse=True)
        self._listed = [p for _, p in items[:40]]
        names = [os.path.basename(p) + "  ·  " + str(round(os.path.getsize(p) / 1048576)) + " МБ" for p in self._listed]
        self.files.configure(values=names)
        if not names:
            self.files.set(tr("(повторы не найдены — нажмите «Открыть повтор…»)"))

    def open_listed(self):
        i = self.files.current()
        if 0 <= i < len(self._listed):
            self.load(self._listed[i])

    def pick(self):
        path = filedialog.askopenfilename(parent=self.app.root, title=tr("Повтор rFactor 2"), initialdir=self.replays_dir() or None,
                                          filetypes=[(tr("Повторы rFactor 2"), "*.vcr *.Vcr *.VCR"), (tr("Все файлы"), "*.*")])
        if path:
            self.load(path)

    # --- загрузка повтора ------------------------------------------------------------------------------------
    def say(self, text):
        try:
            self.status.config(text=tr(text))
        except tk.TclError:
            pass

    def load(self, path):
        if self.busy:
            return
        self.busy = True
        self.info.config(text=tr("Читаю повтор…") + " " + os.path.basename(path))
        threading.Thread(target=self._load_job, args=(path,), daemon=True).start()
        self.after_id = self.body.after(150, self._poll)

    def _load_job(self, path):
        try:
            self._q.put(("loaded", path, VCR.open_replay(path)))
        except Exception as e:                           # noqa: BLE001
            self._q.put(("error", str(e) or e.__class__.__name__))

    def _poll(self):
        try:
            while True:
                m = self._q.get_nowait()
                if m[0] == "loaded":
                    self.busy = False
                    self.on_loaded(m[1], m[2])
                elif m[0] == "error":
                    self.busy = False
                    self.info.config(text=tr("Не получилось открыть повтор: ") + m[1])
                elif m[0] == "progress":
                    self.say(m[1])
                elif m[0] == "saved":
                    self.busy = False
                    self.refresh_out()
                    self.status.config(text=m[1])
                    self.fill_files()
                elif m[0] == "save_error":
                    self.busy = False
                    self.refresh_out()
                    self.status.config(text=tr("Не получилось сохранить: ") + m[1])
        except queue.Empty:
            pass
        except tk.TclError:
            return
        if self.busy:
            self.after_id = self.body.after(150, self._poll)

    def on_loaded(self, path, rep):
        self.rep, self.path = rep, path
        self.laps = list(rep.laps)
        self.picks = []
        names = sorted({L.name for L in self.laps})
        self.f_name.configure(values=[tr(self.ALL)] + names)
        self.f_name.set(tr(self.ALL))
        self.info.config(text=os.path.basename(path) + "  ·  " + str(len(rep.drivers)) + " " + tr("машин") + "  ·  " +
                         str(len(self.laps)) + " " + tr("кругов"))
        self.refresh_laps()
        self.refresh_out()
        self.say("Отметьте круги слева (двойной клик или кнопка) и сохраните новый повтор.")

    # --- таблица кругов --------------------------------------------------------------------------------------
    def lap_values(self, L):
        s1 = L.s1
        s2 = (L.s2 - L.s1) if (L.s2 and L.s1) else None
        s3 = (L.time - L.s2) if (L.time and L.s2) else None
        return (L.name, L.veh.replace(".VEH", "").replace(".veh", ""), L.num, lap_str(L.time), lap_str(s1), lap_str(s2), lap_str(s3))

    def sort_by(self, key):
        col, rev = self._sort
        self._sort = (key, (not rev) if col == key else False)
        self.refresh_laps()

    def refresh_laps(self):
        t = self.tree
        t.delete(*t.get_children())
        who = self.f_name.get()
        rows = [L for L in self.laps if (who == tr(self.ALL) or L.name == who) and (L.time or not self.f_valid.get())]
        key, rev = self._sort
        idx = {c[0]: i for i, c in enumerate(self.LAP_COLS)}

        def k(L):
            if key == "time":
                return (L.time is None, L.time or 0.0)
            if key == "num":
                return (False, L.num)
            return (False, self.lap_values(L)[idx[key]])
        rows.sort(key=k, reverse=rev)
        best = {}
        for L in self.laps:
            if L.time and (L.driver not in best or L.time < best[L.driver]):
                best[L.driver] = L.time
        self._rows = {}
        for i, L in enumerate(rows):
            iid = str(i)
            self._rows[iid] = L
            t.insert("", "end", iid=iid, values=self.lap_values(L), tags=(("best",) if L.time and best.get(L.driver) == L.time else ()))

    def refresh_out(self):
        o = self.out
        o.delete(*o.get_children())
        for i, L in enumerate(self.picks):
            o.insert("", "end", iid=str(i), values=(i + 1, L.name, L.num, lap_str(L.time)))
        self.save_btn.config(state="normal" if self.picks and not self.busy else "disabled")

    # --- набор кругов ----------------------------------------------------------------------------------------
    def add_selected(self):
        for iid in self.tree.selection():
            L = self._rows.get(iid)
            if L is not None and L not in self.picks and len(self.picks) < 100:
                self.picks.append(L)
        self.refresh_out()

    def add_best(self):
        best = {}
        for L in self.laps:
            if L.time and (L.driver not in best or L.time < best[L.driver].time):
                best[L.driver] = L
        for L in sorted(best.values(), key=lambda x: x.time):
            if L not in self.picks and len(self.picks) < 100:
                self.picks.append(L)
        self.refresh_out()

    def selected_out(self):
        return sorted(int(i) for i in self.out.selection())

    def remove(self):
        for i in reversed(self.selected_out()):
            del self.picks[i]
        self.refresh_out()

    def clear(self):
        self.picks = []
        self.refresh_out()

    def move(self, d):
        sel = self.selected_out()
        if not sel or (d < 0 and sel[0] == 0) or (d > 0 and sel[-1] == len(self.picks) - 1):
            return
        for i in (sel if d < 0 else reversed(sel)):
            self.picks[i + d], self.picks[i] = self.picks[i], self.picks[i + d]
        self.refresh_out()
        for i in sel:
            self.out.selection_add(str(i + d))

    # --- сохранение ------------------------------------------------------------------------------------------
    def save(self):
        if self.busy or not self.picks or self.rep is None:
            return
        base = os.path.splitext(os.path.basename(self.path))[0]
        d = self.replays_dir(ask=True)
        if d:                                            # кладём прямо в UserData\\Replays, чтобы повтор сразу был виден в игре
            out = os.path.join(d, base + "_laps.Vcr")
            n = 2
            while os.path.exists(out):
                out = os.path.join(d, base + "_laps" + str(n) + ".Vcr")
                n += 1
        else:
            out = filedialog.asksaveasfilename(parent=self.app.root, title=tr("Сохранить новый повтор"), defaultextension=".Vcr",
                                               initialdir=os.path.dirname(self.path), initialfile=base + "_laps.Vcr",
                                               filetypes=[(tr("Повторы rFactor 2"), "*.Vcr"), (tr("Все файлы"), "*.*")])
        if not out:
            return
        if os.path.abspath(out).lower() == os.path.abspath(self.path).lower():
            mb_error("Повтор", "Нельзя сохранять поверх исходного повтора: выберите другое имя.")
            return
        self.busy = True
        self.save_btn.config(state="disabled")
        self.say("Собираю повтор…")
        threading.Thread(target=self._save_job, args=(self.rep, list(self.picks), out), daemon=True).start()
        self.after_id = self.body.after(150, self._poll)

    def _save_job(self, rep, picks, out):
        try:
            rep.build(picks, out, progress=lambda f, t="": self._q.put(("progress", (t or "Собираю повтор…") + "  " + str(int(f * 100)) + "%")))
            mb = os.path.getsize(out) / 1048576
            self._q.put(("saved", tr("Готово: ") + os.path.basename(out) + " · " + format(mb, ".1f") + " " + tr("МБ") + " · " + str(len(picks)) + " " +
                         tr("кругов") + ". " + tr("Откройте его в игре: Мониторинг → Повторы.")))
        except Exception as e:                           # noqa: BLE001
            self._q.put(("save_error", str(e) or e.__class__.__name__))


class SetupsPage(ScrollPage):
    """Отдельный экран «Сетапы»: подбор бесплатных сетапов HYMO / P1Doks под текущую трассу и машину (Le Mans Ultimate).
    Для rFactor 2 вместо него — «Повторы»: редактор повторов (круги выбранных пилотов в новый .Vcr)."""
    TITLE = "Сетапы"
    SUB = "Бесплатные сетапы из открытого репозитория. Зайдите на трассу в игре, потом нажмите кнопку: лаунчер возьмёт трассу и машину у оверлея, найдёт подходящие сетапы и положит выбранные в UserData\\player\\Settings. Уже имеющиеся файлы не перезаписываются."
    TITLE_RF2 = "Повторы rFactor 2"
    SUB_RF2 = "Соберите свой повтор: откройте любой повтор гонки, отметьте круги нужных пилотов — лаунчер запишет новый файл, где эти круги едут одновременно. Исходный повтор не меняется."

    def rebuild(self):
        rf = self.app.selected == "rf2" and VCR is not None
        self.TITLE = self.TITLE_RF2 if rf else SetupsPage.TITLE
        self.SUB = self.SUB_RF2 if rf else SetupsPage.SUB
        super().rebuild()

    def fill(self, body):
        if self.app.selected == "rf2" and VCR is not None:
            self.editor = ReplayEditor(body, self.app)
            return
        p = self.app.panels.get("lmu")
        if self.app.selected != "lmu" or setups is None or p is None:
            sec = section(body, "Сетапы")
            sec.pack(fill="x", pady=(0, 10))
            ttk.Label(sec, text="Сетапы пока есть только для Le Mans Ultimate.", style="Dim.TLabel", wraplength=700).pack(anchor="w", pady=6, padx=6)
            ttk.Button(sec, text="Открыть Le Mans Ultimate", command=lambda: self.app.pick_game("lmu") or self.app.show_setups()).pack(anchor="w", padx=6, pady=(0, 6))
            return
        sess = setups.read_session(LOGS) or {}
        fresh = sess.get("game") in (None, "lmu") and sess.get("track") and time.time() - float(sess.get("t", 0) or 0) < 6 * 3600
        cur = section(body, "Сейчас в игре")
        cur.pack(fill="x", pady=(0, 10))
        for cap, val in (("Трасса", sess.get("track") if fresh else tr("зайдите на трассу с оверлеем")),
                         ("Машина", f"{sess.get('model', '')} {sess.get('vehicle', '')}".strip() if fresh else "—"),
                         ("В наборе лаунчера", str(len(getattr(setups, "PACK_KNOWN", []))))):
            r = ttk.Frame(cur)
            r.pack(fill="x", padx=6, pady=3)
            ttk.Label(r, text=cap, style="Dim.TLabel").pack(side="left")
            ttk.Label(r, text=val or "—").pack(side="right")
        sc = section(body, "Подбор и установка")
        sc.pack(fill="x", pady=(0, 10))
        ttk.Button(sc, text="Подобрать сетапы для этой трассы и машины", style="Accent.TButton", command=p.download_setups).pack(anchor="w", padx=6, pady=(6, 0))
        ttk.Button(sc, text="Папка со своими сетапами…", command=p.pick_setups_dir).pack(anchor="w", padx=6, pady=(8, 0))
        p.setups_dir_lab = ttk.Label(sc, text="", style="Dim.TLabel", justify="left", wraplength=800)
        p.setups_dir_lab.pack(anchor="w", padx=6, pady=(4, 0))
        p.setup_info = ttk.Label(sc, text="", style="Dim.TLabel", justify="left", wraplength=800)
        p.setup_info.pack(anchor="w", padx=6, pady=(6, 6))
        p.show_setups_dir()


class AppsPage(ScrollPage):
    """Отдельный экран «Программы»: что запускать вместе с оверлеем выбранной игры (RaceLab, SimHub, Crew Chief и свои)."""
    TITLE = "Программы"
    SUB = "Программы, которые запускаются вместе с оверлеем выбранной игры (например, RaceLab, SimHub, Crew Chief). Для каждой игры свой набор."

    def fill(self, body):
        p = self.app.panels.get(self.app.selected)
        if p is None:
            return
        ttk.Label(body, text=tr("Игра: ") + GAMES.get(self.app.selected, self.app.selected), style="Dim.TLabel").pack(anchor="w", pady=(0, 8))

        def card(title, side=None):
            sec = section(body, title)
            sec.pack(fill="x", pady=(0, 10))
            sec._r = 0
            return sec
        p.card = card                                   # те же поля, что и на странице игры, но в обычных (не сворачиваемых) разделах
        try:
            p.build_apps(body, body)
        finally:
            del p.card


class Sidebar(tk.Frame):
    """Основные разделы лаунчера, версия и индикатор загрузки обновления."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=UI_PANEL, width=199)
        self.pack_propagate(False)
        brand = Brand(self, bg=UI_PANEL)
        brand.pack(anchor="w", padx=14, pady=(22, 20))
        actions = (
            ("home", "Главная", app.show_home),
            ("overlay", "Панели оверлея", app.open_overlay),
            ("stats", "Статистика", app.show_stats),
            ("setups", "Сетапы", lambda: app.open_panel_page("general", "Сетапы")),
            ("apps", "Программы", lambda: app.open_panel_page("apps")),
            ("settings", "Настройки лаунчера", app.show_settings),
        )
        self.tabs = {}
        for key, label, action in actions:
            row = tk.Frame(self, bg=UI_PANEL)
            row.pack(fill="x", padx=10, pady=3)
            stripe = tk.Frame(row, bg=UI_PANEL, width=3)
            stripe.pack(side="left", fill="y")
            button = tk.Button(row, text=tr(label), command=action, anchor="w", bd=0, relief="flat",
                               bg=UI_PANEL, fg=UI_DIM, activebackground=UI_ACTIVE, activeforeground=UI_FG,
                               font=("Segoe UI Semibold", 10), padx=12, pady=9, cursor="hand2")
            button.pack(side="left", fill="x", expand=True)
            self.tabs[key] = button, stripe
        footer = tk.Frame(self, bg=UI_PANEL)
        footer.pack(side="bottom", fill="x", padx=12, pady=14)
        self.ver = StatusChip(footer, bg=UI_PANEL, max_width=175)
        self.ver.pack(anchor="w")
        self.ver.set(f"{tr('Версия')} {APP_VERSION}", "off")
        self.ver.configure(cursor="hand2")
        self.ver.bind("<Button-1>", lambda event: app.on_version_click())
        self.prog = tk.Canvas(footer, height=6, bg=UI_PANEL, highlightthickness=0)
        self.prog.pack(fill="x", pady=(3, 0))
        self._pf = None
        self.prog.bind("<Configure>", lambda event: self.show_progress(self._pf))
        self.cur = None

    def show_progress(self, frac):
        """Строка скачивания обновления под чипом версии: frac от 0 до 1, None — убрать."""
        self._pf = frac
        try:
            c = self.prog
            c.delete("all")
            if frac is None:
                return
            w = max(10, c.winfo_width())
            c.create_rectangle(0, 1, w, 5, fill=mix(UI_BG, UI_DIM, 0.25), outline="")
            c.create_rectangle(0, 1, max(3, w * max(0.0, min(1.0, frac))), 5, fill=UI_ACCENT, outline="")
        except tk.TclError:
            pass

    def relabel(self, name, text):
        """Меняет подпись вкладки (для rFactor 2 «Сетапы» превращаются в «Повторы»)."""
        lb = self.tabs[name][0]
        try:
            if lb.cget("text") != tr(text):
                lb.config(text=tr(text))
        except tk.TclError:
            pass

    def mark(self, name):
        """Подсветка текущей вкладки (name — одна из NAMES или None)."""
        self.cur = name
        for n, (lb, line) in self.tabs.items():
            on = n == name
            try:
                lb.config(fg=UI_FG if on else UI_DIM, cursor="arrow" if on else "hand2")
                lb.config(bg=UI_ACTIVE if on else UI_PANEL)
                line.config(bg=UI_ACCENT if on else UI_PANEL)
            except tk.TclError:
                pass


class HomePage(tk.Frame):
    """2.15: экран «Главная» — свой заголовок с вкладками, ряд игр, карточка выбранной игры с кнопками запуска, статус,
    последняя сессия, сетапы и программы, которые стартуют вместе с игрой. Шапка с играми и левое меню здесь скрыты, верхняя панель вкладок — общая для всех страниц."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=UI_BG)
        self.app = app
        self._tick, self._hero_img, self._hero_key = None, None, None
        self._found = None
        self._cui, self._mode = {}, None
        pad = 22
        main = tk.Frame(self, bg=UI_BG)
        main.pack(fill="both", expand=True, padx=pad, pady=(18, 16))
        main.columnconfigure(0, weight=1)
        ttk.Label(main, text=tr("Главная"), style="Title.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 8))
        # --- ряд игр ---
        gr = tk.Frame(main, bg=UI_BG)
        gr.grid(row=1, column=0, sticky="ew")
        self.cards = {}
        games = list(GAMES.items()) + [("ac", "Assetto Corsa")] + ([("ets2", "ETS 2")] if ETS2 is not None else [])
        for i, (g, name) in enumerate(games):
            gr.columnconfigure(i, weight=1, uniform="gc")
            cmd = (lambda g=g: self.app.pick_game(g)) if g in GAMES else (lambda g=g: self.app.home_pick(g))
            c = GameCard(gr, g, name, cmd)
            c.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0 if i == len(games) - 1 else 6))
            self.cards[g] = c

        # --- карточка игры и статус ---
        mid = tk.Frame(main, bg=UI_BG)
        mid.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        mid.columnconfigure(0, weight=1)
        self.hero = tk.Canvas(mid, height=300, bg=UI_BG, highlightthickness=0, borderwidth=0)
        self.hero.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.hero._no_tint = True
        self.hero.bind("<Configure>", lambda e: self.draw_hero())
        hb = tk.Frame(self.hero, bg=UI_PANEL)
        self.b_launch = ttk.Button(hb, text="▶  Запустить игру", style="Launch.TButton", command=lambda: self.app.launch_game())
        self.b_launch.pack(side="left")
        self.b_ov = ttk.Button(hb, text="Только оверлей", style="Ghost.TButton", command=lambda: self.panel_call("run_or_stop"))
        self.b_ov.pack(side="left", padx=(10, 0))
        lk = tk.Label(hb, text=tr("Настроить панели →"), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI Semibold", 10), cursor="hand2")
        lk.pack(side="left", padx=(18, 0))
        lk.bind("<Button-1>", lambda e: self.open_panel("general"))
        lk.bind("<Enter>", lambda e: lk.config(fg=UI_FG))
        lk.bind("<Leave>", lambda e: lk.config(fg=UI_DIM))
        self._hb, self._hb_lk = hb, lk

        st = RoundBox(mid, radius=16, fill=UI_PANEL, border=UI_BORDER, outer=UI_BG, autow=False, fillh=True)
        st.configure(width=315)
        st.grid(row=0, column=1, sticky="nsew")
        s_ = tk.Frame(st.inner, bg=UI_PANEL)
        s_.pack(fill="both", expand=True, padx=16, pady=10)
        tk.Label(s_, text=tr("Статус"), bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 11), anchor="w").pack(fill="x", pady=(0, 2))
        self.s_rows = {}
        for key, name in (("game", "Игра"), ("ov", "Оверлей"), ("tel", "Телеметрия")):
            r = tk.Frame(s_, bg=UI_PANEL)
            r.pack(fill="x")
            dot = tk.Label(r, text="●", bg=UI_PANEL, fg=UI_OFF, font=("Segoe UI", 9))
            dot.pack(side="left")
            tk.Label(r, text=tr(name), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), pady=9).pack(side="left", padx=(6, 0))
            val = tk.Label(r, text="—", bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 10), anchor="e")
            val.pack(side="right")
            self.s_rows[key] = (dot, val)
            tk.Frame(s_, bg=UI_BORDER, height=1).pack(fill="x")
        self.b_rf2_plugin = ttk.Button(s_, text=tr("Установить плагин rF2"), style="Ghost.TButton",
                                       command=lambda: self.panel_call("setup_rf2_plugin"))
        for i, (text, var) in enumerate((("Сам определять игру и запускать оверлей", app.auto_var),
                                         ("Закрывать оверлей вместе с игрой", app.close_var))):
            r = tk.Frame(s_, bg=UI_PANEL)
            r.pack(fill="x")
            if i == 0:
                self._first_status_toggle = r
            Toggle(r, "", var, bg=UI_PANEL, command=app.save_cfg).pack(side="right")
            tk.Label(r, text=tr(text), bg=UI_PANEL, fg=UI_FG, font=("Segoe UI", 10), anchor="w", justify="left", wraplength=250,
                     pady=6).pack(side="left", fill="x")
            tk.Frame(s_, bg=UI_BORDER, height=1).pack(fill="x")

        # --- нижние карточки ---
        row = tk.Frame(main, bg=UI_BG)
        row.grid(row=3, column=0, sticky="nsew", pady=(14, 0))
        main.rowconfigure(3, weight=1)
        row.rowconfigure(0, weight=1)
        for i in range(3):
            row.columnconfigure(i, weight=1, uniform="home")
        self.c_sess = self.card(row, 0, "Последняя сессия", "Вся статистика", self.app.show_stats)
        self.c_set, self.c_set_badge = self.card(row, 1, "Сетапы HYMO", "", None, badge=True)
        self.c_apps = self.card(row, 2, "Запускать вместе с игрой", "Настроить", lambda: self.open_panel("apps"))
        self.bind("<Map>", lambda e: self.refresh() if e.widget is self else None, add="+")

    def card(self, parent, col, title, link, cmd, badge=False):
        box = RoundBox(parent, radius=16, fill=UI_PANEL, border=UI_BORDER, outer=UI_BG, autow=False, fillh=True)
        box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 7, 0 if col == 2 else 7))
        f = tk.Frame(box.inner, bg=UI_PANEL)
        f.pack(fill="both", expand=True, padx=14, pady=10)
        hd = tk.Frame(f, bg=UI_PANEL)
        hd.pack(fill="x", pady=(0, 6))
        tl = tk.Label(hd, text=tr(title), bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 11), anchor="w")
        tl.pack(side="left")
        bd = None
        if badge:
            bd = tk.Label(hd, text="", bg=UI_ACCENT, fg=UI_ACCENT_FG, font=("Segoe UI Semibold", 8), padx=6)
        lk = tk.Label(hd, text="", bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10, "underline"), cursor="hand2")
        holder = {"cmd": cmd}
        lk.bind("<Button-1>", lambda e, h_=holder: h_["cmd"] and h_["cmd"]())
        lk.bind("<Enter>", lambda e: lk.config(fg=UI_FG))
        lk.bind("<Leave>", lambda e: lk.config(fg=UI_DIM))
        self._cui[col] = (tl, lk, holder)
        self.set_card(col, title, link, cmd)
        body = tk.Frame(f, bg=UI_PANEL)
        body.pack(fill="both", expand=True)
        return (body, bd) if badge else body

    def set_card(self, col, title, link, cmd):
        """Заголовок и ссылка карточки: на «Главной» ETS 2 и Assetto Corsa в нижнем ряду другие разделы."""
        tl, lk, holder = self._cui[col]
        tl.config(text=tr(title))
        holder["cmd"] = cmd
        if link and cmd:
            lk.config(text=tr(link))
            lk.pack(side="right")
        else:
            lk.pack_forget()

    def sel(self):
        """Что показано на «Главной»: игра с оверлеем, а для Assetto Corsa и ETS 2 — свой набор карточек без перехода на другую страницу."""
        return self.app.home_sub or self.app.selected

    @staticmethod
    def name_of(g):
        return GAMES.get(g) or {"ac": "Assetto Corsa", "ets2": "ETS 2"}.get(g, g)

    def apply_mode(self):
        """Заголовки нижних карточек и кнопки под выбранную игру."""
        g = self.sel()
        if g == self._mode:
            return
        self._mode = g
        self._ets2_key = None
        if g == "ac":
            for i, (code, name, text) in enumerate(AC_TITLES):
                self.set_card(i, name, "", None)
        elif g == "ets2":
            self.set_card(0, "Последний рейс", "", None)
            self.set_card(1, "Всего за рулём", "", None)
            self.set_card(2, "Грузовик", "Оверлей ETS 2", self.app.show_ets2)
        else:
            self.set_card(0, "Последняя сессия", "Вся статистика", self.app.show_stats)
            self.set_card(1, "Сетапы HYMO" if g == "lmu" else ("Силы машин · AOS 94" if g == "rf2" and RF2CARS else "Личные рекорды"), "", None)
            self.set_card(2, "Запускать вместе с игрой", "Настроить", lambda: self.open_panel("apps"))
        self.c_set_badge.pack_forget()
        try:
            if g == "ac":
                self.b_ov.pack_forget()
                self._hb_lk.pack_forget()
            else:
                self.b_ov.pack(side="left", padx=(10, 0))
                self._hb_lk.pack(side="left", padx=(18, 0))
        except tk.TclError:
            pass

    def ets2_stats(self):
        return read_json(os.path.join(LOGS, "ets2-stats.json")) or {}

    def currency(self):
        return (read_json(os.path.join(LOGS, "ets2-ui.json")) or {}).get("currency", "eur")

    def toggle_currency(self):
        new = "eur" if self.currency() == "rub" else "rub"
        write_json(os.path.join(LOGS, "ets2-ui.json"), {"currency": new})
        if new == "rub":
            self.eur_rate()
        self.fill_ets2()

    def eur_rate(self):
        """Курс ЦБ РФ (₽ за 1 €): из кэша, обновляется в фоне раз в 6 часов. None — пока курса нет."""
        path = os.path.join(LOGS, "eur-rate.json")
        c = read_json(path) or {}
        if time.time() - float(c.get("t") or 0) > 6 * 3600 and not getattr(self, "_rate_busy", False):
            self._rate_busy = True

            def work():
                try:
                    j = json.loads(http_get("https://www.cbr-xml-daily.ru/daily_json.js", 10).decode("utf-8"))
                    e = j["Valute"]["EUR"]
                    write_json(path, {"rate": float(e["Value"]) / float(e.get("Nominal") or 1), "t": time.time()})
                    self._sv_new = True
                except Exception as ex:                       # noqa: BLE001
                    log_error(f"курс евро: {ex}")
                    write_json(path, dict(c, t=time.time() - 5 * 3600))     # повтор через час
                self._rate_busy = False
            threading.Thread(target=work, daemon=True).start()
            self.after(500, self._sv_poll)
        return float(c["rate"]) if c.get("rate") else None

    def ets2_avatar(self, body, name, nick=""):
        """Аватарка Steam и название компании над строками. Нет Steam или файла — ничего не рисуем."""
        try:
            path = ETS2SAVE.steam_avatar()
            if not path:
                return
            from PIL import Image, ImageTk
            im = Image.open(path).convert("RGBA").resize((46, 46), Image.LANCZOS)
            self._av = ImageTk.PhotoImage(im, master=body)
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x", pady=(0, 8))
            tk.Label(r, image=self._av, bg=UI_PANEL, bd=0).pack(side="left")
            col = tk.Frame(r, bg=UI_PANEL)
            col.pack(side="left", padx=12)
            tk.Label(col, text=nick or name or "", bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 12), anchor="w").pack(fill="x")
            if nick and name:
                tk.Label(col, text=name, bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9), anchor="w").pack(fill="x")
        except Exception as e:                           # noqa: BLE001
            log_error(f"ETS 2: аватарка: {e}")

    def ets2_save_stats(self):
        """Статистика профиля из сохранений игры (расшифровка ~0,4 с — в фоне, результат кэшируется на минуту)."""
        if ETS2SAVE is None:
            return None
        now = time.time()
        if not getattr(self, "_sv_busy", False) and now - getattr(self, "_sv_t", 0) > 60:
            self._sv_busy, self._sv_t = True, now

            def work():
                try:
                    self._sv = ETS2SAVE.load_stats()
                except Exception as e:                       # noqa: BLE001
                    log_error(f"ETS 2: сохранения: {e}")
                    self._sv = None
                self._sv_busy, self._sv_new = False, True
            threading.Thread(target=work, daemon=True).start()
            self.after(500, self._sv_poll)
        return getattr(self, "_sv", None)

    def _sv_poll(self):
        try:
            if getattr(self, "_sv_busy", False):
                self.after(400, self._sv_poll)
            elif getattr(self, "_sv_new", False):
                self._sv_new = False
                if self.sel() == "ets2" and self.winfo_exists():
                    self.fill_ets2()
        except tk.TclError:
            pass

    @staticmethod
    def kv_rows(body, rows):
        for row in rows:
            cap, val = row[0], row[1]
            click = row[2] if len(row) > 2 else None
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x")
            tk.Label(r, text=tr(cap), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), pady=7).pack(side="left")
            lb = tk.Label(r, text=val or "—", bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 10), anchor="e", justify="right",
                          wraplength=210)
            lb.pack(side="right")
            if click:
                for w in (r, lb):
                    w.configure(cursor="hand2")
                    w.bind("<Button-1>", lambda e, f=click: f())
            tk.Frame(body, bg=UI_BORDER, height=1).pack(fill="x")

    def fill_ac(self):
        for i, body in enumerate((self.c_sess, self.c_set, self.c_apps)):
            for w in body.winfo_children():
                w.destroy()
            code, name, text = AC_TITLES[i]
            tk.Label(body, text=code, bg=UI_PANEL, fg="#e22226", font=("Segoe UI Semibold", 22), anchor="w").pack(fill="x")
            tk.Label(body, text=tr(text), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), justify="left", anchor="w",
                     wraplength=320).pack(fill="x", pady=(6, 0))
        tk.Label(self.c_apps, text=tr("Во всех трёх сработают панели по данным твоей машины: ввод и шифт-лайт, спидометр, шины, двигатель, "
                                      "топливо, журнал кругов, дельта и предупреждения. Таблица и релатив — в ACC, радар — в ACC и AC."),
                 bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9), justify="left", anchor="w", wraplength=320).pack(fill="x", pady=(14, 0))

    def fill_ets2(self):
        st = self.ets2_stats()
        sv0 = self.ets2_save_stats()
        key = repr((st, sv0, self.currency(), self.eur_rate() if self.currency() == "rub" else 0, LANG if "LANG" in globals() else 0))
        if key == getattr(self, "_ets2_key", None) and self.c_set.winfo_children():
            return                                              # данные не менялись — не перерисовываем (иначе мерцает)
        self._ets2_key = key
        for body in (self.c_sess, self.c_set, self.c_apps):
            for w in body.winfo_children():
                w.destroy()
        lj = st.get("last_job")
        if not lj:
            tk.Label(self.c_sess, text=tr("Пока нет данных: запустите оверлей ETS 2 и начните рейс — лаунчер сохранит последний груз и пройденные километры."),
                     bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), justify="left", anchor="w", wraplength=320).pack(fill="x")
        else:
            state = {"active": "в пути", "delivered": "доставлен", "cancelled": "отменён"}.get(lj.get("state"), "")
            when = ""
            if lj.get("t"):
                when = time.strftime("%d.%m.%Y %H:%M", time.localtime(float(lj["t"])))
            route = " → ".join(x for x in (lj.get("src"), lj.get("dst")) if x)
            km = float(lj.get("km") or 0)
            left = float(lj.get("left_km") or 0)
            self.kv_rows(self.c_sess, [
                ("Груз", f"{lj.get('cargo') or '—'}" + (f" · {lj['mass_t']:.1f} т" if lj.get("mass_t") else "")),
                ("Маршрут", route), ("Расстояние", f"{km:,.0f} км".replace(",", " ") + (f" · осталось {left:,.0f}".replace(",", " ") if state == tr("в пути") or lj.get("state") == "active" else "")),
                ("Доход", f"{int(lj.get('income') or 0):,} €".replace(",", " ")), ("Состояние", tr(state) + (f" · {when}" if when else ""))])
        km_total = float(st.get("km_total") or 0)
        sv = sv0
        mine = f"{km_total:,.0f} км · {int(st.get('jobs_done') or 0)} рейс.".replace(",", " ")
        if sv:
            fmt = lambda n: f"{int(n):,}".replace(",", " ")
            rate = self.eur_rate() if self.currency() == "rub" else None
            money = (lambda n: f"{fmt(n * rate)} ₽") if rate else (lambda n: f"{fmt(n)} €")
            rows = [("Всего за рулём", f"{fmt(sv.get('km') or 0)} км"),
                    ("Баланс (нажми — € / ₽)", money(sv.get('money') or 0) + (f" · кредиты {money(sv['debt'])}" if sv.get("debt") else ""), self.toggle_currency),
                    ("Опыт", f"{fmt(sv.get('xp') or 0)} XP"),
                    ("Городов посещено", str(sv.get("cities") or 0)),
                    ("Отменено рейсов", str(sv.get("cancelled") if sv.get("cancelled") is not None else int(st.get("jobs_cancelled") or 0))),
                    ("С оверлеем", mine)]
            when = time.strftime("%d.%m.%Y %H:%M", time.localtime(sv["mtime"])) if sv.get("mtime") else ""
            rows.append(("Сохранение", f"{sv.get('save') or ''} · {when}" + (" · копия .bak" if sv.get("stale") else "")))
            self.ets2_avatar(self.c_set, sv.get("name"), sv.get("nick"))
            self.kv_rows(self.c_set, rows)
        else:
            self.kv_rows(self.c_set, [
                ("Проехано с оверлеем", f"{km_total:,.0f} км".replace(",", " ")),
                ("Доставлено грузов", str(int(st.get("jobs_done") or 0))),
                ("Заработано", f"{int(st.get('income_total') or 0):,} €".replace(",", " ")),
                ("Отменено рейсов", str(int(st.get("jobs_cancelled") or 0)))])
        tr_ = st.get("truck") or {}
        name = f"{tr_.get('brand', '')} {tr_.get('name', '')}".strip()
        self.kv_rows(self.c_apps, [
            ("Модель", name), ("Номер", tr_.get("plate", "")),
            ("Пробег", f"{float(tr_.get('odo') or 0):,.0f} км".replace(",", " ") if tr_.get("odo") else "")])
        if not tr_:
            tk.Label(self.c_apps, text=tr("Данные появятся после первой поездки с включённым оверлеем."), bg=UI_PANEL, fg=UI_DIM,
                     font=("Segoe UI", 9), justify="left", anchor="w", wraplength=320).pack(fill="x", pady=(10, 0))

    # --- действия ---
    def panel(self):
        g = self.app.selected
        if g not in self.app.panels:
            self.app.make_panel(g)
            translate_tree(self.app.panels[g])
            self.app.panels[g].pack_forget()
        return self.app.panels[g]

    def panel_call(self, name, *args):
        try:
            if self.sel() == "ets2":
                getattr(self.app.ets2_page, name)(*args)
            else:
                getattr(self.panel(), name)(*args)
        except Exception as e:                           # noqa: BLE001
            log_error(f"Главная: {name}: {e}")
        self.app.refresh_status()
        self.fill_status()

    def open_panel(self, page, card=None):
        if page == "apps":
            self.app.show_apps()
            return
        if card == "Сетапы":
            self.app.show_setups()
            return
        if self.sel() == "ets2":
            self.app.show_ets2()
            return
        g = self.app.selected
        self.app.select_game(g)
        try:
            p = self.app.panels[g]
            p.show_page(page)
            if card:
                for c in getattr(p, "_cards", []):
                    if str(c.get("title", "")).startswith(card):
                        p._open[c["key"]] = True
                        p.apply_card(c)
        except Exception:                                # noqa: BLE001
            pass

    # --- данные ---
    def refresh(self):
        if self._tick is not None:
            try:
                self.after_cancel(self._tick)
            except tk.TclError:
                pass
            self._tick = None
        try:
            if not self.winfo_ismapped():
                return
            self.apply_mode()
            self.fill_cards()
            self.draw_hero()
            self.fill_status()
            g = self.sel()
            if g == "ac":
                self.fill_ac()
            elif g == "ets2":
                self.fill_ets2()
            else:
                self.fill_session()
                self.fill_setups()
                self.fill_apps()
        except tk.TclError:
            return
        self._tick = self.after(1500, self.tick)

    def tick(self):
        self._tick = None
        try:
            if self.winfo_ismapped():
                self.fill_status()
                self.fill_cards()
                if self.sel() == "ets2":
                    self.fill_ets2()                     # данные рейса обновляет оверлей
                self._tick = self.after(1500, self.tick)
        except tk.TclError:
            pass

    def found(self):
        """Что найдено на диске (считаем один раз): LMU, rF2 и плагин."""
        if self._found is None:
            f = {}
            try:
                f["lmu"] = bool(find_lmu_settings())
                rd = find_rf2_dir()
                f["rf2"] = bool(rd)
                f["rf2_dll"], f["rf2_plugin"] = rf2_plugin_state(rd) if rd else (False, False)
            except Exception:                            # noqa: BLE001
                pass
            self._found = f
        return self._found

    def fill_cards(self):
        a, f = self.app, self.found()
        if self.sel() == "rf2" and not f.get("rf2_plugin"):
            busy = getattr(a, "rf2_plugin_busy", False)
            label = "Устанавливаю…" if busy else "Включить плагин rF2" if f.get("rf2_dll") else "Установить плагин rF2"
            self.b_rf2_plugin.config(text=tr(label), state="disabled" if busy else "normal")
            if not self.b_rf2_plugin.winfo_manager():
                self.b_rf2_plugin.pack(fill="x", pady=(5, 2), before=self._first_status_toggle)
        else:
            self.b_rf2_plugin.pack_forget()
        for g, c in self.cards.items():
            if g == a.detected:
                sub, ok = tr("Запущена"), True
            elif g == "lmu":
                sub, ok = (tr("Найдена · Steam"), True) if f.get("lmu") else (tr("Не найдена в Steam"), False)
            elif g == "rf2":
                label = "Найдена · плагин включён" if f.get("rf2_plugin") else "Найдена · плагин выключен" if f.get("rf2_dll") else "Найдена · нужен плагин"
                sub, ok = (tr(label), True) if f.get("rf2") \
                    else (tr("Не найдена в Steam"), False)
            elif g == "iracing":
                sub, ok = tr("Готова к запуску"), True
            elif g == "ac":
                sub, ok = tr("Скоро"), False
            else:
                sub, ok = tr("Тестовая версия"), True
            c.set(g == self.sel(), sub, ok)

    def draw_hero(self):
        cv = self.hero
        try:
            w, h = cv.winfo_width(), cv.winfo_height()
            if w < 50:
                return
            g = self.sel()
            acc = accent_for(g, ACCENT_BY_GAME)[0]
            key = (w, h, acc, UI_PANEL, UI_THEME_NAME)
            if key != self._hero_key:
                self._hero_key = key
                self._hero_img = hero_image(cv, w, h, acc, UI_PANEL, UI_BORDER, UI_BG)
            cv.delete("all")
            if self._hero_img is not None:
                cv.create_image(0, 0, image=self._hero_img, anchor="nw")
            else:
                r, x1, y1 = 18, w - 1, h - 1
                pts = [r, 0, x1 - r, 0, x1, 0, x1, r, x1, y1 - r, x1, y1, x1 - r, y1, r, y1, 0, y1, 0, y1 - r, 0, r, 0, 0]
                cv.create_polygon(pts, smooth=True, fill=UI_PANEL, outline=UI_BORDER)
            x = 36
            cv.create_text(x, 88, text=self.name_of(g), anchor="w", fill=UI_FG, font=("Segoe UI Semibold", 30))
            cv.create_text(x, 134, text=self.hero_info(), anchor="nw", fill=UI_DIM, font=("Segoe UI", 11), width=max(200, int(w * 0.48)))
            bg = mix(UI_PANEL, acc, 0.05)                    # кнопки стоят на почти чистом фоне карточки
            self._hb.config(bg=bg)
            self._hb_lk.config(bg=bg)
            cv.create_window(x, h - 40, window=self._hb, anchor="w")
            run = (self.app.ets2_page.running() if g == "ets2" else self.app.runner.running() and self.app.runner.game == g) if g != "ac" else False
            self.b_ov.config(text=tr("Остановить оверлей") if run else tr("Только оверлей"))
        except tk.TclError:
            pass

    def hero_info(self):
        g = self.sel()
        if g == "ac":
            return tr("AC, ACC и EVO — одна плашка. Оверлей будет сам определять запущенную игру и работать с общим профилем настроек. "
                      "Формат данных игр нужно проверить на реальных запусках.")
        if g == "ets2":
            st = self.ets2_stats()
            tk_ = st.get("truck") or {}
            nm = f"{tk_.get('brand', '')} {tk_.get('name', '')}".strip()
            parts = [nm] if nm else []
            if st.get("km_total"):
                parts.append(f"{float(st['km_total']):,.0f} {tr('км за рулём')}".replace(",", " "))
            if st.get("jobs_done"):
                parts.append(f"{int(st['jobs_done'])} {tr('грузов доставлено')}")
            return " · ".join(parts) if parts else tr("Телеметрия через плагин SDK. Все окна оверлея настраиваются на странице «Оверлей».")
        p = self.app.panels.get(g)
        parts = []
        if p is not None:
            try:
                els = [e for _, _, e in p.pages() if e is not None]
                parts.append(f"{tr('включено')} {sum(1 for e in els if p.v[e].get())} {tr('панелей из')} {len(els)}")
                lay = p.saved_layouts()
                if lay:
                    parts.append(f"{tr('раскладок')}: {len(lay)}")
            except (tk.TclError, KeyError, AttributeError):
                pass
        names = self.app_names()
        if names:
            parts.append(tr("с игрой") + ": " + ", ".join(names))
        return " · ".join(parts).capitalize() if parts else ""

    def fill_status(self):
        a, r = self.app, self.app.runner
        g = a.detected
        run = r.running()
        vals = {"game": (GAMES[g] if g else tr("не запущена"), UI_GREEN if g else UI_OFF),
                "ov": ((tr("работает") + (" · " + GAMES[r.game] if r.game in GAMES else "")) if run else tr("остановлен"),
                       UI_GREEN if run else UI_OFF)}
        ep = a.ets2_page if self.sel() == "ets2" else None
        if ep is not None:
            running = ep.running()
            demo = getattr(ep, "demo", False)
            tel = ("live" if demo else telemetry_status("ets2")) if running else "unknown"
            game_on = tel == "live" and not demo
            vals["game"] = ("Euro Truck Simulator 2" if game_on else tr("не запущена"), UI_GREEN if game_on else UI_OFF)
            vals["ov"] = (tr("работает") if running else tr("остановлен"), UI_GREEN if running else UI_OFF)
        elif run:
            tel = "live" if r.mode == "demo" else telemetry_status(r.game)
        else:
            tel = "waiting" if a.auto_var.get() else "unknown"
        vals["tel"] = {
            "live": (tr("идёт"), UI_GREEN),
            "waiting": (tr("ждёт игру"), "#f5b921"),
            "stale": (tr("Нет свежих данных"), "#f5b921"),
            "unknown": ("—", UI_OFF),
        }[tel]
        for k, (txt, col) in vals.items():
            dot, val = self.s_rows[k]
            dot.config(fg=col)
            val.config(text=txt)
        try:
            g = self.sel()
            run_here = a.ets2_page.running() if g == "ets2" else (run and r.game == a.selected)
            self.b_ov.config(text=tr("Остановить оверлей") if run_here else tr("Только оверлей"))
        except tk.TclError:
            pass

    def fill_session(self):
        body = self.c_sess
        for w in body.winfo_children():
            w.destroy()
        g = self.app.selected
        last = next(((path, d) for path, d in load_sessions() if d.get("game") == g), None)
        if last is None:
            self.set_card(0, "Последняя сессия", "Вся статистика", self.app.show_stats)
            tk.Label(body, text=tr("Пока нет записанных сессий для этой игры. Статистика пишется сама, пока идёт оверлей."),
                     bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), justify="left", anchor="w", wraplength=320).pack(fill="x")
            return
        path, sess = last
        self.set_card(0, "Последняя сессия", "Открыть сессию", lambda: self.app.show_stats(session_path=path))
        sm = summarize(sess)
        tk.Label(body, text=f"{sess.get('track') or '?'} · {sess.get('label') or sess.get('kind', '')}", bg=UI_PANEL, fg=UI_DIM,
                 font=("Segoe UI", 10), anchor="w").pack(fill="x")
        nums = tk.Frame(body, bg=UI_PANEL)
        nums.pack(fill="x", pady=(10, 6))
        for i, (cap, val, acc) in enumerate((("Лучший круг", fmt_time(sm["best"]), True), ("Кругов", str(sm["laps"]), False),
                                             ("Топливо/круг", fmt_num(sm["fuel"], 2) if sm["fuel"] else "—", False))):
            nums.columnconfigure(i, weight=1, uniform="n")
            c = tk.Frame(nums, bg=UI_PANEL)
            c.grid(row=0, column=i, sticky="w")
            tk.Label(c, text=tr(cap), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9)).pack(anchor="w")
            tk.Label(c, text=val, bg=UI_PANEL, fg=UI_ACCENT if acc else UI_FG, font=("Consolas", 15, "bold")).pack(anchor="w")
        times = [x["time"] for x in sess.get("laps", []) if isinstance(x, dict) and x.get("time") and not x.get("pit")][-24:]
        if len(times) >= 2:
            cv = tk.Canvas(body, height=60, bg=UI_PANEL, highlightthickness=0)
            cv.pack(fill="both", expand=True, pady=(6, 0))

            def draw(e=None, cv=cv, times=times):
                try:
                    cv.delete("all")
                    W, CH = cv.winfo_width(), max(40, cv.winfo_height())
                    H = min(CH, 150)                              # столбики не выше 150 px, прижаты к низу карточки
                    lo, hi = min(times), max(times)
                    hi = min(hi, lo * 1.06)
                    n, gap = len(times), 4
                    bw = max(3.0, (W - gap * (n - 1)) / n)
                    for i, t in enumerate(times):
                        k = (min(t, hi) - lo) / ((hi - lo) or 1)
                        hh = H * 0.25 + (H * 0.72) * k
                        x0 = i * (bw + gap)
                        col = UI_ACCENT if t == lo else UI_OFF
                        r = min(4, bw / 2)
                        top = CH - hh
                        cv.create_rectangle(x0, top + r, x0 + bw, CH, fill=col, outline="")
                        cv.create_oval(x0, top, x0 + bw, top + 2 * r, fill=col, outline="")
                except tk.TclError:
                    pass
            cv.bind("<Configure>", draw)

    def fill_setups(self):
        body, badge = self.c_set, self.c_set_badge
        for w in body.winfo_children():
            w.destroy()
        badge.pack_forget()
        if self.app.selected == "rf2" and RF2CARS is not None:
            self.fill_aos(body)
            return
        if self.app.selected in ("rf2", "iracing"):
            self.fill_records(body, self.app.selected)
            return
        if self.app.selected != "lmu" or setups is None:
            tk.Label(body, text=tr("Сетапы пока есть только для Le Mans Ultimate."), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10),
                     justify="left", anchor="w", wraplength=320).pack(fill="x")
            return
        n = len(getattr(setups, "PACK_KNOWN", []))
        if n:
            badge.config(text=f"{n} {tr('в наборе')}")
            badge.pack(side="right")
        sess = setups.read_session(LOGS) or {}
        fresh = sess.get("game") in (None, "lmu") and sess.get("track") and time.time() - float(sess.get("t", 0) or 0) < 6 * 3600
        rows = [("Трасса", sess.get("track") if fresh else tr("зайдите на трассу с оверлеем")),
                ("Машина", f"{sess.get('model', '')} {sess.get('vehicle', '')}".strip() if fresh else "—")]
        for cap, val in rows:
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x")
            tk.Label(r, text=tr(cap), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10), pady=8).pack(side="left")
            tk.Label(r, text=val or "—", bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 10)).pack(side="right")
            tk.Frame(body, bg=UI_BORDER, height=1).pack(fill="x")
        b = tk.Frame(body, bg=UI_PANEL)
        b.pack(fill="x", pady=(12, 0))
        ttk.Button(b, text="Подобрать сетап в игру", style="Accent.TButton" if fresh else "TButton",
                   command=self.find_setups).pack(side="left")

    AOS_COLS = (("n", "№", 26, "e"), ("team", "Команда", 74, "w"), ("driver", "Пилот", 78, "w"), ("mass", "Масса", 48, "e"),
                ("diffuser", "Диф.", 52, "e"), ("tc", "TC", 24, "center"), ("downforce", "Приж.", 48, "e"),
                ("per_kg", "На кг", 46, "e"), ("wings", "Крылья", 49, "center"))

    def fill_aos(self, body):
        """Таблица сил машин Ace Of Speed 1994: клик по заголовку сортирует; сильнейшие по прижиму на кг — сверху."""
        ntab = len(RF2CARS.TABLES)
        tab = {"i": getattr(self, "_aos_tab", ntab - 1) % ntab}          # по умолчанию — самая свежая таблица
        cars = RF2CARS.cars(tab["i"])
        nav = tk.Frame(body, bg=UI_PANEL)
        nav.pack(side="top", fill="x", pady=(0, 6))
        arrows = []
        for sym, step in (("◀", -1), ("▶", 1)):
            a = tk.Label(nav, text=sym, bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 11), cursor="hand2", padx=8)
            a.bind("<Enter>", lambda e, a=a: a.config(fg=UI_FG))
            a.bind("<Leave>", lambda e, a=a: a.config(fg=UI_DIM))
            arrows.append((a, step))
        arrows[0][0].pack(side="left")
        nav_title = tk.Label(nav, text="", bg=UI_PANEL, fg=UI_FG, font=("Segoe UI Semibold", 10))
        nav_title.pack(side="left", expand=True)
        arrows[1][0].pack(side="right")
        tree = ttk.Treeview(body, columns=[c[0] for c in self.AOS_COLS], show="headings", height=min(len(cars), 17), selectmode="browse")
        sb = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        state = {"key": "per_kg", "rev": True}
        low_first = ("mass", "team", "driver")              # у массы лучше меньшее; текст — по алфавиту
        footer = tk.Label(body, bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9), justify="left", anchor="w", wraplength=440)
        footer.pack(side="bottom", fill="x", pady=(8, 0))

        def flip(step):
            tab["i"] = (tab["i"] + step) % ntab
            self._aos_tab = tab["i"]
            cars[:] = RF2CARS.cars(tab["i"])
            fill()

        def fill():
            title, stage = RF2CARS.TABLES[tab["i"]]
            japan = stage is RF2CARS.JAPAN
            nav_title.config(text=f"{tr(title)}   ·   {tab['i'] + 1}/{ntab}")
            hidden = ("tc", "diffuser") if japan else ("wings",)
            columns = [k for k, *_ in self.AOS_COLS if k not in hidden]
            if japan:
                columns.insert(columns.index("downforce"), columns.pop())
            tree.configure(displaycolumns=columns)
            if state["key"] not in columns:
                state.update(key="per_kg", rev=True)
            footer.config(text=tr(
                "Двигатель и диффузор (−0,63) общие. STD — стандартные крылья, EXTRA — усиленные. Прижим — оценка по файлам мода."
                if japan else "Мод Ace Of Speed 1994, по .hdv: масса, крылья, диффузор. Стрелками сверху — таблицы по этапам. Диф. — диффузор, Приж. — прижим в кгс, «на кг» — на килограмм массы. Зелёные — сильнейшие по аэро. Это прикидка, не время круга."))
            key = state["key"]
            rows = sorted(cars, key=lambda c: (int(c[key]) if key == "n" else (str(c[key]).lower() if key in ("team", "driver") else c[key]), int(c["n"])),
                          reverse=state["rev"])
            tree.delete(*tree.get_children())
            top = max(c["per_kg"] for c in cars)
            low = min(c["per_kg"] for c in cars)
            for c in rows:
                tag = ("top",) if c["per_kg"] >= top - (0.001 if japan else 0.06) else (("low",) if c["per_kg"] <= low + 0.001 else ())
                ratio = f"{c['per_kg']:.3f}" if japan else f"{c['per_kg']:.2f}"
                tree.insert("", "end", tags=tag, values=(
                    c["n"], c["team"].split("-")[0].split(" ")[0], RF2CARS.short_name(c["driver"]), c["mass"],
                    f"−{c['diffuser']:.2f}", "✓" if c["tc"] else "", c["downforce"], ratio, c["wings"]))
            for k, name, w, an in self.AOS_COLS:
                mark = (" ▼" if state["rev"] else " ▲") if k == state["key"] else ""
                tree.heading(k, text=tr(name) + mark, command=lambda k=k: sort(k))

        def sort(k):
            if state["key"] == k:
                state["rev"] = not state["rev"]
            else:
                state["key"], state["rev"] = k, k not in low_first and k != "n"
            fill()
        for k, name, w, an in self.AOS_COLS:
            tree.column(k, width=w, minwidth=w, anchor=an, stretch=(k == "driver"))
        tree.tag_configure("top", foreground="#3ecf8e")
        tree.tag_configure("low", foreground=UI_DIM)
        for a, step in arrows:
            a.bind("<Button-1>", lambda e, st=step: flip(st))
        fill()
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def fill_records(self, body, g):
        """«Личные рекорды»: лучший круг по каждой трассе из записанных сессий этой игры (последние по времени — сверху)."""
        best = {}                                           # трасса -> (время, машина); порядок — от свежих трасс к старым
        for _, d in load_sessions():
            if d.get("game") != g or not d.get("track"):
                continue
            times = [x["time"] for x in d.get("laps", []) if isinstance(x, dict) and isinstance(x.get("time"), (int, float)) and x["time"] > 20]
            cur = best.get(d["track"])
            if times and (cur is None or min(times) < cur[0]):
                best[d["track"]] = (min(times), str(d.get("car") or d.get("cls") or ""))
            elif d["track"] not in best:
                best[d["track"]] = (None, "")
        rows = [(t, v) for t, v in best.items() if v[0]][:4]
        if not rows:
            tk.Label(body, text=tr("Пока нет записанных кругов. Рекорды появятся после первой сессии с оверлеем."), bg=UI_PANEL, fg=UI_DIM,
                     font=("Segoe UI", 10), justify="left", anchor="w", wraplength=320).pack(fill="x")
            return
        top = min(v[0] for _, v in rows)
        for track, (t, car) in rows:
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x")
            tk.Label(r, text=track, bg=UI_PANEL, fg=UI_FG, font=("Segoe UI", 10), pady=8, anchor="w").pack(side="left")
            tk.Label(r, text=fmt_time(t), bg=UI_PANEL, fg=UI_ACCENT if t == top and len(rows) > 1 else UI_FG,
                     font=("Consolas", 11, "bold")).pack(side="right")
            tk.Frame(body, bg=UI_BORDER, height=1).pack(fill="x")

    def find_setups(self):
        self.app.show_setups()
        try:
            self.app.panels["lmu"].download_setups()
        except Exception as e:                           # noqa: BLE001
            log_error(f"Главная: сетапы: {e}")

    def app_names(self):
        g = self.app.selected
        p = self.app.panels.get(g)
        out = []
        for k, name in companions_for(g):
            try:
                if companion_runs(k, g) and p is not None and p.v["app_" + k].get():
                    out.append(name)
            except (KeyError, tk.TclError):
                pass
        return out + [c["name"] for c in self.app.cfg.get("custom_apps", []) if g in c.get("games", [])]

    def fill_apps(self):
        body = self.c_apps
        for w in body.winfo_children():
            w.destroy()
        g = self.app.selected
        p = self.panel()
        items = []
        for k, name in companions_for(g):
            if companion_runs(k, g) and ("app_" + k) in p.v:
                items.append((name, p.v["app_" + k]))
        if not items:
            tk.Label(body, text=tr("Для этой игры нет программ-спутников."), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 10),
                     anchor="w").pack(fill="x")
        for name, var in items:
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x")
            caps = [ch for ch in name if ch.isupper()]
            tk.Label(r, text=("".join(caps[:2]) if len(caps) >= 2 else name[:2].upper()), bg=UI_FIELD,
                     fg=UI_DIM, font=("Segoe UI Semibold", 9), width=3, pady=4).pack(side="left", pady=7)
            tk.Label(r, text=name, bg=UI_PANEL, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left", padx=(12, 0))
            Toggle(r, "", var, bg=UI_PANEL, command=lambda: self.panel().save(quiet=True)).pack(side="right")
            tk.Frame(body, bg=UI_BORDER, height=1).pack(fill="x")
        for c in [c for c in self.app.cfg.get("custom_apps", []) if g in c.get("games", [])]:
            r = tk.Frame(body, bg=UI_PANEL)
            r.pack(fill="x")
            tk.Label(r, text=c["name"][:2].upper(), bg=UI_FIELD, fg=UI_DIM, font=("Segoe UI Semibold", 9), width=3, pady=4).pack(side="left", pady=7)
            tk.Label(r, text=c["name"], bg=UI_PANEL, fg=UI_FG, font=("Segoe UI", 10)).pack(side="left", padx=(12, 0))
            tk.Label(r, text=tr("своя"), bg=UI_PANEL, fg=UI_DIM, font=("Segoe UI", 9)).pack(side="right")
            tk.Frame(body, bg=UI_BORDER, height=1).pack(fill="x")


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Yassno Overlay — лаунчер")
        sh = self.root.winfo_screenheight()
        sw = self.root.winfo_screenwidth()
        ww, wh = min(1580, max(1240, sw - 40)), min(1040, max(640, sh - 100))
        self.root.geometry(f"{ww}x{wh}+{max(0, (sw - ww) // 2)}+{max(0, (sh - wh - 40) // 2)}")
        self.root.minsize(1240, 640)
        self.win_h = wh
        self.cfg = load_launcher()
        self._want_intro = bool(self.cfg.get("intro_anim", True) and "--minimized" not in sys.argv and not self.cfg.get("start_min_now"))
        if self._want_intro:                                # пока собирается интерфейс, окно прозрачное: заставка уже готова поверх, пустого лаунчера не видно
            try:
                self.root.attributes("-alpha", 0.0)
            except tk.TclError:
                pass
        self.runner = Runner()
        self.detected, self.found_proc = None, ""
        self._auto_stopped_game = None
        self._auto_retry_at = 0.0
        self._busy = False
        self.selected = self.cfg.get("last_game") if self.cfg.get("last_game") in GAMES else next(iter(GAMES))
        self.view = self.selected                          # игра или "settings"
        self.view = "home"                                 # лаунчер всегда открывается на «Главной»; выбранная игра — последняя
        self.home_sub = None                               # "ac" / "ets2": что показано на «Главной» вместо игры с оверлеем
        self.panels, self.tray = {}, None
        self.tray_q = queue.Queue()
        self.auto_var = tk.BooleanVar(value=self.cfg["autostart"])
        self.close_var = tk.BooleanVar(value=self.cfg["close_with_game"])
        self.apps_close_var = tk.BooleanVar(value=self.cfg["apps_close"])
        self.launch_var = tk.BooleanVar(value=self.cfg["launch_with_game"])
        self.app_vars = {k: tk.StringVar(value=self.cfg["app_paths"][k]) for k, _ in COMPANIONS}
        self.game_vars = {g: tk.StringVar(value=self.cfg["game_paths"][g]) for g in GAMES}
        for var in list(self.app_vars.values()) + list(self.game_vars.values()) + [self.apps_close_var, self.launch_var]:
            var.trace_add("write", lambda *a: self.on_paths_changed())
        self.companions = Companions()
        self.runner.on_start = self.after_start
        self.runner.on_stop = self.after_stop
        self.build()
        self.intro = None
        if self.cfg.get("intro_anim", True) and "--minimized" not in sys.argv and not self.cfg.get("start_min_now"):
            try:
                self.intro = Intro(self.root, ww, wh)
            except Exception as e:                       # noqa: BLE001
                log_error("intro: " + repr(e))
        if self._want_intro and self.intro is None:
            try:
                self.root.attributes("-alpha", 1.0)
            except tk.TclError:
                pass
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Unmap>", self.on_unmap)
        self.root.after(500, self.poll)
        self.root.after(1000, self.watch)
        self.root.after(300, self.pump)
        self.stats_plugin = None                          # (статус, текст) последней установки dll статистики
        self.root.after(2500, self.install_stats_plugin)
        if "--minimized" in sys.argv or self.cfg.get("start_min_now"):
            self.root.after(400, self.start_hidden)
        if self.cfg.get("auto_update", True):
            self.root.after(4000, self.auto_check)
        threading.Thread(target=prune_backups, daemon=True).start()     # разовая уборка накопившихся копий
        if os.name == "nt" and "--minimized" not in sys.argv and not self.cfg.get("shortcut_asked"):
            self.root.after(2500, self.offer_shortcut)

    def preview_intro(self):
        if self.intro is None or self.intro.done:
            self.intro = Intro(self.root, self.root.winfo_width(), self.root.winfo_height())

    def offer_shortcut(self):
        """При первом запуске предлагаем ярлык на рабочем столе; ответ запоминаем, больше не спрашиваем."""
        if self.cfg.get("shortcut_asked"):
            return
        self.cfg["shortcut_asked"] = True
        try:
            write_json(LAUNCHER_CFG, self.cfg)
        except Exception:
            pass
        if shortcut_exists():
            return
        if mb_yesno("Ярлык на рабочем столе", "Создать ярлык лаунчера на рабочем столе?\n\nБольше этот вопрос показываться не будет. "
                    "Ярлык можно создать позже: «Настройки лаунчера» → «Ярлык на рабочем столе»."):
            self.make_shortcut()

    def make_shortcut(self):
        if shortcut_exists():
            mb_info("Ярлык на рабочем столе", "Ярлык уже есть на рабочем столе.")
            return
        ok, msg = create_desktop_shortcut()
        (mb_info if ok else mb_error)("Ярлык на рабочем столе", msg)

    # ---------- построение интерфейса ----------
    def toggle_pv_bg(self):
        """Фон предпросмотра «ночь / день» — общий для всех игр."""
        self.cfg["pv_bg"] = "dark" if self.cfg.get("pv_bg", "dark") == "light" else "light"
        self.save_cfg()
        for p in list(self.panels.values()) + [getattr(self, "ets2_page", None)]:
            if p is not None:
                p.on_pv_bg()

    def accent_key(self):
        """Чей акцент показывать: открытая плитка, а на «Статистике» и «Настройках» — выбранная игра."""
        if self.view in ("ac", "ets2"):
            return self.view
        if self.view in ("home", "setups", "apps") and self.home_sub:
            return self.home_sub                          # на «Главной» выбрана Assetto Corsa или ETS 2
        return self.selected

    def apply_accent(self, instant=False):
        """Плавно перекрашивает интерфейс в цвет открытой игры."""
        tgt = accent_for(self.accent_key(), ACCENT_BY_GAME)
        if tgt == getattr(self, "_accent_target", None):
            return
        self._accent_target = tgt
        a0, h0, f0 = UI_ACCENT, UI_ACCENT_HI, UI_ACCENT_FG
        a1, h1, f1 = tgt

        def step(p):
            set_accent(self.root, mix(a0, a1, p), mix(h0, h1, p), f1 if p >= 0.5 else f0, final=p >= 1.0)
        animate(self.root, "accent", 0 if instant else 260, step, done=self.after_accent)

    def after_accent(self):
        self._status_key = None                            # чипы статуса рисуются акцентом — обновить
        try:
            self.refresh_status()
        except Exception:                                # noqa: BLE001
            pass

    def build(self):
        global UI_ANIM, ACCENT_BY_GAME, UI_ACCENT, UI_ACCENT_HI, UI_ACCENT_FG
        global SHADOWS
        accent_job = getattr(self.root, "_anims", {}).pop("accent", None)
        if accent_job is not None:
            self.root.after_cancel(accent_job)
        set_ui_theme(self.cfg["theme"])
        UI_ANIM, ACCENT_BY_GAME = bool(self.cfg.get("ui_anim", True)), bool(self.cfg.get("accent_by_game", True))
        SHADOWS = bool(self.cfg.get("shadows", True))
        self.root.after(0, lambda: style_titlebar(self.root))
        self._accent_target = accent_for(self.accent_key(), ACCENT_BY_GAME)     # интерфейс сразу строится в цвете игры
        UI_ACCENT, UI_ACCENT_HI, UI_ACCENT_FG = self._accent_target
        _ACCENT_HIST.clear()
        set_lang(self.cfg["lang"])
        for g, p in self.panels.items():                   # не теряем несохранённые правки при пересборке
            try:
                p.save(quiet=True)
            except Exception:
                pass
        children = self.root.winfo_children()
        if children:
            # Tk keeps pending after scripts when their owning widgets are destroyed.
            # Cancel only callbacks owned by the outgoing widget tree.
            owners = {}
            pending = list(children)
            while pending:
                widget = pending.pop()
                owners.update((command, widget) for command in (widget._tclCommands or ()))
                pending.extend(widget.winfo_children())
            for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
                script, _ = self.root.tk.splitlist(self.root.tk.call("after", "info", timer))
                if script in owners:
                    owners[script].after_cancel(timer)
        for w in children:
            w.destroy()
        setup_style(self.root)
        self.panels = {}
        self.topbar = Sidebar(self.root, self)
        self.topbar.pack(side="left", fill="y")
        self.set_version_chip()
        content = ttk.Frame(self.root)
        content.pack(side="left", fill="both", expand=True)
        tiles = ttk.Frame(content, padding=(16, 12, 16, 0))
        tiles.pack(fill="x")
        self.tiles = {}
        seg = RoundBox(tiles, radius=12, fill=UI_PANEL, border=UI_BORDER, outer=UI_BG, m=0)
        seg.pack(side="left")
        segi = seg.inner
        for game, name in GAMES.items():
            t = GameTile(segi, name, lambda g=game: self.pick_game(g), game=game)
            t.pack(side="left", padx=(0, 2))
            self.tiles[game] = t
        t = GameTile(segi, "Assetto Corsa", self.show_ac, game="ac")
        t.pack(side="left", padx=(0, 2))
        self.tiles["ac"] = t
        if ETS2 is not None:
            t = GameTile(segi, "ETS 2", self.show_ets2, game="ets2")
            t.pack(side="left")
            self.tiles["ets2"] = t
        ttk.Button(tiles, text="▶  Запустить игру", style="Launch.TButton", command=lambda: self.launch_game()).pack(side="right")

        head = ttk.Frame(content, padding=(14, 8, 14, 2))
        head.pack(fill="x")
        chips = tk.Frame(head, bg=UI_BG)                    # живой статус: игра, оверлей, телеметрия
        chips.pack(side="left")
        self.chip_game, self.chip_ov, self.chip_tel = StatusChip(chips), StatusChip(chips), StatusChip(chips)
        self.chip_game.pack(side="left", padx=(0, 8))
        self.chip_ov.pack(side="left", padx=(0, 8))
        self._status_key = None
        if not getattr(self, "_pulse_on", False):
            self._pulse_on = True
            self.root.after(400, self.pulse_tick)

        ttk.Button(head, text="Процессы игр…", command=self.edit_procs).pack(side="right")
        Toggle(head, "Закрывать оверлей вместе с игрой", self.close_var, command=self.save_cfg).pack(side="right", padx=(0, 22))
        Toggle(head, "Сам определять игру и запускать оверлей с её профилем", self.auto_var, command=self.save_cfg).pack(side="right", padx=(0, 22))

        body = ttk.Frame(content)
        body.pack(fill="both", expand=True, padx=14, pady=(2, 10))
        self._chrome = (tiles, head, body)                 # шапка и тело: на «Главной» шапку и левое меню прячем
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.navhost = tk.Frame(body, bg=UI_BG, width=205)
        self.navhost.grid(row=0, column=0, sticky="ns", padx=(0, 14), pady=(12, 12))
        self.navhost.pack_propagate(False)
        self.holder = ttk.Frame(body)
        self.holder.grid(row=0, column=1, sticky="nsew")
        self.holder_gen = getattr(self, "holder_gen", 0) + 1
        self.make_panel(self.selected)                     # остальные игры достраиваем уже после показа окна
        self.settings_page = SettingsPage(self.holder, self)
        self.stats_page = StatsPage(self.holder, self)
        self.ets2_stats_page = Ets2StatsPage(self.holder, self) if ETS2STATS else self.stats_page
        self.ac_page = AcSoonPage(self.holder, self)
        self.ets2_page = Ets2Page(self.holder, self)
        self.home_page = HomePage(self.holder, self)
        self.setups_page = SetupsPage(self.holder, self)
        self.apps_page = AppsPage(self.holder, self)
        if self.view == "home":
            self.show_home()
        elif self.view == "ets2":
            self.show_ets2()
        elif self.view == "ac":
            self.show_ac()
        elif self.view == "settings":
            self.show_settings()
        elif self.view == "stats":
            self.show_stats()
        elif self.view == "setups":
            self.show_setups()
        elif self.view == "apps":
            self.show_apps()
        else:
            self.select_game(self.selected)
        translate_tree(self.root)
        self.refresh_status()
        rest = [g for g in GAMES if g not in self.panels]
        gen = self.holder_gen
        for i, g in enumerate(rest):
            self.root.after(250 + 120 * i, lambda g=g, gen=gen: self.late_panel(g, gen))

    def make_panel(self, game):
        p = ProfilePanel(self.holder, self, game)
        p.configure(padding=12)
        self.panels[game] = p
        return p

    def late_panel(self, game, gen):
        if gen != self.holder_gen or game in self.panels:
            return
        try:
            p = self.make_panel(game)
            translate_tree(p)
            self.refresh_status()
        except Exception:
            pass

    def rebuild(self):
        self.build()

    def remember_view(self, view=""):
        """Запоминаем последнюю открытую плитку (для AC и ETS2, которых нет в GAMES)."""
        if self.cfg.get("last_view", "") != view:
            self.cfg["last_view"] = view
            try:
                write_json(LAUNCHER_CFG, self.cfg)
            except Exception:
                pass

    def home_pick(self, game):
        """Assetto Corsa и ETS 2 на «Главной»: остаёмся на ней, меняются только карточки."""
        self.home_sub = game
        if self.view != "home":
            self.show_home()
        self._tiles_key = None
        self.update_tiles()
        self.home_page.refresh()

    def open_overlay(self):
        """Вкладка «Оверлей»: страницы того, что выбрано на «Главной»."""
        if self.home_sub == "ets2":
            self.show_ets2()
        elif self.home_sub == "ac":
            self.show_ac()
        else:
            self.select_game(self.selected)

    def pick_game(self, game):
        """Клик по игре в шапке: на «Главной» остаёмся на ней, иначе открываем страницы игры."""
        if self.view in ("home", "setups", "apps"):
            self.selected = game
            self.home_sub = None
            if self.cfg.get("last_game") != game:
                self.cfg["last_game"] = game
                try:
                    write_json(LAUNCHER_CFG, self.cfg)
                except Exception:
                    pass
            if game not in self.panels:
                self.make_panel(game)
                translate_tree(self.panels[game])
                self.panels[game].pack_forget()
            self._tiles_key = None
            self.update_tiles()
            if self.view == "home":
                self.home_page.refresh()
            elif self.view == "setups":
                self.setups_page.rebuild()
            else:
                self.apps_page.rebuild()
            return
        self.select_game(game)

    def select_game(self, game):
        self.selected, self.view = game, game
        self.home_sub = None
        self.remember_view("")
        if self.cfg.get("last_game") != game:
            self.cfg["last_game"] = game
            try:
                write_json(LAUNCHER_CFG, self.cfg)
            except Exception:
                pass
        self.settings_page.pack_forget()
        self.hide_stats()
        self.ac_page.pack_forget()
        self.ets2_page.pack_forget()
        self.home_page.pack_forget()
        self.setups_page.pack_forget()
        self.apps_page.pack_forget()
        if game not in self.panels:
            self.make_panel(game)
            translate_tree(self.panels[game])
        for g, p in self.panels.items():
            if g == game:
                fresh = not p.winfo_ismapped()
                p.pack(fill="both", expand=True)
                if fresh:
                    p.update_idletasks()
                    slide_in(p.scroll, p._swin, p.title, still=p.page == "general")
            else:
                p.pack_forget()
        self.update_tiles()

    def show_ac(self):
        self.view = "ac"
        self.home_sub = "ac"
        self.remember_view("ac")
        for p in self.panels.values():
            p.pack_forget()
        self.settings_page.pack_forget()
        self.hide_stats()
        self.ets2_page.pack_forget()
        self.home_page.pack_forget()
        self.setups_page.pack_forget()
        self.apps_page.pack_forget()
        self.ac_page.pack(fill="both", expand=True)
        self.update_tiles()

    def show_ets2(self):
        self.home_sub = "ets2"
        self.view = "ets2"
        self.remember_view("ets2")
        self.home_page.pack_forget()
        self.setups_page.pack_forget()
        self.apps_page.pack_forget()
        for p in self.panels.values():
            p.pack_forget()
        self.settings_page.pack_forget()
        self.hide_stats()
        self.ac_page.pack_forget()
        fresh = not self.ets2_page.winfo_ismapped()
        self.ets2_page.pack(fill="both", expand=True)
        self.ets2_page.refresh_plugin()
        if fresh:
            self.ets2_page.update_idletasks()
            slide_in(self.ets2_page.scroll, self.ets2_page._swin, self.ets2_page.title)
        self.update_tiles()

    def show_home(self):
        """2.15: экран «Главная» для выбранной игры."""
        self.view = "home"
        self.remember_view("home")
        for p in self.panels.values():
            p.pack_forget()
        self.settings_page.pack_forget()
        self.hide_stats()
        self.ac_page.pack_forget()
        self.ets2_page.pack_forget()
        self.setups_page.pack_forget()
        self.apps_page.pack_forget()
        self.home_page.pack(fill="both", expand=True)
        self.home_page.refresh()
        self.update_tiles()

    def _show_only(self, page, view):
        self.view = view
        self.remember_view("")
        for p in self.panels.values():
            p.pack_forget()
        for pg in (self.settings_page, self.stats_page, self.ets2_stats_page, self.ac_page, self.ets2_page, self.home_page, self.setups_page, self.apps_page):
            pg.pack_forget()
        if self.selected not in self.panels:
            self.make_panel(self.selected)
            translate_tree(self.panels[self.selected])
            self.panels[self.selected].pack_forget()
        self._tiles_key = None
        self.update_tiles()
        page.pack(fill="both", expand=True)
        page.rebuild()

    def show_setups(self):
        """Отдельный экран «Сетапы»."""
        self._show_only(self.setups_page, "setups")

    def show_apps(self):
        """Отдельный экран «Программы»."""
        self._show_only(self.apps_page, "apps")

    def show_settings(self):
        self.view = "settings"
        for p in self.panels.values():
            p.pack_forget()
        self.hide_stats()
        self.ac_page.pack_forget()
        self.ets2_page.pack_forget()
        self.home_page.pack_forget()
        self.setups_page.pack_forget()
        self.apps_page.pack_forget()
        self.settings_page.pack(fill="both", expand=True)
        self.update_tiles()

    def install_stats_plugin(self, force=False):
        """При запуске лаунчера ставит/обновляет yassno_ets2_stats.dll в plugins игры (в фоне). Дальше плагин пишет статистику сам."""
        if not ETS2STATS or not ETS2 or ETS2_TEST_BUILD:
            return

        def work():
            try:
                d = (ETS2.load_cfg() or {}).get("game_dir") or ETS2.find_game_dir(steam_libraries())
                if not d:
                    self.stats_plugin = ("error", "Папка ETS 2 не найдена")
                else:
                    self.stats_plugin = ETS2STATS.install_plugin(d, HERE)
            except Exception as e:                       # noqa: BLE001
                self.stats_plugin = ("error", str(e))
        threading.Thread(target=work, daemon=True).start()

    def hide_stats(self):
        self.stats_page.pack_forget()
        self.ets2_stats_page.pack_forget()

    def stats_current(self):
        return self.ets2_stats_page if (self.home_sub == "ets2" and ETS2STATS) else self.stats_page

    def show_stats(self, session_path=None):
        self.view = "stats"
        for p in self.panels.values():
            p.pack_forget()
        self.settings_page.pack_forget()
        self.ac_page.pack_forget()
        self.ets2_page.pack_forget()
        self.home_page.pack_forget()
        self.setups_page.pack_forget()
        self.apps_page.pack_forget()
        pg = self.stats_page if session_path is not None else self.stats_current()
        pg.pack(fill="both", expand=True)
        if session_path is None:
            pg.reload()
        else:
            pg.reload(session_path=session_path)
        self.update_tiles()

    def open_panel_page(self, page, card=None):
        """Вкладки «Сетапы» и «Программы» — отдельные экраны; остальное — страница панели выбранной игры."""
        if page == "apps":
            self.show_apps()
        elif card == "Сетапы":
            self.show_setups()
        else:
            self.select_game(self.selected)
            try:
                self.panels[self.selected].show_page(page)
            except Exception:                                # noqa: BLE001
                pass
        self.mark_tabs()

    def mark_tabs(self):
        """Подсвечивает вкладку верхней панели по текущей странице."""
        tb = getattr(self, "topbar", None)
        if tb is None:
            return
        tb.relabel("setups", "Повторы" if self.selected == "rf2" and VCR is not None else "Сетапы")
        v = self.view
        if v == "home":
            name = "home"
        elif v == "stats":
            name = "stats"
        elif v == "setups":
            name = "setups"
        elif v == "apps":
            name = "apps"
        elif v == "settings":
            name = "settings"
        elif v in ("ac", "ets2"):
            name = "overlay"
        else:
            name = "overlay"
        tb.mark(name)

    def update_tiles(self):
        key = (self.view, self.home_sub, self.detected, self.selected, tuple(self.panels), id(self.tiles), tuple(id(p) for p in self.panels.values()))
        if getattr(self, "_tiles_key", None) == key:
            return
        self._tiles_key = key
        for g, t in self.tiles.items():
            t.set_state(g == self.view or (self.view in ("home", "setups", "apps") and g == (self.home_sub or self.selected)), g == self.detected)
        for g, p in self.panels.items():                    # левый список — от выбранной игры, подсветка — по текущей странице
            if g == self.selected and self.view not in ("ac", "ets2"):
                p.nav.pack(fill="both", expand=True)
                p.mark_view(self.view)
            else:
                p.nav.pack_forget()
        en = getattr(getattr(self, "ets2_page", None), "nav", None)      # левый список ETS2 показываем только на его странице
        if en is not None:
            if self.view == "ets2":
                en.pack(fill="both", expand=True)
            else:
                en.pack_forget()
        self.chrome_for_view()
        self.mark_tabs()
        self.apply_accent()

    def chrome_for_view(self):
        """Верхняя панель вкладок остаётся всегда. Главная, Статистика и Настройки — экраны на всю ширину (без игр сверху и без
        левого меню); Сетапы и Программы — без левого меню, но с выбором игры; страницы оверлея — с шапкой и меню."""
        ch = getattr(self, "_chrome", None)
        if not ch:
            return
        tiles, head, body = ch
        v = self.view
        full = v in ("home", "stats", "settings")
        slim = v in ("setups", "apps")
        try:
            if full and tiles.winfo_manager():
                tiles.pack_forget()
            elif not full and not tiles.winfo_manager():
                tiles.pack(fill="x", before=body)
            if (full or slim) and head.winfo_manager():
                head.pack_forget()
            elif not (full or slim) and not head.winfo_manager():
                head.pack(fill="x", before=body)
            if (full or slim) and self.navhost.winfo_manager():
                self.navhost.grid_remove()
            elif not (full or slim) and not self.navhost.winfo_manager():
                self.navhost.grid()
            if v == "home":
                body.pack_configure(padx=0, pady=0)
            elif full or slim:
                body.pack_configure(padx=22, pady=(14, 12))
            else:
                body.pack_configure(padx=14, pady=(2, 10))
        except tk.TclError:
            pass

    # ---------- настройки лаунчера ----------
    def on_paths_changed(self):
        self.save_cfg()
        for p in self.panels.values():
            try:
                p.update_app_status()
                p.changed()
            except tk.TclError:
                pass

    def browse_app(self, key):
        path = filedialog.askopenfilename(parent=self.root, title=tr("Выберите программу"),
                                          filetypes=[(tr("Программы и ярлыки"), "*.exe *.lnk *.bat *.cmd"), (tr("Все файлы"), "*.*")])
        if path:
            self.app_vars[key].set(os.path.normpath(path))

    def add_custom(self):
        path = filedialog.askopenfilename(parent=self.root, title=tr("Выберите программу"),
                                          filetypes=[(tr("Программы и ярлыки"), "*.exe *.lnk *.bat *.cmd"), (tr("Все файлы"), "*.*")])
        if not path:
            return
        game = self.selected if self.selected in GAMES else next(iter(GAMES))
        self.cfg["custom_apps"].append({"id": "c_" + uuid.uuid4().hex[:8], "name": os.path.splitext(os.path.basename(path))[0],
                                        "path": os.path.normpath(path), "games": [game]})
        self.save_cfg()
        self.reload_apps_pages()

    def remove_custom(self, cid):
        self.cfg["custom_apps"] = [c for c in self.cfg["custom_apps"] if c["id"] != cid]
        self.save_cfg()
        self.reload_apps_pages()

    def reload_apps_pages(self):
        if self.view == "apps":
            self.apps_page.rebuild()
        for p in self.panels.values():
            try:
                if p.page == "apps":
                    p.show_page("apps")
                else:
                    p.changed()
            except tk.TclError:
                pass

    def browse_game(self, game):
        path = filedialog.askopenfilename(parent=self.root, title=tr("Выберите файл игры"),
                                          filetypes=[(tr("Программы и ярлыки"), "*.exe *.lnk *.bat *.cmd *.url"), (tr("Все файлы"), "*.*")])
        if path:
            self.game_vars[game].set(os.path.normpath(path))

    def say(self, text):
        p = self.panels.get(self.selected)
        if p is not None:
            p.say(text)

    def launch_game(self, game=None):
        sub = self.home_sub if self.view == "home" else self.view
        if game is None and sub == "ac":
            mb_info("Assetto Corsa", "Поддержка Assetto Corsa пока в разработке — запускать оверлей рано.")
            return
        if game is None and sub == "ets2":
            try:
                os.startfile("steam://rungameid/227300")
                self.say("Запускаю Euro Truck Simulator 2…")
            except Exception as e:
                mb_error("Не удалось запустить игру", str(e))
            return
        game = game or self.selected
        if self.detected == game:
            self.say("Игра уже запущена.")
            return
        err = start_game_cmd(game, self.cfg)
        if err:
            mb_error("Не удалось запустить игру", err)
        else:
            r = self.runner
            if self.cfg.get("launch_with_game", True) and not (r.running() and r.game == game):
                if os.path.isfile(OVERLAY):
                    r.start(game, "", auto=True)
                self.say(f"Запускаю {GAMES[game]} и оверлей…")
            else:
                self.say(f"Запускаю {GAMES[game]}…")
            self.refresh_status()

    def after_start(self, game, mode, auto):
        """Оверлей запущен: поднимаем программы, отмеченные для этой игры (в фоне, чтобы окно не зависало)."""
        keys = [k for k, _ in companions_for(game) if companion_runs(k, game) and load_settings(game).get("app_" + k)]
        keys += [c["id"] for c in self.cfg.get("custom_apps", []) if game in c["games"]]
        if not keys:
            return
        cfg = dict(self.cfg)

        def work():
            problems = self.companions.start(keys, cfg)
            if problems:
                try:
                    self.root.after(0, lambda: self.say(" | ".join(problems)))
                except (RuntimeError, tk.TclError):
                    pass
        threading.Thread(target=work, daemon=True).start()

    def after_stop(self):
        if self.cfg.get("apps_close", True):
            self.companions.stop()

    def save_cfg(self):
        self.cfg["autostart"] = bool(self.auto_var.get())
        self.cfg["close_with_game"] = bool(self.close_var.get())
        self.cfg["apps_close"] = bool(self.apps_close_var.get())
        self.cfg["launch_with_game"] = bool(self.launch_var.get())
        self.cfg["app_paths"] = {k: v.get().strip() for k, v in self.app_vars.items()}
        self.cfg["game_paths"] = {g: v.get().strip() for g, v in self.game_vars.items()}
        try:
            write_json(LAUNCHER_CFG, self.cfg)
        except OSError:
            pass

    def edit_procs(self):
        win = tk.Toplevel(self.root)
        win.title(tr("Имена процессов игр"))
        win.configure(bg=UI_BG)
        win.transient(self.root)
        ttk.Label(win, text="Имена .exe через запятую — по ним лаунчер понимает, какая игра запущена.", style="Dim.TLabel").grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 6))
        vars_ = {}
        for i, (g, n) in enumerate(GAMES.items()):
            ttk.Label(win, text=n).grid(row=i + 1, column=0, sticky="w", padx=12, pady=4)
            vars_[g] = tk.StringVar(value=self.cfg["procs"][g])
            ttk.Entry(win, textvariable=vars_[g], width=42).grid(row=i + 1, column=1, padx=12, pady=4)
        found = ttk.Label(win, text="Ищу похожие процессы…", style="Dim.TLabel", wraplength=460, justify="left")
        found.grid(row=4, column=0, columnspan=2, sticky="w", padx=12, pady=(8, 0))

        def fill():
            names = similar_processes()
            try:
                found.config(text=tr("Сейчас запущено похожее: ") + (", ".join(names) if names else tr("ничего не найдено (запустите игру и откройте окно заново)")))
            except tk.TclError:
                pass
        threading.Thread(target=fill, daemon=True).start()

        def ok():
            for g in GAMES:
                self.cfg["procs"][g] = vars_[g].get().strip() or DEFAULT_PROCS[g]
            self.save_cfg()
            win.destroy()
        ttk.Button(win, text="Сохранить", style="Accent.TButton", command=ok).grid(row=5, column=1, sticky="e", padx=12, pady=12)
        translate_tree(win)

    # ---------- определение игры ----------
    def poll(self):
        if not self._busy:
            self._busy = True
            procs = dict(self.cfg["procs"])

            def work():
                try:
                    found = detect_game(procs)
                except (OSError, subprocess.SubprocessError):
                    found = None
                try:
                    if found is None:
                        self.root.after(0, lambda: setattr(self, "_busy", False))
                    else:
                        self.root.after(0, lambda: self.on_detect(*found))
                except RuntimeError:
                    pass
            threading.Thread(target=work, daemon=True).start()
        base = float(self.cfg.get("poll_sec", 2.5))
        self.root.after(int(max(base, 6.0 if self.detected else base) * 1000), self.poll)      # игра уже идёт — tasklist реже

    def on_detect(self, game, proc=""):
        self._busy = False
        previous = self.detected
        changed = game != previous
        self.detected, self.found_proc = game, proc
        r = self.runner
        if changed:
            self._auto_stopped_game = None
            self._auto_retry_at = 0.0
        elif game and r.game == game and r.exited_normally():
            self._auto_stopped_game = game
        if self.auto_var.get():
            if game and game != self._auto_stopped_game:
                running = r.running()
                needs_start = not running or (r.auto and r.game != game) or (changed and r.mode == "demo")
                now = time.monotonic()
                if needs_start and now >= self._auto_retry_at:
                    self._auto_retry_at = now + 8.0
                    try:
                        r.start(game, "", auto=True)
                    except OSError as e:
                        self.say(f"Не удалось запустить оверлей {GAMES[game]}: {e}")
            elif not game and previous and self.close_var.get() and r.running() and r.auto:
                r.stop()
        if game and changed and self.view not in ("settings", "stats", "ac", "ets2"):
            self.select_game(game)
        self.refresh_status()

    def watch(self):
        self.refresh_status()
        if self.view == "stats":
            try:
                self.stats_current().auto_refresh()
            except tk.TclError:
                pass
        for g, p in self.panels.items():
            try:
                p.set_move_btn(p.move_active())
            except tk.TclError:
                pass
        self.root.after(1500, self.watch)

    def refresh_status(self):
        self.update_tiles()
        for p_ in getattr(self, "panels", {}).values():
            p_.sync_run_btn()
        g = self.detected
        r = self.runner
        run = r.running()
        gtxt = f"{tr('Игра')}: {GAMES[g]}" if g else tr("Игра не запущена")
        if run:
            extra = {"demo": tr(" (демо)"), "unlock": tr(" (режим перемещения)")}.get(r.mode, "")
            otxt = f"{tr('Оверлей: работает для')} {GAMES[r.game]}{extra}"
        else:
            otxt = tr("Оверлей: остановлен")
        # ETS2 живёт отдельным процессом со своим state-файлом
        ep = getattr(self, "ets2_page", None)
        ets = False
        try:
            ets = bool(ep is not None and ep.running())
        except Exception:                                # noqa: BLE001
            ets = False
        ets_demo = ets and getattr(ep, "demo", False)
        tel = "unknown"
        if run:
            tel = "live" if r.mode == "demo" else telemetry_status(r.game)
        elif ets:
            otxt = tr("Оверлей: работает для") + " Euro Truck Simulator 2" + (tr(" (демо)") if ets_demo else "")
            tel = "live" if ets_demo else telemetry_status("ets2")
            if not g and tel == "live" and not ets_demo:
                gtxt = f"{tr('Игра')}: Euro Truck Simulator 2"
        game_on = bool(g) or (ets and not run and tel == "live" and not ets_demo)
        key = (game_on, gtxt, otxt, run or ets, tel, UI_GREEN, UI_OFF, UI_BG)
        if getattr(self, "_status_key", None) == key:          # ничего не изменилось — не перерисовываем (вызывается каждые 1.5 с)
            return
        self._status_key = key
        self.chip_game.set(gtxt, "on" if game_on else "off")
        self.chip_ov.set(otxt, "on" if (run or ets) else "off")
        if (run or ets) and tel != "unknown":
            label = {"live": "Телеметрия идёт", "waiting": "Жду данные игры…", "stale": "Нет свежих данных"}[tel]
            self.chip_tel.set(tr(label), "on" if tel == "live" else "wait")
            if not self.chip_tel.winfo_manager():
                self.chip_tel.pack(side="left")
        elif self.chip_tel.winfo_manager():
            self.chip_tel.pack_forget()

    def pulse_tick(self):
        """Пульс точек в чипах статуса; при свёрнутом окне и выключенных анимациях не тратим время."""
        delay = 80
        try:
            if not UI_ANIM or self.root.state() != "normal":
                delay = 600
                if not UI_ANIM:
                    for ch in (self.chip_game, self.chip_ov, self.chip_tel):
                        ch.itemconfigure("ring", state="hidden")
            else:
                ph = (time.monotonic() % 1.6) / 1.6
                for i, ch in enumerate((self.chip_game, self.chip_ov, self.chip_tel)):
                    ch.pulse((ph + i * 0.18) % 1.0)
        except (tk.TclError, AttributeError):
            pass
        self.root.after(delay, self.pulse_tick)

    def stop_overlay(self):
        self.runner.stop()
        self._auto_stopped_game = self.detected             # ручная остановка действует до выхода из игры
        self.refresh_status()

    # ---------- трей и закрытие ----------
    def hide_to_tray(self):
        if not tray_supported():
            self.root.iconify()
            return False
        self.root.withdraw()
        if self.tray is None:
            try:
                self.tray = make_tray(lambda: self.tray_q.put("show"), lambda: self.tray_q.put("stop"),
                                      lambda: self.tray_q.put("quit"), None)
                self.tray.run_detached()
            except Exception as e:
                self.tray = None
                log_error("tray: " + repr(e))
                self.root.deiconify()
                return False
        return True

    def show_from_tray(self):
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()

    def start_hidden(self):
        if self.cfg.get("min_tray") and tray_supported():
            self.hide_to_tray()
        else:
            self.root.iconify()

    def on_unmap(self, e):
        if e.widget is self.root and self.cfg.get("min_tray") and self.root.state() == "iconic":
            self.root.after_idle(self.hide_to_tray)

    def pump(self):
        try:
            while True:
                cmd = self.tray_q.get_nowait()
                if isinstance(cmd, tuple):                       # результат обновления из фонового потока
                    if cmd[0] == "upd_info":
                        self.on_update_info(*cmd[1:])
                    elif cmd[0] == "upd_prog":
                        self.on_upd_progress(*cmd[1:])
                    elif cmd[0] == "upd_done":
                        self.after_update(*cmd[1:])
                    elif cmd[0] == "ets2_msg":
                        self.ets2_page.on_msg(cmd[1])
                    elif cmd[0] == "ets2_done":
                        self.ets2_page.on_done(cmd[1])
                    elif cmd[0] == "ets2_proc":
                        self.ets2_page.on_proc(cmd[1])
                elif cmd == "show":
                    self.show_from_tray()
                elif cmd == "stop":
                    self.stop_overlay()
                elif cmd == "quit":
                    self.quit_app(stop=True)
                    return
        except queue.Empty:
            pass
        self.root.after(300, self.pump)

    # ---------- обновление из репозитория ----------
    def check_update(self, manual=False):
        def work():
            info, err = check_online_update()
            self.tray_q.put(("upd_info", info, err, manual))
        threading.Thread(target=work, daemon=True).start()

    def auto_check(self):
        """Тихая проверка в фоне при запуске и раз в 3 часа: окон не показывает, только подсвечивает чип версии."""
        if self.cfg.get("auto_update", True):
            self.check_update(False)
        self.root.after(3 * 3600 * 1000, self.auto_check)

    def set_version_chip(self):
        info = getattr(self, "upd_info", None)
        if getattr(self, "upd_busy", False):
            return
        try:
            if info and info.get("newer"):
                self.topbar.ver.set(f"{tr('Доступна')} {info['version']}\n{tr('Обновить')}", "wait")
            else:
                self.topbar.ver.set(f"{tr('Версия')} {APP_VERSION}", "off")
        except (tk.TclError, AttributeError):
            pass

    def on_version_click(self):
        if getattr(self, "upd_busy", False):
            return
        info = getattr(self, "upd_info", None)
        if info and info.get("newer"):
            self.ask_install(info)
        else:
            self.check_update(True)

    def on_update_info(self, info, err, manual):
        if err:
            if manual:
                mb_error("Обновление", tr("Не удалось проверить обновления:") + "\n" + err)
            return
        self.upd_info = info if info["newer"] else None
        self.set_version_chip()
        if not info["newer"]:
            if manual:
                mb_info("Обновление", tr("У вас последняя версия: ") + APP_VERSION)
            return
        if manual:                                           # при автопроверке окно не выскакивает — есть кнопка в шапке
            self.ask_install(info)

    def ask_install(self, info):
        msg = (tr("Доступна версия ") + info["version"] + tr(" (у вас ") + APP_VERSION + ").\n\n"
               + (info["notes"] + "\n\n" if info["notes"] else "")
               + tr("Установить сейчас? Текущие файлы сохранятся в папке backup, настройки не меняются."))
        if messagebox.askyesno(tr("Обновление"), msg):
            self.upd_busy = True
            self.on_upd_progress(0, max(1, len(info["files"])))

            def work():
                err = apply_online_update(info, lambda n, t: self.tray_q.put(("upd_prog", n, t)))
                self.tray_q.put(("upd_done", info, err))
            threading.Thread(target=work, daemon=True).start()

    def on_upd_progress(self, n, total):
        try:
            self.topbar.ver.set(f"{tr('Скачивание')} {n}/{total} · {int(100 * n / max(1, total))}%" if n < total else tr("Установка…"), "wait")
            self.topbar.show_progress(n / max(1, total))
        except (tk.TclError, AttributeError):
            pass

    def after_update(self, info, err):
        self.upd_busy = False
        try:
            self.topbar.show_progress(None)
        except (tk.TclError, AttributeError):
            pass
        self.set_version_chip()
        if err:
            mb_error("Обновление", tr("Не удалось установить, файлы не изменены:") + "\n" + err)
            return
        try:
            self.settings_page.refresh_version()
        except Exception:
            pass
        mb_info("Обновление", tr("Установлена версия ") + info["version"] + tr(". Лаунчер перезапустится. Если оверлей запущен, он обновится при следующем запуске."))
        try:
            subprocess.Popen([sys.executable, os.path.join(HERE, "yassno_launcher.py")] + [a for a in sys.argv[1:] if a != "--minimized"],
                             cwd=HERE, creationflags=0x00000008 if os.name == "nt" else 0)
        except OSError as e:
            mb_error("Обновление", str(e))
            return
        self.quit_app(stop=False)

    def quit_app(self, stop=False):
        if stop:
            self.runner.stop()
            try:
                self.ets2_page.stop()
            except Exception:
                pass
            if self.cfg.get("apps_close", True):
                self.companions.stop()
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def ets2_running(self):
        try:
            return bool(self.ets2_page.running())
        except Exception:
            return False

    def on_close(self):
        if self.cfg.get("close_tray") and tray_supported():
            if self.hide_to_tray():
                return
        if self.runner.running() or self.ets2_running():
            if self.cfg.get("stop_on_exit"):
                self.quit_app(stop=True)
                return
            ans = mb_yesnocancel("Выход", "Закрыть и оверлей тоже?\n\nДа — закрыть всё\nНет — оставить оверлей работать")
            if ans is None:
                return
            self.quit_app(stop=bool(ans))
            return
        self.quit_app()


def log_error(text):
    """Пишем ошибку в logs/launcher-error.log: при запуске через pythonw консоли нет и ошибок иначе не видно."""
    try:
        os.makedirs(LOGS, exist_ok=True)
        with open(os.path.join(LOGS, "launcher-error.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + text + "\n")
    except OSError:
        pass


def pillow_ok():
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageTk  # noqa: F401
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def ensure_pillow(app):
    """При каждом запуске проверяем Pillow (с ImageTk). Нет — ставим в фоне (обычный pip, затем --user), итог пишем в logs/pillow.log;
    оверлей подхватит при следующем запуске."""
    def log(msg):
        try:
            os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
            with open(os.path.join(HERE, "logs", "pillow.log"), "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} python={sys.executable}\n{msg}\n---\n")
        except OSError:
            pass

    def work():
        ok, why = pillow_ok()
        if ok:
            return
        log(f"Pillow не найден ({why}), ставлю…")
        for extra in ([], ["--user"]):
            try:
                r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "pillow"] + extra, capture_output=True,
                                   timeout=300, creationflags=NO_WINDOW)
                log(f"pip {' '.join(extra)}: код {r.returncode}\n" + (r.stdout + r.stderr).decode("utf-8", "ignore")[-1200:])
                if r.returncode == 0:
                    break
            except Exception as e:
                log(f"pip {' '.join(extra)}: {type(e).__name__}: {e}")
        log("после установки Pillow " + ("доступен — перезапустите оверлей" if pillow_ok()[0] else "всё ещё недоступен"))
    threading.Thread(target=work, daemon=True).start()


def main():
    if not os.path.isfile(OVERLAY):
        print("Рядом с лаунчером нет", os.path.basename(OVERLAY))
    try:
        app = App()
        ensure_pillow(app)
        app.root.report_callback_exception = lambda *exc: log_error("".join(traceback.format_exception(*exc)))
        app.root.mainloop()
    except Exception:
        text = traceback.format_exc()
        log_error(text)
        try:
            mb_error("Лаунчер не запустился", "Ошибка записана в logs/launcher-error.log:\n\n" + text[-1500:])
        except Exception:
            pass


if __name__ == "__main__":
    main()

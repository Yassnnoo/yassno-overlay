"""Team Radio: normalised scoring snapshots in, stable event identifiers out."""
from collections import deque
from dataclasses import dataclass
import math
import random
import re

import yassno_intel as intel
from yassno_coach import coaching_session

MODES = ("Минимальная", "Низкая", "Средняя", "Высокая", "Максимальная")
CATEGORIES = {
    "fuel": "Топливо", "tyres": "Шины", "weather": "Погода", "pit": "Пит-стопы",
    "strategy": "Стратегия", "rivals": "Соперники", "flags": "Флаги", "damage": "Ошибки и повреждения",
    "lap": "Темп и круги", "race": "Ход гонки", "reactions": "Реакции", "jokes": "Юмор", "coach": "Тренер · практика",
}


@dataclass(frozen=True)
class Event:
    title: str
    condition: str
    priority: int
    mode: int
    supported: bool = True


EVENTS = {}


def add(group, level, rows):
    for name, title, rule, *options in rows:
        mode = 0 if level == 1 else 1 if level <= 4 else 2 if level == 5 else 4
        if name in ("random", "pit_wait"):
            mode = 3
        EVENTS[group + "." + name] = Event(title, rule, level, mode, not options)


add("lap",4,[
    ("analysis_detail_"+key,title,"Разбор выбранного круга в аналитике.")
    for key,title in zip(("early","late","release","slow","gas","rush","steer","gear","exit","repeat","single","fade","triple"),
                         ("Раннее торможение","Позднее торможение","Отпускание тормоза","Скорость в повороте",
                          "Поздний газ","Быстрый вход","Коррекции рулём","Выбор передачи","Потеря на прямой",
                          "Повторная потеря","Соседние круги","Снижение темпа","Три стабильных прохождения"))
])


# On-demand analytics only. No detector emits these keys on track.
add("lap", 4, [
    ("analysis_"+key, title, "По нажатию в обзоре аналитики.")
    for key,title in (("s1","Потеря в первом секторе"),("s2","Потеря во втором секторе"),
                      ("s3","Потеря в третьем секторе"),("s3_clean","Третий сектор без мата"),
                      ("best","Эталон сессии"),("close","Ровные сектора"),("missing","Нет отсечек"))
])


# Session cues follow the reactions switch, with no mid-lap calls in qualifying.
add("coach", 4, [
    ("earlier", "Тормози чуть раньше", "Позднее торможение с потерей скорости."),
    ("light", "Не перетормаживай", "Излишнее торможение на входе."),
    ("carry", "Сохрани скорость", "Повторная потеря скорости в повороте."),
    ("wide", "Попробуй зайти шире", "Вход уже быстрого эталона."),
    ("apex", "Сместись к апексу позже", "Раннее смещение внутрь с широким выходом."),
    ("brake", "Попробуй тормозить чуть позже", "Повторная потеря на торможении."),
    ("gas", "Попробуй раньше открыть газ", "Повторная потеря на выходе."),
    ("release", "Плавнее отпускай тормоз", "Резкий отпуск тормоза."),
    ("better", "Этот участок уже быстрее", "Улучшение на выбранном участке."),
    ("done", "Стабильное улучшение", "Два улучшения подряд."),
    ("triple", "Задание выполнено", "Три успешных прохождения подряд."),
])
add("qual", 2, [
    ("start", "Квалификация. Удачи!", "Первый выезд на квалификацию."),
    ("end", "Квалификация завершена", "Финиш квалификации."),
])
add("practice", 2, [
    ("hello", "Начинаем тренировку", "Первый выезд на тренировку."),
])

add("practice", 4, [
    ("slump", "Три круга подряд теряем больше двух секунд", "Три чистых круга подряд более чем в двух секундах от личного лучшего в сессии."),
])

add("fuel", 1, [
    ("critical", "Топлива меньше круга", "Есть минимум два замера расхода, остаток меньше круга."),
])
add("fuel", 3, [
    ("low", "Топлива меньше трёх кругов", "На ходу запаса хватит на 1–3 круга при двух и более замерах."),
    ("short", "До финиша не хватит топлива", "Инженер видит нехватку более половины круга при известной дистанции."),
    ("save", "Экономь топливо", "Расчёт расхода даёт дефицит до половины круга на финише."),
    ("enough", "До финиша хватит топлива", "После заправки или дефицита появляется запас минимум в полкруга."),
])
add("tyres", 1, [
    ("critical", "Критический износ шин", "Минимум известного остатка протектора ≤ 10%."),
    ("puncture", "Прокол шины", "Только при явном признаке прокола колеса."),
])
add("tyres", 3, [
    ("change", "Шин может не хватить до финиша", "Прогноз ниже заданного остатка с учётом погрешности."),
    ("keep", "По шинам есть запас", "До финиша до шести кругов и прогноз выше порога."),
    ("fade", "Падает темп на изношенных шинах", "Потеря темпа на чистых кругах при заметном износе."),
    ("front_loss", "Береги передние шины", "Передние шины изнашиваются заметно быстрее задних."),
    ("rear_loss", "Береги задние шины", "Задние шины изнашиваются заметно быстрее передних."),
    ("hot", "Перегрев шин", "Температура хотя бы одного колеса выше 118 °C."),
    ("cold", "Шины холодные", "Все измеренные шины холоднее 55 °C на скорости от 15 м/с."),
    ("worn", "Пора менять шины", "Минимальный известный остаток протектора от 10 до 25%."),
    ("lock", "Блокировка колеса", "Сильное замедление вращения колеса под тормозом с продольным скольжением."),
    ("spin", "Пробуксовка", "Устойчивое превышение скорости вращения колеса под газом со скольжением."),
])
add("weather", 3, [
    ("wettyres","Проверь дождевые","Покрытие устойчиво мокрое, стоят сухие шины."),
    ("drytyres","Проверь слики","Трасса просохла, стоят дождевые шины."),
    ("rain_start", "Начался дождь", "Интенсивность пересекла 0,04 снизу после сухой трассы."),
    ("rain_heavy", "Дождь усиливается", "Дождь усилился до 0,35 и выше."),
    ("rain_end", "Дождь прекратился", "После дождя интенсивность устойчиво ниже 0,02."),
    ("drying", "Трасса сохнет", "После дождя влажность покрытия упала не менее чем на 0,10."),
    ("compound", "Проверь состав шин", "Устойчивый дождь на мокрой трассе при известных сухих шинах на обеих осях."),
])
add("pit", 1, [
    ("box", "BOX BOX", "По плану остановка нужна на этом круге, последняя треть круга."),
    ("speed", "Превышение на пит-лейне", "Скорость выше достоверного лимита пит-лейна на 2 км/ч или больше."),
])
add("strategy", 4, [
    ("calibrated","Учтена история гонок","Расчёт обновлён по проверенным замерам."),
    ("overcut","Оверкат","Более поздний пит даёт шанс опередить соперника."),
    ("offer", "Предлагаю заехать раньше", "Есть более быстрый вариант остановки."),
    ("accept", "Меняем план", "Перенос подтверждён кнопкой."),
    ("keep", "Держимся этой стратегии", "Оставлен прежний план."),
    ("brief", "Сводка", "Запрос с руля."),
    ("status", "План остановок", "Запрос стратегии с руля."),
])
add("strategy", 2, [
    ("window", "Скоро окно пит-стопа", "До следующего пита выбранного плана три круга."),
    ("reminder", "До пита два круга", "До запланированного круга остановки два круга."),
    ("pit_lap", "Пит на этом круге", "Текущий круг совпал с запланированным, машина на трассе."),
    ("missed", "Пропустили плановый пит", "Плановый круг пройден, а число остановок не изменилось."),
])
add("pit", 2, [
    ("entry", "Въезд на пит-лейн", "Переход с трассы на пит-лейн."),
    ("exit", "Выезд из боксов", "Выезд с пит-лейна на трассу."),
    ("good", "Пит прошёл по плану", "Потеря времени на пите в пределах плана."),
    ("bad", "Потеряли время на пите", "Потеря на том же участке относительно зелёного круга выше плана более чем на 2 с и 12%."),
])
add("race", 4, [
    ("start", "Старт гонки", "Переход от предстартовой фазы к зелёному режиму гонки."),
    ("first_lap", "Первый круг", "Начало первого гоночного круга, один раз за сессию."),
    ("half", "Половина дистанции", "Пройдена половина заданной дистанции гонки."),
    ("five_left", "Осталось пять кругов", "До финиша пять полных кругов при известном числе кругов."),
    ("last_lap", "Последний круг", "Последний круг гонки с известной дистанцией."),
    ("winbattle","Борьба за победу","Под конец гонки держишься вторым в классе в двух секундах от лидера."),
    ("lead", "Ты лидируешь", "Выход на первое место общего зачёта."),
    ("win", "Победа!", "Подтверждённый финиш гонки на первом месте."),
    ("podium", "На подиуме!", "Подтверждённый финиш гонки на втором или третьем месте."),
    ("finish", "Финиш", "Подтверждённый финиш без подиума, либо конец заезда."),
    ("retired", "Сход", "Игра передала статус схода или дисквалификации."),
])
add("lap", 4, [
    ("personal_best", "Личный рекорд круга", "Новый лучший круг пилота за сессию без пита и аномалий."),
    ("session_best", "Лучший круг сессии", "Личный рекорд быстрее предыдущего лучшего времени всего поля."),
    ("sector", "Сектор улучшен", "Новый личный результат в одном из измеренных секторов чистого круга."),
])
add("rivals", 4, [
    ("leadlost","Уступили лидерство","Прямой обмен первым и вторым местами в классе."),
    ("retake","Вернули позицию","Обратный обгон того же соперника в течение трёх минут."),
    ("setback","Потеря позиции","Соперник прошёл на трассе. Позиция подтвердилась."),
    ("quickattack","Коротко · атака","Есть преимущество в темпе в плотной борьбе."),
    ("quickdefend","Коротко · защита","Быстрый соперник на хвосте."),
    ("quickwait","Коротко · выждать","Впереди группа машин."),
    ("quicksave","Коротко · экономия","В плотной борьбе лучше сохранить шины."),
    ("packwait","Плотная группа","Впереди несколько машин с малым интервалом. Выжди момент."),
    ("evenpace","Равный темп","Ты близко, но стабильного преимущества в темпе нет."),
    ("pressure","Плотные атаки","Знакомый соперник часто сокращал отрыв до шести десятых."),
    ("rematch","Повторная атака","Есть преимущество в темпе над соперником, которого уже обгоняли."),
    ("conserve","Береги шины","Соперник заметно быстрее, до финиша далеко."),    ("pass", "Вышли вперёд", "Выиграна позиция в гонке без питов, зафиксирована более секунды."),
    ("lost", "Потеря позиции", "Потеряна позиция в гонке без питов, зафиксирована более секунды."),
    ("closing", "Соперник догоняет", "Машина позади в пределах двух секунд, её средний темп выше."),
    ("pit", "Соперник в боксах", "Ближайшая по позиции машина заехала на пит-лейн."),
])
add("damage", 1, [
    ("damage", "Повреждение машины", "Подтверждённый новый признак повреждения машины."),
    ("collision", "Удар", "Новая отметка контакта с величиной удара от 100 по шкале симулятора."),
    ("penalty", "Получен штраф", "Увеличился счётчик штрафов."),
])
add("damage", 3, [
    ("spin", "Разворот", "Поворот машины относительно направления движения больше 100° с потерей скорости."),
    ("off", "За пределами трассы", "Игра сообщает о выезде за пределы покрытия на скорости."),
    ("cut", "Срезка трассы", "Явный сигнал или сокращение пути за пределами трассы с новой отменой времени круга."),
    ("mistakes", "Соберись, ещё есть время", "Три отдельных ошибки пилота за короткий промежуток."),
])
add("flags", 1, [
    ("red", "Красный флаг", "Симулятор подтвердил красный флаг."),
    ("yellow", "Жёлтый флаг", "Телеметрия сообщает о локальной жёлтой зоне."),
    ("safety", "Машина безопасности", "Отдельный сигнал или подтверждённая машина безопасности на трассе при нейтрализации."),
])
add("flags", 3, [
    ("blue", "Синий флаг", "Синий флаг для игрока."),
    ("green", "Зелёный флаг", "Окончание ранее зафиксированной нейтрализации."),
    ("fcy", "Жёлтый по всей трассе", "Общая жёлтая фаза гонки."),
])
add("reactions", 5, [
    ("hello", "На связи. Поехали!", "Первое подключение к сессии."),
    ("pit_wait", "Долго стоим в боксах", "Стоянка в боксах дольше минуты."),
    ("good_run", "Хорошая серия кругов", "Серия стабильных быстрых кругов."),
    ("bad_run", "Теряем темп", "Снижение темпа в серии чистых кругов."),
    ("random", "Держи ритм", "Редкий контекстный комментарий в спокойном отрезке."),
    ("bye", "До следующего заезда", "Завершение активной сессии."),
])
add("jokes", 6, [
    ("straight", "Спокойно, работаем", "Длинная прямая без плотной борьбы и флагов."),
])


add("race", 4, [("good_start", "Отличный старт", "Не менее двух позиций за первые 12 секунд после зелёного сигнала.")])
add("rivals", 4, [("catching", "Догоняем соперника", "Отставание до машины впереди менее 3 с и уменьшилось на 0,4 с за 5 секунд.")])
add("tyres", 3, [
    ("front_hot", "Перегрев передних шин", "Выше 118 °C только на передней оси не менее двух секунд."),
    ("rear_hot", "Перегрев задних шин", "Выше 118 °C только на задней оси не менее двух секунд."),
])
add("damage", 3, [("gravel", "Вылет в гравий", "Два колеса или больше на гравии в движении.")])


def positive(x):
    return isinstance(x, (int, float)) and math.isfinite(x) and x > 0


def is_active(car):
    return car and not (intel.in_lane(car) or car.get("finish") or car.get("garage"))


def race_left(frame, me):
    total = frame.get("max_laps", 0)
    return total - me["laps"] if frame.get("kind") == "RACE" and 0 < total < 100000 else None


class DrivingEvents:
    """One bounded player history, sampled by Team Radio rather than the render loop."""
    def __init__(self):
        self.samples = deque(maxlen=40)
        self.time = self.impact = None
        self.spin_until = self.hit_until = -1.
        self.slip = {}
        self.excursion = None

    def update(self, frame, me):
        result = []
        m = frame.get("motion") or {}
        t = m.get("time")
        if not isinstance(t,(float,int)) or not math.isfinite(t):
            if self.time is not None:
                self.__init__()
            return result
        inputs = frame.get("inputs") or {}
        if not is_active(me) or (inputs.get("gear") or 0) < 0:
            self.__init__()
            return result
        if self.time == t:
            return result
        if self.time is None or not 0 < t-self.time < .55:
            self.__init__()
        self.time = t
        impact = m.get("impact")
        if positive(impact) and self.impact is not None and impact > self.impact and 0 <= t-impact < .75:
            if t > self.hit_until and positive(m.get("magnitude")) and m["magnitude"] >= 100:
                result.append("damage.collision")
                self.hit_until = t+2
        if isinstance(impact,(float,int)) and math.isfinite(impact):
            self.impact = impact
        fwd, side, yaw = (m.get(k) for k in ("forward","side","yaw"))
        if not all(isinstance(z,(int,float)) and math.isfinite(z) for z in (fwd,side,yaw)):
            self.samples.clear()
            return result
        speed = math.hypot(fwd,side)
        angle = abs(math.atan2(side, fwd))
        # Sustained sideways slides on iRacing can last over 3 s before the car faces backwards.
        window = 3.8 if frame.get("game") == "iracing" else 2.2
        while self.samples and t-self.samples[0][0] > window:
            self.samples.popleft()
        if speed > 145 or abs(yaw)>20:
            self.samples.clear()
            return result
        self.samples.append((t,speed,angle,yaw))
        # A hairpin changes world heading, but not the angle to the car's velocity.
        if t >= self.spin_until and speed > 3 and angle > math.radians(100):
            limit = .65 if frame.get("game") == "iracing" else .55
            approach = max((v for _,v,a,_ in self.samples if a<limit), default=0.)
            sideways = any(.75 < a < 2.7 and v>5 for _,v,a,_ in self.samples)
            rotating = sum(abs(y)>.95 for _,_,_,y in self.samples)>=2
            if frame.get("game") == "iracing" and not rotating:
                rotating = sum(abs(y)>.65 and a>.55 for _,_,a,y in self.samples)>=4
            if approach >= 10 and speed < .95*approach and sideways and rotating:
                result.append("damage.spin")
                self.spin_until = t+4
                self.samples.clear()
        wheels = m.get("wheels") or ()
        gravel = sum(surface==4 for _,_,_,surface in wheels)>=2
        lock = spin = False
        if fwd>6 and angle<.32 and t>self.spin_until:
            for rot,patch,ground,surface in wheels:
                if surface not in (0,1,5) or not (5 < abs(ground) < 140 and 0 <= abs(rot)<650):
                    continue
                if abs(abs(ground)-fwd) > max(4.,fwd*.25):
                    continue
                if inputs.get("brk",0)>.18 and fwd>12:
                    lock |= abs(rot)*.42 < .35*abs(ground) and abs(patch)>.55*abs(ground)
                if inputs.get("thr",0)>.45 and inputs.get("brk",0)<.1:
                    spin |= abs(rot)*.25 > abs(ground)*1.12 and abs(patch)>max(4.,abs(ground)*.22)
        for key,test,delay in (("tyres.lock",lock,.105),("tyres.spin",spin,.23),
                               ("damage.gravel",gravel and speed>5,.105)):
            if not test:
                self.slip.pop(key,None)
            elif t-self.slip.setdefault(key,t)>=delay:
                result.append(key)
                self.slip[key]=math.inf
        # Require a fresh invalidation AND a shorter path outside the track.
        dist, length = me.get("lap_dist"),frame.get("track_len")
        if not positive(length) or dist is None or not 0<=dist<=length or angle>.5 or speed<10:
            self.excursion=None
        elif me.get("off_track"):
            if self.excursion is None and not me.get("lap_invalid"):
                self.excursion=(t,dist,t,speed,0.)
            if self.excursion:
                start,d,prev,v,travel=self.excursion
                self.excursion=(start,d,t,speed,travel+(speed+v)*.5*(t-prev))
        elif self.excursion:
            start,d,prev,v,travel=self.excursion
            travel+=(speed+v)*.5*(t-prev)
            advance=(dist-d)%length
            if (me.get("lap_invalid") and .3<t-start<5 and
                    max(travel+4,travel*1.07)<advance<travel*1.55):
                result.append("damage.cut")
            self.excursion=None
        return result


class PitCycle:
    """One serviced visit and one same-class car ahead, scoped to TeamRadio's session."""
    def __init__(self):
        self.prev = self.visit = self.rival = self.report = self.result = None
        self.time = None

    @staticmethod
    def changed(game, before, after):
        if game == "iracing":
            a,b = before.get("ir_compound"),after.get("ir_compound")
            return a is not None and b is not None and min(a,b)>=0 and a!=b
        return any(before.get(k) and after.get(k) and before[k]!=after[k] for k in ("front","rear"))

    @staticmethod
    def wear(car):
        return [w.get("wear") if w.get("wear_known",True) else None
                for w in car.get("wheels") or ()] or car.get("tyre_wear") or []

    def watch(self, frame, me):
        length = frame.get("track_len")
        pos = intel.progress(me,length)
        if pos is None or not me.get("cls") or not me.get("place"):
            return
        best = .12
        for c in frame.get("cars",()):
            if (not is_active(c) or c.get("cls")!=me["cls"] or not c.get("place")
                    or c["place"]>=me["place"] or c.get("pitstops")!=me.get("pitstops")
                    or c.get("key") is None or c.get("laps") is None):
                continue
            at = intel.progress(c,length)
            if at is not None and .001 < at-pos < best:
                best = at-pos
                self.rival = dict(key=c["key"],driver=c.get("driver"),visits=c.get("pitstops"),
                                  lap=me["laps"],place=c["place"],entered=False,stable=None)

    def follow(self, frame, me, t):
        r = self.rival
        c = next((x for x in frame["cars"] if x.get("key")==r["key"]),None)
        if (not c or c.get("garage") or c.get("finish") or c.get("missing_position")
                or c.get("driver")!=r["driver"] or c.get("cls")!=me.get("cls")
                or me["laps"]>r["lap"]+4 or c.get("off_track") or me.get("off_track")
                or me.get("local_yellow") or c.get("penalties") or me.get("penalties")):
            self.rival = None
            return
        if intel.in_lane(c):
            # Two cars stopping together cannot establish an undercut.
            if self.visit or "exit" in r:
                self.rival = None
                return
            r["entered"] = True
            r["stable"] = None
            return
        if not r["entered"] or self.visit or intel.in_lane(me):
            return
        r.setdefault("exit",t)
        if t-r["exit"]>8:
            self.rival = None
            return
        if c.get("pitstops")!=r["visits"]+1 or me.get("pitstops")!=r["visits"]+1:
            return
        length = frame.get("track_len")
        a,b = intel.progress(me,length),intel.progress(c,length)
        if a is None or b is None or not me.get("place") or not c.get("place"):
            return
        win = a>b
        if not .003<abs(a-b)<.35 or (me["place"]<c["place"])!=win or me["place"]==c["place"]:
            r["stable"] = None
            return
        if not r["stable"] or r["stable"][0]!=win:
            r["stable"] = win,t
        elif t-r["stable"][1]>=1.5:
            self.result = (t+12,"pitwin" if win else "pitmiss",
                           "Ранний пит сработал" if win else "Соперник остался впереди",
                           [("Ты",f'P{me["place"]}'),(f'Соперник с P{r["place"]}',f'P{c["place"]}')])
            self.rival = None

    def update(self, frame, me, contact, loss):
        t = frame.get("elapsed")
        if (not positive(t) or me.get("garage") or me.get("finish") or not me.get("laps")
                or frame.get("kind")!="RACE" or me.get("pitstops") is None):
            self.__init__()
            return
        if self.time is not None and not 0<=t-self.time<1:
            self.__init__()
        dt = t-self.time if self.time is not None else 0
        self.time = t
        neutral = intel.caution(frame) or frame.get("safety_flag")
        if neutral:
            self.rival = self.result = None
        inside = me.get("in_pits")
        if inside and self.prev and not self.prev.get("in_pits"):
            self.result = self.report = self.rival = None
            if not neutral and not self.prev.get("missing_position"):
                self.watch(frame,self.prev)
            data = getattr(contact,"fuel",{})
            due = (data.get("add_lap")==self.prev["laps"]+1 and data.get("add_visit")==self.prev["pitstops"])
            add = data.get("add_litres") if due else None
            self.visit = dict(start=t,car=self.prev,low=None,added=0.,stopped=0.,add=add,complete=True)
        v = self.visit
        if v:
            fuel = me.get("fuel")
            if me.get("has_tel") and positive(fuel):
                v["low"] = min(fuel,v["low"] if v["low"] is not None else fuel)
                v["added"] = max(v["added"],fuel-v["low"])
            else:
                v["complete"] = False
            if inside:
                if me.get("speed") is not None and me["speed"]<1:
                    v["stopped"] += dt
            else:
                self.visit = None
                if (not 5<t-v["start"]<180 or v["stopped"]<1 or me.get("penalties")!=v["car"].get("penalties")
                        or not (me["pitstops"]==v["car"]["pitstops"]+1 or v["added"]>1)):
                    self.rival = None
                else:
                    rows = [("Стояли",f'{v["stopped"]:.1f} с')]
                    if loss:
                        rows.append(("Потеря на пите",f"≈ {loss:.1f} с"))
                    if v["complete"] and v["low"] is not None:
                        rows.append(("Дозаправка",f'≈ {v["added"]:.1f} л' if v["added"]>.3 else "Не зафиксирована"))
                    changed = self.changed(frame.get("game"),v["car"],me)
                    if changed:
                        rows.append(("Шины","Смена состава"))
                    elif frame.get("game")=="iracing":
                        a,b = v["car"].get("ir_sets") or (),me.get("ir_sets") or ()
                        if len(a)==len(b)==4 and all(0<=x<=y<=x+1 for x,y in zip(a,b)) and any(x<y for x,y in zip(a,b)):
                            rows.append(("Заменено шин",str(sum(y-x for x,y in zip(a,b)))))
                    else:
                        a,b = self.wear(v["car"]),self.wear(me)
                        if len(a)==len(b)==4 and any(positive(x) and positive(y) and x+.04<y<=1 and y>.97 for x,y in zip(a,b)):
                            rows.append(("Шины","Похоже, сменили"))
                    short = v["complete"] and v["low"] is not None and positive(v["add"]) and v["added"]+max(1.,.05*v["add"])<v["add"]
                    if short:
                        rows.append(("План заправки",f'{v["add"]:.1f} л'))
                    self.report = (t+10, "pitshort" if short else "", "Залили меньше плана" if short else "Итоги пит-стопа",rows)
                    contact.refresh = 0
        if self.rival:
            self.follow(frame,me,t)
        self.prev = me


class PitComparison:
    """Compare the same track segment on a recent green lap and a serviced pit visit."""
    def __init__(self):
        self.trace=deque(maxlen=4000)
        self.current_loss=self.observed_loss=None
        self.visit=None
        self.inside=False

    def update(self, frame, me, cfg, plan):
        self.current_loss = None
        t,d,L=frame.get("elapsed"),me.get("lap_dist"),frame.get("track_len")
        if (frame.get("kind")!="RACE" or intel.caution(frame) or me.get("garage") or
                not positive(L) or d is None or not 0<=d<L or not positive(t)):
            self.trace.clear()
            self.visit=None
            self.inside=False
            return
        if me.get("in_pits"):
            if not self.inside and self.trace and 0<t-self.trace[-1][0]<.6:
                try:
                    target=intel.loss_seconds(cfg.get("st_pit_loss")) or intel.next_loss(plan,int(me.get("pitstops") or 0))
                except (ValueError,TypeError,KeyError,IndexError):
                    target=None
                self.visit=[t,d,target,0.,t,me.get("penalties")]
            self.inside=True
            if self.visit:
                dt=t-self.visit[4]
                if not 0<=dt<.65 or me.get("penalties")!=self.visit[5]:
                    self.visit=None
                else:
                    if (me.get("speed") or 0)<1:
                        self.visit[3]+=dt
                    self.visit[4]=t
            return
        self.inside=False
        if self.visit:
            start,entry,target,stopped,last,_=self.visit
            self.visit=None
            if 0<=t-last<.65 and 1<stopped<90 and 5<t-start<180 and 40<(d-entry)%L<.45*L:
                ref=None
                for stamp,metres in self.trace:
                    if abs(metres-entry)<10:
                        ref=stamp
                    if ref and abs(metres-d)<10 and 1<stamp-ref<90:
                        loss=t-start-(stamp-ref)
                        if intel.loss_seconds(loss):
                            self.current_loss=self.observed_loss=loss
                        if loss>0 and target:
                            return "pit.bad" if loss>target+max(2.,target*.12) else "pit.good"
        if me.get("off_track") or (me.get("speed") or 0)<3:
            self.trace.clear()
        elif not self.trace or t!=self.trace[-1][0]:
            if self.trace and not 0<t-self.trace[-1][0]<.65:
                self.trace.clear()
            self.trace.append((t,d))



# Patience in a late chase, minimum space between reactions, laps considered late.
CREW_STYLE = {"pro":(7.,50.,3),"katya":(5.,36.,4),"pizdabol":(4.,28.,5)}
STORY_EVENTS = ("race.winbattle","rivals.leadlost","rivals.retake","rivals.setback")
POSITION_EVENTS = frozenset(("race.lead","rivals.pass","rivals.lost",*STORY_EVENTS))


class RaceStory:
    """Confirm a direct swap against one known car. Never count pit cycles as passes."""
    def __init__(self):
        self.order = self.change = self.chase = self.last = None
        self.lost = {}
        self.chase_done = False
        self.next_reaction = self.retake_after = 0.
        self.position = None
        self.chasing = False

    @staticmethod
    def clean(car):
        return is_active(car) and not any(car.get(k) for k in ("missing_position","local_yellow","off_track"))

    def update(self,frame,me,pack,now):
        self.chasing = False
        if (frame.get("kind")!="RACE" or frame.get("game_phase")!=5 or not self.clean(me)
                or intel.caution(frame) or frame.get("safety_flag") or frame.get("teammate_driving")
                or not positive(me.get("place")) or not me.get("laps") or (me.get("speed") or 0)<12):
            self.order = self.change = self.chase = self.position = None
            self.lost.clear()
            return
        if self.last is not None and not 0<=now-self.last<=2:
            self.order = self.change = self.chase = None
            self.lost.clear()
        self.last = now
        patience,_,late = CREW_STYLE.get(pack,CREW_STYLE["pro"])
        # Class order uses the overall places of the same class, including cars in the lane.
        cars = [c for c in frame["cars"] if c.get("cls")==me.get("cls") and positive(c.get("place"))]
        place = me["place"]
        rank = 1+sum(c["place"]<place for c in cars)
        if len(cars)<2 or len({c["place"] for c in cars})!=len(cars):
            self.order = self.change = self.chase = self.position = None
            self.lost.clear()
            return
        self.position = rank
        pace = me.get("last") or me.get("best")
        def identity(c):
            return c.get("key"),c.get("driver_id"),c.get("driver"),c.get("pitstops",0)
        def nearby(c):
            if not self.clean(c):
                return None
            gap = intel.interval(me,c,frame.get("track_len") if "laps" in c else None,pace)
            return abs(gap) if gap is not None and abs(gap)<=3 else None
        ahead = max((c for c in cars if c["place"]<place),key=lambda c:c["place"],default=None)
        behind = min((c for c in cars if c["place"]>place),key=lambda c:c["place"],default=None)
        def neighbour(c):
            return identity(c) if c and nearby(c) is not None else None
        order = (rank,identity(me),neighbour(ahead),neighbour(behind))
        old = self.order
        if not old or old[1]!=order[1]:
            self.order,self.change,self.chase = order,None,None
            self.lost.clear()
            return
        self.lost = {k:v for k,v in self.lost.items() if v>=now}
        if rank!=old[0]:
            self.chase = None
            gained = rank<old[0]
            key = old[2 if gained else 3]
            if abs(rank-old[0])!=1 or not key or key!=order[3 if gained else 2]:
                self.order,self.change = order,None
                return
            if not self.change or self.change[:2]!=(rank,key):
                self.change = rank,key,now
                return
            if now-self.change[2]<2:
                return
            self.order,self.change = order,None
            if gained:
                recovered = self.lost.pop(key,None)
                if recovered and now>=self.retake_after:
                    return "rivals.retake"
                return "race.lead" if rank==1 and place==1 else "rivals.pass"
            self.lost[key] = now+180
            if old[0]==1:
                return "rivals.leadlost"
            return "rivals.setback" if now>=self.next_reaction else "rivals.lost"
        self.order,self.change = order,None
        if rank!=2 or not order[2] or self.chase_done:
            self.chase = None
            return
        total = intel.finish_lap(frame,me,pace)
        if not total or not 1<=total-me["laps"]<=late or nearby(ahead)>2:
            self.chase = None
            return
        self.chasing = True
        if not self.chase or self.chase[0]!=order[2]:
            self.chase = (order[2],now)
        elif now-self.chase[1]>=patience and now>=self.next_reaction:
            self.chase = order[2],now+12
            return "race.winbattle"

    def spoken(self,key,pack,now):
        if key=="race.winbattle":
            self.chase_done = True
        if key in STORY_EVENTS:
            self.next_reaction = now+CREW_STYLE.get(pack,CREW_STYLE["pro"])[1]
            self.retake_after = now+10


class Detector:
    """Only edges cross into the sound queue. No driver data is read from disk here."""
    def __init__(self):
        self.story = RaceStory()
        self.driving = DrivingEvents()
        self.pit_compare = PitComparison()
        self.start = self.chase = None
        self.prev = {}
        self.conditions = set()
        self.edges = set()
        self.sequence = []
        self.sectors = {}
        self.faults = deque(maxlen=4)
        self.since = {}
        self.prev_player = None
        self.quiet = False
        self.pb_sectors = {}
        self.fuel_alarm = False
        self.captions = {}
        self.until = {}
        self.bad_lap = True

    def detect(self, frame, me, cfg, now, fuel=None, intel_state=None):
        """Return event keys, optional caption overrides, and active events for expiry."""
        other = self.prev
        out = []
        self.captions = {}
        active = set()

        race = frame.get("kind") == "RACE"
        live = is_active(me)
        prev = self.prev_player

        speed = me.get("speed") or 0
        running = live and speed > 8.

        def edge(key, test, title=None, seconds=0.):
            if not test:
                self.since.pop(key, None)
                return
            self.edges.add(key)
            started = self.since.setdefault(key, now)
            if now - started < seconds:
                return
            active.add(key)
            if title:
                self.captions[key] = title
            if key not in self.conditions:
                out.append(key)


        if not prev:
            out.append("reactions.hello")
            self.best = me.get("best")
            self.fastest = min((c["best"] for c in frame["cars"] if positive(c.get("best"))), default=None)
            self.rain = (frame.get("rain") or 0.) >= .04
            self.prev_rain = frame.get("rain") or 0.
            self.next_fun = now + 180
            self.next_joke = now + 300
            self.driver_pos = me.get("place")
            self.dry_reference = None
        new_lap = bool(prev and me.get("laps") == prev.get("laps", 0) + 1)
        if fuel and fuel.get("n", 0) >= 2 and live:
            remaining = fuel.get("laps_fuel")
            if remaining is not None and 0 <= remaining < 10000:
                edge("fuel.critical", remaining < 1)
                edge("fuel.low", 1 <= remaining < 3, f"Топливо: ~{remaining:.1f} кр.")
                left = fuel.get("left")
                if race and positive(left):
                    short = left - remaining
                    if short > 0:
                        self.fuel_alarm = True
                    edge("fuel.short", short > .5 and remaining >= 1)
                    edge("fuel.save", 0 < short <= .5 and remaining >= 1)
                    edge("fuel.enough", short < -.5 and remaining > 2.5 and self.fuel_alarm)
                    if "fuel.enough" in out:
                        self.fuel_alarm = False

        def pulse(key, present):
            if present:
                active.add(key)
                if key not in self.conditions and key not in out:
                    out.append(key)

        out.extend(self.driving.update(frame,me))
        wheels = [w for w in (me.get("wheels") or ()) if isinstance(w, dict)]
        if wheels and live:
            left = [w.get("wear") for w in wheels if w.get("wear_known", True) and
                    isinstance(w.get("wear"), (float, int)) and 0 <= w["wear"] <= 1]
            temps = [w["temp"] for w in wheels if positive(w.get("temp"))]
            if frame.get("game") == "iracing" and not all(w.get("live_surface") for w in wheels):
                temps = []
            edge("tyres.critical", left and min(left) <= .10)
            edge("tyres.worn", left and .1 < min(left) <= .25)
            front = len(temps)==4 and max(temps[:2])>118
            rear = len(temps)==4 and max(temps[2:])>118
            edge("tyres.front_hot",front and not rear,seconds=2.)
            edge("tyres.rear_hot",rear and not front,seconds=2.)
            edge("tyres.hot",temps and max(temps)>118 and front==rear,seconds=2.)
            edge("tyres.cold", len(temps) == 4 and max(temps) < 55 and speed > 15, seconds=4.)
            for key, field in (("lock","locked"), ("spin","wheelspin")):
                pulse("tyres."+key,any(w.get(field) is True for w in wheels))
        aero = frame.get("aero") or {}
        edge("tyres.puncture", aero.get("puncture") is True or any(w.get("puncture") is True for w in wheels))
        damaged = bool(aero.get("damage") or aero.get("wheel_damage"))
        edge("damage.damage", damaged and not aero.get("puncture"))
        for key in ("collision", "spin", "cut"):
            pulse("damage."+key,me.get(key) is True)
        edge("damage.off", running and me.get("off_track"), seconds=.65)
        if prev and (me.get("penalties") or 0) > (prev.get("penalties") or 0):
            out.append("damage.penalty")
        if any(e in out for e in ("damage.spin","damage.collision","damage.gravel","damage.cut")):
            self.until["incident"]=now+3
        if "damage.off" in out and now<self.until.get("incident",0):
            out.remove("damage.off")
        if (any(e in out for e in ("damage.collision", "damage.spin", "damage.off","damage.gravel","damage.cut"))
                and (not self.faults or now-self.faults[-1]>4)):
            self.faults.append(now)
            if len(self.faults) >= 3 and now - self.faults[-3] <= 90:
                out.append("damage.mistakes")
                self.faults.clear()

        rain = frame.get("rain")
        if isinstance(rain, (int,float)) and 0 <= rain <= 1:
            edge("weather.rain_heavy", self.rain and rain >= .35 and self.prev_rain < .35)
            if not self.rain and rain >= .04:
                self.rain = True
                out.append("weather.rain_start")
            if self.rain and rain < .02:
                if now - self.until.setdefault("dry", now) > 3:
                    out.append("weather.rain_end")
                    self.rain = False
            else:
                self.until.pop("dry", None)
            self.prev_rain = rain
        wet = frame.get("wet")
        if isinstance(wet, (int, float)) and 0 <= wet <= 1:
            if self.rain:
                self.dry_reference = max(self.dry_reference or 0, wet)
            if not self.rain and self.dry_reference is not None and self.dry_reference - wet >= .10:
                self.dry_reference = None
                out.append("weather.drying")

        phase = frame.get("game_phase")
        neutral = intel.caution(frame)
        yellow = frame.get("yellow", 0) > 0
        def slick(name):
            name=str(name or "").lower()
            return bool(re.search(r"\b(slicks?|dry|soft|medium|hard|supersoft|ultrasoft|c[1-6])\b",name)
                        and not re.search("wet|rain|inter|mixed",name))
        edge("weather.compound", live and self.rain and positive(rain) and rain>=.15
             and positive(wet) and wet>=.15 and slick(me.get("front")) and slick(me.get("rear")),seconds=6)
        edge("flags.yellow", me.get("local_yellow") or me.get("sector") in (frame.get("yellow_sectors") or ()))
        pace = bool(frame.get("safety_flag")) or (race and (yellow or phase==6) and any(
            str(c.get("cls","")).strip().upper() in ("PACE","SAFETY CAR","PACE CAR","SAFETYCAR")
            and not intel.in_lane(c) and (c.get("speed") or 0)>3 for c in frame["cars"]))
        edge("flags.safety",pace)
        edge("flags.fcy",(yellow or phase==6) and race and not pace)
        edge("flags.blue", me.get("flag") in (1,6))
        edge("flags.red", frame.get("red_flag") is True)
        if self.prev.get("neutral") and phase == 5 and not neutral and not me.get("local_yellow"):
            out.append("flags.green")
        if prev and bool(prev.get("in_pits")) != bool(me.get("in_pits")) and not (me.get("garage") or prev.get("garage")):
            out.append("pit.entry" if me.get("in_pits") else "pit.exit")
        if me.get("in_pits") and positive(frame.get("pit_limit")):
            edge("pit.speed", speed > frame["pit_limit"] + 2/3.6)
        edge("reactions.pit_wait", me.get("in_pits") and speed < .5, seconds=60)

        plan = intel_state.plan if intel_state is not None else {}
        verdict = self.pit_compare.update(frame,me,cfg,plan)
        if verdict:
            out.append(verdict)
        if race:
            if phase == 5 and other.get("phase") in (2,3,4):
                out.append("race.start")
                if not me.get("laps"):
                    self.start = (now, self.driver_pos or me.get("place"))
            if self.start:
                dt=now-self.start[0]
                if neutral or not live or dt>12:
                    self.start=None
                elif dt>=4 and speed>15 and positive(self.start[1]) and positive(me.get("place")) and self.start[1]-me["place"]>=2:
                    out.append("race.good_start")
                    self.start=None
            current = me["laps"] + 1
            if running and current == 1 and not neutral and phase == 5 and not other.get("started"):
                edge("race.first_lap", True)
            if live and new_lap:
                left = race_left(frame, me)
                if left is not None:
                    if left == 1:
                        out.append("race.last_lap")
                    elif left == 5:
                        out.append("race.five_left")
                    elif left == frame["max_laps"] // 2:
                        out.append("race.half")
            if prev and not prev.get("finish") and me.get("finish"):
                if me["finish"] == 1:
                    out.append("race." + {1:"win", 2:"podium",3:"podium"}.get(me["place"],"finish"))
                elif me["finish"] in (2,3):
                    out.append("race.retired")
            stops = plan.get("stops", [])
            index = int(me.get("pitstops", 0))
            if (isinstance(stops, list) and 0 <= index < len(stops) and live
                    and isinstance(stops[index], (tuple, list)) and stops[index] and positive(stops[index][0])):
                distance = stops[index][0] - current
                if distance in (3, 2, 0, -1):
                    edge({3:"strategy.window", 2:"strategy.reminder", 0:"strategy.pit_lap", -1:"strategy.missed"}[distance], True)
                edge("pit.box", distance == 0 and frame.get("track_len") and
                     (me.get("lap_dist") or 0) > frame["track_len"] * .66)
        self.driver_pos = me.get("place")
        story = self.story.update(frame,me,cfg.get("radio_pack"),now)
        if story:
            out.append(story)

        practice = coaching_session(frame)
        personal = me.get("best")
        compromised = False
        if practice:
            compromised = (not live or neutral or frame.get("safety_flag") or frame.get("red_flag")
                           or me.get("local_yellow") or me.get("lap_invalid") or me.get("off_track")
                           or self.rain or speed < 5)
            if compromised or (prev and prev.get("laps") != me.get("laps") and not new_lap):
                self.bad_lap = True
                self.sequence.clear()
            if new_lap and not (positive(me.get("last")) and positive(personal)):
                self.sequence.clear()
        if positive(personal):
            if positive(self.best) and personal < self.best - .003 and not self.bad_lap and live and not me.get("lap_invalid"):
                out.append("lap.personal_best")
                self.captions["lap.personal_best"] = f"Личный рекорд\n{int(personal//60)}:{personal%60:06.3f}"
            self.best = personal
        if new_lap and positive(me.get("last")) and not self.bad_lap and not me.get("lap_invalid"):
            if positive(self.fastest) and me["last"] < self.fastest - .003:
                out.append("lap.session_best")
            s1, s2 = me.get("last_s1"), me.get("last_s2")
            sectors = [s1, s2-s1, me["last"]-s2] if positive(s1) and positive(s2) and s1<s2<me["last"] else []
            for part, value in enumerate(sectors):
                if positive(value):
                    if value < self.pb_sectors.get(part, value)-.03:
                        edge("lap.sector", True)
                    self.pb_sectors[part] = min(value,self.pb_sectors.get(part,value))
            if positive(personal):
                already_slow = len(self.sequence)==3 and min(self.sequence)>2.
                self.sequence.append(me["last"] - personal)
                self.sequence = self.sequence[-3:]
                if len(self.sequence)==3:
                    edge("reactions.good_run",max(self.sequence)<1)
                    if practice:
                        if not already_slow and min(self.sequence)>2.:
                            out.append("practice.slump")
                    else:
                        edge("reactions.bad_run",min(self.sequence)>2.)
        if new_lap:
            if self.bad_lap:
                self.sequence.clear()
            self.bad_lap = bool(compromised)
        self.bad_lap |= bool(intel.in_lane(me) or neutral or me.get("lap_invalid") or me.get("off_track"))
        current_best = min((c["best"] for c in frame["cars"] if positive(c.get("best"))),default=None)
        if current_best:
            self.fastest = current_best

        # Reactions require a steady car and space. Never infer a straight from speed alone.
        crowded = False
        approaching = None
        for car in frame["cars"]:
            if car is me or car.get("finish") or car.get("garage"):
                continue
            if abs((car.get("place") or -4) - (me.get("place") or -1)) == 1:
                if prev and car["key"] not in other.get("pits", set()) and car.get("in_pits"):
                    edge("rivals.pit", True)
                if not is_active(car):
                    continue
                gap = intel.interval(me,car,frame.get("track_len"),car.get("last")) if positive(car.get("last")) else None
                if (race and running and not neutral and gap is not None and 0<gap<6
                        and car.get("place",0)<me.get("place",0)):
                    approaching = (car["key"], now, gap)
                if gap is None or abs(gap)<2:
                    crowded = True
                    if gap is not None and gap<0 and positive(car.get("last")) and positive(me.get("last")):
                        edge("rivals.closing", car["last"] < me["last"] - .2)
        if not approaching or not self.chase or self.chase[0]!=approaching[0]:
            self.chase=approaching
        elif now-self.chase[1]>=5:
            if approaching[2]<3 and self.chase[2]-approaching[2]>=.4:
                out.append("rivals.catching")
            self.chase=approaching
        inputs = frame.get("inputs") or {}
        self.quiet = bool(running and speed > 34 and not crowded and not neutral and not me.get("off_track")
                          and not me.get("local_yellow") and (phase == 5 or (practice and phase==4 and frame.get("game")=="iracing")) and not me.get("flag")
                          and abs(inputs.get("steer", 1) or 0) < .09 and (inputs.get("brk") or 0) < .05)
        if not self.quiet:
            self.since.pop("straight", None)
        elif now - self.since.setdefault("straight", now) > 4 and now > self.next_joke:
            self.next_joke = now + random.uniform(300,480)
            self.next_fun = now + 150
            out.append("jokes.straight")
        if self.quiet and now > self.next_fun:
            self.next_fun = now + random.uniform(150,240)
            out.append("reactions.random")
        if prev and me.get("finish") and not prev.get("finish"):
            out.append("reactions.bye")
        active.update(out)
        self.conditions = active
        self.prev = {"started":other.get("started") or "race.first_lap" in out, "phase":phase, "neutral":neutral, "pits":{c["key"] for c in frame["cars"] if c.get("in_pits")}}
        self.prev_player = {k: me.get(k) for k in ("finish","laps","place","penalties","in_pits","garage")}
        return out

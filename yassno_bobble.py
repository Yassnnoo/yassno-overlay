"""Dashboard figures: motion in g, short-lived notices, shared Tk artwork."""
import math
from functools import lru_cache
from pathlib import Path

FIGURES = (("pilot", "Пилот"), ("mechanic", "Механик"), ("cat", "Кот"),
           ("dog", "Пёс"), ("robot", "Робот"), ("duck", "Утка"),
           ("fox", "Лис"), ("astro", "Космонавт"))
WHEELS = ("передней левой", "передней правой", "задней левой", "задней правой")
SIZE = 136
G = 9.80665


def number(value, low, high):
    if isinstance(value, (float, int)) and low <= value <= high:
        return value
    return None


def clamp(value, limit):
    return min(limit, max(-limit, value))


def forces(frame):
    """Outward tilt, forward pitch, road acceleration in g. Absent channels stay absent."""
    xyz = frame.get("bobble_accel")
    if not xyz or len(xyz) != 3:
        return (None, None, None)
    if frame.get("game") == "iracing":
        # SDK: left, forward, up. A braking car tips the head towards the viewer.
        lat, forward, up = xyz
        sign = -1
    else:
        # ISI local axes: left, up, rear.
        lat, up, forward = xyz
        sign = 1
    return tuple(sign_ * v / G if number(v, -25 * G, 25 * G) is not None else None
                 for v, sign_ in ((lat, -1), (forward, sign), (up, 1)))


class Spring:
    """Bounded, underdamped motion about the neck. No random idle animation."""
    def __init__(self):
        self.x = self.y = self.vx = self.vy = 0.
        self.roll = self.pitch = 0.
        self.baseline = None
        self.last_hit = -1.
        self.now = 0.

    def step(self, dt, g=None):
        dt = min(max(dt, 0.), .1)
        self.now += dt
        lat, brake, up = g or (None, None, None)
        if up is None:
            self.baseline = None
        elif self.baseline is None:
            self.baseline = up
        else:
            bump = clamp(up - self.baseline, 2.5)
            self.baseline += (1 - math.exp(-dt * 9)) * bump
            if abs(bump) > .32 and self.now - self.last_hit > .14:
                self.vy -= clamp(bump * 2.7, 5)
                self.vx += clamp(bump * 24, 55)
                self.last_hit = self.now
        # Reject straight-line sensor noise and low-pass the commanded deflection.
        def target(v, gain, bound):
            if v is None or abs(v) < .055:
                return 0.
            return clamp((v - math.copysign(.055, v)) * gain, bound)

        a = 1 - math.exp(-dt * 14)
        self.roll += a * (target(lat, 6.8, 15) - self.roll)
        self.pitch += a * (target(brake, .60, 1.) - self.pitch)
        # Substep even after a slow UI frame so that the spring stays stable.
        steps = max(1, math.ceil(dt * 120))
        h = dt / steps
        for _ in range(steps):
            self.vx += h * (310 * (self.roll - self.x) - 18 * self.vx)
            self.vy += h * (370 * (self.pitch - self.y) - 20 * self.vy)
            self.x = clamp(self.x + h * self.vx, 18)
            self.y = clamp(self.y + h * self.vy, 1.15)
        return self.x, self.y


def warnings_for(frame, me, fuel):
    """(priority, key, text). Thresholds refer to remaining tread, not lost tread."""
    if me.get("in_pits"):
        return []
    out = []
    laps = number((fuel or {}).get("laps_fuel"), 0, 10000)
    if (fuel and fuel.get("n", 0) >= 2 and laps is not None and laps <= 2.5
            and number(me.get("fuel"), .001, 1500) and me.get("has_tel")):
        if laps < 1:
            out.append((5, "reserve", "Топливо\nМеньше круга"))
        else:
            out.append((3, "fuel", f"Топливо: ~{laps:.1f} кр.".replace(".", ",", 1)))
    wheels = me.get("wheels") or ()
    valid = [(w["wear"], i) for i, w in enumerate(wheels[:4])
             if w and w.get("wear_known", True) and number(w.get("wear"), 0, 1) is not None]
    if valid:
        remaining, idx = min(valid)
        if remaining <= .25:
            out.append((4, "tyres", "Сильный износ\n" + WHEELS[idx]))
    if (number(frame.get("rain"), 0, 1) or 0) >= .04:
        out.append((1, "rain", "На трассе дождь"))
    if frame.get("oil_warning") and (frame.get("inputs") or {}).get("rpm", 0) > 1000:
        out.append((6, "oil", "Низкое давление\nмасла"))
    if (frame.get("yellow") or 0) > 0 or frame.get("game_phase") == 6 or me.get("local_yellow"):
        out.append((4, "yellow", "Жёлтый флаг"))
    if (me.get("penalties") or 0) > 0:
        out.append((3, "penalty", "Есть штраф"))
    return out


class Notices:
    """Single visible notice, with priority preemption and rearming after recovery."""
    def __init__(self):
        self.active = None
        self.until = 0.
        self.seen = {}
        self.last = {}

    def update(self, now, options):
        for priority, key, label in options:
            self.seen[key] = now
        if now >= self.until:
            self.active = None
        for option in sorted(options, reverse=True):
            priority, key, label = option
            if self.active and self.active[0] >= priority:
                break
            if key in self.last:
                continue
            self.active = option
            self.until = now + 3.2
            self.last[key] = now
            break
        for key in list(self.last):
            if now - self.seen[key] > 4 and now - self.last[key] >= 55:
                del self.last[key]
        return self.active


class Driver:
    def __init__(self):
        self.spring = Spring()
        self.notices = Notices()
        self.session = self.stamp = self.message = self.load = None
        self.changed = self.last = -100.

    def tick(self, now, frame, fuel_data):
        dt = now - self.last
        self.last = now
        if not frame or frame.get("in_realtime") is False or frame.get("paused"):
            self.stamp = self.message = self.load = None
        else:
            stamp = number(frame.get("player_elapsed"), 0, 1.e10)
            session = (frame.get("game"), frame.get("track"), frame.get("session_start"), frame.get("kind"))
            if self.session != session or (stamp is not None and self.stamp is not None and stamp < self.stamp - 1):
                self.notices = Notices()
                self.session, self.stamp, self.load, self.message = session, None, None, None
                self.spring.baseline = None
                self.spring.roll = self.spring.pitch = 0.
            if stamp is None or stamp == self.stamp:
                if stamp is None or now - self.changed > .35:
                    self.load = self.message = None
            else:
                self.stamp, self.changed = stamp, now
                me = next((car for car in frame.get("cars", ()) if car.get("player")), None)
                if not me or me.get("garage") or not me.get("has_tel"):
                    self.load = self.message = None
                else:
                    self.load = forces(frame) if (me.get("speed") or 0) > 1 else None
                    fuel = fuel_data(frame) if not me.get("in_pits") and me.get("fuel") else None
                    self.message = self.notices.update(now, warnings_for(frame, me, fuel))
        return self.spring.step(dt, self.load), self.message


def demo(t):
    """Deterministic turn, braking zone, kerb, acceleration and a quiet stretch."""
    phase = t % 12
    lat = 2.3 * math.sin(phase * 1.65) if phase < 3.8 else 0
    brake = 1.8 if 3.8 <= phase < 4.9 else -1.1 if 6.1 <= phase < 7.6 else 0
    bump = 2.2 if 5.3 <= phase < 5.42 else 0.
    if phase < 3:
        msg = (1, "rain", "На трассе дождь")
    elif 3.8 <= phase < 6.8:
        msg = (4, "tyres", "Сильный износ\nпередней левой")
    elif 7.4 <= phase < 10.5:
        msg = (3, "fuel", "Топливо: ~2,0 кр.")
    else:
        msg = None
    return (lat, brake, bump), msg


def demo_pose(spring, prev, now):
    # Evaluate the same spring at subframes, including when a preview frame was skipped.
    start = max(prev, now - .45)
    count = max(1, math.ceil((now - start) * 60))
    dt = max(0, now - start) / count
    for i in range(count):
        g, msg = demo(start + (i + 1) * dt)
        pose = spring.step(dt, g)
    return pose, msg


def placement(rect, size, screens):
    """Choose the closest monitor and keep the plaque beside the base, even at a corner."""
    x, y, w, h = rect
    cw, ch = size
    cx, cy = x + w / 2, y + h / 2
    left, top, right, bottom = min(screens, key=lambda b:
        max(b[0] - cx, 0, cx - b[2]) ** 2 + max(b[1] - cy, 0, cy - b[3]) ** 2)
    gap = 4
    px = x + w + gap
    py = y + h * .77 - ch / 2
    if px + cw > right - gap:
        px = x - cw - gap
        if px < left + gap:
            px = cx - cw / 2
            py = y - ch - gap if y - ch >= top + gap else y + h + gap
    return (round(max(left + gap, min(right - cw - gap, px))),
            round(max(top + gap, min(bottom - ch - gap, py))))

# Atlas rows alternate heads and matching bodies. Centers of the coils differ slightly.
@lru_cache(maxsize=1)
def atlas():
    from PIL import Image
    with Image.open(Path(__file__).with_suffix(".png")) as sheet:
        return sheet.convert("RGBA")


@lru_cache(maxsize=8)
def pieces(which):
    i = next((i for i, (key, _) in enumerate(FIGURES) if which == key), 0)
    x = (0, 314, 627, 941, 1254)
    row, col = divmod(i, 4)
    y = (0, 313, 621, 935, 1254)
    def part(r):
        cell = atlas().crop((x[col], y[r], x[col+1], y[r+1]))
        mask = cell.getchannel("A").point(lambda a: 255 if a >= 128 else 0)
        return cell.crop(mask.getbbox())
    return part(2*row), part(2*row + 1)


@lru_cache(maxsize=4)
def layers(which, size):
    from PIL import Image
    head, body = pieces(which)
    # Reserve room for the arc around the spring. Body pixels never change with pose.
    neck = round(size * .565)
    body_h = round(size * .422)
    body_w = round(body.width * body_h / body.height)
    head_w = round(size * .535)
    head_h = round(head.height * head_w / head.width)
    body = body.resize((body_w, body_h), Image.Resampling.LANCZOS)
    head = head.resize((head_w, head_h), Image.Resampling.LANCZOS)
    base = Image.new("RGBA", (size, size))
    base.alpha_composite(body, ((size - body_w) // 2, neck))
    return base, head, neck


def sprite(which, size, roll, pitch):
    from PIL import Image
    base, head, neck = layers(which, size)
    # Neck pivot on the bottom edge of the head. Forward nod enlarges the face slightly.
    w = round(head.width * (1 + pitch * .048))
    h = round(head.height * (1 - abs(pitch) * .064))
    if (w, h) != head.size:
        head = head.resize((w, h), Image.Resampling.BILINEAR)
    # Rotate around the neck, not the centre of the helmet.
    a = math.radians(roll)
    if roll:
        head = head.rotate(roll, resample=Image.Resampling.BICUBIC, expand=True)
    x = size / 2 - h / 2 * math.sin(a)
    y = neck + size * (.024 + pitch * .039) - h / 2 * math.cos(a)
    img = base.copy()
    img.alpha_composite(head, (round(x - head.width / 2), round(y - head.height / 2)))
    # Windows transparentcolor uses a binary mask. Avoid a dark matte at sprite edges.
    img.putalpha(img.getchannel("A").point(lambda p: 255 if p >= 108 else 0))
    return img


class Painter:
    def __init__(self):
        self.spring = Spring()
        self.prev = -1.
        self.key = self.photo = None

    def picture(self, canvas, which, size, pose):
        from PIL import ImageTk
        size = max(12, int(size))
        key = (which, size, round(pose[0] * 2) / 2, round(pose[1] * 30) / 30)
        if key != self.key:
            self.photo = ImageTk.PhotoImage(sprite(*key), master=canvas)
            self.key = key
        return self.photo

    def preview(self, canvas, which, t, bounds, size, messages=True):
        pose, message = demo_pose(self.spring, self.prev, t)
        self.prev = t
        w, h = bounds
        size = max(12, round(min(w - 8, h - 8, size)))
        x, y = round((w - size) / 2), round((h - size) / 2)
        canvas.create_image(x, y, image=self.picture(canvas, which, size, pose), anchor="nw")
        if message and messages:
            width, height, font = card_format(canvas, message[2], w)
            px, py = placement((x, y, size, size), (width, height), [(0, 0, w, h)])
            draw_card(canvas, px, py, width, height, font, message)


def card_format(canvas, label, screen_width):
    from tkinter import font as tkfont
    key = max(12, min(17, int(screen_width / 25)))
    if not hasattr(canvas, "_bobble_fonts"):
        canvas._bobble_fonts = {}
    if key not in canvas._bobble_fonts:
        canvas._bobble_fonts[key] = tkfont.Font(root=canvas, family="Segoe UI", size=-key, weight="bold")
    font = canvas._bobble_fonts[key]
    lines = label.splitlines()
    width = max(font.measure(line) for line in lines) + 32
    height = len(lines) * font.metrics("linespace") + 16
    return width, height, font


def draw_card(c, x, y, width, height, font, msg):
    accent = "#FF635B" if msg[0] >= 4 else "#FFC857" if msg[0] >= 3 else "#76DEFF"
    right, bottom = x + width - 1, y + height - 1
    r = 9
    points = [x+r, y, right-r, y, right, y, right, y+r, right, bottom-r, right, bottom,
              right-r, bottom, x+r, bottom, x, bottom, x, bottom-r, x, y+r, x, y]
    c.create_polygon(points, smooth=True, fill="#101825", outline="#526479")
    c.create_line(x+9, y+10, x+9, bottom-10, fill=accent, width=4, capstyle="round")
    c.create_text(x+19, y+height//2, anchor="w", font=font, fill="#FFFFFF", text=msg[2])

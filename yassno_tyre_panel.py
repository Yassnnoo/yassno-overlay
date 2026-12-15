"""Общий рисунок шин для оверлея и предпросмотра."""

import math


PREVIEW_SIZE = (278, 296)
WEAR_PREVIEW_SIZE = (260, 104)
DEMO_WEAR = (1.6, 0.8, 1.2, 1.1)
DEMO_WHEELS = tuple({"wear": wear, "brake": brake} for wear, brake in
                    ((.944, 216), (.932, 578), (.922, 846), (.912, 973)))


def brake_color(temperature):
    if temperature < 250:
        return "#4da3ff"
    if temperature < 800:
        return "#2ee26d"
    if temperature < 950:
        return "#ffc107"
    return "#ff5249"


def draw_tyre_wear(canvas, x, y, width, height, wheels, per_lap, font, value_font, text, dim, track):
    """Два ряда по два колеса, с короткой полоской нагрева под остатком протектора."""
    row_h = height / 2
    gap = width * .06
    cell = (width - gap) / 2
    avg = sum(per_lap) / len(per_lap) if per_lap else 0
    for i, wheel in enumerate(wheels[:4]):
        left = x + (i % 2) * (cell + gap)
        cy = y + (i // 2 + .24) * row_h
        by = cy + row_h * .44
        bx0, bx1 = left + cell * .28, left + cell * .75
        top, bottom = cy - row_h * .115, cy + row_h * .115
        wear = wheel.get("wear")
        known = wheel.get("wear_known", True) and wear is not None and math.isfinite(wear)
        remain = min(1.0, max(0.0, wear)) if known else 0
        color = ("#2ee26d" if remain > .5 else "#ffc107" if remain > .25 else "#ff5249") if known else dim
        canvas.create_text(left, cy, text=f"{remain * 100:.1f}" if known else "—", fill=color, anchor="w", font=value_font)
        canvas.create_rectangle(bx0, top, bx1, bottom, fill=track, outline="")
        if remain:
            canvas.create_rectangle(bx0, top, bx0 + (bx1 - bx0) * remain, bottom, fill=color, outline="")
        loss = per_lap[i] if per_lap and i < len(per_lap) and known else None
        if loss is not None:
            lap_color = "#2ee26d" if loss <= avg * .9 else "#ff5a4f" if loss >= avg * 1.15 else "#ffc107"
            sq = row_h * .16
            lx = left + cell * .78
            canvas.create_rectangle(lx, cy - sq / 2, lx + sq, cy + sq / 2, fill=lap_color, outline="")
        canvas.create_text(left + cell, cy, text=f"{loss:.1f}" if loss is not None else "—",
                           fill=text if loss is not None else dim, anchor="e", font=font)
        brake = wheel.get("brake") or 0
        has_brake = math.isfinite(brake) and brake > 0
        heat_color = brake_color(brake) if has_brake else dim
        half = max(1.0, row_h * .045)
        canvas.create_rectangle(bx0, by - half, bx1, by + half, fill=track, outline="")
        if has_brake:
            level = min(1.0, brake / 1000)
            canvas.create_rectangle(bx0, by - half, bx0 + (bx1 - bx0) * level, by + half, fill=heat_color, outline="")
        canvas.create_text(left + cell, by, text=f"{brake:.0f}°" if has_brake else "—",
                           fill=heat_color, anchor="e", font=font)


def draw_tyre_zones(canvas, x, y, width, height, wheels, font, text_color, labels=("FL", "FR", "RL", "RR")):
    tile_w = width * .39
    row_h = height / 2
    label_h = row_h * .17
    body_h = row_h * .77
    bevel = min(tile_w * .075, body_h * .20)
    for i, (label, wheel) in enumerate(zip(labels, wheels)):
        left = x + width * (.25 + .5 * (i % 2)) - tile_w / 2
        right = left + tile_w
        top = y + (i // 2) * row_h + label_h
        bottom = top + body_h
        shell = (left + bevel, top, right - bevel, top, right, top + bevel, right, bottom - bevel,
                 right - bevel, bottom, left + bevel, bottom, left, bottom - bevel, left, top + bevel)
        wear = wheel.get("wear") if wheel.get("wear_known", True) else None
        remaining = min(1.0, max(0.0, wear)) if wear is not None and math.isfinite(wear) else None
        pct = round(remaining * 100) if remaining is not None else None
        color = ("#64748b" if pct is None else "#2ee26d" if pct >= 60 else "#ffc107" if pct >= 30 else "#ff5249")
        level = bottom - body_h * (remaining or 0)
        canvas.create_polygon(*shell, fill="#19222e", outline="")
        if level < bottom:
            edges = [level, *(yy for yy in (top + bevel, bottom - bevel) if level < yy), bottom]
            sides = [(yy, max(0, top + bevel - yy, yy - bottom + bevel)) for yy in edges]
            band = [(left + inset, yy) for yy, inset in sides] + [(right - inset, yy) for yy, inset in reversed(sides)]
            canvas.create_polygon(*[v for point in band for v in point], fill=color, outline="")
        canvas.create_polygon(*shell, fill="", outline=color, width=1)
        for zone in (1, 2):
            xx = left + zone * tile_w / 3
            canvas.create_line(xx, top + 1, xx, bottom - 1, fill="#131b25", width=1)
        canvas.create_text(left + 2, top - label_h / 2, text=label, fill=text_color, font=font, anchor="w")
        canvas.create_text(right - 2, top - label_h / 2, text=f"{pct}%" if pct is not None else "—",
                           fill=color, font=font, anchor="e")
        temps = wheel.get("temps") or (None, None, None)
        for zone, temperature in enumerate(temps):
            cx, cy = left + (zone + .5) * tile_w / 3, (top + bottom) / 2
            half_w = tile_w * .135
            half_h = min(body_h * .23, tile_w * .15)
            canvas.create_rectangle(cx - half_w, cy - half_h, cx + half_w, cy + half_h, fill="#101620", outline="")
            value = f"{temperature:.0f}°" if temperature is not None and math.isfinite(temperature) else "—"
            canvas.create_text(cx, cy, text=value, fill="#f3f6fa", font=font)

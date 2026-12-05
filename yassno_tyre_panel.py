"""Общий рисунок шин для оверлея и предпросмотра."""

import math


PREVIEW_SIZE = (278, 296)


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

"""Visual treatment for draggable overlay windows, shared by racing sims and ETS2."""
import tkinter as tk

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:
    Image = None

MOVE_BLUE = "#70b5f7"
MOVE_ACTIVE = "#244e78"
MOVE_DONE = "#3e83c8"


def draw_move_cover(canvas, locked, width, height, radius, grip, on_close=None):
    """Place a translucent blue layer above the window contents in move mode."""
    if locked:
        if canvas.find_withtag("mv"):
            tk.Canvas.delete(canvas, "mv")
        canvas._mv_photo = None
        canvas._mv_size = None
        return
    if width < 1 or height < 1:
        return
    size = (width, height, radius)
    if canvas.find_withtag("mv") and getattr(canvas, "_mv_size", None) == size:
        tk.Canvas.tag_raise(canvas, "mv")
        return
    tk.Canvas.delete(canvas, "mv")

    # These are screen-pixel coordinates, independent of canvas scaling and frame retention.
    def create(kind, coords, **options):
        return tk.Canvas._create(canvas, kind, coords, options)

    if Image is not None:
        if getattr(canvas, "_mv_size", None) != size or getattr(canvas, "_mv_photo", None) is None:
            overlay = Image.new("RGBA", (width, height))
            ImageDraw.Draw(overlay).rounded_rectangle((0, 0, width - 1, height - 1), radius=max(0, radius),
                                                     fill=(113, 181, 247, 66))
            canvas._mv_photo = ImageTk.PhotoImage(overlay, master=canvas)
        create("image", (0, 0), image=canvas._mv_photo, anchor="nw", tags=("mv", "mv_tint"))
    else:
        create("rectangle", (0, 0, width, height), fill=MOVE_BLUE, outline="", stipple="gray25", tags=("mv", "mv_tint"))
    canvas._mv_size = size

    x, y = width - 29, 7
    create("rectangle", (x, y, x + 22, y + 22), fill="#b3261e", outline="#ffffff", width=1, tags=("mv", "mvx"))
    create("line", (x + 6, y + 6, x + 16, y + 16), fill="#ffffff", width=2, tags=("mv", "mvx"))
    create("line", (x + 16, y + 6, x + 6, y + 16), fill="#ffffff", width=2, tags=("mv", "mvx"))
    if on_close is not None:
        canvas.tag_bind("mvx", "<Button-1>", lambda event: on_close())
    g = min(grip, max(2, width // 3), max(2, height // 3))
    for ax, ay, dx, dy in ((width - 2, height - 2, -1, -1), (2, height - 2, 1, -1), (2, 2, 1, 1)):
        create("polygon", (ax, ay + dy * g, ax, ay, ax + dx * g, ay), fill=MOVE_BLUE, outline="", tags="mv")
    tk.Canvas.tag_raise(canvas, "mv")

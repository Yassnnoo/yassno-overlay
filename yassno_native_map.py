"""Передача команд карты отдельному нативному окну Windows."""

import ctypes
import hashlib
import os
import struct
import subprocess
import threading
import time


_KINDS = {"create_line": 1, "create_polygon": 2, "create_rectangle": 3, "create_oval": 4}


def _color(value, alpha=255):
    return (alpha << 24) | int(value[1:], 16) if value else 0


def _runtime_binary(path):
    """Запускаем копию, чтобы Windows не блокировала файл обновления лаунчера."""
    with open(path, "rb") as f:
        body = f.read()
    folder = os.path.join(os.path.dirname(path), "cache", "native-map")
    os.makedirs(folder, exist_ok=True)
    name = "renderer-" + hashlib.sha256(body).hexdigest()[:16] + ".exe"
    target = os.path.join(folder, name)
    if not os.path.isfile(target):
        tmp = target + ".new"
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, target)
    for candidate in os.listdir(folder):
        if candidate != name and candidate.startswith("renderer-") and candidate.endswith(".exe"):
            try:
                os.remove(os.path.join(folder, candidate))
            except OSError:
                pass
    return target


class NativeMap:
    def __init__(self, path):
        dpi = ctypes.windll.user32.GetThreadDpiAwarenessContext
        dpi.restype = ctypes.c_void_p
        awareness = ctypes.windll.user32.GetAwarenessFromDpiAwarenessContext
        awareness.argtypes = [ctypes.c_void_p]
        self.proc = subprocess.Popen([_runtime_binary(path), str(awareness(dpi()))], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, bufsize=-1,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        self.ready = False
        self.last_frame = 0.0
        self.hidden = True
        self.pending = None
        self.wait = threading.Condition()
        self.static = None
        self.layer_id = 0
        self.fonts = {}
        self.closed = False
        threading.Thread(target=self._send, daemon=True).start()
        threading.Thread(target=self._ready, daemon=True).start()

    def _ready(self):
        try:
            with self.proc.stdout as pipe:
                while pipe.read(4) == b"YMAP":
                    self.last_frame = time.monotonic()
                    self.ready = True
        except (OSError, ValueError):
            pass

    def alive(self):
        return not self.closed and self.proc.poll() is None

    def close(self):
        if self.closed:
            return
        with self.wait:
            self.closed = True
            self.wait.notify()
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
        except OSError:
            pass

    def encode(self, ops, background=None, alpha=255):
        result = bytearray()
        for name, args, cfg in ops:
            if name == "create_text":
                label = str(cfg.get("text", "")).encode("utf-16-le")
                if not label:
                    continue
                font = cfg["font"]
                key = str(font)
                px = self.fonts.get(key)
                if px is None:
                    px = font.metrics("linespace") * .8
                    if len(self.fonts) >= 64:
                        self.fonts.clear()
                    self.fonts[key] = px
                anchor = {"w": 1, "e": 2, "nw": 3}.get(cfg.get("anchor"), 0)
                result.extend(struct.pack("<BIfffBH", 5, _color(cfg["fill"]), *args, px, anchor, len(label) // 2))
                result.extend(label)
                continue
            kind = _KINDS.get(name)
            if kind is None:
                continue
            coords = args[0] if len(args) == 1 else args
            fill = cfg.get("fill")
            packed = _color(fill, alpha if fill == background else 255)
            result.extend(struct.pack("<BIIfH", kind, packed, _color(cfg.get("outline")),
                                      cfg.get("width", 1), len(coords)))
            result.extend(struct.pack(f"<{len(coords)}f", *coords))
        return bytes(result)

    def submit(self, xy, side, opacity, static, dynamic, background, bg_alpha):
        self.hidden = False
        key = (static, background, bg_alpha)
        if key != self.static:
            self.static = key
            self.layer_id += 1
            self.layer = self.encode(static.ops, background, bg_alpha)
        frame = self.encode(dynamic.ops)
        self._queue((self.layer_id, xy, side, opacity, self.layer, frame))

    def hide(self):
        if not self.hidden:
            self.hidden = True
            self._queue((0, (0, 0), 0, 0, b"", b""))

    def _queue(self, item):
        with self.wait:
            self.pending = item
            self.wait.notify()

    def _send(self):
        last_layer = 0
        try:
            with self.proc.stdin as pipe:
                while True:
                    with self.wait:
                        self.wait.wait_for(lambda: self.closed or self.pending is not None)
                        if self.closed:
                            return
                        layer_id, (x, y), side, opacity, layer, frame = self.pending
                        self.pending = None
                    if not side or layer_id == last_layer:
                        layer = b""
                    if side:
                        last_layer = layer_id
                    pipe.write(struct.pack("<iiIBII", x, y, side, opacity, len(layer), len(frame)))
                    pipe.write(layer)
                    pipe.write(frame)
                    pipe.flush()
        except (OSError, ValueError):
            pass

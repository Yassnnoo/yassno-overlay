"""Передача команд рисования отдельному нативному окну Windows."""

import base64
import ctypes
import hashlib
import json
import os
import struct
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import Future
from tempfile import NamedTemporaryFile


_KINDS = {"create_line": 1, "create_polygon": 2, "create_rectangle": 3, "create_oval": 4}
RENDERER_FILE = "yassno-map-rust.exe"
_RENDERER_URL = ("https://api.github.com/repos/Yassnnoo/yassno-overlay/git/blobs/"
                 "f380b2dff389839b6c1e96a80c5f498eba32c39f")
_RENDERER_SHA256 = "ac44a3841d1b52159064c019a8dc5a60ccc6269e3145a46a0541b8dba8f7ebcd"


def install_renderer(path):
    """Проверяет или доставляет рендерер в фоне после обновления со старой версии."""
    future = Future()

    def install():
        tmp = None
        try:
            try:
                with open(path, "rb") as file:
                    installed = file.read(2_000_001)
            except FileNotFoundError:
                installed = b""
            if hashlib.sha256(installed).hexdigest() == _RENDERER_SHA256:
                future.set_result(None)
                return
            request = urllib.request.Request(_RENDERER_URL, headers={"User-Agent": "yassno-overlay"})
            with urllib.request.urlopen(request, timeout=12) as response:
                payload = json.loads(response.read(3_000_001))
            body = base64.b64decode(payload["content"])
            if hashlib.sha256(body).hexdigest() != _RENDERER_SHA256:
                raise OSError("проверка скачанного Rust-рендерера не прошла")
            with NamedTemporaryFile(dir=os.path.dirname(path), delete=False) as file:
                tmp = file.name
                file.write(body)
            os.replace(tmp, path)
            tmp = None
            future.set_result(None)
        except Exception as error:
            future.set_exception(OSError(f"не удалось подготовить Rust-рендерер: {error}"))
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    threading.Thread(target=install, daemon=True).start()
    return future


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
        self.pending = {}
        self.wait = threading.Condition()
        self.static = None
        self.layer_id = 0
        self.fonts = {}
        self.panel_frames = {}
        self.closed = False
        threading.Thread(target=self._send, daemon=True).start()
        threading.Thread(target=self._ready, daemon=True).start()

    def _ready(self):
        try:
            with self.proc.stdout as pipe:
                while ack := pipe.read(4):
                    if ack == b"YMAP":
                        self.last_frame = time.monotonic()
                        self.ready = True
                    elif len(ack) == 4 and ack[:2] == b"YP":
                        self.panel_frames[ack[2]] = time.monotonic()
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

    def encode(self, ops, background=None, alpha=255, strict=False):
        result = bytearray()
        for name, args, cfg in ops:
            if name == "create_text":
                label = str(cfg.get("text", "")).encode("utf-16-le")
                if not label:
                    continue
                font = cfg["font"]
                key = str(font)
                cached = self.fonts.get(key)
                if cached is None:
                    px = font.metrics("linespace") * .8
                    family = font.actual("family").encode("utf-16-le")
                    weight = int(font.actual("weight") == "bold")
                    if len(self.fonts) >= 64:
                        self.fonts.clear()
                    cached = self.fonts[key] = (px, family, weight)
                px, family, weight = cached
                anchor = {"w": 1, "e": 2, "nw": 3}.get(cfg.get("anchor"), 0)
                if strict:
                    result.extend(struct.pack("<BIfffBBBH", 6, _color(cfg["fill"]), *args, px, anchor, weight,
                                              len(family) // 2, len(label) // 2))
                    result.extend(family)
                else:
                    result.extend(struct.pack("<BIfffBH", 5, _color(cfg["fill"]), *args, px, anchor, len(label) // 2))
                result.extend(label)
                continue
            if name == "create_graph":
                x0,x1,bottom,height,rate,t0,hist = args
                result.extend(struct.pack("<B4I5fH",10,*map(_color,cfg["colors"]),x0,x1,bottom,height,rate,len(hist)))
                sample = struct.Struct("<4f?").pack
                result.extend(b"".join(sample(t-t0,gas,brake,clutch,active) for t,gas,brake,clutch,active,_ in hist))
                continue
            if name == "create_sprite":
                x,y,w,h,angle,pixels = args
                if len(pixels)!=w*h*4:
                    raise ValueError("Размер текстуры")
                result.extend(struct.pack("<BIffHHf",9,0,x,y,w,h,angle))
                result.extend(pixels)
                continue
            if name == "create_glow":
                x,y,color,mx,my = args
                result.extend(struct.pack("<BIffHHf",11,_color(color),x,y,len(mx),len(my),0))
                result.extend(mx)
                result.extend(my)
                continue
            kind = _KINDS.get(name)
            if name == "create_arc" and cfg.get("style")=="arc":
                kind = 7
                args = (*args,cfg["start"],cfg["extent"])
            elif kind == 1 and cfg.get("dash")==(3,4):
                kind = 8
            if kind is None:
                if strict:
                    raise ValueError(f"команда {name} ещё не поддерживается")
                continue
            coords = args[0] if len(args) == 1 else args
            fill = cfg.get("fill")
            is_background = fill in background if isinstance(background, tuple) else fill == background
            packed = _color(fill, alpha if is_background else 255)
            edge = cfg.get("outline")
            if isinstance(background, tuple) and alpha == 0 and edge in background:
                edge = None
            result.extend(struct.pack("<BIIfH", kind, packed, _color(edge),
                                      cfg.get("width", 1), len(coords)))
            result.extend(struct.pack(f"<{len(coords)}f", *coords))
        return bytes(result)

    def submit(self, xy, size, opacity, static, dynamic, background, bg_alpha):
        self.hidden = False
        key = (static, background, bg_alpha)
        if key != self.static:
            self.static = key
            self.layer_id += 1
            self.layer = self.encode(static.ops, background, bg_alpha)
        frame = self.encode(dynamic.ops)
        self._queue((self.layer_id, xy, size, opacity, self.layer, frame))

    def submit_panel(self, channel, xy, size, opacity, commands, background, bg_alpha):
        width, height = size
        packed = width | (height << 16) | (channel << 27)
        frame = self.encode(commands.ops, background, bg_alpha, strict=True)
        if getattr(commands,"scale",None):
            frame = struct.pack("<Bff",12,*commands.scale)+frame
        if len(frame)>1_000_000:
            raise ValueError("Кадр панели слишком большой")
        self._queue((0, xy, packed, opacity, b"", frame))

    def hide_panel(self, channel):
        self.panel_frames.pop(channel, None)
        self._queue((0, (0, 0), channel << 27, 0, b"", b""))

    def hide(self):
        if not self.hidden:
            self.hidden = True
            self._queue((0, (0, 0), 0, 0, b"", b""))

    def _queue(self, item):
        with self.wait:
            self.pending[item[2] >> 27] = item
            self.wait.notify()

    def _send(self):
        last_layer = 0
        try:
            with self.proc.stdin as pipe:
                while True:
                    with self.wait:
                        self.wait.wait_for(lambda: self.closed or self.pending)
                        if self.closed:
                            return
                        channel = next(iter(self.pending))
                        layer_id, (x, y), side, opacity, layer, frame = self.pending.pop(channel)
                    if channel == 0:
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

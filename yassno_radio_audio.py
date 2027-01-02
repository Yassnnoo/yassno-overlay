"""Small offline audio backend for Windows. All decoding, effects and output run off Tk."""
from array import array
from functools import lru_cache
import ctypes as ct
import math
import os
from pathlib import Path
import threading
import time
import uuid
import wave

Ptr = ct.c_void_p
DWord = ct.c_uint32
Ref = ct.byref


class Caps(ct.Structure):
    _fields_ = [("manufacturer", ct.c_ushort), ("product", ct.c_ushort), ("ver", DWord),
                ("name", ct.c_wchar*32), ("formats", DWord), ("channels",ct.c_ushort),
                ("pad", ct.c_ushort), ("support",DWord)]


class Format(ct.Structure):
    _fields_ = [("tag",ct.c_uint16), ("channels",ct.c_uint16), ("rate",DWord),
                ("size",DWord), ("align",ct.c_uint16), ("bits",ct.c_uint16), ("extra",ct.c_uint16)]


class Header(ct.Structure):
    _fields_ = [("data",Ptr), ("size",DWord), ("recorded",DWord), ("user",Ptr),
                ("flags",DWord), ("loops",DWord), ("next",Ptr), ("reserved",Ptr)]


def outputs():
    names = []
    if os.name == "nt":
        api = ct.windll.winmm
        for index in range(api.waveOutGetNumDevs()):
            caps = Caps()
            if api.waveOutGetDevCapsW(index, Ref(caps), ct.sizeof(caps)) == 0:
                names.append((index, caps.name))
    return names


def check_clip(file):
    if not file.is_file() or file.stat().st_size > 24 * 1024**2:
        raise ValueError("Файл отсутствует или больше 24 МБ")
    with file.open("rb") as stream:
        header = stream.read(16)
    if file.suffix.lower() == ".wav":
        if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            raise ValueError("Некорректный WAV")
        try:
            with wave.open(str(file), "rb") as wav:
                if wav.getnframes() <= 0 or wav.getnframes() > 60 * wav.getframerate():
                    raise ValueError("Длина фразы вне диапазона")
        except (wave.Error, EOFError):
            pass  # Windows Media Foundation can also handle non-PCM WAV files.
    elif file.suffix.lower() != ".mp3" or not (header.startswith(b"ID3") or
            len(header) > 2 and header[0] == 255 and header[1] & 0xe0 == 0xe0):
        raise ValueError("Некорректный MP3")


def _call(obj, slot, *args):
    """Call a method of a Media Foundation interface; slot is its zero-based COM index."""
    address = ct.cast(obj, ct.POINTER(ct.POINTER(Ptr)))[0][slot]
    fn = ct.WINFUNCTYPE(ct.c_long, Ptr, *(type(v) for v in args))(address)
    result = fn(obj, *args)
    if result < 0:
        raise OSError("Media Foundation 0x%08x" % (result & 0xffffffff))


def _drop(p):
    if p.value:
        base = ct.cast(p, ct.POINTER(ct.POINTER(Ptr)))
        ct.WINFUNCTYPE(ct.c_ulong,Ptr)(base[0][2])(p)


def _guid(text):
    return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _mf_pcm(path, cancel):
    """Use the Windows MP3 decoder. Read a single local file, never a URL from a manifest."""
    mf = ct.windll.mfplat
    reader, media, decoded = Ptr(), Ptr(), Ptr()
    stream = DWord(0xfffffffd)  # MF_SOURCE_READER_FIRST_AUDIO_STREAM
    co = ct.windll.ole32
    init = co.CoInitializeEx(None, 0)
    if mf.MFStartup(0x20070, 0) < 0:
        if init >= 0:
            co.CoUninitialize()
        raise OSError("Media Foundation unavailable")
    try:
        # Handles are confined to this worker thread.
        if ct.windll.mfreadwrite.MFCreateSourceReaderFromURL(str(path), None, Ref(reader)) < 0:
            raise OSError("Не удалось открыть аудиофайл")
        if mf.MFCreateMediaType(Ref(media)) < 0:
            raise OSError("Нет декодера аудио")
        # IMFAttributes::SetGUID: MF_MT_MAJOR_TYPE/Audio, MF_MT_SUBTYPE/PCM.
        for key, value in (("48eba18e-f8c9-4687-bf11-0a74c9f96a8f", "73647561-0000-0010-8000-00aa00389b71"),
                           ("f7e34c9a-42e8-4714-b74b-cb29d72c35e5", "00000001-0000-0010-8000-00aa00389b71")):
            k, val = _guid(key), _guid(value)
            _call(media,24,Ptr(ct.addressof(k)),Ptr(ct.addressof(val)))
        _call(reader,7,stream,Ptr(),media)
        _call(reader,6,stream,ct.pointer(decoded))
        descriptor, size = Ptr(), DWord()
        if mf.MFCreateWaveFormatExFromMFMediaType(decoded, Ref(descriptor), Ref(size), 0) < 0:
            raise OSError("Неподдерживаемый тип звука")
        try:
            fmt = Format.from_buffer_copy(ct.string_at(descriptor, ct.sizeof(Format)))
        finally:
            co.CoTaskMemFree(descriptor)
        if fmt.bits != 16:
            raise ValueError("Нужен звук 16 бит")
        chunks = bytearray()
        while not cancel.is_set():
            sample, flags = Ptr(), DWord()
            _call(reader,9,stream,DWord(0),Ptr(),ct.pointer(flags),Ptr(),ct.pointer(sample))
            if sample.value:
                buff = Ptr()
                try:
                    _call(sample,41,ct.pointer(buff))
                    data, size = Ptr(), DWord()
                    _call(buff,3,ct.pointer(data),Ptr(),ct.pointer(size))
                    try:
                        if size.value > 2_000_000 or len(chunks) + size.value > 16_000_000:
                            raise ValueError("Слишком длинная запись")
                        chunks.extend(ct.string_at(data, size.value))
                    finally:
                        _call(buff,4)
                finally:
                    _drop(buff)
                    _drop(sample)
            if flags.value & 2:
                break
        return chunks, fmt.channels, fmt.rate
    finally:
        for obj in (decoded, media, reader):
            _drop(obj)
        mf.MFShutdown()
        if init >= 0:
            co.CoUninitialize()


def decode(path, cancel):
    check_clip(path)
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path),"rb") as w:
                if w.getsampwidth() == 2:
                    return w.readframes(w.getnframes()), w.getnchannels(), w.getframerate()
        except (wave.Error, EOFError):
            pass
    return _mf_pcm(path, cancel)


def prepare(raw, rate, volume, radio, cancel, strength=65, channels=1):
    """Signed PCM16. A band-limited dry voice can have a mild radio tone."""
    if not radio and volume == 100:
        return raw
    samples = array("h", raw)
    gain = max(0., min(1., volume / 100))
    high = 1 - math.exp(-2*math.pi*310/rate)
    low = 1 - math.exp(-2*math.pi*3400/rate)
    mix = max(0., min(1., strength / 100))
    avg, speech = [0.] * channels, [0.] * channels
    for i, val in enumerate(samples):
        if i % 8192 == 0 and cancel.is_set():
            return b""
        if radio:
            k = i % channels
            avg[k] += high * (val-avg[k])
            speech[k] += low * (val-avg[k]-speech[k])
            filtered = min(26500., max(-26500., speech[k]*1.1))
            val += mix * (filtered-val)
        samples[i] = round(val*gain)
    return samples.tobytes()


@lru_cache(maxsize=192)
def word_pcm(path):
    raw, channels, hz = decode(path,threading.Event())
    if not raw or channels!=1 or hz!=24000 or len(raw)>240000:
        raise ValueError("Неверный формат фрагмента")
    samples = array("h",raw)
    # Windows MP3 decoding may leave encoder delay and padding.
    active = [i for i in range(0,len(samples),120) if max(map(abs,samples[i:i+120]))>175]
    if not active:
        raise ValueError("Пустой фрагмент")
    samples = samples[max(0,active[0]-180):active[-1]+300]
    # Fade only the edges, including when MP3 padding is absent.
    for i in range(min(96,len(samples)//2)):
        samples[i] = round(samples[i]*i/96)
        samples[-1-i] = round(samples[-1-i]*i/96)
    return samples.tobytes()


def compose(folder, words, cancel):
    if not words or len(words)>28:
        return b""
    pieces = [bytes(1440)]
    for key in words:
        if cancel.is_set():
            return b""
        if key=="|":
            pieces.append(bytes(7200))
        elif key.isascii() and key.isalnum():
            pause = 3600 if key in ("front","ahead","rear","rear2") else 120
            pieces.extend((word_pcm(folder/(key+".mp3")),bytes(pause)))
        else:
            raise ValueError("Неверный фрагмент")
    # One short squelch at each end of the transmission, not on each digit.
    import random
    noise = random.Random(415)
    burst = array("h",(noise.randrange(-1800,1801) for _ in range(720))).tobytes()
    return burst+b"".join(pieces)+bytes(960)+burst+bytes(960)


@lru_cache(maxsize=15)
def address_pcm(pack, name):
    import base64, json, tempfile
    clips = json.loads(Path(__file__).with_name("radio_names.txt").read_bytes())
    with tempfile.TemporaryDirectory(prefix="yassno-radio-") as tmp:
        path = Path(tmp) / "address.mp3"
        path.write_bytes(base64.b64decode(clips[pack + "-" + name], validate=True))
        return word_pcm(path) + bytes(3360)


def with_address(raw, cfg, hz, channels):
    if cfg.get("_address") and (hz, channels) == (24000, 1):
        try:
            name = address_pcm(cfg["radio_pack"], cfg["_address"])
            # Stock clips begin with a short radio click and a quiet gap.
            # Insert only in silence, never split a word on a fixed timestamp.
            samples = array("h", raw[:7680])
            for i in range(1200, len(samples)-479, 120):
                if max(map(abs, samples[i:i+480])) < 400:
                    cut = 2*(i+240)
                    return raw[:cut] + name + raw[cut:]
            return name + raw
        except (OSError, ValueError, KeyError, RuntimeError):
            pass  # An optional greeting must never suppress the message.
    return raw


def listen(path, cfg, cancel, processed=False, started=None):
    if not path or cancel.is_set():
        return
    raw, channels, hz = decode(path, cancel)
    if not raw or cancel.is_set():
        return
    if not (1 <= channels <= 2 and 8000 <= hz <= 96000 and len(raw) <= 120*hz*channels):
        raise ValueError("Неподдерживаемый формат звука")
    raw = with_address(raw, cfg, hz, channels)
    pcm = prepare(raw, hz, cfg.get("radio_volume", 80), cfg.get("radio_fx") and not processed,
                  cancel, cfg.get("radio_strength",65), channels)
    if cancel.is_set() or not pcm:
        return
    play_pcm(pcm, hz, channels, cfg.get("radio_device",""), cancel, started)


def play_pcm(data, rate, channels, device, cancel, started=None):
    api = ct.windll.winmm
    handle = Ptr()
    index = next((idx for idx, title in outputs() if title == device), -1)
    fmt = Format(1, channels, rate, rate*channels*2, channels*2, 16, 0)
    if api.waveOutOpen(Ref(handle), index, Ref(fmt), 0, 0, 0):
        raise OSError("Не удалось открыть устройство вывода")
    try:
        payload = ct.create_string_buffer(bytes(data))
        header = Header(ct.addressof(payload),len(data))
        args = handle, Ref(header), ct.sizeof(header)
        if api.waveOutPrepareHeader(*args):
            raise OSError("Ошибка настройки звука")
        try:
            if api.waveOutWrite(*args):
                raise OSError("Ошибка вывода звука")
            if started:
                started()
            while not header.flags & 1:
                if cancel.wait(.025):
                    api.waveOutReset(handle)
                    break
        finally:
            api.waveOutUnprepareHeader(*args)
    finally:
        api.waveOutClose(handle)

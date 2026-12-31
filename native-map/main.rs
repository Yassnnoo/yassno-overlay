#![windows_subsystem = "windows"]

use std::collections::HashMap;
use std::ffi::c_void;
use std::io::{self, Read, Write};
use std::ptr::null_mut;
use std::sync::mpsc::{self, RecvTimeoutError};
use std::time::{Duration, Instant};

type Handle = *mut c_void;

#[repr(C)]
struct Point {
    x: i32,
    y: i32,
}

#[repr(C)]
struct PointF {
    x: f32,
    y: f32,
}

#[repr(C)]
struct RectF {
    x: f32,
    y: f32,
    w: f32,
    h: f32,
}

#[repr(C)]
struct BitmapInfo {
    size: u32,
    width: i32,
    height: i32,
    planes: u16,
    bits: u16,
    compression: u32,
    pixels_size: u32,
    x_ppm: i32,
    y_ppm: i32,
    colors: u32,
    important: u32,
}

#[repr(C)]
struct Message {
    window: Handle,
    message: u32,
    wparam: usize,
    lparam: isize,
    time: u32,
    point: Point,
    private: u32,
}

#[repr(C)]
struct Blend {
    operation: u8,
    flags: u8,
    opacity: u8,
    format: u8,
}

#[repr(C)]
struct GdiplusInput {
    version: u32,
    debug_callback: Handle,
    suppress_background_thread: i32,
    suppress_external_codecs: i32,
}

#[link(name = "user32")]
extern "system" {
    fn CreateWindowExW(ex: u32, class: *const u16, title: *const u16, style: u32, x: i32, y: i32,
                       w: i32, h: i32, parent: Handle, menu: Handle, module: Handle, data: Handle) -> Handle;
    fn DestroyWindow(window: Handle) -> i32;
    fn ShowWindow(window: Handle, command: i32) -> i32;
    fn SetProcessDpiAwarenessContext(context: isize) -> i32;
    fn PeekMessageW(msg: *mut Message, window: Handle, lo: u32, hi: u32, remove: u32) -> i32;
    fn DispatchMessageW(msg: *const Message) -> isize;
    fn UpdateLayeredWindow(window: Handle, dst: Handle, pos: *const Point, size: *const Point, src: Handle,
                           origin: *const Point, key: u32, blend: *const Blend, flags: u32) -> i32;
}

#[link(name = "gdi32")]
extern "system" {
    fn CreateCompatibleDC(dc: Handle) -> Handle;
    fn DeleteDC(dc: Handle) -> i32;
    fn CreateDIBSection(dc: Handle, info: *const BitmapInfo, usage: u32, bits: *mut *mut u8,
                        section: Handle, offset: u32) -> Handle;
    fn SelectObject(dc: Handle, object: Handle) -> Handle;
    fn DeleteObject(object: Handle) -> i32;
}

#[link(name = "gdiplus")]
extern "system" {
    fn GdiplusStartup(token: *mut usize, input: *const GdiplusInput, output: Handle) -> i32;
    fn GdiplusShutdown(token: usize);
    fn GdipCreateBitmapFromScan0(w: i32, h: i32, stride: i32, format: i32, bits: *mut u8, image: *mut Handle) -> i32;
    fn GdipGetImageGraphicsContext(image: Handle, graphics: *mut Handle) -> i32;
    fn GdipDeleteGraphics(graphics: Handle) -> i32;
    fn GdipDisposeImage(image: Handle) -> i32;
    fn GdipSetSmoothingMode(graphics: Handle, mode: i32) -> i32;
    fn GdipSetTextRenderingHint(graphics: Handle, mode: i32) -> i32;
    fn GdipFlush(graphics: Handle, intention: i32) -> i32;
    fn GdipCreateSolidFill(color: u32, brush: *mut Handle) -> i32;
    fn GdipDeleteBrush(brush: Handle) -> i32;
    fn GdipCreatePen1(color: u32, width: f32, unit: i32, pen: *mut Handle) -> i32;
    fn GdipSetPenStartCap(pen: Handle, cap: i32) -> i32;
    fn GdipSetPenEndCap(pen: Handle, cap: i32) -> i32;
    fn GdipSetPenLineJoin(pen: Handle, join: i32) -> i32;
    fn GdipDeletePen(pen: Handle) -> i32;
    fn GdipDrawArc(g: Handle, pen: Handle, x:f32, y:f32, w:f32, h:f32, start:f32, extent:f32) -> i32;
    fn GdipSetPenDashArray(pen: Handle, dash: *const f32, count:i32) -> i32;
    fn GdipDrawImagePoints(g:Handle, image:Handle, pts:*const PointF, count:i32) -> i32;
    fn GdipDrawLines(graphics: Handle, pen: Handle, pts: *const PointF, count: i32) -> i32;
    fn GdipDrawPolygon(graphics: Handle, pen: Handle, pts: *const PointF, count: i32) -> i32;
    fn GdipFillPolygon(graphics: Handle, brush: Handle, pts: *const PointF, count: i32, mode: i32) -> i32;
    fn GdipDrawRectangle(graphics: Handle, pen: Handle, x: f32, y: f32, w: f32, h: f32) -> i32;
    fn GdipFillRectangle(graphics: Handle, brush: Handle, x: f32, y: f32, w: f32, h: f32) -> i32;
    fn GdipDrawEllipse(graphics: Handle, pen: Handle, x: f32, y: f32, w: f32, h: f32) -> i32;
    fn GdipFillEllipse(graphics: Handle, brush: Handle, x: f32, y: f32, w: f32, h: f32) -> i32;
    fn GdipCreateFontFamilyFromName(name: *const u16, collection: Handle, family: *mut Handle) -> i32;
    fn GdipDeleteFontFamily(family: Handle) -> i32;
    fn GdipCreateFont(family: Handle, size: f32, style: i32, unit: i32, font: *mut Handle) -> i32;
    fn GdipDeleteFont(font: Handle) -> i32;
    fn GdipCreateStringFormat(flags: i32, language: u16, format: *mut Handle) -> i32;
    fn GdipSetStringFormatAlign(format: Handle, alignment: i32) -> i32;
    fn GdipSetStringFormatLineAlign(format: Handle, alignment: i32) -> i32;
    fn GdipDeleteStringFormat(format: Handle) -> i32;
    fn GdipDrawString(graphics: Handle, text: *const u16, count: i32, font: Handle, rect: *const RectF,
                      format: Handle, brush: Handle) -> i32;
}

const PIXEL: i32 = 2;
const PARGB: i32 = 0xE200B;
const WM_QUIT: u32 = 0x0012;
const LAYERED_TOPMOST_CLICK_THROUGH: u32 = 0x0808_00A8; // no activate, layered, tool window, click-through, topmost
const WS_POPUP: u32 = 0x8000_0000;

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

struct Surface {
    dc: Handle,
    bitmap: Handle,
    previous: Handle,
    image: Handle,
    graphics: Handle,
    bits: *mut u8,
    width: i32,
    height: i32,
    static_pixels: Vec<u8>,
}

impl Surface {
    fn new(width: i32, height: i32) -> Option<Self> {
        let mut s = Self {
            dc: null_mut(), bitmap: null_mut(), previous: null_mut(), image: null_mut(),
            graphics: null_mut(), bits: null_mut(), width, height, static_pixels: vec![0; (width * height * 4) as usize],
        };
        let info = BitmapInfo {
            size: std::mem::size_of::<BitmapInfo>() as u32, width, height: -height,
            planes: 1, bits: 32, compression: 0, pixels_size: 0, x_ppm: 0, y_ppm: 0, colors: 0, important: 0,
        };
        unsafe {
            s.dc = CreateCompatibleDC(null_mut());
            if s.dc.is_null() { return None; }
            s.bitmap = CreateDIBSection(s.dc, &info, 0, &mut s.bits, null_mut(), 0);
            if s.bitmap.is_null() || s.bits.is_null() { return None; }
            s.previous = SelectObject(s.dc, s.bitmap);
            if s.previous.is_null() || s.previous as isize == -1 { return None; }
            if GdipCreateBitmapFromScan0(width, height, width * 4, PARGB, s.bits, &mut s.image) != 0
                || GdipGetImageGraphicsContext(s.image, &mut s.graphics) != 0 {
                return None;
            }
            GdipSetSmoothingMode(s.graphics, 4);
            GdipSetTextRenderingHint(s.graphics, 3);
        }
        Some(s)
    }

    fn render(&mut self, painter: &mut Painter, layer: &[u8], frame: &[u8]) -> Option<()> {
        unsafe {
            let n = self.static_pixels.len();
            if !layer.is_empty() {
                self.bits.write_bytes(0, n);
                painter.draw(self.graphics, layer)?;
                GdipFlush(self.graphics, 1);
                self.bits.copy_to_nonoverlapping(self.static_pixels.as_mut_ptr(), n);
            } else {
                self.static_pixels.as_ptr().copy_to_nonoverlapping(self.bits, n);
            }
            painter.draw(self.graphics, frame)?;
            GdipFlush(self.graphics, 1);
        }
        Some(())
    }
}

impl Drop for Surface {
    fn drop(&mut self) {
        unsafe {
            if !self.graphics.is_null() { GdipDeleteGraphics(self.graphics); }
            if !self.image.is_null() { GdipDisposeImage(self.image); }
            if !self.previous.is_null() && self.previous as isize != -1 { SelectObject(self.dc, self.previous); }
            if !self.bitmap.is_null() { DeleteObject(self.bitmap); }
            if !self.dc.is_null() { DeleteDC(self.dc); }
        }
    }
}

struct Painter {
    fonts: HashMap<(Vec<u16>, u32, u8), Handle>,
    family: Handle,
    layout: Handle,
}

impl Painter {
    fn new() -> Option<Self> {
        let mut p = Self { fonts: HashMap::new(), family: null_mut(), layout: null_mut() };
        unsafe {
            if GdipCreateFontFamilyFromName(wide("Segoe UI").as_ptr(), null_mut(), &mut p.family) != 0
                || GdipCreateStringFormat(0x1000, 0, &mut p.layout) != 0 {
                return None;
            }
        }
        Some(p)
    }

    fn draw(&mut self, graphics: Handle, mut data: &[u8]) -> Option<()> {
        // Tk canvas.scale moves text and sprite centres without distorting the glyphs or wheel.
        let (mut sx,mut sy) = (1.0,1.0);
        while !data.is_empty() {
            let kind = data.read_u8()?;
            if kind==12 {
                sx = data.read_f32()?;
                sy = data.read_f32()?;
                if !(0.4..=6.0).contains(&sx) || !(0.4..=6.0).contains(&sy) { return None; }
                continue;
            }
            let fill = data.read_u32()?;
            if kind == 9 || kind == 11 {
                let x = data.read_f32()?;
                let y = data.read_f32()?;
                let w = data.read_u16()? as usize;
                let h = data.read_u16()? as usize;
                if w == 0 || h == 0 || w > 2400 || h > 1800 { return None; }
                let angle = data.read_f32()?.to_radians();
                let mut pixels = if kind == 9 {
                    data.take_bytes(w*h*4)?.to_vec()
                } else {
                    let mx = data.take_bytes(w)?.to_vec();
                    let my = data.take_bytes(h)?;
                    let mut pixels = Vec::with_capacity(w*h*4);
                    for &a in my {
                        for &b in &mx {
                            let alpha = (a as u32*b as u32/255)<<24;
                            pixels.extend_from_slice(&((fill & 0xffffff) | alpha).to_le_bytes());
                        }
                    }
                    pixels
                };
                let (s,c) = angle.sin_cos();
                let corner = |dx:f32, dy:f32| PointF{x:x*sx+dx*c-dy*s,y:y*sy+dx*s+dy*c};
                let (u,v) = if kind==11 {(w as f32*sx/2.,h as f32*sy/2.)} else {(w as f32/2.,h as f32/2.)};
                let corners = [corner(-u,-v),corner(u,-v),corner(-u,v)];
                unsafe {
                    let mut image = null_mut();
                    if GdipCreateBitmapFromScan0(w as i32,h as i32,w as i32*4,0x26200A,
                                                 pixels.as_mut_ptr(), &mut image)!=0 { return None; }
                    let status = GdipDrawImagePoints(graphics,image,corners.as_ptr(),3);
                    GdipDisposeImage(image);
                    if status!=0 { return None; }
                }
                continue;
            }
            if kind == 10 {
                let brake = data.read_u32()?;
                let abs = data.read_u32()?;
                let clutch = data.read_u32()?;
                let x0 = data.read_f32()?;
                let x1 = data.read_f32()?;
                let bottom = data.read_f32()?;
                let height = data.read_f32()?;
                let rate = data.read_f32()?;
                let count = data.read_u16()? as usize;
                if count<2 || x1<x0 || !x0.is_finite() || !x1.is_finite() { return None; }
                let mut gas = Vec::with_capacity(count);
                let mut brakes = Vec::with_capacity(count);
                let mut cl = Vec::with_capacity(count);
                let mut show_clutch = false;
                let mut active = false;
                let mut runs = Vec::new();
                for i in 0..count {
                    let x = (x0 + data.read_f32()?*rate).trunc().clamp(x0,x1);
                    let point = |value:f32| PointF{x:x*sx,y:(bottom-value*height).trunc()*sy};
                    gas.push(point(data.read_f32()?));
                    let value = data.read_f32()?;
                    let pedal = data.read_f32()?;
                    show_clutch |= pedal>0.02;
                    cl.push(point(pedal));
                    let on = data.read_u8()? != 0;
                    if i>0 && active!=on {
                        brakes.push(point(value));
                        runs.push((active,std::mem::take(&mut brakes)));
                    }
                    active = on;
                    brakes.push(point(value));
                }
                self.shape(graphics,1,fill,0,2.,&gas);
                if show_clutch { self.shape(graphics,1,clutch,0,2.,&cl); }
                runs.push((active,brakes));
                for (on,run) in runs {
                    if run.len()>1 { self.shape(graphics,1,if on {abs} else {brake},0,2.,&run); }
                }
                continue;
            }
            if kind == 5 || kind == 6 {
                let x = data.read_f32()?;
                let y = data.read_f32()?;
                let size = data.read_f32()?.round().clamp(5.0, 128.0) as u32;
                let anchor = data.read_u8()?;
                let (weight, family_chars) = if kind == 6 { (data.read_u8()?, data.read_u8()? as usize) } else { (1, 0) };
                let count = data.read_u16()? as usize;
                let family = data.take_bytes(family_chars * 2)?.chunks_exact(2)
                    .map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect::<Vec<_>>();
                let text: Vec<u16> = data.take_bytes(count * 2)?.chunks_exact(2)
                    .map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect();
                self.text(graphics, &text, family, size, weight, anchor, x*sx, y*sy, fill);
                continue;
            }
            let outline = data.read_u32()?;
            let width = data.read_f32()?;
            let count = data.read_u16()? as usize;
            if count % 2 != 0 || count < 4 { return None; }
            let mut points = Vec::with_capacity(count / 2);
            for i in 0..count / 2 {
                let (x,y) = (data.read_f32()?,data.read_f32()?);
                points.push(if kind==7 && i==2 {PointF{x,y}} else {PointF{x:x*sx,y:y*sy}});
            }
            self.shape(graphics, kind, fill, outline, width, &points);
        }
        Some(())
    }

    fn text(&mut self, graphics: Handle, text: &[u16], family: Vec<u16>, size: u32, weight: u8, anchor: u8,
            x: f32, y: f32, color: u32) {
        unsafe {
            let default = self.family;
            let mut family = family;
            if !family.is_empty() { family.push(0); }
            if self.fonts.len() >= 96 {
                for (_, font) in self.fonts.drain() {
                    if !font.is_null() { GdipDeleteFont(font); }
                }
            }
            let key = (family, size, weight);
            let font = if let Some(font) = self.fonts.get(&key) { *font } else {
                let mut requested = null_mut();
                if !key.0.is_empty() {
                    GdipCreateFontFamilyFromName(key.0.as_ptr(), null_mut(), &mut requested);
                }
                let family = if requested.is_null() { default } else { requested };
                let mut font = null_mut();
                if GdipCreateFont(family, size as f32, weight as i32, PIXEL, &mut font) != 0 && family != default {
                    GdipCreateFont(default, size as f32, weight as i32, PIXEL, &mut font);
                }
                if !requested.is_null() { GdipDeleteFontFamily(requested); }
                self.fonts.insert(key, font);
                font
            };
            if font.is_null() { return; }
            let mut brush = null_mut();
            if GdipCreateSolidFill(color, &mut brush) != 0 { return; }
            let (left, align) = match anchor { 1 | 3 => (x, 0), 2 => (x - 512.0, 2), _ => (x - 256.0, 1) };
            let rect = RectF { x: left, y: if anchor == 3 { y } else { y - 64.0 }, w: 512.0, h: 128.0 };
            GdipSetStringFormatAlign(self.layout, align);
            GdipSetStringFormatLineAlign(self.layout, if anchor == 3 { 0 } else { 1 });
            GdipDrawString(graphics, text.as_ptr(), text.len() as i32, font, &rect, self.layout, brush);
            GdipDeleteBrush(brush);
        }
    }

    fn shape(&self, graphics: Handle, kind: u8, fill: u32, outline: u32, width: f32, pts: &[PointF]) {
        let first = &pts[0];
        let (x, y) = (first.x, first.y);
        let (w, h) = ((pts[1].x - x).max(0.0), (pts[1].y - y).max(0.0));
        unsafe {
            if kind != 1 && kind != 8 && fill != 0 {
                let mut brush = null_mut();
                if GdipCreateSolidFill(fill, &mut brush) == 0 {
                    match kind {
                        2 => GdipFillPolygon(graphics, brush, pts.as_ptr(), pts.len() as i32, 0),
                        3 => GdipFillRectangle(graphics, brush, x, y, w, h),
                        4 => GdipFillEllipse(graphics, brush, x, y, w, h),
                        _ => 0,
                    };
                    GdipDeleteBrush(brush);
                }
            }
            let color = if kind == 1 || kind == 8 { fill } else { outline };
            if color != 0 {
                let mut pen = null_mut();
                if GdipCreatePen1(color, width, PIXEL, &mut pen) == 0 {
                    if kind == 1 {
                        GdipSetPenStartCap(pen, 2);
                        GdipSetPenEndCap(pen, 2);
                        GdipSetPenLineJoin(pen, 2);
                    }
                    match kind {
                        7 if pts.len()==3 => GdipDrawArc(graphics,pen,x,y,w,h,-pts[2].x,-pts[2].y),
                        8 => {
                            GdipSetPenDashArray(pen,[3.0,4.0].as_ptr(),2);
                            GdipDrawLines(graphics,pen,pts.as_ptr(),pts.len() as i32)
                        },
                        1 => GdipDrawLines(graphics, pen, pts.as_ptr(), pts.len() as i32),
                        2 => GdipDrawPolygon(graphics, pen, pts.as_ptr(), pts.len() as i32),
                        3 => GdipDrawRectangle(graphics, pen, x, y, w, h),
                        4 => GdipDrawEllipse(graphics, pen, x, y, w, h),
                        _ => 0,
                    };
                    GdipDeletePen(pen);
                }
            }
        }
    }
}

impl Drop for Painter {
    fn drop(&mut self) {
        unsafe {
            for font in self.fonts.values() {
                if !font.is_null() { GdipDeleteFont(*font); }
            }
            if !self.layout.is_null() { GdipDeleteStringFormat(self.layout); }
            if !self.family.is_null() { GdipDeleteFontFamily(self.family); }
        }
    }
}

trait Decode {
    fn take_bytes(&mut self, count: usize) -> Option<&[u8]>;
    fn read_u8(&mut self) -> Option<u8> { Some(self.take_bytes(1)?[0]) }
    fn read_u16(&mut self) -> Option<u16> { Some(u16::from_le_bytes(self.take_bytes(2)?.try_into().ok()?)) }
    fn read_u32(&mut self) -> Option<u32> { Some(u32::from_le_bytes(self.take_bytes(4)?.try_into().ok()?)) }
    fn read_f32(&mut self) -> Option<f32> { Some(f32::from_bits(self.read_u32()?)) }
}

impl Decode for &[u8] {
    fn take_bytes(&mut self, count: usize) -> Option<&[u8]> {
        let (head, tail) = self.split_at_checked(count)?;
        *self = tail;
        Some(head)
    }
}

struct Packet {
    pos: Point,
    channel: u8,
    width: i32,
    height: i32,
    opacity: u8,
    layer: Vec<u8>,
    frame: Vec<u8>,
}

fn read_packet(pipe: &mut impl Read) -> Option<Packet> {
    let mut buffer = [0; 21];
    pipe.read_exact(&mut buffer).ok()?;
    let mut header = &buffer[..];
    let pos = Point { x: header.read_u32()? as i32, y: header.read_u32()? as i32 };
    let dimensions = header.read_u32()?;
    let channel = (dimensions >> 27) as u8;
    let width = (dimensions & 0xFFFF) as i32;
    let packed_height = ((dimensions >> 16) & 0x7FF) as i32;
    let height = if channel == 0 && packed_height == 0 { width } else { packed_height };
    let opacity = header.read_u8()?;
    let layer_len = header.read_u32()? as usize;
    let frame_len = header.read_u32()? as usize;
    if ((width != 0 || height != 0) && (!(1..=2400).contains(&width) || !(1..=1800).contains(&height)))
        || layer_len > 2_000_000 || frame_len > 1_000_000 { return None; }
    let mut layer = vec![0; layer_len];
    let mut frame = vec![0; frame_len];
    pipe.read_exact(&mut layer).ok()?;
    pipe.read_exact(&mut frame).ok()?;
    Some(Packet { pos, channel, width, height, opacity, layer, frame })
}

struct LayerWindow {
    handle: Handle,
    surface: Option<Surface>,
    visible: bool,
    acknowledged: Option<Instant>,
}

impl LayerWindow {
    fn new(title: &str) -> Option<Self> {
        let handle = unsafe {
            CreateWindowExW(LAYERED_TOPMOST_CLICK_THROUGH, wide("STATIC").as_ptr(), wide(title).as_ptr(), WS_POPUP,
                            0, 0, 0, 0, null_mut(), null_mut(), null_mut(), null_mut())
        };
        if handle.is_null() { return None; }
        Some(Self { handle, surface: None, visible: false, acknowledged: None })
    }

    fn present(&mut self, painter: &mut Painter, packet: &Packet) -> Option<()> {
        if self.surface.as_ref().is_none_or(|s| (s.width, s.height) != (packet.width, packet.height)) {
            self.surface = Some(Surface::new(packet.width, packet.height)?);
        }
        let s = self.surface.as_mut()?;
        s.render(painter, &packet.layer, &packet.frame)?;
        let size = Point { x: s.width, y: s.height };
        let origin = Point { x: 0, y: 0 };
        let blend = Blend { operation: 0, flags: 0, opacity: packet.opacity, format: 1 };
        unsafe {
            if UpdateLayeredWindow(self.handle, null_mut(), &packet.pos, &size, s.dc, &origin, 0, &blend, 2) == 0 {
                return None;
            }
            if !self.visible { ShowWindow(self.handle, 4); }
        }
        self.visible = true;
        if self.acknowledged.is_none_or(|t| t.elapsed() >= Duration::from_secs(1)) {
            let ack = if packet.channel == 0 { *b"YMAP" } else { [b'Y', b'P', packet.channel, 0] };
            let mut output = io::stdout().lock();
            output.write_all(&ack).ok()?;
            output.flush().ok()?;
            self.acknowledged = Some(Instant::now());
        }
        Some(())
    }
}

impl Drop for LayerWindow {
    fn drop(&mut self) {
        unsafe { DestroyWindow(self.handle); }
    }
}

fn run(painter: &mut Painter) -> Option<()> {
    let (sender, receiver) = mpsc::sync_channel(1);
    std::thread::spawn(move || {
        let mut input = io::stdin().lock();
        while let Some(packet) = read_packet(&mut input) {
            if sender.send(packet).is_err() { break; }
        }
    });
    let mut windows: HashMap<u8, LayerWindow> = HashMap::new();
    loop {
        let mut msg: Message = unsafe { std::mem::zeroed() };
        while unsafe { PeekMessageW(&mut msg, null_mut(), 0, 0, 1) } != 0 {
            if msg.message == WM_QUIT { return Some(()); }
            unsafe { DispatchMessageW(&msg); }
        }
        let packet = match receiver.recv_timeout(Duration::from_millis(16)) {
            Ok(packet) => packet,
            Err(RecvTimeoutError::Timeout) => continue,
            Err(RecvTimeoutError::Disconnected) => return Some(()),
        };
        if packet.width == 0 {
            if packet.channel == 0 {
                if let Some(window) = windows.get_mut(&0) {
                    if window.visible { unsafe { ShowWindow(window.handle, 0); } }
                    window.visible = false;
                }
            } else {
                windows.remove(&packet.channel);
            }
            continue;
        }
        if let std::collections::hash_map::Entry::Vacant(slot) = windows.entry(packet.channel) {
            let title = if packet.channel == 0 { "Yassno Overlay · Rust map" } else { "Yassno Overlay · Rust panel" };
            slot.insert(LayerWindow::new(title)?);
        }
        windows.get_mut(&packet.channel)?.present(painter, &packet)?;
    }
}

fn main() {
    // All window and drawing handles belong to this thread.
    unsafe {
        let context = match std::env::args().nth(1).as_deref() { Some("2") => -4, Some("1") => -2, _ => -1 };
        SetProcessDpiAwarenessContext(context);
        let mut token = 0;
        let gd = GdiplusInput { version: 1, debug_callback: null_mut(), suppress_background_thread: 0,
                               suppress_external_codecs: 1 };
        if GdiplusStartup(&mut token, &gd, null_mut()) != 0 { return; }
        if let Some(mut painter) = Painter::new() { run(&mut painter); }
        GdiplusShutdown(token);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(color: u32, coords: [f32; 4]) -> Vec<u8> {
        let mut bytes = vec![1];
        bytes.extend(color.to_le_bytes());
        bytes.extend(0u32.to_le_bytes());
        bytes.extend(4f32.to_le_bytes());
        bytes.extend(4u16.to_le_bytes());
        for value in coords { bytes.extend(value.to_le_bytes()); }
        bytes
    }

    #[test]
    fn map_keeps_antialiased_alpha_and_clears_old_markers() {
        unsafe {
            let mut token = 0;
            let gd = GdiplusInput { version: 1, debug_callback: null_mut(), suppress_background_thread: 0,
                                   suppress_external_codecs: 1 };
            assert_eq!(GdiplusStartup(&mut token, &gd, null_mut()), 0);
            {
                let mut s = Surface::new(64, 64).unwrap();
                let mut p = Painter::new().unwrap();
                s.render(&mut p, &line(0xFFFF_FFFF, [6.0, 7.0, 53.0, 48.0]),
                         &line(0xFFFF_C000, [8.0, 57.0, 40.0, 57.0])).unwrap();
                let bits = std::slice::from_raw_parts(s.bits, 64 * 64 * 4);
                assert!(bits.chunks_exact(4).any(|pixel| (1..255).contains(&pixel[3])));
                let offset = (57 * 64 + 20) * 4 + 3;
                assert_eq!(bits[offset], 255);
                s.render(&mut p, &[], &[]).unwrap();
                assert_eq!(*s.bits.add(offset), 0);
                let mut scaled = vec![12];
                scaled.extend(1f32.to_le_bytes());
                scaled.extend(0.747f32.to_le_bytes());
                scaled.extend(line(0xFFFF_FFFF,[4.,40.,55.,40.]));
                s.render(&mut p,&[],&scaled).unwrap();
                assert_eq!(*s.bits.add((30*64+22)*4+3),255);
                assert_eq!(*s.bits.add((40*64+22)*4+3),0);
                let mut glow = vec![11];
                glow.extend(0xffff0000u32.to_le_bytes());
                glow.extend(25f32.to_le_bytes());
                glow.extend(25f32.to_le_bytes());
                glow.extend(8u16.to_le_bytes());
                glow.extend(8u16.to_le_bytes());
                glow.extend(0f32.to_le_bytes());
                glow.extend([255u8;16]);
                s.render(&mut p,&[],&glow).unwrap();
                assert_eq!(*s.bits.add((25*64+25)*4+2),255);
                glow.pop();
                assert!(s.render(&mut p,&[],&glow).is_none());
            }
            GdiplusShutdown(token);
        }
    }

    #[test]
    fn packet_supports_rectangular_panels_and_legacy_square_maps() {
        for (size, channel, width, height) in [(0u32, 0, 0, 0), (64, 0, 64, 64),
            (320 | (90 << 16) | (3 << 27), 3, 320, 90), (3 << 27, 3, 0, 0)] {
            let mut bytes = [0; 21];
            bytes[8..12].copy_from_slice(&size.to_le_bytes());
            let packet = read_packet(&mut bytes.as_slice()).unwrap();
            assert_eq!((packet.channel, packet.width, packet.height), (channel, width, height));
        }
        let mut bytes = [0; 21];
        bytes[8..12].copy_from_slice(&(90u32 << 16).to_le_bytes());
        assert!(read_packet(&mut bytes.as_slice()).is_none());
    }
}

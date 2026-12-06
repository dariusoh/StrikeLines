"""Make the README pictures: docs/strikelines-demo.gif and a still, docs/strikelines.png.

    python tools/make_demo_gif.py

Opens the throwaway Notepad++ the tests use (on the second monitor), loads a
to-do list, strikes lines through window messages and records each step with
PrintWindow. Nothing on screen is clicked, and only that window is recorded.
The title bar is left out, since it shows the file's full path.
"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
import build_harness  # noqa: E402
import driver as d    # noqa: E402

DOCS = os.path.join(ROOT, 'docs')
TODO = ('Weekly to-do\r\n'
        'Renew the parking permit\r\n'
        'Send the March invoices\r\n'
        'Call the dentist about Thursday\r\n'
        'Back up the laptop\r\n'
        'Order printer paper\r\n'
        'Book flights for the conference\r\n'
        'Water the plants\r\n')
# (action, lines, lines struck afterwards, ms to show the frame)
STEPS = [
    ('show', (), set(), 1500),
    ('click', (1,), {1}, 900),
    ('click', (3,), {1, 3}, 900),
    ('click', (2,), {1, 2, 3}, 900),
    ('select', (5, 6), {1, 2, 3}, 1000),
    ('click', (5,), {1, 2, 3, 5, 6}, 1300),
    ('click', (3,), {1, 2, 5, 6}, 3000),
]
WIDTH = 860

user32 = ctypes.WinDLL('user32', use_last_error=True)
gdi32 = ctypes.WinDLL('gdi32')
HANDLE = ctypes.c_void_p
for fn, res, args in (
        (user32.GetWindowDC, HANDLE, [HANDLE]),
        (user32.ReleaseDC, ctypes.c_int, [HANDLE, HANDLE]),
        (user32.PrintWindow, wintypes.BOOL, [HANDLE, HANDLE, wintypes.UINT]),
        (user32.GetWindowRect, wintypes.BOOL, [HANDLE, ctypes.POINTER(wintypes.RECT)]),
        (user32.ClientToScreen, wintypes.BOOL, [HANDLE, ctypes.POINTER(wintypes.POINT)]),
        (gdi32.CreateCompatibleDC, HANDLE, [HANDLE]),
        (gdi32.CreateCompatibleBitmap, HANDLE, [HANDLE, ctypes.c_int, ctypes.c_int]),
        (gdi32.SelectObject, HANDLE, [HANDLE, HANDLE]),
        (gdi32.DeleteObject, wintypes.BOOL, [HANDLE]),
        (gdi32.DeleteDC, wintypes.BOOL, [HANDLE]),
        (gdi32.GetDIBits, ctypes.c_int, [HANDLE, HANDLE, wintypes.UINT, wintypes.UINT,
                                         ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT])):
    fn.restype, fn.argtypes = res, args

SCI_SETSEL = 2160
SCI_SETEMPTYSELECTION = 2556
SCI_POSITIONFROMLINE = 2167
SCI_GETLINEENDPOSITION = 2136
SCI_POINTYFROMPOSITION = 2165
SCI_TEXTHEIGHT = 2279
SCI_GETMARGINWIDTHN = 2243
SCI_SETCARETSTYLE = 2512
SCI_SETCARETLINEVISIBLE = 2096


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wintypes.DWORD), ('biWidth', ctypes.c_long), ('biHeight', ctypes.c_long),
                ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD),
                ('biCompression', wintypes.DWORD), ('biSizeImage', wintypes.DWORD),
                ('biXPelsPerMeter', ctypes.c_long), ('biYPelsPerMeter', ctypes.c_long),
                ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD)]


def origin(hwnd):
    """Screen position of a window's client area."""
    p = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    return p.x, p.y


def capture(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    win_dc = user32.GetWindowDC(hwnd)
    dc = gdi32.CreateCompatibleDC(win_dc)
    bmp = gdi32.CreateCompatibleBitmap(win_dc, w, h)
    old = gdi32.SelectObject(dc, bmp)
    try:
        if not user32.PrintWindow(hwnd, dc, 2):                 # PW_RENDERFULLCONTENT
            raise RuntimeError('PrintWindow failed')
        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        if gdi32.GetDIBits(dc, bmp, 0, h, buf, ctypes.byref(info), 0) != h:
            raise RuntimeError('GetDIBits failed')
    finally:
        gdi32.SelectObject(dc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(dc)
        user32.ReleaseDC(hwnd, win_dc)
    return Image.frombuffer('RGB', (w, h), buf.raw, 'raw', 'BGRX', 0, 1), (r.left, r.top)


def pointer(img, x, y):
    """A mouse arrow with its tip at (x, y)."""
    shape = [(0, 0), (0, 17), (4, 13), (7, 20), (10, 19), (7, 12), (12, 12)]
    ImageDraw.Draw(img).polygon([(x + a, y + b) for a, b in shape], fill='white', outline='black')


def main():
    ctypes.windll.user32.SetProcessDPIAware()
    build_harness.main(installed=True, updates=False)
    os.makedirs(d.WORK, exist_ok=True)
    path = os.path.join(d.WORK, 'Weekly to-do.txt')
    with open(path, 'w', newline='') as f:
        f.write(TODO)
    npp = d.Npp([path])
    frames, hold, bad = [], [], []
    try:
        d.send(npp.view, SCI_SETCARETSTYLE, 0)                   # no caret in the pictures
        d.send(npp.view, SCI_SETCARETLINEVISIBLE, 0)
        npp.settle(1.0)
        line_h = d.send(npp.view, SCI_TEXTHEIGHT, 0)
        n_lines = TODO.count('\r\n')
        margins = [d.send(npp.view, SCI_GETMARGINWIDTHN, m) for m in range(5)]
        for action, lines, want, ms in STEPS:
            if action == 'select':
                start = d.send(npp.view, SCI_POSITIONFROMLINE, lines[0])
                end = d.send(npp.view, SCI_GETLINEENDPOSITION, lines[-1])
                d.send(npp.view, SCI_SETSEL, start, end)
                npp.settle()
            elif action == 'click':
                npp.click_column(lines[0])
            got = set(npp.struck())
            if got != want:
                bad.append('{0} {1}: struck {2}, want {3}'.format(action, lines, sorted(got), sorted(want)))
            img, (wx, wy) = capture(npp.hwnd)
            cx, cy = origin(npp.hwnd)                       # crop from the menu bar down
            vx, vy = origin(npp.view)
            top = cy - wy
            bottom = vy - wy + int((n_lines + 1.4) * line_h)
            left = cx - wx
            img = img.crop((left, top, left + WIDTH, bottom))
            clean = img.copy()
            if action == 'click':
                y = d.send(npp.view, SCI_POINTYFROMPOSITION, 0,
                           d.send(npp.view, SCI_POSITIONFROMLINE, lines[0]))
                pointer(img, vx - cx + sum(margins[:4]) + max(margins[4] // 2, 2),
                        vy - cy + y + line_h // 2)
            if action == 'click' and lines == (5,):
                d.send(npp.view, SCI_SETEMPTYSELECTION, 0)
            frames.append(img)
            hold.append(ms)
    finally:
        npp.close()
    if bad:
        sys.exit('the strikes did not match:\n  ' + '\n  '.join(bad))
    # one palette for every frame, so colours do not shift between frames
    sheet = Image.new('RGB', (WIDTH, sum(f.height for f in frames)))
    y = 0
    for f in frames:
        sheet.paste(f, (0, y))
        y += f.height
    pal = sheet.quantize(colors=96, method=Image.Quantize.MEDIANCUT)
    out = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    os.makedirs(DOCS, exist_ok=True)
    gif = os.path.join(DOCS, 'strikelines-demo.gif')
    out[0].save(gif, save_all=True, append_images=out[1:], duration=hold, loop=0, optimize=True)
    png = os.path.join(DOCS, 'strikelines.png')
    clean.save(png, optimize=True)
    for p in (gif, png):
        print('wrote', p, os.path.getsize(p), 'bytes', Image.open(p).size)
    return 0


if __name__ == '__main__':
    sys.exit(main())

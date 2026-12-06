"""Drive the portable Notepad++ copy through window messages (no mouse, no keys)."""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import subprocess
import tempfile
import time

ROOT = os.path.join(tempfile.gettempdir(), 'npptest_strike')   # rebuilt on every run
NPP_DIR = os.path.join(ROOT, 'npp')
EXE = os.path.join(NPP_DIR, 'notepad++.exe')
CFG = os.path.join(NPP_DIR, 'plugins', 'Config')
STORE = os.path.join(CFG, 'strikelines.json')
LOG = os.path.join(CFG, 'strikelines.log')
SESSION = os.path.join(NPP_DIR, 'session.xml')
WORK = os.path.join(ROOT, 'work')

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

LRESULT = ctypes.c_ssize_t
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT,
                                       wt.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = LRESULT
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetParent.restype = wt.HWND
user32.GetParent.argtypes = [wt.HWND]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.VirtualAllocEx.restype = ctypes.c_void_p
kernel32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
kernel32.VirtualFreeEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
kernel32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                        ctypes.POINTER(ctypes.c_size_t)]
kernel32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                       ctypes.POINTER(ctypes.c_size_t)]
user32.GetMenu.restype = wt.HMENU
user32.GetMenu.argtypes = [wt.HWND]
user32.GetSubMenu.restype = wt.HMENU
user32.GetSubMenu.argtypes = [wt.HMENU, ctypes.c_int]
user32.GetMenuItemCount.argtypes = [wt.HMENU]
user32.GetMenuItemID.restype = wt.UINT
user32.GetMenuItemID.argtypes = [wt.HMENU, ctypes.c_int]
user32.GetMenuStringW.argtypes = [wt.HMENU, wt.UINT, wt.LPWSTR, ctypes.c_int, wt.UINT]
user32.GetDlgItem.restype = wt.HWND
user32.GetDlgItem.argtypes = [wt.HWND, ctypes.c_int]
user32.GetDlgCtrlID.argtypes = [wt.HWND]
user32.IsWindow.argtypes = [wt.HWND]

WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH = 0x000C, 0x000D, 0x000E
WM_CLOSE, WM_COMMAND = 0x0010, 0x0111
WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0201, 0x0202
NPPMSG = 0x400 + 1000
NPPM_GETNBOPENFILES = NPPMSG + 7
NPPM_ACTIVATEDOC = NPPMSG + 28
NPPM_GETFULLPATHFROMBUFFERID = NPPMSG + 58
NPPM_GETBUFFERIDFROMPOS = NPPMSG + 59
NPPM_GETCURRENTBUFFERID = NPPMSG + 60
NPPM_SAVECURRENTFILEAS = NPPMSG + 78
IDM_FILE_NEW, IDM_FILE_CLOSE, IDM_FILE_RELOAD = 41001, 41003, 41014
SCI_GOTOPOS, SCI_NEWLINE, SCI_SETSAVEPOINT = 2025, 2329, 2014
SCI_MARKERGET, SCI_GETLINECOUNT, SCI_GETMARGINS = 2046, 2154, 2253
SCI_GETMARGINWIDTHN, SCI_POINTYFROMPOSITION, SCI_POSITIONFROMLINE = 2243, 2165, 2167
SCI_TEXTHEIGHT, SCI_GETMODIFY = 2279, 2159
PLUGIN_MARKERS = 0x3FFFF & ~0x1          # markers 1..17: allocated to plugins
COLUMN = 4                               # the first margin Notepad++ leaves free
WM_INITMENUPOPUP, MF_BYPOSITION, DM_GETDEFID = 0x0117, 0x0400, 0x0400
IDOK, IDYES, IDNO = 1, 6, 7


def send(hwnd, msg, wp=0, lp=0, timeout=8000):
    out = ctypes.c_size_t()
    ok = user32.SendMessageTimeoutW(hwnd, msg, wp, lp, 0x2, timeout, ctypes.byref(out))
    if not ok:
        raise RuntimeError('SendMessage {0:#x} timed out / failed'.format(msg))
    return ctypes.c_ssize_t(out.value).value


class Remote(object):
    """A block of memory inside Notepad++ for messages that take pointers."""

    def __init__(self, pid, size=4096):
        self.h = kernel32.OpenProcess(0x0008 | 0x0010 | 0x0020 | 0x0400, False, pid)
        self.addr = kernel32.VirtualAllocEx(self.h, None, size, 0x3000, 0x04)
        self.size = size

    def write_text(self, text):
        buf = ctypes.create_unicode_buffer(text)
        kernel32.WriteProcessMemory(self.h, self.addr, buf, ctypes.sizeof(buf), None)
        return self.addr

    def read_text(self):
        buf = ctypes.create_unicode_buffer(self.size // 2)
        kernel32.ReadProcessMemory(self.h, self.addr, buf, self.size, None)
        return buf.value

    def close(self):
        kernel32.VirtualFreeEx(self.h, self.addr, 0, 0x8000)
        kernel32.CloseHandle(self.h)


def _windows(parent=None):
    found = []
    proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, _):
        found.append(h)
        return True
    if parent is None:
        user32.EnumWindows(proto(cb), 0)
    else:
        user32.EnumChildWindows(parent, proto(cb), 0)
    return found


def _cls(h):
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(h, buf, 64)
    return buf.value


def _pid_of(h):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return pid.value


def _text_of(h):
    n = send(h, WM_GETTEXTLENGTH)
    buf = ctypes.create_unicode_buffer(n + 2)
    out = ctypes.c_size_t()
    user32.SendMessageTimeoutW(h, WM_GETTEXT, n + 1, ctypes.addressof(buf), 0x2, 8000, ctypes.byref(out))
    return buf.value


def _menu_label(hmenu, i):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetMenuStringW(hmenu, i, buf, 256, MF_BYPOSITION)
    return buf.value.split('\t')[0].replace('&', '').strip()


class Npp(object):
    def __init__(self, args=(), env_extra=None, wait_column=True):
        env = dict(os.environ)
        env['STRIKE_LINES_DEBUG'] = '1'
        env.update(env_extra or {})
        self.proc = subprocess.Popen([EXE, '-multiInst'] + list(args), env=env, cwd=NPP_DIR)
        self.pid = self.proc.pid
        self.hwnd = None
        deadline = time.time() + 30
        while time.time() < deadline and not self.hwnd:
            for h in _windows():
                if _pid_of(h) == self.pid and _cls(h) == 'Notepad++':
                    self.hwnd = h
            time.sleep(0.2)
        if not self.hwnd:
            raise RuntimeError('no Notepad++ window')
        self.view = None
        deadline = time.time() + 30
        while time.time() < deadline:
            views = [h for h in _windows(self.hwnd)
                     if _cls(h) == 'Scintilla' and user32.GetParent(h) == self.hwnd
                     and user32.IsWindowVisible(h)]
            if views and (not wait_column or send(views[0], SCI_GETMARGINWIDTHN, COLUMN) > 0):
                self.view = views[0]
                break
            time.sleep(0.2)
        if not self.view:
            self.proc.kill()
            raise RuntimeError('strike column never appeared')
        self.remote = Remote(self.pid)
        time.sleep(0.5)

    def column_width(self):
        return send(self.view, SCI_GETMARGINWIDTHN, COLUMN)

    # ---- menus and message boxes ----
    def menu_id(self, *path):
        """The command id of a menu item, e.g. ('Plugins', 'Python Script', 'Scripts', 'X')."""
        hmenu = user32.GetMenu(self.hwnd)
        for depth, label in enumerate(path):
            for attempt in range(2):
                n = user32.GetMenuItemCount(hmenu)
                labels = [_menu_label(hmenu, i) for i in range(n)]
                if label in labels:
                    break
                send(self.hwnd, WM_INITMENUPOPUP, hmenu, 0)   # menus filled when opened
                time.sleep(0.3)
            else:
                raise KeyError('{0!r} not in menu {1!r}: {2}'.format(label, path[:depth], labels))
            i = labels.index(label)
            if depth == len(path) - 1:
                return user32.GetMenuItemID(hmenu, i)
            hmenu = user32.GetSubMenu(hmenu, i)

    def run_script(self, name):
        """Run a Python Script user script from its menu item (does not wait)."""
        idm = self.menu_id('Plugins', 'Python Script', 'Scripts', name)
        user32.PostMessageW(self.hwnd, WM_COMMAND, idm, 0)

    def dialogs(self):
        """Visible message boxes of this Notepad++: [(hwnd, text)]."""
        out = []
        for h in _windows():
            if _pid_of(h) == self.pid and _cls(h) == '#32770' and user32.IsWindowVisible(h):
                text = '\n'.join(_text_of(c) for c in _windows(h) if _cls(c) == 'Static')
                out.append((h, text))
        return out

    def wait_dialog(self, contains, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            for h, text in self.dialogs():
                if contains in text:
                    return h, text
            time.sleep(0.2)
        raise RuntimeError('no message box with {0!r}; open: {1!r}'.format(
            contains, [t for _, t in self.dialogs()]))

    @staticmethod
    def default_button(h):
        r = send(h, DM_GETDEFID)
        return r & 0xFFFF if (r >> 16) & 0xFFFF == 0x534B else None

    @staticmethod
    def buttons(h):
        return {user32.GetDlgCtrlID(c): _text_of(c) for c in _windows(h) if _cls(c) == 'Button'}

    @staticmethod
    def press(h, button):
        """Press a button and wait for the box to close. A box with only an OK
        button gives it id 2 (IDCANCEL), so IDOK means that button there."""
        ids = Npp.buttons(h)
        if button == IDOK and IDOK not in ids and len(ids) == 1:
            button = next(iter(ids))
        if button not in ids:
            raise RuntimeError('no button {0} in the box; it has {1}'.format(button, ids))
        user32.PostMessageW(h, WM_COMMAND, button, user32.GetDlgItem(h, button) or 0)
        deadline = time.time() + 10
        while time.time() < deadline and user32.IsWindow(h):
            time.sleep(0.1)
        if user32.IsWindow(h):
            raise RuntimeError('the box did not close after button {0}'.format(button))

    # ---- Notepad++ ----
    def cmd(self, idm):
        return send(self.hwnd, WM_COMMAND, idm, 0)

    def bid(self):
        return send(self.hwnd, NPPM_GETCURRENTBUFFERID)

    def name(self, bid=None):
        bid = self.bid() if bid is None else bid
        send(self.hwnd, NPPM_GETFULLPATHFROMBUFFERID, bid, self.remote.addr)
        return self.remote.read_text()

    def tabs(self):
        n = send(self.hwnd, NPPM_GETNBOPENFILES, 0, 1)   # PRIMARY_VIEW
        return [self.name(send(self.hwnd, NPPM_GETBUFFERIDFROMPOS, i, 0)) for i in range(n)]

    def activate(self, index):
        send(self.hwnd, NPPM_ACTIVATEDOC, 0, index)
        self.settle()

    def activate_name(self, name):
        for i, n in enumerate(self.tabs()):
            if n == name:
                self.activate(i)
                return
        raise KeyError(name)

    def save_as(self, path):
        send(self.hwnd, NPPM_SAVECURRENTFILEAS, 0, self.remote.write_text(path))
        self.settle()

    def settle(self, secs=0.6):
        user32.RedrawWindow(self.view, None, None, 0x0001 | 0x0100)   # INVALIDATE|UPDATENOW
        time.sleep(secs)

    def close(self, timeout=20):
        user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        self.proc.wait(timeout)
        self.remote = None

    # ---- the editor on screen ----
    def set_text(self, text):
        raw = text.encode('utf-8') + b'\0'
        buf = ctypes.create_string_buffer(raw)
        kernel32.WriteProcessMemory(self.remote.h, self.remote.addr, buf, len(raw), None)
        send(self.view, 2181, 0, self.remote.addr)     # SCI_SETTEXT (UTF-8)
        self.settle()

    def text(self):
        n = send(self.view, WM_GETTEXTLENGTH)
        buf = ctypes.create_unicode_buffer(n + 2)
        out = ctypes.c_size_t()
        user32.SendMessageTimeoutW(self.view, WM_GETTEXT, n + 1, ctypes.addressof(buf), 0x2, 8000,
                                   ctypes.byref(out))
        return buf.value

    def lines(self):
        return self.text().replace('\r\n', '\n').split('\n')

    def struck(self):
        count = send(self.view, SCI_GETLINECOUNT)
        return [ln for ln in range(count) if send(self.view, SCI_MARKERGET, ln) & PLUGIN_MARKERS]

    def struck_text(self):
        ls = self.lines()
        return [(ln, ls[ln]) for ln in self.struck()]

    def modified(self):
        return bool(send(self.view, SCI_GETMODIFY))

    def click_column(self, line):
        x = sum(send(self.view, SCI_GETMARGINWIDTHN, m) for m in range(4)) + 3
        y = send(self.view, SCI_POINTYFROMPOSITION, 0, send(self.view, SCI_POSITIONFROMLINE, line))
        y += send(self.view, SCI_TEXTHEIGHT, line) // 2
        lp = (y << 16) | (x & 0xFFFF)
        user32.PostMessageW(self.view, WM_LBUTTONDOWN, 1, lp)
        user32.PostMessageW(self.view, WM_LBUTTONUP, 0, lp)
        time.sleep(0.6)            # past the double-click time

    def insert_lines_on_top(self, n):
        send(self.view, SCI_GOTOPOS, 0)
        for _ in range(n):
            send(self.view, SCI_NEWLINE)
        self.settle()

    def set_savepoint(self):
        send(self.view, SCI_SETSAVEPOINT)
        self.settle()

    def console_text(self):
        for h in _windows(self.hwnd):
            if _cls(h) == 'Scintilla' and user32.GetParent(h) != self.hwnd:
                n = send(h, WM_GETTEXTLENGTH)
                buf = ctypes.create_unicode_buffer(n + 2)
                out = ctypes.c_size_t()
                user32.SendMessageTimeoutW(h, WM_GETTEXT, n + 1, ctypes.addressof(buf), 0x2,
                                           8000, ctypes.byref(out))
                if buf.value:
                    return buf.value
        return ''


def store():
    try:
        with open(STORE, encoding='utf-8') as f:
            return json.load(f)['files']
    except (IOError, OSError, ValueError):
        return None


def session_files():
    with open(SESSION, encoding='utf-8-sig') as f:
        return re.findall(r'<File\b[^>]*?\bfilename="([^"]*)"', f.read())


def log_tail(n=40):
    try:
        with open(LOG, encoding='utf-8') as f:
            return f.read().splitlines()[-n:]
    except IOError:
        return []

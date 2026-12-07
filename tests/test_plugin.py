"""Tests for the native StrikeLines plugin (StrikeLines.dll).

    python tests/test_plugin.py                  64-bit DLL on a copy of the installed Notepad++
    python tests/test_plugin.py --arch x86 --npp <folder with a 32-bit notepad++.exe>
    python tests/test_plugin.py --control        the same checks with no DLL: they must fail

Builds a throwaway portable Notepad++ under %TEMP%\\npptest_strike (never the
installed settings), puts the DLL in plugins\\StrikeLines, and drives it through
window messages only. The purge test (no other Notepad++ running) runs on a
separate hidden desktop, so a Notepad++ already open on this PC does not count.
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import time

import driver as d

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
INSTALLED = r'C:\Program Files\Notepad++'
SCRIPTS_SRC = os.path.join(REPO, 'scripts')
CFG = d.CFG
SCRIPTS = os.path.join(CFG, 'PythonScript', 'scripts')

SCI_INSERTTEXT, SCI_SELECTALL, SCI_CLEAR, SCI_UNDO = 2003, 2013, 2180, 2176
SCI_BEGINUNDOACTION, SCI_ENDUNDOACTION, SCI_GETLENGTH = 2078, 2079, 2006
SCI_SETTARGETRANGE, SCI_REPLACETARGET, SCI_SEARCHINTARGET, SCI_SETSEARCHFLAGS = 2686, 2194, 2197, 2198
SCI_GETTARGETEND = 2193
SCI_SETSELECTION, SCI_ADDSELECTION, SCI_SETEMPTYSELECTION = 2572, 2573, 2556
SCI_GETLINEENDPOSITION, SCI_GETLINEINDENTPOSITION = 2136, 2128
SCI_SETRECTANGULARSELECTIONCARET, SCI_SETRECTANGULARSELECTIONANCHOR = 2588, 2590
SCI_GETSELECTIONS, SCI_INDICATORVALUEAT, SCI_SETFIRSTVISIBLELINE = 2570, 2507, 2613
SCI_GETMARGINMASKN, SCI_GETMARGINSENSITIVEN, SCI_MARKERGET = 2245, 2247, 2046
SCI_SETZOOM = 2373

RESULTS = []
CONTROL = False


def check(label, got, want):
    ok = got == want
    RESULTS.append((ok, label))
    print('{0}  {1}: got {2!r}{3}'.format('PASS' if ok else 'FAIL', label, got,
                                          '' if ok else ' want {0!r}'.format(want)), flush=True)
    return ok


def key(path):
    return os.path.normcase(os.path.abspath(path))


# ---- the throwaway Notepad++ ---------------------------------------------------------
CONFIG = """<?xml version="1.0" encoding="UTF-8" ?>
<NotepadPlus>
    <GUIConfigs>
        <GUIConfig name="AppPosition" x="1920" y="313" width="1360" height="768" isMaximized="no" />
        <GUIConfig name="noUpdate" intervalDays="15" nextUpdateDate="20991231">yes</GUIConfig>
        <GUIConfig name="RememberLastSession">yes</GUIConfig>
        <GUIConfig name="Auto-detection">auto</GUIConfig>
        <GUIConfig name="Backup" action="0" useCustumDir="no" dir="" isSnapshotMode="yes" snapshotBackupTiming="7000" />
    </GUIConfigs>
</NotepadPlus>
"""
STARTUP_BLOCK = """# --- StrikeLines (start) ---
try:
    import strike_lines
    strike_lines.install()
except Exception as _strikelines_error:
    from Npp import console
    console.writeError('StrikeLines did not start: %s\\n' % _strikelines_error)
# --- StrikeLines (end) ---
"""


def on_a_monitor(x, y):
    """True when the screen point is on a monitor (the test window sits on monitor 2 when there is one)."""
    d.user32.MonitorFromPoint.restype = wt.HANDLE
    d.user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
    return bool(d.user32.MonitorFromPoint(wt.POINT(x, y), 0))   # MONITOR_DEFAULTTONULL


def window_station():
    """Name of this process's window station: WinSta0 on a desktop, another name in a service session."""
    d.user32.GetProcessWindowStation.restype = wt.HANDLE
    d.user32.GetUserObjectInformationW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                                                   ctypes.POINTER(wt.DWORD)]
    buf = ctypes.create_unicode_buffer(256)
    need = wt.DWORD()
    if d.user32.GetUserObjectInformationW(d.user32.GetProcessWindowStation(), 2, buf, ctypes.sizeof(buf),
                                          ctypes.byref(need)):   # UOI_NAME
        return buf.value
    return 'WinSta0'


MACHINES = {0x14C: 'x86', 0x8664: 'x64', 0xAA64: 'arm64'}


def pe_machine(path):
    """Architecture named in an .exe or .dll header: x86, x64, arm64 (or the raw value)."""
    with open(path, 'rb') as f:
        head = f.read(4096)
    pe = struct.unpack_from('<I', head, 0x3C)[0]
    if head[:2] != b'MZ' or head[pe:pe + 4] != b'PE\0\0':
        return None
    m = struct.unpack_from('<H', head, pe + 4)[0]
    return MACHINES.get(m, hex(m))


def _force(func, path, _exc):
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    func(path)


def build(npp_dir, dll, python_script=False, startup=False):
    """Fresh portable copy: notepad++.exe from npp_dir, the DLL (unless None), and
    optionally Python Script with the script version's files."""
    dst = d.NPP_DIR
    for attempt in range(10):
        try:
            if os.path.exists(dst):
                shutil.rmtree(dst, onerror=_force)
            break
        except OSError:
            time.sleep(0.5)
    os.makedirs(dst)
    shutil.copy2(os.path.join(npp_dir, 'notepad++.exe'), dst)
    for name in ('langs.model.xml', 'stylers.model.xml', 'contextMenu.xml', 'shortcuts.xml'):
        for src in (os.path.join(npp_dir, name), os.path.join(INSTALLED, name)):
            if os.path.exists(src):
                shutil.copy2(src, dst)
                break
    open(os.path.join(dst, 'doLocalConf.xml'), 'w').close()
    with open(os.path.join(dst, 'config.xml'), 'w', newline='\r\n') as f:
        f.write(CONFIG if on_a_monitor(1920 + 50, 313 + 50) else CONFIG.replace('x="1920" y="313"', 'x="0" y="0"'))
    os.makedirs(CFG)
    if dll:
        os.makedirs(os.path.join(dst, 'plugins', 'StrikeLines'))
        shutil.copy2(dll, os.path.join(dst, 'plugins', 'StrikeLines', 'StrikeLines.dll'))
    if python_script:
        shutil.copytree(os.path.join(INSTALLED, 'plugins', 'PythonScript'),
                        os.path.join(dst, 'plugins', 'PythonScript'))
        os.makedirs(SCRIPTS)
        for name in os.listdir(SCRIPTS_SRC):
            if name.endswith('.py'):
                shutil.copy2(os.path.join(SCRIPTS_SRC, name), SCRIPTS)
        with open(os.path.join(CFG, 'strikelines.ini'), 'w', newline='\r\n') as f:
            f.write('[StrikeLines]\ncheck_updates = off\n')
        with open(os.path.join(CFG, 'PythonScriptStartup.cnf'), 'w', newline='\r\n') as f:
            f.write('SETTING/STARTUP/{0}\n'.format('ATSTARTUP' if startup else 'LAZY'))
            f.write('SETTING/PREFERENCES/OPENCONSOLEONERROR/1\n')
            f.write('ITEM/{0}\n'.format(os.path.join(SCRIPTS, 'StrikeLines - Toggle.py')))
        if startup:
            with open(os.path.join(SCRIPTS, 'startup.py'), 'w', newline='\r\n') as f:
                f.write(STARTUP_BLOCK)
    os.makedirs(d.WORK, exist_ok=True)


def write_file(name, lines):
    path = os.path.join(d.WORK, name)
    with open(path, 'w', newline='\r\n') as f:
        f.write('\n'.join(lines) + '\n')
    return path


def start(args=(), wait_column=True):
    try:
        return d.Npp(list(args), wait_column=wait_column and not CONTROL)
    except RuntimeError as e:
        check('Notepad++ started with the column', str(e), '')
        raise


IDM_VIEW_GOTO_ANOTHER_VIEW = 10001


def visible_views(npp):
    """Editor views on screen (Notepad++ also keeps hidden editors of its own)."""
    return [h for h in d._windows(npp.hwnd) if d._cls(h) == 'Scintilla' and d.user32.GetParent(h) == npp.hwnd
            and d.user32.IsWindowVisible(h)]


def check_column(v, bit, tag):
    check(tag + ': column 4 has a width', d.send(v, d.SCI_GETMARGINWIDTHN, 4) >= 14, True)
    check(tag + ': column 4 mask is the marker', d.send(v, SCI_GETMARGINMASKN, 4) & 0xFFFFFFFF, bit)
    check(tag + ': column 4 clickable', d.send(v, SCI_GETMARGINSENSITIVEN, 4), 1)
    check(tag + ': bookmark column 1 does not show the marker', d.send(v, SCI_GETMARGINMASKN, 1) & bit, 0)


def plugin_info():
    """(column, marker, indicators) from the start line of strikelines.log."""
    for line in reversed(d.log_tail(400)):
        m = re.search(r'column (\d+), marker (\d+), indicators (\d+), (\d+)', line)
        if m:
            a = [int(x) for x in m.groups()]
            return a[0], a[1], (a[2], a[3])
    return None, None, (None, None)


def put_bytes(npp, raw):
    buf = ctypes.create_string_buffer(raw)
    d.kernel32.WriteProcessMemory(npp.remote.h, npp.remote.addr, buf, len(raw) + 1, None)
    return npp.remote.addr


def pos(npp, line, end=False):
    return d.send(npp.view, SCI_GETLINEENDPOSITION if end else d.SCI_POSITIONFROMLINE, line)


def select(npp, *spans):
    for i, (anchor, caret) in enumerate(spans):
        d.send(npp.view, SCI_ADDSELECTION if i else SCI_SETSELECTION, caret, anchor)
    npp.settle(0.2)


def lines(npp, *pairs):
    return [(pos(npp, a), pos(npp, b, end=True)) for a, b in pairs]


def caret_only(npp, line):
    d.send(npp.view, SCI_SETEMPTYSELECTION, pos(npp, line))
    npp.settle(0.2)


def clear_all(npp):
    for ln in npp.struck():
        caret_only(npp, ln)
        npp.click_column(ln)


def undrawn(npp, inds):
    """Lines whose drawing (both indicators, from the indent to the line end) differs from the column."""
    marked = set(npp.struck())
    bad = []
    for ln in range(d.send(npp.view, d.SCI_GETLINECOUNT)):
        s = d.send(npp.view, SCI_GETLINEINDENTPOSITION, ln)
        e = d.send(npp.view, SCI_GETLINEENDPOSITION, ln)
        if e <= s:
            continue
        probes = (s, (s + e) // 2, e - 1)
        on = [all(d.send(npp.view, SCI_INDICATORVALUEAT, i, p) for i in inds) for p in probes]
        if (ln in marked and not all(on)) or (ln not in marked and any(
                d.send(npp.view, SCI_INDICATORVALUEAT, i, p) for i in inds for p in probes)):
            bad.append(ln)
        if s > d.send(npp.view, d.SCI_POSITIONFROMLINE, ln) and any(
                d.send(npp.view, SCI_INDICATORVALUEAT, i, d.send(npp.view, d.SCI_POSITIONFROMLINE, ln))
                for i in inds):
            bad.append(ln)                        # the indent is never struck
    return sorted(set(bad))


def toggle_cmd(npp):
    idm = npp.menu_id('Plugins', 'StrikeLines', 'Toggle Strike')
    d.user32.PostMessageW(npp.hwnd, d.WM_COMMAND, idm, 0)


def wait_store(pred, timeout=8.0):
    deadline = time.time() + timeout
    got = d.store()
    while time.time() < deadline:
        got = d.store()
        if got is not None and pred(got):
            return got
        time.sleep(0.1)
    return got


def lines_of(files, path):
    rec = (files or {}).get(key(path)) if not path.startswith('untitled:') else (files or {}).get(path)
    return [l[0] for l in rec['lines']] if rec else []


def errors_in_log():
    return [l for l in d.log_tail(10 ** 5) if 'ERROR' in l]


# ---- 1. column, clicks, selections, Toggle, drawing, edits ------------------------
def test_basics(npp_dir, dll):
    build(npp_dir, dll)
    sel = write_file('selection.txt', ['line %02d with some text' % i for i in range(12)])
    big = write_file('big.txt', ['row %04d of a long list' % i for i in range(4000)])
    edits = write_file('edits.txt', ['    edit %02d indented text' % i for i in range(10)])
    npp = start([sel, big, edits])
    try:
        column, marker, inds = plugin_info()
        check('log names column 4', column, 4)
        bit = 1 << marker if marker is not None else 0
        check_column(npp.view, bit, 'main view')
        check('two indicators allocated', None not in inds and inds[0] != inds[1], True)

        npp.activate_name(sel)
        select(npp, *lines(npp, (3, 5)))
        npp.click_column(4)
        check('one selection 3-5, click 4', npp.struck(), [3, 4, 5])
        check('drawing matches the column', undrawn(npp, inds), [])
        npp.click_column(3)
        check('click again clears 3-5', npp.struck(), [])
        select(npp, *lines(npp, (1, 2), (5, 6), (9, 9)))
        npp.click_column(1)
        check('Ctrl selections 1-2, 5-6, 9: click 1', npp.struck(), [1, 2, 5, 6, 9])
        check('drawing matches the column', undrawn(npp, inds), [])
        npp.click_column(6)
        check('Ctrl selections: click again clears all', npp.struck(), [])
        select(npp, *lines(npp, (1, 2), (5, 6)))
        npp.click_column(3)
        check('click an unselected line toggles only it', npp.struck(), [3])
        clear_all(npp)
        d.send(npp.view, SCI_SETRECTANGULARSELECTIONANCHOR, pos(npp, 2) + 1)
        d.send(npp.view, SCI_SETRECTANGULARSELECTIONCARET, pos(npp, 7) + 4)
        npp.settle(0.2)
        npp.click_column(5)
        check('Alt column selection 2-7: click 5', npp.struck(), [2, 3, 4, 5, 6, 7])
        clear_all(npp)
        select(npp, (pos(npp, 7), pos(npp, 9)))  # ends at column 0 of line 9
        npp.click_column(7)
        check('selection ending at column 0 stops a line early', npp.struck(), [7, 8])
        clear_all(npp)
        caret_only(npp, 4)
        toggle_cmd(npp)
        npp.settle()
        check('Toggle command: caret line', npp.struck(), [4])
        select(npp, *lines(npp, (0, 1), (10, 11)))
        toggle_cmd(npp)
        npp.settle()
        check('Toggle command: selections (main one unstruck)', npp.struck(), [0, 1, 4, 10, 11])
        files = wait_store(lambda f: lines_of(f, sel) == [0, 1, 4, 10, 11])
        check('store has the selection.txt strikes', lines_of(files, sel), [0, 1, 4, 10, 11])
        clear_all(npp)

        # 4,000 lines with the Toggle command
        npp.activate_name(big)
        select(npp, (pos(npp, 3999, end=True), pos(npp, 0)))
        started = time.time()
        toggle_cmd(npp)
        while not d.send(npp.view, SCI_MARKERGET, 3999) & bit and time.time() - started < 10:
            time.sleep(0.02)
        took = time.time() - started
        print('  Toggle on 4,000 lines took %.2f s' % took)
        check('Toggle on 4,000 lines under 1 s', took < 1.0, True)
        check('4,000 lines struck', len(npp.struck()), 4000)
        check('drawing matches on 4,000 lines', undrawn(npp, inds), [])
        files = wait_store(lambda f: len(lines_of(f, big)) == 4000)
        check('store has 4,000 lines', len(lines_of(files, big)), 4000)
        toggle_cmd(npp)
        npp.settle()
        check('Toggle again clears 4,000 lines', npp.struck(), [])

        # edits
        npp.activate_name(edits)
        for ln in (2, 5, 8):
            caret_only(npp, ln)
            npp.click_column(ln)
        check('edits.txt struck 2, 5, 8', npp.struck(), [2, 5, 8])
        p = pos(npp, 2) + 9
        d.send(npp.view, SCI_INSERTTEXT, p, put_bytes(npp, b'TYPED '))
        npp.settle()
        check('typing on a struck line keeps it', npp.struck(), [2, 5, 8])
        check('drawing covers the typed text', undrawn(npp, inds), [])
        d.send(npp.view, SCI_INSERTTEXT, pos(npp, 5) + 10, put_bytes(npp, b'\r\n'))
        npp.settle()
        check('Enter in the middle of struck line 5', npp.struck(), [2, 5, 9])
        check('drawing after Enter', undrawn(npp, inds), [])
        npp.insert_lines_on_top(2)
        check('2 lines added above', npp.struck(), [4, 7, 11])
        check('drawing after lines above', undrawn(npp, inds), [])
        d.send(npp.view, SCI_SELECTALL)
        d.send(npp.view, SCI_CLEAR)
        npp.settle()
        check('delete all: nothing struck', npp.struck(), [])
        files = d.store()
        check('delete all keeps the record', lines_of(files, edits) != [], True)
        d.send(npp.view, SCI_UNDO)
        npp.settle(1.0)
        check('undo brings the strikes back', npp.struck(), [4, 7, 11])
        check('drawing after undo', undrawn(npp, inds), [])
        # Replace All: one undo action of many replacements
        d.send(npp.view, SCI_SETSEARCHFLAGS, 0)
        d.send(npp.view, SCI_BEGINUNDOACTION)
        start_pos = 0
        while True:
            d.send(npp.view, SCI_SETTARGETRANGE, start_pos, d.send(npp.view, SCI_GETLENGTH))
            needle = b'indented'
            found = d.send(npp.view, SCI_SEARCHINTARGET, len(needle), put_bytes(npp, needle))
            if found < 0 or found >= 0x80000000:  # -1 from a 32-bit Notepad++ arrives zero-extended
                break
            rep = b'replaced and longer'
            d.send(npp.view, SCI_REPLACETARGET, len(rep), put_bytes(npp, rep))
            start_pos = d.send(npp.view, SCI_GETTARGETEND)
        d.send(npp.view, SCI_ENDUNDOACTION)
        npp.settle()
        check('Replace All keeps the strikes', npp.struck(), [4, 7, 11])
        check('drawing after Replace All', undrawn(npp, inds), [])
        files = wait_store(lambda f: lines_of(f, edits) == [4, 7, 11])
        check('store follows the edits', lines_of(files, edits), [4, 7, 11])
        d.send(npp.view, SCI_SETZOOM, 6)
        npp.settle()
        check('zoom widens the column', d.send(npp.view, d.SCI_GETMARGINWIDTHN, 4) >= 14, True)
        d.send(npp.view, SCI_SETZOOM, 0)
        npp.settle()

        # the second view: move selection.txt there and strike in it
        npp.activate_name(sel)
        npp.cmd(IDM_VIEW_GOTO_ANOTHER_VIEW)
        npp.settle(1.0)
        vv = visible_views(npp)
        check('two views on screen', len(vv), 2)
        second = [v for v in vv if v != npp.view]
        if second:
            main_view, npp.view = npp.view, second[0]
            try:
                check_column(npp.view, bit, 'second view')
                caret_only(npp, 0)
                npp.click_column(0)
                check('second view: click strikes line 0', npp.struck(), [0])
                check('second view: drawing', undrawn(npp, inds), [])
                files = wait_store(lambda f: lines_of(f, sel) == [0])
                check('second view: store has the strike', lines_of(files, sel), [0])
            finally:
                npp.view = main_view
    finally:
        npp.close()
    check('no ERROR lines in strikelines.log', errors_in_log(), [])
    return inds


# ---- 2. restart, reload, Save As, closing unsaved tabs, store format -----------------
def test_restart(npp_dir, dll):
    build(npp_dir, dll)
    saved = write_file('saved.txt', ['saved line %02d' % i for i in range(15)])
    moved = write_file('moved.txt', ['moved %02d' % i for i in range(10)])
    other = key(os.path.join(d.WORK, 'not_open.txt'))
    # a store written by the script version, plus members this plugin does not know
    with open(d.STORE, 'w', encoding='utf-8', newline='') as f:
        json.dump({'files': {other: {'lines': [[3, 'abcdef012345']], 'saved': 1, 'note': 'keep me'},
                             key(moved): {'lines': [[4, '000000000000']], 'saved': 1}},
                   'version': 1, 'extra': {'a': [1, 2]}}, f)

    print('== run 1')
    npp = start([saved, moved])
    try:
        npp.activate_name(saved)
        npp.click_column(2)
        npp.click_column(5)
        npp.insert_lines_on_top(3)
        check('run1 saved.txt struck after +3 lines (unsaved)', npp.struck_text(),
              [(5, 'saved line 02'), (8, 'saved line 05')])
        npp.activate_name(moved)
        check('run1 moved.txt: a saved hash that matches no line strikes nothing', npp.struck(), [])
        npp.click_column(1)
        npp.cmd(d.IDM_FILE_NEW)
        new1 = npp.name()
        npp.set_text('\r\n'.join('alpha %02d' % i for i in range(10)))
        npp.click_column(1)
        npp.click_column(4)
        npp.cmd(d.IDM_FILE_NEW)
        new2 = npp.name()
        npp.set_text('beta 0\r\nbeta 1\r\nbeta 2')
        npp.click_column(1)
        files = wait_store(lambda f: ('untitled:' + new2) in f)
        check('run1 unsaved tab recorded under its tab name', 'untitled:' + new2 in (files or {}), True)
        # close the second unsaved tab without saving: its record goes
        d.user32.PostMessageW(npp.hwnd, d.WM_COMMAND, d.IDM_FILE_CLOSE, 0)
        h, _ = npp.wait_dialog('Save')
        npp.press(h, d.IDNO)
        npp.settle()
        files = wait_store(lambda f: ('untitled:' + new2) not in f)
        check('run1 closing an unsaved tab without saving drops its record',
              'untitled:' + new2 in (files or {}), False)
        raw = open(d.STORE, encoding='utf-8').read()
        data = json.loads(raw)
        check('store loads in Python json', isinstance(data.get('files'), dict), True)
        check('store keeps unknown top-level members', data.get('extra'), {'a': [1, 2]})
        check('store keeps records of files not open', data['files'].get(other, {}).get('note'), 'keep me')
        check('store version 1', data.get('version'), 1)
    finally:
        npp.close()
    check('run1 no ERROR lines', errors_in_log(), [])

    print('== run 2')
    npp = start()
    try:
        npp.activate_name(saved)
        check('run2 saved.txt strikes back on the moved lines (unsaved edits kept)', npp.struck_text(),
              [(5, 'saved line 02'), (8, 'saved line 05')])
        npp.activate_name(new1)
        check('run2 never-saved tab strikes back', npp.struck_text(), [(1, 'alpha 01'), (4, 'alpha 04')])
        # Save As moves the record to the file's name
        as_path = os.path.join(d.WORK, 'saved_as.txt')
        if os.path.exists(as_path):
            os.remove(as_path)
        npp.save_as(as_path)
        files = wait_store(lambda f: key(as_path) in f and ('untitled:' + new1) not in f)
        check('run2 Save As moves the record', (lines_of(files, as_path), ('untitled:' + new1) in (files or {})),
              ([1, 4], False))
        # reload after a change on disk: strikes follow their text
        npp.activate_name(moved)
        check('run2 moved.txt struck', npp.struck_text(), [(1, 'moved 01')])
        time.sleep(1.2)
        with open(moved, 'w', newline='\r\n') as f:
            f.write('\n'.join(['new top A', 'new top B'] + ['moved %02d' % i for i in range(10)]) + '\n')
        deadline = time.time() + 10
        while npp.lines()[0] != 'new top A' and time.time() < deadline:
            npp.settle(0.3)
        if npp.lines()[0] != 'new top A':
            npp.cmd(d.IDM_FILE_RELOAD)
            npp.settle()
        npp.settle()
        check('run2 reload after +2 lines on disk', npp.struck_text(), [(3, 'moved 01')])
        files = wait_store(lambda f: lines_of(f, moved) == [3])
        check('run2 store after reload', lines_of(files, moved), [3])
    finally:
        npp.close()
    check('run2 no ERROR lines', errors_in_log(), [])


# ---- 3. store safety: corrupt, unreadable, two instances ---------------------------------
GENERIC_READ, OPEN_EXISTING = 0x80000000, 3
d.kernel32.CreateFileW.restype = wt.HANDLE
d.kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]


def hold_exclusive(path):
    h = d.kernel32.CreateFileW(path, GENERIC_READ, 0, None, OPEN_EXISTING, 0, None)
    if h in (None, wt.HANDLE(-1).value):
        raise OSError('could not hold ' + path)
    return h


def test_store(npp_dir, dll):
    build(npp_dir, dll)
    a = write_file('a.txt', ['a line %02d' % i for i in range(8)])
    b = write_file('b.txt', ['b line %02d' % i for i in range(8)])
    with open(d.STORE, 'w') as f:
        f.write('{"files": {broken')
    npp = start([a])
    try:
        bad = glob.glob(d.STORE + '.bad-*')
        check('corrupt store renamed to .bad-<stamp>', len(bad), 1)
        check('.bad file keeps the old bytes', open(bad[0]).read() if bad else None, '{"files": {broken')
        npp.click_column(2)
        files = wait_store(lambda f: lines_of(f, a) == [2])
        check('a fresh store is written after the corrupt one', lines_of(files, a), [2])

        # unreadable store: nothing is written while it can't be read, then it catches up
        before = open(d.STORE, 'rb').read()
        h = hold_exclusive(d.STORE)
        try:
            npp.click_column(5)
            time.sleep(2.5)
        finally:
            pass
        same = True
        d.kernel32.CloseHandle(h)
        now = open(d.STORE, 'rb').read()
        same = now == before
        check('store untouched while it could not be read', same, True)
        files = wait_store(lambda f: lines_of(f, a) == [2, 5], timeout=15)
        check('the pending change is written once the store is readable', lines_of(files, a), [2, 5])

        # two instances writing different files at once keep both records
        npp2 = start([b])
        try:
            for i in range(6):
                npp.click_column(i % 4)
                npp2.click_column(i % 5 + 1)
            files = wait_store(lambda f: lines_of(f, a) == npp.struck() and lines_of(f, b) == npp2.struck())
            check('two instances: a.txt record matches its screen', lines_of(files, a), npp.struck())
            check('two instances: b.txt record matches its screen', lines_of(files, b), npp2.struck())
            check('two instances: both records present', (key(a) in files, key(b) in files), (True, True))
        finally:
            npp2.close()
        # Notepad++ closing while the store can't be read: changes go to .unsaved-<stamp>
        npp.click_column(7)
        files = wait_store(lambda f: 7 in lines_of(f, a))
        h = hold_exclusive(d.STORE)
        try:
            caret_only(npp, 6)
            npp.click_column(6)
            npp.close()
        finally:
            d.kernel32.CloseHandle(h)
        unsaved = glob.glob(d.STORE + '.unsaved-*')
        check('closing while unreadable writes .unsaved-<stamp>', len(unsaved), 1)
        if unsaved:
            data = json.load(open(unsaved[0], encoding='utf-8'))
            check('.unsaved file holds the last change', 6 in lines_of(data['files'], a), True)
        check('the unreadable store was not overwritten', 6 in lines_of(d.store(), a), False)
    finally:
        if npp.remote:
            npp.close()
    check('store: no ERROR lines other than the expected', [l for l in errors_in_log() if 'unsaved' not in l
                                                             and 'read' not in l.lower()], [])


# ---- 3b. store read late, replace failing at exit, many moved lines -----------------
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2


def hold_no_delete(path):
    """Readable by others, but nobody can replace or delete it."""
    h = d.kernel32.CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
    if h in (None, wt.HANDLE(-1).value):
        raise OSError('could not hold ' + path)
    return h


def line_hash(text):
    return hashlib.md5(text.encode('utf-8')).hexdigest()[:12]


def write_store(files):
    with open(d.STORE, 'w', encoding='utf-8') as f:
        json.dump({'files': files, 'version': 1}, f)


def wait_struck(npp, want, timeout=10.0):
    deadline = time.time() + timeout
    got = npp.struck()
    while time.time() < deadline and got != want:
        time.sleep(0.25)
        got = npp.struck()
    return got


def test_late(npp_dir, dll):
    build(npp_dir, dll)
    a_lines = ['a line %02d' % i for i in range(8)]
    a = write_file('a.txt', a_lines)
    write_store({key(a): {'lines': [[1, line_hash(a_lines[1])], [5, line_hash(a_lines[5])]], 'saved': 1}})

    # the store can't be read at start: nothing is written to it, and once it can
    # be read the saved strikes and this session's are kept together
    before = open(d.STORE, 'rb').read()
    h = hold_exclusive(d.STORE)
    released = False
    npp = None
    try:
        npp = start([a])
        check('late: nothing shown while the store could not be read', npp.struck(), [])
        caret_only(npp, 3)
        npp.click_column(3)
        time.sleep(2.5)
        d.kernel32.CloseHandle(h)
        released = True
        check('late: store untouched while it could not be read', open(d.STORE, 'rb').read(), before)
        files = wait_store(lambda f: lines_of(f, a) == [1, 3, 5], timeout=15)
        check('late: store keeps the saved strikes and the new one', lines_of(files, a), [1, 3, 5])
        check('late: screen shows the saved strikes and the new one', wait_struck(npp, [1, 3, 5]), [1, 3, 5])
        check('late: log says the store was read again',
              any('can be read again' in l for l in d.log_tail(400)), True)
    finally:
        if not released:
            d.kernel32.CloseHandle(h)
        if npp and npp.remote:
            npp.close()

    # the store can be read but not replaced while Notepad++ closes: the changes
    # go to a .unsaved file and the store keeps what it had
    npp = start([a])
    try:
        check('replace: strikes back after restart', npp.struck(), [1, 3, 5])
        before = open(d.STORE, 'rb').read()
        h = hold_no_delete(d.STORE)
        try:
            caret_only(npp, 6)
            npp.click_column(6)
            npp.close()
        finally:
            d.kernel32.CloseHandle(h)
    finally:
        if npp.remote:
            npp.close()
    unsaved = glob.glob(d.STORE + '.unsaved-*')
    check('replace: closing writes one .unsaved file', len(unsaved), 1)
    if unsaved:
        data = json.load(open(unsaved[0], encoding='utf-8'))
        check('replace: .unsaved file holds every strike', lines_of(data['files'], a), [1, 3, 5, 6])
        check('replace: .unsaved name ends in the process id', bool(re.search(r'-\d+$', unsaved[0])), True)
    check('replace: store keeps what it had', open(d.STORE, 'rb').read(), before)
    check('replace: no temp file left', glob.glob(d.STORE + '.*.tmp'), [])

    # 20,000 saved lines that all moved onto 20,000 equal lines further down
    n = 20000
    big = write_file('big.txt', ['other %05d' % i for i in range(n)] + ['dup'] * n)
    write_store({key(big): {'lines': [[i, line_hash('dup')] for i in range(n)], 'saved': 1}})
    t0 = time.time()
    npp = start([big])
    try:
        d.send(npp.view, d.SCI_GETLINECOUNT)  # returns once the strikes are put back
        took = time.time() - t0
        got = npp.struck()
        check('moved: every saved line found on the equal lines below', (len(got), got[:1], got[-1:]),
              (n, [n], [2 * n - 1]))
        print('    start with %d moved lines took %.1f s' % (n, took))
        check('moved: start under 5 s', took < 5, True)
    finally:
        npp.close()

    # a tab hidden when the store is read again: its strikes stay where they are,
    # and the saved ones are added when it is shown
    h_lines = ['h line %02d' % i for i in range(8)]
    h1 = write_file('h1.txt', h_lines)
    h2 = write_file('h2.txt', ['other %d' % i for i in range(4)])
    write_store({key(h1): {'lines': [[2, line_hash(h_lines[2])]], 'saved': 1}})
    h = hold_exclusive(d.STORE)
    released = False
    npp = None
    try:
        npp = start([h1, h2])
        npp.activate_name(h1)
        caret_only(npp, 4)
        npp.click_column(4)
        npp.insert_lines_on_top(2)
        check('hidden: the new strike moved down with its line', npp.struck(), [6])
        npp.activate_name(h2)
        d.kernel32.CloseHandle(h)
        released = True
        files = wait_store(lambda f: lines_of(f, h1) == [2, 6], timeout=15)
        check('hidden: store merged while the tab is hidden', lines_of(files, h1), [2, 6])
        npp.activate_name(h1)
        check('hidden: tab shows the saved strike and its own', wait_struck(npp, [4, 6]), [4, 6])
        files = wait_store(lambda f: lines_of(f, h1) == [4, 6])
        check('hidden: store follows the screen again', lines_of(files, h1), [4, 6])
    finally:
        if not released:
            d.kernel32.CloseHandle(h)
        if npp and npp.remote:
            npp.close()
    check('late: no ERROR lines other than the expected',
          [l for l in errors_in_log() if 'unsaved' not in l and 'read' not in l.lower() and 'replace' not in l], [])


# ---- 4. purge of unsaved-tab records -----------------------------------------------
def seed_untitled(name):
    data = json.load(open(d.STORE, encoding='utf-8'))
    data['files']['untitled:' + name] = {'lines': [[0, 'd41d8cd98f00']], 'saved': 1}
    with open(d.STORE, 'w', encoding='utf-8') as f:
        json.dump(data, f)


def purge_child(out):
    """Runs on the hidden desktop: start, let the purge run, close."""
    res = {}
    try:
        npp = d.Npp([])
        time.sleep(1.5)
        res['tabs'] = npp.tabs()
        npp.close()
        res['files'] = sorted(d.store() or {})
    except Exception as e:  # reported by the parent
        res['error'] = repr(e)
    with open(out, 'w') as f:
        json.dump(res, f)


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [('cb', wt.DWORD), ('lpReserved', wt.LPWSTR), ('lpDesktop', wt.LPWSTR), ('lpTitle', wt.LPWSTR),
                ('dwX', wt.DWORD), ('dwY', wt.DWORD), ('dwXSize', wt.DWORD), ('dwYSize', wt.DWORD),
                ('dwXCountChars', wt.DWORD), ('dwYCountChars', wt.DWORD), ('dwFillAttribute', wt.DWORD),
                ('dwFlags', wt.DWORD), ('wShowWindow', wt.WORD), ('cbReserved2', wt.WORD),
                ('lpReserved2', ctypes.c_void_p), ('hStdInput', wt.HANDLE), ('hStdOutput', wt.HANDLE),
                ('hStdError', wt.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [('hProcess', wt.HANDLE), ('hThread', wt.HANDLE), ('dwProcessId', wt.DWORD),
                ('dwThreadId', wt.DWORD)]


def run_on_hidden_desktop(argv, timeout=120):
    d.user32.CreateDesktopW.restype = wt.HANDLE
    d.user32.CreateDesktopW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p]
    d.user32.CloseDesktop.argtypes = [wt.HANDLE]
    name = 'strikelines_test_%d' % os.getpid()
    hdesk = d.user32.CreateDesktopW(name, None, None, 0, 0x10000000, None)   # GENERIC_ALL
    if not hdesk:
        raise OSError('CreateDesktop failed: %d' % ctypes.get_last_error())
    try:
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = window_station() + '\\' + name
        pi = PROCESS_INFORMATION()
        cmd = subprocess.list2cmdline(argv)
        d.kernel32.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL,
                                              wt.DWORD, ctypes.c_void_p, wt.LPCWSTR, ctypes.c_void_p,
                                              ctypes.c_void_p]
        buf = ctypes.create_unicode_buffer(cmd)
        if not d.kernel32.CreateProcessW(None, buf, None, None, False, 0x08000000, None, HERE,
                                         ctypes.byref(si), ctypes.byref(pi)):
            raise OSError('CreateProcess failed: %d' % ctypes.get_last_error())
        d.kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        r = d.kernel32.WaitForSingleObject(pi.hProcess, timeout * 1000)
        if r != 0:
            d.kernel32.TerminateProcess(pi.hProcess, 1)
        d.kernel32.CloseHandle(pi.hThread)
        d.kernel32.CloseHandle(pi.hProcess)
        return r == 0
    finally:
        d.user32.CloseDesktop(hdesk)


def test_purge(npp_dir, dll):
    build(npp_dir, dll)
    npp = start()
    try:
        npp.set_text('keep 0\r\nkeep 1')
        tab = npp.name()
        npp.click_column(1)
        wait_store(lambda f: ('untitled:' + tab) in f)
    finally:
        npp.close()
    seed_untitled('new 99')
    # another Notepad++ is open on this desktop, or start one from the Notepad++ under test
    others = [p for p in d._windows() if d._cls(p) == 'Notepad++']
    extra = None
    if not others:
        os.makedirs(os.path.join(d.ROOT, 'other'), exist_ok=True)   # a missing -settingsDir stops on a message box
        extra = subprocess.Popen([os.path.join(npp_dir, 'notepad++.exe'), '-multiInst', '-nosession',
                                  '-settingsDir=' + os.path.join(d.ROOT, 'other')])
        t0 = time.time()
        while time.time() - t0 < 60 and not any(d._cls(p) == 'Notepad++' and d._pid_of(p) == extra.pid
                                                for p in d._windows()):
            time.sleep(0.2)
        up = any(d._cls(p) == 'Notepad++' and d._pid_of(p) == extra.pid for p in d._windows())
        print('    the other Notepad++ window took %.1f s' % (time.time() - t0))
        check('the other Notepad++ has its window', up, True)
        time.sleep(0.5)
    try:
        npp = start()
        time.sleep(1.0)
        npp.close()
    finally:
        if extra:
            extra.kill()
    files = d.store() or {}
    check('purge skipped while another Notepad++ runs: closed tab kept', 'untitled:new 99' in files, True)
    check('log says why', any('another Notepad++ is running' in l for l in d.log_tail(50)), True)

    out = os.path.join(d.ROOT, 'purge_child.json')
    if os.path.exists(out):
        os.remove(out)
    ok = run_on_hidden_desktop([sys.executable, os.path.abspath(__file__), '--purge-child', out])
    res = json.load(open(out)) if ok and os.path.exists(out) else {'error': 'child did not finish'}
    check('hidden-desktop run finished', res.get('error'), None)
    files = res.get('files', [])
    check('purge with no other Notepad++: closed tab record dropped', 'untitled:new 99' in files, False)
    check('purge keeps the tab still in the session', ('untitled:' + tab) in files, True)


# ---- 5. the Python Script version ----------------------------------------------------
def test_coexistence(npp_dir, dll):
    build(npp_dir, dll, python_script=True, startup=True)
    f = write_file('co.txt', ['co %02d' % i for i in range(6)])
    npp = start([f])
    try:
        h, text = npp.wait_dialog('also installed', timeout=20)
        check('script version at start: plugin shows one message', 'StrikeLines - Uninstall' in text, True)
        npp.press(h, d.IDOK)
        n = d.send(npp.view, d.SCI_GETMARGINS)
        check('only the script column (no plugin column added)', n, 5)
        check('log says the plugin is off', any('off: the Python Script version' in l for l in d.log_tail(20)), True)
    finally:
        npp.close()

    build(npp_dir, dll, python_script=True, startup=False)
    npp = start([f])
    try:
        column, marker, _ = plugin_info()
        check('script not started: plugin runs in column 4', column, 4)
        npp.click_column(2)
        check('plugin strikes line 2', npp.struck(), [2])
        npp.run_script('StrikeLines - Toggle')
        deadline = time.time() + 20
        found = None
        while time.time() < deadline and not found:
            caret_only(npp, (int(time.time() * 10) % 5))
            for hh, text in npp.dialogs():
                if 'was just started' in text:
                    found = (hh, text)
        check('script started later: plugin stops with a message', found is not None, True)
        if found:
            npp.press(found[0], d.IDOK)
        check('plugin column removed', d.send(npp.view, d.SCI_GETMARGINWIDTHN, 4), 0)
        files = d.store() or {}
        check('plugin wrote its strike before stopping', 2 in lines_of(files, f), True)
    finally:
        npp.close()


def main():
    global CONTROL
    ap = argparse.ArgumentParser()
    ap.add_argument('--arch', default='x64', choices=('x64', 'x86', 'arm64'))
    ap.add_argument('--npp', default=INSTALLED, help='folder holding notepad++.exe of that architecture')
    ap.add_argument('--dll')
    ap.add_argument('--control', action='store_true', help='run without the DLL (must fail)')
    ap.add_argument('--only', help='comma list: basics,restart,store,late,purge,coexist')
    ap.add_argument('--purge-child')
    args = ap.parse_args()
    if args.purge_child:
        return purge_child(args.purge_child)
    CONTROL = args.control
    dll = None if CONTROL else (args.dll or os.path.join(REPO, 'plugin', 'build', args.arch, 'Release', 'StrikeLines.dll'))
    if dll and not os.path.exists(dll):
        print('no DLL at', dll)
        return 2
    args.npp = os.path.abspath(args.npp)
    dll = dll and os.path.abspath(dll)
    exe_arch = pe_machine(os.path.join(args.npp, 'notepad++.exe'))
    dll_arch = pe_machine(dll) if dll else None
    print('Python %s on %s | notepad++.exe: %s | StrikeLines.dll: %s' % (
        platform.python_version(), platform.machine(), exe_arch, dll_arch or '-'))
    if exe_arch != args.arch or (dll and dll_arch != args.arch):
        print('--arch %s does not match these files' % args.arch)
        return 2
    tests = [('basics', test_basics), ('restart', test_restart), ('store', test_store), ('late', test_late),
             ('purge', test_purge), ('coexist', test_coexistence)]
    only = set(args.only.split(',')) if args.only else None
    print('Notepad++:', args.npp, '| DLL:', dll or '(none: control run)')
    for name, fn in tests:
        if only and name not in only:
            continue
        print('==== %s' % name, flush=True)
        try:
            fn(args.npp, dll)
        except Exception as e:
            check('%s ran to the end' % name, repr(e), None)
            for p in d._windows():
                if d._cls(p) == 'Notepad++' and d._pid_of(p) != 0:
                    exe = ''
                    try:
                        import psutil
                        exe = psutil.Process(d._pid_of(p)).exe()
                    except Exception:
                        pass
                    if exe.lower().startswith(d.NPP_DIR.lower()):
                        subprocess.call(['taskkill', '/F', '/PID', str(d._pid_of(p))], stdout=subprocess.DEVNULL)
            if CONTROL:
                break
    failed = [label for ok, label in RESULTS if not ok]
    print('\n%d checks, %d failed' % (len(RESULTS), len(failed)))
    for label in failed:
        print('  FAIL', label)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

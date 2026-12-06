# -*- coding: utf-8 -*-
# StrikeLines: a strike-through column for Notepad++
# Copyright (c) 2026 dariusoh
# Released under the MIT License (see LICENSE).
# https://github.com/dariusoh/StrikeLines
"""
Strike-through column for Notepad++ (Python Script 2.x, Python 2.7).

A narrow clickable column sits at the left edge of both editor views.
Click it beside a line to strike that line through; click again to clear it.
With several lines selected, a click inside the selection toggles them all,
including separate pieces selected with Ctrl and column selections made with Alt.

Strikes are saved per file in <plugin config>\\strikelines.json and come back
when the file is opened again. Each saved line keeps a hash of its text, so a
file edited elsewhere still gets its strikes on the matching lines.

Unsaved work is covered too: strikes are recorded as you edit, not when the
file is saved. Tabs that were never saved ("new 1") are kept under their tab
name and come back with Notepad++'s restored session; when such a tab is saved
under a file name, its strikes move to that name. Closing an unsaved tab
without saving it drops its strikes.

Started from startup.py (the "StrikeLines - Install" script adds the lines).
Keyboard: run "StrikeLines - Toggle" (bind it in Settings > Shortcut Mapper).
"""
__version__ = '1.0.0'

import ctypes
import ctypes.wintypes as wt
import hashlib
import io
import json
import os
import re
import threading
import time
from xml.sax.saxutils import unescape as _xml_unescape

from Npp import (editor, editor1, editor2, notepad, console,
                 SCINTILLANOTIFICATION, NOTIFICATION, MARKERSYMBOL,
                 INDICATORSTYLE, MARGINTYPE)

# ---- look and feel ---------------------------------------------------------
STRIKE_COLOUR = (200, 40, 40)    # the line drawn through the text
STROKE_WIDTH = 150               # its thickness, hundredths of a pixel
GREY_TEXT = True                 # also grey out struck text
GREY_COLOUR = (150, 150, 150)
MARK_COLOUR = (200, 40, 40)      # the dash shown in the column
MARGIN_FIRST = 4                 # Notepad++ itself uses margins 0-3
MARGIN_MIN_WIDTH = 14            # pixels; widened to the margin font if larger
SAVE_DELAY = 1.0                 # seconds after the last edit before writing the file
CAPTURE_GAP = 0.05               # seconds between strike records during fast edits
INDEX_LIMIT = 50000              # largest file searched for moved lines
FALLBACK_MARKER = 16             # used only if Notepad++ cannot allocate one
FALLBACK_INDICATORS = (9, 10)    # likewise for indicators

_NPPM_ALLOCATEINDICATOR = 0x400 + 1000 + 113
_NPPM_GETNPPSETTINGSDIRPATH = 0x400 + 1000 + 119
_SCI_INDICSETSTROKEWIDTH = 2751
_STYLE_LINENUMBER = 33
_MOD_INSERT = 0x1                # SC_MOD_INSERTTEXT
_MOD_TEXT = 0x1 | 0x2            # SC_MOD_INSERTTEXT | SC_MOD_DELETETEXT
_MOD_INDICATOR = 0x4000          # SC_MOD_CHANGEINDICATOR


def _text(value):
    """Return value as unicode (Python Script hands back UTF-8 byte strings)."""
    if isinstance(value, bytes):
        try:
            return value.decode('utf-8')
        except UnicodeDecodeError:
            return value.decode('mbcs', 'replace')
    return value


STORE = os.path.join(_text(notepad.getPluginConfigDir()), u'strikelines.json')

_store_lock = threading.Lock()   # guards _store; never held during editor calls
_write_lock = threading.Lock()   # one writer of the store file at a time
_store = {'version': 1, 'files': {}}
_loaded = set()                  # buffer IDs whose saved strikes were applied
_known_len = {}                  # buffer ID -> length after our last look
_bid_key = {}                    # buffer ID -> store key it was last recorded under
_dirty = set()                   # buffer IDs edited since their last record
_cleared = set()                 # buffer IDs emptied by an edit (reload, select-all)
_toggling = {}                   # buffer ID -> toggles in progress (see toggle_lines)
_toggling_lock = threading.Lock()
_job = {'pending': None}         # the Toggle command's work for the Notepad++ thread
_job_lock = threading.Lock()
_last_capture = {}               # buffer ID -> time of its last record
_state = {'installed': False, 'marker': None, 'bit': 0, 'indics': (),
          'margin': MARGIN_FIRST, 'width': MARGIN_MIN_WIDTH, 'errors': 0,
          'closing': False, 'bell': None, 'gui_thread': None}
_UNTITLED = u'untitled:'

# ---- Win32 helpers (a private user32 so other scripts' argtypes are untouched)
_user32 = ctypes.WinDLL('user32')
_kernel32 = ctypes.WinDLL('kernel32')
_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
_user32.EnumChildWindows.argtypes = [wt.HWND, _WNDENUMPROC, wt.LPARAM]
_user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.SendMessageW.restype = ctypes.c_ssize_t
_kernel32.MoveFileExW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(64)
    _user32.GetClassNameW(hwnd, buf, 64)
    return buf.value


def _npp_hwnd():
    """The main Notepad++ window of this process."""
    pid = _kernel32.GetCurrentProcessId()
    found = []

    def visit(hwnd, _lparam):
        owner = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and _class_name(hwnd) == u'Notepad++':
            found.append(hwnd)
            return False
        return True

    _user32.EnumWindows(_WNDENUMPROC(visit), 0)
    return found[0] if found else None


def _scintilla_windows(parent):
    found = []

    def visit(hwnd, _lparam):
        if _class_name(hwnd) == u'Scintilla':
            found.append(hwnd)
        return True

    _user32.EnumChildWindows(parent, _WNDENUMPROC(visit), 0)
    return found


def _allocate_indicators(npp, count):
    """Ask Notepad++ for indicator numbers no other plugin will use."""
    if npp:
        start = ctypes.c_int(0)
        ok = _user32.SendMessageW(npp, _NPPM_ALLOCATEINDICATOR, count,
                                  ctypes.addressof(start))
        if ok and start.value > 0:
            return tuple(range(start.value, start.value + count))
    return None


LOG = os.path.join(os.path.dirname(STORE), u'strikelines.log')
_DEBUG = os.environ.get('STRIKE_LINES_DEBUG') == '1'


def _log(line):
    """Append one line to strikelines.log (kept under ~200 KB)."""
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 200000:
            os.remove(LOG)
        with io.open(LOG, 'a', encoding='utf-8') as f:
            f.write(u'{0} {1}\n'.format(time.strftime('%Y-%m-%d %H:%M:%S'), _text(line)))
    except Exception:
        pass


def _log_error(where, exc):
    _state['errors'] += 1
    _log(u'ERROR {0}: {1!r}'.format(where, exc))
    if _state['errors'] <= 5:
        try:
            console.writeError('[strike_lines] {0}: {1}\n'.format(where, exc))
        except Exception:
            pass


# ---- the saved strikes -------------------------------------------------------
def _text_hash(raw):
    if not isinstance(raw, bytes):
        raw = raw.encode('utf-8')
    return hashlib.md5(raw.rstrip(b'\r\n')).hexdigest()[:12]


_EMPTY = _text_hash(b'')


def _key_for(bid):
    """Store key for a buffer: its normalised full path, or for a tab that was
    never saved, "untitled:" plus its tab name ("untitled:new 1")."""
    try:
        path = _text(notepad.getBufferFilename(bid))
    except Exception:
        return None
    if not path:
        return None
    if not os.path.isabs(path):
        return _UNTITLED + path
    return os.path.normcase(os.path.abspath(path))


def _load_store():
    global _store
    data = None
    try:
        with io.open(STORE, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (IOError, OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get('files'), dict):
        data = {'version': 1, 'files': {}}
    with _store_lock:
        _store = data


def _write_store():
    tmp = STORE + u'.tmp'
    with _write_lock:            # snapshot inside it: a later snapshot is never overwritten by an older one
        with _store_lock:
            text = json.dumps(_store, indent=1, sort_keys=True, ensure_ascii=False)
        text = _text(text)
        with io.open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
        # MOVEFILE_REPLACE_EXISTING | MOVEFILE_COPY_ALLOWED
        if not _kernel32.MoveFileExW(tmp, STORE, 0x1 | 0x2):
            raise OSError('could not replace {0}'.format(STORE))


def _capture(bid):
    """Record the strikes of buffer bid in memory (the file is written later).

    Runs on the Notepad++ thread only, and only while bid is the buffer on
    screen. When the buffer's name changed (saved under a new name, renamed),
    its record moves to the new name. Returns True if the record changed.
    """
    if _state['closing'] or bid is None or notepad.getCurrentBufferID() != bid:
        return False
    if bid in _cleared:
        return False             # mid-reload: the record must survive until reapplied
    _dirty.discard(bid)
    _last_capture[bid] = time.time()
    key = _key_for(bid)
    if not key:
        return False
    ed = editor
    bit = _state['bit']
    lines = []
    ln = ed.markerNext(0, bit)
    while ln != -1:
        lines.append([ln, _text_hash(ed.getLine(ln))])
        ln = ed.markerNext(ln + 1, bit)
    old_key = _bid_key.get(bid)
    _bid_key[bid] = key
    changed = False
    with _store_lock:
        files = _store['files']
        if old_key and old_key != key and old_key in files:
            del files[old_key]
            changed = True
        old = files.get(key)
        if lines:
            if old is None or old.get('lines') != lines:
                files[key] = {'lines': lines, 'saved': int(time.time())}
                changed = True
        elif old is not None:
            del files[key]
            changed = True
    if changed and _DEBUG:
        _log(u'record {0} -> {1} lines{2}'.format(
            key, len(lines), u' (moved from {0})'.format(old_key)
            if old_key and old_key != key else u''))
    return changed


def _has_record(bid):
    """True if the file in buffer bid has strikes on record."""
    key = _bid_key.get(bid) or _key_for(bid)
    if not key:
        return False
    with _store_lock:
        entry = _store['files'].get(key)
    return bool(entry and entry.get('lines'))


def _forget(key):
    """Drop the record of key (an unsaved tab closed without saving)."""
    with _store_lock:
        if _store['files'].pop(key, None) is None:
            return False
    if _DEBUG:
        _log(u'dropped {0}'.format(key))
    return True


class _Saver(object):
    """Writes the store file once changes pause for SAVE_DELAY.

    It never touches the editor: records are made on the Notepad++ thread by
    _capture, so a tab switch or a closing tab cannot lose them.
    """

    def __init__(self):
        self._cv = threading.Condition()
        self._due = None
        self._thread = None

    def poke(self):
        with self._cv:
            self._due = time.time() + SAVE_DELAY
            if self._thread is None:
                self._thread = threading.Thread(target=self._run,
                                                name='strike-lines-saver')
                self._thread.daemon = True
                self._thread.start()
            self._cv.notify()

    def flush(self, force=False):
        """Write now if a write is pending (or always, with force)."""
        with self._cv:
            pending, self._due = self._due is not None, None
        if pending or force:
            _write_store()

    def _run(self):
        while True:
            with self._cv:
                while self._due is None:
                    self._cv.wait()
                wait = self._due - time.time()
                if wait > 0:
                    self._cv.wait(wait)
                    continue
                self._due = None
            try:
                _write_store()
            except Exception as exc:
                _log_error('save', exc)


_saver = _Saver()


def _capture_and_save(bid, now=False):
    """Record bid's strikes; write the file now or after SAVE_DELAY."""
    if _capture(bid):
        if now:
            _saver.flush(force=True)
        else:
            _saver.poke()


# ---- drawing -----------------------------------------------------------------
def _margin_free(ed, m):
    """True if column m exists in this view and nothing else uses it."""
    return (m < ed.getMargins() and ed.getMarginWidthN(m) == 0
            and ed.getMarginMaskN(m) == 0 and not ed.getMarginSensitiveN(m))


def _choose_margin():
    """The first column from MARGIN_FIRST on that is free in both views (another
    plugin may already use one); a new column after the last if none is."""
    count = max(editor1.getMargins(), editor2.getMargins())
    for m in range(MARGIN_FIRST, count):
        if _margin_free(editor1, m) and _margin_free(editor2, m):
            return m
    return max(count, MARGIN_FIRST)


def _setup_view(ed):
    """Add the strike column, its marker and the strike indicators to a view."""
    marker, bit, margin = _state['marker'], _state['bit'], _state['margin']
    if ed.getMargins() <= margin:
        ed.setMargins(margin + 1)
    if ed.getMarginTypeN(1) == MARGINTYPE.COLOUR:   # match the bookmark column
        ed.setMarginTypeN(margin, MARGINTYPE.COLOUR)
        ed.setMarginBackN(margin, ed.getMarginBackN(1))
    else:
        ed.setMarginTypeN(margin, MARGINTYPE.SYMBOL)
    for m in range(ed.getMargins()):
        if m != margin:
            mask = ed.getMarginMaskN(m)
            if mask & bit:
                ed.setMarginMaskN(m, mask & ~bit)
    ed.setMarginMaskN(margin, bit)
    ed.setMarginSensitiveN(margin, True)
    ed.setMarginWidthN(margin, _state['width'])
    ed.markerDefine(marker, MARKERSYMBOL.MINUS)
    ed.markerSetFore(marker, MARK_COLOUR)
    ed.markerSetBack(marker, MARK_COLOUR)
    if _state['bell'] is not None:
        ed.indicSetStyle(_state['bell'], INDICATORSTYLE.HIDDEN)
    strike = _state['indics'][0]
    ed.indicSetStyle(strike, INDICATORSTYLE.STRIKE)
    ed.indicSetFore(strike, STRIKE_COLOUR)
    ed.indicSetUnder(strike, False)
    if GREY_TEXT:
        grey = _state['indics'][1]
        ed.indicSetStyle(grey, INDICATORSTYLE.TEXTFORE)
        ed.indicSetFore(grey, GREY_COLOUR)


def _view_needs_setup(ed):
    bit = _state['bit']
    margin = _state['margin']
    return (ed.getMarginWidthN(margin) != _state['width']
            or ed.getMarginMaskN(margin) != bit
            or ed.getMarginMaskN(1) & bit)


def _sync_range(ed, l0, l1):
    """Make the strike drawing on lines l0..l1 match their markers."""
    count = ed.getLineCount()
    l0 = max(0, min(l0, count - 1))
    l1 = max(l0, min(l1, count - 1))
    start = ed.positionFromLine(l0)
    end = ed.positionFromLine(l1 + 1) if l1 + 1 < count else ed.getLength()
    bit = _state['bit']
    spans = []
    ln = ed.markerNext(l0, bit)
    while ln != -1 and ln <= l1:
        s = ed.getLineIndentPosition(ln)        # leave the indent unstruck
        e = ed.getLineEndPosition(ln)
        if e > s:
            spans.append((s, e - s))
        ln = ed.markerNext(ln + 1, bit)
    # The current indicator belongs to the document and Notepad++ sets it too
    # (link and highlight marking on a screen update). Called from Python Script's
    # thread, Notepad++ runs between any two calls, so a fill can land on its
    # indicator instead: there the result is read back and the gaps redone.
    # The current indicator is put back afterwards for _ring.
    was = ed.getIndicatorCurrent()
    try:
        for ind in _state['indics']:
            if end > start:
                ed.setIndicatorCurrent(ind)
                ed.indicatorClearRange(start, end - start)
            for s, n in spans:
                ed.setIndicatorCurrent(ind)
                ed.indicatorFillRange(s, n)
        if _kernel32.GetCurrentThreadId() != _state['gui_thread']:
            want = set(spans)
            for _ in range(6):
                fixed = True
                for ind in _state['indics']:
                    have = set(_runs(ed, ind, start, end))
                    for s, n in have - want:
                        ed.setIndicatorCurrent(ind)
                        ed.indicatorClearRange(s, n)
                    for s, n in want - have:
                        ed.setIndicatorCurrent(ind)
                        ed.indicatorFillRange(s, n)
                    fixed = fixed and have == want
                if fixed:
                    break
    finally:
        ed.setIndicatorCurrent(was)


def _runs(ed, ind, start, end):
    """The (start, length) stretches of indicator ind between start and end."""
    runs, p = [], start
    while p < end:
        stop = min(ed.indicatorEnd(ind, p), end)
        if stop <= p:                    # nothing of ind past p
            stop = end
        if ed.indicatorValueAt(ind, p):
            runs.append((p, stop - p))
        p = stop
    return runs


def _set_lines(ed, lines, strike):
    marker, bit = _state['marker'], _state['bit']
    for ln in lines:
        if strike:
            if not ed.markerGet(ln) & bit:
                ed.markerAdd(ln, marker)
        else:
            while ed.markerGet(ln) & bit:
                ed.markerDelete(ln, marker)
    _sync_range(ed, min(lines), max(lines))


def _apply_saved(ed, bid):
    """Put back the saved strikes of buffer bid (shown in ed)."""
    _loaded.add(bid)
    _known_len[bid] = ed.getLength()
    key = _key_for(bid)
    if not key:
        return
    _bid_key[bid] = key
    with _store_lock:
        entry = _store['files'].get(key) or {}
        saved = [tuple(x) for x in entry.get('lines', [])]
    if not saved:
        return
    bit, marker = _state['bit'], _state['marker']
    count = ed.getLineCount()
    if ed.markerNext(0, bit) != -1:        # already struck (e.g. a cloned view)
        _sync_range(ed, 0, count - 1)
        return
    hashes = {}

    def line_hash(n):
        if n not in hashes:
            hashes[n] = _text_hash(ed.getLine(n))
        return hashes[n]

    index = None
    used = set()
    for n, want in saved:
        target = None
        if 0 <= n < count and n not in used and line_hash(n) == want:
            target = n
        elif want != _EMPTY and count <= INDEX_LIMIT:
            # The line moved (file changed elsewhere): take the nearest line
            # with the same text that is not already struck.
            if index is None:
                index = {}
                for i in range(count):
                    index.setdefault(line_hash(i), []).append(i)
            spots = [c for c in index.get(want, ()) if c not in used]
            if spots:
                target = min(spots, key=lambda c: abs(c - n))
        if target is not None:
            used.add(target)
            ed.markerAdd(target, marker)
    _sync_range(ed, 0, count - 1)


# ---- events ------------------------------------------------------------------
def _selected_lines(ed):
    """Every line a selection touches, sorted. Ctrl+drag, Ctrl+click and Alt+drag
    make several selections (Ctrl ones can have unselected lines between them),
    and each one counts, not only the main one."""
    found = set()
    for n in range(max(ed.getSelections(), 1)):
        s, e = ed.getSelectionNStart(n), ed.getSelectionNEnd(n)
        a, b = ed.lineFromPosition(s), ed.lineFromPosition(e)
        if b > a and e == ed.positionFromLine(b):
            b -= 1               # a selection ending at column 0 stops a line early
        found.update(range(a, b + 1))
    return sorted(found)


def _on_margin_click(args):
    if args.get('margin') != _state['margin'] or not _state['installed']:
        return
    try:
        if _toggling.get(notepad.getCurrentBufferID()):
            return               # a Toggle still running on Python Script's thread (no bell)
        ed = editor
        line = ed.lineFromPosition(args.get('position', 0))
        selected = _selected_lines(ed)
        lines = selected if len(selected) > 1 and line in set(selected) else [line]
        if _DEBUG:
            _log(u'click {0!r} line={1} selected={2} lines ({3}..{4})'.format(
                args, line, len(selected), selected[0], selected[-1]))
        toggle_lines(lines, line)
    except Exception as exc:
        _log_error('margin click', exc)


def _on_modified(args):
    mt = args.get('modificationType', 0)
    if mt & _MOD_INDICATOR and _job['pending'] is not None:
        _run_job(args)
    if not mt & _MOD_TEXT or not _state['installed'] or _state['closing']:
        return
    try:
        ed = editor
        bid = notepad.getCurrentBufferID()
        total = ed.getLength()
        _known_len[bid] = total
        if bid in _cleared:
            return               # being refilled; the next screen update reapplies
        if total == 0 and not mt & _MOD_INSERT:
            # Emptied (select-all + delete): Scintilla drops every marker with
            # the text. Keep the record; the next screen update with text puts
            # the strikes back on the matching lines (so undo brings them back).
            if _has_record(bid):
                _cleared.add(bid)
            return
        if ed.markerNext(0, _state['bit']) == -1:
            return               # nothing struck in this file
        pos = min(args.get('position', 0), total)
        added = args.get('length', 0) if mt & _MOD_INSERT else 0
        _sync_range(ed, ed.lineFromPosition(pos),
                    ed.lineFromPosition(min(pos + added, total)))
        _dirty.add(bid)
        # Record now, at most every CAPTURE_GAP seconds, so a Replace All over
        # thousands of lines stays fast; the screen update after it records the rest.
        if time.time() - _last_capture.get(bid, 0) >= CAPTURE_GAP:
            _capture_and_save(bid)
    except Exception as exc:
        _log_error('edit', exc)


def _on_update_ui(args):
    if not _state['installed'] or _state['closing']:
        return
    try:
        ed = editor
        if _view_needs_setup(ed):
            _setup_view(ed)
        bid = notepad.getCurrentBufferID()
        if _toggling.get(bid):
            return               # mid-toggle: the record catches up when it ends
        length = ed.getLength()
        if bid in _cleared:
            ed.markerDeleteAll(_state['marker'])
            if length:
                _cleared.discard(bid)
                _apply_saved(ed, bid)
                _capture_and_save(bid)
        elif bid not in _loaded:
            _apply_saved(ed, bid)
        elif _known_len.get(bid, length) != length and _bid_key.get(bid):
            # Text changed without an edit we saw: the file was reloaded.
            ed.markerDeleteAll(_state['marker'])
            _apply_saved(ed, bid)
            _capture_and_save(bid)
        elif _has_record(bid) and ed.markerNext(0, _state['bit']) == -1:
            # Strikes on record but none on screen: the file was reloaded from
            # disk (Notepad++ detaches the view while it reloads, so no edit
            # was seen). Put them back on the lines with the same text.
            _apply_saved(ed, bid)
            _capture_and_save(bid)
        elif bid in _dirty or _bid_key.get(bid) != _key_for(bid):
            _capture_and_save(bid)   # end of a fast batch of edits, or renamed
        _known_len[bid] = ed.getLength()
    except Exception as exc:
        _log_error('update', exc)


def _rename_record(bid):
    """Move bid's record to its current name (saved as a file, or renamed).
    Needs no editor access, so it works for a tab that is not on screen."""
    old, new = _bid_key.get(bid), _key_for(bid)
    if not old or not new or old == new:
        return False
    _bid_key[bid] = new
    with _store_lock:
        files = _store['files']
        entry = files.pop(old, None)
        if entry is None:
            return False
        files[new] = entry
    if _DEBUG:
        _log(u'renamed {0} -> {1}'.format(old, new))
    return True


def _on_file_saved(args):
    try:
        bid = args.get('bufferID')
        changed = _rename_record(bid)
        if bid == notepad.getCurrentBufferID():
            changed = _capture(bid) or changed
        _saver.flush(force=changed)
    except Exception as exc:
        _log_error('file saved', exc)


def _on_file_renamed(args):
    try:
        if _rename_record(args.get('bufferID')):
            _saver.flush(force=True)
    except Exception as exc:
        _log_error('file renamed', exc)


def _on_before_close(args):
    if _state['closing']:
        return
    try:
        bid = args.get('bufferID')
        changed = bid == notepad.getCurrentBufferID() and _capture(bid)
        _saver.flush(force=changed)
    except Exception as exc:
        _log_error('file close', exc)


def _on_file_closed(args):
    bid = args.get('bufferID')
    key = _bid_key.pop(bid, None)
    for group in (_loaded, _dirty, _cleared):
        group.discard(bid)
    _known_len.pop(bid, None)
    _last_capture.pop(bid, None)
    # An unsaved tab closed by the user (not by exiting) is gone for good.
    if _state['closing'] or not key or not key.startswith(_UNTITLED):
        return
    try:
        if _forget(key):
            _saver.flush(force=True)
    except Exception as exc:
        _log_error('file closed', exc)


def _on_before_shutdown(args):
    # Notepad++ is about to close every tab (it saves the session first).
    # Record the tab on screen, write the file, and ignore the tab closing
    # that follows, so unsaved tabs keep their strikes for the next start.
    try:
        bid = notepad.getCurrentBufferID()
        if bid in _dirty:
            _capture(bid)
    except Exception as exc:
        _log_error('shutdown', exc)
    _state['closing'] = True
    try:
        _saver.flush(force=True)
    except Exception as exc:
        _log_error('shutdown', exc)


def _on_cancel_shutdown(args):
    _state['closing'] = False


def _on_shutdown(args):
    _state['closing'] = True
    try:
        _saver.flush(force=True)
    except Exception as exc:
        _log_error('shutdown', exc)


# ---- public ------------------------------------------------------------------
def toggle_lines(lines, ref_line=None):
    """Strike or clear the given lines; ref_line decides which way."""
    install()
    ed = editor
    if ref_line is None:
        ref_line = lines[0]
    strike = not ed.markerGet(ref_line) & _state['bit']
    bid = notepad.getCurrentBufferID()
    # When the Toggle menu command runs on Python Script's own thread (no bell, or
    # an empty file: see toggle_current), Notepad++ can redraw part-way through. Clearing a file's last strikes would then look
    # like a reload (strikes on record, none on screen) and _on_update_ui would
    # put them back. It skips this buffer until the record matches the screen
    # again. A count, not a flag: a column click can run inside a Toggle.
    with _toggling_lock:
        _toggling[bid] = _toggling.get(bid, 0) + 1
    try:
        _cleared.discard(bid)    # acting on what is on screen now
        _set_lines(ed, lines, strike)
        _known_len[bid] = ed.getLength()
        _capture_and_save(bid, now=True)
    finally:
        with _toggling_lock:
            if _toggling.get(bid, 0) > 1:
                _toggling[bid] -= 1
            else:
                _toggling.pop(bid, None)
    return strike


def toggle_current():
    """Keyboard command: toggle the caret line, or every selected line."""
    install()
    bell = _state['bell']
    if bell is None or _kernel32.GetCurrentThreadId() == _state['gui_thread']:
        return _toggle_here()
    # Python Script runs this command on its own thread. Run from there, every
    # editor call lets Notepad++ repaint (about 27 s for 1,000 lines), and a click,
    # a tab switch or a screen update can land between two calls. So the work is
    # handed to the Notepad++ thread (see _ring), which runs it in one piece.
    for _ in range(2):
        job = _ring(bell)
        if job is None:
            break
        if job['claimed']:
            job['done'].wait(60)
            return job['result']
    return _toggle_here()            # no signal came back (an empty file): run it here


def _ring(bell):
    """Flip the hidden "bell" indicator at the start of the file. Notepad++ calls
    _on_modified on its own thread before the flip returns, and that runs the job
    (_run_job). Only this function changes the bell, so the change is one call and
    nothing has to be cleared after it. Returns the job, or None for an empty file."""
    ed = editor
    if ed.getLength() < 1:
        return None
    job = {'claimed': False, 'done': threading.Event(), 'result': None}
    with _job_lock:
        _job['pending'] = job
    try:
        on = ed.indicatorValueAt(bell, 0)
        ed.setIndicatorCurrent(bell)
        if on:
            ed.indicatorClearRange(0, 1)
        else:
            ed.indicatorFillRange(0, 1)
    finally:
        with _job_lock:
            if _job['pending'] is job:
                _job['pending'] = None
    return job


def _toggle_here():
    ed = editor
    selected = _selected_lines(ed)
    caret = ed.lineFromPosition(ed.getCurrentPos())
    return toggle_lines(selected, caret if caret in set(selected) else selected[0])


def _run_job(args):
    """On the Notepad++ thread: run the Toggle command's pending job if this
    indicator change is its bell (see _ring)."""
    with _job_lock:
        job = _job['pending']
        if job is None or job['claimed']:
            return
        try:                     # the indicator just changed is the current one
            rung = args.get('position', -1) == 0 and editor.getIndicatorCurrent() == _state['bell']
        except Exception:
            rung = False
        if not rung:
            return               # some other indicator change
        job['claimed'] = True
        _job['pending'] = None   # the job's own indicator changes must not run it again
    try:
        job['result'] = _toggle_here()
    except Exception as exc:
        _log_error('toggle', exc)
    finally:
        job['done'].set()


def struck_lines():
    """Line numbers struck in the current file (0-based)."""
    bit, out = _state['bit'], []
    ln = editor.markerNext(0, bit)
    while ln != -1:
        out.append(ln)
        ln = editor.markerNext(ln + 1, bit)
    return out


def _session_file():
    """Notepad++'s session.xml: in the -settingsDir folder when one is given,
    else in the folder above plugins\\config (a cloud folder never holds it)."""
    paths = []
    npp = _npp_hwnd()
    if npp:
        buf = ctypes.create_unicode_buffer(1024)
        if _user32.SendMessageW(npp, _NPPM_GETNPPSETTINGSDIRPATH, 1023,
                                ctypes.addressof(buf)) > 0 and buf.value:
            paths.append(os.path.join(buf.value, u'session.xml'))
    paths.append(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(STORE))),
                              u'session.xml'))
    for path in paths:
        if os.path.isfile(path):
            return path
    return None


def _session_names():
    """Tab names in Notepad++'s saved session, or None if it can't be read."""
    path = _session_file()
    if path is None:
        return None
    try:
        with io.open(path, 'r', encoding='utf-8-sig') as f:
            text = f.read()
    except (IOError, OSError, ValueError):
        return None
    return set(_xml_unescape(m.group(1), {'&quot;': '"', '&apos;': "'"})
               for m in re.finditer(u'<File\\b[^>]*?\\bfilename="([^"]*)"', text))


def _purge_untitled():
    """Drop records of unsaved tabs that are neither open nor in the saved
    session (closed without saving in an earlier run). Runs once at start."""
    session = _session_names()
    if session is None:
        return                   # can't tell what is stale; keep everything
    keep = set(_UNTITLED + _text(n) for n in session if n and not os.path.isabs(n))
    for entry in notepad.getFiles():
        key = _key_for(entry[1])
        if key:
            keep.add(key)
    with _store_lock:
        files = _store['files']
        stale = [k for k in files if k.startswith(_UNTITLED) and k not in keep]
        for k in stale:
            del files[k]
    if stale:
        _write_store()
        _log(u'dropped {0} closed unsaved tab(s): {1}'.format(len(stale), u', '.join(stale)))


def install():
    """Set everything up once; later calls do nothing."""
    if _state['installed']:
        return True
    try:
        marker = notepad.allocateMarker(1)
        if marker is None or marker is False:
            marker = FALLBACK_MARKER
        npp = _npp_hwnd()
        count = 2 if GREY_TEXT else 1
        indics = _allocate_indicators(npp, count + 1)     # the last one is the bell
        if indics:
            bell, indics = indics[count], indics[:count]
        else:                        # no allocation: no bell (see toggle_current)
            bell, indics = None, FALLBACK_INDICATORS[:count]
        width = max(MARGIN_MIN_WIDTH,
                    editor1.textWidth(_STYLE_LINENUMBER, 'W') + 6)
        _state.update(marker=int(marker), bit=1 << int(marker),
                      indics=indics, width=width, margin=_choose_margin(), bell=bell,
                      gui_thread=_user32.GetWindowThreadProcessId(npp, None) if npp else None)
        for ed in (editor1, editor2):
            _setup_view(ed)
        if npp:
            for sci in _scintilla_windows(npp):
                _user32.SendMessageW(sci, _SCI_INDICSETSTROKEWIDTH,
                                     indics[0], STROKE_WIDTH)
        _load_store()
        editor.callbackSync(_on_margin_click, [SCINTILLANOTIFICATION.MARGINCLICK])
        editor.callbackSync(_on_modified, [SCINTILLANOTIFICATION.MODIFIED])
        editor.callbackSync(_on_update_ui, [SCINTILLANOTIFICATION.UPDATEUI])
        notepad.callback(_on_file_saved, [NOTIFICATION.FILESAVED])
        notepad.callback(_on_file_renamed, [NOTIFICATION.FILERENAMED])
        notepad.callback(_on_before_close, [NOTIFICATION.FILEBEFORECLOSE])
        notepad.callback(_on_file_closed, [NOTIFICATION.FILECLOSED])
        notepad.callback(_on_before_shutdown, [NOTIFICATION.BEFORESHUTDOWN])
        notepad.callback(_on_cancel_shutdown, [NOTIFICATION.CANCELSHUTDOWN])
        notepad.callback(_on_shutdown, [NOTIFICATION.SHUTDOWN])
        try:
            _purge_untitled()
        except Exception as exc:
            _log_error('purge', exc)
        _state['installed'] = True
        _apply_saved(editor, notepad.getCurrentBufferID())
        console.write('[strike_lines] {0} ready: column {1}, marker {2}, indicators {3}\n'
                      .format(__version__, _state['margin'], marker,
                              ', '.join(str(i) for i in indics)))
        _log(u'started {0}, column {1}'.format(__version__, _state['margin']))
        try:
            import strike_lines_update
            strike_lines_update.schedule()
        except Exception as exc:     # the column works without the update check
            _log_error('update check', exc)
        return True
    except Exception as exc:
        _log_error('install', exc)
        return False


if __name__ == '__main__':
    # Run as a script from the menu: use the one shared module copy, so the
    # callbacks are never registered twice.
    import strike_lines as _shared
    _shared.install()

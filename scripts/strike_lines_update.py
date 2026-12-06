# -*- coding: utf-8 -*-
# StrikeLines: a strike-through column for Notepad++
# Copyright (c) 2026 dariusoh
# Released under the MIT License (see LICENSE).
# https://github.com/dariusoh/StrikeLines
"""
Update check for StrikeLines (Python Script 2.x, Python 2.7).

At most once a day, a few seconds after Notepad++ starts, it reads the newest
release's latest.json from GitHub. If that names a newer version, it asks once
whether to install it. Installing downloads the release zip, checks its size
and SHA-256 against latest.json, keeps a copy of the current files in
<plugin config>\\strikelines_backup\\<version>\\ and puts the new files in place.
Nothing downloaded runs until Notepad++ is restarted.

The request is one HTTPS GET of a fixed address with the header
"User-Agent: StrikeLines/<version>"; it sends nothing about you or your files.
Turn the daily check off with check_updates = off in strikelines.ini
(Plugins > Python Script > Scripts > StrikeLines - Settings).
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
import urllib2
import zipfile

import strike_lines

MANIFEST_URL = 'https://github.com/dariusoh/StrikeLines/releases/latest/download/latest.json'
DOWNLOAD_PREFIX = 'https://github.com/dariusoh/StrikeLines/releases/download/'
FIRST_DELAY = 15                 # seconds after start before the daily check
CHECK_EVERY = 20 * 3600          # at most one automatic check per 20 hours
TIMEOUT = 10                     # seconds per request
MANIFEST_MAX = 64 * 1024         # bytes
ZIP_MAX = 2 * 1024 * 1024        # bytes, the download
FILE_MAX = 1024 * 1024           # bytes, one unpacked file
TOTAL_MAX = 4 * 1024 * 1024      # bytes, all unpacked files
NOTES_MAX = 600                  # characters of release notes shown

# Only files with these names are ever written, and only into the scripts folder.
NAME_RE = re.compile(r'(strike_lines(_[a-z]+)?|StrikeLines - [A-Za-z ]+)\.py\Z')
_VERSION_RE = re.compile(r'\d+(\.\d+){0,3}\Z')
_ASSET_RE = re.compile(r'v(\d+(\.\d+){0,3})/StrikeLines-(\d+(\.\d+){0,3})\.zip\Z')
_SHA_RE = re.compile(r'[0-9a-f]{64}\Z')

CFG = os.path.dirname(strike_lines.STORE)
SCRIPTS = os.path.dirname(os.path.abspath(strike_lines._text(strike_lines.__file__)))
INI = os.path.join(CFG, u'strikelines.ini')
STATE = os.path.join(CFG, u'strikelines_update.json')
BACKUP = os.path.join(CFG, u'strikelines_backup')
TITLE = u'StrikeLines'

_DEFAULT_INI = u"""[StrikeLines]
; on: once a day, ask GitHub whether a newer StrikeLines is out and offer it.
;     One HTTPS request to github.com; nothing about you or your files is sent.
; off: never ask on its own. "StrikeLines - Check for Updates" still works.
check_updates = on
"""

MB_OK, MB_YESNO = 0x0, 0x4
MB_ICONWARNING, MB_ICONINFORMATION = 0x30, 0x40
MB_DEFBUTTON2, MB_SETFOREGROUND = 0x100, 0x10000
IDYES = 6
_MOVEFILE_REPLACE_EXISTING, _MOVEFILE_WRITE_THROUGH = 0x1, 0x8

_user32 = ctypes.WinDLL('user32')
_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
_user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
_user32.MessageBoxW.restype = ctypes.c_int
_kernel32.MoveFileExW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
_kernel32.MoveFileExW.restype = wt.BOOL

_busy = threading.Lock()         # one check or install at a time
_session = {'started': False, 'installed': None}


class UpdateError(Exception):
    """A failure to show the user as it is."""


def _log(text):
    strike_lines._log(u'update: ' + text)


def _err(exc):
    """A failure as text. Windows error messages come in the local code page."""
    try:
        return unicode(exc)
    except UnicodeError:
        try:
            return str(exc).decode('mbcs', 'replace')
        except UnicodeError:
            return repr(exc).decode('ascii', 'replace')


def _box(text, flags):
    """A message box on top of Notepad++ (called from a worker thread)."""
    return _user32.MessageBoxW(strike_lines._npp_hwnd(), text, TITLE, flags | MB_SETFOREGROUND)


# ---- files -------------------------------------------------------------------
def replace_file(src, dst):
    """Move src over dst in one step."""
    if not _kernel32.MoveFileExW(src, dst, _MOVEFILE_REPLACE_EXISTING | _MOVEFILE_WRITE_THROUGH):
        raise ctypes.WinError(ctypes.get_last_error())


def write_file(path, data):
    """Write bytes to path through a temporary file, so a failure leaves the
    old file whole."""
    tmp = path + u'.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    replace_file(tmp, path)


def _load_state():
    try:
        with io.open(STATE, 'r', encoding='utf-8') as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (IOError, OSError, ValueError):
        return {}


def _save_state(state):
    write_file(STATE, json.dumps(state, indent=1, sort_keys=True).encode('utf-8'))


def settings_file():
    """strikelines.ini, created with the defaults if missing."""
    if not os.path.exists(INI):
        write_file(INI, _DEFAULT_INI.replace(u'\n', u'\r\n').encode('utf-8'))
    return INI


def updates_on():
    try:
        with io.open(settings_file(), 'r', encoding='utf-8-sig') as f:
            text = f.read()
    except (IOError, OSError, ValueError):
        return True
    m = re.search(r'^\s*check_updates\s*=\s*(\w+)', text, re.M | re.I)
    return not (m and m.group(1).lower() in ('off', 'no', 'false', '0'))


def _version_tuple(text):
    if not _VERSION_RE.match(text or ''):
        raise UpdateError(u'Not a version number: {0!r}'.format(text))
    return tuple(int(x) for x in text.split('.'))


def disk_version():
    """The version of the strike_lines.py now on disk (may differ from the one
    running until Notepad++ restarts)."""
    with io.open(os.path.join(SCRIPTS, u'strike_lines.py'), 'r', encoding='utf-8') as f:
        m = re.search(r"^__version__ = '([0-9.]+)'", f.read(), re.M)
    if not m:
        raise UpdateError(u'Cannot tell which StrikeLines version is installed.')
    return m.group(1)


# ---- network -----------------------------------------------------------------
def _get(url, limit):
    req = urllib2.Request(url, headers={'User-Agent': 'StrikeLines/' + strike_lines.__version__})
    resp = urllib2.urlopen(req, timeout=TIMEOUT)
    try:
        data = resp.read(limit + 1)
    finally:
        resp.close()
    if len(data) > limit:
        raise UpdateError(u'The download is larger than expected; nothing was changed.')
    return data


def _fetch_manifest():
    try:
        info = json.loads(_get(MANIFEST_URL, MANIFEST_MAX).decode('utf-8'))
    except ValueError:
        raise UpdateError(u'The release information could not be read.')
    if not isinstance(info, dict):
        raise UpdateError(u'The release information could not be read.')
    version = info.get('version')
    _version_tuple(version)
    z = info.get('zip') if isinstance(info.get('zip'), dict) else {}
    url, sha, size = z.get('url'), z.get('sha256'), z.get('size')
    if not isinstance(url, basestring) or not url.startswith(DOWNLOAD_PREFIX):
        raise UpdateError(u'The release points somewhere unexpected; nothing was changed.')
    m = _ASSET_RE.match(url[len(DOWNLOAD_PREFIX):])
    if not m or m.group(1) != version or m.group(3) != version:
        raise UpdateError(u'The release points somewhere unexpected; nothing was changed.')
    if not isinstance(sha, basestring) or not _SHA_RE.match(sha):
        raise UpdateError(u'The release has no valid checksum; nothing was changed.')
    if not isinstance(size, (int, long)) or not 0 < size <= ZIP_MAX:
        raise UpdateError(u'The release has no valid size; nothing was changed.')
    notes = info.get('notes') if isinstance(info.get('notes'), basestring) else u''
    return {'version': version, 'url': url, 'sha256': sha, 'size': size,
            'notes': notes.strip()[:NOTES_MAX]}


# ---- install -----------------------------------------------------------------
def _unpack(data, version):
    """The allowed script files in the zip, as {name: bytes}."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        files, total = {}, 0
        for info in zf.infolist():
            if not info.filename.startswith('scripts/'):
                continue
            name = info.filename[len('scripts/'):]
            if not NAME_RE.match(name):
                continue
            if name in files:
                raise UpdateError(u'The download lists {0} twice; nothing was changed.'.format(name))
            total += info.file_size
            if info.file_size > FILE_MAX or total > TOTAL_MAX:
                raise UpdateError(u'The download unpacks larger than expected; nothing was changed.')
            f = zf.open(info)
            try:
                body = f.read(FILE_MAX + 1)
            finally:
                f.close()
            if len(body) > FILE_MAX:
                raise UpdateError(u'The download unpacks larger than expected; nothing was changed.')
            files[name] = body
    except zipfile.BadZipfile:
        raise UpdateError(u'The download is not a valid zip; nothing was changed.')
    for need in ('strike_lines.py', 'strike_lines_update.py'):
        if need not in files:
            raise UpdateError(u'The download has no {0}; nothing was changed.'.format(need))
    m = re.search(br"^__version__ = '([0-9.]+)'", files['strike_lines.py'], re.M)
    if not m or m.group(1).decode('ascii') != version:
        raise UpdateError(u'The download is not version {0}; nothing was changed.'.format(version))
    return files


def _order(name):
    """Move order: the updater first, then the module, then the menu scripts, so
    an interrupted install always leaves an updater that can finish it."""
    return ({'strike_lines_update.py': 0, 'strike_lines.py': 1}.get(name, 2), name)


def _read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def _sha_of(path):
    try:
        return hashlib.sha256(_read_bytes(path)).hexdigest()
    except (IOError, OSError):
        return None


def _restore(names, created, backup_dir):
    """Put back the files from backup_dir and remove the ones the update added.
    Each file is replaced in one step, and only if it differs from its copy."""
    problems = []
    for name in names:
        path = os.path.join(SCRIPTS, name)
        try:
            if name in created:
                if os.path.exists(path):
                    os.remove(path)
            else:
                old = _read_bytes(os.path.join(backup_dir, name))
                if not os.path.exists(path) or _read_bytes(path) != old:
                    write_file(path, old)
        except (IOError, OSError, WindowsError) as exc:
            problems.append(u'{0}: {1}'.format(name, _err(exc)))
    return problems


def _undo(state, pending):
    """Roll back an install: mark the journal first, so an interrupted undo is
    finished at the next start; keep it while any file could not be put back."""
    pending = dict(pending, undo=True)
    state['pending'] = pending
    try:
        _save_state(state)
    except Exception as exc:
        _log(u'could not mark the update for undo: {0!r}'.format(exc))
    backup_dir = pending.get('backup', u'')
    if os.path.isdir(backup_dir):
        problems = _restore(pending['names'], pending['created'], backup_dir)
    else:
        problems = [u'no backup in {0}'.format(backup_dir)]
    _clear_staged(pending['names'])
    _drop_bytecode(pending['names'])
    if not problems or not os.path.isdir(backup_dir):
        state.pop('pending', None)
    _save_state(state)
    return problems


def _clear_staged(names):
    for name in names:
        for suffix in (u'.new', u'.new.tmp'):
            try:
                os.remove(os.path.join(SCRIPTS, name) + suffix)
            except OSError:
                pass


def _drop_bytecode(names):
    for name in names:
        try:
            os.remove(os.path.join(SCRIPTS, name) + u'c')
        except OSError:
            pass


def _install(manifest, have):
    version = manifest['version']
    data = _get(manifest['url'], ZIP_MAX)
    if len(data) != manifest['size'] or hashlib.sha256(data).hexdigest() != manifest['sha256']:
        raise UpdateError(u'The download did not match the release checksum; nothing was changed.')
    files = _unpack(data, version)
    names = sorted(files, key=_order)
    created = [n for n in names if not os.path.exists(os.path.join(SCRIPTS, n))]

    # 1. keep the current files
    backup_dir = os.path.join(BACKUP, have)
    if os.path.exists(backup_dir):
        backup_dir = os.path.join(BACKUP, u'{0}_{1}'.format(have, time.strftime('%Y%m%d-%H%M%S')))
    os.makedirs(backup_dir)
    for name in names:
        if name not in created:
            shutil.copy2(os.path.join(SCRIPTS, name), os.path.join(backup_dir, name))

    # 2. stage every new file next to the old one, and 3. note what is about to
    # move, with each new file's checksum, so an install cut off by Notepad++
    # closing is finished (or undone) at the next start
    state = _load_state()
    pending = {'version': version, 'names': names, 'created': created, 'backup': backup_dir,
               'sha256': dict((n, hashlib.sha256(files[n]).hexdigest()) for n in names)}
    try:
        for name in names:
            write_file(os.path.join(SCRIPTS, name) + u'.new', files[name])
        state['pending'] = pending
        _save_state(state)
    except Exception:
        _clear_staged(names)
        raise

    # 4. move them in
    try:
        for name in names:
            path = os.path.join(SCRIPTS, name)
            replace_file(path + u'.new', path)
    except Exception as exc:
        problems = _undo(state, pending)
        _log(u'install of {0} failed and was undone: {1!r} {2}'.format(version, exc, problems))
        if problems:
            raise UpdateError(u'Installing {0} failed ({1}), and some files could not be put back: '
                              u'{2}. Copies of the old files are in {3}; StrikeLines tries again '
                              u'when Notepad++ starts.'.format(version, _err(exc), u'; '.join(problems),
                                                              backup_dir))
        raise UpdateError(u'Installing {0} failed ({1}); the old files were put back.'
                          .format(version, _err(exc)))
    state.pop('pending', None)
    _save_state(state)
    _drop_bytecode(names)
    _session['installed'] = version
    _log(u'installed {0} over {1}; backup in {2}'.format(version, have, backup_dir))


def _finish_pending():
    """Finish an install that was cut off (Notepad++ closed while files moved),
    or finish undoing one. Every file must end up with the checksum the journal
    names; otherwise the old files are put back, so versions never mix."""
    state = _load_state()
    pending = state.get('pending')
    if not isinstance(pending, dict):
        return
    names = [n for n in pending.get('names', []) if isinstance(n, basestring) and NAME_RE.match(n)]
    created = [n for n in pending.get('created', []) if n in names]
    shas = pending.get('sha256') if isinstance(pending.get('sha256'), dict) else {}
    version = pending.get('version', u'?')
    pending = dict(pending, names=names, created=created)
    try:
        if pending.get('undo'):
            raise UpdateError(u'it was being undone')
        for name in sorted(names, key=_order):
            path = os.path.join(SCRIPTS, name)
            if os.path.exists(path + u'.new'):
                replace_file(path + u'.new', path)
        wrong = [n for n in names if not shas.get(n) or _sha_of(os.path.join(SCRIPTS, n)) != shas[n]]
        if wrong:
            raise UpdateError(u'not as released: ' + u', '.join(wrong))
    except Exception as exc:
        problems = _undo(state, pending)
        _log(u'interrupted install of {0} undone: {1!r} {2}'.format(version, exc, problems))
        if problems:
            message = (u'An interrupted StrikeLines update could not be finished ({0}), and some '
                       u'files could not be put back: {1}. Copies of the old files are in {2}.'
                       .format(_err(exc), u'; '.join(problems), pending.get('backup', u'')))
        else:
            message = (u'An interrupted StrikeLines update could not be finished ({0}). '
                       u'The old files were put back. Restart Notepad++.'.format(_err(exc)))
    else:
        state.pop('pending', None)
        _save_state(state)
        _drop_bytecode(names)
        _session['installed'] = version
        _log(u'finished the interrupted install of {0}'.format(version))
        message = u'StrikeLines {0} finished installing. Restart Notepad++ to use it.'.format(version)
    _box(message, MB_OK | MB_ICONINFORMATION)


# ---- the check ---------------------------------------------------------------
def _check(manual):
    if not _busy.acquire(False):
        if manual:
            _box(u'An update check is already running.', MB_OK | MB_ICONINFORMATION)
        return
    try:
        _check_locked(manual)
    except Exception as exc:
        _log(u'check failed: {0!r}'.format(exc))
        if manual:
            _box(u'The update check failed:\n\n{0}'.format(_err(exc)), MB_OK | MB_ICONWARNING)
    finally:
        _busy.release()


def _check_locked(manual):
    if _session['installed']:
        if manual:
            _box(u'StrikeLines {0} is installed. Restart Notepad++ to use it.'
                 .format(_session['installed']), MB_OK | MB_ICONINFORMATION)
        return
    state = _load_state()
    if not manual:
        if not updates_on():
            return
        last = state.get('last_check', 0)
        now = time.time()
        if isinstance(last, (int, long, float)) and 0 <= now - last < CHECK_EVERY:
            return
        state['last_check'] = now
        _save_state(state)
    manifest = _fetch_manifest()
    have = disk_version()
    version = manifest['version']
    _log(u'latest {0}, have {1}{2}'.format(version, have, u' (asked)' if manual else u''))
    if _version_tuple(version) <= _version_tuple(have):
        if manual:
            _box(u'You have the latest StrikeLines ({0}).'.format(have), MB_OK | MB_ICONINFORMATION)
        return
    if not manual and state.get('notified_version') == version:
        return                   # asked once already; the menu item still offers it
    state['notified_version'] = version
    _save_state(state)
    notes = u'\n\n' + manifest['notes'] if manifest['notes'] else u''
    answer = _box(u'StrikeLines {0} is available (you have {1}).{2}\n\n'
                  u'Install it now? Notepad++ needs a restart afterwards.\n\n'
                  u'(Daily checks can be turned off: Plugins > Python Script > Scripts > '
                  u'StrikeLines - Settings.)'.format(version, have, notes),
                  MB_YESNO | MB_ICONINFORMATION | MB_DEFBUTTON2)
    if answer != IDYES:
        _log(u'{0} declined'.format(version))
        return
    try:
        _install(manifest, have)
    except UpdateError as exc:
        _box(_err(exc), MB_OK | MB_ICONWARNING)
        return
    except Exception as exc:
        _log(u'install failed: {0!r}'.format(exc))
        _box(u'Installing StrikeLines {0} failed: {1}'.format(version, _err(exc)), MB_OK | MB_ICONWARNING)
        return
    _box(u'StrikeLines {0} is installed. Restart Notepad++ to use it.'.format(version),
         MB_OK | MB_ICONINFORMATION)


def _run_auto():
    with _busy:
        try:
            _finish_pending()
        except Exception as exc:
            _log(u'finishing an interrupted install failed: {0!r}'.format(exc))
    time.sleep(FIRST_DELAY)
    _check(manual=False)


def _start(target, *args):
    t = threading.Thread(target=target, args=args, name='StrikeLines update')
    t.daemon = True
    t.start()


def schedule():
    """Called once from strike_lines.install(): the daily check, in the background."""
    if _session['started']:
        return
    _session['started'] = True
    _start(_run_auto)


def check_now():
    """Menu: check at once, whatever the settings say, and always answer."""
    _start(_check, True)

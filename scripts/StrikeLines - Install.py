# -*- coding: utf-8 -*-
# StrikeLines: a strike-through column for Notepad++
# Copyright (c) 2026 dariusoh
# Released under the MIT License (see LICENSE).
#
# Run once after copying the StrikeLines files into your Python Script folder:
# Plugins > Python Script > Scripts > StrikeLines - Install.
#  - adds a few lines to your startup.py so the column starts with Notepad++
#    (the old file is kept as startup.py.strikelines-bak)
#  - makes Python Script run startup.py when Notepad++ starts, and puts
#    "StrikeLines - Toggle" on the Python Script menu so it can have a shortcut
#    (the old settings are kept as PythonScriptStartup.cnf.strikelines-bak)
#  - turns the column on now
import os

from Npp import notepad, MESSAGEBOXFLAGS

import strike_lines
import strike_lines_update as upd

BEGIN = b'# --- StrikeLines (start) ---'
END = b'# --- StrikeLines (end) ---'
BLOCK = [
    BEGIN,
    b'try:',
    b'    import strike_lines',
    b'    strike_lines.install()',
    b'except Exception as _strikelines_error:',
    b'    from Npp import console',
    b"    console.writeError('StrikeLines did not start: %s\\n' % _strikelines_error)",
    END,
]


def _read(path):
    """The file's bytes, or None if it does not exist. A file that exists but
    cannot be read raises, so it is never replaced without a backup."""
    if not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        return f.read()


def _save(path, old, new):
    """Keep the old file as <name>.strikelines-bak, then replace it in one step."""
    if old is not None:
        upd.write_file(path + u'.strikelines-bak', old)
    upd.write_file(path, new)


def _add_startup_block(path):
    old = _read(path)
    text = old or b''
    if BEGIN in text:
        return False
    eol = b'\r\n' if (b'\r\n' in text or not text) else b'\n'
    if text and not text.endswith(b'\n'):
        text += eol
    _save(path, old, text + eol + eol.join(BLOCK) + eol)
    return True


def _set_startup_settings(path, toggle_script):
    old = _read(path)
    lines = (old or b'').splitlines()
    item = b'ITEM/' + toggle_script.encode('utf-8')
    out, seen = [], False
    for line in lines:
        if line.startswith(b'SETTING/STARTUP/'):
            if not seen:
                out.append(b'SETTING/STARTUP/ATSTARTUP')
                seen = True
        else:
            out.append(line)
    if not seen:
        out.insert(0, b'SETTING/STARTUP/ATSTARTUP')
    if not any(line.lower() == item.lower() for line in out):
        out.append(item)
    new = b'\r\n'.join(out) + b'\r\n'
    if old is not None and new == old:
        return False
    _save(path, old, new)
    return True


def main():
    cfg = strike_lines._text(notepad.getPluginConfigDir())
    user_scripts = os.path.join(cfg, u'PythonScript', u'scripts')
    if os.path.normcase(os.path.abspath(upd.SCRIPTS)) != os.path.normcase(os.path.abspath(user_scripts)):
        notepad.messageBox(
            (u'The StrikeLines files are in\n{0}\n\nPlease move them to your own scripts folder:\n{1}\n\n'
             u'then run StrikeLines - Install again.').format(upd.SCRIPTS, user_scripts).encode('utf-8'),
            'StrikeLines', MESSAGEBOXFLAGS.OK)
        return
    startup = os.path.join(user_scripts, u'startup.py')
    cnf = os.path.join(cfg, u'PythonScriptStartup.cnf')
    for path in (startup, cnf):
        try:
            _read(path)
        except (IOError, OSError) as exc:
            notepad.messageBox((u'StrikeLines could not read\n{0}\n\n{1}\n\nNothing was changed.')
                               .format(path, upd._err(exc)).encode('utf-8'), 'StrikeLines', MESSAGEBOXFLAGS.OK)
            return
    added = _add_startup_block(startup)
    changed = _set_startup_settings(cnf, os.path.join(user_scripts, u'StrikeLines - Toggle.py'))
    upd.settings_file()
    started = strike_lines.install()
    lines = [u'StrikeLines is installed.' if (added or changed) else u'StrikeLines was already installed.',
             u'',
             u'The column is on now: click left of a line to strike it through.'
             if started else u'The column did not start; see the Python Script console.',
             u'',
             u'Please restart Notepad++ once (File > Exit), and do it before opening '
             u'Python Script\'s Configuration dialog.',
             u'',
             u'To bind a key: Settings > Shortcut Mapper > Plugin commands > StrikeLines - Toggle.']
    notepad.messageBox(u'\n'.join(lines).encode('utf-8'), 'StrikeLines', MESSAGEBOXFLAGS.OK)


main()

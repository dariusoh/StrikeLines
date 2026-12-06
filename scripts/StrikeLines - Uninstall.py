# -*- coding: utf-8 -*-
# StrikeLines: a strike-through column for Notepad++
# Copyright (c) 2026 dariusoh
# Released under the MIT License (see LICENSE).
#
# Stops StrikeLines from starting with Notepad++: removes its lines from your
# startup.py (the old file is kept as startup.py.strikelines-bak) and its menu
# item. Your saved strikes and the program files stay until you delete them;
# the message lists them.
import os

from Npp import notepad, MESSAGEBOXFLAGS

import strike_lines
import strike_lines_update as upd

BEGIN = b'# --- StrikeLines (start) ---'
END = b'# --- StrikeLines (end) ---'


def _read(path):
    try:
        with open(path, 'rb') as f:
            return f.read()
    except IOError:
        return None


def _save(path, old, new):
    upd.write_file(path + u'.strikelines-bak', old)
    upd.write_file(path, new)


def _remove_startup_block(path):
    old = _read(path)
    if not old or BEGIN not in old or END not in old:
        return False
    start = old.index(BEGIN)
    end = old.index(END, start) + len(END)
    while end < len(old) and old[end:end + 1] in (b'\r', b'\n'):
        end += 1
    _save(path, old, old[:start] + old[end:])
    return True


def _remove_menu_item(path):
    old = _read(path)
    if not old:
        return False
    keep = [line for line in old.splitlines()
            if not (line.startswith(b'ITEM/') and b'StrikeLines - ' in line)]
    new = b'\r\n'.join(keep) + b'\r\n'
    if new == old:
        return False
    _save(path, old, new)
    return True


def main():
    cfg = strike_lines._text(notepad.getPluginConfigDir())
    user_scripts = os.path.join(cfg, u'PythonScript', u'scripts')
    removed = _remove_startup_block(os.path.join(user_scripts, u'startup.py'))
    _remove_menu_item(os.path.join(cfg, u'PythonScriptStartup.cnf'))
    files = sorted(n for n in os.listdir(upd.SCRIPTS) if upd.NAME_RE.match(n))
    data = [u'strikelines.json (your saved strikes)', u'strikelines.ini', u'strikelines.log',
            u'strikelines_update.json', u'strikelines_backup (folder)']
    lines = [u'StrikeLines will not start the next time Notepad++ starts.' if removed
             else u'StrikeLines was not in your startup.py.',
             u'',
             u'To remove it completely, close Notepad++ and delete these files from',
             upd.SCRIPTS + u':',
             u'  ' + u'\n  '.join(files),
             u'',
             u'and these from ' + cfg + u':',
             u'  ' + u'\n  '.join(data)]
    notepad.messageBox(u'\n'.join(lines).encode('utf-8'), 'StrikeLines', MESSAGEBOXFLAGS.OK)


main()

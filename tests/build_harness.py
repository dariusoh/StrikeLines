"""Build a portable Notepad++ copy with StrikeLines from ../scripts (fresh each run).

It reads and writes only its own copy under %TEMP%\\npptest_strike, never the
installed Notepad++ settings.

main(installed=True, updates=False, base_url=None):
  installed  write the startup.py lines and ATSTARTUP the way
             "StrikeLines - Install" does (False: leave Python Script on LAZY,
             with no startup.py, to test the install script itself)
  updates    check_updates on or off in strikelines.ini
  base_url   http://127.0.0.1:<port>: point the updater at a local test server
             (otherwise it points at a closed local port, never at GitHub)
"""
import os
import re
import shutil
import stat
import sys

from driver import NPP_DIR as DST

HERE = os.path.dirname(os.path.abspath(__file__))
SHARE_SCRIPTS = os.path.join(os.path.dirname(HERE), 'scripts')
SRC = r'C:\Program Files\Notepad++'
CFG = os.path.join(DST, 'plugins', 'Config')
SCRIPTS = os.path.join(CFG, 'PythonScript', 'scripts')
CLOSED_PORT_URL = 'http://127.0.0.1:9'          # discard port: refused at once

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


def point_updater(path, base_url, first_delay=2):
    """Rewrite the updater's addresses in a test copy (and shorten its delay)."""
    with open(path, encoding='utf-8') as f:
        text = f.read()
    text, n1 = re.subn(r"^MANIFEST_URL = '[^']*'",
                       "MANIFEST_URL = '{0}/releases/latest/download/latest.json'".format(base_url),
                       text, flags=re.M)
    text, n2 = re.subn(r"^DOWNLOAD_PREFIX = '[^']*'",
                       "DOWNLOAD_PREFIX = '{0}/releases/download/'".format(base_url), text, flags=re.M)
    text, n3 = re.subn(r'^FIRST_DELAY = \d+', 'FIRST_DELAY = {0}'.format(first_delay), text, flags=re.M)
    assert (n1, n2, n3) == (1, 1, 1), 'updater constants not found'
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def write_ini(updates):
    with open(os.path.join(CFG, 'strikelines.ini'), 'w', newline='\r\n') as f:
        f.write('[StrikeLines]\ncheck_updates = {0}\n'.format('on' if updates else 'off'))


def _force(func, path, _exc):
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)     # tests leave read-only files
    func(path)


def main(installed=True, updates=False, base_url=None):
    if os.path.exists(DST):
        shutil.rmtree(DST, onerror=_force)
    os.makedirs(DST)
    for name in ('notepad++.exe', 'langs.model.xml', 'stylers.model.xml',
                 'contextMenu.xml', 'shortcuts.xml'):
        shutil.copy2(os.path.join(SRC, name), DST)
    shutil.copytree(os.path.join(SRC, 'plugins', 'PythonScript'),
                    os.path.join(DST, 'plugins', 'PythonScript'))
    open(os.path.join(DST, 'doLocalConf.xml'), 'w').close()
    with open(os.path.join(DST, 'config.xml'), 'w', newline='\r\n') as f:
        f.write(CONFIG)
    os.makedirs(SCRIPTS)
    for name in os.listdir(SHARE_SCRIPTS):
        if name.endswith('.py'):
            shutil.copy2(os.path.join(SHARE_SCRIPTS, name), SCRIPTS)
    point_updater(os.path.join(SCRIPTS, 'strike_lines_update.py'), base_url or CLOSED_PORT_URL)
    write_ini(updates)
    with open(os.path.join(CFG, 'PythonScriptStartup.cnf'), 'w', newline='\r\n') as f:
        f.write('SETTING/STARTUP/{0}\n'.format('ATSTARTUP' if installed else 'LAZY'))
        f.write('SETTING/PREFERENCES/OPENCONSOLEONERROR/1\n')
        if installed:
            f.write('ITEM/{0}\n'.format(os.path.join(SCRIPTS, 'StrikeLines - Toggle.py')))
    if installed:
        with open(os.path.join(SCRIPTS, 'startup.py'), 'w', newline='\r\n') as f:
            f.write(STARTUP_BLOCK)
    print('built', DST, '(installed)' if installed else '(not installed)')


if __name__ == '__main__':
    sys.exit(main())

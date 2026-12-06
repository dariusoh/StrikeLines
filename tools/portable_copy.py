"""Make a separate, portable Notepad++ with StrikeLines in it.

It runs beside your everyday Notepad++ (its own settings, its own strikes) and
gets StrikeLines updates from the GitHub releases, the way other users do.

    python tools/portable_copy.py              build it, or refresh Notepad++ in it
    python tools/portable_copy.py --scripts    also copy this folder's scripts in,
                                               to try a change before releasing it

Made from your installed Notepad++ (notepad++.exe and the Python Script plugin).
The first build installs StrikeLines and the shortcuts "Notepad++ StrikeLines"
(Desktop and Start menu). Later runs refresh the Notepad++ program files and the
shortcuts; settings, strikes and installed scripts are left alone unless
--scripts is given (the scripts it replaces are kept in strikelines_dev_backup).
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_SRC = os.path.join(os.path.dirname(HERE), 'scripts')
NPP_SRC = os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'Notepad++')
DEFAULT_DIR = os.path.join(os.environ['LOCALAPPDATA'], 'Programs', 'Notepad++ StrikeLines')
NAME = 'Notepad++ StrikeLines'
ARGS = '-multiInst -titleAdd=StrikeLines'   # beside the everyday Notepad++, named in the title

PROGRAM_FILES = ('notepad++.exe', 'langs.model.xml', 'stylers.model.xml', 'contextMenu.xml',
                 'shortcuts.xml', 'LICENSE', 'readme.txt')
PROGRAM_DIRS = ('autoCompletion', 'functionList', 'localization', 'themes',
                os.path.join('plugins', 'PythonScript'))

# The same lines "StrikeLines - Install" adds, so Install and Uninstall know them.
STARTUP_BLOCK = """# --- StrikeLines (start) ---
try:
    import strike_lines
    strike_lines.install()
except Exception as _strikelines_error:
    from Npp import console
    console.writeError('StrikeLines did not start: %s\\n' % _strikelines_error)
# --- StrikeLines (end) ---
"""


def _paths(root):
    cfg = os.path.join(root, 'plugins', 'Config')
    return cfg, os.path.join(cfg, 'PythonScript', 'scripts')


def copy_program(root):
    os.makedirs(root, exist_ok=True)
    for name in PROGRAM_FILES:
        src = os.path.join(NPP_SRC, name)
        if os.path.exists(src):
            shutil.copy2(src, root)
    for name in PROGRAM_DIRS:
        src = os.path.join(NPP_SRC, name)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(root, name), dirs_exist_ok=True)
    marker = os.path.join(root, 'doLocalConf.xml')     # settings live in this folder
    if not os.path.exists(marker):
        open(marker, 'w').close()


def copy_scripts(scripts, keep_old):
    names = sorted(n for n in os.listdir(SCRIPTS_SRC) if n.endswith('.py'))
    if keep_old:
        backup = os.path.join(os.path.dirname(os.path.dirname(scripts)), 'strikelines_dev_backup',
                              time.strftime('%Y%m%d-%H%M%S'))
        os.makedirs(backup)
        for name in names:
            if os.path.exists(os.path.join(scripts, name)):
                shutil.copy2(os.path.join(scripts, name), backup)
        print('old scripts kept in', backup)
    os.makedirs(scripts, exist_ok=True)
    for name in names:
        shutil.copy2(os.path.join(SCRIPTS_SRC, name), scripts)
        try:
            os.remove(os.path.join(scripts, name + 'c'))    # stale bytecode
        except OSError:
            pass
    print('copied', len(names), 'scripts into', scripts)


def install(cfg, scripts):
    """What "StrikeLines - Install" does, for a copy that has no startup.py yet."""
    with open(os.path.join(scripts, 'startup.py'), 'w', newline='\r\n') as f:
        f.write(STARTUP_BLOCK)
    with open(os.path.join(cfg, 'PythonScriptStartup.cnf'), 'w', newline='\r\n') as f:
        f.write('SETTING/STARTUP/ATSTARTUP\n')
        f.write('ITEM/{0}\n'.format(os.path.join(scripts, 'StrikeLines - Toggle.py')))
    with open(os.path.join(cfg, 'strikelines.ini'), 'w', newline='\r\n') as f:
        f.write('[StrikeLines]\n'
                '; on: look for a new StrikeLines release at most once a day; off: only from the menu\n'
                'check_updates = on\n')


def make_shortcuts(root):
    exe = os.path.join(root, 'notepad++.exe')
    script = (
        "$ErrorActionPreference = 'Stop'; $sh = New-Object -ComObject WScript.Shell; "
        "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {{ "
        "$l = $sh.CreateShortcut((Join-Path $dir '{name}.lnk')); $l.TargetPath = '{exe}'; "
        "$l.Arguments = '{args}'; $l.WorkingDirectory = '{root}'; $l.IconLocation = '{exe},0'; "
        "$l.Description = 'Notepad++ with StrikeLines, separate from the everyday Notepad++'; "
        "$l.Save(); Write-Output $l.FullName }}"
    ).format(name=NAME, exe=exe.replace("'", "''"), args=ARGS, root=root.replace("'", "''"))
    out = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                         capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise SystemExit('shortcuts not made: ' + (out.stderr or out.stdout).strip())
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--dir', default=DEFAULT_DIR, help='where the copy lives (default: %(default)s)')
    ap.add_argument('--scripts', action='store_true',
                    help="copy this folder's scripts in (to try a change before releasing it)")
    ap.add_argument('--no-shortcuts', action='store_true', help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = os.path.abspath(args.dir)
    cfg, scripts = _paths(root)
    first = not os.path.exists(os.path.join(scripts, 'strike_lines.py'))
    try:
        copy_program(root)
    except PermissionError as exc:
        raise SystemExit('{0}\nClose {1} and run this again.'.format(exc, NAME))
    if first or args.scripts:
        copy_scripts(scripts, keep_old=not first)
    if first:
        install(cfg, scripts)
        print('StrikeLines installed in', root)
    else:
        print('Notepad++ program files refreshed in', root)
    if not args.no_shortcuts:
        for line in make_shortcuts(root):
            print('shortcut', line)
    return 0


if __name__ == '__main__':
    sys.exit(main())

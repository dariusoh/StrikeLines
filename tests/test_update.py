"""Update tests for StrikeLines, against a local test server on 127.0.0.1.

    python test_update.py          A-E2 below
    python test_update.py --net    also T: HTTPS from Python Script to github.com,
                                   with a bad-certificate control (badssl.com)

A   install from the menu (Python Script on LAZY, no startup.py yet)
B   daily check offers 1.1.0 once (No is the default) -> decline; menu check -> Yes:
    files replaced, a new script added, startup.py and stray zip entries left alone,
    backup kept; asking again says restart and sends nothing
C   restart runs 1.1.0; the daily check is throttled; a menu check says up to date
D/F daily check off -> nothing sent; bad checksum -> nothing changed;
    a read-only target -> every moved file put back, the added file removed
E   an install cut off mid-move is finished at the next start
E2  one that cannot be finished is undone
U   every shipped script compiles in Python 2.7; Settings opens the ini;
    Uninstall takes StrikeLines out of startup.py and the menu
"""
import hashlib
import io
import http.server
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import build_harness as bh
import driver as d

HERE = Path(__file__).resolve().parent
SHARE = HERE.parent
sys.path.insert(0, str(SHARE / 'tools'))
import make_release  # noqa: E402

SCRIPTS = Path(bh.SCRIPTS)
CFG = Path(bh.CFG)
STATE = CFG / 'strikelines_update.json'
BACKUP = CFG / 'strikelines_backup'
REL = Path(d.ROOT) / 'release'
NEW = '1.1.0'
HELLO = 'StrikeLines - Hello.py'
TODO = Path(d.WORK) / 'todo.txt'
MANIFEST_PATH = '/releases/latest/download/latest.json'
ZIP_PATH = '/releases/download/v{0}/StrikeLines-{0}.zip'.format(NEW)
TRAPS = [('scripts/../evil.py', b'x = 1\n'),
         ('../evil.py', b'x = 1\n'),
         ('scripts/startup.py', b'# replaced by the zip\n'),
         ('scripts/sub/strike_lines.py', b'x = 1\n'),
         ('scripts/notes.txt', b'not a script\n')]

PROBE = r'''# probe: HTTPS from Python Script's own Python
import io, json, ssl, urllib2
out = {'openssl': ssl.OPENSSL_VERSION}
def probe(key, url):
    try:
        r = urllib2.urlopen(urllib2.Request(url, headers={'User-Agent': 'StrikeLines/probe'}), timeout=20)
        out[key] = 'ok %d' % r.getcode()
    except urllib2.HTTPError as e:
        out[key] = 'http %d' % e.code
    except Exception as e:
        out[key] = 'error %r' % (e,)
probe('github_manifest', 'https://github.com/dariusoh/StrikeLines/releases/latest/download/latest.json')
probe('github_api', 'https://api.github.com/')
probe('self_signed', 'https://self-signed.badssl.com/')
probe('expired', 'https://expired.badssl.com/')
with io.open(@OUT@, 'w', encoding='utf-8') as f:
    f.write(json.dumps(out).decode('utf-8'))
'''

RESULTS = []


def check(label, got, want):
    ok = got == want
    RESULTS.append((ok, label))
    print('{0}  {1}: got {2!r}{3}'.format('PASS' if ok else 'FAIL', label, got,
                                          '' if ok else ' want {0!r}'.format(want)))
    return ok


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def snapshot():
    return {p.name: sha(p) for p in SCRIPTS.iterdir() if p.is_file() and not p.name.endswith('.pyc')}


def disk_version():
    m = re.search(r"^__version__ = '([0-9.]+)'", (SCRIPTS / 'strike_lines.py').read_text('utf-8'), re.M)
    return m.group(1) if m else None


def state():
    try:
        return json.loads(STATE.read_text('utf-8'))
    except (OSError, ValueError):
        return {}


def log_has(text):
    return any(text in line for line in d.log_tail(400))


def diagnostics(npp, tag, known=None):
    """known: one ERROR text allowed at most once (a failure the test caused on purpose)."""
    errs = [line for line in d.log_tail(400) if 'ERROR' in line]
    if known:
        check(tag + ' the known error at most once', sum(known in line for line in errs) <= 1, True)
        errs = [line for line in errs if known not in line]
    check(tag + ' no ERROR lines in strikelines.log', errs, [])
    con = npp.console_text()
    check(tag + ' no traceback in console', 'Traceback' in con or 'Error' in con, False)


def shutdown(npp):
    leftover = npp.dialogs()
    check('no box left open', [t[:60] for _, t in leftover], [])
    for h, _ in leftover:
        try:
            npp.press(h, d.IDNO if d.IDNO in npp.buttons(h) else d.IDOK)
        except RuntimeError as exc:
            print('  ' + str(exc))
    try:
        npp.close()
    except Exception:
        npp.proc.kill()          # the test copy only
        npp.proc.wait(10)


class Server(object):
    """Serves routes{path: bytes}; records every request as (path, User-Agent)."""

    def __init__(self):
        self.routes, self.hits = {}, []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append((self.path, self.headers.get('User-Agent')))
                body = outer.routes.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:{0}'.format(self.httpd.server_address[1])
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def paths(self):
        return [p for p, _ in self.hits]


def build_release(base_url):
    """Release 1.1.0 made with tools/make_release.py from a copy of this folder."""
    if REL.exists():
        shutil.rmtree(REL)
    src = REL / 'src'
    shutil.copytree(SHARE / 'scripts', src / 'scripts',
                    ignore=shutil.ignore_patterns('*.pyc', '__pycache__'))
    for name in ('README.md', 'LICENSE', 'CHANGELOG.md'):
        shutil.copy2(SHARE / name, src / name)
    bh.point_updater(str(src / 'scripts' / 'strike_lines_update.py'), base_url)
    module = src / 'scripts' / 'strike_lines.py'
    old = module.read_bytes()
    new = old.replace(b"__version__ = '1.0.0'", "__version__ = '{0}'".format(NEW).encode(), 1)
    assert new != old
    module.write_bytes(new)
    (src / 'scripts' / HELLO).write_bytes(b"# StrikeLines: a script that only a later version has.\r\n"
                                          b"from Npp import console\r\nconsole.write('hello\\n')\r\n")
    log = (src / 'CHANGELOG.md').read_text('utf-8')
    (src / 'CHANGELOG.md').write_text(log.replace('# Changelog\n', '# Changelog\n\n## {0}\n- Test release.\n'
                                                  .format(NEW), 1), 'utf-8')
    manifest = make_release.build(src, REL / 'dist', extra=TRAPS)
    return manifest, (REL / 'dist' / 'StrikeLines-{0}.zip'.format(NEW)).read_bytes(), src / 'scripts'


MY_STARTUP = b"# my own startup lines\r\nx = 1\r\n"
# Python Script itself reads startup.py when it first starts; when that read is
# refused, the IOError is left pending and comes out once in the column's first
# screen-update callback (seen with Settings as the first script too, which never
# reads startup.py). Phase A causes it on purpose.
PS_STARTUP_READ = "ERROR update: IOError(13, 'Permission denied')"


def _deny_read(path, deny):
    me = subprocess.check_output(['whoami'], text=True).strip()
    args = ['/deny', me + ':(R)'] if deny else ['/remove:d', me]
    subprocess.check_call(['icacls', str(path)] + args, stdout=subprocess.DEVNULL)


def phase_a():
    print('== A: install from the menu')
    bh.main(installed=False, updates=False)
    startup_path = SCRIPTS / 'startup.py'
    startup_path.write_bytes(MY_STARTUP)
    cnf_before = (CFG / 'PythonScriptStartup.cnf').read_bytes()
    npp = d.Npp(wait_column=False)
    try:
        check('A column off before install', npp.column_width(), 0)
        _deny_read(startup_path, True)
        try:
            npp.run_script('StrikeLines - Install')
            h, text = npp.wait_dialog('StrikeLines could not read')
            npp.press(h, d.IDOK)
        finally:
            _deny_read(startup_path, False)
        check('A unreadable startup.py: left as it was', startup_path.read_bytes(), MY_STARTUP)
        check('A unreadable startup.py: settings unchanged',
              (CFG / 'PythonScriptStartup.cnf').read_bytes(), cnf_before)
        check('A unreadable startup.py: column still off', npp.column_width(), 0)

        npp.run_script('StrikeLines - Install')
        h, text = npp.wait_dialog('StrikeLines is installed.')
        check('A box says the column is on', 'The column is on now' in text, True)
        npp.press(h, d.IDOK)
        check('A column on after install', npp.column_width() > 0, True)
        startup = startup_path.read_bytes()
        check('A startup.py has the block', b'# --- StrikeLines (start) ---' in startup
              and b'strike_lines.install()' in startup, True)
        check('A own startup lines kept first', startup.startswith(MY_STARTUP), True)
        check('A old startup.py kept', (SCRIPTS / 'startup.py.strikelines-bak').read_bytes(), MY_STARTUP)
        cnf = (CFG / 'PythonScriptStartup.cnf').read_text()
        check('A Python Script set to start with Notepad++',
              ('SETTING/STARTUP/ATSTARTUP' in cnf, 'SETTING/STARTUP/LAZY' in cnf), (True, False))
        check('A toggle on the menu', ('ITEM/' + str(SCRIPTS / 'StrikeLines - Toggle.py')).lower()
              in cnf.lower(), True)
        check('A old settings kept', (CFG / 'PythonScriptStartup.cnf.strikelines-bak').exists(), True)
        check('A settings file made', (CFG / 'strikelines.ini').exists(), True)
        diagnostics(npp, 'A', known=PS_STARTUP_READ)
    finally:
        shutdown(npp)
    npp = d.Npp()                # waits for the column: it starts with Notepad++ now
    try:
        check('A column on at the next start', npp.column_width() > 0, True)
        npp.run_script('StrikeLines - Install')
        h, text = npp.wait_dialog('StrikeLines was already installed.')
        npp.press(h, d.IDOK)
        check('A installing twice adds one block',
              (SCRIPTS / 'startup.py').read_bytes().count(b'# --- StrikeLines (start) ---'), 1)
        diagnostics(npp, 'A2', known=PS_STARTUP_READ)
    finally:
        shutdown(npp)


def phase_b(server, manifest, rel_scripts):
    print('== B: offer, decline, install')
    bh.main(installed=True, updates=True, base_url=server.url)
    before = snapshot()
    startup = (SCRIPTS / 'startup.py').read_bytes()
    os.makedirs(d.WORK, exist_ok=True)
    TODO.write_text(''.join('line {0:02d}\n'.format(i) for i in range(6)), newline='\r\n')
    npp = d.Npp(args=[str(TODO)])
    try:
        h, text = npp.wait_dialog('StrikeLines {0} is available (you have 1.0.0)'.format(NEW))
        check('B offer shows the notes', 'Test release.' in text, True)
        check('B No is the default button', npp.default_button(h), d.IDNO)
        npp.press(h, d.IDNO)
        time.sleep(1)
        check('B decline changes nothing', snapshot(), before)
        check('B requests after the offer', server.paths(), [MANIFEST_PATH])
        check('B User-Agent', server.hits[0][1], 'StrikeLines/1.0.0')
        check('B offer remembered', state().get('notified_version'), NEW)
        check('B decline logged', log_has('update: {0} declined'.format(NEW)), True)
        npp.click_column(2)
        check('B a line struck on 1.0.0', npp.struck_text(), [(2, 'line 02')])

        npp.run_script('StrikeLines - Check for Updates')
        h, _ = npp.wait_dialog('is available')
        npp.press(h, d.IDYES)
        h, _ = npp.wait_dialog('StrikeLines {0} is installed. Restart'.format(NEW))
        npp.press(h, d.IDOK)
        check('B requests after install', server.paths(), [MANIFEST_PATH, MANIFEST_PATH, ZIP_PATH])
        want = {p.name: sha(p) for p in rel_scripts.iterdir() if p.is_file()}
        want['startup.py'] = hashlib.sha256(startup).hexdigest()
        check('B scripts folder = release files + own startup.py', snapshot(), want)
        check('B version on disk', disk_version(), NEW)
        kept = {p.name: sha(p) for p in (BACKUP / '1.0.0').iterdir()}
        check('B backup holds the replaced 1.0.0 files', kept,
              {n: before[n] for n in want if n in before and n != 'startup.py'})
        check('B nothing written outside the scripts folder',
              [str(p) for p in (SCRIPTS.parent / 'evil.py', CFG / 'evil.py', SCRIPTS / 'sub',
                                SCRIPTS / 'notes.txt') if p.exists()], [])
        check('B journal cleared', 'pending' in state(), False)
        check('B install logged', log_has('update: installed {0} over 1.0.0'.format(NEW)), True)

        npp.run_script('StrikeLines - Check for Updates')
        h, _ = npp.wait_dialog('is installed. Restart')
        npp.press(h, d.IDOK)
        check('B asking again sends nothing', len(server.hits), 3)
        diagnostics(npp, 'B')
    finally:
        shutdown(npp)


def phase_c(server):
    print('== C: restart on the new version')
    n0 = len(server.hits)
    npp = d.Npp()
    try:
        time.sleep(5)            # past FIRST_DELAY (2 s in the test copy)
        check('C runs the new version', log_has('started {0}, column 4'.format(NEW)), True)
        check('C daily check throttled: nothing sent', len(server.hits), n0)
        check('C no box', [t for _, t in npp.dialogs()], [])
        todo = [n for n in npp.tabs() if os.path.normcase(n) == os.path.normcase(str(TODO))]
        if todo:
            npp.activate_name(todo[0])
        check('C strike kept across the update', npp.struck_text() if todo else None, [(2, 'line 02')])
        try:
            on_menu = npp.menu_id('Plugins', 'Python Script', 'Scripts', 'StrikeLines - Hello') > 0
        except KeyError:
            on_menu = False
        check('C added script on the menu', on_menu, True)
        npp.run_script('StrikeLines - Check for Updates')
        h, _ = npp.wait_dialog('You have the latest StrikeLines ({0})'.format(NEW))
        npp.press(h, d.IDOK)
        check('C menu check asked once', server.paths()[n0:], [MANIFEST_PATH])
        diagnostics(npp, 'C')
    finally:
        shutdown(npp)


def phase_d(server, manifest, rel_scripts):
    print('== D/F: daily check off; failed installs')
    bh.main(installed=True, updates=False, base_url=server.url)
    before = snapshot()
    n0 = len(server.hits)
    bad = dict(manifest, zip=dict(manifest['zip'], sha256='0' * 64))
    server.routes[MANIFEST_PATH] = json.dumps(bad).encode()
    ro = SCRIPTS / 'StrikeLines - Settings.py'
    npp = d.Npp()
    try:
        time.sleep(5)
        check('F daily check off: nothing sent', len(server.hits), n0)

        npp.run_script('StrikeLines - Check for Updates')
        h, _ = npp.wait_dialog('is available')
        npp.press(h, d.IDYES)
        h, _ = npp.wait_dialog('did not match the release checksum; nothing was changed')
        npp.press(h, d.IDOK)
        check('D bad checksum: files unchanged', snapshot(), before)
        check('D bad checksum: no backup made', BACKUP.exists(), False)

        server.routes[MANIFEST_PATH] = json.dumps(manifest).encode()
        os.chmod(ro, stat.S_IREAD)
        npp.run_script('StrikeLines - Check for Updates')
        h, _ = npp.wait_dialog('is available')
        npp.press(h, d.IDYES)
        h, text = npp.wait_dialog('the old files were put back')
        print('  box: {0!r}'.format(text))
        npp.press(h, d.IDOK)
        os.chmod(ro, stat.S_IREAD | stat.S_IWRITE)
        check('D read-only file: every file as before, added file removed', snapshot(), before)
        check('D read-only file: journal cleared', 'pending' in state(), False)
        check('D read-only file: undo logged', log_has('update: install of {0} failed and was undone'
                                                       .format(NEW)), True)
        check('D no staged files left', sorted(p.name for p in SCRIPTS.glob('*.new*')), [])

        # release information that is refused before anything is offered or downloaded
        url = manifest['zip']['url']
        refused = [
            ('another host', dict(manifest, zip=dict(manifest['zip'], url=url.replace('127.0.0.1', 'evil.invalid'))),
             'points somewhere unexpected'),
            ('a path out of the release', dict(manifest, zip=dict(
                manifest['zip'], url=server.url + '/releases/download/v1.1.0/../x/StrikeLines-1.1.0.zip')),
             'points somewhere unexpected'),
            ('too large', dict(manifest, zip=dict(manifest['zip'], size=3 * 1024 * 1024)), 'no valid size'),
            ('not a version', dict(manifest, version='1.1.0b'), 'Not a version number'),
        ]
        for label, info, want in refused:
            server.routes[MANIFEST_PATH] = json.dumps(info).encode()
            n = len(server.hits)
            npp.run_script('StrikeLines - Check for Updates')
            h, text = npp.wait_dialog('The update check failed')
            npp.press(h, d.IDOK)
            check('D refused, {0}: says {1!r}'.format(label, want), want in text, True)
            check('D refused, {0}: only the release information fetched'.format(label),
                  server.paths()[n:], [MANIFEST_PATH])
        check('D refused: files unchanged', snapshot(), before)

        # a download without the updater is refused before any file is touched
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('scripts/strike_lines.py', (rel_scripts / 'strike_lines.py').read_bytes())
        partial = buf.getvalue()
        good_zip = server.routes[ZIP_PATH]
        server.routes[ZIP_PATH] = partial
        server.routes[MANIFEST_PATH] = json.dumps(dict(manifest, zip=dict(
            manifest['zip'], sha256=hashlib.sha256(partial).hexdigest(), size=len(partial)))).encode()
        npp.run_script('StrikeLines - Check for Updates')
        h, _ = npp.wait_dialog('is available')
        npp.press(h, d.IDYES)
        h, _ = npp.wait_dialog('has no strike_lines_update.py; nothing was changed')
        npp.press(h, d.IDOK)
        check('D zip without the updater: files unchanged', snapshot(), before)
        server.routes[ZIP_PATH] = good_zip
        server.routes[MANIFEST_PATH] = json.dumps(manifest).encode()
        diagnostics(npp, 'D')
    finally:
        os.chmod(ro, stat.S_IREAD | stat.S_IWRITE)
        shutdown(npp)


def _pending(names, created, backup, shas, undo=False):
    pending = {'version': NEW, 'names': names, 'created': created, 'backup': str(backup),
               'sha256': shas}
    if undo:
        pending['undo'] = True
    STATE.write_text(json.dumps({'pending': pending}), 'utf-8')


def _shas(files):
    return {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}


def _staged(names, backup, new, moved=(), staged=()):
    """A cut-off install: backup copies of names, `moved` already holding their
    new bytes, `staged` waiting as <name>.new."""
    backup.mkdir(parents=True)
    for n in names:
        shutil.copy2(SCRIPTS / n, backup / n)
    for n in moved:
        (SCRIPTS / n).write_bytes(new[n])
    for n in staged:
        (SCRIPTS / (n + '.new')).write_bytes(new[n])


def phase_e3(rel_scripts):
    print('== E3: journal left after a rollback had put some files back (no mixed versions)')
    bh.main(installed=True, updates=False)
    before = snapshot()
    names = ['strike_lines_update.py', 'strike_lines.py', 'StrikeLines - Settings.py']
    new = {n: (rel_scripts / n).read_bytes() for n in names}
    new['StrikeLines - Settings.py'] += b'# changed in 1.1.0\r\n'
    # updater moved in, strike_lines.py already put back (old bytes, no .new), Settings still staged
    _staged(names, BACKUP / '1.0.0', new, moved=['strike_lines_update.py'],
            staged=['StrikeLines - Settings.py'])
    _pending(names, [], BACKUP / '1.0.0', _shas(new))
    npp = d.Npp()
    try:
        h, text = npp.wait_dialog('could not be finished')
        npp.press(h, d.IDOK)
        check('E3 names the file that is not as released', 'not as released: strike_lines.py' in text, True)
        check('E3 every file back to 1.0.0', snapshot(), before)
        check('E3 no staged files left', sorted(p.name for p in SCRIPTS.glob('*.new*')), [])
        check('E3 journal cleared', 'pending' in state(), False)
        diagnostics(npp, 'E3')
    finally:
        shutdown(npp)

    print('== E4: journal marked for undo is undone, never rolled forward')
    bh.main(installed=True, updates=False)
    before = snapshot()
    names = ['strike_lines_update.py', 'strike_lines.py']
    new = {n: (rel_scripts / n).read_bytes() for n in names}
    _staged(names, BACKUP / '1.0.0', new, moved=['strike_lines_update.py'], staged=['strike_lines.py'])
    _pending(names, [], BACKUP / '1.0.0', _shas(new), undo=True)
    npp = d.Npp()
    try:
        h, text = npp.wait_dialog('could not be finished (it was being undone)')
        npp.press(h, d.IDOK)
        check('E4 every file back to 1.0.0', snapshot(), before)
        check('E4 no staged files left', sorted(p.name for p in SCRIPTS.glob('*.new*')), [])
        check('E4 journal cleared', 'pending' in state(), False)
    finally:
        shutdown(npp)

    print('== E5: a file that cannot be put back keeps the journal, and the next start retries')
    bh.main(installed=True, updates=False)
    before = snapshot()
    _staged(names, BACKUP / '1.0.0', new, moved=names)
    missing = BACKUP / '1.0.0' / 'strike_lines.py'
    kept = missing.read_bytes()
    missing.unlink()
    _pending(names, [], BACKUP / '1.0.0', _shas(new), undo=True)
    npp = d.Npp()
    try:
        h, text = npp.wait_dialog('some files could not be put back')
        npp.press(h, d.IDOK)
        check('E5 journal kept for the next start', state().get('pending', {}).get('undo'), True)
        check('E5 the updater was put back', sha(SCRIPTS / 'strike_lines_update.py'),
              before['strike_lines_update.py'])
    finally:
        shutdown(npp)
    missing.write_bytes(kept)
    npp = d.Npp()
    try:
        h, text = npp.wait_dialog('could not be finished')
        npp.press(h, d.IDOK)
        check('E5 next start: every file back to 1.0.0', snapshot(), before)
        check('E5 next start: journal cleared', 'pending' in state(), False)
    finally:
        shutdown(npp)


def phase_e(rel_scripts):
    print('== E: finish an install cut off mid-move')
    bh.main(installed=True, updates=False)
    backup = BACKUP / '1.0.0'
    backup.mkdir(parents=True)
    shutil.copy2(SCRIPTS / 'strike_lines.py', backup / 'strike_lines.py')
    for name in ('strike_lines.py', HELLO):
        (SCRIPTS / (name + '.new')).write_bytes((rel_scripts / name).read_bytes())
    outside = SCRIPTS.parent / 'evil.py'
    Path(str(outside) + '.new').write_bytes(b'x = 1\n')
    _pending(['strike_lines.py', HELLO, '..\\evil.py'], [HELLO], backup,
             _shas({n: (rel_scripts / n).read_bytes() for n in ('strike_lines.py', HELLO)}))
    npp = d.Npp()
    try:
        h, _ = npp.wait_dialog('StrikeLines {0} finished installing'.format(NEW))
        npp.press(h, d.IDOK)
        check('E module moved in', disk_version(), NEW)
        check('E added script moved in', sha(SCRIPTS / HELLO), sha(rel_scripts / HELLO))
        check('E no staged files left', sorted(p.name for p in SCRIPTS.glob('*.new')), [])
        check('E a name outside the allowlist is left alone', outside.exists(), False)
        check('E journal cleared', 'pending' in state(), False)
        diagnostics(npp, 'E')
    finally:
        shutdown(npp)


def phase_e2(rel_scripts):
    print('== E2: undo an interrupted install that cannot finish')
    bh.main(installed=True, updates=False)
    before = snapshot()
    backup = BACKUP / '1.0.0'
    backup.mkdir(parents=True)
    names = ['strike_lines.py', 'StrikeLines - Settings.py']
    for name in names:
        shutil.copy2(SCRIPTS / name, backup / name)
        (SCRIPTS / (name + '.new')).write_bytes((rel_scripts / name).read_bytes())
    _pending(names, [], backup, _shas({n: (rel_scripts / n).read_bytes() for n in names}))
    lock = open(SCRIPTS / 'StrikeLines - Settings.py', 'rb')   # no delete sharing: the move fails
    try:
        npp = d.Npp()
        try:
            h, text = npp.wait_dialog('could not be finished')
            print('  box: {0!r}'.format(text))
            npp.press(h, d.IDOK)
            check('E2 says the old files were put back', 'The old files were put back.' in text, True)
            lock.close()
            check('E2 files as before', snapshot(), before)
            check('E2 journal cleared', 'pending' in state(), False)
            diagnostics(npp, 'E2')
        finally:
            shutdown(npp)
    finally:
        lock.close()


PY2_COMPILE = r'''# probe: compile every script with Python Script's own Python 2.7
import io, json, os
here = os.path.dirname(os.path.abspath(__file__))
out = {}
for name in sorted(os.listdir(here)):
    if name.endswith('.py') and not name.startswith(('py2_compile', 'tls_probe', 'startup')):
        try:
            with open(os.path.join(here, name), 'rb') as f:
                compile(f.read(), name, 'exec')
            out[name] = 'ok'
        except SyntaxError as e:
            out[name] = 'error %r' % (e,)
with io.open(@OUT@, 'w', encoding='utf-8') as f:
    f.write(json.dumps(out).decode('utf-8'))
'''


def _wait_file(path, secs=30):
    deadline = time.time() + secs
    while time.time() < deadline and not path.exists():
        time.sleep(0.3)
    return path.exists()


def phase_u():
    print('== U: Python 2 compile, Settings, Uninstall')
    bh.main(installed=True, updates=False)
    out = Path(d.ROOT) / 'py2_compile.json'
    if out.exists():
        out.unlink()
    (SCRIPTS / 'py2_compile.py').write_text(PY2_COMPILE.replace('@OUT@', repr(str(out))), 'utf-8')
    shipped = sorted(p.name for p in (SHARE / 'scripts').glob('*.py'))
    npp = d.Npp()
    try:
        npp.run_script('py2_compile')
        res = json.loads(out.read_text('utf-8')) if _wait_file(out) else {}
        check('U every shipped script compiles in Python 2.7', res, {n: 'ok' for n in shipped})

        npp.run_script('StrikeLines - Settings')
        deadline = time.time() + 15
        while time.time() < deadline and not npp.name().lower().endswith('strikelines.ini'):
            time.sleep(0.3)
        check('U Settings opens strikelines.ini', os.path.normcase(npp.name()),
              os.path.normcase(str(CFG / 'strikelines.ini')))

        npp.run_script('StrikeLines - Uninstall')
        h, text = npp.wait_dialog('StrikeLines will not start the next time Notepad++ starts.')
        npp.press(h, d.IDOK)
        check('U box lists the files to delete', 'strike_lines_update.py' in text and
              'strikelines.json' in text, True)
        check('U block removed from startup.py',
              b'StrikeLines' in (SCRIPTS / 'startup.py').read_bytes(), False)
        check('U old startup.py kept', (SCRIPTS / 'startup.py.strikelines-bak').exists(), True)
        diagnostics(npp, 'U')
    finally:
        shutdown(npp)
    cnf = (CFG / 'PythonScriptStartup.cnf').read_text()
    check('U menu item removed (after Notepad++ closed)', 'StrikeLines - ' in cnf, False)
    npp = d.Npp(wait_column=False)
    try:
        time.sleep(3)
        check('U column gone at the next start', npp.column_width(), 0)
    finally:
        shutdown(npp)


def phase_t():
    print('== T: HTTPS from Python Script')
    bh.main(installed=True, updates=False)
    out = Path(d.ROOT) / 'tls_probe.json'
    if out.exists():
        out.unlink()
    (SCRIPTS / 'tls_probe.py').write_text(PROBE.replace('@OUT@', repr(str(out))), 'utf-8')
    npp = d.Npp()
    try:
        npp.run_script('tls_probe')
        deadline = time.time() + 120
        while time.time() < deadline and not out.exists():
            time.sleep(0.5)
        res = json.loads(out.read_text('utf-8')) if out.exists() else {}
        print('  ' + json.dumps(res))
        check('T github.com answers over verified TLS',
              res.get('github_manifest', '').split(' ')[0] in ('ok', 'http'), True)
        check('T api.github.com answers', res.get('github_api', '').startswith('ok'), True)
        check('T control: self-signed certificate refused',
              'CERTIFICATE_VERIFY_FAILED' in res.get('self_signed', ''), True)
        check('T control: expired certificate refused',
              'CERTIFICATE_VERIFY_FAILED' in res.get('expired', ''), True)
    finally:
        shutdown(npp)


def main():
    server = Server()
    manifest, zip_bytes, rel_scripts = build_release(server.url)
    check('release zip url', manifest['zip']['url'], server.url + ZIP_PATH)
    server.routes[MANIFEST_PATH] = json.dumps(manifest).encode()
    server.routes[ZIP_PATH] = zip_bytes
    phase_a()
    phase_b(server, manifest, rel_scripts)
    phase_c(server)
    phase_d(server, manifest, rel_scripts)
    phase_e(rel_scripts)
    phase_e2(rel_scripts)
    phase_e3(rel_scripts)
    phase_u()
    if '--net' in sys.argv:
        phase_t()
    print('\nrequests: {0}'.format(server.paths()))
    print('log tail:')
    for line in d.log_tail(25):
        print('  ' + line)
    bad = [label for ok, label in RESULTS if not ok]
    print('\n{0} checks, {1} failed{2}'.format(len(RESULTS), len(bad), (': ' + '; '.join(bad)) if bad else ''))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

"""Restart tests for strike_lines: saved files, unsaved edits, never-saved tabs."""
import os
import sys
import time

import driver as d

RESULTS = []


def check(label, got, want):
    ok = got == want
    RESULTS.append((ok, label))
    print('{0}  {1}: got {2!r}{3}'.format('PASS' if ok else 'FAIL', label, got,
                                          '' if ok else ' want {0!r}'.format(want)))
    return ok


def key(path):
    return os.path.normcase(os.path.abspath(path))


def diagnostics(npp, tag):
    errs = [l for l in d.log_tail(200) if 'ERROR' in l]
    check(tag + ' no ERROR lines in strikelines.log', errs, [])
    con = npp.console_text()
    check(tag + ' no traceback in console', 'Traceback' in con or 'Error' in con, False)


def main():
    import build_harness
    build_harness.main()
    os.makedirs(d.WORK, exist_ok=True)
    saved = os.path.join(d.WORK, 'saved.txt')
    saved_as = os.path.join(d.WORK, 'saved_as.txt')
    for p in (saved, saved_as):
        if os.path.exists(p):
            os.remove(p)
    with open(saved, 'w', newline='\r\n') as f:
        f.write('\n'.join('saved line %02d' % i for i in range(15)) + '\n')

    # ---- run 1: strike, add lines above without saving, exit ----
    print('== run 1')
    npp = d.Npp([saved])
    try:
        check('run1 saved.txt open', npp.name(), saved)
        npp.click_column(2)
        npp.click_column(5)
        check('run1 saved.txt struck', npp.struck(), [2, 5])
        npp.insert_lines_on_top(3)
        check('run1 saved.txt struck after +3 lines', npp.struck_text(),
              [(5, 'saved line 02'), (8, 'saved line 05')])
        check('run1 saved.txt unsaved (disk 15 lines, editor 19 incl. last empty)', (len(open(saved).read().splitlines()), len(npp.lines())), (15, 19))

        npp.cmd(d.IDM_FILE_NEW)
        new1 = npp.name()
        npp.set_text('\r\n'.join('alpha %02d' % i for i in range(10)))
        npp.click_column(1)
        npp.click_column(4)
        npp.insert_lines_on_top(2)
        check('run1 %s struck after +2 lines' % new1, npp.struck_text(),
              [(3, 'alpha 01'), (6, 'alpha 04')])

        # D: a never-saved tab closed without saving loses its record
        npp.cmd(d.IDM_FILE_NEW)
        new2 = npp.name()
        npp.set_text('\r\n'.join('beta %02d' % i for i in range(5)))
        npp.click_column(2)
        time.sleep(1.5)
        check('run1 %s recorded' % new2, 'untitled:' + new2 in (d.store() or {}), True)
        npp.set_savepoint()
        npp.cmd(d.IDM_FILE_CLOSE)
        time.sleep(0.8)
        check('run1 %s record dropped on close' % new2,
              'untitled:' + new2 in (d.store() or {}), False)

        # C: Save As moves the record to the file name
        npp.cmd(d.IDM_FILE_NEW)
        new3 = npp.name()
        npp.set_text('\r\n'.join('gamma %02d' % i for i in range(6)))
        npp.click_column(1)
        time.sleep(1.5)
        check('run1 %s recorded' % new3, 'untitled:' + new3 in (d.store() or {}), True)
        npp.save_as(saved_as)
        check('run1 saved as', npp.name(), saved_as)
        st = d.store() or {}
        check('run1 record moved off %s' % new3, 'untitled:' + new3 in st, False)
        check('run1 record under saved_as.txt', [l[0] for l in st.get(key(saved_as), {}).get('lines', [])], [1])
        diagnostics(npp, 'run1')
        print('tabs at exit:', npp.tabs())
    finally:
        npp.close()
    st = d.store() or {}
    print('store after run 1:', sorted(st))
    print('session after run 1:', d.session_files())
    check('store: saved.txt lines', [l[0] for l in st.get(key(saved), {}).get('lines', [])], [5, 8])
    check('store: %s lines' % new1, [l[0] for l in st.get('untitled:' + new1, {}).get('lines', [])], [3, 6])

    # ---- run 2: everything comes back; reload; quick edits then exit at once ----
    print('== run 2')
    npp = d.Npp()
    try:
        print('tabs:', npp.tabs())
        npp.activate_name(saved)
        check('run2 saved.txt strikes back (unsaved edits restored)', npp.struck_text(),
              [(5, 'saved line 02'), (8, 'saved line 05')])
        check('run2 saved.txt unsaved edits restored (disk 15, editor 19)', (len(open(saved).read().splitlines()), len(npp.lines())), (15, 19))
        npp.activate_name(new1)
        check('run2 %s strikes back' % new1, npp.struck_text(), [(3, 'alpha 01'), (6, 'alpha 04')])
        npp.activate_name(saved_as)
        check('run2 saved_as.txt strikes back', npp.struck_text(), [(1, 'gamma 01')])
        # E: reload from disk keeps the strikes
        npp.cmd(d.IDM_FILE_RELOAD)
        npp.settle()
        check('run2 saved_as.txt after reload', npp.struck_text(), [(1, 'gamma 01')])
        # E2: two lines added above on disk, then reloaded
        with open(saved_as, 'w', newline='\r\n') as f:
            f.write('new top A\nnew top B\n' + '\n'.join('gamma %02d' % i for i in range(6)))
        npp.cmd(d.IDM_FILE_RELOAD)
        npp.settle()
        check('run2 saved_as.txt reload after +2 lines on disk', npp.struck_text(), [(3, 'gamma 01')])
        # F: select all + delete keeps the record; undo brings the strike back
        d.send(npp.view, 2013)   # SCI_SELECTALL
        d.send(npp.view, 2180)   # SCI_CLEAR
        npp.settle()
        time.sleep(1.3)
        check('run2 emptied: on screen', npp.struck(), [])
        check('run2 emptied: record kept',
              [l[0] for l in (d.store() or {}).get(key(saved_as), {}).get('lines', [])], [3])
        d.send(npp.view, 2176)   # SCI_UNDO
        npp.settle()
        check('run2 undo after select-all delete', npp.struck_text(), [(3, 'gamma 01')])
        # one more line above in saved.txt, then in new 1, then exit with no pause
        npp.activate_name(saved)
        d.send(npp.view, d.SCI_GOTOPOS, 0)
        d.send(npp.view, d.SCI_NEWLINE)
        npp.activate_name(new1)
        d.send(npp.view, d.SCI_GOTOPOS, 0)
        d.send(npp.view, d.SCI_NEWLINE)
        diagnostics(npp, 'run2')
    finally:
        npp.close()

    # ---- run 3: the edits made just before exit were kept ----
    print('== run 3')
    npp = d.Npp()
    try:
        print('tabs:', npp.tabs())
        npp.activate_name(saved)
        check('run3 saved.txt', npp.struck_text(), [(6, 'saved line 02'), (9, 'saved line 05')])
        npp.activate_name(new1)
        check('run3 %s' % new1, npp.struck_text(), [(4, 'alpha 01'), (7, 'alpha 04')])
        npp.activate_name(saved_as)
        check('run3 saved_as.txt', npp.struck_text(), [(3, 'gamma 01')])
        diagnostics(npp, 'run3')
    finally:
        npp.close()

    print('\nlog tail:')
    for line in d.log_tail(30):
        print('  ' + line)
    bad = [label for ok, label in RESULTS if not ok]
    print('\n{0} checks, {1} failed{2}'.format(len(RESULTS), len(bad), (': ' + '; '.join(bad)) if bad else ''))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

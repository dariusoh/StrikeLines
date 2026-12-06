"""Selection tests: one click or the Toggle command acts on every selected line.

    python tests/test_selection.py

Covers a single selection, several selections made with Ctrl (with unselected
lines between them), carets added with Ctrl+click, a column selection made with
Alt, a selection ending at column 0, and the Toggle menu command. Drives the
throwaway Notepad++ copy through window messages only.
"""
import os
import sys
import time

import driver as d

SCI_SETSELECTION = 2572
SCI_ADDSELECTION = 2573
SCI_SETEMPTYSELECTION = 2556
SCI_GETLINEENDPOSITION = 2136
SCI_SETRECTANGULARSELECTIONCARET = 2588
SCI_SETRECTANGULARSELECTIONANCHOR = 2590
SCI_GETSELECTIONS = 2570
SCI_GETMULTIPLESELECTION = 2564
SCI_SETFIRSTVISIBLELINE = 2613
SCI_INDICATORVALUEAT = 2507
SCI_LINESONSCREEN = 2370

RESULTS = []


def check(label, got, want):
    ok = got == want
    RESULTS.append((ok, label))
    print('{0}  {1}: got {2!r}{3}'.format('PASS' if ok else 'FAIL', label, got,
                                          '' if ok else ' want {0!r}'.format(want)))
    return ok


def pos(npp, line, end=False):
    return d.send(npp.view, SCI_GETLINEENDPOSITION if end else d.SCI_POSITIONFROMLINE, line)


def select(npp, *spans):
    """Select (anchor, caret) position pairs; the first replaces the selection,
    each later one is added the way Ctrl+drag adds it, and the last is the main one."""
    for i, (anchor, caret) in enumerate(spans):
        d.send(npp.view, SCI_ADDSELECTION if i else SCI_SETSELECTION, caret, anchor)
    npp.settle(0.2)


def lines(npp, *pairs):
    """Whole-line spans: (first, last) -> anchor at the first line's start, caret at the last line's end."""
    return [(pos(npp, a), pos(npp, b, end=True)) for a, b in pairs]


def caret_only(npp, line):
    d.send(npp.view, SCI_SETEMPTYSELECTION, pos(npp, line))
    npp.settle(0.2)


def off_column(npp, inds, count):
    """Lines (of the first count) whose strike drawing (indicators inds) differs from the column."""
    marked = set(npp.struck())

    def off(ln):
        on = [d.send(npp.view, SCI_INDICATORVALUEAT, i, pos(npp, ln) + 2) for i in inds]
        return not all(on) if ln in marked else any(on)
    return [ln for ln in range(count) if off(ln)]


def clear_all(npp):
    for ln in npp.struck():
        caret_only(npp, ln)
        npp.click_column(ln)


def main():
    import build_harness
    build_harness.main(installed=True, updates=False)
    os.makedirs(d.WORK, exist_ok=True)
    path = os.path.join(d.WORK, 'selection.txt')
    with open(path, 'w', newline='\r\n') as f:
        f.write('\n'.join('line %02d with some text' % i for i in range(12)) + '\n')
    npp = d.Npp([path])
    try:
        print('multiple selection on:', d.send(npp.view, SCI_GETMULTIPLESELECTION))

        # one selection, as before
        select(npp, *lines(npp, (3, 5)))
        npp.click_column(4)
        check('one selection 3-5, click 4', npp.struck(), [3, 4, 5])
        npp.click_column(3)
        check('one selection, click again clears', npp.struck(), [])

        # the reported case: Ctrl selections with unselected lines between them
        select(npp, *lines(npp, (1, 2), (5, 6), (9, 9)))
        check('three Ctrl selections made', d.send(npp.view, SCI_GETSELECTIONS), 3)
        npp.click_column(1)                       # inside the first one (not the main one)
        check('Ctrl selections 1-2, 5-6, 9: click 1', npp.struck(), [1, 2, 5, 6, 9])
        npp.click_column(6)
        check('Ctrl selections: click again clears all', npp.struck(), [])
        npp.click_column(9)                       # inside the main one
        check('Ctrl selections: click in the main one', npp.struck(), [1, 2, 5, 6, 9])
        clear_all(npp)

        # a click on a line between the selections toggles only that line
        select(npp, *lines(npp, (1, 2), (5, 6)))
        npp.click_column(3)
        check('Ctrl selections: click an unselected line 3', npp.struck(), [3])
        clear_all(npp)

        # the clicked line decides: struck -> clear them all, not struck -> strike them all
        caret_only(npp, 5)
        npp.click_column(5)
        select(npp, *lines(npp, (1, 2), (5, 5)))
        npp.click_column(1)
        check('mixed: click an unstruck line strikes all', npp.struck(), [1, 2, 5])
        npp.click_column(5)
        check('mixed: click a struck line clears all', npp.struck(), [])

        # carets added with Ctrl+click (no text highlighted)
        select(npp, (pos(npp, 0), pos(npp, 0)), (pos(npp, 4) + 3, pos(npp, 4) + 3),
               (pos(npp, 8) + 1, pos(npp, 8) + 1))
        npp.click_column(4)
        check('Ctrl+click carets on 0, 4, 8: click 4', npp.struck(), [0, 4, 8])
        clear_all(npp)

        # selected upward, and a selection ending at column 0 of the next line
        select(npp, (pos(npp, 5, end=True), pos(npp, 4)),       # upward: anchor below caret
               (pos(npp, 7), pos(npp, 9)),                     # 7..8, ends at the start of 9
               (pos(npp, 10) + 2, pos(npp, 10) + 6))
        npp.click_column(10)
        check('upward 4-5, 7-8 ending at column 0, part of 10', npp.struck(), [4, 5, 7, 8, 10])
        clear_all(npp)

        # Alt+drag column selection
        d.send(npp.view, SCI_SETRECTANGULARSELECTIONANCHOR, pos(npp, 2) + 2)
        d.send(npp.view, SCI_SETRECTANGULARSELECTIONCARET, pos(npp, 6) + 5)
        npp.settle(0.2)
        npp.click_column(3)
        check('Alt column selection 2-6: click 3', npp.struck(), [2, 3, 4, 5, 6])
        clear_all(npp)

        # the Toggle command (keyboard shortcut) with Ctrl selections; main caret on 11
        select(npp, *lines(npp, (1, 2), (6, 6), (11, 11)))
        npp.run_script('StrikeLines - Toggle')
        time.sleep(1.2)
        check('Toggle command with Ctrl selections', npp.struck(), [1, 2, 6, 11])
        npp.run_script('StrikeLines - Toggle')
        time.sleep(1.2)
        check('Toggle command again clears', npp.struck(), [])
        clear_all(npp)

        # the Toggle command on one ordinary selection, when those are the file's
        # only strikes: the second run must clear them all (it left 1-2 struck before)
        for trial in range(3):
            select(npp, *lines(npp, (1, 3)))
            npp.run_script('StrikeLines - Toggle')
            time.sleep(1.2)
            first = npp.struck()
            npp.run_script('StrikeLines - Toggle')
            time.sleep(1.2)
            check('Toggle twice on selection 1-3, trial %d' % trial, (first, npp.struck()), ([1, 2, 3], []))
            clear_all(npp)

        # Toggle when the main caret's line is not selected (the main selection ends at
        # column 0 of line 9): the first selected line decides
        caret_only(npp, 1)
        npp.click_column(1)
        select(npp, *(lines(npp, (1, 1)) + [(pos(npp, 7), pos(npp, 9))]))
        npp.run_script('StrikeLines - Toggle')
        time.sleep(1.2)
        check('Toggle, caret line 9 unselected, line 1 struck: clears', npp.struck(), [])
        npp.run_script('StrikeLines - Toggle')
        time.sleep(1.2)
        check('Toggle again strikes 1, 7, 8', npp.struck(), [1, 7, 8])
        clear_all(npp)

        # a plain caret: the clicked line only
        caret_only(npp, 2)
        npp.click_column(10)
        check('plain caret on 2, click 10', npp.struck(), [10])

        errs = [l for l in d.log_tail(200) if 'ERROR' in l]
        check('no ERROR lines in strikelines.log', errs, [])
        con = npp.console_text()
        check('no traceback in console', 'Traceback' in con or 'Error' in con, False)
    finally:
        npp.close()

    # after a restart only line 10 is struck: lines cleared by the Toggle command stay clear
    npp = d.Npp([path])
    try:
        npp.activate_name(path)
        check('after restart: only line 10 struck', npp.struck(), [10])
    finally:
        npp.close()

    # the Toggle command on a long selection, and a column click, a tab switch or a
    # second Toggle while it is still running. Every click is on a line on screen
    # (top of the file); the selection is lines 20-3999 with its caret at the start
    # of line 20, scrolled back to the top.
    big = os.path.join(d.WORK, 'big.txt')
    with open(big, 'w', newline='\r\n') as f:
        f.write('\n'.join('row %04d of a long list' % i for i in range(4000)) + '\n')
    small = os.path.join(d.WORK, 'small.txt')
    with open(small, 'w', newline='\r\n') as f:
        f.write('first\nsecond\nthird\n')
    empty = os.path.join(d.WORK, 'empty.txt')
    open(empty, 'w').close()
    npp = d.Npp([big, small, empty])

    def long_selection(first):
        select(npp, (pos(npp, 3999, end=True), pos(npp, first)))
        d.send(npp.view, SCI_SETFIRSTVISIBLELINE, 0)
        npp.settle(0.2)

    def reset_big():                             # clear everything with column clicks
        long_selection(0)
        if 0 not in npp.struck():
            npp.click_column(0)                  # strikes all of 0-3999 ...
        npp.click_column(0)                      # ... and this clears them all
        return npp.struck() == []

    def records(name='big.txt'):                 # one per change of a file's record
        return sum(1 for l in d.log_tail(10 ** 6) if name in l and ' record ' in l)

    def quiet(before, name='', cap=60):          # a new record, then none for 1.5 s
        started = time.time()
        while records(name) == before and time.time() - started < cap:
            time.sleep(0.1)
        last, since = records(name), time.time()
        while time.time() - since < 1.5 and time.time() - started < cap:
            time.sleep(0.1)
            now = records(name)
            if now != last:
                last, since = now, time.time()

    def drawn(line):                             # indicators on inside line's text
        p = pos(npp, line) + 2
        return {i for i in range(36) if d.send(npp.view, SCI_INDICATORVALUEAT, i, p)}

    def undrawn(inds):                           # lines whose drawing differs from the column
        return off_column(npp, inds, 4000)

    try:
        npp.activate_name(big)
        for trial, delay in enumerate((0.05, 0.3, 0.8)):
            long_selection(20)
            before = records()
            started = time.time()
            npp.run_script('StrikeLines - Toggle')
            while records() == before and time.time() - started < 60:
                time.sleep(0.1)                  # until the command has saved its record
            took = time.time() - started
            print('  overlap %d: Toggle on 3980 lines took %.2f s' % (trial, took))
            check('overlap %d: Toggle on 3980 lines under 5 s' % trial, took < 5, True)
            check('overlap %d: editor shown again' % trial, bool(d.user32.IsWindowVisible(npp.view)), True)
            strike = drawn(25) - drawn(10)
            check('overlap %d: strike drawn on lines 25 and 3999' % trial,
                  (bool(strike), strike <= drawn(3999)), (True, True))
            check('overlap %d: drawing matches the column on all 4000 lines' % trial, undrawn(strike)[:5], [])
            npp.click_column(5)                  # outside the selection: just this line
            check('overlap %d: 20-3999 and 5 struck' % trial, len(npp.struck()), 3981)
            long_selection(20)
            npp.run_script('StrikeLines - Toggle')
            time.sleep(delay)
            npp.click_column(5)                  # lands while the clear may be running
            started = time.time()
            while npp.struck() and time.time() - started < 30:
                time.sleep(0.2)
            left = npp.struck()
            check('overlap %d: everything clear (lines left: %d)' % (trial, len(left)), left[:5], [])
            time.sleep(1.0)
            check('overlap %d: still clear a second later' % trial, len(npp.struck()), 0)
            check('overlap %d: strike drawing gone' % trial, drawn(25) & strike, set())
            check('overlap %d: no strike drawing on any line' % trial, undrawn(strike)[:5], [])
            check('overlap %d: no message box' % trial, [t[:60] for h, t in npp.dialogs()], [])
            if not reset_big():
                check('overlap: could not reset the big file', False, True)
                break

        # a column click INSIDE the selection while the Toggle clears it: the two must
        # not interleave. Click first: it clears the selection, the Toggle strikes it.
        # Toggle first: it clears, the click strikes it. Either way all 3980 end struck.
        inside = 22
        check('inside: line %d on screen' % inside, d.send(npp.view, SCI_LINESONSCREEN) > inside, True)
        for trial, delay in enumerate((0.0, 0.05, 0.3)):
            long_selection(20)
            before = records()
            npp.run_script('StrikeLines - Toggle')
            quiet(before, 'big.txt')
            check('inside %d: Toggle strikes 20-3999' % trial, len(npp.struck()), 3980)
            long_selection(20)
            before = records()
            npp.run_script('StrikeLines - Toggle')
            time.sleep(delay)
            npp.click_column(inside)
            quiet(before, 'big.txt')
            got = npp.struck()
            check('inside %d: all of 20-3999 struck, never part (got %d)' % (trial, len(got)),
                  (len(got), got[:1], got[-1:]), (3980, [20], [3999]))
            check('inside %d: drawing matches the column' % trial, undrawn(strike)[:5], [])
            check('inside %d: no message box' % trial, [t[:60] for h, t in npp.dialogs()], [])
            if not reset_big():
                check('inside: could not reset the big file', False, True)
                break

        # a tab switch right after the Toggle: the whole change lands on one document,
        # big.txt (lines 20-3999) or small.txt (its caret line 0), never part on each
        for trial, delay in enumerate((0.0, 0.1)):
            npp.activate_name(big)
            long_selection(20)
            before = records('')
            npp.run_script('StrikeLines - Toggle')
            time.sleep(delay)
            npp.activate_name(small)
            quiet(before)
            on_small = npp.struck()
            npp.activate_name(big)
            on_big = npp.struck()
            whole = (len(on_big) == 3980 and on_small == []) or (on_big == [] and on_small == [0])
            check('tab switch %d: one document toggled whole (big %d lines, small %r)'
                  % (trial, len(on_big), on_small[:5]), whole, True)
            check('tab switch %d: drawing matches the column on big.txt' % trial, undrawn(strike)[:5], [])
            if on_small:
                npp.activate_name(small)
                select(npp, (pos(npp, 0), pos(npp, 2, end=True)))
                npp.click_column(0)
                if npp.struck():
                    npp.click_column(0)
                check('tab switch %d: small.txt cleared again' % trial, npp.struck(), [])
                npp.activate_name(big)
            if not reset_big():
                check('tab switch: could not reset the big file', False, True)
                break

        # an empty file gives the Toggle no place to signal from: it runs where it is
        npp.activate_name(empty)
        before = records('empty.txt')
        npp.run_script('StrikeLines - Toggle')
        quiet(before, 'empty.txt', cap=15)
        check('empty file: Toggle strikes its one line', npp.struck(), [0])
        check('empty file: no message box', [t[:60] for h, t in npp.dialogs()], [])
        npp.click_column(0)
        check('empty file: column click clears it', npp.struck(), [])
        errs = [l for l in d.log_tail(200) if 'ERROR' in l]
        check('big file: no ERROR lines in strikelines.log', errs, [])
    finally:
        npp.close()

    # An older Notepad++ cannot hand out indicators: no bell, so the Toggle runs
    # on Python Script's thread, the slow way, with Notepad++ running between its
    # calls. The drawing must still match the column at the end, and a column click
    # inside the selection meanwhile is ignored rather than splitting it.
    with open(os.path.join(build_harness.SCRIPTS, 'strike_lines.py'), 'a', newline='\n') as f:
        f.write('\n\ndef _allocate_indicators(npp, count):    # test: an older Notepad++\n'
                '    return None\n')
    older = os.path.join(d.WORK, 'older.txt')
    with open(older, 'w', newline='\r\n') as f:
        f.write('\n'.join('row %03d of a short list' % i for i in range(300)) + '\n')
    inds = (9, 10)                               # FALLBACK_INDICATORS in strike_lines.py
    npp = d.Npp([older])
    try:
        npp.activate_name(older)

        def short_selection():
            select(npp, (pos(npp, 299, end=True), pos(npp, 20)))
            d.send(npp.view, SCI_SETFIRSTVISIBLELINE, 0)
            npp.settle(0.2)

        short_selection()
        before = records('older.txt')
        started = time.time()
        npp.run_script('StrikeLines - Toggle')
        time.sleep(1.5)
        npp.click_column(22)                     # inside the selection, mid-Toggle
        quiet(before, 'older.txt', cap=90)
        print('  no bell: Toggle on 280 lines took about %.1f s' % (time.time() - started - 1.5))
        got = npp.struck()
        check('no bell: Toggle + click inside strikes all of 20-299 (got %d)' % len(got),
              (len(got), got[:1], got[-1:]), (280, [20], [299]))
        check('no bell: drawing matches the column', off_column(npp, inds, 300)[:5], [])
        short_selection()
        before = records('older.txt')
        npp.run_script('StrikeLines - Toggle')
        quiet(before, 'older.txt', cap=90)
        check('no bell: Toggle again clears them', npp.struck(), [])
        check('no bell: no strike drawing left', off_column(npp, inds, 300)[:5], [])
        check('no bell: no message box', [t[:60] for h, t in npp.dialogs()], [])
        errs = [l for l in d.log_tail(200) if 'ERROR' in l]
        check('no bell: no ERROR lines in strikelines.log', errs, [])
    finally:
        npp.close()
    bad = [label for ok, label in RESULTS if not ok]
    print('\n{0} checks, {1} failed{2}'.format(len(RESULTS), len(bad), (': ' + '; '.join(bad)) if bad else ''))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

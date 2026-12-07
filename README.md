# StrikeLines

A strike-through column for Notepad++. Click in the narrow column left of the
text to strike a line through; click again to clear it. Select several lines
(one block, separate pieces with Ctrl, or a column with Alt) and one click
inside the selection toggles them all. Use it for to-do lists, checklists and
notes where you want to see what is done without deleting it.

![Clicking the column beside a line strikes it through; selecting lines and clicking once strikes them all; a second click clears a line](docs/strikelines-demo.gif)

- Struck lines get a red line through the text, grey text, and a red dash in the column.
- Strikes are kept per file and come back when the file is opened again, and
  after Notepad++ restarts.
- They stay on their lines when lines are added or removed above them. This
  works for saved files, files with unsaved changes, and tabs that were
  never saved ("new 1").
- When a file is changed outside Notepad++, strikes find their lines again by
  the text of each line.

Since 2.0.0 StrikeLines is a native Notepad++ plugin (`StrikeLines.dll`): no
Python Script needed. Version 1.0.0, the Python Script version, still works and
is described [below](#the-python-script-version-100).

## Requirements

- Notepad++ 8.3 or newer: 64-bit, 32-bit or ARM64.
- Tested on 64-bit Notepad++ 8.9.9.1 and 8.9.8.1, on 32-bit Notepad++ 8.9.8.1,
  and on ARM64 Notepad++ 8.9.9.1 (on GitHub's Windows on ARM runner, where the
  tests run on every change to the plugin).

## Install

**Plugins Admin:** Plugins > Plugins Admin, tick **StrikeLines**, click
**Install**. Notepad++ restarts with the column. (StrikeLines has been
submitted to the Plugins Admin list; until a Notepad++ update brings the new
list, install it by hand.)

**By hand:**

1. Check whether your Notepad++ is 64-bit, 32-bit or ARM64: **? > About Notepad++**.
2. Download the matching zip from the
   [Releases page](https://github.com/dariusoh/StrikeLines/releases):
   `StrikeLines-2.0.0-x64.zip` (64-bit), `StrikeLines-2.0.0-x86.zip` (32-bit)
   or `StrikeLines-2.0.0-arm64.zip` (ARM64).
3. Close Notepad++. Make a folder named `StrikeLines` in Notepad++'s `plugins`
   folder (normally `C:\Program Files\Notepad++\plugins\StrikeLines`) and put
   `StrikeLines.dll` from the zip in it.
4. Start Notepad++. The column is there, and **Plugins > StrikeLines** has the commands.

### Moving from the Python Script version

Your strikes carry over: both versions use the same file.

1. **Plugins > Python Script > Scripts > StrikeLines - Uninstall**, then exit Notepad++.
2. Install the plugin as above.

If both are installed, the plugin stays off and tells you so, so the two never
write your strikes at the same time.

## Use

- **Mouse:** click the column beside a line.
- **Keyboard:** Settings > Shortcut Mapper > Plugin commands > **Toggle Strike**,
  and give it a key. It strikes the caret line, or every selected line.
- **Plugins > StrikeLines > About StrikeLines** shows the version, the column it
  uses and where your strikes are kept.

The plugin makes no network requests. Updates come through Plugins Admin.

## Where things are kept

All in the plugin settings folder (`%APPDATA%\Notepad++\plugins\config\`, or
`<Notepad++ folder>\plugins\Config\` when portable):

| File | What |
|---|---|
| `strikelines.json` | your strikes, per file (tabs never saved are kept under their tab name) |
| `strikelines.log` | start-up and errors, kept under 200 KB |
| `strikelines.json.bad-<date>` | a `strikelines.json` that could not be read, kept aside instead of deleted |
| `strikelines.json.unsaved-<date>-<n>` | strikes that could not be written at exit because `strikelines.json` was locked or unreadable; copy the ones you want back by hand |

Several Notepad++ windows open at once (`-multiInst`) share `strikelines.json`
safely: each writes only the files it changed.

## Uninstall

Plugins > Plugins Admin > Installed, tick StrikeLines, **Remove**. Or delete the
`plugins\StrikeLines` folder while Notepad++ is closed. `strikelines.json` stays
until you delete it.

## Known limits

- Tabs never saved are kept under their tab name ("new 1"). Two Notepad++
  windows open at the same time, each with its own "new 1", share that record.
- The same file open in two Notepad++ windows at once: each window keeps the
  strikes it shows, and the one that saves last decides what is kept for that
  file. Different files in different windows are always kept apart.
- StrikeLines uses the first free column from column 4 on. If another plugin
  takes the same column after StrikeLines starts, the two may clash.

## The Python Script version (1.0.0)

For anyone who prefers it: the same column as a script for the **Python
Script** plugin.

1. **Plugins > Plugins Admin**, tick **Python Script**, click **Install**.
2. Download `StrikeLines-1.0.0.zip` from the
   [1.0.0 release](https://github.com/dariusoh/StrikeLines/releases/tag/v1.0.0)
   and copy the files from its `scripts` folder into
   `%APPDATA%\Notepad++\plugins\config\PythonScript\scripts\`
   (portable: `<Notepad++ folder>\plugins\Config\PythonScript\scripts\`).
3. **Plugins > Python Script > Scripts > StrikeLines - Install**, then restart Notepad++.

It checks GitHub for a newer script version at most once a day (one HTTPS
request for `releases/latest/download/latest.json`; turn it off in
**StrikeLines - Settings**). The install step keeps copies of the two files it
changes (`startup.py.strikelines-bak`, `PythonScriptStartup.cnf.strikelines-bak`);
**StrikeLines - Uninstall** removes it again.

## Working on StrikeLines

- `plugin/` is the native plugin: `src/plugin.cpp` (the column, events and
  menu), `src/store.cpp` (`strikelines.json`), CMake for Visual Studio 2022.
  `python tools/build_plugin.py --build` builds x64 and x86, checks each DLL's
  machine type and version, and writes `dist/StrikeLines-<version>-<arch>.zip`
  with its sha256. The GitHub Actions workflow builds x64, x86 and arm64, and
  runs the tests on the arm64 build in ARM64 Notepad++ on a Windows on ARM runner.
- `python tests/test_plugin.py` drives a throwaway portable Notepad++ with the
  plugin through window messages: column, clicks, selections, the Toggle
  command, editing, restarts, reloads, Save As, the store (corrupt, locked, two
  windows at once), and running beside the script version. `--arch x86 --npp
  <folder>` (or `--arch arm64`) tests another build; `--control` runs it without
  the DLL (it must fail).
- `scripts/` is the Python Script version; `python tools/make_release.py` and
  `python tools/publish.py` release it; `tests/test_unsaved.py`,
  `tests/test_update.py [--net]` and `tests/test_selection.py` test it.
- `python tools/portable_copy.py` makes a separate, portable Notepad++ with
  the script version in it, next to your everyday Notepad++.
- `python tools/make_demo_gif.py` remakes the pictures in `docs/`;
  `python tools/make_social_preview.py` makes `docs/social-preview.png`.

## License

MIT. See [LICENSE](LICENSE).

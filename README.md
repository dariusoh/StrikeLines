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

StrikeLines is a script for the **Python Script** plugin, not a plugin of its
own, so it is not in Plugins Admin. You install Python Script from Plugins
Admin, then add these files.

## Requirements

- Notepad++ 8.3 or newer. Tested on 64-bit Notepad++ 8.9.9; 32-bit and ARM64 should
  work wherever Python Script installs, but have not been tested.
- The Python Script plugin, version 2.x (Plugins > Plugins Admin > Python Script).

## Install

1. In Notepad++: **Plugins > Plugins Admin**, tick **Python Script**, click **Install**.
   Notepad++ restarts.
2. Download `StrikeLines-<version>.zip` from the
   [Releases page](https://github.com/dariusoh/StrikeLines/releases).
3. Copy the files from the zip's `scripts` folder into your Python Script folder:
   - normal install: `%APPDATA%\Notepad++\plugins\config\PythonScript\scripts\`
   - portable Notepad++: `<Notepad++ folder>\plugins\Config\PythonScript\scripts\`

   (Create the folder if it does not exist yet.)
4. In Notepad++: **Plugins > Python Script > Scripts > StrikeLines - Install**.
   The column appears at once.
5. Restart Notepad++ once (**File > Exit**, then start it again). From then on
   StrikeLines starts with Notepad++.

The install step adds a few lines to your Python Script `startup.py` and sets
Python Script to run it when Notepad++ starts. It keeps copies of both files it
changes, as `startup.py.strikelines-bak` and
`PythonScriptStartup.cnf.strikelines-bak`.

## Use

- **Mouse:** click the column beside a line.
- **Keyboard:** Settings > Shortcut Mapper > Plugin commands > **StrikeLines - Toggle**,
  and give it a key. It strikes the caret line, or every selected line.

## Updates

About 15 seconds after Notepad++ starts, at most once a day, StrikeLines asks
GitHub whether a newer version is out. If there is one, you get a message box
once for that version, with what changed. Choose **Yes** to install it, then
restart Notepad++.

- **What is sent:** one HTTPS request to github.com for
  `releases/latest/download/latest.json`, with the header
  `User-Agent: StrikeLines/<version>`. Nothing about you or your files is sent.
- **Before anything changes:** the download's size and SHA-256 must match the
  release information. Only StrikeLines' own files are written, and only into
  the scripts folder. The previous files are kept in
  `%APPDATA%\Notepad++\plugins\config\strikelines_backup\<version>\`.
- **Check now:** Plugins > Python Script > Scripts > **StrikeLines - Check for Updates**.
- **Turn the daily check off:** Plugins > Python Script > Scripts >
  **StrikeLines - Settings**, set `check_updates = off`, save. The
  "Check for Updates" item still works.
- **Go back to an older version:** close Notepad++, copy the files from
  `strikelines_backup\<version>\` back into the scripts folder, then start Notepad++.

## Where things are kept

All in the plugin settings folder (`%APPDATA%\Notepad++\plugins\config\`, or
`<Notepad++ folder>\plugins\Config\` when portable):

| File | What |
|---|---|
| `strikelines.json` | your strikes, per file (tabs never saved are kept under their tab name) |
| `strikelines.ini` | settings |
| `strikelines.log` | errors and update checks, kept under 200 KB |
| `strikelines_update.json` | when it last checked, and which version it last offered |
| `strikelines_backup\` | the files replaced by each update |

## Uninstall

Plugins > Python Script > Scripts > **StrikeLines - Uninstall**. It removes the
StrikeLines lines from `startup.py` and the menu item, then lists the files you
can delete.

## Known limits

- Tested with Python Script 2.x (Python 2.7), which is what Plugins Admin
  installs. Python Script 3 (still a preview) has not been tested.
- StrikeLines uses the first free column from column 4 on. If another plugin
  takes the same column after StrikeLines starts, the two may clash.

## Working on StrikeLines

- `python tools/portable_copy.py` makes a separate, portable Notepad++ with
  StrikeLines in it (shortcut **Notepad++ StrikeLines**), next to your
  everyday Notepad++. It gets updates from the releases like any user, so a
  release can be tried there first. `--scripts` copies this folder's scripts
  in to try a change before releasing it.
- `python tools/make_release.py` builds `dist/StrikeLines-<version>.zip` and
  `dist/latest.json`, and prints the `gh release create` command.
- `python tools/publish.py` checks a release is ready and shows each step;
  `python tools/publish.py --go` publishes it: makes the GitHub repository the
  first time, pushes, sets the description and topics, creates the release,
  then downloads `latest.json` and the zip the way installed copies do and
  checks them. It also writes `dist/forum_post.md`, an announcement to post.
- `python tools/make_demo_gif.py` remakes the pictures in `docs/`;
  `python tools/make_social_preview.py` makes `docs/social-preview.png`, the
  picture GitHub shows when the repository link is shared (upload it in
  Settings > General > Social preview).
- `tests/` drives a throwaway Notepad++ copy: `python tests/test_unsaved.py`,
  `python tests/test_update.py [--net]`, `python tests/test_selection.py`.

## License

MIT. See [LICENSE](LICENSE).

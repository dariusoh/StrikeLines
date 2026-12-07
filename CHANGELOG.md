# Changelog

## 2.0.0
- StrikeLines is now a native Notepad++ plugin (`StrikeLines.dll`) for 64-bit,
  32-bit and ARM64 Notepad++ 8.3 or newer. Python Script is no longer needed.
- Same column, clicks, selections and Toggle Strike command as 1.0.0, and the same
  `strikelines.json`, so strikes carry over from the script version.
- Faster: Toggle Strike on 4,000 selected lines takes about a fifth of a second.
- A reload from disk is told apart from "Replace All in all opened documents" on a tab
  that is not showing, so strikes stay on their lines in both cases.
- Several Notepad++ windows open at once write `strikelines.json` safely: each writes
  only the files it changed. A file it cannot read is never overwritten; one that is
  not valid JSON is kept aside as `.bad-<date>`. If `strikelines.json` can't be read
  when Notepad++ starts, the plugin keeps trying, and once it can, the saved strikes and
  the ones made meanwhile are kept together. If it can't be written when Notepad++ closes,
  that session's strikes go to a `.unsaved-<date>-<n>` file of their own.
- Opening a file whose saved lines all moved is fast, even with thousands of them.
- No network access: updates come through Plugins Admin.
- If the Python Script version is still installed, the plugin stays off and says how to
  remove the script version.

## 1.0.0
- A clickable column left of the text strikes a line through; click again to clear it.
  With several lines selected, one click toggles them all, including separate pieces
  selected with Ctrl and column selections made with Alt.
- The StrikeLines - Toggle command does the same for the caret line or the selection,
  in one step: about a second for 4,000 selected lines.
- Strikes are kept per file and follow their lines when lines are added or removed above,
  for saved files, files with unsaved changes and tabs that were never saved.
- Once a day it can tell you when a newer version is out and install it for you
  (Plugins > Python Script > Scripts > StrikeLines - Settings turns this off).

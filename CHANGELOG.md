# Changelog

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

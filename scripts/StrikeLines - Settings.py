# StrikeLines: open strikelines.ini (daily update check on or off).
from Npp import notepad

import strike_lines_update

notepad.open(strike_lines_update.settings_file().encode('utf-8'))   # Python Script takes UTF-8

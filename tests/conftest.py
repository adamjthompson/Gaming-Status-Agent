"""Loads the real agents. The Windows one uses parts of Python that exist only
on Windows, so other systems get stand-ins for those."""

import ctypes
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).parent.parent

# Both agents write their config and log below these folders.
_HOME = tempfile.mkdtemp(prefix="gsa-tests-")
for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
             "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
    os.environ[name] = _HOME

if sys.platform != "win32":
    for name in ("winreg", "tkinter", "tkinter.messagebox", "tkinter.ttk",
                 "tkinter.scrolledtext", "pystray"):
        sys.modules[name] = MagicMock()
    ctypes.WINFUNCTYPE = MagicMock()
    ctypes.windll = MagicMock()

sys.path[:0] = [str(ROOT / "windows"), str(ROOT / "linux")]

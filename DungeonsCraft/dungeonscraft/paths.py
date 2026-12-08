"""Where things live on disk. Every module finds assets through here, never via __file__."""
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    # Packaged with PyInstaller (see BUILD.md). sys._MEIPASS is where PyInstaller
    # actually put the bundled "assets" folder:
    #   --onedir (PyInstaller 6+): the "_internal" folder it creates next to the
    #     exe at build time -- a normal, persistent, writable folder, not a temp
    #     one, so saves are fine here too.
    #   --onefile: a real temp folder that IS wiped on every exit -- BUILD.md
    #     already says to use --onedir instead, for exactly this reason.
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    ROOT = Path(__file__).resolve().parents[1]      # the folder that holds main.py

ASSETS_DIR = ROOT / "assets"                    # read-only art / sound / fonts
SAVES_DIR = ROOT / "saves"                      # runtime data: save slots, settings, seed
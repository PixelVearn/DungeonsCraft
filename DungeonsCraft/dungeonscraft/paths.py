"""Where things live on disk. Every module finds assets through here, never via __file__."""
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    # Packaged with PyInstaller (see BUILD.md): assets and saves live next to the
    # executable, exactly as ROOT/assets and ROOT/saves do in a normal checkout.
    # This is correct for a --onedir build (recommended -- see BUILD.md). A
    # --onefile build instead extracts everything to a temp folder that is wiped
    # on every launch, so it must NOT be used as-is or saves would vanish each run.
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parents[1]      # the folder that holds main.py

ASSETS_DIR = ROOT / "assets"                    # read-only art / sound / fonts
SAVES_DIR = ROOT / "saves"                      # runtime data: save slots, settings, seed
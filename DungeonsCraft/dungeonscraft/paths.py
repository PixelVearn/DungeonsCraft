"""Where things live on disk. Every module finds assets through here, never via __file__."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]      # the folder that holds main.py
ASSETS_DIR = ROOT / "assets"                    # read-only art / sound / fonts
SAVES_DIR = ROOT / "saves"                      # runtime data: save slots, settings, seed

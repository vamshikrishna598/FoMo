"""Keep writable local state outside the installed application."""
import os
from pathlib import Path

DATA_DIR = Path(os.getenv("FOMO_DATA_DIR") or Path.home() / ".fomo").expanduser()
DATA_DIR.mkdir(parents=True, exist_ok=True)

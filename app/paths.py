"""Where GIMapSync keeps its files (all inside the GIMapSync folder, so it stays portable)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"   # app settings
LOG_DIR = ROOT / "logs"              # one log file per run
DATA_DIR = ROOT / "data"             # runtime data
WEB_PROFILE_DIR = DATA_DIR / "profile"  # website state (marker selections, login)
WEB_CACHE_DIR = DATA_DIR / "cache"      # website cache (map tiles, icons)
TRACK_DIR = DATA_DIR / "track"          # tracker map data, search index
MOTION_PATH = TRACK_DIR / "motion.json"  # learned speeds, mouse sensitivity, map scales
RECORD_DIR = ROOT / "recordings"     # play-session recordings for tracker tuning

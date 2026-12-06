"""GIMapSync launcher: Genshin map overlay with a minimap mode and position tracker.
Personal use only. The app lives in app/, the tracker in tracker/."""

import os
import sys

# numpy's math library (OpenBLAS) reserves a buffer per CPU thread on import
# (~490 MB on a 16-thread CPU); GIMapSync doesn't use it, so one thread is enough.
# Must be set before numpy is imported.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from app.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

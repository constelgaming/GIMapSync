"""Player position tracking for GIMapSync.

Layer 1 (vision): matcher (minimap vs. world maps), arrow (player direction),
autofind (where the minimap is on screen). Layer 2: inputs (keys, raw mouse)
and motion (Kalman filter mixing both). layers/build manage the map data."""

import os

# For `python -m tracker`: keep numpy's OpenBLAS from reserving a buffer per CPU
# thread (~490 MB on 16 threads). No effect if numpy is already imported.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

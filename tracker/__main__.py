"""Tracker tools from a terminal (the app does all of this by itself):

    python -m tracker check            compare built map data with the website
    python -m tracker build [LAYER..]  build/update map data (default: what check lists)
    python -m tracker find             find the minimap on screen, print the area
    python -m tracker run              match the minimap in config.json's area, show a debug window
    python -m tracker replay [FILE]    rerun the tracker on a recording (default: newest in recordings/)
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRACK_DIR = ROOT / "data" / "track"
CONFIG = ROOT / "config.json"
PROCESSES = ["GenshinImpact.exe", "YuanShen.exe"]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("cmd", choices=["check", "build", "find", "run", "replay"])
    p.add_argument("layers", nargs="*", help="build: layer keys (teyvat, enkanomiya, ...); "
                                             "replay: recording file")
    args = p.parse_args()
    TRACK_DIR.mkdir(parents=True, exist_ok=True)
    from . import build, layers
    build.migrate_old_layout(TRACK_DIR)

    if args.cmd in ("check", "build"):
        versions = layers.fetch_versions()
        todo = build.needs_build(TRACK_DIR, versions)
        if args.cmd == "check" or not (todo or args.layers):
            for key, version, reason in todo:
                print(f"{layers.BY_KEY[key].name}: {reason}")
            print("up to date" if not todo else f"{len(todo)} layer(s) to build")
            return
        if args.layers:
            todo = [(k, versions["overlays"] if k == layers.OVERLAY_LAYER.key
                     else versions[layers.BY_KEY[k].folder], "requested") for k in args.layers]
        for key, version, _ in todo:
            build.build_any(TRACK_DIR, key, version)

    elif args.cmd == "replay":
        from .recording import replay
        if args.layers:
            path = Path(args.layers[0])
        else:
            recs = sorted((ROOT / "recordings").glob("*.gimrec"))
            if not recs:
                print("no recordings in", ROOT / "recordings")
                return 1
            path = recs[-1]
        print("replaying", path, f"({path.stat().st_size / 2**20:.1f} MB)")
        replay(path, TRACK_DIR, TRACK_DIR / "motion.json")

    elif args.cmd == "find":
        from .autofind import find_on_screen
        region, rect = find_on_screen(PROCESSES)
        print("game window:", rect)
        print("minimap area:", region)

    elif args.cmd == "run":
        import cv2
        import mss
        import numpy as np
        from .arrow import read_arrow
        from .matcher import Matcher, minimap_mask
        region = json.loads(CONFIG.read_text())["track_region"]
        matcher = Matcher(TRACK_DIR)
        mask = minimap_mask(region["height"], region["width"])
        near = None
        with mss.MSS() as sct:
            while True:
                t0 = time.perf_counter()
                bgr = np.ascontiguousarray(np.array(sct.grab(region))[..., :3])
                hit = matcher.locate(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), mask, near)
                heading = read_arrow(bgr)
                near = (hit[0], hit[1], hit[2]) if hit else None
                print(hit, "arrow", heading, f"{(time.perf_counter() - t0) * 1000:.0f} ms")
                cv2.imshow("tracker (Esc to quit)", cv2.resize(bgr, (300, 300)))
                if cv2.waitKey(max(1, int(200 - (time.perf_counter() - t0) * 1000))) == 27:
                    break


if __name__ == "__main__":
    sys.exit(main())

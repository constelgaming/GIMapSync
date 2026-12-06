"""Download a map layer's tiles, stitch them and compute SIFT features.

Per layer, in <track_dir>/<layer key>/:
    tiles/<version>/<z>/<x>_<y>.jpg   downloaded tiles (cache; empty file = 404)
    map.jpg                           stitched map (north up)
    features.npz                      SIFT keypoint positions + descriptors
    meta.json                         layer, version, zoom, tile origin, size
"""

import json
import shutil
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .layers import BY_KEY, LAYERS, OVERLAY_LAYER, TILE_URL, fetch_overlays, mercator_tile

TILE = 256
BASE_ZOOM = 10   # lowest zoom with tiles on every layer; used to find the extent
PROBE = 10       # probe tile x/y in -PROBE..PROBE at BASE_ZOOM
# The game's minimap shows the world ~3x larger than the site's zoom 12 (measured:
# 0.31 map px per minimap px), too far apart to match reliably; zoom 13 halves that.
# A layer without zoom-13 tiles is built from its best zoom and enlarged, so every
# layer has the same pixel scale (positions and learned speeds stay comparable).
BUILD_ZOOM = 13
# Underground/indoor overlay pictures come at 2x the build zoom, and the minimap shows
# them zoomed in 2-3x: shrinking them to the build zoom lost the detail needed to match
# (indoor match rate 17% -> 73% in a recording). So find their features at up to this
# many pixels per map pixel; positions are still stored in build-zoom pixels.
OVERLAY_DETAIL = 2
# Same for Teyvat's towns and buildings, where the minimap zooms in 3x: there zoom-13
# features gave only 4-6 agreeing points. Teyvat's features are found on zoom-14 tiles
# (positions still in zoom-13 px): surface matches doubled in recordings. They replace
# the zoom-13 ones (adding both matched no better), +260 MB memory.
FEATURE_ZOOM = {"teyvat": 14}


def fetch(url, tries=3):
    """Tile bytes, or None if it doesn't exist (404). Retries slow/failed downloads."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == tries - 1:
                raise
        time.sleep(1 + attempt)


def tile(cache_dir, layer, version, z, x, y):
    """Tile as BGR image (cached on disk), or None if it doesn't exist."""
    path = cache_dir / str(z) / f"{x}_{y}.jpg"
    if path.exists():
        data = path.read_bytes()
    else:
        data = fetch(TILE_URL.format(folder=layer.folder, version=version, z=z, x=x, y=y))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data or b"")
    if not data:
        return None
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def build_layer(track_dir, layer_key, version, zoom=BUILD_ZOOM, progress=print):
    layer = BY_KEY[layer_key]
    out = track_dir / layer.key
    cache = out / "tiles" / version

    def tiles_parallel(z, coords, label):
        result = {}
        with ThreadPoolExecutor(16) as pool:
            for i, (c, img) in enumerate(zip(coords, pool.map(
                    lambda c: tile(cache, layer, version, z, *c), coords))):
                result[c] = img
                if i % 50 == 0:
                    progress(f"{layer.name}: {label} {i}/{len(coords)}")
        return result

    # 1. Which tiles exist at the base zoom -> map extent.
    probe = [(x, y) for x in range(-PROBE, PROBE + 1) for y in range(-PROBE, PROBE + 1)]
    found = [c for c, img in tiles_parallel(BASE_ZOOM, probe, "finding map size").items()
             if img is not None]
    if not found:
        raise RuntimeError(f"no tiles found for {layer.name} {version}")
    f = 2 ** (zoom - BASE_ZOOM)
    x0, x1 = min(c[0] for c in found) * f, (max(c[0] for c in found) + 1) * f
    y0, y1 = min(c[1] for c in found) * f, (max(c[1] for c in found) + 1) * f
    w, h = (x1 - x0) * TILE, (y1 - y0) * TILE

    # Highest zoom (<= zoom) this layer has tiles for.
    src = zoom
    while src > BASE_ZOOM and not any(
            tile(cache, layer, version, src, cx * 2 ** (src - BASE_ZOOM), cy * 2 ** (src - BASE_ZOOM))
            is not None for cx, cy in found[:12]):
        src -= 1
    k = 2 ** (zoom - src)

    # 2. Download and stitch at the source zoom. Tile y grows upward, image rows downward.
    sx0, sx1, sy0, sy1 = x0 // k, x1 // k, y0 // k, y1 // k
    coords = [(x, y) for x in range(sx0, sx1) for y in range(sy0, sy1)]
    canvas = np.zeros((h // k, w // k, 3), np.uint8)
    for (x, y), img in tiles_parallel(src, coords, "downloading tiles").items():
        if img is not None:
            px, py = (x - sx0) * TILE, (sy1 - 1 - y) * TILE
            canvas[py:py + TILE, px:px + TILE] = img
    if k > 1:  # enlarge to the common scale
        progress(f"{layer.name}: has zoom {src} at most, enlarging to zoom {zoom}")
        canvas = cv2.resize(canvas, (w, h), interpolation=cv2.INTER_CUBIC)
    cv2.imwrite(str(out / "map.jpg"), canvas, [cv2.IMWRITE_JPEG_QUALITY, 90])

    # 3. SIFT features, block by block to keep memory low.
    progress(f"{layer.name}: finding features")
    gray = cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY)
    pts, descs = [], []
    fz = FEATURE_ZOOM.get(layer.key, zoom) if k == 1 else zoom
    if fz == zoom:
        _sift_blocks(gray, 0, 0, pts, descs)
    else:
        _sift_finer(gray, fz - zoom, (x0, y1), lambda cs, label: tiles_parallel(fz, cs, label),
                    pts, descs, progress, layer.name)
    np.savez(out / "features.npz", pts=np.float32(pts).reshape(-1, 2),
             des=np.float32(descs).reshape(-1, 128))
    meta = {"layer": layer.key, "folder": layer.folder, "version": version, "zoom": zoom,
            "tile_x0": x0, "tile_y0": y0, "width": w, "height": h, "features": len(pts),
            "feature_zoom": fz}
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    # Downloaded tiles no longer needed: other versions and other zooms (keep the
    # extent probe and the source zoom so a rebuild doesn't download them again).
    for vdir in (out / "tiles").iterdir():
        if vdir.name != version:
            shutil.rmtree(vdir, ignore_errors=True)
    for zdir in cache.iterdir():
        if zdir.name not in (str(BASE_ZOOM), str(src), str(fz)):
            shutil.rmtree(zdir, ignore_errors=True)
    progress(f"{layer.name}: done, {len(pts)} features")
    return meta


def _sift_blocks(gray, ox, oy, pts, descs, keep=None, f=1):
    """SIFT on gray in 1024 px blocks; adds (x, y) = ((pixel + (ox, oy)) / f) and descriptors.
    keep = (top, bottom): only keypoints in these rows of gray."""
    sift = cv2.SIFT_create()
    block, pad = 1024, 64
    h, w = gray.shape
    top, bottom = keep or (0, h)
    for by in range(top, bottom, block):
        for bx in range(0, w, block):
            sub = gray[max(by - pad, 0):by + block + pad, max(bx - pad, 0):bx + block + pad]
            if sub.max() < 10:  # empty (black) area
                continue
            kps, des = sift.detectAndCompute(sub, None)
            if des is None:
                continue
            sx, sy = max(bx - pad, 0), max(by - pad, 0)
            for kp, d in zip(kps, des):
                x, y = kp.pt[0] + sx, kp.pt[1] + sy
                if bx <= x < bx + block and by <= y < min(by + block, bottom):  # block core only
                    pts.append(((x + ox) / f, (y + oy) / f))
                    descs.append(d)


def _sift_finer(gray, extra, origin, get_tiles, pts, descs, progress, name):
    """Features from tiles `extra` zooms finer than gray (the stitched map), positions in
    gray's pixels; get_tiles(coords, label) -> {coords: tile}. The finer map is too big for memory (Teyvat at zoom 14: 2 GB), so it is
    stitched in bands of tile rows; only tiles under non-empty parts of gray are fetched."""
    f, (x0, y1) = 2 ** extra, origin  # tile x of the left edge, tile y above the top
    h, w = gray.shape
    rows, cols = h * f // TILE, w * f // TILE  # finer tiles; row 0 = top
    used = {(c, r) for r in range(rows) for c in range(cols)
            if gray[r * TILE // f:(r + 1) * TILE // f, c * TILE // f:(c + 1) * TILE // f].max() >= 10}
    band = 4  # tile rows per band, plus one above and below for keypoints near the edge
    for r0 in range(0, rows, band):
        progress(f"{name}: finding features {r0 * 100 // rows}%")
        rs = range(max(r0 - 1, 0), min(r0 + band + 1, rows))
        want = [(c, r) for r in rs for c in range(cols) if (c, r) in used]
        if not any(r0 <= r < r0 + band for _, r in want):
            continue
        tiles = get_tiles([(x0 * f + c, y1 * f - 1 - r) for c, r in want], "downloading detail")
        img = np.zeros((len(rs) * TILE, cols * TILE), np.uint8)
        for c, r in want:
            t = tiles.get((x0 * f + c, y1 * f - 1 - r))
            if t is not None:
                img[(r - rs[0]) * TILE:(r - rs[0] + 1) * TILE, c * TILE:(c + 1) * TILE] = cv2.cvtColor(t, cv2.COLOR_BGR2GRAY)
        top = (r0 - rs[0]) * TILE
        _sift_blocks(img, 0, rs[0] * TILE, pts, descs, (top, top + min(band, rows - r0) * TILE), f)


def build_overlays(track_dir, version, progress=print):
    """Teyvat's underground/indoor overlay pictures as one extra matchable layer.
    Each overlay is scaled to Teyvat's build zoom and placed at its map position,
    so a match gives a Teyvat position directly."""
    teyvat = json.loads((track_dir / "teyvat" / "meta.json").read_text())
    z, x0 = teyvat["zoom"], teyvat["tile_x0"]
    top = teyvat["tile_y0"] + teyvat["height"] // TILE  # tile y above the map
    out = track_dir / OVERLAY_LAYER.key
    png_dir = out / "png"
    png_dir.mkdir(parents=True, exist_ok=True)
    overlays = fetch_overlays()
    if not overlays:
        raise RuntimeError("no overlays found on the website")

    def to_px(lng, lat):
        u, v = mercator_tile(lng, lat, z)
        return (u - x0) * TILE, (top - v) * TILE

    def download(o):
        path = png_dir / o["url"].rsplit("/", 1)[-1]
        if not path.exists():
            path.write_bytes(fetch(o["url"]) or b"")
        return path

    with ThreadPoolExecutor(16) as pool:
        files = list(pool.map(download, overlays))
    sift = cv2.SIFT_create()
    pts, descs = [], []
    for i, (o, path) in enumerate(zip(overlays, files)):
        if i % 25 == 0:
            progress(f"{OVERLAY_LAYER.name}: overlay {i}/{len(overlays)}")
        data = path.read_bytes()
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED) if data else None
        if img is None:
            continue
        b = o["bounds"]
        X0, Y0 = to_px(b["west"], b["north"])
        X1, Y1 = to_px(b["east"], b["south"])
        if X1 - X0 < 16 or Y1 - Y0 < 16:
            continue
        k = min(img.shape[1] / (X1 - X0), OVERLAY_DETAIL)  # picture px per map px
        w, h = int(round((X1 - X0) * k)), int(round((Y1 - Y0) * k))
        shrink = w < img.shape[1]
        img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA if shrink else cv2.INTER_CUBIC)
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
        alpha = img[..., 3] if img.shape[2] == 4 else np.full((h, w), 255, np.uint8)
        # opaque part only, shrunk a little so the overlay's cut-out edge isn't a feature
        e = max(5, round(5 * k))
        mask = cv2.erode((alpha > 128).astype(np.uint8) * 255, np.ones((e, e), np.uint8))
        kps, des = sift.detectAndCompute(cv2.cvtColor(img[..., :3], cv2.COLOR_BGR2GRAY), mask)
        if des is None:
            continue
        pts.extend((kp.pt[0] * (X1 - X0) / w + X0, kp.pt[1] * (Y1 - Y0) / h + Y0) for kp in kps)
        descs.extend(des)
    np.savez(out / "features.npz", pts=np.float32(pts).reshape(-1, 2),
             des=np.float32(descs).reshape(-1, 128))
    meta = dict(teyvat, layer=OVERLAY_LAYER.key, frame="teyvat", version=version,
                overlays=len(overlays), features=len(pts), detail=OVERLAY_DETAIL)
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    keep = {p.name for p in files}
    for old in png_dir.iterdir():  # overlays the site no longer lists
        if old.name not in keep:
            old.unlink()
    progress(f"{OVERLAY_LAYER.name}: done, {len(overlays)} overlays, {len(pts)} features")
    return meta


def build_any(track_dir, key, version, progress=print):
    if key == OVERLAY_LAYER.key:
        return build_overlays(track_dir, version, progress)
    return build_layer(track_dir, key, version, progress=progress)


def built_layers(track_dir):
    """{layer key: meta} for every layer with complete map data."""
    result = {}
    for layer in LAYERS + [OVERLAY_LAYER]:
        d = track_dir / layer.key
        try:
            meta = json.loads((d / "meta.json").read_text())
        except (OSError, ValueError):
            continue
        if (d / "features.npz").exists():
            result[layer.key] = meta
    return result


def needs_build(track_dir, versions):
    """[(layer key, site version, reason)] for layers missing or older than the site."""
    built = built_layers(track_dir)
    todo = []
    for layer in LAYERS:
        version = versions.get(layer.folder)
        if version is None:
            continue  # layer not on the site any more
        if layer.key not in built:
            todo.append((layer.key, version, "not built"))
        elif built[layer.key].get("version") != version:
            todo.append((layer.key, version, f"updated {built[layer.key].get('version')} -> {version}"))
        elif (built[layer.key].get("zoom") != BUILD_ZOOM or built[layer.key].get("feature_zoom", BUILD_ZOOM)
              != FEATURE_ZOOM.get(layer.key, BUILD_ZOOM)):
            todo.append((layer.key, version, "needs more detail"))
    # Underground/indoor overlays: built after Teyvat, rebuilt when Teyvat is
    # (they use its size and position) or when the site's overlay list changes.
    ov_version = versions.get("overlays")
    if ov_version:
        ug = built.get(OVERLAY_LAYER.key)
        if ug is None:
            todo.append((OVERLAY_LAYER.key, ov_version, "not built"))
        elif ug.get("version") != ov_version:
            todo.append((OVERLAY_LAYER.key, ov_version, "site changed its overlays"))
        elif any(k == "teyvat" for k, _, _ in todo) or ug.get("zoom") != BUILD_ZOOM:
            todo.append((OVERLAY_LAYER.key, ov_version, "follows Teyvat rebuild"))
        elif ug.get("detail") != OVERLAY_DETAIL:
            todo.append((OVERLAY_LAYER.key, ov_version, "needs more detail"))
    return todo


def migrate_old_layout(track_dir):
    """Move map data from the single-layer layout (before map layers) into teyvat/."""
    old_meta = track_dir / "meta.json"
    new = track_dir / "teyvat"
    if not old_meta.exists() or new.exists():
        return False
    meta = json.loads(old_meta.read_text())
    zoom = meta["zoom"]
    meta.update(layer="teyvat", folder="map-teyvat", version="v72-rc1")
    new.mkdir(parents=True)
    if (track_dir / "tiles").exists():
        (new / "tiles").mkdir()
        shutil.move(str(track_dir / "tiles"), str(new / "tiles" / "v72-rc1"))
    for old, name in ((f"map_z{zoom}.jpg", "map.jpg"), (f"features_z{zoom}.npz", "features.npz")):
        if (track_dir / old).exists():
            shutil.move(str(track_dir / old), str(new / name))
    data = np.load(new / "features.npz")
    meta["features"] = len(data["pts"])
    (new / "meta.json").write_text(json.dumps(meta, indent=2))
    old_meta.unlink()
    return True

"""The website's map layers, their tile versions, and Teyvat's underground/indoor overlays."""

import hashlib
import json
import math
import re
import urllib.request
from collections import namedtuple

SITE = "https://genshin-impact-map.appsample.com"
TILE_URL = "https://game-cdn.appsample.com/gim/{folder}/{version}/{z}/tile-{x}_{y}.jpg"

Layer = namedtuple("Layer", "key name path folder")
LAYERS = [
    Layer("teyvat", "Teyvat", "/", "map-teyvat"),
    Layer("enkanomiya", "Enkanomiya", "/enkanomiya/", "map-enkanomiya"),
    Layer("chasm", "The Chasm", "/chasm/", "map-chasm"),
    Layer("bygone", "Sea of Bygone Eras", "/sea-of-bygone-eras/", "map-bygone-eras"),
    Layer("ancient", "Ancient Sacred Mountain", "/ancient_sacred_mountain/", "map-ancient-sacred"),
    Layer("temple", "Temple of Space", "/temple_of_space/", "map-temple-of-space"),
    Layer("moon", "Frost Moon", "/frost_moon/", "map-moon"),
]
# Teyvat's underground and indoor floor maps (caves, palaces...): picture overlays on
# Teyvat, matched as one extra layer whose positions are Teyvat positions.
OVERLAY_LAYER = Layer("teyvat_ug", "Teyvat underground & indoor", "/", "map-teyvat")
BY_KEY = {layer.key: layer for layer in LAYERS + [OVERLAY_LAYER]}


def _site_html(timeout):
    req = urllib.request.Request(SITE + "/", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _teyvat_overlays(html):
    """Teyvat's overlay list from the site config embedded in the page, or []."""
    text = html.replace('\\"', '"')
    start = text.find('"maps":[')
    if start < 0:
        return []
    i = start + len('"maps":')
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "[":
            depth += 1
        elif text[j] == "]":
            depth -= 1
            if depth == 0:
                break
    try:
        maps = json.loads(text[i:j + 1].replace('"$undefined"', "null"))
    except ValueError:
        return []
    teyvat = next((m for m in maps if m.get("key") == "teyvat"), {})
    return [o for o in teyvat.get("overlays") or [] if o.get("url") and o.get("bounds")]


def overlays_version(overlays):
    """Short fingerprint of the overlay list (changes when the site adds/edits overlays)."""
    data = json.dumps([[o["id"], o["url"], o["bounds"]] for o in overlays], sort_keys=True)
    return hashlib.sha1(data.encode()).hexdigest()[:12]


def fetch_versions(timeout=20):
    """{folder: version} as the website uses them, e.g. {'map-teyvat': 'v72-rc1'},
    plus 'overlays': fingerprint of Teyvat's underground/indoor overlays."""
    html = _site_html(timeout)
    versions = dict(re.findall(r"gim/(map-[a-z-]+)/([A-Za-z0-9.-]+)/\{z\}", html))
    overlays = _teyvat_overlays(html)
    if overlays:
        versions["overlays"] = overlays_version(overlays)
    return versions


def fetch_overlays(timeout=20):
    return _teyvat_overlays(_site_html(timeout))


def mercator_tile(lng, lat, zoom):
    """Site tile coordinates (u right, v up) of a map position in degrees."""
    u = lng / 360 * 2 ** zoom
    v = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) / (2 * math.pi) * 2 ** zoom
    return u, v


def layer_for_path(path):
    """Layer shown at a site URL path ('/zh/chasm/' -> chasm), or None."""
    path = re.sub(r"^/[a-z]{2}(?=/)", "", path or "/") or "/"
    for layer in LAYERS:
        if layer.path != "/" and path.startswith(layer.path):
            return layer
    return BY_KEY["teyvat"] if path == "/" else None

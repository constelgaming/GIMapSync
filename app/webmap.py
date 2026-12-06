"""The website inside GIMapSync: browser profile and the code injected into the page."""

from PySide6.QtCore import Qt
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView

from . import paths

URL = "https://genshin-impact-map.appsample.com"
CACHE_MAX_BYTES = 2**31 - 1  # ~2 GB disk cache (Qt's max) so map tiles are not evicted

# Always hide the right-side panels (site links, farm-day box, ads); keep the
# map and the left sidebar. In minimap mode, hide everything except the map.
MINIMAP_CSS = """
main > *:not(:has(.leaflet-container)):not(aside:first-of-type) { display: none !important; }
html.gim-mini body > *:not(main) { display: none !important; }
html.gim-mini main > *:not(:has(.leaflet-container)) { display: none !important; }
html.gim-mini main > *:has(.leaflet-container) { top: 0 !important; }
"""
INJECT_CSS_JS = f"""
(() => {{
  const s = document.createElement('style');
  s.textContent = {MINIMAP_CSS!r};
  document.head.appendChild(s);
}})();
"""

# Player marker. The tracker gives a position in tile units at zoom `zr`
# (u: tile x, v: tile y, y grows upward like the site's tiles) on one map layer
# (tile folder, e.g. map-teyvat). The marker is placed relative to any tile
# <img> of that layer, so it follows pans/zooms without the site's internals.
# A ring shows the position uncertainty (2 sigma) when it is large enough to see.
PLAYER_JS = r"""
(() => {
  let player = null;  // {u, v, zr, folder, sigma, state: 'live' | 'estimated' | 'lost'}
  const COLORS = {live: '#09f', estimated: '#7cd3ff', lost: '#888'};
  let follow = false, map = null;
  const TILE_RE = /\/(map-[a-z-]+)\/[^/]+\/(\d+)\/tile-(-?\d+)_(-?\d+)\.jpg/;
  const dot = document.createElement('div');
  dot.style.cssText = 'position:absolute;width:16px;height:16px;margin:-8px 0 0 -8px;' +
    'border-radius:50%;border:3px solid #fff;pointer-events:none;z-index:1001;display:none;' +
    'box-shadow:0 0 0 4px rgba(0,170,255,.35),0 0 8px #000;';
  const ring = document.createElement('div');
  ring.style.cssText = 'position:absolute;border-radius:50%;pointer-events:none;z-index:1000;' +
    'display:none;border:2px dashed rgba(124,211,255,.9);background:rgba(0,153,255,.08);';

  // Redraw the dot only when something changed (map moved/zoomed, new position),
  // not every screen refresh; during a zoom animation, every frame for its length.
  let pending = false, animUntil = 0;
  function schedule() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; place(); if (performance.now() < animUntil) schedule(); });
  }

  // The site's Leaflet map object isn't exposed; grab it the next time it fires an event.
  (function hookLeaflet() {
    if (!(window.L && L.Evented && L.Map)) return setTimeout(hookLeaflet, 200);
    const fire = L.Evented.prototype.fire;
    L.Evented.prototype.fire = function () {
      if (this instanceof L.Map && this !== map) {
        map = this;
        map.on('move zoom moveend zoomend resize viewreset', schedule);
        map.on('zoomanim', () => { animUntil = performance.now() + 400; schedule(); });
      }
      return fire.apply(this, arguments);
    };
  })();

  // Player position (px relative to the map container) and px per tracker px, or null.
  function playerPos(box) {
    for (const img of box.querySelectorAll('img.leaflet-tile')) {
      const m = TILE_RE.exec(img.src);
      const r = img.getBoundingClientRect();
      if (!m || m[1] !== player.folder || r.width === 0) continue;
      const [z, x, y] = [+m[2], +m[3], +m[4]];
      const s = 2 ** (z - player.zr);
      const b = box.getBoundingClientRect();
      return {x: r.left - b.left + (player.u * s - x) * r.width,
              y: r.top - b.top + (y + 1 - player.v * s) * r.height,
              w: b.width, h: b.height, scale: s * r.width / 256};
    }
    return null;  // this layer's tiles are not shown
  }

  function getMap(box) {
    if (!map) {  // make Leaflet fire an event so the hook above sees the map
      const r = box.getBoundingClientRect();
      for (const type of ['mouseover', 'mousemove'])
        box.dispatchEvent(new MouseEvent(type, {bubbles: true, clientX: r.left + 5, clientY: r.top + 5}));
    }
    return map;
  }

  function centerOnPlayer() {
    const box = document.querySelector('.leaflet-container');
    if (!follow || !player || !box || !getMap(box)) return;
    const p = playerPos(box);
    if (!p) return;
    const dx = p.x - p.w / 2, dy = p.y - p.h / 2;
    if (Math.hypot(dx, dy) < 4) return;  // don't re-render the map for tiny moves
    // small steps (15 per second) without animation look smooth; big jumps glide
    const big = Math.hypot(dx, dy) > 60;
    map.panBy([dx, dy], {animate: big, duration: 0.25});
  }

  window.__gimSetPlayer = (u, v, zr, state, folder, sigma) => {
    if (u !== null) player = {u, v, zr, folder, sigma};
    if (!player) return;
    player.state = state;
    const box = document.querySelector('.leaflet-container');
    if (box) getMap(box);  // attach the redraw hooks as early as possible
    if (state !== 'lost') centerOnPlayer();
    schedule();
  };
  window.__gimClearPlayer = () => { player = null; schedule(); };  // tracking off
  window.__gimSetFollow = (on) => { follow = on; centerOnPlayer(); };

  function place() {
    if (!player) { dot.style.display = ring.style.display = 'none'; return; }
    const box = document.querySelector('.leaflet-container');
    const p = player && box && playerPos(box);
    if (!p) { dot.style.display = ring.style.display = 'none'; return; }
    if (dot.parentNode !== box) { box.appendChild(ring); box.appendChild(dot); }
    dot.style.left = p.x + 'px';
    dot.style.top = p.y + 'px';
    dot.style.background = COLORS[player.state] || COLORS.lost;
    dot.style.display = 'block';
    const radius = Math.min(300, 2 * (player.sigma || 0) * p.scale);
    if (radius > 12 && player.state !== 'lost') {
      Object.assign(ring.style, {left: (p.x - radius) + 'px', top: (p.y - radius) + 'px',
        width: 2 * radius + 'px', height: 2 * radius + 'px', display: 'block'});
    } else {
      ring.style.display = 'none';
    }
  }
})();
"""


# Ad and tracking services the map page loads (measured: ~25 of them, most of the
# page's scripts, frames and memory). Blocking them doesn't affect the map, markers,
# the site's own servers or Google sign-in.
BLOCKED_DOMAINS = (
    "nitropay.com", "nit.ro", "nitrocnct.com", "doubleclick.net", "googlesyndication.com",
    "googletagmanager.com", "google-analytics.com", "googleadservices.com", "adservice.google.com",
    "ad-delivery.net", "confiant-integrations.net", "btloader.com", "scorecardresearch.com",
    "amazon-adsystem.com", "id5-sync.com", "dns-finder.com", "scalibur.io", "privacymanager.io",
    "criteo.com", "adsrvr.org", "hadronid.net", "crwdcntrl.net", "fastclick.net", "ad.gt",
)


class AdBlocker(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        host = info.requestUrl().host()
        for domain in BLOCKED_DOMAINS:
            if host == domain or host.endswith("." + domain):
                info.block(True)
                return


class MapPage(QWebEnginePage):
    """Page that can open popups (e.g. "Sign in with Google"). Without this, Qt
    drops window.open() and the site waits forever for the sign-in popup."""
    popups = []  # keep popup windows alive until closed

    def createWindow(self, _type):
        view = QWebEngineView()
        view.setAttribute(Qt.WA_DeleteOnClose)
        page = MapPage(self.profile(), view)  # same profile: the sign-in reaches the map
        view.setPage(page)
        view.setWindowTitle("GIMapSync - sign in")
        view.resize(520, 680)
        page.titleChanged.connect(view.setWindowTitle)
        page.windowCloseRequested.connect(view.close)  # the site closes it when done
        view.destroyed.connect(lambda: MapPage.popups.remove(view) if view in MapPage.popups else None)
        MapPage.popups.append(view)
        view.show()
        return page


def make_profile(parent):
    """Persistent browser profile so the site remembers selected markers etc."""
    profile = QWebEngineProfile("gimapsync", parent)
    profile.setPersistentStoragePath(str(paths.WEB_PROFILE_DIR))
    profile.setCachePath(str(paths.WEB_CACHE_DIR))
    profile.setHttpCacheType(QWebEngineProfile.DiskHttpCache)
    profile.setHttpCacheMaximumSize(CACHE_MAX_BYTES)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
    profile.ad_blocker = AdBlocker(profile)  # keep a reference: Qt doesn't own it
    profile.setUrlRequestInterceptor(profile.ad_blocker)
    script = QWebEngineScript()
    # Profile scripts run on every page, including sign-in popups (Google's page
    # keeps its form in <main>, which MINIMAP_CSS would hide). Only touch the map site.
    host = URL.split("//", 1)[1]
    script.setSourceCode(f"if (location.hostname === {host!r}) {{\n{INJECT_CSS_JS}\n{PLAYER_JS}\n}}")
    script.setInjectionPoint(QWebEngineScript.DocumentReady)
    script.setWorldId(QWebEngineScript.MainWorld)
    profile.scripts().insert(script)
    return profile

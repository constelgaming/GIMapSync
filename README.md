# GIMapSync

A Windows overlay for Genshin Impact. It shows the
[interactive map](https://genshin-impact-map.appsample.com/) in its own window, with a small
always-on-top **minimap** you can navigate with while you play, and a **position tracker** that
puts a dot where you are, read from the game's own minimap on screen.

> Unofficial fan tool, for personal use. Not affiliated with HoYoverse or with the map website.
> It reads only screen pixels and key state; it never reads or changes the game's memory.

## Features

| | |
|---|---|
| **Full map mode** | The website as in a browser (marker selection, search, routes…) with its side link, farming and ad boxes removed, plus an **App settings** panel. |
| **Minimap mode** | Map only: no border, always on top, adjustable opacity, resizable from any edge, moved by its `⠿ GIMapSync` handle. |
| **Center / Drag** | Keep the map centred on you, or drag it freely to look at markers. |
| **Pass-through Clicks** | Minimap only: clicks go through to the game until you turn it off. |
| **Position tracker** | Works on all 7 maps plus Teyvat's underground and indoor areas; the map switches to the one you are in. Can be turned off to save CPU. |
| **Hotkeys** | Work while the game is focused; changeable in the settings panel. |
| **Settings file** | Everything is saved to `config.json` and loaded on launch. |
| **Logs** | One log per run in `logs/`, with crash reports. |
| **One instance** | Starting it again brings the open window to the front. |

## How it works (short)

1. **Map window**: a Qt WebEngine browser (PySide6) loads the map website, hides the page
   parts that aren't the map, blocks its ad and tracking services, and injects a small script
   that draws your position dot and keeps the map centred on it.
2. **Finding the game's minimap**: the top-left quarter of the game window is scanned for the
   cyan player arrow and the round minimap edge around it.
3. **Matching**: about 5×/s the minimap is matched (OpenCV SIFT + RANSAC) against the tracker's
   own copy of the website's maps, which is downloaded and prepared once with **Build map data**.
   This gives your exact position and which map you are on.
4. **Between matches**: the arrow's direction (10×/s), your movement keys and raw mouse turns
   (30×/s) feed a **Kalman filter** that moves the dot. Walk/run/sprint speeds are learned
   automatically from good matches.

## Requirements

- Windows 10 or 11.
- **Python 3.12, 3.13 or 3.14** (64-bit).
- Packages from `requirements.txt`: PySide6, opencv-python, numpy, mss (~800 MB installed).
- Internet connection (the map is the live website; the tracker's map data is downloaded).
- About 3 GB free disk space (packages, ~300 MB map data, website cache up to 2 GB).
- Genshin Impact in **Windowed** or **Borderless** display mode, with the minimap visible.

## Quick start

```bash
git clone https://github.com/constelgaming/GIMapSync.git
cd GIMapSync
python -m pip install -r requirements.txt
```

Then:

1. Double-click **`GIMapSync.bat`** and allow the admin prompt (the game runs as admin; without
   admin, hotkeys and key reading don't work while the game is focused).
2. In the **App settings** panel (right side), click **Build map data**. This is the extra
   download: ~6,500 map tiles (~300 MB), about 5 minutes, once.
3. Start the game. The tracker finds the minimap by itself and the dot appears.
4. Press `Ctrl+Alt+M` (or click **Minimap**) for the small overlay, and place it anywhere
   except over the game's own minimap.

Without admin: `pythonw gimapsync.py`. Full install guide and troubleshooting:
[SETUP.md](SETUP.md).

## Using it

### Windows and modes

- **Minimap** button (top-right) or `Ctrl+Alt+M`: switch between full map and minimap.
  Each mode remembers its own window size and position.
- Minimap header, row 1: `⠿ GIMapSync` (drag to move), opacity slider, **Track On / Off**,
  **Center / Drag**, **Full map**, **✕**. Row 2: **● REC** while recording, coordinates or
  tracker state, map name outside Teyvat, `pass-through`.

### Hotkeys

| Action | Default |
|---|---|
| Switch Map Mode (full map / minimap) | `Ctrl+Alt+M` |
| Pass-through Clicks on/off (minimap) | `Ctrl+Alt+T` |
| Center / Drag | `Ctrl+Alt+F` |
| Tracking on/off | `Ctrl+Alt+K` |

To change one: full map mode → App settings → **Shortcuts** → click the box → press the new
combination (`Ctrl`/`Alt`/`Shift`/`Win` + `A`–`Z`, `0`–`9` or `F1`–`F24`). `×` turns it off.
A red message means the key isn't allowed or another program already uses it.

### App settings panel (full map mode)

1. **Record for Debugging**: Start / Stop (see *Recordings* below).
2. **Minimap opacity** (20–100 %).
3. **Minimap selection**: **Auto** (search again) or **Manual** (switch to the game within
   5 s, then drag a square around the minimap; Esc cancels).
4. **Tracker**: turn on/off, and its status.
5. **Map mode**: Center / Drag.
6. **Game keys**: your in-game movement keys. If you rebound them in the game, set them here
   (click a box, press the key or mouse button). Defaults: W/S/A/D, sprint LShift + right
   mouse, walk/run LCtrl.
7. **Shortcuts**: the four hotkeys.
8. **Build map data** and its status. After a game update the panel lists the maps that
   changed; click it again.
9. **Save config**: not normally needed, every change is saved at once.

### The dot

| Look | Meaning |
|---|---|
| Blue | matched on the minimap just now |
| Light blue | estimated from your inputs (up to 5 s since the last match) |
| Grey | lost; stays at the last known spot |
| Dashed ring | how unsure the estimate is |

Known limits: the estimate is wrong while climbing, gliding, swimming or in menus (the next
match fixes it); no match in open sea and other plain areas, loading screens, cutscenes, fog,
and indoor places the website has no map for.

### Recordings (for tuning the tracker)

**Record for Debugging** saves, only while the game is in front, your movement keys, mouse
turns, the arrow direction, the tracker's answers and ~5×/s a picture of **the minimap square
only** to `recordings/<date>_<time>.gimrec` (~4 MB per minute). Nothing is uploaded.
Replay one and get statistics:

```bash
python -m tracker replay
```

(newest recording, or give a path to a `.gimrec` file).

### Terminal tools

Run in the project folder:

| Command | Does |
|---|---|
| `python -m tracker check` | list maps that need building |
| `python -m tracker build [maps…]` | build map data (all, or e.g. `build enkanomiya chasm`) |
| `python -m tracker find` | print where the minimap is on screen |
| `python -m tracker run` | match the minimap with a debug window (Esc quits) |
| `python -m tracker replay [file]` | rerun the tracker on a recording |

### `config.json`

Created on first run. Edit only while the app is closed; missing entries use the defaults.

| Key | Meaning |
|---|---|
| `opacity` | minimap opacity, 20–100 |
| `hotkey_mode`, `hotkey_clickthrough`, `hotkey_follow`, `hotkey_tracking` | hotkeys, e.g. `"Ctrl+Alt+M"`; `""` = off |
| `tracking` | position tracker on/off |
| `follow` | keep the map centred on you |
| `mini` | open in minimap mode |
| `geometry_full`, `geometry_mini` | window `[x, y, width, height]` per mode; `null` = default |
| `track_region` | where the game's minimap is on screen (found automatically) |
| `track_game_rect` | game window when the minimap was found; a change triggers a new search |
| `game_keys` | in-game movement keys |
| `game_processes` | game executables whose key presses count |

Key names: letters, digits, `LShift`, `RShift`, `LCtrl`, `RCtrl`, `LAlt`, `RAlt`, `Space`,
`Tab`, `CapsLock`, `Enter`, `Up`/`Down`/`Left`/`Right`, `F1`–`F24`, `Num0`–`Num9`,
punctuation keys, and mouse buttons `LButton`, `RButton`, `MButton`, `XButton1`, `XButton2`.
Any entry can be a list.

## Troubleshooting

- **Something broke or crashed**: open the newest file in `logs/`.
- **Map flickers black while dragging** (laptops with two graphics chips): the app draws the
  map on the built-in chip; to force another, set `QT_D3D_ADAPTER_INDEX` (0, 1, …).
- **Minimap ignores clicks**: Pass-through Clicks is on; press `Ctrl+Alt+T`.
- **Hotkeys don't work in game**: start with `GIMapSync.bat` (admin).
- **"minimap not found"**: make the game's minimap visible and uncovered, then
  **Minimap selection → Auto** or **Manual**.
- **"no map data"**: click **Build map data**.
- **Movement estimate feels off** (e.g. after changing mouse sensitivity): delete
  `data/track/motion.json` so it relearns.
- **Old map tiles after a game update**: **Build map data**; for the website, close the app
  and delete `data/cache/`.

More: [SETUP.md](SETUP.md#troubleshooting-setup).

## Files

| Path | What it is |
|---|---|
| `gimapsync.py` | starts the app |
| `GIMapSync.bat` | starts the app as admin, without a console window |
| `requirements.txt` | Python packages |
| `SETUP.md` | install guide, moving to another PC, setup troubleshooting |
| `app/main.py` | startup: logging, single instance, hotkeys, window |
| `app/window.py` | the map window (both modes) and what its buttons do |
| `app/settings_panel.py` | builds the settings panel beside the full map |
| `app/webmap.py` | browser profile, ad blocking, script injected into the map page |
| `app/tracking.py` | tracker loop, map update check, map data builds (background threads) |
| `app/keycapture.py` | click-and-press box for game keys |
| `app/picker.py` | "Manual" minimap selection screen |
| `app/gpu.py` | picks the graphics chip the map is drawn with |
| `app/hotkeys.py`, `config.py`, `logs.py`, `single_instance.py`, `paths.py` | hotkeys, settings, logs, one instance, file locations |
| `tracker/layers.py` | the website's 7 maps and their versions |
| `tracker/build.py` | download tiles, stitch maps, compute features |
| `tracker/matcher.py` | match the minimap against all maps |
| `tracker/arrow.py` | read the player arrow's direction |
| `tracker/autofind.py` | find the minimap on screen |
| `tracker/inputs.py` | game keys, raw mouse, game window |
| `tracker/motion.py` | Kalman filter, learned speeds |
| `tracker/recording.py` | recording file format and replay analysis |
| `tracker/__main__.py` | terminal tools |
| `assets/arrow_template.png` | picture of the player arrow the tracker compares against |

## Not in the repository (git-ignored)

These are created on your PC when the app runs and are never committed (see `.gitignore`):

| Path | What it is |
|---|---|
| `config.json` | your settings |
| `data/profile/` | website state: marker selections, login cookies |
| `data/cache/` | website cache (up to 2 GB) |
| `data/track/` | tracker map data (~300 MB, from **Build map data**) and learned speeds |
| `logs/` | one log per run (newest 20 kept, plus crash logs) |
| `recordings/` | your session recordings |
| `__pycache__/`, virtual environments | Python build files |

All of them are safe to delete; the app recreates them (deleting `data/profile/` loses your
marker selections, deleting `data/track/` needs **Build map data** again).

# GIMapSync setup guide

How to install GIMapSync, run it the first time, and move it to another PC.
For what the app does and how to use it, see [README.md](README.md).

## Requirements

- Windows 10 or 11.
- **Python 3.12, 3.13 or 3.14** (64-bit). Older versions don't work (numpy 2.5 needs 3.12+);
  3.15 isn't supported yet by PySide6 6.11.
- Internet connection (the map is the live website; map data for the tracker is downloaded).
- About 3 GB free disk space: ~800 MB for the Python packages, ~300 MB tracker map data,
  and the website cache, which can grow to 2 GB over time.

## 1. Install Python

1. Download Python 3.12–3.14 from [python.org](https://www.python.org/downloads/windows/).
2. In the installer, tick **"Add python.exe to PATH"**, then click **Install Now**.
3. Check it in a terminal (should print 3.12.x, 3.13.x or 3.14.x):

   ```bash
   python --version
   ```

## 2. Install GIMapSync's packages

Open a terminal **in the `GIMapSync` folder** (File Explorer → address bar → type `cmd` →
Enter) and run:

```bash
python -m pip install -r requirements.txt
```

This installs PySide6 (window + embedded website), OpenCV and NumPy (tracker) and mss
(screen capture). About 800 MB once installed.

## 3. Set up the game

In Genshin Impact → Settings → Graphics → **Display Mode**: choose **Windowed** or
**Borderless**. Nothing can stay on top of exclusive fullscreen.

Keep the in-game minimap visible (top-left, the game's default).

## 4. First start

1. Double-click **`GIMapSync.bat`**. Windows asks for admin permission (UAC) → **Yes**.
   Admin is needed because Genshin runs as admin: without it, hotkeys and the tracker's
   key reading don't work while the game is focused.
2. GIMapSync opens in full map mode. In the **App settings** panel on the right, near
   the bottom, it says **Map data to build: ...** the first time.
3. Click **Build map data**. It downloads the tracker's copy of all 7 maps (about 6,500 map
   tiles, ~300 MB) and prepares them: about 5 minutes, once. The status line shows progress; the
   tracker starts by itself when done.
4. Start the game (or switch to it). The tracker finds the minimap by itself; the panel
   then shows `Tracker: minimap found`, then your position. If it says
   `minimap not found`, make sure the minimap is visible and not covered by the GIMapSync
   window, then click **Minimap selection → Auto** (or **Manual**).
5. Click **Minimap** (top-right) or press `Ctrl+Alt+M` for the small overlay, and place it
   anywhere except over the game's own minimap.

Without admin (hotkeys may not work while the game is focused):

```bash
pythonw gimapsync.py
```

To learn walk/run/sprint speeds for the movement estimate: once matching works (blue dot),
run, sprint and walk in straight lines outdoors for a few seconds each. This is saved and
only needed once.

## Updating map data

GIMapSync checks the website's map versions on every launch. After a game update the panel shows
**Map data to build: Teyvat (updated ...)**; click **Build map data**. Or from a terminal in
the `GIMapSync` folder:

```bash
python -m tracker check
```

```bash
python -m tracker build
```

## Moving to another PC

1. On the old PC, close GIMapSync.
2. Copy the `GIMapSync` folder (USB drive, cloud, …). You need:

   | Copy | Why |
   |---|---|
   | `gimapsync.py`, `GIMapSync.bat`, `requirements.txt`, `README.md`, `SETUP.md` | the app |
   | `app/`, `tracker/`, `assets/` | the app's code and the arrow picture |
   | `config.json` (optional) | your opacity, hotkeys, keys, window positions |
   | `data/profile/` (optional) | your marker selections on the website |
   | `data/track/motion.json` (optional) | learned movement speeds and mouse sensitivity |
   | `recordings/` (optional) | session recordings, if you want to keep them |

   Skip `data/cache/`, the rest of `data/track/` (large; rebuilt with **Build map data**),
   and `logs/`.
3. On the new PC, do steps 1–4 above (Python, packages, game display mode, first start with
   **Build map data**).

After a move, check:

- **Window opens off-screen** (different monitors): close GIMapSync, open `config.json`, set
  `geometry_full` and `geometry_mini` to `null`, start again.
- **Minimap area is wrong** (different resolution): it's found again automatically when the
  game window size differs; otherwise click **Minimap selection → Auto**.
- **Site login is gone**: Windows encrypts website logins per user and PC; log in again.
  Marker selections still carry over.
- **Hotkey shows a red "already used" message**: another program on that PC uses it; pick a
  different combination in the App settings panel (**Shortcuts**).
- **Movement estimate feels off** (different mouse/sensitivity): delete
  `data/track/motion.json` so it relearns.

## Troubleshooting setup

- **`GIMapSync.bat` does nothing**: `pythonw` isn't found. In a terminal, `pythonw --version`
  must work; if not, reinstall Python with "Add python.exe to PATH" ticked.
- **`pip install` fails for numpy or PySide6**: your Python is too old or too new; use
  3.12–3.14 (64-bit).
- **Panel says "Tracker unavailable: No module named ..."**: the packages aren't installed for
  the Python that `GIMapSync.bat` uses; run step 2 again.
- **"GIMapSync is already running."**: GIMapSync is open somewhere (maybe minimized or as admin);
  starting it again brings that window to the front.
- **Anything else**: open the newest file in `logs/`; errors and crash reports are there.

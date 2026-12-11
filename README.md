# AfetRota 4

Connects selected points over real roads (OpenStreetMap) as a hierarchical shortest-route
network. The interface is Turkish; code and documentation are English.

## 1. Run it (Windows, Python 3.11 or newer)

In this folder:

    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .venv\Scripts\python.exe run.py

Upgrading from version 2: your projects, saved routes and downloaded map parts are in
`%LOCALAPPDATA%\AfetRota` and open as they are. Use a new folder for this version.

If the window cannot be opened, install the *Microsoft Edge WebView2 Runtime* (already
present on Windows 11 and most Windows 10 computers). `run.py --browser` shows the same
interface in your web browser.

## 2. Make the EXE

Double-click `build_exe.bat` (internet needed). Result: `dist\AfetRota\`. Zip and share
that **whole folder**; users start `AfetRota.exe` and need no Python.

To give users a city without any download, press *Paylaş* and send them the `.rota`
file. They press *Paket aç*.

## 3. Closed-source distribution

| Part | Licence |
|---|---|
| pywebview, bottle | BSD / MIT |
| pythonnet, clr_loader | MIT |
| Python | PSF licence |
| PyInstaller bootloader | GPL with an exception that allows closed-source programs |
| Microsoft Edge WebView2 files | Microsoft's redistribution terms |
| Map data | ODbL: credit "© OpenStreetMap contributors" |

* The build copies licence texts to `dist\AfetRota\licenses`. Keep that folder, and read
  the script's message about any text to add by hand.
* PyQt5 is no longer used. The build uses a clean environment and excludes Qt.
* An EXE does not hide your code well: Python files can be recovered from it. If that
  matters, look at compiling with Nuitka.
* `.rota` files contain OpenStreetMap data, so ODbL conditions apply when you share them.
* This table is a summary, not legal advice.

## 4. How it is organised

| Concern | File |
|---|---|
| Which area gets downloaded | `rota/coverage.py` |
| Download, grouping, retries, servers, resume | `rota/download.py` |
| Road graph, saving, loading, nearest road | `rota/network.py` |
| Old GraphML import | `rota/graphml_import.py` |
| Route choice, banned zones, statistics, report | `rota/routing.py` |
| Projects, saved routes, `.rota` packages | `rota/storage.py` |
| Order of build steps, damaged-file repair | `rota/pipeline.py` |
| What the interface can ask for | `rota/app/service.py` |
| Local connection between interface and Python | `rota/app/server.py` |
| Window and file dialogs | `rota/app/desktop.py` |
| Map pictures (online tiles), road layer | `rota/app/tiles.py`, `rota/app/roads.py` |
| Screens | `rota/web/js/analysis.js`, `creator.js`, `main.js` |
| Map and charts | `rota/web/js/map.js`, `charts.js` |
| Look | `rota/web/styles.css` |
| Numbers you may want to tune | `rota/config.py` |

Command line, one step at a time:

    python -m rota plan points.csv
    python -m rota build points.csv --name Ankara
    python -m rota import old.graphml points.csv --name Ankara
    python -m rota route ankara "Kızılay1" "Emek2"
    python -m rota projects

Log file: `%LOCALAPPDATA%\AfetRota\afetrota.log`. Tests (no internet needed):

    pip install -r requirements-dev.txt
    python -m pytest

## 4b. New in version 4

* **Engeller:** any number of road-block disks (adjustable radius, drag to move) and
  "yoğunluk" disks (travel time x factor, for field traffic reports). Routes go around blocks.
* **En kısa / en hızlı yol** with estimated travel times. Times come from road class and
  mapped speed limits plus a traffic assumption you choose. There is NO live traffic.
* **Alternatif** tab: up to three different routes between two points.
* **Risk data** (Koşullar tab, optional download): forests (fire), waterways + low ground
  (flood screening), old/tall mapped buildings, bridges and tunnels (earthquake). Official
  GeoJSON can be added. Building age exists only where volunteers entered it: check the counts
  shown. It is a screening aid, not an official hazard map.
* Map checkboxes choose which routes and risk layers are visible.
* Old projects open as before; downloaded ones are upgraded offline.

## 5. Method

* A minimum spanning tree over the shortest road distances between the selected points,
  with the priority rules for primary / secondary / tertiary points.
* One search starting from all points at once (Mehlhorn, 1988) replaces one search per
  point. The spanning tree has the same total cost.
* Banned points block every road within 200 m.
* The result approximates the smallest network joining the points; it is not guaranteed
  to be the absolute minimum. "Used road length" counts shared road once.
* One-way rules are ignored (unchanged from the first version).
* *Koridor* coverage can miss a detour that leaves the corridors; *Tüm alan* is safer.

## 6. Download notes

* Up to four neighbouring parts are requested together, then stored separately.
* `HTTP 502 / 504 / 429` in the log means a free server is busy. It is retried.
* `SSL: WRONG_VERSION_NUMBER` means that server did not answer with a proper secure
  connection (a network filter, antivirus, proxy or the server itself). It is then left
  alone for 10 minutes. If it always happens, remove it from `overpass_endpoints` in
  `%LOCALAPPDATA%\AfetRota\settings.json`.
* Public servers and the online map have usage limits. Put a contact address in
  `settings.json` (`contact`); for many users, ship `.rota` files or use your own server.

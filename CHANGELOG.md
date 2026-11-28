# Changelog

## 0.8.1 – 2026-11-28

OBDruid for macOS.

### Added
- **macOS app** (`OBDruid-<version>-macos-arm64.dmg` for Apple Silicon, `-x86_64.dmg` for Intel Macs): opens in its
  own window; data in `~/Library/Application Support/OBDruid`. Not signed by Apple – the first start needs
  *Open Anyway* in *Privacy & Security*.

## 0.8.0 – 2026-11-28

Recording a car, model recognition, longer charts, Linux packages.

### Added
- **Recording a car and playing it back:** `--record` (or *Record the communication* in the web UI) saves
  everything the car answers; `--replay FILE` (or *Play back* in the *Recordings* card) shows the same data later
  without the car. `obdruid recordings` lists them; the web UI also downloads and deletes them.
  Works with every adapter type (USB, Bluetooth, Wi-Fi) and with 29 bit CAN cars.
- **PID set for GM** (Chevrolet, GMC, Buick, Cadillac): oil pressure and life, knock retard, misfires per
  cylinder, injection, boost, gearbox – 80 unverified parameters from 56 OBDb models, with Polish labels.
- **Tile charts over a chosen time span:** 1, 2, 5, 10, 15 or 30 minutes (*Chart* next to *Interval*); the
  dashboard keeps the last 30 minutes, newest reading at the right edge, pauses in the data break the line.
- **Save and load chart data:** *Save* on the dashboard writes the last 30 minutes of the tile charts to a
  file, *Load* shows it again (the live tiles keep running underneath).
- **Linux packages `.deb` and `.rpm`** (x86_64 and ARM 64-bit) next to the AppImages: install with
  `sudo apt install ./obdruid_*.deb` or `sudo dnf install ./obdruid-*.rpm`; `obdruid` command and a menu entry.
- **Recognise the car model** (*Vehicle info → Car model*, `obdruid identify`): calibration IDs, ECU name,
  protocol and engine address point to the make, with the reasons; make, model and year are saved in the
  vehicle profile and suggest PID sets for cars without a VIN.
- A request to test the manufacturer parameters, with a link for reporting results.
- The simulator accepts 29 bit request addresses (`AT SH` with 6 or 8 digits).

### Fixed
- A profile made before fingerprints (0.7.1) no longer takes over a car without a VIN that talks another
  protocol: the protocol of its last connection and of its health reports now counts. Two cars without a VIN
  merged into one profile this way.
- The car switcher shows how a car without a VIN is told apart (protocol, answering module).

### Changed
- CI: artifact actions moved to the Node.js 24 versions (no more deprecation warnings).

### Tests
- A recording of a real car on 29 bit CAN (Fiat Grande Punto, petrol) is played back in the test suite.

## 0.7.1 – 2026-11-17

Cars without a VIN, particulate filter in the health check.

### Added
- **Cars without a VIN are recognised by their fingerprint** (protocol, answering modules, supported PIDs), not
  only by the adapter: two such cars on one adapter keep their own profiles, history and PID sets.
- **Particulate filter in the health check:** soot load, distance since the last regeneration and a running
  regeneration, from manufacturer parameters marked with a `role` in their PID set (the Ford set and the
  simulator's demo set have them). Try it: `obdruid --sim --sim-fault dpf_full health`.

### Fixed
- The command line ends quietly when the reader of its output goes away (`| more`, `| head`); on Windows it
  crashed with `OSError: [Errno 22]`.
- `obdruid health` uses the car's manufacturer parameters: the PID sets were switched on only after the check.

## 0.7.0 – 2026-11-16

Manufacturer parameters for more makes.

### Added
- **PID sets for more makes:** VW group (VW, Audi, Seat, Škoda, Cupra), Toyota, Hyundai / Kia and Renault / Dacia –
  engine and gearbox parameters (80 per set) merged from the community database OBDb, with Polish labels.
  Unverified: switch a set on and probing keeps what your car answers.
- **`tools/obdb_convert.py`:** converts OBDb signal sets of any make into an OBDruid PID set (bit positions to
  formulas, imperial to metric units, the most common parameters first); `--fetch Mazda` downloads the data.

## 0.6.1 – 2026-11-16

### Added
- **A window for the Linux AppImage without making it bigger:** it uses what the system has – GTK with WebKit
  of the system Python, or Chrome / Chromium / Edge / Brave / Vivaldi as an app window (no tabs, no address bar),
  and only then a browser tab. The program quits when the window is closed. `OBDRUID_WINDOW=gtk|chromium|browser`
  chooses one. Also used by `obdruid gui` when pywebview is not installed.

### Fixed
- The AppImage starts the system browser with a clean environment (the libraries of the build are not passed on).

## 0.6.0 – 2026-11-16

Manufacturer parameters and ready-to-run builds for Windows and Linux.

### Added
- **Manufacturer parameters (PID sets):** values read with the car maker's own identifiers (UDS service 22),
  described in TOML files – formula, unit, module address, gauge limits. Sets are switched on per car, probed
  once and then shown like any other parameter (dashboard, CSV, `obdruid live`). Read only by design.
  New card in *Vehicle info*, `obdruid did` for a single raw read, a demo set in the simulator
  (`--sim-fault dpf_regen`, `dpf_full`).
- First sets for real cars: **Ford diesel – particulate filter** and **Hyundai i30 (2007–2012) petrol – engine**, candidates converted from OBDb (CC BY-SA 4.0),
  marked unverified until confirmed on a car. Service 21 data blocks (Hyundai/Kia, Toyota) can be read too.
- **Ready-to-run builds without Python:** a Windows zip (`OBDruid.exe` + `obdruid-cli.exe`) and Linux AppImages
  for x86_64 and aarch64, built and smoke-tested by CI and attached to every release.
- Windows support in the core: the simulator works without a pseudo terminal, data lives in `%APPDATA%\OBDruid`,
  the test suite also runs on Windows.
- The desktop app quits by itself when it runs in the browser and its tab is closed.

### Changed
- Python 3.11 or newer is required (3.10 reached its end of life); CI runs on 3.11–3.14 and on Windows.

### Fixed
- Windows: the command line no longer crashes when its output is redirected (legacy code page); the trip
  computer counts time between quick reads (coarse system clock).

### Known limitations
- Manufacturer parameter sets for real cars are unverified candidates – confirm the values before relying on them.
- The Windows build was tested by CI against the simulator only; a real adapter on a COM port and the window
  (WebView2) still need a test on a real PC. The builds are not code-signed (SmartScreen warning).

## 0.5.0 – 2026-11-15

First public release under the name **OBDruid** (formerly OBD Tool).

### Added
- **Bluetooth and Wi-Fi adapters:** `rfcomm://MAC` (classic, no pairing or `rfcomm bind`), `ble://MAC`
  (Bluetooth LE on Linux, also dual-mode adapters) and `socket://IP:PORT`; adapter search in the web UI and
  `obdruid ports --scan`.
- **Battery and alternator test:** battery at rest, voltage dip while starting, charging at idle and under
  load, with plain-language findings (`obdruid battery` and the Health check tab).
- **Car switcher** in the top bar: each vehicle profile remembers its adapter; cars that report no VIN are
  recognised by the adapter they use.
- **Automatic reconnect** with back-off after a lost link; lost "supported PIDs" answers are asked again.
- **Polish trouble code descriptions** for all ~1800 generic codes.
- **VIN decoding** (manufacturer, country, model year) and profiles named from the VIN.
- **Installable web app (PWA)** and optional HTTPS (`obdruid web --ssl-cert/--ssl-key`).
- Health report as PDF (print dialog), `obdruid gui --remote HOST` to show another machine's UI.
- Support window with supporter keys ("Licensed to"), logo, community files, CI on Python 3.10–3.13.

### Changed
- Package and command renamed to `obdruid` (`obd-tool` still works); data folder moved to
  `~/.local/share/obdruid` automatically. License: GPL-2.0-or-later.

### Fixed
- A used vehicle profile no longer adopts another car's VIN.
- Dashboard: charts and min/max are reset when the car changes; a missed reading keeps the last value.
- Mode 06: a value equal to its limit is a pass (no false "close to the limit" warning).

## 0.3.0 and earlier

Development versions: core, simulator, CLI, web UI, desktop GUI, health check, freeze frame, mode 06,
gauges and alarms, trip computer, vehicle history, Polish UI.

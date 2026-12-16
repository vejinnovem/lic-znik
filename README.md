# lic-znik v0.14.0

Use physical automotive instrument clusters with driving simulators. First supported profile: BMW E90 diesel UK (mph), Arduino Leonardo + Seeed CAN-BUS Shield V2 (MCP2515, 16 MHz, CS D9, 100 kb/s). First game integration: BeamNG.drive (OutGauge + optional Lua extension). For simulator setups only; do not connect this project to an operational vehicle.

## Getting started (Windows)

1. Download this repository as a ZIP and extract it to a directory of your choice, or use `git clone`. Python 3.10+ must be installed.
2. Run `START.bat`. It installs pyserial if needed, attempts to install or update the BeamNG module in the active User Folder, starts the server under a supervisor and opens the browser.
3. Select the COM port and connect on the first launch. Subsequent launches remember the COM port, UDP port, RPM limit and scaling mode in `%LOCALAPPDATA%\E90Control\settings.json` (compatible with v0.12).
4. In BeamNG, enable OutGauge UDP at 127.0.0.1:4444, 30 Hz (Options → Other → Protocols). Reload the vehicle or restart the game after installing the module. If a custom User Folder is not detected, enter the path from Launcher → Manage User Folder → Open in Explorer in Integrations → Game integration setup and click Install / update integration. `INSTALL.bat` remains a fallback. The E909 module uses fixed port 4444; set OutGauge to the same port for full telemetry. The installer does not install other mods or overwrite game settings.

## RPM scaling

On the Integrations tab, one button switches between Diesel / 1:1 (actual RPM limited to the cluster range) and Petrol / scaled (by default, 8000 engine RPM maps proportionally to 6000 cluster RPM). The maximum engine RPM can be set manually. The mode is saved and can be changed while driving, without restarting. Automatic redline detection and more profiles are planned. Diagnostics continue to show unscaled engine RPM.

## Flashing Arduino without the IDE

Current firmware v0.4.1: `firmware/e90/e90.ino`, with a complete text copy in `E90_Serial_Lab_v041.txt`. If already installed, there is no need to flash again. Close the server and any serial monitor. Run `FLASH.bat`. If Arduino CLI is missing, the script can offer installation via winget (`winget install --id ArduinoSA.CLI --exact`). If PATH is not refreshed after installation, run FLASH.bat again. Select the Arduino Leonardo port and type YES to confirm. The tool installs the AVR core and `mcp_can@1.5.1`, compiles and uploads the sketch. Arduino CLI can automatically handle the Caterina reset and bootloader port. If the COM port changes after flashing, select the new port in the panel. Firmware is never flashed automatically during updates or startup. Testing on a physical board is still required.

## Web installation and maintenance

The Integrations tab includes **Game integration setup** for BeamNG: detect the active User Folder, inspect installation status, or install/update the Lua module with one click. If the automatic path is incorrect, enter the actual User Folder. Reload the vehicle or restart the game after replacing Lua; OutGauge configuration remains manual. Additional games are not yet supported.

**Application maintenance** offers Check for updates, Update & restart, and Restart server. Start with `START.bat` (which runs `launcher.py`) to enable restart/update. After confirmation, the server resets the cluster outputs on a best-effort basis, releases COM/UDP and exits. The supervisor updates the files, attempts to refresh the BeamNG module, and starts the server with `--no-browser`. The existing browser tab polls for a new server instance and reloads automatically. The saved COM port and integration are restored by the usual startup logic. If the updater fails, the supervisor attempts to restart the installed server and reports the error in the panel. If the new server cannot start, use the console and backups for manual recovery; automatic rollback of a broken new release is not implemented. Maintenance requests are local-only and require the current server token and matching HTTP origin.

## Updates

For the first upgrade from v0.13.x, or as a fallback, close the server and run `UPDATE.bat` (ZIP installation). The updater downloads the current commit on `main`, verifies files against the Git tree, backs up changed files to `%LOCALAPPDATA%\E90Control\updates`, replaces files and preserves local settings. It does not delete untracked or retired files or flash Arduino. For a clean Git clone on main, UPDATE.bat runs `git pull --ff-only origin main`. On the next launch, `START.bat` updates the Lua module if it has changed. Only update from a trusted branch. Do not run old and new versions simultaneously. Releases are not signed; trust relies on HTTPS and the repository.

## Architecture and limitations

`profiles.py` — profile registry and RPM mapping; `beamng.py` — telemetry adapter and current E90 command mapping; `server.py` — HTTP/serial bridge and configuration; `e90control.lua` — E909 extension; `setup_tool.py` and `updater.py` — installation tools; `management.py` — local web maintenance API; `launcher.py` — server supervisor. Additional clusters require their own drivers/firmware and additional games require their own telemetry adapters. They are not yet supported. The intended architecture separates telemetry normalisation from hardware command mapping. ETS2, DiRT 3 and FS22 are planned.

Existing warning support includes CC24 as a substitute yellow brake symbol for ABS intervention, DSC/DTC, temperature, oil and engine faults. The application adds no sounds. CC216, gear shift suggestions and physical verification of all warnings remain open. Fuel consumption is measured from tank loss and distance, up to 30 l/100 km. Speed commands cause normal odometer accumulation on the physical cluster.

## Language

The web interface, diagnostics, installer, updater and public documentation are in English. Existing COM settings and custom presets are preserved. Firmware, CAN commands and telemetry field names remain unchanged.

External documentation: [BeamNG User Folder](https://documentation.beamng.com/support/version/), [Arduino CLI](https://docs.arduino.cc/arduino-cli/), [mcp_can](https://github.com/coryjfowler/MCP_CAN_lib).

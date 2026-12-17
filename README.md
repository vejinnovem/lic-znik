# lic-znik v0.17.4

Use physical automotive instrument clusters with driving simulators. First supported profile: BMW E90 diesel UK (mph), Arduino Leonardo + Seeed CAN-BUS Shield V2 (MCP2515, 16 MHz, CS D9, 100 kb/s). First game integration: BeamNG.drive (OutGauge + optional Lua extension). For simulator setups only; do not connect this project to an operational vehicle.

## Getting started (Windows)

1. Download this repository as a ZIP and extract it to a directory of your choice, or use `git clone`. Python 3.10+ must be installed.
2. Run `START.bat`. It installs pyserial if needed, attempts to install or update the BeamNG module in the active User Folder, starts the server under a supervisor and opens the browser.
3. Select the COM port and connect on the first launch. Subsequent launches remember the COM port, UDP port, RPM limit and scaling mode in `%LOCALAPPDATA%\E90Control\settings.json` (compatible with v0.12).
4. In BeamNG, enable OutGauge UDP at 127.0.0.1:4444, 30 Hz (Options → Other → Protocols). Reload the vehicle or restart the game after installing the module. If a custom User Folder is not detected, enter the path from Launcher → Manage User Folder → Open in Explorer in Integrations → Game integration setup and click Install / update integration. `INSTALL.bat` remains a fallback. The E909 module uses fixed port 4444; set OutGauge to the same port for full telemetry. The installer does not install other mods or overwrite game settings.

## RPM scaling

On the Integrations tab, one button switches between Diesel / 1:1 (actual RPM limited to the cluster range) and Petrol / scaled (by default, 8000 engine RPM maps proportionally to 6000 cluster RPM). The maximum engine RPM can be set manually. The mode is saved and can be changed while driving, without restarting. Automatic redline detection and more profiles are planned. Diagnostics continue to show unscaled engine RPM.

## Flashing Arduino without the IDE

Current firmware v0.4.3: `ino/e90/e90.ino`, with a complete text copy in `docs/firmware/E90_Serial_Lab_v043.txt`. Firmware v0.4.1 remains compatible with simulator controls; flash v0.4.3 for camera synchronisation. Close the server and any serial monitor. Run `FLASH.bat`. If Arduino CLI is missing, the script can offer installation via winget (`winget install --id ArduinoSA.CLI --exact`). If PATH is not refreshed after installation, run FLASH.bat again. Select the Arduino Leonardo port and type y to confirm (case-insensitive). The tool installs the AVR core and `mcp_can@1.5.1`, compiles and uploads the sketch. Arduino CLI can automatically handle the Caterina reset and bootloader port. If the COM port changes after flashing, select the new port in the panel. Firmware is never flashed automatically during updates or startup. Testing on a physical board is still required.

## Camera synchronisation (bench testing)

Connect D6 through a 330 ohm series resistor to the LED anode and the LED cathode to D7 (or GND). D7 is held LOW as a dedicated LED return, not a general-purpose ground; D6 is active HIGH. Never short the pins together or use D2/D3: the shield routes its interrupt to D2 by default, optionally D3. Place the LED next to the cluster in the camera field of view, without illuminating the instruments.

Serial commands (115200 baud, newline terminated):

- `CAMLED 1`: switch on indefinitely, cancelling a pending pulse.
- `CAMLED 0`: switch off, cancelling a pending pulse.
- `CAMLED PULSE 2000`: switch on for 2000 ms; range 1–60000 ms. A new pulse restarts the timer.
- `STATUS`: includes `CAMLED=0` or `CAMLED=1`.
- `STOP`: also switches the LED off.

Valid LED commands return OK; invalid ones return ERR. Pulse timing is non-blocking and subject to normal loop scheduling jitter. LED commands work independently of CAN initialisation and send no CAN frames themselves.

For future camera software, continuously decode the camera stream, run the intended isolated-cluster test, wait for the intended settling interval, then send CAMLED 1. Detect the actual rising edge in the image and save that frame or subsequent frames. Keep the test state stable until capture is confirmed, send CAMLED 0, and wait for the observed falling edge before starting another test. Mask the LED region from cluster difference detection. Use CAMLED PULSE 2000 for calibration; time out if the stream stalls. Discovery Lab now provides the controlled camera capture described below. An automatic range sweep is available in Discovery Lab.

Use the existing manual serial command interface or POST /api/commands with JSON {"commands":["CAMLED PULSE 2000"]}. Queue acceptance is not a firmware acknowledgement; manual commands may stop active telemetry. Close the server before accessing COM directly.

Smoke test after flashing: check LED off at startup, CAMLED 1/0, STATUS, CAMLED PULSE 2000, STOP during a pulse, invalid CAMLED 2 and CAMLED PULSE 0, and normal CAN operation. Hardware testing is still required.

## Discovery Lab (RTSP)

Manual LED buttons use a dedicated local endpoint without stopping game telemetry or requiring the bench confirmation checkbox. The confirmation checkbox has been removed. All experimental CAN tests are for isolated bench clusters only. The LED status text reports queue acceptance; check the serial monitor for firmware acknowledgement.

1. Update to v0.17.3 or later; flash firmware v0.4.3 via FLASH.bat. Connect the LED as documented above.
2. Run CAMERA.bat once to install optional OpenCV (headless, FFmpeg backend), then restart lic-znik via START.bat. Existing simulator usage does not require OpenCV.
3. Connect the real COM port, stop BeamNG telemetry and any demo, and wait for the serial queue to drain. Open the Discovery Lab tab.
4. Enter the camera's RTSP URL (including credentials if needed), connect and wait for Live. With Remember RTSP locally enabled (default), the full camera address, including credentials, is stored in this browser's local storage on the local application origin. It is not uploaded to GitHub. Disable the checkbox or use Forget address to remove the stored URL. Keep the camera and lighting fixed. Prefer a low-latency substream and disable automatic exposure if possible.
5. Turn the LED on manually, choose Sync LED, and drag a tight rectangle around it. Turn the LED off and wait for it to be visibly off. Mark RPM, speed, fuel, LCD, lights and any other regions. Regions are stored as normalised rectangles in this browser; re-mark them when changing camera placement.
6. Run Calibrate. The test records an LED-off baseline, sends a bounded pulse, observes the rising and falling edge, then shows latency, before/after/difference images and ROI change scores. Repeat calibration to check jitter. Latency includes serial command handling and video pipeline, not just network latency.
7. For the first E90 test, use RPM 2000, with a settling interval of 1000 ms, after confirming ignition is on and the cluster is in NORMAL. The lab records baseline, sends the command, waits, then illuminates the marker and saves the observed frame. RPM is restored afterwards. Try HIGHBEAM 1 for a warning lamp test. A single raw TX frame can also be tested; firmware-reserved and diagnostic-range identifiers are rejected. The result is a visual comparison, not definitive proof of a signal mapping.
8. Cancel a test if necessary. The LED pulse is firmware-bounded and the lab attempts to switch off the LED and restore supported controls. A cleanup warning means manual verification is required. Other serial controls and server restart are blocked during a test.

Results are stored in the configured Discovery directory (default %LOCALAPPDATA%/E90Control/discovery), in a per-session journal and uniquely named PNG files. The Results & history section loads up to the latest 200 successful saved tests, including earlier versions' results, and shows the command, marker latency, ROI change table and associated images. Raw JSON is available under an expandable section. All saved files remain on disk after restart. Failed tests are recorded in the session journal but not included in saved successful image history. Camera latency is limited by the ten-second edge timeouts; streams that stall or exceed that delay fail rather than associate the wrong frame. A manual raw TX command is single-shot; automatic sweep optionally repeats a test frame at a host-scheduled interval for the configured settling duration. Normal simulator functionality and existing CAN Lab remain available outside active Discovery tests. Run `cd python` then `py -3 -m unittest test_licznik test_camera_lab` for local tests. Camera and hardware smoke tests are still required.

## Automatic CAN sweep

Opening Discovery Lab no longer changes CAN. Explicit STOP and NORMAL selections are persisted, with manual mode restored on reconnect instead of auto-starting BeamNG. Firmware v0.4.3 boots quiet until the server selects a mode. STOP clears cyclic frames and correctly releases MCP2515 ABAT after pending TX requests clear. CANRESET reinitializes MCP2515 and leaves CAN output stopped; it does not power-cycle the cluster. Click NORMAL separately after READY=1. Use E90 reference (NORMAL) to enable the known profile.

After checking a known E90 command and camera calibration, open Automatic CAN sweep. Select a hexadecimal ID range within 000–6FF, payload patterns (1–8 bytes per line), a maximum duration up to 24 hours, and a per-region changed-pixel threshold. Firmware-reserved IDs and diagnostic-range 700–7FF are excluded. The default four 8-byte patterns are a coarse search, not an exhaustive payload search. Use isolated bench clusters only: unknown frames may cause persistent state changes, including changes to stored cluster data.

Before scanning, choose profile (default), cold, control-profile or control-cold. Profile starts NORMAL and disables clock transmission, protects cyclic IDs, and verifies TX progress. Cold sends STOP and verifies BASE_TX=0 and stable TX counters. Raw sweeps first run configurable control trials without experimental frames, and warn if a control exceeds the image threshold (stop only when strict controls is selected), and stop if CAN health checks fail. Control-only sweeps log the same observations without sending experimental frames. The stabilisation interval defaults to five seconds. This only verifies this Arduino's transmissions, not the cluster's power state or other transmitters. Each trial uses the existing optical marker, a fresh baseline (default 500 ms after the preceding falling edge, at least 2000 ms on the first trial), optional host-scheduled repeat transmissions (~100–1000 ms, not hard real-time) for the configured settling duration, and the same ROI comparison. No permanent ADD slots are created. A new baseline is taken before each trial, but unknown persistent effects cannot be automatically undone. Change scores are candidates, not verified CAN mappings. A frame that does not cause a visible change may still be accepted or require other signals.

Progress shows seconds per test, latest marker latency and visual candidate rate. After at least 100 completed tests with at most 1% candidates, a warning suggests possible missing wake/keepalive frames, unsuitable payload/DLC or detection threshold; it is not proof of sleep. Clock/LCD changes are not filtered. The full-width Discovery layout places the camera on the left and serial log plus automatic sweep controls on the right, with calibration and manual test controls below.

The scan runs in the local server and is not dependent on the browser tab remaining open. Keep the computer, camera, Arduino and server running. Stop sweep cancels the current test; a lost camera/serial reply, failed cleanup or low disk space stops the session. Duration is checked between trials. All attempted trials are recorded in results.jsonl; four PNGs are stored only when at least one instrument region meets the selected threshold. Manual tests still save all images. The live gallery appends candidate rows; Load saved image results restores all saved image rows in pages. The standard history selector remains limited to the latest 200 image-bearing results. The sweep itself does not resume automatically after server restart. Flash v0.4.3 for new sweep modes and recovery.

## Optical change exposure (v0.17.3)

The optical marker now turns on before the first CAN command, with a 150 ms physical lead. The camera reader processes each decoded frame from the detected LED rising edge until the detected falling edge. The saved after.png is the frame with the greatest regional change, not the last frame. diff.png remains its ordinary absolute difference from baseline. heat.png is the cumulative change exposure: pixels changed by at least 25 intensity levels relative to baseline in any frame are retained, with a cool-to-warm colour scale based on the fraction of frames changed. Unchanged pixels and the marker are black; only marked instrument regions contribute. This detects brief visible movements even if the needle returns to its initial position, but cannot detect events missed by the camera frame rate.

The sweep candidate threshold now applies to the union of changed pixels across the window as well as the peak frame. This may collect more noise or clock changes, so calibrate again with the same observation settings. The result includes frame count, peak offset, per-region peak and exposure percentages. The gallery shows baseline, peak and heatmap with a link to the ordinary peak difference; older results retain the old layout. Firmware v0.4.3 is required for profile sweeps and recovery.

## Web installation and maintenance

The Integrations tab includes **Game integration setup** for BeamNG: detect the active User Folder, inspect installation status, or install/update the Lua module with one click. If the automatic path is incorrect, enter the actual User Folder. Reload the vehicle or restart the game after replacing Lua; OutGauge configuration remains manual. Additional games are not yet supported.

The separate **Maintenance** tab offers Check for updates, Update & restart, and Restart server. Start with `START.bat` (which runs `python/launcher.py`) to enable restart/update. After confirmation, the server resets the cluster outputs on a best-effort basis, releases COM/UDP and exits. The supervisor updates the files, attempts to refresh the BeamNG module, and starts the server with `--no-browser`. The existing browser tab polls for a new server instance and reloads automatically. The saved COM port and integration are restored by the usual startup logic. If the updater fails, the supervisor attempts to restart the installed server and reports the error in the panel. If the new server cannot start, use the console and backups for manual recovery; automatic rollback of a broken new release is not implemented. Maintenance requests are local-only and require the current server token and matching HTTP origin.

## Updates

For the first upgrade from v0.13.x, or as a fallback, close the server and run `UPDATE.bat` (ZIP installation). The updater downloads the current commit on `main`, verifies files against the Git tree, backs up changed files to `%LOCALAPPDATA%\E90Control\updates`, replaces files and preserves local settings. It does not delete untracked or retired files or flash Arduino. For a clean Git clone on main, UPDATE.bat runs `git pull --ff-only origin main`. On the next launch, `START.bat` updates the Lua module if it has changed. Only update from a trusted branch. Do not run old and new versions simultaneously. Releases are not signed; trust relies on HTTPS and the repository.

## Architecture and limitations

`python/profiles.py` — profile registry and RPM mapping; `python/beamng.py` — telemetry adapter and current E90 command mapping; `python/server.py` — HTTP/serial bridge and configuration; `lua/e90control.lua` — E909 extension; `python/setup_tool.py` and `python/updater.py` — installation tools; `python/management.py` — local web maintenance API; `python/launcher.py` — server supervisor. Additional clusters require their own drivers/firmware and additional games require their own telemetry adapters. They are not yet supported. The intended architecture separates telemetry normalisation from hardware command mapping. ETS2, DiRT 3 and FS22 are planned.

Existing warning support includes CC24 as a substitute yellow brake symbol for ABS intervention, DSC/DTC, temperature, oil and engine faults. The application adds no sounds. CC216, gear shift suggestions and physical verification of all warnings remain open. Fuel consumption is measured from tank loss and distance, up to 30 l/100 km. Speed commands cause normal odometer accumulation on the physical cluster.

## Language

The web interface, diagnostics, installer, updater and public documentation are in English. Existing COM settings and custom presets are preserved. Firmware, CAN commands and telemetry field names remain unchanged.

External documentation: [BeamNG User Folder](https://documentation.beamng.com/support/version/), [Arduino CLI](https://docs.arduino.cc/arduino-cli/), [mcp_can](https://github.com/coryjfowler/MCP_CAN_lib).

## Discovery storage

In Maintenance → Settings / Discovery storage, enter an existing absolute folder path (for example a folder synchronized by Google Drive for desktop), save and restart the server. Blank / Use default restores `%LOCALAPPDATA%\E90Control\discovery`. The server verifies that the folder is writable before saving the setting. The gallery reads from the active folder. Existing results are not moved or deleted; copy them manually if desired. A missing custom folder stops tests rather than silently switching to local storage. The setting is stored locally; camera URLs and other settings are not copied to the results folder.

## Discovery session journals (v0.17.3)

New sweeps write one `sweep-<session>` folder containing `results.jsonl` (one record per attempted frame, including errors), `summary.json` and candidate PNGs with unique trial IDs in their names. Manual tests share `manual/results.jsonl`. Older per-trial folders remain readable in the gallery and are not migrated or deleted. Failed optical synchronization stops the sweep and records the failed command, LED statistics and CAN status when available. LED falling-edge detection uses a relative hysteresis threshold and two consecutive low frames; the test CAN repeat duration is capped independently of optical latency. Hardware verification is required.

## CAN recovery and diagnostics (v0.17.3 / firmware v0.4.3)

Close the server and flash using FLASH.bat after updating. STATUS reports FW, EFLG, CANCTRL, CANSTAT and TXB0/1/2, in addition to TEC/REC and cumulative TX counters. A rising TEC or bus-off status during one-shot transmission is treated as TX failure even if the library returned CAN_OK. This is not a guarantee of application-level acceptance. STOP releases ABAT after TX requests clear; CANRESET reinitializes only MCP2515 and leaves outputs quiet. A raw sweep requires a healthy controller and stops on detected faults, recording diagnostics; no automatic recovery or cluster power cycling occurs. Existing data remains readable. Hardware validation is required.

## Project layout and RX overflow (v0.17.3)

For this one-time layout change, download a fresh ZIP of main, extract into a new directory and close the old server before running START.bat. Do not use the old in-place updater to migrate this release. Local settings and Discovery results remain in their configured locations. Root contains the Windows BAT entry points, README, VERSION and Git metadata; application and tests are under python/, web assets under web/, Arduino sketches under ino/, Lua under lua/, historical firmware text copies under docs/firmware/. The new updater verifies the new paths for future releases. The firmware remains v0.4.3; no flash is needed for this app update.

EFLG bits 6/7 (0x40/0x80) indicate receive-buffer overflow. They may remain latched, so the journal and sweep assessment flag possible missing RX data but do not stop a visual sweep solely because of these bits. TEC/REC, EFLG bits 0–5, TX_FAIL changes, ABAT and incorrect operating mode still block experimental sweeps. Profile mode intentionally sends E90 NORMAL including 50% fuel; Cold mode does not send the BMW background. STOP / quiet CAN persists across reconnect and should be selected before attaching an unknown cluster. Current E90 firmware is fixed to 100 kbps and rejects firmware-reserved IDs; Cold is not universal unknown-cluster discovery or automatic bitrate detection.

## Optical control advisory (v0.17.3)

Control trials still run before experimental sweeps. Changes above the configured threshold are logged with region maxima and shown as CONTROL candidates, separate from raw candidates. By default they do not stop the raw sweep, since the known E90 profile can trigger its own warning displays. Enable strict controls to retain the previous stop behavior. No image threshold is changed automatically; actual CAN faults and synchronization failures remain blocking. No firmware update is needed.

## Rapid Discovery (v0.17.3)

Enable Rapid Discovery for profile or cold sweeps. The existing filtered ID/payload plan is split into sequential blocks of 2–32 frames (default 16); send once per frame with a 25–100 ms host-scheduled gap after its reply (default 50 ms). One LED window and one baseline per block capture the peak and cumulative change. The normal settling interval follows the block. The summary distinguishes block candidates and attempted/OK frame counts; each journal record contains the full planned block, actual TX timeline, and attempted range. Use normal precise sweep to verify a candidate range. Timestamp correlation is approximate, not proof of the triggering frame. On TX error stop the block, attempt to finish optical capture, then stop the sweep; existing CAN health and camera guards remain. No automatic wake-up, retry, or firmware changes. Hardware validation required.

## Pulse Discovery and bounded TX tolerance (v0.17.4)

Pulse Discovery enables rapid blocks with an initial optical marker followed by one LED pulse per numbered TX. The host serial worker never waits for the camera between frames. The camera reader independently scores all decoded frames, logs observed LED edges and frame-to-frame changes, and retains up to eight JPEG change-event images per block in addition to the peak/heatmap. Only the end of the block waits for the delayed stream to drain. Alignment is approximate; missing LED pulses and changing RTSP delay can invalidate individual frame attribution, so use the entire attempted range for verification. The physical LED pulse is held for at least 120 ms with a configurable dark gap. This is host-driven, not autonomous Arduino firmware.

For cold rapid/pulse sweeps, a single TX failure is recorded and skipped without retransmission. An isolated error is tolerated only if the controller remains in normal mode, TEC < 96, REC = 0 and no EFLG bus-error bits are set. Eight consecutive failed TX replies, unexplained counter changes, serial/camera/storage failures and critical controller states stop the sweep. No reset between attempted frames; one CANRESET at cold preflight can clear a stale noncritical TEC and is logged. Profile and precise sweeps retain stricter rules. A failed transfer does not prove that the payload was rejected by the cluster. Firmware v0.4.3 remains unchanged. Test timing on an isolated bench before long runs.

## Camera acquisition isolation (v0.17.5)

RTSP reads and optical scoring now run in separate threads. An eight-frame bounded queue drops the oldest pending analysis frame on overload; dropped frames and analysis timing are recorded, and short reactions may be missed when the queue overflows. Preview JPEGs are cached by frame sequence and limited to 960 px width, while saved evidence and scoring use the source resolution. The browser keeps the last image with a non-live status on stream failure. Camera diagnostics include decoded/analysis FPS, frame age, queue depth, dropped frames, last decode/analysis duration and sanitized read failures. Interrupted captures with analyzed frames are saved as explicitly incomplete evidence, not completed tests. Transmission still stops on camera failure; reconnect manually. No firmware changes.

## Simplified Discovery (v0.17.6)

The default UI selects Cold / unknown cluster, block scanning (16 frames, 50 ms host gap) and a 3.5% visual threshold. The block strategy keeps the LED on across the complete sequence and settling interval, switches it off without waiting for the camera's rising edge, then drains the optical observation and saves the heatmap before starting the next block. Precise mode uses one observation per command. Legacy pulse records remain readable; per-frame LED pulses are no longer offered in the UI. Three progress indicators distinguish attempted CAN commands (including failed replies), completed observations (including controls), and the current analysis queue's processed / received frames with drops. Analysis is live and its denominator can grow; it is not overall sweep completion. The workers are threads within Python, and blocks still synchronize at their boundaries. Preview refresh is slower than decoding; it is not suitable for assessing short LED pulses.

Discovery operating notes: use only an isolated bench cluster, never an operating vehicle. Unknown frames can cause persistent state changes. Cold stops background CAN; select quiet mode before attaching an unknown cluster. Profile activates the E90 reference including 50% fuel and may change its warning displays. The E90 firmware is fixed to 100 kbps and excludes reserved IDs and 700–7FF. Three controls by default measure background activity; strict control is optional. Set LED and instrument ROIs by dragging rectangles; keep the LED tight and outside instrument regions. Browser stores ROI layout and optionally the RTSP address including credentials. CAMERA.bat installs OpenCV. LED wiring D6 → 330 Ω → LED → D7 (LOW), firmware v0.4.3. Calibration measures command-to-visible-marker latency. Heatmap black means unchanged, brighter/warmer pixels changed in more frames. Saved evidence uses full resolution; preview is reduced. The difference image is a peak-frame comparison, not proof of a CAN signal. Repeat applies only to precise tests; blocks send each planned command once. Existing CAN health guards, disk limits and storage paths remain. No firmware update required.

## Expanded block brute force (v0.17.7 / firmware v0.4.4)

Cold mode now permits every standard identifier 000–6FF, including IDs reserved by the E90 scheduler. The firmware only permits a one-shot TX on those reserved IDs when the built-in scheduler, ignition and clock are disabled and no competing slot exists. Profile mode retains the existing exclusions. The diagnostic range 700–7FF is still excluded from automatic discovery. Isolated bench clusters only.

Payload templates: `EMPTY` = DLC 0; `XX*` = repeated byte XX at each DLC 1–8; `XX+` = byte XX followed by zeros at each DLC 1–8; a literal hex sequence is sent at its exact DLC. Duplicates are removed. Payloads are ordered by length, then template order, at each ascending ID. Defaults EMPTY, 00*, FF*, 55*, AA*, 01+, 80+ yield 49 distinct payloads per ID, 87,808 combinations in Cold 000–6FF. Default block size is 32. Four-hour limit may expire before the end: this is a deterministic sample, not exhaustive enumeration, and a wake-up frame may require exact fields, counters or repeated traffic. Custom payload lines can be added, e.g. `45 40 21 8F E2` for a known E90 ignition reference. Existing optical capture and bounded CAN-error policy remain. Flash v0.4.4 after updating; firmware v0.4.3 is not compatible with this discovery version.

Public research sources (not bundled profiles): https://github.com/commaai/opendbc ; https://github.com/iDoka/awesome-automotive-can-id ; https://github.com/prototux/PSA-RE ; https://github.com/pupapik/arduino-vw-cluster ; https://github.com/ALagrandeur/mk7-cluster-bench-controller ; https://www.vboxautomotive.co.uk/en/can-database-documents . Verify model, bus, bitrate, message length and licence before importing definitions. DBC describes signals but not necessarily wake-up sequences or a complete bench emulator.

## Compact discovery evidence (v0.17.8)

Before/after and optional event photos are saved as JPEG quality 85 at full source resolution. Heatmaps and absolute difference images remain lossless, using WebP (OpenCV quality 101) or PNG compression 6 if WebP encoding is unavailable. Analysis happens on original decoded frames before any file encoding. Old PNG/JPEG evidence remains readable. Each new journal entry includes `image_files` and `image_bytes`; sweep summaries and progress show the cumulative image bytes saved. Existing files are not converted or deleted automatically. Firmware v0.4.4 unchanged.

## Targeted Rapid refinement (v0.17.9)

Optional Selected IDs / ranges overrides First/Last and accepts comma, semicolon or whitespace-separated IDs and inclusive ranges (e.g. `12E-131,219-21B`). IDs are sorted and deduplicated. In this case rapid blocks never mix different IDs; a final short block is allowed. Existing broad scans still group by block size across IDs. `WALK` adds all single-bit deviations from zero and FF at DLC 1–8 (576 unique patterns); `WALK 3` limits this to DLC 3. `BYTE 5 1` enumerates 00–FF at byte position 1 of a five-byte zero-filled payload. Positions are one-based. These are sample patterns, not exhaustive multi-byte search. Default 49 patterns plus WALK yield 609 distinct payloads per ID. Plans are limited to 4096 unique payloads per ID and 500000 commands. Default duration is 24 hours; setting 0 disables the elapsed-time limit, not camera, CAN or storage guards. ETA estimates full completion rather than the time cap. Run on an isolated bench only. Firmware unchanged. No automatic replay/resume or reset between blocks.

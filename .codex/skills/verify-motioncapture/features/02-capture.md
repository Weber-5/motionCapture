# Preview and record cameras

An operator checks four images and control values, starts and stops a take, and reopens it to check video and timing integrity.

## Sub-features

- `preview-group` uses four virtual devices, checks 960 × 540 previews and per-device control readback.
- `start-stop` writes four independent full-resolution MJPEG videos and timing files.
- `test_storage.py` exercises a custom path, simulated removal and restart, low space, cancellation, verified archive readback and fresh-session restoration without opening hardware.
- Stage 02 also feeds synthetic EV-style YUY2 frames through the phone adapter. Check row padding, color order, preview, duplicate frames and recovery, mixed MJPEG/YUY2 calibration, timestamps and LED alignment. The source modes remain distinct in the manifest. Physical Wi-Fi timing requires a separate field test.
- **Wi-Fi phones.** Stage 02 and full regression exercise the existing 参数 dialog with four independent local TCP peers. Discovery and addresses are substituted only within the test. Check manual IP entry, same-model disambiguation, lock readback, mixed H.264/HEVC streams, recovery, and the four screenshots in `wifi/`. The test suite checks decoded ChArUco geometry, LED timing, source PTS, mixed USB/phone operation and incomplete recordings. These checks do not contact a physical phone.
- `bad-take` covers an invalid format, a time reversal, short or mismatched files and repeated destinations.
- `field-take` reads an existing real take without opening a camera or copying the participant video.

## How to get to it (user POV)

Run `python -m motioncapture studio --simulate` for 设备与标定 and 录制与解析. Stages 02 and 03 use the underlying rig controller. The [operator workflow](06-studio.md) additionally tests browser controls. No real camera is implicitly opened. The field file check needs a previously recorded directory containing `usb.capture.json` plus `cam01` to `cam04` with `motion.mkv` and `motion.timestamps.csv`.

## Driving it with verify-motioncapture

Preconditions: run doctor. No camera is needed for the first two checks. Never use a virtual file as a real take.

- **Preview.** Run `.\.codex\verify.ps1 02`. Inspect four JPEGs, the exposure readback in `virtual-actions.json`, and the ordered connect, start, stop and close events. The three other cameras retain their previous values.
- **Record.** Run `.\.codex\verify.ps1 03`. Compare `virtual.capture.json`, the four time tables, independent decode counts in `result.json` and pytest results. The short simulation records the floor board. It is not a participant motion or a sustained throughput test.
- **Read a real take.** Set `$take` to an existing, authorized take directory. Run `.\.codex\verify.ps1 03 -Take $take` for file checks or `.\.codex\verify.ps1 08 -Take $take` for the full candidate. Check `field-counts.json` per camera for at least 10 minutes, at least 29.5 fps, no timestamp reversal, video-only MJPEG and one row per decoded frame. Review the longest gaps. Keep all evidence private.

## Gotchas

Stage 08 without a real take returns a blocked field check. Real hardware, exposure locks, cable routing, flash visibility, a measured test bar and human movement quality remain live checks. The field command only reads a completed take. It never creates data on the user's behalf. A failed capture must not be reclassified by editing its manifest.

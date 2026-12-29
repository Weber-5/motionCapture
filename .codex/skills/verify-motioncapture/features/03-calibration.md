# Generate targets and calibrate

An operator generates the lens and floor targets and estimates a metric rig from multiple camera folders.

## Sub-features

- `board-standard` checks the default lens and floor outputs and a custom destination.
- `calibrate-4` reads known camera sweeps and one stationary common floor target.
- `calibration-reject` refuses duplicate camera folders or changed USB bindings.
- `test_placement.py` checks fixed background vs foreground, shifted/obscured views, the preflight lock, preservation of suspect takes and refusal before reconstruction. `test_sweep.py` covers sampled detections and stale or partial caches.
- Run `.\.venv\Scripts\python.exe -B -m pytest tests/test_calibration_resume.py` for offline lens history, cross-take deduplication, locked passing cameras, a matching stationary print, orientation and focal sensitivity. In a disposable simulated Studio session, select a passed slot and use 补拍, then 重算录像 on the original recording. Enter 地面标定, pause automatic capture, resume and verify a single three-second take followed by manual 保存标定.

## How to get to it (user POV)

From the CLI choose `board`, `board --floor` or `board another/target.svg`. The calibration entry used in the disposable session is `python -m motioncapture calibrate sweep/cam01 sweep/cam02 sweep/cam03 sweep/cam04 --floor-square-mm 90 --rig test.rig.json`. The CLI expects an intrinsics video and floor video per camera, with MP4, MOV or MKV extensions.

## Driving it with verify-motioncapture

Preconditions: stage 01 identifies the four slots. The harness creates an empty scene and known synthetic sweeps in scratch. Do not point target generation at the real print files.

- **Print paths.** Run `.\.codex\verify.ps1 smoke`. Open the resulting `board.svg` and `floor.svg`, check the 45 mm and 90 mm command messages and verify that the duplicate write failed without modifying the original.
- **Calibrate.** Run `.\.codex\verify.ps1 04`. Reopen `test.rig.json` from evidence. Expect four ordered cameras, Z-up, metres. Check the four centre errors against virtual ground truth and the recorded CLI reprojection output. The synthetic test requires each centre error below 30 mm.
- **Reject.** Check `bad-calibration` stderr, exit 2 and absence of a rejected rig. The USB test also exercises switching two same-resolution cameras and rejection of missing metadata.

## Gotchas

The nominal A1 square width is for the synthetic target only. A printed board requires the actual measured width. Synthetic success does not validate physical scale or lens distortion. The ordinary calibrate command reads camera folders. `calibrate-usb <intrinsics> <floor> --floor-square-mm <measured> --rig <new-file>` reads two verified USB takes. The multiple-view fit and rejected setups are checked in `test_usb_calibration.py`.

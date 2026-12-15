---
name: verify-motioncapture
description: Verify MotionCapture on Windows after stages 01–08 or issues 2–9. Drive the real CLI, simulated UVC recording, camera calibration, LED synchronization, ONNX inference, CSV/NPZ exports and offline Playwright review. 适用于四机位动捕的阶段测试、环境自检、回归与验收。
---

# MotionCapture verification

Run from the project root in PowerShell. Read [the feature index](features/README.md) before selecting a journey. Exercise the current working tree, including local prototypes. Do not implement app features, change existing tests, commit, edit Issues or open real video streams as part of verification.

## Launch

- Prepare once with `.\.codex\verify.ps1 setup`. With an empty model or demo cache use `.\.codex\verify.ps1 setup -Fetch`. This allows the app's pinned public downloads. Existing inputs must pass SHA-256. No camera, account, service or open port is needed. Leave user recordings out of the fixture set.
- Use Windows x64, PowerShell, Git, uv, Python 3.11 or 3.12. Setup creates a missing project `.venv` via the existing lock and a separate `.local\verification\tools` for Playwright and pywinpty. It reuses matching Chromium or installs the headless shell locally. An existing application environment is never switched to a different backend. Choose `-Device cpu` on a CPU machine. CUDA checks use the actual model sessions in stage 06.
- Run `.\.codex\verify.ps1 launch`. Readiness means the actual CLI advertises the original commands and the new devices, studio, calibrate-usb and sync commands and `plan` returns four ordered 1080p30 MJPEG slots with 5, 5, 10, 10 m cables. The commands exit. Each new drive launches fresh PTYs from a unique empty scratch directory. Run `.\.codex\verify.ps1 smoke` for a quick check that includes disk writes, previews and synchronization.

## Doctor

Run `.\.codex\verify.ps1 doctor` whenever a check fails unexpectedly. It reads the project, Git revision, environment, installed tool versions, browser binary, inference providers, free space and eight asset hashes. It does not fetch, create a run, launch a browser, open a camera or repair anything. READY establishes prerequisites, not CUDA kernel execution or camera connectivity. A checkout lacking the USB modules or Blender GLB must fail the corresponding checks.

## Drive

Use `.\.codex\verify.ps1 04` for calibration or choose the two-digit **stage**, not the issue number, from the [stage map](features/README.md). The default backend is CUDA. `.\.codex\verify.ps1 all` runs the unfiltered project suite and all offline journeys even when a stage fails. `.\.codex\verify.ps1 08` adds the v1 interface and real-take prerequisites. Avoid competing inference processes. Overlapping inference runs are rejected by an OS lock. Independent runs own their own scratch, PTYs and headless Chromium profile.

A zero exit covers only the requested paths. Exit 1 signals a failed check, 2 signals unmet prerequisites or bad invocation. Failure takes precedence over blocked steps. Inspect `$LASTEXITCODE` immediately. Native device enumeration is explicit with `01 -Native`. Preview and recording use the explicit `Rig(simulate=True)` boundary. The acceptance drive also operates the actual local studio through Chromium. It binds simulated endpoints only, uses a disposable session folder and checks an export from the current run. Physical acceptance remains separate.

## Evidence

Read `.local\verification\runs\<run-id>\result.json` and each relevant action log. Use the printed ID, never guess the newest matching folder during concurrent runs. Keep the selected stage, source hashes, command, terminal transcript, both streams, exit code, actual output and independent readback. For browser proof require the named action, ARIA tree, screenshots before and after, matching CSV/NPZ values and request history. All CLI journeys except explicitly missing inputs with `setup -Fetch` reject observed Python network/browser calls. The standalone player uses offline mode. The operator interface uses a fresh loopback port and session, and checks that requests remain local. Check `external.log` and `player\actions.json`. These are scoped observations, not a system-wide network audit.

Never skip a failing test, substitute prior exports for a fresh run, reuse a simulated take as field proof, or rewrite a missing user path as a pass. Capture the reason at the affected entry point. Do not share participant data, credentials or device paths. Keep machine evidence local. Do not generate a separate report unless requested.

## Cleanup

Normal success, failure and blocked journeys automatically close owned processes and remove only the run's marked scratch directory. After a hard interruption use `.\.codex\verify.ps1 cleanup -RunId $id` with the exact printed run ID in `$id`. It checks ownership, refuses live or unrecognized runs, and preserves the evidence. Confirm `Test-Path ".local\verification\runs\$id\result.json"` is true and `Test-Path ".local\verification\work\$id"` is false. Never kill processes by name or clean shared caches.

## Helpers

- The single user entry point is [verify.ps1](../../verify.ps1). It sets the project interpreter and restores the calling environment. From the root the equivalent source entry point is `.\.venv\Scripts\python.exe -B -X utf8 .codex\skills\verify-motioncapture\scripts\verify.py smoke`. Prefer the wrapper for setup, local Chromium and options.
- `scripts/harness.py` provides PTY capture, locks and guarded teardown. `scripts/journeys.py`, `scripts/playback.py` and `scripts/studio_checks.py` are imported by `verify.py`. Drive them through the numbered commands. The pinned `scripts/requirements.txt` is exclusively for the verifier.
- When a new UI, command or export lands, update the feature map and drive the added entry point. Use `/maintain-verification-skill` where installed.

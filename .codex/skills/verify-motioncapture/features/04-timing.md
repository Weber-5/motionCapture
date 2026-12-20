# Align independent camera timelines

By default the studio estimates alignment from camera and host arrival timestamps. This cannot measure exposure latency. Optionally use two flashes to fit a clock and a third to check the result.

## Sub-features

- `led-scan` measures three flashes in four time-shifted clips.
- `test_host_timing.py` checks arrival jitter, clock drift, overlap, stale markers, manual override and revalidation before solving.
- `test_motion_sync.py` exercises positive and negative residual delays, irregular frame times, the long-take sampling limit, visibility and held-out motion gates, and NPZ/evidence consistency.
- `clock-reject` checks weak light, unequal counts, gaps and inconsistent timing.
- `manual-events` processes explicit event pairs by camera name.
- `already-synced` processes a source known to share a common time base.

## How to get to it (user POV)

For a captured take, `sync <take>` uses the stored LED regions when present and host timestamps otherwise. Choose one of `--host-time`, `--motion-sync`, `--led` or `--events` for a USB solve. The studio tests action-based refinement after detection when the host clock is selected and the settings checkbox is on. Ordinary video imports use `--events` or `--synced`.

## Driving it with verify-motioncapture

Preconditions: stage 05 synthesizes 30 fps videos and known lamp positions. Stage 06 also requires the pinned public videos and models.

- **Pulse timing.** Run `.\.codex\verify.ps1 05`. In `led.json` check offsets 0, 1/30, 2/30 and 3/30 s relative to cam01, matching clock rates and an independent middle-pulse residual below 1.1 ms for the constructed frames.
- **Failure paths.** Inspect `tests.xml` and `pytest/stdout.log`. Verify rejection of ambiguous pulses and no extrapolation through a gap. Every timing test, including signed rolling-shutter delay, is in this stage.
- **Manual timing.** Run `.\.codex\verify.ps1 06`. Compare `synced-angles.csv` and `events-angles.csv`. Short public inputs are deliberately synchronized, so reversed camera argument order with `CAM=0,0.15` must not alter the time mapping. Omitting both timing flags must fail before writing output.

## Gotchas

`Track` applies signed readout only with an explicitly supplied measurement. Zero is the default. The two original signed-delay cases must run unchanged. A passing synthetic pulse check does not establish exposure synchronization on real hardware.

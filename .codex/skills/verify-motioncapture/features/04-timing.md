# Align independent camera timelines

A recording uses a common light to align observations. Two flashes fit a clock and a third checks the result.

## Sub-features

- `led-scan` measures three flashes in four time-shifted clips.
- `clock-reject` checks weak light, unequal counts, gaps and inconsistent timing.
- `manual-events` processes explicit event pairs by camera name.
- `already-synced` processes a source known to share a common time base.

## How to get to it (user POV)

The current solve CLI supports `--events` and `--synced` as mutually exclusive switches. For USB, mark each light in the recording page, then use the automatic review or select exact frames. `sync <take>` reads stored ROIs. USB solve requires `--led` or `--events`.

## Driving it with verify-motioncapture

Preconditions: stage 05 synthesizes 30 fps videos and known lamp positions. Stage 06 also requires the pinned public videos and models.

- **Pulse timing.** Run `.\.codex\verify.ps1 05`. In `led.json` check offsets 0, 1/30, 2/30 and 3/30 s relative to cam01, matching clock rates and an independent middle-pulse residual below 1.1 ms for the constructed frames.
- **Failure paths.** Inspect `tests.xml` and `pytest/stdout.log`. Verify rejection of ambiguous pulses and no extrapolation through a gap. Every timing test, including signed rolling-shutter delay, is in this stage.
- **Manual timing.** Run `.\.codex\verify.ps1 06`. Compare `synced-angles.csv` and `events-angles.csv`. Short public inputs are deliberately synchronized, so reversed camera argument order with `CAM=0,0.15` must not alter the time mapping. Omitting both timing flags must fail before writing output.

## Gotchas

`Track` applies signed readout only with an explicitly supplied measurement. Zero is the default. The two original signed-delay cases must run unchanged. A passing synthetic pulse check does not establish exposure synchronization on real hardware.

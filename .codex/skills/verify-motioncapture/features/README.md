# MotionCapture verification map

Start in the repository root. Use `.\.codex\verify.ps1 doctor` and `.\.codex\verify.ps1 launch`. For a fresh data directory, `.\.codex\verify.ps1 setup -Fetch` obtains only the pinned ONNX models and public Pose2Sim inputs. Setup keeps tools separate. Camera videos from participants are not seed data. Each command below starts its own isolated run.

## Stage mapping

| Stage | Issue | Drive from PowerShell | What can be proved here |
| --- | --- | --- | --- |
| Quick | Cross-stage | `.\.codex\verify.ps1 smoke` | CLI, both boards, simulated capture and LED events |
| 01 | #2 | `.\.codex\verify.ps1 01` | [Camera plan](01-plan.md), binding tests. Add `-Native` to compile and list devices |
| 02 | #3 | `.\.codex\verify.ps1 02` | [Simulated preview](02-capture.md) and control readback |
| 03 | #4 | `.\.codex\verify.ps1 03` | [Four video files](02-capture.md), time sidecars and interrupted input |
| 04 | #5 | `.\.codex\verify.ps1 04` | [Board and calibration](03-calibration.md) via real video inputs |
| 05 | #6 | `.\.codex\verify.ps1 05` | [Host, LED and manual synchronization](04-timing.md), short gaps, rolling shutter contract |
| 06 | #7 | `.\.codex\verify.ps1 06` | [ONNX and exports](05-analysis.md), import by `--events` and `--synced` |
| 07 | #8 | `.\.codex\verify.ps1 07` | [Offline 133/168-point Blender rigs](05-analysis.md). Add `-Acceptance` for the [operator workflow and profile selection](06-studio.md) |
| 08 | #9 | `.\.codex\verify.ps1 08` | All, v1 interface and [real recording prerequisite](02-capture.md). Add `-Take` for a completed real motion directory |
| Regression | All current | `.\.codex\verify.ps1 all` | Entire pytest collection then all current offline journeys. Add `-Acceptance` for browser controls and `-Native` for enumeration |

## Proof rules

- An exit of 0 applies to the selected checks only. A failed case returns 1. Missing data or inaccessible features return 2 unless another check failed. In PowerShell inspect `$LASTEXITCODE` and the named checks in the run's `result.json`. A green preview does not clear a failed stage.
- Read the matching entry below this directory before driving it. Open new outputs independently. Preserve raw evidence and the triggering action. The terminal captures commands, both streams, environment scope via source hashes and exit codes. Browser checks keep accessibility state, screenshots and action history.
- `.local\verification\runs\<run-id>` is evidence. `.local\verification\work\<run-id>` is disposable. The script cleans scratch on exit. If interrupted, copy the printed identifier to `$id` and run `.\.codex\verify.ps1 cleanup -RunId $id`. Never use another session's directory.
- Keep automated regression, explicit acceptance probes and physical sign-off separate. Real camera controls, the full layout and a physical reference length require the actual assets and operator journey. Do not count a virtual endpoint, screenshot or test double as live verification.

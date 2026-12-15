# Set up the camera positions

An operator can verify the installation plan and, on Windows, check camera discovery before mounting hardware.

## Sub-features

- `plan-cli` prints the four camera slots, positions, format and extension lengths.
- `device-list` lists available Windows capture devices without recording video.
- `duplicate-binding` verifies handling of duplicate identities and same-name devices.

## How to get to it (user POV)

Use `python -m motioncapture --help` then `python -m motioncapture plan`. The Windows worker is built with `.\native\build.ps1` and enumerates with `.\.local\native\uvc.exe --list`. Prefer the isolated drive so an existing worker is not replaced.

## Driving it with verify-motioncapture

Preconditions: the project interpreter can import the current working tree. Native verification additionally needs Visual C++ Build Tools, a Windows SDK and PowerShell.

- **Plan.** Run `.\.codex\verify.ps1 01`. Open the new `plan.json` and CLI stdout. Expect ordered cam01 to cam04, V33/OV2720, video-only MJPEG at 1920 × 1080 and 30 fps. The front pair requires 5 m, rear pair 10 m. This is an installation plan, never a measured rig.
- **Confirm ports.** Run `.\.codex\verify.ps1 01 -Native`. Check `build/stdout.log` and the exit and count in `result.json`. Only the isolated binary is invoked, with `--list`. Its raw device identifiers must not be shared.
- **Conflicts.** Inspect `tests.xml` and `pytest/counts.json` for duplicate bindings, slot orientation and wrong-camera rejection.

## Gotchas

Zero or one detected camera is a valid inventory result, not a four-device acceptance pass. Use `devices --simulate` to see short IDs and `studio --simulate` for explicit slot pairing. Real mode negotiation is only checked when the operator selects hardware. If the build files are absent from a fresh checkout, report the missing files. Do not copy over a live executable.

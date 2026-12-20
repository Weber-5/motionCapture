# Solve a recording and inspect its offline replay

An operator verifies the model cache, reconstructs the public example or camera-folder recordings and opens the freshly exported review in a browser.

## Sub-features

- `fetch-public` checks three model files, calibration and four video files by SHA-256.
- `demo-4` runs real inference, anatomy and view comparison on a four-view example.
- Stage 07 and the full regression also run the 133-point profile on the same four inputs and timestamps. The two fresh offline exports are `sample-basic/review.html` and `sample/review.html`.
- `import` solves two short imports with the alternative clock flags.
- `results` checks CSV, NPZ and visible measurements.
- Stage 06 tests robust multi-view fitting, support after temporal and bone constraints, known 3D motion, timestamp gaps, dropped joints, camera disagreement and cancellation. The joint solve adds pre-constraint geometry to NPZ. Check `reconstruction.method`, `view_weights` and `quality` in the metrics. The operator drive checks all three method choices and the active method in playback.
- `review` exercises the real Chinese offline controls in a fresh browser.
- `v1-review` separately probes the new manual theme and full-body picker contract.

## How to get to it (user POV)

Use `python -m motioncapture fetch --demo --anatomy`, `python -m motioncapture demo --device cuda --anatomy --compare-views --refine-frames 50 --output sample` or `python -m motioncapture solve input --rig import.rig.json --synced --output synced`. For an explicit clock use `--events cam04=0,0.15 cam03=0,0.15 cam02=0,0.15 cam01=0,0.15` instead of `--synced` on the short test import. The harness stages these inputs. Open the latest run's `sample/review.html` directly. No web server or login is required.

## Driving it with verify-motioncapture

After a fresh four-camera run, use `python -m tools.check_reconstruction <result-directory>` from the root to compare classic, robust and joint estimates on identical aligned detections. The tool excludes each target camera when learning subject lengths and evaluating reprojection. Compare errors on the common sample count and inspect available coverage separately. These scores cannot establish clinical accuracy.

Preconditions: doctor must verify the public cache, requested provider, and Chromium. If the cache is empty, run `.\.codex\verify.ps1 setup -Fetch`. The current CPU path is explicitly selected with `-Device cpu`. Do not silently substitute it for a failed CUDA run.

- **Reconstruct and import.** Run `.\.codex\verify.ps1 06`. Check the provider in demo stdout, 100 timestamps, 11 camera subsets on the final 50 frames, 13,300 landmark rows, 3,500 marker rows and 100 angle rows. Both short solve modes must agree on time and major joints. Duplicate destinations must remain intact.
- **Play and seek.** Run `.\.codex\verify.ps1 07`. Playwright opens a new `review.html`, verifies the header and four cameras, then drives 播放位置, 下一帧, 上一帧, 播放速度, 播放 and 暂停. It compares the four visible knee and elbow measurements, view counts and errors at first, middle and last frames to the files.
- **Rig contract.** Both files must draw the matching GLB in WebGL 2 after seeking. Check the active and total point counts against NPZ, verify the green RTMW point switch, rotate the bind pose and perturb the 35 SynthPose controls individually with point layers hidden. Verify missing controls, a collapsed shin and a mismatched ID sequence. The two derived midpoints never count as tracked bones.
- **Inspect.** The journey selects 解剖标志点, rotates by 30 degrees, chooses 机位布局 and 多路画面 with 机位 3 cam03, returns to 三维分析 and checks a dark operating-system preference. Reload restores frame 51, right elbow, speed and marker state. Inspect `player/actions.json` plus the corresponding PNG and accessibility snapshots. No HTTP requests or browser exceptions are permitted.
- **Candidate UI.** Run `.\.codex\verify.ps1 07 -Acceptance`. This additionally attempts the six group entries, 搜索关节, 左肩 and manual dark/light selection without losing the frame. Retain the blocked reason and first screenshot when controls are absent. Use the full issue #8 and #9 journeys for physical sign-off.

## Gotchas

The offline player embeds the Blender GLB and point catalogue, and never loads raw videos. WebGL 2 drives the skinned model. A browser without it shows the basic fallback. Test the GLB path explicitly. The public example runs at 60 fps, independent of the 30 fps USB path.

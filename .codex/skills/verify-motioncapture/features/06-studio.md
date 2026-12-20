# Local operator interface

Run `.\.codex\verify.ps1 07 -Acceptance` on a Windows machine with WebGL 2, the pinned browser, the cached public sample and the requested inference backend. This test starts a loopback session in the disposable work directory and never activates real camera endpoints. The session key must not be shared.

- Select all four same-name virtual devices. Verify four live previews, the A3 corner overlay and manual theme switching.
- Inspect the runtime and model inventory and the active data directory before capture. No explicit download, native directory selector or change to the user's own data is needed.
- Record a moving A3 board until all four independent live estimates reach the target. Compare `sweep-live` and `sweep-final`. Require cached samples, at least 12 fitted views and a final normal span of 15° in every slot. Synthetic data cannot sign off physical scale or live USB performance.
- Verify the default no-LED guide starts immediately and shows the unverified arrival-time warning on review. Select LED timing and mark the simulated lamps in the original image coordinate system. Start and stop a short take, changing appearance and viewport without reopening a camera. No light is emitted during this check. Automatic LED timing must remain blocked until explicit fallback. Verify that the original scan errors survive that choice.
- Switch to the fresh four-view public result. Check the Blender model and pick the left shoulder by independently projecting its measured XYZ. Compare it with a selection through Chinese search. Visit all six groups, read back the selected frame's CSV against NPZ and compare the complete ZIP byte-for-byte with the export directory.
- Switch 168 → 133 → 168 via 回放试次, keeping the right GLB and marker controls for each profile. Check 170 and 135 exported rows, including the two derived points. Search 左膝内侧, follow it in the magnified view and reset.
- Choose each entry in 设置 → 解析方式与回放骨架. Start 解析已缓存的公开样例 and open the newly produced result using 查看回放. Check the weights, provider and rig against the choice. These two studio runs use the staged public cache under the inference lock.
- Inspect `studio/actions.json`, the ARIA snapshots and paired screenshots for each page. The standalone checks retain their own offline request logs.
- For a longer simulated rehearsal use the operator steps in the project README. Keep simulated motion and public reference results distinct. Only the operator with the physical cameras can sign off issue #9.

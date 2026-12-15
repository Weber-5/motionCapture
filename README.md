# MotionCapture

Windows 单人四机位动捕。采集时查看视频，停止录制后在本机完成对时、姿态检测、三角测量和三维回放。软件支持模拟相机、公开样例、四路 USB 和已有的手机视频导入。真实相机、线缆、标尺和人体动作的现场验收记录在 [Issue #9](https://github.com/Weber-5/motionCapture/issues/9)。

## 在这台电脑上启动

| 想做什么 | 打开 |
| --- | --- |
| 无摄像头体验完整流程 | 双击 [MotionCapture-Sim.cmd](MotionCapture-Sim.cmd)，顶部显示“模拟” |
| 使用真实设备 | 双击 [MotionCapture.cmd](MotionCapture.cmd)，程序只枚举设备，手动选择后才会打开相机 |
| 查看已解析的试次 | 进入“回放与导出”选择试次，或在文件管理器双击相应目录中的 `review.html` |

操作页只监听本机回环地址。请勿分享包含会话密钥的启动链接。用右上角设置中的“退出并释放设备”结束服务。关闭页面时会请求释放预览，终端也可用 Ctrl+C 退出。调试时可运行 `MotionCapture-Sim.cmd --no-browser` 获取本次链接。

## 新检出项目

需要 Windows x64、Python 3.11 或 3.12 和 uv。以下命令在仓库根目录的 PowerShell 运行。首次获取模型和公开样例需要联网，后续解析与回放均可离线进行。

```powershell
uv sync --locked --python 3.12 --extra cuda
.\.venv\Scripts\python.exe -m motioncapture fetch --demo --anatomy
.\MotionCapture-Sim.cmd
```

无 CUDA 时安装 `--extra cpu`，在设置中明确选 CPU。只跑基础 USB 模型时，首次下载命令可省略 `--demo --anatomy`。使用真实相机前需安装 Visual C++ x64 Build Tools 与 Windows SDK，并运行 `.\native\build.ps1`。原生程序变更后需重新编译。可用 `python -m motioncapture devices` 只列短编号，`plan` 查看安装参考。

## 跑通一条试次

1. **设备与标定**　分别为 01 左前、02 右前、03 左后、04 右后选择不同设备，连接预览。模拟时按列表从上到下选择第 1 至 4 个端点。实机需遮挡核对端口，在各格的“参数”里查看驱动回读。分辨率固定 1920 × 1080，原生 MJPEG，30/1 或 30000/1001 fps，无音频。
2. **镜头标定**　下载 A3 图案并按原尺寸打印。输入实测格长。移动板而保持相机不动，依次面向各路，覆盖中心与四周，每路至少 12 个视图，倾角跨度至少 15°。模拟板会自动移动，建议拍 12 秒后停止。等待内参计算完成。
3. **地面标定**　选 A1，图案中心为地面原点，向右为 +X、向上沿为 +Y、竖直向上为 +Z。输入实测格长，静置约 3 秒后停止，逐路核对视场、余量和重投影误差，再点“保存标定”。模拟使用 45 / 90 mm。相机移动后重新拍地面，镜头、模式或绑定变化后重新标定。已保存的方案可以载入。
4. **录制与解析**　填试次名，点“标记 LED”，分别点选同一盏灯。模拟灯是各格上方的深色圆点。开始录制，先留约 1 秒熄灯画面，然后亮灯约 0.3 秒。以首闪为零点，先垂臂站立 3 秒，再保持双臂外展 30° 至 45° 约 3 秒，随后做三次慢速深蹲和原地踏步。中间可加一次闪灯，结束时再闪一次，留出熄灯画面后停止。相邻事件至少间隔 2 秒。模拟时按“模拟闪灯”，首次按下后虚拟人按上述顺序运动，建议在首闪后 10 秒和 20 秒再按一次。
5. **复核与解析**　等待文件校验，检查“文件详情”和“对时复核”。自动对时失败可逐路按原始帧指定同一事件或重录。只有首尾两次时显示“未独立验证”。确认标定、对时有效后选择“开始解析”。在设置中可选推理后端、镜像增强及额外标志点。历史试次可重新载入，取消或重算均保留原片和旧结果。
6. **回放与导出**　选定时间，点骨架、分组列表或搜索框选择点位。拖动旋转，点击曲线跳转。角度仅适用于左右肘、膝、肩和髋，其他点可查看米制 XYZ。缺测显示“—”，曲线断开。导出支持完整 ZIP 和当前帧或所有帧的全身 CSV。

仅需快速看效果时，可从设置里选择“解析已缓存的公开样例”。公开样例与模拟数据均不能代替现场测量。

“停止录制”会校验片段并保留预览。“取消录制”会保留未完成片段、释放四路相机并返回设备连接页。再次录制前请重新连接、核对或载入已保存的标定，并重新标记 LED。

## 数据与模型

真实与模拟的应用目录分别为 `.local/studio/` 和 `.local/studio-simulated/`。动作片段在 `captures/`，标定文件在 `calibration/`，每次解析写入新的 `results/` 子目录。未通过校验的录像没有完成清单，禁止手工将其改成成功状态。保留原始目录用于排查。手机视频仍可用 `calibrate` 和 `solve --events` 或 `solve --synced`，USB 则使用 `calibrate-usb`、`sync` 和 `solve --led` 或人工事件。查看 `python -m motioncapture --help` 获取命令。

| 文件 | 内容 |
| --- | --- |
| `capture.npz` | 相机、原始及对齐后的二维观测、原始时刻、三维位置、有效标志、内点、重投影 RMS、射线夹角、几何角与派生点 |
| `landmarks.csv`、`points.json` | 每帧按 [COCO-WholeBody](https://raw.githubusercontent.com/open-mmlab/mmpose/main/configs/_base_/datasets/coco_wholebody.py) 0–132 原始顺序写入，点位表给出来源和角度定义 |
| `derived.csv`、`markers.csv` | 双肩中点与骨盆中心单列。后者仅在启用 SynthPose 后生成 |
| `angles.csv` | 保留双肘双膝弯曲角，追加双肩、双髋几何夹角。单位为度，缺测留空 |
| `metrics.json`、`timing.json` | 实际后端、模型哈希、帧数、覆盖率、初始化与耗时。非公开样例另存对时证据 |
| `review.html` | 独立离线回放，内嵌点位和 Blender 模型，不含视频。仍应按敏感运动数据保存 |

坐标和角度以重建数据为准。Blender 模型是展示用骨架，球形关节和肢段形状不代表人体实测结构。无符号几何角无法表示完整三轴关节旋转。对时采用真实时间戳的共同区间，不跨越大于 1.6 倍中位帧间隔的缺口。未实测滚动快门读出时关闭修正。

## Blender 资产与软件自测

[骨架 GLB](motioncapture/viewer/skeleton.glb) 已随播放器交付。WebGL 2 读取蒙皮，按每帧实测点位驱动。无法启用 WebGL 2 时显示基础骨架。日常使用无须安装 Blender。使用 Blender 5.2 后台运行 [建模脚本](tools/build_skeleton.py) 可以重建资产，并自动在空场景重新导入检查。以下示例将重建副本写入本地目录。

```powershell
blender --background --factory-startup --python-exit-code 1 --python .\tools\build_skeleton.py -- --output .local\blender\preview.glb --blend .local\blender\preview.blend
.\.venv\Scripts\python.exe -m pytest -q
.\.codex\verify.ps1 setup
.\.codex\verify.ps1 all -Acceptance
```

验证工具在单独环境安装。加 `-Native` 仅额外编译和枚举视频设备。详见[验证说明](.codex/skills/verify-motioncapture/features/README.md)。请勿将本地视频、关键点、权重或设备路径推送至仓库或 Issue。

# MotionCapture

Windows 单人四机位动捕。采集时查看视频，停止录制后在本机完成对时、姿态检测、三角测量和三维回放。四个机位可自由搭配 USB 相机、安卓 Wi-Fi 手机和本地虚拟摄像头，也支持模拟采集、公开样例和手机录像导入。真实相机、线缆、标尺和人体动作的现场验收记录在 [Issue #9](https://github.com/Weber-5/motionCapture/issues/9)。

桌面版使用 Tauri 2 和 WebView2，Python Sidecar 承担采集调度、标定、推理和三维解算。原生应用通过私有管道管理本机服务，退出时统一释放设备。主窗口意外终止时，Windows 作业对象会一并回收 Sidecar 和所属采集进程。

**本分支为 0.3.2。** 支持从已有镜头录像恢复进度、只补拍指定镜头、放好地面板后自动拍摄。请使用本分支的源码或由它构建的安装包体验。下方 0.3.0 下载链接对应已公开的旧版。

| 任务 | 说明 |
| --- | --- |
| 安装、离线准备、找回实验目录 | [Windows 使用说明](docs/windows.md) |
| 连接手机与 USB 混合机位 | [手机连接与重连](docs/rng-lens.md) |
| 镜头补拍、地面标定、机位复核 | [标定操作与排查](docs/intrinsics.md) |
| 选择三维解算方法、检查误差 | [三维重建](docs/reconstruction.md) · [现场验收记录单](docs/field-checklist.md) |
| 验证源码、构建安装程序 | [验证步骤](.codex/skills/verify-motioncapture/features/README.md) · [桌面版构建](desktop/README.md) · [版本记录](CHANGELOG.md) |

## Windows 11 x64 安装

从 [v0.3.0 发行页](https://github.com/Weber-5/motionCapture/releases/tag/v0.3.0) 选择一个版本。安装程序包含桌面窗口、Python 环境、视频处理库、USB 采集器和 WebView2 离线安装程序。无需安装 Python、Blender 或 Visual Studio。安装包未签名，下载后请用发行页的 `SHA256SUMS.txt` 核对文件。

| 电脑 | 安装程序 | 首次准备 |
| --- | --- | --- |
| Windows 11 x64，使用处理器解析 | [CPU 版](https://github.com/Weber-5/motionCapture/releases/download/v0.3.0/MotionCapture-0.3.0-Windows-x64-CPU-setup.exe) | 安装后可直接预览、标定和录制。解析需基础模型 |
| 支持 CUDA 12 的 NVIDIA 显卡 | [NVIDIA 版](https://github.com/Weber-5/motionCapture/releases/download/v0.3.0/MotionCapture-0.3.0-Windows-x64-NVIDIA-setup.exe) | 可选 CPU。在「环境与模型」准备 GPU 运行库后选择 CUDA 并自检 |

1. 从开始菜单打开 **MotionCapture (Simulation)** 体验四台虚拟相机，或打开 **MotionCapture** 选择真实来源。只有连接预览后才会打开指定相机。
2. 在 **设置 → 数据目录与归档** 选择实验数据盘，然后在 **环境与模型** 准备基础模型。可选解剖模型和公开样例。支持联网下载和离线导入。应用会校验文件摘要。0.3.1 起，在「设置」底部可关闭自动检查更新，组件下载仍需手动确认。
3. 选择推理设备和 133 或 168 点人体模型，在「环境与模型」点击 **运行自检**。通过后用「解析公开样例」检查回放与导出，再开始自己的实验。

本软件使用 LGPL 2.1 或更高版本许可的 [FFmpeg 动态库](https://ffmpeg.org/)，[对应源码和重建脚本](https://github.com/Weber-5/motionCapture/releases/download/v0.3.0/MotionCapture-0.3.0-video-sources.zip)随版本提供。自有代码采用 [MIT](LICENSE)。详见[第三方许可与模型来源](THIRD_PARTY.md)。

## 源码版启动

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

## 用 rng-lens 直连安卓手机

1. 每部手机安装 [rng-lens v1.4.3 安卓 APK](https://github.com/MRRengi/rng-lens/releases/tag/v1.4.3)，和电脑连接同一可信局域网。在手机上打开应用并允许相机权限，保持等待连接。电脑直接运行 `MotionCapture.cmd`。请关闭会自动连接这些手机的其他客户端。
2. 进入 **设备与标定 → 对应画面的“参数” → Wi-Fi 手机**。点“搜索手机”，或输入手机显示的局域网 IPv4 地址并点“添加 IP”。选中对应地址，默认用后置主摄、H.264、原始横屏。必要时点“读取镜头”选择其他支持 1080p 的镜头。点“用于当前机位”。
3. 其余机位重复第 2 步或选择本地设备。点“连接预览”。可先连一台核对画面，录制和标定需要四路就绪。再次打开该机位的“参数”可查看手机端状态，锁定对焦、曝光和白平衡。画面倒置时先关闭预览，在参数里选择旋转 180° 并重新连接。
4. 固定手机后重新完成镜头和地面标定。默认可直接录制，无需 LED。检查各路实际帧率、重复帧和丢帧。如果选用 LED，对四个机位标记同一盏灯，建议首、中、尾各闪一次，检查中间闪光残差。

手机直连无需安装 rng-lens Windows 客户端，纯手机组合也无需编译 USB 采集器。手机端和本机之间使用上游局域网协议，请仅在可信网络使用。详见[连接、重连和标定说明](docs/rng-lens.md)。

## 通过 EV 虚拟摄像头接入安卓手机

1. 手机和 Windows 电脑安装 [EV 虚拟摄像头](https://www.ieway.cn/evvirtualcamera.html)，接入同一局域网，在手机端连接电脑。先确认 EV 电脑端画面会随挥手变化。固定手机，使用横屏后置主摄，保持焦距和裁切不变，关闭镜像、美颜和动态防抖裁切。
2. 从旧版本升级请先退出 MotionCapture 并重新运行 `.\native\build.ps1`。启动 `MotionCapture.cmd`，在“设备与标定”关闭旧预览，点“重新扫描”，保留前三路，在“04 右后”选择 **EV Camera Pro**，点“连接预览”。可改用任一机位，软件不会自动替换已绑定设备。
3. 在手机镜头前移动，核对预览和左右方向。YUY2 输入需先收到不同画面，连续约 2 秒画面完全相同时将提示检查连接并暂停新录制，恢复变化后自动解除。已录制的内容会保留。更换手机、镜头、分辨率或裁切后重新做镜头和地面标定。虚拟设备编号无法区分同一 EV 客户端背后的不同手机。
4. 在“文件详情”检查重复帧统计。EV 的时间戳来自 Windows 虚拟驱动，无法直接代表手机曝光时刻。默认按电脑收帧时间粗对齐，无线缓冲、延迟变化或静帧可能影响三维精度。可选 LED 闪光对时，正式实验需独立验证。

采集端优先使用原生 MJPEG。YUY2 逐帧转换为 JPEG 后与其他机位一样写入 MJPEG/MKV，不采集音频。`usb.capture.json` 的 `modes` 记录各路实际输入格式，顶层 `format` 记录存储编码。YUY2 的 `repeated_frames` 与 `max_repeat_ms` 按连续相同 JPEG 统计。手机画面由 EV 提供，MotionCapture 无需填写手机 IP 或开放网络端口。

## 跑通一条试次

1. **设备与标定**　分别为 01 左前、02 右前、03 左后、04 右后选择不同设备，连接预览。模拟时按列表从上到下选择第 1 至 4 个端点。实机需遮挡核对机位，在各格的“参数”里查看回读。分辨率固定 1920 × 1080，本地设备支持 MJPEG 或 YUY2，30/1 或 30000/1001 fps。Wi-Fi 手机使用 H.264 或 HEVC，目标 30 fps。录像不含音频。
2. **镜头标定**　按原尺寸打印 A3 板，输入实测格长。先收起地面板，固定相机，依次向各镜头展示手持板。覆盖中心和四周，绕横轴和竖轴倾斜，每次变换后停稳。每路至少 12 个不同视图，倾角跨度至少 15°。停止后点机位查看结果。选择「补拍未通过机位」可保留已通过镜头，历史镜头录像可选「重算录像」。模拟板会自动移动，建议拍 12 秒。详见[补拍与复核](docs/intrinsics.md)。
3. **地面标定**　进入此步会自动等待 A1 板。先输入实测格长，板中心对准原点，上沿朝 01、02。图案向右为 +X、向上沿为 +Y、竖直向上为 +Z。四路识别、方向和稳定检查通过后自动拍摄约 3 秒并停止。可暂停自动拍摄或手动控制。逐路核对视场、余量和重投影误差，再点「保存标定」。模拟使用 45 / 90 mm。移动支架后重拍地面，镜头、模式或绑定变化后重新标定。已保存的方案可以载入。
4. **录制与解析**　填试次名，默认使用“无 LED · 电脑时间”。站稳后开始录制，先垂臂站立 3 秒，再保持双臂外展 30° 至 45° 约 3 秒，随后做慢速深蹲和原地踏步。若选择 LED 模式，先在四路标记同一灯点，录制后留约 1 秒熄灯画面，再亮约 0.3 秒，以首闪为站姿引导起点。中间可补闪复核，结束再闪一次，留出熄灯画面后停止。相邻事件至少间隔 2 秒。
5. **复核与解析**　等待文件校验，检查“文件详情”和“对时复核”。LED 检测失败可明确切换到电脑时间，或逐路按原始帧指定共同事件。只有首尾两次时显示“未独立验证”。在设置中选择推理设备、人体模型、三维重建和镜像增强，确认标定和对时有效后选择“开始解析”。历史试次可重新载入，取消或重算均保留原片和旧结果。
6. **回放与导出**　选定时间，点骨架、分组列表或搜索框选择点位。拖动旋转，点击曲线跳转。角度仅适用于左右肘、膝、肩和髋，其他点可查看米制 XYZ。缺测显示“—”，曲线断开。导出支持完整 ZIP 和当前帧或所有帧的全身 CSV。

仅需快速看效果时，可从设置里选择“解析公开样例”。公开样例与模拟数据均不能代替现场测量。

“停止录制”会校验片段并保留预览。“取消录制”会保留未完成片段、释放四路相机并返回设备连接页。再次录制前请重新连接、核对或载入已保存的标定，选用 LED 模式时重新标记灯点。

## 无 LED 对时和人体初始化

录制结束后先按电脑收帧时间对齐。「设置 → 动作对时」默认开启。解析时，程序根据前半段动作提出时差修正，在后半段复核。请在两段都做四路可见的动作。静止、遮挡、时差变化或改善不足时保留电脑时间。有效的 LED 和手动事件优先。请在「解析详情」检查校正量及原因，动作校正仍需独立闪光验证。命令行选择 `solve --motion-sync`，保留原始电脑时间可选 `solve --host-time`。

同一页面显示自动找到的垂臂站立、A 字姿势时段和个体肢长。两段必须依次出现且稳定可见。提示「需复查」或「证据不足」时不会生成个体基线，原始关节轨迹与几何角照常保留。具体判据见[重建与复核说明](docs/reconstruction.md)。

## 三维重建与复核

“设置 → 三维重建”默认启用 **联合优化**。程序先按各机位的观测质量和射线夹角筛选三维候选，再联合优化重投影、受试者的肢段长度及时间连续性。最终坐标仍需当帧至少两路支持。缺测处留空。详细原理、适用范围与研究依据见[重建说明](docs/reconstruction.md)。

选择“鲁棒逐帧”可查看逐帧解，选择“逐帧 DLT”可复现实验对照。命令行对应 `--reconstruction joint|robust|classic`。在已解析的结果目录上运行 `python -m tools.check_reconstruction <结果目录>` 可复用二维观测做留出机位检查。比较时保持标定、对时、模型与镜像增强不变。

## 数据与模型

点「设置 → 数据目录与归档」查看磁盘余量。连接四路后会按近期实测写入速度估算剩余时间。控制页运行时，剩余可写空间低于约 5 秒的流量和 256 MiB 预留量会提前停止并校验。突发断盘仍可能留下未完成片段。

关闭预览后可切换数据盘。选择例如 `D:\动作实验`，真实数据使用其下的 `studio`，模拟使用 `studio-simulated`。可直接选择原有的相应文件夹。每种模式分别记住最近目录。切换不移动文件，原盘失联时暂停写入。选择「恢复默认目录」可重新访问默认数据。模型、主题和连接偏好不跟随实验目录移动。

归档目标必须位于当前数据目录之外，建议选另一块磁盘。可以选择整个目录的已完成数据，或单个试次及可通过录像摘要关联的原始标定、对时记录与解析结果。旧版结果没有录像摘要，请选整库。归档会检查目标空间，复制后逐文件回读 SHA-256，全部一致才发布新的 `MotionCapture-时间` 文件夹和 `archive.json`。取消不会删除原始数据。要恢复工作，请先保留备份，复制归档到工作盘，切换至副本目录。归档包含个人录像、运动数据和本地相机信息，请勿公开或放入版本库。

桌面版默认数据位于 `%LOCALAPPDATA%\Weber5\MotionCapture\.local`，源码版默认位于项目的 `.local`。真实与模拟目录分别为 `studio/` 和 `studio-simulated/`。片段在 `captures/`，标定文件在 `calibration/`，每次解析写入新的 `results/` 子目录。校验失败的录像没有成功清单，保留原始目录用于排查。外部手机视频可用 `calibrate` 和 `solve --events` 或 `solve --synced`。工作区录制的片段使用 `calibrate-usb`、`sync`，解析时从 `solve --motion-sync`、`--host-time`、`--led` 和 `--events` 中择一。查看 `python -m motioncapture --help` 获取命令。

| 文件 | 内容 |
| --- | --- |
| `capture.npz` | 相机、原始及对齐后的二维观测、原始时刻、三维位置、有效标志、内点、重投影 RMS、射线夹角、几何角与派生点 |
| `landmarks.csv`、`points.json` | 每帧按 [COCO-WholeBody](https://raw.githubusercontent.com/open-mmlab/mmpose/main/configs/_base_/datasets/coco_wholebody.py) 0–132 原始顺序写入，点位表给出来源和角度定义 |
| `derived.csv`、`markers.csv` | 双肩中点与骨盆中心单列。后者仅在启用 SynthPose 后生成 |
| `angles.csv` | 保留双肘双膝弯曲角，追加双肩、双髋几何夹角。单位为度，缺测留空 |
| `metrics.json`、`timing.json` | 实际后端、模型哈希、帧数、覆盖率、初始化与耗时。非公开样例另存对时证据 |
| `review.html` | 独立离线回放，内嵌点位和 Blender 模型，不含视频。仍应按敏感运动数据保存 |

坐标和角度以重建数据为准。两份骨架用于运动学显示，骨形来自通用模板。双膝、双肘、双肩和双髋的 8 项无符号几何角沿用相同定义。标志点增加了肢段定向信息，不能据此推断测量精度、关节力矩或肌肉受力。对时采用真实时间戳的共同区间，不跨越大于 1.6 倍中位帧间隔的缺口。未实测滚动快门读出时关闭修正。

## Blender 资产与软件自测

在 **设置 → 人体模型** 选择下一次解析所用的模型。回放按该试次的点位编号自动加载一份 GLB。历史试次不会因修改下一次的设置而切换骨架。

| 解析方式 | 识别点与 Blender 控制骨 | 资产 |
| --- | --- | --- |
| YOLOX-tiny + RTMW-L（默认） | 133 个，含身体 17、足部 6、面部 68、双手 42 | [基础骨架 GLB](motioncapture/viewer/skeleton.glb) · [Blender 源文件](assets/blender/skeleton.blend) |
| YOLOX-tiny + RTMW-L + SynthPose-B | 168 个，保留上述 133 个并追加 35 个解剖标志点 | [解剖骨架 GLB](motioncapture/viewer/skeleton-anatomy.glb) · [Blender 源文件](assets/blender/skeleton-anatomy.blend) |

“本帧有效”只统计本帧有三维坐标的识别点。肩带中心和骨盆中心另列，所以播放器导出的全身 CSV 每帧有 135 或 170 行。打开“RTMW 点位”显示绿色识别点。增强版可打开“解剖标志点”查看橙色标志，或搜索“左膝内侧”“右外踝”“l_ASIS”。标志显示开关不改变骨段姿态。放大镜会以选中点为中心放大 3 倍，复位回到全身视图。

新导出的 `review.html` 内嵌对应骨架。旧版独立 HTML 保留原有模型，含完整点位表的历史结果可在新版工作区中使用新模型。无法启用 WebGL 2 时会标明并显示简图。日常使用无须安装 Blender 或 MuJoCo。

解剖网格改编自 [MyoSim](https://github.com/MyoHub/myo_sim/tree/5cd36ee4d823bced6cbd7c02424458ed0fefb2b2)。参考[建模与绑定说明](tools/ANATOMY.md)和[上游许可及修改说明](motioncapture/viewer/MyoSim-LICENSE.txt)。以下命令用 Blender 5.2 重建基础版副本，随后执行软件验证。

```powershell
blender --background --factory-startup --python-exit-code 1 --python .\tools\build_skeleton.py -- --output .local\blender\preview.glb --blend .local\blender\preview.blend
.\.venv\Scripts\python.exe -m pytest -q
.\.codex\verify.ps1 setup
.\.codex\verify.ps1 all -Acceptance
```

验证工具在单独环境安装。加 `-Native` 仅额外编译和枚举视频设备。详见[验证说明](.codex/skills/verify-motioncapture/features/README.md)。请勿将本地视频、关键点、权重或设备路径推送至仓库或 Issue。

# Windows 11 x64 安装与离线使用

## 选择版本

打开 [GitHub Releases](https://github.com/Weber-5/motionCapture/releases)。同一台电脑选一个安装包，两个版本共用应用标识和用户数据。请先退出旧版，以免正在采集的录像或正在写入的结果中断。

| 安装包 | 适用场景 | 首次运行 |
| --- | --- | --- |
| CPU | 无 NVIDIA 显卡，或先检查采集与标定 | 可直接采集，准备基础模型后用 CPU 解析 |
| NVIDIA | Windows 11 x64，有兼容 CUDA 12 的 NVIDIA 驱动和独立显卡 | 包内带 ONNX Runtime 的 GPU 提供程序。另在「环境与模型」准备五个 NVIDIA 运行包。也可以选择 CPU |

两个安装包都带 Python Sidecar、原生 USB 采集器和 WebView2 离线安装程序。安装只针对当前用户。Windows 如已安装 WebView2 会使用现有运行时。程序未作 Authenticode 代码签名，请从项目发行页获取。校验和可用于核对下载一致性。请同时核对发布者、版本号和下载来源。

在安装程序所在目录打开 PowerShell，按实际文件名执行以下命令。把输出和同版本 `SHA256SUMS.txt` 对应行逐字核对。校验不一致时请停止安装并重新下载。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\MotionCapture-0.3.0-Windows-x64-NVIDIA-setup.exe
```

安装后从开始菜单启动 **MotionCapture**。连接预览前只枚举摄像头，不自动打开真实视频流。选择 **MotionCapture (Simulation)** 进入模拟模式，也可给程序传入 `--simulate`。标题栏显示版本、推理版本和当前模式。模拟与真实的机位、标定和试次隔离。

## 准备模型

打开「设置 → 环境与模型」。本机首次启动只检查文件、视频组件、推理后端和可用驱动，不会自动下载。点击「下载」会连接相应上游。离线场地可提前从另一台电脑拷贝已准备好的文件，所有导入均会校验固定的 SHA-256 摘要。文件不匹配时检查文件名与版本。成功替换损坏文件会保留 `.invalid-…` 副本。

| 组件 | 用途 | 离线目录所需内容 |
| --- | --- | --- |
| 基础人体 | 133 点和 168 点都需要，约 238 MiB | `models/det.onnx`、`models/pose.onnx` |
| 解剖标志点 | 168 点额外需要，约 344 MiB | `models/synthpose.onnx` |
| 公开样例 | 离线练习，无需摄像头，约 4 MiB | `demo/calibration/Calib.qca.txt` 和 `demo/videos/cam01.mp4` 至 `cam04.mp4` |
| NVIDIA 运行库 | 启用 CUDA 时准备，下载约 1.15 GiB，应用盘至少预留 3 GB | 包含五个原始 `.whl` 文件的目录。文件名与哈希见 [NVIDIA 清单](../motioncapture/cuda-windows.json)。无需手工解压或安装 CUDA Toolkit |

在“离线导入”中可为以上四项选择同一个根目录。也可分别直接选择 `models` 或 `demo`。安装 GPU 组件后请在「设置」中核对已选的推理后端。模型和公开样例的来源、数据使用及引用要求见[第三方声明](../THIRD_PARTY.md)。

在联网电脑上准备离线文件，可用桌面版下载基础模型、解剖模型和公开样例，然后从环境页显示的缓存目录中只复制 `models` 与 `demo`。需要五个原始 NVIDIA 包时，在源码根目录运行以下命令。脚本只从清单所列的官方发布地址下载，校验通过后才写入目标文件名。

```powershell
python tools/prepare_gpu_cache.py D:\MotionCaptureOffline
```

打开「设置」选择后端和解析方式，再选「环境与模型 → 运行自检」。只显示「已找到」表示启动时发现文件。自检会核对摘要，并使用程序生成的输入执行所选模型。看到 CPUExecutionProvider 或 CUDAExecutionProvider 和已运行的模型列表后，再用公开样例完整试跑。单独的驱动检查无法证明模型可以推理。

## 保存与恢复实验

默认缓存位于 `%LOCALAPPDATA%\Weber5\MotionCapture\.local`。选择大容量数据盘可减少系统盘写入。关闭预览，在「设置 → 数据目录与归档」选择实验目录。接回不在线的硬盘后如仍显示不可用，请重新选择该目录。程序不会在硬盘断开后悄悄改写另一块盘。

每次切换都保留原目录。真实录像在 `studio`，模拟在 `studio-simulated`，内部均按 `captures`、`calibration` 和 `results` 组织。要继续使用源码版的历史数据，请先备份，再在对应模式下选择原项目的 `.local` 或对应的 `studio` 目录。

「本地归档」可以选择单个完整试次或整个目录。每个归档都是新的独立目录，包含 `archive.json` 和逐文件校验记录。旧版结果无法仅凭试次名可靠关联，建议第一次选择整库。不要把唯一备份作为工作目录继续写入。需要恢复时复制归档并从存储设置选择该副本。模型和 GPU 运行库另行准备。

## 常见情况

- **未找到相机**　核对 Windows 相机隐私设置、USB 端口、独占相机的其他程序和同名设备的短编号。驱动报错时先关闭预览，确认设备和线缆后重新扫描。
- **背景复核失败**　移开遮挡并点「复核机位」。支架移动后重新拍地面，镜头或裁切改变后还需重拍内参。较早的标定没有背景特征时需人工核对。详见[镜头与机位说明](intrinsics.md)。
- **模型无法加载**　先做自检。NVIDIA 版若缺驱动或运行库，可明确选 CPU 先重试。显存不足时先关闭镜像增强，选择基础 133 点。
- **对时或站姿需复查**　请检查不同机位的慢动作，核实受试者是否完整入镜，避免长时间静止后只在最后一刻动作。没有可靠修正时保留电脑时间。可通过 LED、手动事件或关闭动作校正做对照，详见[复核方法](reconstruction.md)。
- **升级和回退**　先停止采集，等待校验、归档或解析完成，再退出程序。备份实验目录，保留原安装包。需要更换版本时从 Windows「已安装的应用」卸载旧版，再安装所选版本。用户数据在单独目录，回退前请保留新版结果的副本。
- **无法启动**　检查磁盘空间、安装目录中是否存在 `motion-engine.exe` 和 `runtime`，必要时修复 WebView2。启动与退出记录保存在默认缓存下的 `logs/engine.log`。排查问题时请勿公开设备路径、会话密钥、录像、标定文件或人体关键点。

发行版使用 [FFmpeg](https://ffmpeg.org/) 的 LGPL 2.1 或更高版本动态库。[对应版本源码包](https://github.com/Weber-5/motionCapture/releases/download/v0.3.0/MotionCapture-0.3.0-video-sources.zip)包含原始压缩包、补丁及构建方式。

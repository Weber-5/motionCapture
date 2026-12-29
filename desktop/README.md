# 构建 Windows x64 桌面版

发行入口为 `MotionCapture.exe`。Tauri 2 通过 Windows 管道启动同一安装目录中的 `motion-engine.exe --desktop`，一并管理其相机工作进程。启动时先将引擎加入作业对象，再通过标准输入下发启动指令。服务绑定随机本机端口。会话令牌只通过私有管道交给受限的本地 WebView2 窗口，页面不能直接调用文件系统或命令执行插件。录制中请求关闭会提示保留未完成片段。正常退出等待当前写入与校验完成。

## 环境和命令

Windows x64，Git for Windows、PowerShell 7、Visual Studio C++ Build Tools 和 Windows SDK、Rust stable MSVC、Node.js 与 npm、Python 3.11 或 3.12、uv。构建需要联网下载锁定依赖、视频源码和 WebView2 安装程序。请在仓库根目录运行，构建目录采用用户目录以外的简短本地 ASCII 路径，避免编译器在 DLL 中嵌入本机账户路径。

```powershell
python desktop/build.py --work D:\MCBuild
```

默认构建 CPU、NVIDIA 两版。可用 `--edition cpu` 或 `--edition gpu` 单独选择。脚本读取 HEAD 已提交的代码，工作目录和模型缓存不进入安装包。每轮在生成的新目录中工作。输出在 `.local/releases/v版本号/`。重复构建请用 `--output` 指向新的位置，已有安装包不会被替换。

- 默认构建独立的 CPython 3.12.16 环境，锁定前端工具与 Rust 依赖。使用 PyInstaller 的单目录模式和 `bundle.externalBin`，配套目录为 `runtime`，第三方声明在 `notices`。Tauri 的动态配置见 [bundle.json](bundle.json)，构建约定见 [Tauri Sidecar](https://v2.tauri.app/develop/sidecar/) 和 [Windows Installer](https://v2.tauri.app/distribute/windows-installer/)。
- 视频库按 [VIDEO-SOURCES.md](VIDEO-SOURCES.md) 构建。已有同版 SDK 和 wheel 时，可用 `--video D:\MCBuild\已有轮次\video` 指向 `video.py` 的完整工作目录。代码会核对 FFmpeg 版本及构建选项。视频源码包须和安装程序一起发布。
- `--wheels` 可复用已下载的 Windows CPython 3.12 ONNX Runtime GPU wheel，摘要必须与 `uv.lock` 相同。`--cache` 指向包含 `models/` 和 `demo/` 的公开缓存，只用于在临时目录里检查离线导入和推理。默认不需要权重、真实摄像头或 NVIDIA 硬件。
- 两个版本打包前都会在独立临时目录运行模拟四机位采集，检查内参、指定机位补拍、原片重算、地面自动停止、保存、录制关闭确认和中断保留。界面触发时机与实机验收参见[标定验证](../.codex/skills/verify-motioncapture/features/03-calibration.md)和[现场记录](../docs/field-checklist.md)。
- 对单个安装目录可执行 `python desktop/check_engine.py "安装目录\motion-engine.exe" --edition cpu`，NVIDIA 版改用 `--edition gpu`。手动触发的 GitHub Actions 工作流 [Build Windows installers](../.github/workflows/installers.yml) 只上传构建产物，发布版本需另行完成。
- 日常 CI 运行 `uv sync --locked --extra cpu`、全量 pytest、静态检查、原生采集器编译和 Rust 测试。完整工作区、WebGL 播放及 CUDA 的本地验证仍使用 `.codex/verify.ps1 all -Acceptance -Native`。真机验收另见 [#9](https://github.com/Weber-5/motionCapture/issues/9)。

## 发布前核查

检查两种安装程序的全新安装、从旧版切换、模拟与真实入口、文件夹选择、保存、关闭与卸载。用最小 PATH 验证 CPU 推理和可选 GPU 组件。回读安装目录的 `notices/build.json` 和 `SHA256SUMS.txt`。用户数据和模型默认在 `%LOCALAPPDATA%\Weber5\MotionCapture\.local`，与安装目录和 WebView2 缓存独立。未签名的构建需在版本说明中告知用户。

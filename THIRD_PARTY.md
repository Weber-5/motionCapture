# 许可、来源与发行边界

[根目录 MIT 许可](LICENSE)适用于本项目自有代码。第三方代码、模型、数据和美术资产分别适用其上游条款。本项目不授予第三方商标、训练数据或独立软件的权利。

## 随 Windows 安装包提供

| 组件 | 来源和说明 |
| --- | --- |
| 窗口与原生对话框 | [Tauri 2](https://github.com/tauri-apps/tauri) 和 [rfd](https://github.com/PolyMeilex/rfd)。具体版本、依赖和校验值见 `src-tauri/Cargo.lock`。Windows 目标的各包声明、原始许可文本和源码获取地址收录在 `notices/Rust.txt`，包含构建依赖。MPL 组件沿用锁定的上游源码。 |
| Windows 环境 | [Microsoft Edge WebView2 Evergreen](https://developer.microsoft.com/microsoft-edge/webview2/) 离线安装程序在系统缺少运行时时使用。Microsoft WebView2、[Visual C++ 运行库](https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files) 和操作系统组件适用微软各自的条款。使用 Windows 自带的 Media Foundation。打包工具为 [NSIS](https://nsis.sourceforge.io/License)。 |
| Python 运行时 | [CPython](https://docs.python.org/3/license.html)，版本由构建脚本固定。使用 [PyInstaller](https://pyinstaller.org/en/stable/license.html) 生成独立目录。运行时及其依赖的说明位于 `notices/CPython.txt`、`OpenSSL.txt` 和 `libffi.txt`。 |
| 数值、图像与推理 | [NumPy](https://numpy.org/doc/stable/license.html)、[OpenCV Headless](https://pypi.org/project/opencv-python-headless/)、[ONNX Runtime](https://github.com/microsoft/onnxruntime) CPU 或 GPU 版。具体版本和校验值见 `uv.lock`。许可与第三方声明收录在 `notices/Python-packages.txt`。Windows 发行版不使用 OpenCV 的附加 FFmpeg 插件。 |
| 视频处理 | [PyAV 16.1.0](https://github.com/PyAV-Org/PyAV/tree/v16.1.0) 使用 BSD-3-Clause。发行版链接 [FFmpeg 8.0.4](https://ffmpeg.org/) 的动态库，采用 LGPL 2.1 或更高版本。原始源码、唯一配置脚本补丁、参数和重建方法随[同版本 Release](https://github.com/Weber-5/motionCapture/releases) 的视频源码压缩包提供。详见 [VIDEO-SOURCES.md](desktop/VIDEO-SOURCES.md) 和 `notices/FFmpeg-LGPL-2.1.txt`。允许按许可证替换兼容的库和为调试修改的库进行必要的逆向工程。 |
| 解剖骨架 | 168 点模型改编自 [MyoSim](https://github.com/MyoHub/myo_sim/tree/5cd36ee4d823bced6cbd7c02424458ed0fefb2b2)，采用 Apache-2.0。保留[作者、原许可证和改动说明](motioncapture/viewer/MyoSim-LICENSE.txt)，详见 [ANATOMY.md](tools/ANATOMY.md)。 |

安装目录的 `notices` 文件夹包含本文件、项目 LICENSE 和许可原文。安装器不含摄像头标识、个人视频、参与者关键点或实验结果。默认运行时不会将这些数据上传到模型提供方。

## 用户主动下载或离线导入

| 组件 | 来源和边界 |
| --- | --- |
| YOLOX-tiny、RTMW-L | 权重来自 [OpenMMLab MMPose](https://github.com/open-mmlab/mmpose) 的模型发布站点。另见 [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX)。权重、训练数据和源代码的许可范围需分别核对。 |
| SynthPose-B | 可选的 [qtpose ONNX 转换](https://huggingface.co/qtpose/synthpose-base-52-onnx/tree/0f2f66f49c32dc01df40e41d1e0374a5039a4dd5)，模型卡标注 Apache-2.0。使用时请遵循上游说明并引用原工作。 |
| 公开样例 | [Pose2Sim 单人样例](https://github.com/perfanalytics/pose2sim/tree/87f252c81e4e97dd5a5433615bbc01cc3a52f74a/Pose2Sim/Demo_SinglePerson)。用于软件复核，使用、发表或再次分发前请核对上游数据与引用要求。 |
| CUDA 运行库 | NVIDIA 版按需从 PyPI 获取 NVIDIA 发布的 CUDA Runtime、NVRTC、cuBLAS、cuFFT 和 cuDNN wheel，经包及逐项 SHA-256 校验后安装到本机。版本、原始 URL、文件白名单和摘要见 [cuda-windows.json](motioncapture/cuda-windows.json)。保留各包的 License.txt，请参阅 [CUDA 条款](https://docs.nvidia.com/cuda/eula/index.html) 及 [cuDNN 条款](https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html)。显卡驱动由用户的系统提供。 |
| 手机接入 | [rng-lens](https://github.com/MRRengi/rng-lens) 和 EV 虚拟摄像头为独立应用。MotionCapture 提供协议或本地设备接入，不分发其安装文件。 |

模型和样例的固定来源与哈希详见 [assets.py](motioncapture/assets.py)。源码开发环境使用 `uv.lock` 对应的上游 PyAV wheel，视频库配置可能与 Windows 发行版不同。

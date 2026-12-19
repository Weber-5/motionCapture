# 安卓 Wi-Fi 摄像头

MotionCapture 根据 [rng-lens v1.4.3](https://github.com/MRRengi/rng-lens/releases/tag/v1.4.3) 的 [v1 协议](https://github.com/MRRengi/rng-lens/blob/8256a313eba07f9b99c4e729b33d7d2f93dd611c/docs/SPEC.md#protocol-v1-tcp-little-endian) 实现了独立的 [Python 接收端](../motioncapture/rng_lens.py)。每个机位有独立的 TCP 连接、解码器和时间戳。可以预览 1–4 台手机，正式标定和录制仍需四个机位，可混用本地 USB、EV 和手机直连。

## 机位设置

从正式版“设备与标定”中打开对应画面右下角的“参数”。也可以先选中该画面，再点右侧“摄像头设置”。在“Wi-Fi 手机”中设置该机位。模拟版不会搜索或打开真实手机。

| 顺序 | 操作 |
| --- | --- |
| 1 | 手机端打开 rng-lens，允许相机权限，在同一可信网络中等待连接。不要同时运行会抢占手机连接的 Windows 客户端。 |
| 2 | 点“搜索手机”。按手机界面上的 IP 区分同型号设备。搜索不到时点“添加 IP”，只填局域网 IPv4 地址。 |
| 3 | 默认选第一个支持 1080p30 的后置镜头。需要其他镜头时点“读取镜头”，这会短暂打开手机相机。按需选择 HEVC 或旋转 180°。点击“用于当前机位”。 |
| 4 | 为其他机位重复操作。点击“连接预览”后逐个遮挡镜头，核对方向和对应机位。连接期间锁定来源。修改来源前须关闭预览。 |
| 5 | 再次打开机位参数，查看电量、电池温度、手机端丢帧与实收帧率。等待画面清晰后可锁定对焦、曝光和白平衡。锁定表示手机应用已回报该设置，实际效果取决于硬件。 |
| 6 | 先拍内参板，再拍静止地面板。动作录制前逐路标记同一盏 LED。建议至少三次闪光，检查中间事件残差和“文件详情”。 |

## 使用边界

- 只在可信的专用网络使用。上游 v1 没有会话认证和加密，另一台电脑接入同一部手机可能会抢占连接。不要把端口映射到公网。搜索使用 UDP 38441，收流使用 TCP 38440。手动添加仅接受 10.x、172.16–31.x、192.168.x 私网 IPv4。访客网络或无线客户端隔离可能导致搜索和连接失败。
- 手机应用默认可能启动麦克风。接收端请求关闭音频，丢弃此前到达的音频包，不录制音频。如需从源头禁用，可在安卓系统拒绝麦克风权限。
- 支持 H.264 和 HEVC，默认 H.264。请求 1920 × 1080、30 fps、1 倍变焦并关闭电子防抖。部分手机仍可能启用光学防抖。固定横屏，保持镜头、焦距、画幅和机位不变。系统降帧、降分辨率或更换镜头时需复查并重新连接。
- 预览期间网络中断会在原机位重试。录制时中断会停止整组，保留未完成片段，不跨连接拼接录像。软件未设置连接时长上限，持续连接仍受手机后台策略、温控、供电和网络影响。
- 手机媒体时间戳由微秒转换为纳秒，同时保存电脑接收时间。各手机时钟彼此独立。使用 LED 对齐，不能直接视为硬件同步。各路视频统一写入 MJPEG/MKV，输入格式和时钟来源保存在采集清单中。网络解码和转存会占用 CPU 和磁盘带宽。
- 机位绑定使用地址短编号，镜头、编码和方向偏好保存在本机应用目录的 `phone-settings.json`，不保存明文 IP。重启后需重新搜索或手动添加。地址可能被重用，协议也没有唯一硬件序号，换机或换位置后须人工核对并重新标定。

## 开发验证

运行 `.\.codex\verify.ps1 02` 可验证四路回环传输和参数界面，运行 `.\.codex\verify.ps1 all -Acceptance -Native` 执行完整软件回归。测试发送端用合成图像实际编码为 H.264 和 HEVC，在本机独立 TCP 连接上传输。测试不需要手机，不能代替真实手机的无线稳定性测试。

协议参考 [Protocol.java](https://github.com/MRRengi/rng-lens/blob/v1.4.3/android/src/dev/rengi/lens/Protocol.java)、[Engine.java](https://github.com/MRRengi/rng-lens/blob/v1.4.3/android/src/dev/rengi/lens/Engine.java) 和 [Link.java](https://github.com/MRRengi/rng-lens/blob/v1.4.3/android/src/dev/rengi/lens/Link.java)。rng-lens 由 Maksym Zhuk 开发，采用 [MIT 许可](https://github.com/MRRengi/rng-lens/blob/v1.4.3/LICENSE)。本仓库不分发 APK 或上游 Windows 驱动。

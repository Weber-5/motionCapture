# 两套 Blender 骨架

[基础版](../assets/blender/skeleton.blend)和[解剖版](../assets/blender/skeleton-anatomy.blend)各有一套控制骨和一个蒙皮网格。Blender 的文本编辑器中有 `MotionCapture - point index.txt`，记录输出列、控制骨名、中文名和来源。模型面向 +Y，+Z 朝上，单位为米。左右侧始终按受试者定义。

## 点位和表面

- 每个原始点对应一根控制骨和一组独立的标记顶点。`Joint.0` 到 `Joint.132` 使用 [COCO-WholeBody](https://github.com/open-mmlab/mmpose/blob/main/configs/_base_/datasets/coco_wholebody.py) 的顺序。面部的 68 个点记录表面位置，颅骨整体随头部定位。
- 增强版追加 [SynthPose-B](https://huggingface.co/stanfordmimi/synthpose-vitpose-base-hf/blob/main/config.json) 的第 17–51 号输出（从 0 开始）。前 17 个共享点沿用 RTMW-L。追加点按[全名及顺序](../motioncapture/markers.py)分配到 133–167 列，保留 `synthpose:` 前缀，例如 `Joint.synthpose:l_mknee`。肩带和骨盆中点由已有坐标计算，不占控制骨。
- GLB 的 `mc_point_ids`、`mc_bindings`、`mc_segments` 和 `_MC_SEGMENT` 分别描述输出顺序、单点绑定、骨段参考系和逐顶点分段。分段号 0 表示点位本身。正值表示肢段，同一三角面上的顶点共用一个变换。播放器在加载时将 glTF 的 Y 向上还原为 Z 向上。
- [播放器](../motioncapture/viewer/skeleton.js)用两个端点确定肢段长轴。第三个方向投影到长轴的垂面，确定绕轴的朝向。骨盆用双髋和前后髂棘中点，股骨用髋膝与内外膝点，胫腓骨用膝踝与内外踝点，后足和前足分开驱动。胸骨、脊柱标志和上肢标志分别驱动胸廓、分段脊柱、肩带与前臂。详见[骨段表](anatomy.py)。
- 标志缺测或方向近似共线时，按骨段表选择同帧的备用参考。仅有长轴时不能测定绕轴旋转，采用显示用朝向。端点不足或长度为零且无备用端点时隐藏该段。显示变换不写回坐标、有效性、角度或质量。数据不足时放大视图暂时恢复全身取景。

## 重新生成

日常解析直接使用项目随附的 GLB。以下步骤供修改网格或点位定义时使用。建议先在本地生成副本，避免覆盖手工编辑的源文件。使用 Windows、Git、uv、Python 3.12 和 Blender 5.2，在项目根目录运行。

```powershell
$blender = 'blender'
$dest = '.local\blender'
& $blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools\build_skeleton.py -- --blend "$dest\basic.blend" --output "$dest\basic.glb"
```

增强版还需要生成中立姿态参考。初次获取上游源码和构建工具后可离线运行。转换使用独立环境。

```powershell
$src = '.local\bio-source'
git clone https://github.com/MyoHub/myo_sim.git "$src\myo_sim"
git -C "$src\myo_sim" checkout --detach 5cd36ee4d823bced6cbd7c02424458ed0fefb2b2
uv venv --no-project --python 3.12 "$src\build-env"
$python = "$src\build-env\Scripts\python.exe"
uv pip install --python $python --only-binary :all: mujoco==3.17.0 numpy==2.2.6 fast-simplification==0.1.13
& $python -B -X utf8 tools\prepare_anatomy.py
& $blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools\build_skeleton.py -- --anatomy --blend "$dest\anatomical.blend" --output "$dest\anatomical.glb"
```

脚本会在新的空场景重新导入 GLB 并核对控制骨、权重组、点位表与分段属性。省略 `--blend` 和 `--output` 将更新项目中的正式资产。更新后运行 `.\.codex\verify.ps1 07 -Acceptance`，检查两种解析、标志扰动、缺测、模型切换、逐帧导出与离线回放。

## 解剖几何来源

从 [MyoHub / MyoSim](https://github.com/MyoHub/myo_sim/tree/5cd36ee4d823bced6cbd7c02424458ed0fefb2b2) 的 myofullbody 提取 102 个中立姿态骨骼表面。转换时应用初始关节耦合、转换坐标、简化手部网格、清理重复面，再在 Blender 中重新分段、着色、建控制骨和蒙皮。上游的肌肉、驱动器、接触和动力学求解没有引入播放器。[许可和署名](../motioncapture/viewer/MyoSim-LICENSE.txt)也随解剖版的网格属性保存。

上游模型及其参考包括 [MyoLeg](https://github.com/MyoHub/myo_sim/blob/5cd36ee4d823bced6cbd7c02424458ed0fefb2b2/myo_sim/models/leg/README.md)、[MyoArm / MyoHand](https://github.com/MyoHub/myo_sim/blob/5cd36ee4d823bced6cbd7c02424458ed0fefb2b2/myo_sim/models/arm/README.md)、[MyoTorso](https://github.com/MyoHub/myo_sim/blob/5cd36ee4d823bced6cbd7c02424458ed0fefb2b2/myo_sim/models/torso/README.md) 和 [MyoHead](https://github.com/MyoHub/myo_sim/blob/5cd36ee4d823bced6cbd7c02424458ed0fefb2b2/myo_sim/models/head/README.md)。相关文献见 [Caggiano 等，MyoSuite](https://arxiv.org/abs/2205.13600) 与 [Li 等，MuscleMimic](https://arxiv.org/abs/2603.25544)。

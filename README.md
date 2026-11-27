# HS22Blender v1.2 — Honey Select 2 (HS2 / StudioNEOV2) → Blender 5.1 人物导入与 VMD 舞蹈插件

一套双端配套插件（**HS2 / StudioNEOV2 BepInEx 5 导出插件** `hs2_plugin/HS22Blender.cs` + **Blender 5.1 导入与 VMD 舞蹈插件** `blender_addon/hs2_to_blender_importer/`），完全免费开源、无需任何激活码或第三方依赖：

### HS2 → Blender 5.1（高精度人物导入）
- **完整捏脸、ABMX 身材比例与骨架权重**：导出身体、头部、头发、衣物与饰品统一骨架、蒙皮权重与当前实时姿势，1:1 保留捏脸比例与 ABMX 骨骼缩放（默认 `0.1` 分米→米真实物理身高）。
- **脸部表情形态键（BlendShapes）与睫毛联动**：自动导入眨眼、张嘴、眉眼等全部 BlendShapes 与当前权重，并为 `o_eyelashes` / `o_namida` 建立驱动器跟随 `o_head` 同步闭合。
- **全部穿戴衣物、头发、饰品与运行时贴图**：自动抓取游戏运行时合成的皮肤/妆容/纹身/服装 `RenderTexture`，解包 Unity DXT5nm 法线为标准 OpenGL 法线 PNG，自动隐藏 `ShadowsOnly` 仅投影网格。
- **真实人像色彩与皮肤质感**：默认启用 `Khronos PBR Neutral` 色彩管理，内置皮肤次表面散射（SSS 血色透光）与红润血色补偿，并提供一键电影级影棚灯光与 Cycles 透明光程优化。

### 内置 VMD 舞蹈、表情口型、运镜相机与伴奏音乐引擎
- **HS2 练习室同款 VMD 加载**：直接加载 HS2 (`VMDPlayPlugin`) 与 MMD `.vmd` 舞蹈（动作 + 表情 + 口型）及运镜镜头文件，无需安装额外 MMD 插件。
- **动作自然贴合与舞台灯光**：内置标准右乘 A-Pose 补偿、脚部/脚尖 IK 与膝盖防反折约束、表情柔和度与口型归一化，支持加载 `.mp3`/`.wav` 伴奏音乐同步播放以及一键搭建舞蹈练习室舞台灯光。

### 下载与安装
- 请前往本仓库 [Releases](../../releases) 页面下载最新版开箱即用安装包（`HS22Blender_Release_v1.2.zip`，或分别下载 `HS22Blender.dll` 与 `hs2_to_blender_importer.zip`）。
- 详细从零安装、导出与 VMD 跳舞图文流程请参阅 [使用说明.md](使用说明.md)。

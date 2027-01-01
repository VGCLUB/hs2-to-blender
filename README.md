# HS22Blender v1.3 — Honey Select 2 (HS2 / StudioNEOV2) → Blender 5.x → Unity 6 (URP / VR)

> **语言 / Languages：** **中文** | [Français](README.fr.md) | [English](README.en.md)

一套免费开源的完整人物导出与导入管线（基于 [VGCLUB/hs2-to-blender](https://github.com/VGCLUB/hs2-to-blender) v1.2 扩展，无需激活码，也没有强制性的第三方插件依赖），涵盖 **HS2 / StudioNEOV2 BepInEx 5 导出插件**（`hs2_plugin/HS22Blender.cs`）、**Blender 5.x 导入与 VMD 舞蹈插件**（`blender_addon/hs2_to_blender_importer/`）、**Blender → Unity 烘焙导出插件**（`blender_addon/hs2_to_unity_exporter/`）以及 **Unity 6 URP/VR 自动导入包**（`HS2_Character_Importer.unitypackage`）。

---

### HS2 → Blender 5.x（高精度人物导入 — 保留 v1.2 全部功能 + v1.3 修复）
- **完整捏脸、ABMX 身材比例与骨架权重**：导出身体、头部、头发、衣物与饰品统一骨架、蒙皮权重与当前实时姿势，1:1 保留捏脸比例与 ABMX 骨骼缩放（默认按 `0.1` 缩放将分米换算为米，以还原真实物理身高）。
- **脸部表情形态键（BlendShapes）与睫毛联动**：自动导入眨眼、张嘴、眉眼等全部 BlendShapes 与当前权重，并为 `o_eyelashes` / `o_namida` 建立驱动器，使其跟随 `o_head` 同步闭合。
- **全部穿戴衣物、头发、饰品与运行时贴图**：自动抓取游戏运行时合成的皮肤、妆容、纹身与服装 `RenderTexture`，解包 Unity DXT5nm 法线为标准 OpenGL 法线 PNG，自动隐藏只用于投影的 `ShadowsOnly` 网格。
- **真实人像色彩与皮肤质感**：默认启用 `Khronos PBR Neutral` 色彩管理，内置皮肤次表面散射（SSS，血色透光感）与红润肤色补偿，并提供一键电影级影棚灯光与 Cycles 透明光程优化。
- **v1.3 修复与增强**：修复 `AIT/Skin True Face` 眉毛 UV 偏移与蓝通道线性透明度问题，改进 `AIT/Eye Translucency` 的多层虹膜/瞳孔/高光重建，并支持 `AIT/eyelashes` `_Color.a` 柔和透明。

### 内置 VMD 舞蹈、表情口型、运镜相机与伴奏音乐引擎（v1.2）
- **HS2 同款 VMD 舞蹈加载**：直接加载 HS2（`VMDPlayPlugin`）与 MMD `.vmd` 舞蹈（动作 + 表情 + 口型）及运镜镜头文件，无需安装额外的 MMD 插件。
- **动作自然贴合与舞台灯光**：内置标准右乘 A-Pose 补偿、脚部/脚尖 IK 与膝盖防反折约束、表情柔和化与口型限幅，支持加载 `.mp3`/`.wav` 伴奏音乐同步播放以及一键搭建舞蹈练习室舞台灯光。

---

### Blender → Unity 6（URP / VR 自动化管线 — v1.3 新增）
- **独立 UV2 眉毛图层（`HS2/FaceLit`）**：支持 VR（Single-Pass Instanced）的 URP Lit 着色器，可将 `1024×1024` 无损眉毛遮罩 `BM_o_head_eyebrows.png` 实时合成到 `UVMap_2`，完整保留 HS2 的 5 项眉毛调节参数（`_Texture3UV`、`_Texture3Rotator`、`_Color3`），并可在 Unity Inspector 中实时调节粗细、浓淡与颜色。
- **原生高分辨率睫毛（`o_eyelashes`）**：直接按原生分辨率（`2048×1024`，无压缩、Aniso 8）从 HS2 源贴图的红色通道合成，取代原有的 512px 烘焙，并在 Unity 中以 **Transparent (Alpha Blend)**（`smoothness = 0.07`）柔和渲染。
- **面部 BlendShapes 与实时口型同步（`uLipSync` MIT）**：导出约 150 个面部 BlendShapes（`o_head`、`o_tooth`、`o_tang`、`o_eyelashes`）；内置 `HS2LipSyncController` 驱动 `A/I/U/E/O` 口型、牙齿/舌头联动与自动自然眨眼，兼容采用 MIT 协议的 **uLipSync**，未安装时自动改用内置 FFT 音频口型回退方案。
- **无权重骨骼自动清理**：导出 FBX 时自动剔除没有权重的裙摆、衣物、饰品及 HS2 空骨骼（单个角色可剔除约 440 根无用骨骼，FBX 体积约减小 35%，避免 Magica Cloth 2 出现悬空物理点），同时完整保留 Unity Humanoid 的 54 根标准骨骼，并为每条布料/头发链保留 1 根末梢骨骼。
- **零外部编译依赖的 `.unitypackage`**：Magica Cloth 2、FinalIK 与 uLipSync 全部通过反射动态检测，在任意新建的 Unity URP 项目中均可无报错编译，检测到对应插件后自动启用。

---

### 下载、构建与安装
- **直接下载 Release**：前往本仓库 [Releases](../../releases) 页面下载最新版 `HS2_to_Unity_Release_v1.3.0.zip`（含 Windows 图形安装器、HS2 插件、Blender 插件与 `.unitypackage`），或单独下载 `HS2_Character_Importer.unitypackage`。
- **一键安装器（Windows）**：解压后双击 `Installer.bat`，选择 **Honey Select 2** 目录与 **`blender.exe`** 路径；安装器会自动检测 **BepInEx 5.x x64**（最低 `5.4.21.0`，缺失或过旧时支持一键自动下载安装 `5.4.23.2`）、部署 `HS22Blender.dll`，并在 Blender 中自动安装并启用两个插件。
- **本地打包 Release**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File release\build_release.ps1 -Version "1.3.0"
  ```
- **可选安装 `uLipSync`（MIT）**：在 Unity `Window > Package Manager > + > Add package from git URL…` 或 `Packages/manifest.json` 中添加：
  ```json
  "com.hecomi.ulipsync": "https://github.com/hecomi/uLipSync.git#upm",
  "com.unity.burst": "1.8.18",
  "com.unity.mathematics": "1.3.2",
  "com.unity.timeline": "1.8.7"
  ```
- **详细文档**：
  - HS2 → Blender 完整图文教程（中文）：[使用说明.md](使用说明.md)
  - Unity 导入器详细说明（FR）：[unity/README.md](unity/README.md)
  - Blender → Unity 导出说明（FR）：[unity_export/README.md](unity_export/README.md)

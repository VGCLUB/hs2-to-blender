# HS22Blender v1.3 — Honey Select 2 (HS2 / StudioNEOV2) → Blender 5.x → Unity 6 (URP / VR)

> **Languages:** [中文](README.md) | [Français](README.fr.md) | **English**

Free, open-source end-to-end character pipeline (extended fork of [VGCLUB/hs2-to-blender](https://github.com/VGCLUB/hs2-to-blender) v1.2, no activation or mandatory third-party dependencies), combining the **HS2 / StudioNEOV2 BepInEx 5 export plugin** (`hs2_plugin/HS22Blender.cs`), the **Blender 5.x importer & VMD dance add-on** (`blender_addon/hs2_to_blender_importer/`), the **Blender → Unity exporter add-on** (`blender_addon/hs2_to_unity_exporter/`), and the **Unity 6 URP/VR importer package** (`HS2_Character_Importer.unitypackage`).

---

### HS2 → Blender 5.x (High-Precision Character Import — full v1.2 features + v1.3 fixes)
- **Full Face Morphs, ABMX Proportions & Unified Rig Weights**: Exports body, head, hair, clothing, and accessories onto a unified skeleton with skinning weights and current live pose, preserving 1:1 face sliders and ABMX bone scaling (default `0.1` decimeter → meter real-world scale).
- **Facial BlendShapes & Eyelash Drivers**: Automatically imports all facial BlendShapes (blink, mouth, brows, expressions) with current weights, and sets up Blender drivers so `o_eyelashes` and `o_namida` move in 100% sync with `o_head`.
- **Equipped Clothing, Hair, Accessories & Runtime Textures**: Captures in-game composited `RenderTexture` maps (skin, makeup, tattoos, clothing), unpacks Unity DXT5nm normal maps to standard OpenGL PNGs, and automatically hides `ShadowsOnly` shadow meshes.
- **Realistic Portrait Color & Skin Shading**: Enables `Khronos PBR Neutral` color management by default, includes skin Subsurface Scattering (SSS) and warm skin tone glazing, plus 1-click studio lighting and Cycles transparent bounce optimization.
- **v1.3 Fixes & Enhancements**: Fixed `AIT/Skin True Face` eyebrow UV offset & linear Blue-channel mask, added accurate multi-layer `AIT/Eye Translucency` reconstruction (sclera, iris, pupil, occlusion, highlights), and preserved `_Color.a` alpha softness on `AIT/eyelashes`.

### Built-in VMD Dance, Facial Lip-Sync, Camera & Audio Engine (v1.2)
- **HS2 (`VMDPlayPlugin`) & MMD `.vmd` Support**: Directly loads `.vmd` dance motion, facial expressions/lip-sync, and camera tracks with no external MMD add-on required.
- **A-Pose Compensation, Foot IK & Stage Lighting**: Includes standard right-multiplied A-Pose compensation, foot/toe IK with anti-knee-flip constraints, expression softening & mouth clamping, synchronized `.mp3`/`.wav` audio playback, and 1-click dance studio lighting.

---

### Blender → Unity 6 (URP / VR Automated Pipeline — New in v1.3)
- **Separate UV2 Eyebrow Layer (`HS2/FaceLit`)**: VR-ready URP Lit shader (Single-Pass Instanced compatible) compositing the lossless `1024×1024` eyebrow mask `BM_o_head_eyebrows.png` onto `UVMap_2` using all 5 HS2 character-maker eyebrow sliders (`_Texture3UV`, `_Texture3Rotator`, `_Color3`), live-editable in Unity's Inspector without re-baking.
- **Native High-Resolution Eyelashes (`o_eyelashes`)**: Composed directly at native resolution (`2048×1024`, uncompressed, aniso 8) from HS2's Red-channel mask (replacing the 512px Cycles bake), rendered in **Transparent (Alpha Blend)** (`smoothness = 0.07`).
- **Facial BlendShapes & Real-Time Lip-Sync (`uLipSync` MIT)**: Exports ~150 facial BlendShapes (`o_head`, `o_tooth`, `o_tang`, `o_eyelashes`). `HS2LipSyncController` drives `A / I / U / E / O` visemes, synced teeth/tongue, and automatic natural eye blinking via **uLipSync** (MIT), with an automatic built-in FFT `AudioSource` fallback when uLipSync is not installed.
- **Automatic Unused Bone Pruning**: Strips unweighted skirt, clothing, accessory, and HS2 dummy bones at FBX export time while preserving 100% of Unity's 54 Humanoid bones + 1 hem/tip bone per cloth/hair chain for Magica Cloth 2 (~440 unused bones removed per character, ~35% smaller FBX, zero floating cloth particles).
- **Zero-Dependency `.unitypackage`**: Magica Cloth 2, FinalIK, and uLipSync are all detected dynamically via reflection — compiles cleanly on any fresh Unity URP project and automatically activates whichever integrations are installed.

---

### Download, Build & Installation
- **Download Release**: Grab `HS2_to_Unity_Release_v1.3.0.zip` (Windows installer + HS2 plugin + Blender add-ons + `.unitypackage`) or the standalone `HS2_Character_Importer.unitypackage` from [Releases](../../releases).
- **Windows Installer**: Extract and run `Installer.bat`, select your **Honey Select 2** and **`blender.exe`** paths; the installer verifies **BepInEx 5.x x64** (min `5.4.21.0`, with 1-click download & install of `5.4.23.2` if missing/outdated), deploys `HS22Blender.dll`, and installs + enables both Blender add-ons automatically.
- **Build Release Locally**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File release\build_release.ps1 -Version "1.3.0"
  ```
- **Optional — Install `uLipSync` (MIT)** in Unity (`Window > Package Manager > + > Add package from git URL…` or `Packages/manifest.json`):
  ```json
  "com.hecomi.ulipsync": "https://github.com/hecomi/uLipSync.git#upm",
  "com.unity.burst": "1.8.18",
  "com.unity.mathematics": "1.3.2",
  "com.unity.timeline": "1.8.7"
  ```
- **Further Documentation**:
  - Original HS2 → Blender Illustrated Guide (Chinese): [使用说明.md](使用说明.md)
  - Unity Importer Guide (FR): [unity/README.md](unity/README.md)
  - Blender → Unity Exporter Guide (FR): [unity_export/README.md](unity_export/README.md)

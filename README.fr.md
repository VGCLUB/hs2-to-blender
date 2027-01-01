# HS22Blender v1.3 — Honey Select 2 (HS2 / StudioNEOV2) → Blender 5.x → Unity 6 (URP / VR)

> **Langues :** [中文](README.md) | **Français** | [English](README.en.md)

Pipeline complet, gratuit et open-source (fork enrichi de [VGCLUB/hs2-to-blender](https://github.com/VGCLUB/hs2-to-blender) v1.2, sans activation ni dépendance obligatoire), regroupant le **plugin BepInEx 5 pour HS2 / StudioNEOV2** (`hs2_plugin/HS22Blender.cs`), l'**add-on Blender 5.x d'import et danse VMD** (`blender_addon/hs2_to_blender_importer/`), l'**add-on Blender d'export Unity** (`blender_addon/hs2_to_unity_exporter/`) et le **package Unity 6 URP/VR** (`HS2_Character_Importer.unitypackage`).

---

### HS2 → Blender 5.x (Import haute précision — fonctionnalités v1.2 conservées + correctifs v1.3)
- **Morphs du visage, proportions ABMX et poids du squelette** : exporte le corps, la tête, les cheveux, les vêtements et les accessoires sur un squelette unifié avec les poids de skinning et la pose courante, en conservant 1:1 les proportions du visage et les échelles d'os ABMX (échelle par défaut `0.1` décimètre → mètre).
- **BlendShapes faciaux et synchronisation des cils** : importe automatiquement tous les BlendShapes (clignement, bouche, sourcils, expressions) avec leurs poids actuels, et crée des drivers Blender liant `o_eyelashes` et `o_namida` à `o_head`.
- **Vêtements, cheveux, accessoires et textures runtime** : capture automatiquement les `RenderTexture` synthétisées en jeu (peau, maquillage, tatouages, vêtements), décode les normal maps Unity DXT5nm en OpenGL PNG standard et masque automatiquement les meshes `ShadowsOnly`.
- **Rendu réaliste de la peau et colorimétrie** : active `Khronos PBR Neutral` par défaut, intègre le Subsurface Scattering (SSS) et la compensation de teint de peau, un éclairage studio 1-clic et l'optimisation des rebonds transparents Cycles.
- **Améliorations v1.3** : correction du mapping UV `_Texture3UV` et de la transparence linéaire des sourcils (`AIT/Skin True Face`), reconstruction multicouche fidèle des yeux (`AIT/Eye Translucency` : sclère, iris, pupille, occlusion, reflets) et prise en compte de `_Color.a` sur les cils (`AIT/eyelashes`).

### Moteur intégré de danse VMD, expressions, caméra et musique (v1.2)
- **Chargement VMD compatible HS2 (`VMDPlayPlugin`) et MMD** : charge directement les fichiers `.vmd` (mouvement + expressions + lip-sync) et les caméras VMD sans aucun plugin MMD externe.
- **Compensation A-Pose, IK pieds et éclairage de scène** : inclut la compensation A-Pose standard, l'IK pieds/orteils avec anti-flexion inverse des genoux, l'adoucissement/normalisation des expressions faciales, la lecture synchronisée de pistes `.mp3`/`.wav` et la mise en place d'un éclairage de salle de danse en 1 clic.

---

### Blender → Unity 6 (URP / VR — nouveautés v1.3)
- **Sourcils sur calque/texture séparé UV2 (`HS2/FaceLit`)** : shader URP Lit compatible VR (Single-Pass Instanced) projetant le masque `1024×1024` sans perte `BM_o_head_eyebrows.png` sur `UVMap_2` avec les 5 réglages de l'éditeur HS2 (`_Texture3UV`, `_Texture3Rotator`, `_Color3`), ajustables en direct dans l'Inspector Unity sans re-baker.
- **Cils haute résolution natifs (`o_eyelashes`)** : composés directement à pleine résolution (`2048×1024`, non compressé, aniso 8) depuis le canal Rouge HS2 (remplace l'ancien bake Cycles 512 px), rendus en **Transparent (Alpha Blend)** (`smoothness = 0.07`).
- **BlendShapes faciaux & Lip-Sync temps réel (`uLipSync` MIT)** : exporte ~150 BlendShapes faciaux (`o_head`, `o_tooth`, `o_tang`, `o_eyelashes`). `HS2LipSyncController` pilote les voyelles `A / I / U / E / O`, la synchro dents/langue et le clignement naturel des yeux via **uLipSync** (MIT), avec repli FFT autonome sur `AudioSource` si uLipSync n'est pas installé.
- **Nettoyage automatique des os inutilisés** : supprime à l'export FBX tous les os sans poids (jupes longues sur mini-jupe, vêtements/accessoires non portés, dummies HS2) tout en protégeant 100 % des 54 os Humanoid Unity + 1 os pointe par chaîne tissu/cheveux pour Magica Cloth 2 (~440 os retirés par personnage, FBX ~35 % plus léger, zéro sphère flottante).
- **`.unitypackage` 100 % autonome (zéro dépendance dure)** : Magica Cloth 2, FinalIK et uLipSync sont détectés dynamiquement par réflexion — le package compile sans aucune erreur sur un projet Unity URP vierge et active automatiquement chaque intégration présente.

---

### Téléchargement, build & installation
- **Télécharger une release** : rendez-vous dans [Releases](../../releases) pour télécharger `HS2_to_Unity_Release_v1.3.0.zip` (installateur Windows + plugin HS2 + add-ons Blender + `.unitypackage`) ou directement `HS2_Character_Importer.unitypackage`.
- **Installateur Windows** : décompressez et lancez `Installer.bat`, indiquez les dossiers **Honey Select 2** et **`blender.exe`** ; l'installateur vérifie **BepInEx 5.x x64** (min `5.4.21.0`, avec installation automatique de la `5.4.23.2` si absent/obsolète), déploie `HS22Blender.dll` puis installe et active automatiquement les deux add-ons dans Blender.
- **Générer la release localement** :
  ```powershell
  powershell -ExecutionPolicy Bypass -File release\build_release.ps1 -Version "1.3.0"
  ```
- **Optionnel — installer `uLipSync` (MIT)** dans Unity (`Window > Package Manager > + > Add package from git URL…` ou `Packages/manifest.json`) :
  ```json
  "com.hecomi.ulipsync": "https://github.com/hecomi/uLipSync.git#upm",
  "com.unity.burst": "1.8.18",
  "com.unity.mathematics": "1.3.2",
  "com.unity.timeline": "1.8.7"
  ```
- **Documentation détaillée** :
  - Guide illustré HS2 → Blender d'origine (chinois) : [使用说明.md](使用说明.md)
  - Documentation Unity (import, shader, lip-sync, Magica Cloth 2) : [unity/README.md](unity/README.md)
  - Documentation export Blender → Unity : [unity_export/README.md](unity_export/README.md)

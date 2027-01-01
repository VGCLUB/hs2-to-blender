# Unity — importeur de personnages HS2 (URP / VR)

Outil Editor Unity pour importer un personnage HS2 (PNJ animé ou statique), avec menus :
- **`GameObject > HS2 > Importer un personnage…`** (ou `Component > HS2 > Importer un personnage…`)
- **`GameObject > HS2 > Configurer uLipSync sur la sélection`**
- **`GameObject > HS2 > Vérifier les optimisations VR`** (et « Vérifier + corriger les optimisations VR »)
- **`GameObject > HS2 > Vérifier les optimisations VR (sélection)`** (et « Vérifier + corriger les optimisations VR (sélection) ») — cible uniquement le personnage sélectionné (instance de scène ou prefab).
- **`Tools > HS2 > Configurer Magica Cloth 2 (Cheveux + Jupe)`**

## Fichiers du package (`HS2_Character_Importer.unitypackage`)

Le `.unitypackage` généré par `release/build_release.ps1` est **100 % autonome** (aucune dépendance de compilation dure) :
- `Editor/HS2CharacterImporter.cs` — fenêtre d'import, cuisson/export Blender en arrière-plan, Avatar Humanoid + T-pose, matériaux URP.
- `Editor/HS2MagicaClothSetup.cs` — configuration automatique Magica Cloth 2 (détecté par réflexion ; ignoré proprement si absent).
- `Editor/HS2LipSyncSetup.cs` — configuration automatique `AudioSource` + `uLipSync` + `HS2LipSyncController`.
- `Editor/HS2VRVerify.cs` — vérification des optimisations VR v1.3.5 (culling Animator, ombres, `maxTextureSize`, distance lip-sync, culling Magica Cloth 2) sur les instances de scène et les prefabs `*_NPC_Rigged.prefab` ; le mode « Vérifier + corriger » sauvegarde les prefabs, marque la scène dirty et revérifie.
- `Shaders/HS2FaceLit.shader` — shader URP Lit compatible VR (Single-Pass Instanced) avec calque sourcils séparé sur `UV2`.
- `Runtime/HS2LipSyncController.cs` — lip-sync `A / I / U / E / O` + synchro dents/langue + clignement naturel (pilote `uLipSync` par réflexion, avec repli FFT autonome sur `AudioSource`).
- `Runtime/HS2DialogueTestPlayer.cs` — lecteur de test de répliques audio en boucle.
- `Scripts/blender_export_to_unity.py` & `Scripts/blender_export_rigged_to_unity.py` — scripts Blender embarqués et auto-détectés par l'importeur.

*(Copie de référence spécifique au projet `Hatano_Miwa_VR` hors package : `Runtime/HatanoMiwaLookAt.cs`, nécessitant FinalIK.)*

## Prérequis & intégrations optionnelles

- **Requis** : Unity 6 + **URP** (`Universal Render Pipeline/Lit`) + Blender 5.x avec l'add-on `HS2 to Blender Importer` activé (installé via `Installer.bat`).
- **Optionnel — Lip-Sync haute précision (`uLipSync`, licence MIT)** : ajouter via *Package Manager > Add package from git URL* :
  - `https://github.com/hecomi/uLipSync.git#upm`
  - Dépendances Unity à vérifier dans `Packages/manifest.json` : `com.unity.burst`, `com.unity.mathematics`, `com.unity.timeline`.
  - *Sans `uLipSync`, `HS2LipSyncController` fonctionne quand même en mode repli FFT sur `AudioSource`.*
- **Optionnel — Magica Cloth 2** : si présent dans le projet, configure automatiquement `MC2_Hair_Back`, `MC2_Hair_Front`, `MC2_Skirt` et les colliders capsules du corps.
- **Optionnel — FinalIK** : si présent dans le projet, configure `LookAtIK` (+ `HatanoMiwaLookAt` s'il est présent).

## Fonctionnalités clés de l'import

1. **Sourcils sur calque séparé UV2 (`HS2/FaceLit`)** :
   - `BM_o_head.png` ne contient que la peau/maquillage (`UV0`).
   - `BM_o_head_eyebrows.png` (`1024×1024`, linéaire, non compressé) est projeté sur `UV2` avec les 5 réglages de l'éditeur HS2 (`_EyebrowUV`, `_EyebrowRotation`, `_EyebrowColor`).
   - Ajustable en direct dans l'Inspector de `MAT_o_head` (`_EyebrowStrength`, `_EyebrowMultiply`, `_EyebrowContrast`, `_EyebrowThinY`).
2. **Cils natifs haute résolution (`o_eyelashes`)** :
   - Composés directement à résolution native (`2048×1024`, non compressé, aniso 8) sans bake Cycles `512×512`.
   - Rendus en **Transparent (Alpha Blend)** (`ZWrite = 0`, `renderQueue = Transparent + 2`, `smoothness = 0.07`, opacité dérivée de `_Color.a`).
3. **BlendShapes faciaux & Lip-Sync** :
   - `importBlendShapes = true` sur le FBX riggé (~150 BlendShapes sur `o_head`, `o_tooth`, `o_tang`, `o_eyelashes`).
   - `HS2LipSyncController` mappe automatiquement `A/I/U/E/O` (`k18_a`…`k22_o`), dents (`k01_open0`/`k02_open1`), langue (`k02_open1`) et clignement (`e01_close` synchronisé tête + cils).
4. **Nettoyage automatique des os inutilisés (coché par défaut)** :
   - Supprime à l'export tous les os sans poids (jupes longues sur mini-jupe, vêtements/accessoires non portés, dummies HS2) tout en protégeant les 54 os Humanoid + 1 os pointe par chaîne tissu/cheveux pour Magica Cloth 2 (~440 os retirés, FBX ~35 % plus léger, zéro particule flottante).
5. **Larmes `o_namida`** : désactivées par défaut sur le Renderer dans le prefab (réactivables en 1 clic dans la Hierarchy).

## Options de la fenêtre d'import

| Option | Rôle |
|---|---|
| `Dossier unity_export` | Dossier produit par l'add-on Blender ou dossier contenant `manifest.json` (cuisson auto). |
| `Type d'import` | `Auto`, `Animé` (Humanoid + T-pose + Idle + Lip-Sync) ou `Statique`. |
| `Configurer Magica Cloth 2 automatiquement` | Crée colliders + BoneCloth cheveux/jupe si Magica Cloth 2 est installé. |
| `Nettoyer tous les os inutilisés à l'export` | Élagage automatique des os de vêtements/jupes sans poids (défaut : coché). |
| `Désactiver les larmes (o_namida)` | Désactive le Renderer `o_namida` dans le prefab (défaut : coché). |
| `Cuire / Générer automatiquement (Blender)` | Lance `blender.exe --background` automatiquement si le bake ou le FBX riggé manque. |

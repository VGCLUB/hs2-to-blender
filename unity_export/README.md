# HS2 → Unity : script et add-on Blender

## Add-on Blender (recommandé)

Add-on installé et activé dans Blender 5.3.1 : **HS2 to Unity Exporter (HS22Blender) v1.0.0**.

- Panneau : `3D Viewport > N > HS2 Unity`
- Menu : `File > Export > HS2 to Unity (FBX + textures cuites)`

Dans le panneau :

1. `Dossier de sortie` : vide = `<dossier du manifest>/unity_export`.
2. `Nom technique (optionnel)` : vide = nom du personnage.
3. `Inclure o_namida (masque larmes)` : coché par défaut. Décoché, le masque `o_namida` est
   exclu du FBX, n'est pas cuit et n'apparaît pas dans `mapping.json`.
4. Cliquer sur **Choisir manifest et exporter**, puis sélectionner le `manifest.json`
   produit par HS22Blender (par exemple `E:\mega\hs2\UserData\HS22Blender\Hatano Miwa_20261228_110756\manifest.json`).

L'opérateur lance une instance `blender --background` séparée : **la scène ouverte dans Blender
n'est ni vidée ni modifiée**. Le bake prend une douzaine de secondes.

Si Blender était déjà ouvert au moment de l'installation de l'add-on, le relancer pour que
le panneau apparaisse.

### Sorties

```
<sortie>/
  <Nom>_Static.fbx       19 meshes statiques (18 sans o_namida), pieds à Z=0 (→ Y=0 dans Unity), échelle mètres
  baked_albedo/BM_*.png  couleur cuite par objet, alpha conservé (19 PNG, ou 18 sans o_namida)
  mapping.json           objets, matériaux, textures, tailles, bornes, décalage de sol, o_namida_included
  export.log             journal de cuisson/export
  blender_export_console.log
```

Fichiers de l'add-on : [hs2_to_unity_exporter](<../blender_addon/hs2_to_unity_exporter>)
(`__init__.py` = panneau/opérateur, `export_core.py` = cœur d'export).

## Variante ligne de commande (hors add-on)

```powershell
& 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe' --background `
  --python 'D:\sources\repos\hs2-to-blender\unity_export\blender_export_to_unity.py' -- `
  --manifest 'E:\mega\hs2\UserData\HS22Blender\Hatano Miwa_20261228_110756\manifest.json' `
  --out 'D:\sources\repos\hs2-to-blender\live_exports\unity_export'
```

Options : `--manifest` (obligatoire), `--out` (défaut : `<dossier du manifest>/unity_export`),
`--name` (nom forcé du FBX), `--exclude-namida` (retire le masque `o_namida` du FBX, du bake et
de `mapping.json` ; sans cette option il est inclus comme avant).

## Ce que fait le script côté Blender

1. Importe le manifest HS2 en mode `STATIC_SNAPSHOT` (avec l'add-on HS2 to Blender Importer).
   Avec `--exclude-namida`, l'objet `o_namida` est retiré de la liste avant le bake et l'export.
2. Cuît la couleur diffuse de chaque matériau dans un PNG par objet via Cycles
   (2048 px tête/corps, 1024 cheveux/vêtements, 512/256 petits éléments). L'alpha est conservé.
3. Décale les pieds à Z=0 (le snapshot posé est à Z ≈ +0,1488 m).
4. Exporte un FBX statique : aucune armature, aucune shape key, aucune animation.
5. Écrit `mapping.json` avec la correspondance objet → matériau → texture.

Prérequis : Blender 5.3 avec **HS2 to Blender Importer** activé (version en place avec le
correctif du masque de sourcils en canal bleu).

## Côté Unity

Le script C# qui a construit le projet VR OpenXR est
[BuildHatanoScene.cs](<D:\UnityProjects\Hatano_Miwa_VR\AgentScripts\BuildHatanoScene.cs>).
Il est propre au projet `Hatano_Miwa_VR` : il lit les fichiers dans
`Assets/Hatano_Miwa/Models` et `Assets/Hatano_Miwa/Textures`, crée les 19 matériaux URP/Lit,
le prefab `Hatano_Miwa_NPC`, la scène `Hatano_Miwa_VR.unity`, les lumières et le rig
`XR_OPENXR_PLAYER`. Il se lance par `unity command script run` (voir le README du projet).
Le script Blender ne configure pas Unity à lui seul : il produit les fichiers d'entrée.

Points matériaux importants côté Unity : alpha clip pour la majorité des matières, alpha
blend pour `o_eyeshadow`, `o_namida` et `o_bra_a`, deux faces (`_Cull = 0`), et ne pas
retourner les textures (l'orientation UV du FBX est correcte telle quelle).

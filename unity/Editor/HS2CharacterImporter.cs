// HS2 Unity — importeur de personnages HS2 (PNJ animé ou statique)
// Source : D:\sources\repos\hs2-to-blender\unity\Editor\HS2CharacterImporter.cs
// Installation : copier ce fichier dans Assets/Editor/HS2CharacterImporter/ du projet Unity.
// Menu : GameObject > HS2 > Importer un personnage…   (ou Component > HS2 > …)
//
// Il ne remplace pas l'export Blender : il consomme un dossier unity_export
// (baked_albedo + mapping.json, produit par l'add-on HS2 to Unity Exporter) et,
// pour un PNJ animé, un FBX riggé produit par unity_export/blender_export_rigged_to_unity.py.
// Il crée les textures importées, les matériaux URP/Lit, l'Avatar Humanoid + T-pose,
// le contrôleur Idle, le LookAtIK + HatanoMiwaLookAt, le prefab et l'instance de scène.

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace HS2Unity
{
    public enum HS2ImportMode
    {
        Auto = 0,
        Anime = 1,
        Statique = 2
    }

    [Serializable]
    public class HS2ImportRequest
    {
        public string exportFolder = "";
        public string riggedFbxPath = "";
        public string characterName = "";
        public string targetFolder = "";
        public HS2ImportMode mode = HS2ImportMode.Auto;
        public bool addIdleLookAt = true;
        public bool autoBakeFromManifest = true;
        public bool autoGenerateRigged = true;
        public bool configureMagicaCloth = true;
        public bool disableNamida = true;
        public bool pruneUnusedSkirtBones = true;
        public string blenderExePath = "";
        public string staticExporterScript = "";
        public string riggedExporterScript = "";
        public bool addToScene = true;
        public Vector3 scenePosition = Vector3.zero;
        public float sceneRotationY = 180f;
        public Transform parent;
        public bool saveScene = true;
    }

    public class HS2ImportResult
    {
        public bool success;
        public string message = "";
        public string targetFolder = "";
        public string prefabPath = "";
        public string mode = "";
        public string sceneObjectName = "";
        public int textures;
        public int materials;
        public int renderers;
        public int skinnedRenderers;
        public bool avatarValid;
        public bool avatarHuman;
        public string avatarName = "";
        public string headBone = "";
        public string leftEyeBone = "";
        public string rightEyeBone = "";
        public bool controllerCreated;
        public bool lookAtConfigured;
        public int namidaDisabled;
        public readonly List<string> warnings = new List<string>();
        public readonly List<string> steps = new List<string>();
    }

    /// <summary>Implémentation de l'import. Séparée de la fenêtre pour pouvoir être appelée par un autre script.</summary>
    public static class HS2CharacterImporter
    {
        const string IdleClipName = "KA_Idle01_breathing";
        const string LookTypeName = "HatanoMiwaVR.HatanoMiwaLookAt";

        // ---------- points d'entrée utilitaires (fenêtre) ----------

        public static string SanitizeName(string s)
        {
            if (string.IsNullOrWhiteSpace(s)) return "";
            var chars = s.Trim().Select(c => (char.IsLetterOrDigit(c) || c == '_' || c == '-') ? c : '_').ToArray();
            return new string(chars).Trim('_');
        }

        public static string ReadCharacterName(string exportFolder)
        {
            try
            {
                string f = Path.Combine(exportFolder, "mapping.json");
                if (!File.Exists(f)) f = Path.Combine(exportFolder, "unity_export", "mapping.json");
                if (File.Exists(f))
                {
                    var h = JsonUtility.FromJson<MappingHeader>(File.ReadAllText(f));
                    if (h != null && !string.IsNullOrWhiteSpace(h.character)) return h.character;
                }
            }
            catch { }
            try
            {
                string mf = Path.Combine(exportFolder, "manifest.json");
                if (File.Exists(mf))
                {
                    var mh = JsonUtility.FromJson<ManifestHeader>(File.ReadAllText(mf));
                    if (mh != null && !string.IsNullOrWhiteSpace(mh.character_name)) return mh.character_name;
                }
            }
            catch { }
            try
            {
                var staticFbx = Directory.GetFiles(exportFolder, "*_Static.fbx").FirstOrDefault();
                if (staticFbx != null)
                {
                    string n = Path.GetFileNameWithoutExtension(staticFbx);
                    return n.EndsWith("_Static", StringComparison.OrdinalIgnoreCase) ? n.Substring(0, n.Length - 7) : n;
                }
            }
            catch { }
            return "";
        }

        public static string FindStaticFbx(string exportFolder)
        {
            try
            {
                string f = Path.Combine(exportFolder, "mapping.json");
                if (File.Exists(f))
                {
                    var h = JsonUtility.FromJson<MappingHeader>(File.ReadAllText(f));
                    if (h != null && !string.IsNullOrEmpty(h.fbx))
                    {
                        string p = Path.Combine(exportFolder, h.fbx);
                        if (File.Exists(p)) return p;
                    }
                }
                return Directory.GetFiles(exportFolder, "*_Static.fbx").Concat(Directory.GetFiles(exportFolder, "*.fbx").Where(x => !x.EndsWith("_Rigged.fbx", StringComparison.OrdinalIgnoreCase))).FirstOrDefault();
            }
            catch { return null; }
        }

        public static string FindRiggedCandidate(string exportFolder)
        {
            if (string.IsNullOrWhiteSpace(exportFolder)) return null;
            try
            {
                var dirs = new List<string> { exportFolder };
                var parent = Directory.GetParent(exportFolder);
                if (parent != null)
                {
                    dirs.Add(parent.FullName);
                    dirs.Add(Path.Combine(parent.FullName, "rigged"));
                    dirs.Add(Path.Combine(parent.FullName, "models"));
                }
                foreach (var d in dirs)
                {
                    if (!Directory.Exists(d)) continue;
                    var f = Directory.GetFiles(d, "*_Rigged.fbx").FirstOrDefault();
                    if (f != null) return f;
                }
            }
            catch { }
            return null;
        }

        /// <summary>Retrouve le manifest.json HS2 : dans le dossier directement, sinon source_manifest de mapping.json, sinon ../manifest.json.</summary>
        public static string FindManifest(string exportFolder)
        {
            if (string.IsNullOrWhiteSpace(exportFolder)) return null;
            try
            {
                string direct = Path.Combine(exportFolder, "manifest.json");
                if (File.Exists(direct)) return direct;
                string mapping = Path.Combine(exportFolder, "mapping.json");
                if (File.Exists(mapping))
                {
                    var h = JsonUtility.FromJson<MappingHeader>(File.ReadAllText(mapping));
                    if (h != null && !string.IsNullOrWhiteSpace(h.source_manifest) && File.Exists(h.source_manifest)) return h.source_manifest;
                }
                var parent = Directory.GetParent(exportFolder);
                if (parent != null)
                {
                    string m = Path.Combine(parent.FullName, "manifest.json");
                    if (File.Exists(m)) return m;
                }
            }
            catch { }
            return null;
        }

        // ---------- import ----------

        public static HS2ImportResult Import(HS2ImportRequest req)
        {
            var res = new HS2ImportResult();
            try
            {
                var swTotal = System.Diagnostics.Stopwatch.StartNew();
                var swStep = System.Diagnostics.Stopwatch.StartNew();
                if (EditorApplication.isPlayingOrWillChangePlaymode)
                    throw new Exception("Quitter le mode Play avant d'importer un personnage.");
                if (string.IsNullOrWhiteSpace(req.exportFolder) || !Directory.Exists(req.exportFolder))
                    throw new Exception("Dossier d'export introuvable : " + req.exportFolder);
                if (!req.exportFolder.Contains("unity_export")) { /* toléré : dossier baked_albedo direct */ }

                string exportFolder = Path.GetFullPath(req.exportFolder);
                // Si l'utilisateur a choisi directement un dossier brut HS2 (contenant manifest.json),
                // basculer vers <dossier>/unity_export et lancer la cuisson Blender --background si besoin.
                string directManifest = Path.Combine(exportFolder, "manifest.json");
                string bakedDir = ResolveBakedDir(exportFolder);
                if (string.IsNullOrWhiteSpace(bakedDir) && File.Exists(directManifest))
                {
                    string unityOut = Path.Combine(exportFolder, "unity_export");
                    string subBaked = ResolveBakedDir(unityOut);
                    if (!string.IsNullOrWhiteSpace(subBaked) && Directory.GetFiles(subBaked, "*.png").Length > 0)
                    {
                        exportFolder = unityOut;
                        bakedDir = subBaked;
                    }
                    else if (req.autoBakeFromManifest)
                    {
                        var swBake = System.Diagnostics.Stopwatch.StartNew();
                        exportFolder = GenerateStaticBake(directManifest, unityOut, req, res);
                        bakedDir = ResolveBakedDir(exportFolder);
                        res.steps.Add("Textures cuites par Blender --background (" + swBake.Elapsed.TotalSeconds.ToString("F1") + " s)");
                    }
                }
                if (string.IsNullOrWhiteSpace(bakedDir) || !Directory.Exists(bakedDir))
                    throw new Exception("Dossier baked_albedo (ou PNG cuits) introuvable dans : " + exportFolder + "\nActive 'Cuire automatiquement depuis manifest.json (Blender)' ou choisis un dossier unity_export.");
                var pngs = Directory.GetFiles(bakedDir, "*.png");
                if (pngs.Length == 0) throw new Exception("Aucun PNG cuit dans : " + bakedDir);

                string characterName = SanitizeName(req.characterName);
                if (string.IsNullOrEmpty(characterName)) characterName = SanitizeName(ReadCharacterName(exportFolder));
                if (string.IsNullOrEmpty(characterName)) characterName = "HS2_Character";
                req.characterName = characterName;

                string target = (req.targetFolder ?? "").Replace('\\', '/').TrimEnd('/');
                if (string.IsNullOrEmpty(target)) target = "Assets/" + characterName;
                if (!target.StartsWith("Assets/")) throw new Exception("Le dossier cible doit être sous Assets/ : " + target);

            string riggedPath = null;
            if (!string.IsNullOrWhiteSpace(req.riggedFbxPath) && File.Exists(req.riggedFbxPath)) riggedPath = Path.GetFullPath(req.riggedFbxPath);
            if (riggedPath == null) riggedPath = FindRiggedCandidate(exportFolder);

            // Pas de FBX riggé fourni : en import animé/auto, on le génère depuis manifest.json via Blender.
            // C'est ce qui manquait quand seul le dossier unity_export de l'add-on statique était fourni.
            if (riggedPath == null && req.mode != HS2ImportMode.Statique && req.autoGenerateRigged)
            {
                string manifest = FindManifest(exportFolder);
                if (!string.IsNullOrEmpty(manifest))
                {
                    var swGen = System.Diagnostics.Stopwatch.StartNew();
                    riggedPath = GenerateRiggedFbx(manifest, characterName, req, res);
                    res.steps.Add("FBX riggé généré par Blender depuis manifest.json (" + swGen.Elapsed.TotalSeconds.ToString("F1") + " s)");
                }
            }
            bool hasRigged = riggedPath != null;
            if (req.mode == HS2ImportMode.Anime && !hasRigged)
                throw new Exception("Mode animé : choisis un FBX riggé (produit par blender_export_rigged_to_unity.py).");
            if (req.mode == HS2ImportMode.Auto && !hasRigged && req.addIdleLookAt)
                throw new Exception("Import animé demandé (Idle + LookAt coché) mais aucun FBX riggé n'a pu être trouvé ou généré. Vérifie le dossier unity_export / manifest.json / Blender, ou choisis le mode Statique.");
            bool animate = req.mode == HS2ImportMode.Anime || (req.mode == HS2ImportMode.Auto && hasRigged);

                res.targetFolder = target;
                res.mode = animate ? "animé" : "statique";
                AssetDatabase.Refresh();

                string modelsDir = target + "/Models";
                string texturesDir = target + "/Textures";
                string materialsDir = target + "/Materials";
                string animationsDir = target + "/Animations";
                string prefabsDir = target + "/Prefabs";
                string docsDir = target + "/Docs";
                EnsureFolder(target);
                EnsureFolder(modelsDir);
                EnsureFolder(texturesDir);
                EnsureFolder(materialsDir);
                EnsureFolder(prefabsDir);
                if (animate) EnsureFolder(animationsDir);
                EnsureFolder(docsDir);

                CopyDocs(exportFolder, docsDir);
                var mapping = ReadMappingHeader(exportFolder);

                // ---- 1. Textures ----
                Dictionary<string, string> texPathBySlug;
                HashSet<string> opaqueSlugs;
                res.textures = ImportTextures(bakedDir, texturesDir, target, out texPathBySlug, out opaqueSlugs, res.warnings);
                res.steps.Add("Textures importées : " + res.textures + " (" + swStep.Elapsed.TotalSeconds.ToString("F1") + " s)");
                swStep.Restart();

                // ---- 2. FBX ----
                string fbxAssetPath;
                if (animate)
                {
                    string dest = modelsDir + "/" + characterName + "_Rigged.fbx";
                    CopyFileToAsset(riggedPath, dest);
                    fbxAssetPath = dest;
                    AssetDatabase.ImportAsset(fbxAssetPath, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
                    res.steps.Add("FBX riggé copié : " + dest);
                    ConfigureHumanoid(fbxAssetPath, res);
                    res.steps.Add("Avatar Humanoid + T-pose : " + (res.avatarValid && res.avatarHuman ? "OK (" + res.avatarName + ")" : "ÉCHEC") + " (" + swStep.Elapsed.TotalSeconds.ToString("F1") + " s)");
                    swStep.Restart();
                    if (!res.avatarValid || !res.avatarHuman)
                        throw new Exception("Avatar Humanoid invalide après configuration. Voir la console.");
                }
                else
                {
                    string srcStatic = FindStaticFbx(exportFolder);
                    if (srcStatic == null) throw new Exception("Aucun FBX statique (*_Static.fbx) dans : " + exportFolder);
                    string dest = modelsDir + "/" + characterName + "_Static.fbx";
                    CopyFileToAsset(srcStatic, dest);
                    fbxAssetPath = dest;
                    AssetDatabase.ImportAsset(fbxAssetPath, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
                    res.steps.Add("FBX statique copié : " + dest);
                }

                // ---- 3. Contrôleur Idle ----
                string controllerAssetPath = null;
                AnimationClip idleClip = null;
                if (animate && req.addIdleLookAt)
                {
                    idleClip = FindIdleClip();
                    if (idleClip == null)
                    {
                        res.warnings.Add("Clip " + IdleClipName + " introuvable : pas d'Idle créé. Vérifie que le pack d'animations KAWAII est importé.");
                    }
                    else
                    {
                        controllerAssetPath = CreateIdleController(animationsDir, characterName, idleClip);
                        res.controllerCreated = controllerAssetPath != null;
                        res.steps.Add("Contrôleur Idle : " + (controllerAssetPath ?? "non créé") + " (" + swStep.Elapsed.TotalSeconds.ToString("F1") + " s)");
                        swStep.Restart();
                    }
                }

                // ---- 4. Prefab + matériaux ----
                var fbxRoot = AssetDatabase.LoadAssetAtPath<GameObject>(fbxAssetPath);
                if (fbxRoot == null) throw new Exception("FBX introuvable après import : " + fbxAssetPath);
                string prefabAssetPath = prefabsDir + "/" + characterName + (animate ? "_NPC_Rigged.prefab" : "_NPC_Static.prefab");
                var settings = new PrefabBuildSettings
                {
                    animate = animate,
                    addIdleLookAt = req.addIdleLookAt,
                    controllerAssetPath = controllerAssetPath,
                    characterName = characterName,
                    prefabAssetPath = prefabAssetPath,
                    materialsDir = materialsDir,
                    disableNamida = req.disableNamida,
                    eyebrow = mapping != null ? mapping.eyebrow : null,
                    eyelash = mapping != null ? mapping.eyelash : null,
                };
                BuildPrefab(fbxRoot, prefabAssetPath, texturesDir, texPathBySlug, opaqueSlugs, settings, res);
                AssetDatabase.SaveAssets();
                res.prefabPath = prefabAssetPath;
                res.steps.Add("Prefab + matériaux : " + swStep.Elapsed.TotalSeconds.ToString("F1") + " s");
                swStep.Restart();

                // ---- 5. Ajout à la scène ----
                if (req.addToScene)
                {
                    var prefabAsset = AssetDatabase.LoadAssetAtPath<GameObject>(prefabAssetPath);
                    if (prefabAsset == null) throw new Exception("Prefab introuvable après création : " + prefabAssetPath);
                    var scene = SceneManager.GetActiveScene();
                    string objName = "HS2_" + characterName;
                    var old = req.parent != null ? req.parent.Find(objName)?.gameObject : scene.GetRootGameObjects().FirstOrDefault(g => g.name == objName);
                    if (old != null) Object.DestroyImmediate(old);
                    var npc = PrefabUtility.InstantiatePrefab(prefabAsset) as GameObject;
                    npc.name = objName;
                    if (req.parent != null)
                    {
                        npc.transform.SetParent(req.parent, false);
                        npc.transform.localPosition = req.scenePosition;
                        npc.transform.localRotation = Quaternion.Euler(0f, req.sceneRotationY, 0f);
                    }
                    else
                    {
                        npc.transform.position = req.scenePosition;
                        npc.transform.rotation = Quaternion.Euler(0f, req.sceneRotationY, 0f);
                    }
                    npc.transform.localScale = Vector3.one;
                    res.sceneObjectName = objName;
                    if (animate && req.configureMagicaCloth)
                    {
                        try
                        {
                            var mcSetupType = AppDomain.CurrentDomain.GetAssemblies()
                                .Select(a => a.GetType("HS2Importer.HS2MagicaClothSetup", false))
                                .FirstOrDefault(t => t != null);
                            if (mcSetupType != null)
                            {
                                var m = mcSetupType.GetMethod("ApplyToCharacter", System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Static);
                                if (m != null)
                                {
                                    string mcReport = m.Invoke(null, new object[] { npc, true }) as string;
                                    if (!string.IsNullOrEmpty(mcReport))
                                        res.steps.Add("Magica Cloth 2 : " + mcReport.Replace("\n", " | "));
                                }
                            }
                        }
                        catch (Exception mcEx)
                        {
                            res.warnings.Add("Magica Cloth 2 non appliqué : " + mcEx.Message);
                        }
                    }
                    EditorSceneManager.MarkSceneDirty(scene);
                    if (req.saveScene && !string.IsNullOrEmpty(scene.path))
                    {
                        EditorSceneManager.SaveScene(scene);
                        res.steps.Add("Scène sauvegardée : " + scene.path);
                    }
                    else
                    {
                        res.steps.Add("Objet ajouté à la scène " + scene.name + " (pense à Ctrl+S).");
                    }
                    Selection.activeGameObject = npc;
                    SceneView.RepaintAll();
                }

                res.success = true;
                res.steps.Add("Durée totale : " + swTotal.Elapsed.TotalSeconds.ToString("F1") + " s");
                res.message = "Import " + res.mode + " terminé : " + characterName + " — " + res.textures + " textures, "
                    + res.materials + " matériaux, " + res.renderers + " renderers"
                    + (animate ? ", Avatar " + (res.avatarValid && res.avatarHuman ? "Humanoid OK" : "INVALIDE") : "")
                    + (res.controllerCreated ? ", Idle OK" : "") + (res.lookAtConfigured ? ", LookAtIK OK" : "")
                    + (res.namidaDisabled > 0 ? ", o_namida désactivé" : "")
                    + (res.sceneObjectName != "" ? ", scène : " + res.sceneObjectName : "") + ".";
                Debug.Log("[HS2Import] " + res.message);
            }
            catch (Exception e)
            {
                res.success = false;
                res.message = e.Message;
                Debug.LogException(e);
            }
            return res;
        }

        // ---------- résolution des entrées ----------

        [Serializable]
        class EyebrowMapping
        {
            public string texture;
            public float[] color;
            public float[] uv;
            public float rotation;
            public float[] pivot;
        }

        [Serializable]
        class EyelashMapping
        {
            public string texture;
            public float[] color;
            public float alpha;
            public bool native;
        }

        [Serializable]
        class MappingHeader
        {
            public string character;
            public string fbx;
            public string source_manifest;
            public EyebrowMapping eyebrow;
            public EyelashMapping eyelash;
        }

        static MappingHeader ReadMappingHeader(string exportFolder)
        {
            try
            {
                string mapPath = Path.Combine(exportFolder, "mapping.json");
                if (File.Exists(mapPath))
                    return JsonUtility.FromJson<MappingHeader>(File.ReadAllText(mapPath));
            }
            catch { }
            return null;
        }

        [Serializable]
        class ManifestHeader
        {
            public string character_name;
        }

        static string ResolveBlenderExe(HS2ImportRequest req)
        {
            if (!string.IsNullOrWhiteSpace(req.blenderExePath) && File.Exists(req.blenderExePath)) return req.blenderExePath;
            try
            {
                string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Blender Foundation");
                if (Directory.Exists(root))
                {
                    foreach (var d in Directory.GetDirectories(root).OrderByDescending(x => x))
                    {
                        string exe = Path.Combine(d, "blender.exe");
                        if (File.Exists(exe)) return exe;
                    }
                }
            }
            catch { }
            string fallback = @"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe";
            return File.Exists(fallback) ? fallback : null;
        }

        static string ResolveStaticExporterScript(HS2ImportRequest req)
        {
            if (!string.IsNullOrWhiteSpace(req.staticExporterScript) && File.Exists(req.staticExporterScript)) return req.staticExporterScript;
            string[] candidates =
            {
                Path.GetFullPath(Path.Combine(Application.dataPath, "HS2CharacterImporter/Scripts/blender_export_to_unity.py")),
                @"D:\sources\repos\hs2-to-blender\unity_export\blender_export_to_unity.py",
                @"D:\sources\repos\hs2-to-blender\blender_addon\hs2_to_unity_exporter\export_core.py",
                Path.GetFullPath(Path.Combine(Application.dataPath, "../../sources/repos/hs2-to-blender/unity_export/blender_export_to_unity.py")),
                Path.GetFullPath(Path.Combine(Application.dataPath, "../unity_export/blender_export_to_unity.py")),
            };
            foreach (var c in candidates) if (File.Exists(c)) return c;
            return null;
        }

        static string GenerateStaticBake(string manifestPath, string outDir, HS2ImportRequest req, HS2ImportResult res)
        {
            string blender = ResolveBlenderExe(req);
            if (blender == null)
                throw new Exception("Blender introuvable. Renseigne le champ 'Blender.exe' ou installe Blender 5.3.");
            string exporter = ResolveStaticExporterScript(req);
            if (exporter == null)
                throw new Exception("Script blender_export_to_unity.py introuvable. Renseigne le champ 'Script cuisson textures'.");

            Directory.CreateDirectory(outDir);
            string args = "--background --python \"" + exporter + "\" -- --manifest \"" + manifestPath + "\" --out \"" + outDir + "\"";
            var psi = new System.Diagnostics.ProcessStartInfo
            {
                FileName = blender,
                Arguments = args,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                WorkingDirectory = Path.GetDirectoryName(exporter),
            };
            var p = System.Diagnostics.Process.Start(psi);
            if (p == null) throw new Exception("Impossible de lancer Blender pour cuire les textures.");
            var outTask = p.StandardOutput.ReadToEndAsync();
            var errTask = p.StandardError.ReadToEndAsync();
            if (!p.WaitForExit(300000))
            {
                try { p.Kill(); } catch { }
                throw new Exception("Blender n'a pas fini la cuisson des textures dans les 5 minutes.");
            }
            string log = outTask.Result + "\n" + errTask.Result;
            if (p.ExitCode != 0 || ResolveBakedDir(outDir) == null)
                throw new Exception(FormatBlenderFailure("cuisson des textures", p.ExitCode, log, blender));
            return outDir;
        }

        static string FormatBlenderFailure(string phase, int exitCode, string log, string blenderExe)
        {
            string lower = (log ?? "").ToLowerInvariant();
            if (lower.Contains("hs2_to_blender_importer") ||
                lower.Contains("hs2 to blender importer") ||
                lower.Contains("hs2_character_bundle") ||
                lower.Contains("active d'abord l'add-on"))
            {
                return "L'add-on Blender 'HS2 to Blender Importer' n'est pas installé ou pas activé dans ce Blender (" + blenderExe + ").\n\n"
                     + "Pour corriger :\n"
                     + "1) Ouvre Blender > Edit > Preferences > Add-ons.\n"
                     + "2) Installe et coche 'HS2 to Blender Importer' (dossier blender_addon/hs2_to_blender_importer).\n"
                     + "3) Enregistre les préférences puis relance l'import dans Unity.";
            }
            string tail = log != null && log.Length > 1500 ? log.Substring(log.Length - 1500) : (log ?? "");
            return "Échec de la " + phase + " par Blender (code " + exitCode + ").\n" + tail;
        }

        static string ResolveExporterScript(HS2ImportRequest req)
        {
            if (!string.IsNullOrWhiteSpace(req.riggedExporterScript) && File.Exists(req.riggedExporterScript)) return req.riggedExporterScript;
            string[] candidates =
            {
                Path.GetFullPath(Path.Combine(Application.dataPath, "HS2CharacterImporter/Scripts/blender_export_rigged_to_unity.py")),
                @"D:\sources\repos\hs2-to-blender\unity_export\blender_export_rigged_to_unity.py",
                Path.GetFullPath(Path.Combine(Application.dataPath, "../../sources/repos/hs2-to-blender/unity_export/blender_export_rigged_to_unity.py")),
                Path.GetFullPath(Path.Combine(Application.dataPath, "../unity_export/blender_export_rigged_to_unity.py")),
            };
            foreach (var c in candidates) if (File.Exists(c)) return c;
            return null;
        }

        static string GenerateRiggedFbx(string manifestPath, string characterName, HS2ImportRequest req, HS2ImportResult res)
        {
            string blender = ResolveBlenderExe(req);
            if (blender == null)
                throw new Exception("Blender introuvable. Renseigne le champ 'Blender.exe' ou installe Blender 5.3.");
            string exporter = ResolveExporterScript(req);
            if (exporter == null)
                throw new Exception("Script blender_export_rigged_to_unity.py introuvable. Renseigne le champ 'Script export riggé'.");

            string outDir = Path.GetFullPath(Path.Combine(Application.dataPath, "../Library/HS2ImporterGenerated"));
            Directory.CreateDirectory(outDir);
            // Blender ajoute .fbx si absent ; le script produit <name>.fbx.
            string nameArg = characterName + "_Rigged";
            string expected = Path.Combine(outDir, nameArg + ".fbx");
            if (File.Exists(expected)) File.Delete(expected);

            string extraFlags = req.pruneUnusedSkirtBones ? "" : " --keep-unused-bones";
            string args = "--background --python \"" + exporter + "\" -- --manifest \"" + manifestPath + "\" --out \"" + outDir + "\" --name \"" + nameArg + "\"" + extraFlags;
            var psi = new System.Diagnostics.ProcessStartInfo
            {
                FileName = blender,
                Arguments = args,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                WorkingDirectory = Path.GetDirectoryName(exporter),
            };
            var p = System.Diagnostics.Process.Start(psi);
            if (p == null) throw new Exception("Impossible de lancer Blender pour générer le FBX riggé.");
            var outTask = p.StandardOutput.ReadToEndAsync();
            var errTask = p.StandardError.ReadToEndAsync();
            if (!p.WaitForExit(300000))
            {
                try { p.Kill(); } catch { }
                throw new Exception("Blender n'a pas fini l'export riggé dans les 5 minutes.");
            }
            string log = outTask.Result + "\n" + errTask.Result;
            if (p.ExitCode != 0 || !File.Exists(expected))
                throw new Exception(FormatBlenderFailure("génération du FBX riggé", p.ExitCode, log, blender));
            res.steps.Add("FBX riggé : " + expected);
            return expected;
        }

        static string ResolveBakedDir(string exportFolder)
        {
            string sub = Path.Combine(exportFolder, "baked_albedo");
            if (Directory.Exists(sub)) return sub;
            try { if (Directory.GetFiles(exportFolder, "BM_*.png").Length > 0) return exportFolder; } catch { }
            return null;
        }

        static void CopyDocs(string exportFolder, string docsAssetDir)
        {
            try
            {
                foreach (var name in new[] { "mapping.json", "export.log" })
                {
                    string src = Path.Combine(exportFolder, name);
                    if (File.Exists(src)) File.Copy(src, ToFull(docsAssetDir + "/" + name), true);
                }
            }
            catch { }
        }

        static string ToFull(string assetPath)
        {
            return Path.GetFullPath(Path.Combine(Path.GetDirectoryName(Application.dataPath), assetPath));
        }

        static void CopyFileToAsset(string sourceFullPath, string assetDestPath)
        {
            string dest = ToFull(assetDestPath);
            Directory.CreateDirectory(Path.GetDirectoryName(dest));
            File.Copy(sourceFullPath, dest, true);
        }

        public static void EnsureFolder(string assetFolder)
        {
            if (string.IsNullOrEmpty(assetFolder) || AssetDatabase.IsValidFolder(assetFolder)) return;
            string parent = Path.GetDirectoryName(assetFolder)?.Replace('\\', '/');
            string leaf = Path.GetFileName(assetFolder);
            if (!string.IsNullOrEmpty(parent)) EnsureFolder(parent);
            AssetDatabase.CreateFolder(parent, leaf);
        }

        static string Slug(string n)
        {
            var chars = n.Select(c => (char.IsLetterOrDigit(c) || c == '_') ? c : '_').ToArray();
            return new string(chars);
        }

        static bool IsHairSlug(string slug)
        {
            return slug.StartsWith("cf_O_hair") || slug.StartsWith("ChildOf");
        }

        // ---------- textures ----------

        static int ImportTextures(string bakedDir, string texturesAssetDir, string targetAssetDir, out Dictionary<string, string> texPathBySlug, out HashSet<string> opaqueSlugs, List<string> warnings)
        {
            texPathBySlug = new Dictionary<string, string>();
            opaqueSlugs = new HashSet<string>();
            int count = 0;
            foreach (var src in Directory.GetFiles(bakedDir, "*.png").OrderBy(x => x))
            {
                string fileName = Path.GetFileName(src);
                if (!fileName.StartsWith("BM_", StringComparison.OrdinalIgnoreCase)) continue;
                string assetPath = texturesAssetDir + "/" + fileName;
                CopyFileToAsset(src, assetPath);
                texPathBySlug[Path.GetFileNameWithoutExtension(fileName).Substring(3)] = assetPath;
                count++;
            }
            AssetDatabase.Refresh();
            foreach (var kv in texPathBySlug)
            {
                string slug = kv.Key;
                string assetPath = kv.Value;
                var ti = AssetImporter.GetAtPath(assetPath) as TextureImporter;
                if (ti == null) { warnings.Add("TextureImporter introuvable : " + assetPath); continue; }
                bool isEyebrowMask = slug == "o_head_eyebrows";
                bool isEyelashes = slug == "o_eyelashes";
                bool isHeroTex = slug == "o_head" || slug == "o_body_cf" || isEyelashes;
                bool isTinyTex = slug == "o_tang" || slug == "o_tooth" || slug == "o_eyeshadow" || slug == "o_namida" || slug.StartsWith("o_eyebase");
                ti.textureType = TextureImporterType.Default;
                ti.sRGBTexture = !isEyebrowMask;
                ti.alphaSource = TextureImporterAlphaSource.FromInput;
                ti.alphaIsTransparency = true;
                ti.mipmapEnabled = true;
                ti.wrapMode = IsHairSlug(slug) ? TextureWrapMode.Repeat : TextureWrapMode.Clamp;
                ti.filterMode = FilterMode.Trilinear;
                ti.anisoLevel = isEyelashes ? 8 : 4;
                ti.maxTextureSize = isHeroTex ? 2048 : (isTinyTex ? 512 : 1024);
                ti.textureCompression = (isEyelashes || isEyebrowMask)
                    ? TextureImporterCompression.Uncompressed
                    : TextureImporterCompression.CompressedHQ;
                // Les accessoires cheveux _acs ont souvent un alpha nul partout : ils doivent être
                // rendus opaques, sinon un alpha-clip les ferait disparaître. On ne lit l'alpha que
                // pour ces textures (évite un double réimport des 2048 px coûteux).
                bool needAlphaScan = slug.EndsWith("_acs", StringComparison.OrdinalIgnoreCase);
                ti.isReadable = needAlphaScan;
                ti.SaveAndReimport();
                if (needAlphaScan)
                {
                    var tex = AssetDatabase.LoadAssetAtPath<Texture2D>(assetPath);
                    if (tex != null)
                    {
                        var px = tex.GetPixels32();
                        byte maxA = 0;
                        for (int i = 0; i < px.Length; i++) if (px[i].a > maxA) maxA = px[i].a;
                        if (maxA == 0) opaqueSlugs.Add(slug);
                    }
                    ti.isReadable = false;
                    ti.SaveAndReimport();
                }
            }
            return count;
        }

        // ---------- matériaux ----------

        static bool IsTransparentName(string n)
        {
            return n == "o_eyelashes" || n == "o_eyeshadow" || n == "o_namida" || n == "o_bra_a" || n.StartsWith("o_bra_");
        }

        static bool IsHairForShading(string n)
        {
            return (n.StartsWith("cf_O_hair") || n.StartsWith("ChildOf")) && !n.EndsWith("_acs", StringComparison.OrdinalIgnoreCase);
        }

        static float SmoothnessFor(string n)
        {
            if (n == "o_head" || n == "o_body_cf") return 0.24f;
            if (n.StartsWith("o_eyebase")) return 0.80f;
            if (n == "o_namida") return 0.90f;
            if (n == "o_eyeshadow") return 0.15f;
            if (IsHairForShading(n)) return 0.42f;
            if (n == "o_eyelashes") return 0.07f;
            if (n.StartsWith("o_shoes")) return 0.35f;
            if (n == "o_tang" || n == "o_tooth") return 0.50f;
            if (n.StartsWith("o_top") || n.Contains("_bot") || n.StartsWith("o_bot") || n.StartsWith("o_shorts") || n.StartsWith("o_socks")) return 0.15f;
            return 0.28f;
        }

        static float CutoffFor(string n)
        {
            if (IsHairForShading(n)) return 0.28f;
            if (n == "o_eyelashes") return 0.18f;
            if (n.StartsWith("o_eyebase")) return 0.35f;
            return 0.50f;
        }

        static Material CreateOrUpdateMaterial(string objectName, Texture2D tex, bool opaqueAlphaZero, string matAssetPath, Texture2D eyebrowTex = null, EyebrowMapping eyebrow = null, EyelashMapping eyelash = null)
        {
            var mat = AssetDatabase.LoadAssetAtPath<Material>(matAssetPath);
            var urpLit = Shader.Find("Universal Render Pipeline/Lit");
            var faceShader = (objectName == "o_head" && eyebrowTex != null && eyebrow != null)
                ? Shader.Find("HS2/FaceLit")
                : null;
            var targetShader = faceShader != null ? faceShader : urpLit;

            if (mat == null)
            {
                mat = new Material(targetShader);
                mat.name = "MAT_" + objectName;
                AssetDatabase.CreateAsset(mat, matAssetPath);
            }
            mat.shader = targetShader;
            if (tex != null) { mat.SetTexture("_BaseMap", tex); mat.SetTexture("_MainTex", tex); }

            // Visage avec calque sourcils separe (HS2/FaceLit sur UV2)
            if (faceShader != null)
            {
                mat.SetColor("_BaseColor", Color.white);
                mat.SetFloat("_Smoothness", SmoothnessFor(objectName));
                mat.SetFloat("_Metallic", 0f);
                mat.SetFloat("_Cull", 0f);
                mat.SetTexture("_EyebrowMap", eyebrowTex);
                var c = eyebrow.color;
                Color ebColor = (c != null && c.Length >= 4)
                    ? new Color(c[0], c[1], c[2], c[3])
                    : (c != null && c.Length >= 3 ? new Color(c[0], c[1], c[2], 0.9f) : new Color(0.15f, 0.10f, 0.08f, 0.9f));
                mat.SetColor("_EyebrowColor", ebColor);
                var u = eyebrow.uv;
                Vector4 ebUv = (u != null && u.Length >= 4)
                    ? new Vector4(u[0], u[1], u[2], u[3])
                    : new Vector4(0f, 0f, 1f, 1f);
                mat.SetVector("_EyebrowUV", ebUv);
                mat.SetFloat("_EyebrowRotation", eyebrow.rotation);
                var p = eyebrow.pivot;
                Vector4 ebPivot = (p != null && p.Length >= 2)
                    ? new Vector4(p[0], p[1], 0f, 0f)
                    : new Vector4(0.5f, 0.45f, 0f, 0f);
                mat.SetVector("_EyebrowPivot", ebPivot);
                mat.SetFloat("_EyebrowStrength", 1.35f);
                mat.SetFloat("_EyebrowMultiply", 0.85f);
                mat.SetFloat("_EyebrowContrast", 1.55f);
                mat.SetFloat("_EyebrowThinY", 1.15f);
                mat.SetOverrideTag("RenderType", "Opaque");
                mat.renderQueue = (int)RenderQueue.Geometry;
                EditorUtility.SetDirty(mat);
                return mat;
            }

            Color baseCol = Color.white;
            if (objectName == "o_eyelashes" && eyelash != null && eyelash.alpha > 0.01f && eyelash.alpha <= 1f)
            {
                float lashAlpha = Mathf.Clamp(Mathf.Pow(eyelash.alpha, 0.35f), 0.55f, 0.95f);
                baseCol = new Color(1f, 1f, 1f, lashAlpha);
            }
            mat.SetColor("_BaseColor", baseCol);
            mat.SetFloat("_Smoothness", SmoothnessFor(objectName));
            mat.SetFloat("_Metallic", 0f);
            mat.SetFloat("_BumpScale", 1f);
            mat.SetFloat("_SpecularHighlights", 1f);
            mat.SetFloat("_EnvironmentReflections", 1f);
            mat.SetFloat("_Cull", 0f);
            mat.SetFloat("_AlphaToMask", 0f);
            mat.SetFloat("_AlphaClip", 0f);
            mat.SetFloat("_Surface", 0f);
            mat.SetFloat("_Blend", 0f);
            mat.SetFloat("_SrcBlend", (float)BlendMode.One);
            mat.SetFloat("_DstBlend", (float)BlendMode.Zero);
            mat.SetFloat("_SrcBlendAlpha", (float)BlendMode.One);
            mat.SetFloat("_DstBlendAlpha", (float)BlendMode.Zero);
            mat.SetFloat("_ZWrite", 1f);
            mat.DisableKeyword("_ALPHATEST_ON");
            mat.DisableKeyword("_SURFACE_TYPE_TRANSPARENT");
            mat.DisableKeyword("_ALPHAPREMULTIPLY_ON");

            if (IsTransparentName(objectName) && !opaqueAlphaZero)
            {
                mat.SetFloat("_Surface", 1f);
                mat.SetFloat("_Blend", 0f);
                mat.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
                mat.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
                mat.SetFloat("_SrcBlendAlpha", (float)BlendMode.SrcAlpha);
                mat.SetFloat("_DstBlendAlpha", (float)BlendMode.OneMinusSrcAlpha);
                mat.SetFloat("_ZWrite", 0f);
                mat.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
                mat.SetOverrideTag("RenderType", "Transparent");
                int qOffset = objectName == "o_namida" ? 5 : (objectName == "o_eyelashes" ? 2 : 0);
                mat.renderQueue = (int)RenderQueue.Transparent + qOffset;
            }
            else if (opaqueAlphaZero)
            {
                // Texture alpha nulle partout : matériau opaque (ne pas alpha-clipper).
                mat.SetOverrideTag("RenderType", "Opaque");
                mat.renderQueue = (int)RenderQueue.Geometry;
            }
            else
            {
                mat.SetFloat("_AlphaClip", 1f);
                mat.SetFloat("_Cutoff", CutoffFor(objectName));
                mat.EnableKeyword("_ALPHATEST_ON");
                mat.SetOverrideTag("RenderType", "TransparentCutout");
                mat.renderQueue = (int)RenderQueue.AlphaTest;
            }
            EditorUtility.SetDirty(mat);
            return mat;
        }

        // ---------- FBX / Humanoid / T-pose ----------

        static HumanBone HB(string human, string bone)
        {
            var hb = new HumanBone { humanName = human, boneName = bone };
            hb.limit.useDefaultValues = true;
            return hb;
        }

        static List<(string human, string bone)> HS2BasePairs()
        {
            return new List<(string, string)>
            {
                ("Hips", "cf_J_Hips"), ("Spine", "cf_J_Spine01"), ("Chest", "cf_J_Spine02"), ("UpperChest", "cf_J_Spine03"),
                ("Neck", "cf_J_Neck"), ("Head", "cf_J_Head"),
                ("LeftShoulder", "cf_J_Shoulder_L"), ("RightShoulder", "cf_J_Shoulder_R"),
                ("LeftUpperArm", "cf_J_ArmUp00_L"), ("RightUpperArm", "cf_J_ArmUp00_R"),
                ("LeftLowerArm", "cf_J_ArmLow01_L"), ("RightLowerArm", "cf_J_ArmLow01_R"),
                ("LeftHand", "cf_J_Hand_L"), ("RightHand", "cf_J_Hand_R"),
                ("LeftUpperLeg", "cf_J_LegUp00_L"), ("RightUpperLeg", "cf_J_LegUp00_R"),
                ("LeftLowerLeg", "cf_J_LegLow01_L"), ("RightLowerLeg", "cf_J_LegLow01_R"),
                ("LeftFoot", "cf_J_Foot01_L"), ("RightFoot", "cf_J_Foot01_R"),
                ("LeftToes", "cf_J_Toes01_L"), ("RightToes", "cf_J_Toes01_R"),
                ("LeftEye", "cf_J_eye_rs_L"), ("RightEye", "cf_J_eye_rs_R"),
            };
        }

        static HumanBone[] BuildHS2HumanBones(GameObject root, List<string> warnings)
        {
            var names = new HashSet<string>(root.GetComponentsInChildren<Transform>(true).Select(t => t.name));
            var list = new List<HumanBone>();
            foreach (var p in HS2BasePairs())
            {
                if (!names.Contains(p.bone)) { warnings.Add("Os manquant pour le mapping Humanoid : " + p.human + " -> " + p.bone); continue; }
                list.Add(HB(p.human, p.bone));
            }
            var fingers = new[] { "Thumb", "Index", "Middle", "Ring", "Little" };
            foreach (var side in new[] { "Left", "Right" })
            {
                string sfx = side == "Left" ? "L" : "R";
                foreach (var f in fingers)
                {
                    for (int i = 1; i <= 3; i++)
                    {
                        string level = i == 1 ? "Proximal" : i == 2 ? "Intermediate" : "Distal";
                        string human = side + " " + f + " " + level;
                        string bone = "cf_J_Hand_" + f + i.ToString("00") + "_" + sfx;
                        if (!names.Contains(bone)) { warnings.Add("Os de doigt manquant : " + human + " -> " + bone); continue; }
                        list.Add(HB(human, bone));
                    }
                }
            }
            return list.ToArray();
        }

        static void ConfigureHumanoid(string assetPath, HS2ImportResult res)
        {
            var root = AssetDatabase.LoadAssetAtPath<GameObject>(assetPath);
            if (root == null) throw new Exception("FBX introuvable : " + assetPath);
            var imp = AssetImporter.GetAtPath(assetPath) as ModelImporter;
            if (imp == null) throw new Exception("ModelImporter introuvable : " + assetPath);

            var toolType = typeof(Editor).Assembly.GetType("UnityEditor.AvatarSetupTool");
            if (toolType == null) throw new Exception("UnityEditor.AvatarSetupTool introuvable dans cette version d'Unity.");
            var flags = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
            var getModelBones = toolType.GetMethods(flags).FirstOrDefault(m => m.Name == "GetModelBones");
            var getHumanBones = toolType.GetMethods(flags).FirstOrDefault(m => m.Name == "GetHumanBones" && m.GetParameters().Length == 2 && m.GetParameters()[0].ParameterType == typeof(Dictionary<string, string>));
            var makePoseValid = toolType.GetMethods(flags).FirstOrDefault(m => m.Name == "MakePoseValid");
            var getSkeletonBones = toolType.GetMethods(flags).FirstOrDefault(m => m.Name == "GetSkeletonBones");
            if (getModelBones == null || getHumanBones == null || makePoseValid == null || getSkeletonBones == null)
                throw new Exception("Méthodes AvatarSetupTool introuvables (version d'Unity non supportée).");

            var scene = SceneManager.GetActiveScene();

            // 1. Squelette initial + mapping HS2 complet en UN SEUL import.
            //    On fournit le squelette (GetSkeletonBones) et les 54 os Humanoid AVANT le
            //    premier SaveAndReimport : cela evite l'import Humanoid auto (et ses erreurs
            //    "Required human bone LeftLowerLeg not found") et un réimport complet inutile.
            SkeletonBone[] initialSkeleton;
            foreach (var leftover in scene.GetRootGameObjects().Where(g => g.name == "__HS2_TPOSE_TEMP__").ToArray()) Object.DestroyImmediate(leftover);
            var inst0 = Object.Instantiate(root);
            inst0.name = "__HS2_TPOSE_TEMP__";
            inst0.transform.position = Vector3.zero;
            inst0.transform.rotation = Quaternion.identity;
            inst0.transform.localScale = Vector3.one;
            try
            {
                initialSkeleton = (SkeletonBone[])getSkeletonBones.Invoke(null, new object[] { inst0.transform });
            }
            finally
            {
                if (inst0 != null) Object.DestroyImmediate(inst0);
            }
            if (initialSkeleton == null || initialSkeleton.Length == 0)
                throw new Exception("Squelette initial introuvable pour l'Avatar (GetSkeletonBones).");

            var humans = BuildHS2HumanBones(root, res.warnings);
            imp.animationType = ModelImporterAnimationType.Human;
            imp.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
            imp.importBlendShapes = true;
            imp.importCameras = false;
            imp.importLights = false;
            imp.meshCompression = ModelImporterMeshCompression.Medium;
            imp.optimizeMeshPolygons = true;
            imp.optimizeMeshVertices = true;
            var hd = imp.humanDescription;
            hd.human = humans;
            hd.skeleton = initialSkeleton;
            imp.humanDescription = hd;
            imp.SaveAndReimport();

            var av = AssetDatabase.LoadAllAssetsAtPath(assetPath).OfType<Avatar>().FirstOrDefault();
            if (av == null || !av.isValid || !av.isHuman)
                throw new Exception("Mapping Humanoid refusé par Unity. Avatar valide=" + (av != null && av.isValid) + " human=" + (av != null && av.isHuman));

            // 2. Calibration T-pose du squelette de l'Avatar (AvatarSetupTool interne), comme pour Miwa/Vero.
            var root2 = AssetDatabase.LoadAssetAtPath<GameObject>(assetPath);
            foreach (var leftover in scene.GetRootGameObjects().Where(g => g.name == "__HS2_TPOSE_TEMP__").ToArray()) Object.DestroyImmediate(leftover);
            var inst = Object.Instantiate(root2);
            inst.name = "__HS2_TPOSE_TEMP__";
            inst.transform.position = Vector3.zero;
            inst.transform.rotation = Quaternion.identity;
            inst.transform.localScale = Vector3.one;
            try
            {
                object actualBones = getModelBones.Invoke(null, new object[] { inst.transform, false, null });
                var hdNow = imp.humanDescription;
                var dict = hdNow.human.ToDictionary(h => h.humanName, h => h.boneName);
                object bones = getHumanBones.Invoke(null, new object[] { dict, actualBones });
                makePoseValid.Invoke(null, new object[] { bones });
                var skel = (SkeletonBone[])getSkeletonBones.Invoke(null, new object[] { inst.transform });
                hdNow.skeleton = skel;
                imp.humanDescription = hdNow;
                imp.SaveAndReimport();
            }
            finally
            {
                if (inst != null) Object.DestroyImmediate(inst);
            }

            // 4. Vérifications finales.
            var av2 = AssetDatabase.LoadAllAssetsAtPath(assetPath).OfType<Avatar>().FirstOrDefault();
            var root3 = AssetDatabase.LoadAssetAtPath<GameObject>(assetPath);
            var anim = root3 != null ? root3.GetComponent<Animator>() : null;
            res.avatarValid = av2 != null && av2.isValid;
            res.avatarHuman = av2 != null && av2.isHuman && anim != null && anim.isHuman;
            res.avatarName = av2 != null ? av2.name : "";
            if (anim != null && anim.isHuman)
            {
                var head = anim.GetBoneTransform(HumanBodyBones.Head);
                var le = anim.GetBoneTransform(HumanBodyBones.LeftEye);
                var re = anim.GetBoneTransform(HumanBodyBones.RightEye);
                res.headBone = head != null ? head.name : "";
                res.leftEyeBone = le != null ? le.name : "";
                res.rightEyeBone = re != null ? re.name : "";
            }
            if (!res.avatarValid || !res.avatarHuman)
                throw new Exception("Avatar Humanoid invalide après calibration T-pose (valid=" + res.avatarValid + " human=" + res.avatarHuman + ").");
        }

        // ---------- Idle ----------

        static AnimationClip FindIdleClip()
        {
            // 1. Chemin connu du pack livré avec le projet (instantané).
            const string known = "Assets/KAWAII_ANIMATIOMS_100/Assets/Animations/Idle/@KA_Idle01_breathing.FBX";
            if (File.Exists(known))
            {
                var c0 = AssetDatabase.LoadAllAssetsAtPath(known).OfType<AnimationClip>().FirstOrDefault(c => c != null && c.name == IdleClipName);
                if (c0 != null) return c0;
            }
            // 2. Recherche ciblée par nom (ne charge pas tout le pack d'animations).
            foreach (var guid in AssetDatabase.FindAssets("KA_Idle01_breathing t:AnimationClip", new[] { "Assets/KAWAII_ANIMATIOMS_100" }))
            {
                var p = AssetDatabase.GUIDToAssetPath(guid);
                var c1 = AssetDatabase.LoadAllAssetsAtPath(p).OfType<AnimationClip>().FirstOrDefault(c => c != null && c.name == IdleClipName);
                if (c1 != null) return c1;
            }
            foreach (var guid in AssetDatabase.FindAssets("Idle t:AnimationClip", new[] { "Assets/KAWAII_ANIMATIOMS_100" }))
            {
                var p = AssetDatabase.GUIDToAssetPath(guid);
                var c2 = AssetDatabase.LoadAllAssetsAtPath(p).OfType<AnimationClip>().FirstOrDefault(c => c != null && c.name.Contains("Idle01_breathing"));
                if (c2 != null) return c2;
            }
            return null;
        }

        static string CreateIdleController(string animationsAssetDir, string characterName, AnimationClip clip)
        {
            EnsureFolder(animationsAssetDir);
            string path = animationsAssetDir + "/" + characterName + "_Idle.controller";
            if (AssetDatabase.LoadAssetAtPath<AnimatorController>(path) != null) AssetDatabase.DeleteAsset(path);
            var ctrl = AnimatorController.CreateAnimatorControllerAtPath(path);
            if (ctrl == null) return null;
            var sm = ctrl.layers[0].stateMachine;
            var state = sm.AddState("Idle01_breathing");
            state.motion = clip;
            state.writeDefaultValues = true;
            sm.defaultState = state;
            EditorUtility.SetDirty(ctrl);
            AssetDatabase.SaveAssets();
            AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
            return path;
        }

        // ---------- prefab / LookAt ----------

        class PrefabBuildSettings
        {
            public bool animate;
            public bool addIdleLookAt;
            public string controllerAssetPath;
            public string characterName;
            public string prefabAssetPath;
            public string materialsDir;
            public bool disableNamida;
            public EyebrowMapping eyebrow;
            public EyelashMapping eyelash;
        }

        static Type FindLookType()
        {
            foreach (var t in TypeCache.GetTypesDerivedFrom<MonoBehaviour>())
                if (t != null && t.FullName == LookTypeName) return t;
            return null;
        }

        static void SetBool(SerializedObject so, string name, bool v)
        {
            var p = so.FindProperty(name); if (p != null) p.boolValue = v;
        }

        static void SetFloat(SerializedObject so, string name, float v)
        {
            var p = so.FindProperty(name); if (p != null) p.floatValue = v;
        }

        static void SetVector2(SerializedObject so, string name, Vector2 v)
        {
            var p = so.FindProperty(name); if (p != null) p.vector2Value = v;
        }

        static bool AddLookAt(GameObject inst, List<string> warnings)
        {
            var lookAtIkType = AppDomain.CurrentDomain.GetAssemblies()
                .Select(a => a.GetType("RootMotion.FinalIK.LookAtIK", false))
                .FirstOrDefault(t => t != null);
            if (lookAtIkType == null)
            {
                warnings.Add("FinalIK (RootMotion.FinalIK.LookAtIK) non installé : LookAtIK ignoré.");
                return false;
            }
            var ik = inst.GetComponent(lookAtIkType) as Behaviour;
            if (ik == null) ik = inst.AddComponent(lookAtIkType) as Behaviour;
            if (ik != null)
            {
                ik.enabled = false;
                var fixProp = lookAtIkType.GetField("fixTransforms", BindingFlags.Public | BindingFlags.Instance);
                if (fixProp != null) fixProp.SetValue(ik, false);
            }

            var lookType = FindLookType();
            if (lookType == null)
            {
                warnings.Add("Script HatanoMiwaVR.HatanoMiwaLookAt introuvable : LookAtIK ajouté mais laissé désactivé (aucun suivi). Copie HatanoMiwaLookAt.cs dans le projet pour activer le regard.");
                return false;
            }
            var look = inst.AddComponent(lookType);
            var so = new SerializedObject(look);
            SetBool(so, "ciblageActif", true);
            var cible = so.FindProperty("cible"); if (cible != null) cible.objectReferenceValue = null;
            SetBool(so, "ciblerJoueurParDefaut", true);
            var dec = so.FindProperty("decalageCible"); if (dec != null) dec.vector3Value = Vector3.zero;
            SetFloat(so, "distanceMax", 4f);
            SetFloat(so, "distanceMin", 0.15f);
            SetFloat(so, "angleMax", 150f);
            SetFloat(so, "teteLacetMax", 60f);
            SetBool(so, "suivreVerticalement", true);
            SetFloat(so, "teteHautMax", 50f);
            SetFloat(so, "teteBasMax", 35f);
            SetFloat(so, "partTete", 1.0f);
            SetFloat(so, "partBuste", 0.25f);
            SetFloat(so, "lissage", 0.25f);
            SetFloat(so, "fondu", 0.4f);
            SetFloat(so, "fonduRetour", 1.15f);
            SetFloat(so, "lissageRetour", 0.8f);
            SetBool(so, "suivreDesYeux", true);
            SetFloat(so, "oeilLacetMax", 15f);
            SetFloat(so, "oeilTangageMax", 8f);
            SetVector2(so, "correctionOeilGauche", Vector2.zero);
            SetVector2(so, "correctionOeilDroit", Vector2.zero);
            so.ApplyModifiedPropertiesWithoutUndo();
            return true;
        }

        static void BuildPrefab(GameObject fbxRoot, string prefabAssetPath, string texturesDir, Dictionary<string, string> texPathBySlug, HashSet<string> opaqueSlugs, PrefabBuildSettings s, HS2ImportResult res)
        {
            var inst = PrefabUtility.InstantiatePrefab(fbxRoot) as GameObject;
            if (inst == null) throw new Exception("Impossible d'instancier le FBX : " + AssetDatabase.GetAssetPath(fbxRoot));
            try
            {
                inst.name = s.characterName + (s.animate ? "_NPC_Rigged" : "_NPC_Static");
                var renderers = inst.GetComponentsInChildren<Renderer>(true);
                var mats = new Dictionary<string, Material>();
                Texture2D eyebrowTex = null;
                if (texPathBySlug.TryGetValue("o_head_eyebrows", out var ebTexPath))
                    eyebrowTex = AssetDatabase.LoadAssetAtPath<Texture2D>(ebTexPath);

                foreach (var r in renderers)
                {
                    string id = r.gameObject.name;
                    Texture2D tex = null;
                    if (texPathBySlug.TryGetValue(Slug(id), out var texPath))
                        tex = AssetDatabase.LoadAssetAtPath<Texture2D>(texPath);
                    else
                        res.warnings.Add("Pas de texture cuite BM_" + Slug(id) + ".png pour " + id);
                    string matPath = s.materialsDir + "/MAT_" + id + ".mat";
                    if (!mats.TryGetValue(id, out var mat))
                    {
                        mat = CreateOrUpdateMaterial(
                            id, tex, opaqueSlugs.Contains(Slug(id)), matPath,
                            id == "o_head" ? eyebrowTex : null,
                            id == "o_head" ? s.eyebrow : null,
                            id == "o_eyelashes" ? s.eyelash : null);
                        mats[id] = mat;
                    }
                    r.sharedMaterial = mat;
                    bool hiddenShadow = IsHairForShading(id)
                        || id == "o_eyelashes" || id == "o_eyeshadow" || id == "o_namida"
                        || id == "o_tooth" || id == "o_tang" || id.StartsWith("o_eyebase")
                        || id.StartsWith("o_bra_") || id.StartsWith("o_shorts_") || id.StartsWith("o_panst_")
                        || id.Equals("hairpin", StringComparison.OrdinalIgnoreCase);
                    if (hiddenShadow) r.shadowCastingMode = ShadowCastingMode.Off;
                }
                var smrs = inst.GetComponentsInChildren<SkinnedMeshRenderer>(true);
                // Laisser updateWhenOffscreen = false pour permettre le frustum culling VR (classes de 10+ eleves)
                foreach (var r in smrs) r.updateWhenOffscreen = false;
                res.renderers = renderers.Length;
                res.skinnedRenderers = smrs.Length;
                res.materials = mats.Count;

                // Larmes : desactivees par defaut a l'import. On ne desactive que le(s) objet(s)
                // porteur d'un Renderer nomme o_namida (pas l'os homonyme sous la tete), pour
                // qu'on puisse les reactiver en cochant simplement l'objet dans la Hierarchy.
                if (s.disableNamida)
                {
                    int n = 0;
                    foreach (var r in renderers)
                    {
                        if (r != null && r.gameObject.name == "o_namida" && r.gameObject.activeSelf)
                        {
                            r.gameObject.SetActive(false);
                            n++;
                        }
                    }
                    res.namidaDisabled = n;
                    if (n > 0) res.steps.Add("Larmes o_namida désactivées dans le prefab (" + n + " objet)");
                    else res.warnings.Add("Aucun objet o_namida avec Renderer trouvé : larmes non désactivées.");
                }

                var animator = inst.GetComponent<Animator>();
                if (s.animate)
                {
                    if (animator != null && !string.IsNullOrEmpty(s.controllerAssetPath))
                    {
                        animator.runtimeAnimatorController = AssetDatabase.LoadAssetAtPath<RuntimeAnimatorController>(s.controllerAssetPath);
                        animator.applyRootMotion = false;
                        // CullUpdateTransforms : coupe l'evaluation des os hors champ (et declenche le culling Magica Cloth 2)
                        animator.cullingMode = AnimatorCullingMode.CullUpdateTransforms;
                    }
                    if (s.addIdleLookAt)
                        res.lookAtConfigured = AddLookAt(inst, res.warnings);

                    // Lip-sync (uLipSync si installe, sinon repli FFT autonome + clignement auto)
                    try
                    {
                        var lipType = AppDomain.CurrentDomain.GetAssemblies()
                            .Select(a => a.GetType("HS2Importer.HS2LipSyncSetup", false))
                            .FirstOrDefault(t => t != null);
                        if (lipType != null)
                        {
                            var mLip = lipType.GetMethod("ApplyToCharacter", System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Static);
                            if (mLip != null)
                            {
                                string lipReport = mLip.Invoke(null, new object[] { inst }) as string;
                                if (!string.IsNullOrEmpty(lipReport))
                                    res.steps.Add("Lip-sync : " + lipReport);
                            }
                        }
                    }
                    catch (Exception lipEx)
                    {
                        res.warnings.Add("Lip-sync non appliqué : " + lipEx.Message);
                    }
                }

                var saved = PrefabUtility.SaveAsPrefabAsset(inst, prefabAssetPath);
                if (saved == null) throw new Exception("Échec de création du prefab : " + prefabAssetPath);
                res.steps.Add("Prefab créé : " + prefabAssetPath + " (" + res.renderers + " renderers, " + res.materials + " matériaux)");
            }
            finally
            {
                if (inst != null) Object.DestroyImmediate(inst);
            }
        }
    }

    // ---------- fenêtre de menu ----------

    public class HS2CharacterImporterWindow : EditorWindow
    {
        HS2ImportRequest req = new HS2ImportRequest();
        HS2ImportResult last;
        Vector2 scroll;
        string info = "";

        [MenuItem("GameObject/HS2/Importer un personnage…", false, 10)]
        [MenuItem("Component/HS2/Importer un personnage…", false, 1000)]
        public static void Open()
        {
            var w = GetWindow<HS2CharacterImporterWindow>(true, "Importer un personnage HS2", true);
            w.minSize = new Vector2(640f, 620f);
            w.Show();
        }

        void OnEnable()
        {
            req.exportFolder = EditorPrefs.GetString("HS2Unity.LastExportFolder", req.exportFolder);
            req.riggedFbxPath = EditorPrefs.GetString("HS2Unity.LastRiggedFbx", req.riggedFbxPath);
            req.blenderExePath = EditorPrefs.GetString("HS2Unity.BlenderExePath", req.blenderExePath);
            req.staticExporterScript = EditorPrefs.GetString("HS2Unity.StaticExporterScript", req.staticExporterScript);
            req.riggedExporterScript = EditorPrefs.GetString("HS2Unity.RiggedExporterScript", req.riggedExporterScript);
            req.autoBakeFromManifest = EditorPrefs.GetBool("HS2Unity.AutoBakeFromManifest", true);
            req.configureMagicaCloth = EditorPrefs.GetBool("HS2Unity.ConfigureMagicaCloth", true);
            req.disableNamida = EditorPrefs.GetBool("HS2Unity.DisableNamida", true);
            req.pruneUnusedSkirtBones = EditorPrefs.GetBool("HS2Unity.PruneUnusedSkirtBones", true);
            if (string.IsNullOrEmpty(req.staticExporterScript))
            {
                string defStatic = @"D:\sources\repos\hs2-to-blender\unity_export\blender_export_to_unity.py";
                if (File.Exists(defStatic)) req.staticExporterScript = defStatic;
            }
            if (string.IsNullOrEmpty(req.riggedExporterScript))
            {
                string defExporter = @"D:\sources\repos\hs2-to-blender\unity_export\blender_export_rigged_to_unity.py";
                if (File.Exists(defExporter)) req.riggedExporterScript = defExporter;
            }
            if (!string.IsNullOrEmpty(req.exportFolder) && string.IsNullOrEmpty(req.characterName)) AutoFillFromFolder(false);
        }

        void BrowseExport()
        {
            string start = Directory.Exists(req.exportFolder) ? req.exportFolder : (Directory.Exists(@"E:\mega\hs2\UserData\HS22Blender") ? @"E:\mega\hs2\UserData\HS22Blender" : "");
            string p = EditorUtility.OpenFolderPanel("Dossier HS2 (manifest.json) ou unity_export", start, "");
            if (string.IsNullOrEmpty(p)) return;
            req.exportFolder = p;
            AutoFillFromFolder(true);
            info = "";
        }

        void BrowseBlender()
        {
            string start = File.Exists(req.blenderExePath) ? Path.GetDirectoryName(req.blenderExePath) : @"C:\Program Files\Blender Foundation";
            string p = EditorUtility.OpenFilePanel("Sélectionner blender.exe", start, "exe");
            if (string.IsNullOrEmpty(p)) return;
            req.blenderExePath = p;
            EditorPrefs.SetString("HS2Unity.BlenderExePath", req.blenderExePath);
        }

        void BrowseStaticScript()
        {
            string start = File.Exists(req.staticExporterScript) ? Path.GetDirectoryName(req.staticExporterScript) : @"D:\sources\repos\hs2-to-blender\unity_export";
            string p = EditorUtility.OpenFilePanel("Script cuisson textures (blender_export_to_unity.py)", start, "py");
            if (string.IsNullOrEmpty(p)) return;
            req.staticExporterScript = p;
            EditorPrefs.SetString("HS2Unity.StaticExporterScript", req.staticExporterScript);
        }

        void BrowseRiggedScript()
        {
            string start = File.Exists(req.riggedExporterScript) ? Path.GetDirectoryName(req.riggedExporterScript) : @"D:\sources\repos\hs2-to-blender\unity_export";
            string p = EditorUtility.OpenFilePanel("Script export riggé (blender_export_rigged_to_unity.py)", start, "py");
            if (string.IsNullOrEmpty(p)) return;
            req.riggedExporterScript = p;
            EditorPrefs.SetString("HS2Unity.RiggedExporterScript", req.riggedExporterScript);
        }

        void AutoFillFromFolder(bool resetName)
        {
            if (string.IsNullOrWhiteSpace(req.exportFolder) || !Directory.Exists(req.exportFolder)) return;
            string n = HS2CharacterImporter.ReadCharacterName(req.exportFolder);
            if (resetName || string.IsNullOrWhiteSpace(req.characterName)) req.characterName = HS2CharacterImporter.SanitizeName(n);
            string cand = HS2CharacterImporter.FindRiggedCandidate(req.exportFolder);
            if (!string.IsNullOrWhiteSpace(cand)) req.riggedFbxPath = cand;
            string targetDefault = "Assets/" + HS2CharacterImporter.SanitizeName(req.characterName);
            if (string.IsNullOrWhiteSpace(req.targetFolder) || req.targetFolder.StartsWith("Assets/") && req.targetFolder.IndexOf('/') < 0) req.targetFolder = targetDefault;
            string manifest = HS2CharacterImporter.FindManifest(req.exportFolder);
            info = !string.IsNullOrWhiteSpace(cand)
                ? "FBX riggé détecté : " + cand
                : (!string.IsNullOrEmpty(manifest)
                    ? "Aucun FBX riggé fourni : il sera généré automatiquement depuis manifest.json avec Blender."
                    : "Aucun FBX riggé ni manifest.json détecté : choisis un FBX riggé ou le mode Statique.");
        }

        void BrowseRigged()
        {
            string start = Directory.Exists(req.exportFolder) ? req.exportFolder : "";
            string p = EditorUtility.OpenFilePanel("FBX riggé (*_Rigged.fbx)", start, "fbx");
            if (string.IsNullOrEmpty(p)) return;
            req.riggedFbxPath = p;
            if (req.characterName == "")
            {
                req.characterName = HS2CharacterImporter.SanitizeName(Path.GetFileNameWithoutExtension(p).Replace("_Rigged", ""));
                req.targetFolder = "Assets/" + req.characterName;
            }
        }

        void OnGUI()
        {
            scroll = EditorGUILayout.BeginScrollView(scroll);
            EditorGUILayout.LabelField("Importer un personnage HS2 dans Unity", EditorStyles.boldLabel);
            EditorGUILayout.HelpBox(
                "1) Choisis directement le dossier d'export HS2 (contenant manifest.json) — OU un dossier unity_export déjà cuit.\n" +
                "2) Si besoin, Unity lance Blender en arrière-plan (--background, sans ouvrir Blender) pour cuire les textures et générer le FBX riggé.\n" +
                "3) Le chemin de Blender.exe est mémorisé automatiquement.", MessageType.Info);

            EditorGUILayout.Space();
            EditorGUILayout.LabelField("Entrées", EditorStyles.boldLabel);
            using (new EditorGUILayout.HorizontalScope())
            {
                req.exportFolder = EditorGUILayout.TextField("Dossier HS2 / unity_export", req.exportFolder);
                if (GUILayout.Button("Parcourir…", GUILayout.Width(95))) BrowseExport();
            }
            using (new EditorGUILayout.HorizontalScope())
            {
                req.riggedFbxPath = EditorGUILayout.TextField("FBX riggé (optionnel)", req.riggedFbxPath);
                if (GUILayout.Button("Choisir…", GUILayout.Width(95))) BrowseRigged();
            }
            req.mode = (HS2ImportMode)EditorGUILayout.EnumPopup("Type d'import", req.mode);
            req.characterName = EditorGUILayout.TextField("Nom du personnage", req.characterName);
            req.targetFolder = EditorGUILayout.TextField("Dossier cible (Assets/…)", req.targetFolder);

            if (!string.IsNullOrEmpty(info)) EditorGUILayout.HelpBox(info, MessageType.None);
            bool hasRig = !string.IsNullOrWhiteSpace(req.riggedFbxPath) && File.Exists(req.riggedFbxPath);
            bool hasManifest = !string.IsNullOrEmpty(HS2CharacterImporter.FindManifest(req.exportFolder));
            if (req.mode != HS2ImportMode.Statique && !hasRig && req.autoGenerateRigged && hasManifest)
                EditorGUILayout.HelpBox("Aucun FBX riggé fourni : il sera généré automatiquement depuis manifest.json avec Blender (le premier import animé prend ~1,5 min en plus).", MessageType.None);
            else if (req.mode != HS2ImportMode.Statique && !hasRig)
                EditorGUILayout.HelpBox("Aucun FBX riggé valide. Avec Idle + LookAt coché l'import s'arrêtera ; sinon il sera statique. Sélectionne un *_Rigged.fbx ou active la génération Blender.", MessageType.Warning);
            else if (req.mode == HS2ImportMode.Statique)
                EditorGUILayout.HelpBox("Import statique : FBX *_Static.fbx + matériaux + prefab, sans Avatar/Idle/LookAtIK.", MessageType.None);

            EditorGUILayout.Space();
            EditorGUILayout.LabelField("Options", EditorStyles.boldLabel);
            req.addIdleLookAt = EditorGUILayout.ToggleLeft("Créer Idle + LookAtIK / HatanoMiwaLookAt", req.addIdleLookAt);
            req.configureMagicaCloth = EditorGUILayout.ToggleLeft("Configurer Magica Cloth 2 automatiquement (Cheveux + Jupe)", req.configureMagicaCloth);
            req.pruneUnusedSkirtBones = EditorGUILayout.ToggleLeft("Nettoyer tous les os inutilisés à l'export (vêtements, jupes, accessoires)", req.pruneUnusedSkirtBones);
            req.disableNamida = EditorGUILayout.ToggleLeft("Désactiver les larmes (o_namida) à l'import (par défaut)", req.disableNamida);
            req.autoBakeFromManifest = EditorGUILayout.ToggleLeft("Cuire automatiquement depuis manifest.json sans ouvrir Blender (--background)", req.autoBakeFromManifest);
            req.autoGenerateRigged = EditorGUILayout.ToggleLeft("Générer le FBX riggé depuis manifest.json si absent (Blender --background)", req.autoGenerateRigged);
            if (req.autoBakeFromManifest || req.autoGenerateRigged)
            {
                using (new EditorGUI.IndentLevelScope())
                {
                    using (new EditorGUILayout.HorizontalScope())
                    {
                        req.blenderExePath = EditorGUILayout.TextField("Blender.exe (mémorisé, vide = auto)", req.blenderExePath);
                        if (GUILayout.Button("Parcourir…", GUILayout.Width(95))) BrowseBlender();
                    }
                    using (new EditorGUILayout.HorizontalScope())
                    {
                        req.staticExporterScript = EditorGUILayout.TextField("Script cuisson textures", req.staticExporterScript);
                        if (GUILayout.Button("Parcourir…", GUILayout.Width(95))) BrowseStaticScript();
                    }
                    using (new EditorGUILayout.HorizontalScope())
                    {
                        req.riggedExporterScript = EditorGUILayout.TextField("Script export riggé", req.riggedExporterScript);
                        if (GUILayout.Button("Parcourir…", GUILayout.Width(95))) BrowseRiggedScript();
                    }
                }
            }
            req.addToScene = EditorGUILayout.ToggleLeft("Ajouter une instance à la scène courante", req.addToScene);
            if (req.addToScene)
            {
                using (new EditorGUI.IndentLevelScope())
                {
                    req.parent = EditorGUILayout.ObjectField("Parent (optionnel)", req.parent, typeof(Transform), true) as Transform;
                    req.scenePosition = EditorGUILayout.Vector3Field("Position", req.scenePosition);
                    req.sceneRotationY = EditorGUILayout.FloatField("Rotation Y", req.sceneRotationY);
                    req.saveScene = EditorGUILayout.ToggleLeft("Sauvegarder la scène à la fin", req.saveScene);
                }
            }

            EditorGUILayout.Space();
            using (new EditorGUI.DisabledScope(EditorApplication.isPlayingOrWillChangePlaymode))
            {
                if (GUILayout.Button("Importer le personnage", GUILayout.Height(34f))) DoImport();
            }
            if (EditorApplication.isPlaying) EditorGUILayout.HelpBox("Quitter le mode Play pour importer.", MessageType.Warning);

            if (last != null)
            {
                EditorGUILayout.Space();
                EditorGUILayout.LabelField("Résultat", EditorStyles.boldLabel);
                EditorGUILayout.HelpBox(last.message, last.success ? MessageType.Info : MessageType.Error);
                if (last.success)
                {
                    EditorGUILayout.LabelField("Mode", last.mode);
                    EditorGUILayout.LabelField("Textures / matériaux / renderers", last.textures + " / " + last.materials + " / " + last.renderers + " (" + last.skinnedRenderers + " skinned)");
                    if (last.avatarName != "") EditorGUILayout.LabelField("Avatar", last.avatarName + " — valid=" + last.avatarValid + ", human=" + last.avatarHuman + " — head=" + last.headBone + ", eyes=" + last.leftEyeBone + "/" + last.rightEyeBone);
                    EditorGUILayout.LabelField("Prefab", last.prefabPath);
                    foreach (var s in last.steps) EditorGUILayout.LabelField("• " + s, EditorStyles.miniLabel);
                }
                foreach (var w in last.warnings) EditorGUILayout.HelpBox("Avertissement : " + w, MessageType.Warning);
            }
            EditorGUILayout.EndScrollView();
        }

        void DoImport()
        {
            req.exportFolder = req.exportFolder.Trim();
            req.riggedFbxPath = req.riggedFbxPath.Trim();
            req.characterName = HS2CharacterImporter.SanitizeName(req.characterName);
            req.targetFolder = req.targetFolder.Trim();
            EditorPrefs.SetString("HS2Unity.LastExportFolder", req.exportFolder);
            EditorPrefs.SetString("HS2Unity.LastRiggedFbx", req.riggedFbxPath);
            EditorPrefs.SetString("HS2Unity.BlenderExePath", req.blenderExePath ?? "");
            EditorPrefs.SetString("HS2Unity.StaticExporterScript", req.staticExporterScript ?? "");
            EditorPrefs.SetString("HS2Unity.RiggedExporterScript", req.riggedExporterScript ?? "");
            EditorPrefs.SetBool("HS2Unity.AutoBakeFromManifest", req.autoBakeFromManifest);
            EditorPrefs.SetBool("HS2Unity.ConfigureMagicaCloth", req.configureMagicaCloth);
            EditorPrefs.SetBool("HS2Unity.DisableNamida", req.disableNamida);
            EditorPrefs.SetBool("HS2Unity.PruneUnusedSkirtBones", req.pruneUnusedSkirtBones);
            last = HS2CharacterImporter.Import(req);
            Repaint();
            if (last.success)
            {
                if (!string.IsNullOrEmpty(last.prefabPath))
                {
                    var p = AssetDatabase.LoadAssetAtPath<GameObject>(last.prefabPath);
                    if (p != null) EditorGUIUtility.PingObject(p);
                }
            }
            else
            {
                EditorUtility.DisplayDialog("Import HS2", "Échec de l'import :\n\n" + last.message, "OK");
            }
        }
    }
}

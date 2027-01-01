using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine.SceneManagement;

namespace HS2Unity
{
    /// <summary>
    /// Vérifie que les optimisations VR v1.3.5 sont bien appliquées sur les personnages HS2 importés :
    ///   - Animator.CullingMode.CullUpdateTransforms + SkinnedMeshRenderer.updateWhenOffscreen = false ;
    ///   - ombres désactivées sur les cheveux et les parties cachées/petites (même règle que l'importeur) ;
    ///   - maxTextureSize hiérarchisé (2048 héros / 1024 standard / 512 petit) ;
    ///   - HS2LipSyncController.maxActiveDistance (6 m) ;
    ///   - Magica Cloth 2 : cameraCullingMode=AnimatorLinkage, AutomaticRenderer, distanceCullingLength.use=true (7 m).
    /// Menu : GameObject > HS2 > Vérifier les optimisations VR. Le mode "Vérifier + corriger" applique
    /// réellement les corrections (prefabs sauvegardés, scène marquée dirty) puis revérifie.
    /// </summary>
    public static class HS2VRVerify
    {
        const int HeroTexMax = 2048;
        const int StandardTexMax = 1024;
        const int TinyTexMax = 512;
        const float LipSyncMaxActiveDistance = 6f;
        const float ClothDistanceCulling = 7f;

        class Finding { public string level; public string character; public string item; public string message; }

        class Target
        {
            public GameObject go;
            public string label;
            public string context;   // "scene" ou "prefab"
            public string assetPath;
            public bool isPrefab;
        }

        [MenuItem("GameObject/HS2/Vérifier les optimisations VR", false, 12)]
        public static void VerifyMenu() { VerifyAll(false); }

        [MenuItem("GameObject/HS2/Vérifier + corriger les optimisations VR", false, 13)]
        public static void VerifyAndFixMenu() { VerifyAll(true); }

        [MenuItem("GameObject/HS2/Vérifier les optimisations VR (sélection)", false, 14)]
        public static void VerifySelectedMenu() { VerifySelected(false); }

        [MenuItem("GameObject/HS2/Vérifier + corriger les optimisations VR (sélection)", false, 15)]
        public static void VerifyAndFixSelectedMenu() { VerifySelected(true); }

        // Type MC2 résolu par réflexion (le package peut être absent).
        static readonly Type MC2Type = ResolveTypeByName("MagicaCloth2.MagicaCloth",
            new[] { "MagicaClothV2", "Assembly-CSharp" });
        static readonly Type LipSyncType = ResolveTypeByName("HS2Importer.HS2LipSyncController",
            new[] { "Assembly-CSharp", "Assembly-CSharp-Editor" });

        static Type ResolveTypeByName(string fullName, string[] preferredAssemblies)
        {
            foreach (var name in preferredAssemblies)
            {
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    if (!string.Equals(asm.GetName().Name, name, StringComparison.Ordinal)) continue;
                    try
                    {
                        var t = asm.GetType(fullName);
                        if (t != null) return t;
                    }
                    catch { }
                }
            }
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                try
                {
                    var t = asm.GetType(fullName);
                    if (t != null) return t;
                }
                catch { }
            }
            return Type.GetType(fullName);
        }

        static object GetAnyMember(object target, params string[] names)
        {
            if (target == null) return null;
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            foreach (var name in names)
            {
                var f = target.GetType().GetField(name, bf);
                if (f != null) return f.GetValue(target);
                var p = target.GetType().GetProperty(name, bf);
                if (p != null && p.CanRead) return p.GetValue(target);
            }
            return null;
        }

        static bool SetAnyMember(object target, string name, object value)
        {
            if (target == null) return false;
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var f = target.GetType().GetField(name, bf);
            if (f != null)
            {
                if (Equals(f.GetValue(target), value)) return false;
                f.SetValue(target, value);
                return true;
            }
            var p = target.GetType().GetProperty(name, bf);
            if (p != null && p.CanWrite)
            {
                if (Equals(p.GetValue(target), value)) return false;
                p.SetValue(target, value);
                return true;
            }
            return false;
        }

        static bool SetEnumMember(object target, string fieldName, string enumValueName)
        {
            if (target == null) return false;
            var f = target.GetType().GetField(fieldName, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (f == null || !f.FieldType.IsEnum) return false;
            var value = Enum.Parse(f.FieldType, enumValueName);
            if (Equals(f.GetValue(target), value)) return false;
            f.SetValue(target, value);
            return true;
        }

        static void InvokeDataValidate(object target)
        {
            if (target == null) return;
            try
            {
                var m = target.GetType().GetMethod("DataValidate", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance, null, Type.EmptyTypes, null);
                if (m != null) m.Invoke(target, null);
            }
            catch { }
        }

        public static object VerifyAll(bool apply = false)
        {
            return RunForTargets(GetCharacters(), apply);
        }

        /// <summary>Vérifie (et corrige éventuellement) le personnage sélectionné dans la Hierarchy ou le Project.</summary>
        public static object VerifySelected(bool apply = false)
        {
            var selected = Selection.activeGameObject;
            if (selected == null)
            {
                Debug.LogWarning("[HS2VRVerify] Sélectionne un personnage HS2 (objet de scène ou prefab) puis relance.");
                return new { error = "Aucune sélection" };
            }
            var target = MakeTarget(selected);
            if (target == null)
            {
                Debug.LogWarning("[HS2VRVerify] L'objet sélectionné n'est pas un personnage HS2 importé (Animator + >3 SkinnedMeshRenderer).");
                return new { error = "Sélection non reconnue comme personnage HS2" };
            }
            return RunForTargets(new List<Target> { target }, apply);
        }

        /// <summary>Vérifie (et corrige éventuellement) un prefab par son chemin d'asset.</summary>
        public static object VerifyAsset(string assetPath, bool apply = false)
        {
            var go = AssetDatabase.LoadAssetAtPath<GameObject>(assetPath);
            var target = MakeTarget(go);
            if (target == null) return new { error = "Prefab HS2 introuvable ou invalide : " + assetPath };
            return RunForTargets(new List<Target> { target }, apply);
        }

        static object RunForTargets(List<Target> targets, bool apply)
        {
            if (!apply) return BuildReport(targets, null);
            var fixes = ApplyFixes(targets);
            // Revérification réelle après correction (relit les prefabs sauvegardés + la scène).
            var after = new List<Target>();
            foreach (var t in targets)
            {
                var go = t.isPrefab ? AssetDatabase.LoadAssetAtPath<GameObject>(t.assetPath) : t.go;
                var nt = MakeTarget(go);
                if (nt != null) after.Add(nt);
            }
            return BuildReport(after, fixes);
        }

        static object BuildReport(List<Target> targets, List<string> fixes)
        {
            var findings = new List<Finding>();
            foreach (var t in targets)
            {
                CheckAnimator(t, findings);
                CheckRenderers(t, findings);
                CheckTextures(t, findings);
                CheckLipSync(t, findings);
                if (MC2Type != null) CheckMagicaCloth(t, findings);
            }

            int ok = findings.Count(f => f.level == "ok");
            int warn = findings.Count(f => f.level == "warn");
            int error = findings.Count(f => f.level == "error");
            var report = new
            {
                verifie = targets.Count,
                scenes = targets.Count(t => t.context == "scene"),
                prefabs = targets.Count(t => t.context == "prefab"),
                ok,
                warn,
                error,
                applied = fixes != null,
                fixes = fixes ?? new List<string>(),
                findings = findings.ToArray(),
            };

            Debug.Log($"[HS2VRVerify] {targets.Count} cible(s) ({report.scenes} scène, {report.prefabs} prefab) : {ok} OK, {warn} warning, {error} erreur");
            foreach (var f in findings)
            {
                if (f.level == "ok") continue;
                Debug.Log($"[HS2VRVerify] [{f.level}] {f.character} :: {f.item} :: {f.message}");
            }
            if (fixes != null)
            {
                foreach (var fix in fixes) Debug.Log("[HS2VRVerify] corrigé : " + fix);
            }
            return report;
        }

        static List<Target> GetCharacters()
        {
            var res = new List<Target>();
            var sceneSeen = new HashSet<GameObject>();
            var activeScene = SceneManager.GetActiveScene();

            // Instances présentes dans la scène active uniquement : Resources.FindObjectsOfTypeAll
            // peut renvoyer des scènes de prévisualisation (LoadPrefabContents, anciens tests).
            List<GameObject> sceneRoots = new List<GameObject>();
            if (activeScene.IsValid() && activeScene.isLoaded)
                sceneRoots.AddRange(activeScene.GetRootGameObjects());
            foreach (var root in sceneRoots)
            {
                foreach (var an in root.GetComponentsInChildren<Animator>(true))
                {
                    var go = an.gameObject;
                    if (!IsImportedCharacter(go)) continue;
                    if (!sceneSeen.Add(go)) continue;
                    var path = activeScene.path;
                    res.Add(new Target
                    {
                        go = go,
                        context = "scene",
                        label = "scene:" + (string.IsNullOrEmpty(path) ? activeScene.name : Path.GetFileNameWithoutExtension(path)) + "/" + HierarchyPath(go.transform),
                    });
                }
            }

            // Assets de prefabs non instanciés (ou à vérifier indépendamment).
            foreach (var guid in AssetDatabase.FindAssets("t:Prefab"))
            {
                var path = AssetDatabase.GUIDToAssetPath(guid);
                if (!path.EndsWith("_NPC_Rigged.prefab", StringComparison.OrdinalIgnoreCase)) continue;
                var go = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                if (go == null || !IsImportedCharacter(go)) continue;
                res.Add(new Target
                {
                    go = go,
                    context = "prefab",
                    label = "prefab:" + path,
                    assetPath = path,
                    isPrefab = true,
                });
            }
            return res;
        }

        static string HierarchyPath(Transform t)
        {
            var s = t.name;
            while (t.parent != null)
            {
                t = t.parent;
                s = t.name + "/" + s;
            }
            return s;
        }

        static Target MakeTarget(GameObject go)
        {
            if (go == null) return null;
            var root = go;
            while (root.GetComponent<Animator>() == null && root.transform.parent != null)
                root = root.transform.parent.gameObject;
            if (!IsImportedCharacter(root)) return null;

            if (EditorUtility.IsPersistent(root))
            {
                var path = AssetDatabase.GetAssetPath(root);
                if (string.IsNullOrEmpty(path) || !path.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase)) return null;
                return new Target
                {
                    go = root,
                    context = "prefab",
                    label = "prefab:" + path,
                    assetPath = path,
                    isPrefab = true,
                };
            }

            return new Target
            {
                go = root,
                context = "scene",
                label = "scene:" + (string.IsNullOrEmpty(root.scene.path) ? root.scene.name : Path.GetFileNameWithoutExtension(root.scene.path)) + "/" + HierarchyPath(root.transform),
            };
        }

        static bool IsImportedCharacter(GameObject go)
        {
            return go != null
                   && go.GetComponent<Animator>() != null
                   && go.GetComponentsInChildren<SkinnedMeshRenderer>(true).Length > 3;
        }

        static void CheckAnimator(Target t, List<Finding> res)
        {
            var an = t.go.GetComponent<Animator>();
            if (an == null) { res.Add(F("error", t.label, "Animator", "pas d'Animator")); return; }
            if (an.cullingMode == AnimatorCullingMode.CullUpdateTransforms)
                res.Add(F("ok", t.label, "Animator.CullingMode", "CullUpdateTransforms"));
            else
                res.Add(F("warn", t.label, "Animator.CullingMode", $"attendu CullUpdateTransforms, trouvé {an.cullingMode}"));
        }

        static void CheckRenderers(Target t, List<Finding> res)
        {
            var smrs = t.go.GetComponentsInChildren<SkinnedMeshRenderer>(true);
            var off = smrs.Count(s => s.updateWhenOffscreen);
            if (off == 0) res.Add(F("ok", t.label, "SMR.updateWhenOffscreen", "false partout (frustum culling OK)"));
            else res.Add(F("warn", t.label, "SMR.updateWhenOffscreen", $"{off}/{smrs.Length} à true"));

            int hidden = smrs.Count(s => IsHiddenPart(s.gameObject.name));
            int wrong = smrs.Count(s => IsHiddenPart(s.gameObject.name) && s.shadowCastingMode != ShadowCastingMode.Off);
            if (wrong == 0) res.Add(F("ok", t.label, "ombres (cheveux + parties cachées)", $"{hidden} parties cachées sans ombre"));
            else res.Add(F("warn", t.label, "ombres (cheveux + parties cachées)", $"{wrong}/{hidden} parties cachées projettent encore des ombres"));
        }

        // Même règle que HS2CharacterImporter.hiddenShadow (v1.3.5).
        static bool IsHairForShading(string n)
        {
            return (n.StartsWith("cf_O_hair") || n.StartsWith("ChildOf"))
                   && !n.EndsWith("_acs", StringComparison.OrdinalIgnoreCase);
        }

        static bool IsHiddenPart(string n)
        {
            if (string.IsNullOrEmpty(n)) return false;
            return IsHairForShading(n)
                   || n == "o_eyelashes" || n == "o_eyeshadow" || n == "o_namida"
                   || n == "o_tooth" || n == "o_tang" || n.StartsWith("o_eyebase")
                   || n.StartsWith("o_bra_") || n.StartsWith("o_shorts_") || n.StartsWith("o_panst_")
                   || n.Equals("hairpin", StringComparison.OrdinalIgnoreCase);
        }

        static string TextureSlug(string assetPath)
        {
            var name = Path.GetFileNameWithoutExtension(assetPath);
            if (name.StartsWith("BM_", StringComparison.OrdinalIgnoreCase)) name = name.Substring(3);
            return name;
        }

        static bool IsHero(string slug) => slug == "o_head" || slug == "o_body_cf" || slug == "o_eyelashes";
        static bool IsTiny(string slug) => slug == "o_tang" || slug == "o_tooth" || slug == "o_eyeshadow" || slug == "o_namida" || slug.StartsWith("o_eyebase");
        static int ExpectedTextureMax(string slug) => IsHero(slug) ? HeroTexMax : (IsTiny(slug) ? TinyTexMax : StandardTexMax);

        static List<string> CollectTexturePaths(GameObject root)
        {
            var paths = new List<string>();
            var seen = new HashSet<string>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                if (r == null) continue;
                foreach (var m in r.sharedMaterials)
                {
                    if (m == null || m.mainTexture == null) continue;
                    var p = AssetDatabase.GetAssetPath(m.mainTexture);
                    if (string.IsNullOrEmpty(p)) continue;
                    if (seen.Add(p)) paths.Add(p);
                }
            }
            return paths;
        }

        static void CheckTextures(Target t, List<Finding> res)
        {
            var texPaths = CollectTexturePaths(t.go);
            int bad = 0;
            foreach (var p in texPaths)
            {
                var imp = AssetImporter.GetAtPath(p) as TextureImporter;
                if (imp == null) continue;
                int expected = ExpectedTextureMax(TextureSlug(p));
                if (imp.maxTextureSize > expected) bad++;
            }
            if (bad == 0) res.Add(F("ok", t.label, "maxTextureSize", $"hiérarchie OK ({texPaths.Count} textures)"));
            else res.Add(F("warn", t.label, "maxTextureSize", $"{bad} texture(s) au-dessus de la limite attendue"));
        }

        static void CheckLipSync(Target t, List<Finding> res)
        {
            if (LipSyncType == null) { res.Add(F("warn", t.label, "HS2LipSyncController", "type introuvable (assembly non chargée)")); return; }
            var ls = t.go.GetComponentInChildren(LipSyncType, true);
            if (ls == null) { res.Add(F("warn", t.label, "HS2LipSyncController", "component absent")); return; }
            var f = LipSyncType.GetField("maxActiveDistance");
            if (f == null) { res.Add(F("warn", t.label, "HS2LipSyncController.maxActiveDistance", "champ introuvable")); return; }
            float v = (float)f.GetValue(ls);
            if (Math.Abs(v - LipSyncMaxActiveDistance) < 0.001f) res.Add(F("ok", t.label, "HS2LipSyncController.maxActiveDistance", "6 m"));
            else res.Add(F("warn", t.label, "HS2LipSyncController.maxActiveDistance", $"attendu 6 m, trouvé {v}"));
        }

        static void CheckMagicaCloth(Target t, List<Finding> res)
        {
            var cloths = t.go.GetComponentsInChildren(MC2Type, true);
            if (cloths.Length == 0) { res.Add(F("ok", t.label, "MagicaCloth2", "aucun cloth (rien à vérifier)")); return; }
            foreach (var c in cloths)
            {
                object data = GetAnyMember(c, "SerializeData", "serializeData", "clothSerializeData");
                if (data == null) { res.Add(F("warn", t.label, "MagicaCloth2", "SerializeData introuvable")); continue; }
                var cull = GetAnyMember(data, "cullingSettings");
                if (cull == null) { res.Add(F("warn", t.label, "MagicaCloth2.cullingSettings", "introuvable")); continue; }
                string mode = GetAnyMember(cull, "cameraCullingMode")?.ToString();
                string method = GetAnyMember(cull, "cameraCullingMethod")?.ToString();
                var dl = GetAnyMember(cull, "distanceCullingLength");
                bool use = dl != null && (bool)(GetAnyMember(dl, "use") ?? false);
                float dist = dl != null ? (float)(GetAnyMember(dl, "value") ?? 0f) : 0f;
                bool ok = mode == "AnimatorLinkage" && method == "AutomaticRenderer" && use && Math.Abs(dist - ClothDistanceCulling) < 0.01f;
                if (ok) res.Add(F("ok", t.label, "MagicaCloth2", $"{c.name}: {mode}/{method}, distance {dist} m"));
                else res.Add(F("warn", t.label, "MagicaCloth2", $"{c.name}: attendu AnimatorLinkage/AutomaticRenderer/use {ClothDistanceCulling} m, trouvé {mode}/{method}/use={use} {dist} m"));
            }
        }

        static Finding F(string lvl, string ch, string it, string msg) => new Finding { level = lvl, character = ch, item = it, message = msg };

        // Applique toutes les corrections réalisables hors Play, sur les prefabs (sauvegardés) et les instances de scène.
        static List<string> ApplyFixes(List<Target> targets)
        {
            var fixes = new List<string>();
            foreach (var t in targets)
            {
                if (t.isPrefab)
                {
                    var root = PrefabUtility.LoadPrefabContents(t.assetPath);
                    if (root == null) continue;
                    try
                    {
                        FixObject(root, t.label, false, fixes);
                        PrefabUtility.SaveAsPrefabAsset(root, t.assetPath);
                    }
                    finally
                    {
                        PrefabUtility.UnloadPrefabContents(root);
                    }
                }
                else
                {
                    FixObject(t.go, t.label, true, fixes);
                }
            }
            FixTextures(targets, fixes);
            if (EditorSceneManager.GetActiveScene().isDirty)
                Debug.LogWarning("[HS2VRVerify] Scène modifiée : enregistre-la (Ctrl+S) pour conserver les corrections.");
            return fixes;
        }

        static void FixObject(GameObject root, string label, bool recordUndo, List<string> fixes)
        {
            var an = root.GetComponent<Animator>();
            if (an != null && an.cullingMode != AnimatorCullingMode.CullUpdateTransforms)
            {
                if (recordUndo) Undo.RecordObject(an, "HS2 VR optimization");
                an.cullingMode = AnimatorCullingMode.CullUpdateTransforms;
                EditorUtility.SetDirty(an);
                fixes.Add(label + " : Animator.CullingMode");
            }

            var smrs = root.GetComponentsInChildren<SkinnedMeshRenderer>(true);
            int changedRenderers = 0;
            int changedShadows = 0;
            foreach (var s in smrs)
            {
                if (s.updateWhenOffscreen)
                {
                    if (recordUndo) Undo.RecordObject(s, "HS2 VR optimization");
                    s.updateWhenOffscreen = false;
                    EditorUtility.SetDirty(s);
                    changedRenderers++;
                }
                if (IsHiddenPart(s.gameObject.name) && s.shadowCastingMode != ShadowCastingMode.Off)
                {
                    if (recordUndo) Undo.RecordObject(s, "HS2 VR optimization");
                    s.shadowCastingMode = ShadowCastingMode.Off;
                    EditorUtility.SetDirty(s);
                    changedShadows++;
                }
            }
            if (changedRenderers > 0) fixes.Add(label + " : updateWhenOffscreen=false (" + changedRenderers + ")");
            if (changedShadows > 0) fixes.Add(label + " : ombres désactivées (" + changedShadows + ")");

            if (LipSyncType != null)
            {
                var ls = root.GetComponentInChildren(LipSyncType, true);
                if (ls != null)
                {
                    var f = LipSyncType.GetField("maxActiveDistance");
                    if (f != null)
                    {
                        float cur = (float)f.GetValue(ls);
                        if (Math.Abs(cur - LipSyncMaxActiveDistance) > 0.001f)
                        {
                            if (recordUndo) Undo.RecordObject(ls, "HS2 VR optimization");
                            f.SetValue(ls, LipSyncMaxActiveDistance);
                            EditorUtility.SetDirty(ls);
                            fixes.Add(label + " : maxActiveDistance=" + LipSyncMaxActiveDistance);
                        }
                    }
                }
            }

            if (MC2Type != null)
            {
                foreach (var c in root.GetComponentsInChildren(MC2Type, true))
                {
                    var data = GetAnyMember(c, "SerializeData", "serializeData", "clothSerializeData");
                    if (data == null) continue;
                    var cull = GetAnyMember(data, "cullingSettings");
                    if (cull == null) continue;
                    if (recordUndo) Undo.RecordObject(c, "HS2 VR optimization");
                    bool changed = false;
                    changed |= SetEnumMember(cull, "cameraCullingMode", "AnimatorLinkage");
                    changed |= SetEnumMember(cull, "cameraCullingMethod", "AutomaticRenderer");
                    var dl = GetAnyMember(cull, "distanceCullingLength");
                    if (dl != null)
                    {
                        changed |= SetAnyMember(dl, "use", true);
                        changed |= SetAnyMember(dl, "value", ClothDistanceCulling);
                    }
                    changed |= SetAnyMember(cull, "distanceCullingFadeRatio", 0.25f);
                    if (changed)
                    {
                        InvokeDataValidate(cull);
                        EditorUtility.SetDirty(c);
                        fixes.Add(label + " : MagicaCloth2 culling (" + c.name + ")");
                    }
                }
            }

            if (recordUndo) EditorSceneManager.MarkSceneDirty(root.scene);
        }

        static void FixTextures(List<Target> targets, List<string> fixes)
        {
            var seen = new HashSet<string>();
            foreach (var t in targets)
            {
                var root = t.isPrefab ? AssetDatabase.LoadAssetAtPath<GameObject>(t.assetPath) : t.go;
                if (root == null) continue;
                foreach (var p in CollectTexturePaths(root))
                {
                    if (!seen.Add(p)) continue;
                    var imp = AssetImporter.GetAtPath(p) as TextureImporter;
                    if (imp == null) continue;
                    int expected = ExpectedTextureMax(TextureSlug(p));
                    if (imp.maxTextureSize > expected)
                    {
                        imp.maxTextureSize = expected;
                        imp.SaveAndReimport();
                        fixes.Add("texture " + p + " : maxTextureSize=" + expected);
                    }
                }
            }
        }
    }
}

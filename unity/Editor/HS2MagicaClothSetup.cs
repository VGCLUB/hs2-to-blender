using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace HS2Importer
{
    /// <summary>
    /// Configuration automatique de Magica Cloth 2 (BoneCloth + MagicaCapsuleCollider)
    /// pour les cheveux et jupes des personnages Honey Select 2 importes dans Unity.
    /// 100 % sans dependance dure a la compilation : compile meme si Magica Cloth 2 n'est pas installe.
    /// </summary>
    public static class HS2MagicaClothSetup
    {
        static Type FindType(string fullName)
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                var t = asm.GetType(fullName, false);
                if (t != null) return t;
            }
            return null;
        }

        public static bool IsMagicaClothInstalled()
        {
            return FindType("MagicaCloth2.MagicaCloth") != null
                && FindType("MagicaCloth2.MagicaCapsuleCollider") != null;
        }

        [MenuItem("Tools/HS2/Configurer Magica Cloth 2 (Cheveux + Jupe)")]
        public static void SetupSelected()
        {
            var go = Selection.activeGameObject;
            if (go == null)
            {
                EditorUtility.DisplayDialog("HS2 Magica Cloth 2", "Selectionne d'abord un personnage HS2 dans la Hierarchy.", "OK");
                return;
            }
            string report = ApplyToCharacter(go, alsoSavePrefab: true);
            Debug.Log("[HS2MagicaClothSetup]\n" + report);
        }

        public static string ApplyToCharacter(GameObject root, bool alsoSavePrefab = true)
        {
            if (root == null) return "Objet null.";
            if (!IsMagicaClothInstalled())
                return "Magica Cloth 2 non installé dans ce projet (étape ignorée).";

            string prefabPath = PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(root);
            if (alsoSavePrefab && !string.IsNullOrEmpty(prefabPath))
            {
                var prefabRoot = PrefabUtility.LoadPrefabContents(prefabPath);
                string res = ApplyInternal(prefabRoot);
                PrefabUtility.SaveAsPrefabAsset(prefabRoot, prefabPath);
                PrefabUtility.UnloadPrefabContents(prefabRoot);
                return $"Prefab mis a jour ({prefabPath}) :\n{res}";
            }
            else
            {
                string res = ApplyInternal(root);
                EditorUtility.SetDirty(root);
                return $"Scene object mis a jour ({root.name}) :\n{res}";
            }
        }

        // --- Helpers reflection pour MagicaCloth2 ---

        static void SetMember(object target, string name, object value)
        {
            if (target == null) return;
            var t = target.GetType();
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var f = t.GetField(name, bf);
            if (f != null) { f.SetValue(target, value); return; }
            var p = t.GetProperty(name, bf);
            if (p != null && p.CanWrite) { p.SetValue(target, value); return; }
        }

        static object GetMember(object target, string name)
        {
            if (target == null) return null;
            var t = target.GetType();
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var f = t.GetField(name, bf);
            if (f != null) return f.GetValue(target);
            var p = t.GetProperty(name, bf);
            if (p != null && p.CanRead) return p.GetValue(target);
            return null;
        }

        static void CallMethod(object target, string name, params object[] args)
        {
            if (target == null) return;
            var t = target.GetType();
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var methods = t.GetMethods(bf).Where(m => m.Name == name && m.GetParameters().Length == args.Length).ToArray();
            if (methods.Length > 0) methods[0].Invoke(target, args);
        }

        static void SetCurveValue(object parent, string fieldName, float val)
        {
            var curveObj = GetMember(parent, fieldName);
            if (curveObj != null) CallMethod(curveObj, "SetValue", val);
        }

        static void SetEnumMember(object target, string fieldName, string enumValueName)
        {
            if (target == null) return;
            var t = target.GetType();
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            var f = t.GetField(fieldName, bf);
            if (f != null && f.FieldType.IsEnum)
            {
                f.SetValue(target, Enum.Parse(f.FieldType, enumValueName));
                return;
            }
            var p = t.GetProperty(fieldName, bf);
            if (p != null && p.PropertyType.IsEnum && p.CanWrite)
            {
                p.SetValue(target, Enum.Parse(p.PropertyType, enumValueName));
            }
        }

        static void SetTypedList(object target, string fieldName, Type elementType, IEnumerable items)
        {
            var listType = typeof(List<>).MakeGenericType(elementType);
            var list = (IList)Activator.CreateInstance(listType);
            foreach (var it in items) list.Add(it);
            SetMember(target, fieldName, list);
        }

        static string ApplyInternal(GameObject root)
        {
            var mcType = FindType("MagicaCloth2.MagicaCloth");
            var capType = FindType("MagicaCloth2.MagicaCapsuleCollider");
            var colBaseType = FindType("MagicaCloth2.ColliderComponent");
            if (mcType == null || capType == null || colBaseType == null)
                return "Magica Cloth 2 introuvable.";

            var anim = root.GetComponentInChildren<Animator>();
            if (anim == null || !anim.isHuman)
                return "Animator Humanoid introuvable sur " + root.name;

            // 1. Nettoyer d'anciens colliders/cloths MC2 generes par cet outil
            var toRemove = new List<GameObject>();
            foreach (var t in root.GetComponentsInChildren<Transform>(true))
            {
                if (t == root.transform) continue;
                if (t.name.StartsWith("MC2_Col_") || t.name == "MC2_Hair" || t.name == "MC2_Hair_Back" || t.name == "MC2_Hair_Front" || t.name == "MC2_Skirt")
                    toRemove.Add(t.gameObject);
            }
            foreach (var g in toRemove)
                if (g != null) UnityEngine.Object.DestroyImmediate(g);

            // 2. Creer les MagicaCapsuleColliders sur le corps
            var backHairColliders = new List<Component>();
            var frontHairColliders = new List<Component>();
            var lowerColliders = new List<Component>();

            var head = anim.GetBoneTransform(HumanBodyBones.Head);
            var neck = anim.GetBoneTransform(HumanBodyBones.Neck);
            var upperChest = anim.GetBoneTransform(HumanBodyBones.UpperChest);
            var chest = anim.GetBoneTransform(HumanBodyBones.Chest);
            var spine = anim.GetBoneTransform(HumanBodyBones.Spine);
            var hips = anim.GetBoneTransform(HumanBodyBones.Hips);
            var lArm = anim.GetBoneTransform(HumanBodyBones.LeftUpperArm);
            var lFore = anim.GetBoneTransform(HumanBodyBones.LeftLowerArm);
            var rArm = anim.GetBoneTransform(HumanBodyBones.RightUpperArm);
            var rFore = anim.GetBoneTransform(HumanBodyBones.RightLowerArm);
            var lLeg = anim.GetBoneTransform(HumanBodyBones.LeftUpperLeg);
            var lKnee = anim.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
            var rLeg = anim.GetBoneTransform(HumanBodyBones.RightUpperLeg);
            var rKnee = anim.GetBoneTransform(HumanBodyBones.RightLowerLeg);

            if (head != null)
            {
                Vector3 upDir = root.transform.up;
                Vector3 fwdDir = root.transform.forward;
                Vector3 p0 = head.position + upDir * 0.055f + fwdDir * 0.005f;
                Vector3 p1 = head.position + upDir * 0.105f - fwdDir * 0.005f;
                backHairColliders.Add(CreateCapsuleBetween(capType, head, "MC2_Col_Head", p0, p1, 0.075f, 0.075f));
            }
            if (neck != null && head != null)
            {
                var c = CreateCapsuleBetween(capType, neck, "MC2_Col_Neck", neck.position, head.position + root.transform.up * 0.01f, 0.042f, 0.040f);
                backHairColliders.Add(c);
                frontHairColliders.Add(c);
            }
            if (upperChest != null)
            {
                Vector3 upDir = root.transform.up;
                Vector3 fwdDir = root.transform.forward;
                Vector3 basePos = chest != null ? chest.position : upperChest.position - upDir * 0.07f;
                Vector3 topPos = neck != null ? neck.position - upDir * 0.02f : upperChest.position + upDir * 0.08f;
                var c = CreateCapsuleBetween(capType, upperChest, "MC2_Col_UpperChest", basePos + fwdDir * 0.01f, topPos + fwdDir * 0.005f, 0.095f, 0.085f);
                backHairColliders.Add(c);
                frontHairColliders.Add(c);
                if (lArm != null && rArm != null)
                {
                    Vector3 shL = lArm.position + upDir * 0.005f;
                    Vector3 shR = rArm.position + upDir * 0.005f;
                    var sc = CreateCapsuleBetween(capType, upperChest, "MC2_Col_Shoulders", shL, shR, 0.052f, 0.052f);
                    backHairColliders.Add(sc);
                    frontHairColliders.Add(sc);
                }
            }
            if (chest != null && spine != null)
            {
                var c = CreateCapsuleBetween(capType, chest, "MC2_Col_Chest", spine.position, chest.position + root.transform.up * 0.05f, 0.095f, 0.098f);
                backHairColliders.Add(c);
                frontHairColliders.Add(c);
            }
            if (spine != null && hips != null)
            {
                backHairColliders.Add(CreateCapsuleBetween(capType, spine, "MC2_Col_Spine", hips.position, spine.position + root.transform.up * 0.07f, 0.105f, 0.095f));
            }
            if (lArm != null && lFore != null)
            {
                var c = CreateCapsuleBetween(capType, lArm, "MC2_Col_LeftArm", lArm.position, lFore.position, 0.042f, 0.036f);
                backHairColliders.Add(c);
                frontHairColliders.Add(c);
            }
            if (rArm != null && rFore != null)
            {
                var c = CreateCapsuleBetween(capType, rArm, "MC2_Col_RightArm", rArm.position, rFore.position, 0.042f, 0.036f);
                backHairColliders.Add(c);
                frontHairColliders.Add(c);
            }
            if (hips != null)
            {
                Vector3 upDir = root.transform.up;
                var hipsCol = CreateCapsuleBetween(capType, hips, "MC2_Col_Hips", hips.position - upDir * 0.07f, hips.position + upDir * 0.04f, 0.118f, 0.108f);
                lowerColliders.Add(hipsCol);
                backHairColliders.Add(hipsCol);
            }
            if (lLeg != null && lKnee != null)
                lowerColliders.Add(CreateCapsuleBetween(capType, lLeg, "MC2_Col_LeftThigh", lLeg.position, Vector3.Lerp(lLeg.position, lKnee.position, 0.72f), 0.065f, 0.052f));
            if (rLeg != null && rKnee != null)
                lowerColliders.Add(CreateCapsuleBetween(capType, rLeg, "MC2_Col_RightThigh", rLeg.position, Vector3.Lerp(rLeg.position, rKnee.position, 0.72f), 0.065f, 0.052f));

            // 3. Detecter les racines d'os cheveux et jupes reellement utilisees par les SkinnedMeshRenderers
            var activeBones = CollectActiveBones(root);
            var hairRoots = new List<Transform>();
            var skirtRoots = new List<Transform>();

            foreach (var t in root.GetComponentsInChildren<Transform>(true))
            {
                if (t.childCount == 0) continue;
                string n = t.name.ToLowerInvariant();
                if (n.StartsWith("o_") || n.StartsWith("cf_o_") || n.StartsWith("mc2_")) continue;

                bool isHairChain = (n.StartsWith("hair") && char.IsDigit(n[n.Length - 1]))
                                   || (n.Contains("hair") && !n.Contains("root") && !n.StartsWith("ct_") && !n.StartsWith("c_n_j_") && !n.StartsWith("c_l_hair") && !n.Contains("_bca") && !n.Contains("_top"));
                if (isHairChain && !ContainsSkullCapBone(t) && HasActiveBoneInSubtree(t, activeBones))
                {
                    string pn = t.parent != null ? t.parent.name.ToLowerInvariant() : "";
                    bool parentIsHairChain = (pn.StartsWith("hair") && char.IsDigit(pn[pn.Length - 1]))
                                             || (pn.Contains("hair") && !pn.Contains("root") && !pn.StartsWith("ct_") && !pn.StartsWith("c_n_j_") && !pn.StartsWith("c_l_hair") && !pn.Contains("_bca") && !pn.Contains("_top"));
                    if (!parentIsHairChain)
                        hairRoots.Add(t);
                }

                bool isSkirtChain = (n.StartsWith("cf_j_legsk_") && n.EndsWith("_00"))
                                    || (n.StartsWith("cf_j_sk_") && n.EndsWith("_00"));
                if (isSkirtChain && HasActiveBoneInSubtree(t, activeBones))
                {
                    skirtRoots.Add(t);
                }
            }

            // 4. Separer cheveux arriere et avant/cotes
            var backHairRoots = new List<Transform>();
            var frontHairRoots = new List<Transform>();
            Vector3 headOrigin = head != null ? head.position : root.transform.position + root.transform.up * 1.4f;
            foreach (var hr in hairRoots)
            {
                float fwdDot = Vector3.Dot(hr.position - headOrigin, root.transform.forward);
                if (fwdDot < 0f) backHairRoots.Add(hr);
                else frontHairRoots.Add(hr);
            }

            if (backHairRoots.Count > 0)
            {
                CreateBoneCloth(mcType, colBaseType, root.transform, "MC2_Hair_Back", backHairRoots, "Line",
                    gravity: 4.0f, gravityFalloff: 0.15f, damping: 0.08f, radius: 0.045f,
                    worldInertia: 0.65f, localInertia: 0.7f,
                    angleRestoreStiff: 0.15f, angleRestoreVelAtten: 0.7f,
                    limitAngle: 75f, limitStiff: 0.8f, colliders: backHairColliders);
            }

            if (frontHairRoots.Count > 0)
            {
                CreateBoneCloth(mcType, colBaseType, root.transform, "MC2_Hair_Front", frontHairRoots, "Line",
                    gravity: 2.5f, gravityFalloff: 0.25f, damping: 0.10f, radius: 0.012f,
                    worldInertia: 0.65f, localInertia: 0.75f,
                    angleRestoreStiff: 0.35f, angleRestoreVelAtten: 0.75f,
                    limitAngle: 40f, limitStiff: 0.85f, colliders: frontHairColliders);
            }

            if (skirtRoots.Count > 0)
            {
                CreateBoneCloth(mcType, colBaseType, root.transform, "MC2_Skirt", skirtRoots, "AutomaticMesh",
                    gravity: 4.5f, gravityFalloff: 0.1f, damping: 0.08f, radius: 0.02f,
                    worldInertia: 0.7f, localInertia: 0.7f,
                    angleRestoreStiff: 0.30f, angleRestoreVelAtten: 0.7f,
                    limitAngle: 50f, limitStiff: 0.8f, colliders: lowerColliders);
            }

            return $"Colliders back={backHairColliders.Count}, front={frontHairColliders.Count}, bas={lowerColliders.Count} | MC2_Hair_Back={backHairRoots.Count} ({string.Join(", ", backHairRoots.ConvertAll(x => x.name))}) | MC2_Hair_Front={frontHairRoots.Count} ({string.Join(", ", frontHairRoots.ConvertAll(x => x.name))}) | MC2_Skirt={skirtRoots.Count}";
        }

        static void CreateBoneCloth(
            Type mcType, Type colBaseType, Transform parent, string goName, List<Transform> roots, string connectionMode,
            float gravity, float gravityFalloff, float damping, float radius,
            float worldInertia, float localInertia,
            float angleRestoreStiff, float angleRestoreVelAtten,
            float limitAngle, float limitStiff, List<Component> colliders)
        {
            var go = new GameObject(goName);
            go.transform.SetParent(parent, false);
            var mc = go.AddComponent(mcType);
            var s = GetMember(mc, "SerializeData");
            SetEnumMember(s, "clothType", "BoneCloth");
            SetMember(s, "rootBones", new List<Transform>(roots));
            SetEnumMember(s, "connectionMode", connectionMode);
            SetMember(s, "rotationalInterpolation", 0.5f);
            SetMember(s, "rootRotation", 0.5f);
            SetMember(s, "gravity", gravity);
            SetMember(s, "gravityFalloff", gravityFalloff);
            SetCurveValue(s, "damping", damping);
            SetCurveValue(s, "radius", radius);

            var inertia = GetMember(s, "inertiaConstraint");
            SetMember(inertia, "worldInertia", worldInertia);
            SetMember(inertia, "localInertia", localInertia);

            var angleRes = GetMember(s, "angleRestorationConstraint");
            SetMember(angleRes, "useAngleRestoration", true);
            SetCurveValue(angleRes, "stiffness", angleRestoreStiff);
            SetMember(angleRes, "velocityAttenuation", angleRestoreVelAtten);

            var angleLim = GetMember(s, "angleLimitConstraint");
            SetMember(angleLim, "useAngleLimit", true);
            SetCurveValue(angleLim, "limitAngle", limitAngle);
            SetMember(angleLim, "stiffness", limitStiff);

            var colCon = GetMember(s, "colliderCollisionConstraint");
            SetEnumMember(colCon, "mode", "Edge");
            SetMember(colCon, "friction", 0.05f);
            SetTypedList(colCon, "colliderList", colBaseType, colliders);

            // Culling VR automatique : coupe la physique hors champ (lie a l'Animator) + au-dela de 7 m
            var cull = GetMember(s, "cullingSettings");
            if (cull != null)
            {
                SetEnumMember(cull, "cameraCullingMode", "AnimatorLinkage");
                SetEnumMember(cull, "cameraCullingMethod", "AutomaticRenderer");
                var distLen = GetMember(cull, "distanceCullingLength");
                if (distLen != null)
                {
                    SetMember(distLen, "use", true);
                    SetMember(distLen, "value", 7.0f);
                }
                SetMember(cull, "distanceCullingFadeRatio", 0.25f);
            }

            CallMethod(s, "DataValidate");
        }

        static Component CreateCapsuleBetween(Type capType, Transform parentBone, string name, Vector3 worldStart, Vector3 worldEnd, float startRadius, float endRadius)
        {
            var go = new GameObject(name);
            go.transform.SetParent(parentBone, false);
            Vector3 midWorld = (worldStart + worldEnd) * 0.5f;
            Vector3 segWorld = worldEnd - worldStart;
            float len = Mathf.Max(0.01f, segWorld.magnitude);
            Vector3 dirWorld = segWorld.sqrMagnitude > 1e-6f ? segWorld.normalized : Vector3.up;

            go.transform.position = midWorld;
            go.transform.rotation = Quaternion.FromToRotation(Vector3.up, dirWorld);
            Vector3 ps = parentBone.lossyScale;
            go.transform.localScale = new Vector3(
                Mathf.Abs(ps.x) > 1e-4f ? 1f / ps.x : 1f,
                Mathf.Abs(ps.y) > 1e-4f ? 1f / ps.y : 1f,
                Mathf.Abs(ps.z) > 1e-4f ? 1f / ps.z : 1f
            );

            var col = go.AddComponent(capType);
            SetEnumMember(col, "direction", "Y");
            SetMember(col, "radiusSeparation", Mathf.Abs(startRadius - endRadius) > 0.001f);
            SetMember(col, "alignedOnCenter", true);
            SetMember(col, "center", Vector3.zero);
            CallMethod(col, "SetSize", startRadius, endRadius, Mathf.Max(len, startRadius + endRadius));
            CallMethod(col, "DataValidate");
            return col;
        }

        static bool ContainsSkullCapBone(Transform t)
        {
            foreach (var d in t.GetComponentsInChildren<Transform>(true))
            {
                string dn = d.name.ToLowerInvariant();
                if (dn.EndsWith("_top") || dn.Contains("hairb_top") || dn.Contains("hairf_top"))
                    return true;
            }
            return false;
        }

        static HashSet<Transform> CollectActiveBones(GameObject root)
        {
            var set = new HashSet<Transform>();
            foreach (var smr in root.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (smr.sharedMesh == null || smr.bones == null) continue;
                var bones = smr.bones;
                var weights = smr.sharedMesh.boneWeights;
                for (int i = 0; i < weights.Length; i++)
                {
                    var bw = weights[i];
                    if (bw.weight0 > 0.05f && bw.boneIndex0 < bones.Length && bones[bw.boneIndex0] != null) set.Add(bones[bw.boneIndex0]);
                    if (bw.weight1 > 0.05f && bw.boneIndex1 < bones.Length && bones[bw.boneIndex1] != null) set.Add(bones[bw.boneIndex1]);
                }
            }
            return set;
        }

        static bool HasActiveBoneInSubtree(Transform t, HashSet<Transform> activeBones)
        {
            foreach (var d in t.GetComponentsInChildren<Transform>(true))
                if (activeBones.Contains(d)) return true;
            return false;
        }
    }
}

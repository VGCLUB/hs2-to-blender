using System;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace HS2Importer
{
    /// <summary>
    /// Configure automatiquement AudioSource + uLipSync (MIT, si installe) + HS2LipSyncController
    /// sur un personnage HS2 importe.
    /// </summary>
    public static class HS2LipSyncSetup
    {
        [MenuItem("GameObject/HS2/Configurer uLipSync sur la sélection", false, 35)]
        static void MenuApply()
        {
            var go = Selection.activeGameObject;
            if (go == null)
            {
                EditorUtility.DisplayDialog("HS2 uLipSync", "Sélectionne un personnage HS2 dans la Hierarchy.", "OK");
                return;
            }
            string report = ApplyToCharacter(go);
            Debug.Log("[HS2LipSync] " + report);
            EditorUtility.DisplayDialog("HS2 uLipSync", report, "OK");
        }

        [MenuItem("GameObject/HS2/Charger le test dialogue FR sur la sélection", false, 36)]
        static void MenuAttachDialogueTest()
        {
            var go = Selection.activeGameObject;
            if (go == null)
            {
                EditorUtility.DisplayDialog("HS2 Dialogue Test", "Sélectionne un personnage HS2 dans la Hierarchy.", "OK");
                return;
            }
            string lipReport = ApplyToCharacter(go);
            var player = go.GetComponent<HS2DialogueTestPlayer>();
            if (player == null) player = go.AddComponent<HS2DialogueTestPlayer>();
            player.audioSource = go.GetComponent<AudioSource>();
            player.lines.Clear();

            string[] guids = AssetDatabase.FindAssets("t:AudioClip", new[] { "Assets/Hanak/Audio/DialogueTest" });
            var clips = guids.Select(AssetDatabase.GUIDToAssetPath).OrderBy(p => p)
                .Select(p => AssetDatabase.LoadAssetAtPath<AudioClip>(p)).Where(c => c != null).ToList();
            foreach (var c in clips)
            {
                player.lines.Add(new HS2DialogueTestPlayer.DialogueLine
                {
                    id = c.name,
                    speaker = go.name,
                    text = c.name,
                    clip = c
                });
            }
            player.autoPlayOnStart = true;
            player.loopSequence = true;
            EditorUtility.SetDirty(player);
            EditorUtility.SetDirty(go);
            string msg = lipReport + "\n" + clips.Count + " répliques audio chargées dans HS2DialogueTestPlayer (lance Play pour tester).";
            Debug.Log("[HS2DialogueTest] " + msg);
            EditorUtility.DisplayDialog("HS2 Dialogue Test", msg, "OK");
        }

        static Type FindType(string fullName)
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                var t = asm.GetType(fullName, false);
                if (t != null) return t;
            }
            return null;
        }

        static UnityEngine.Object FindDefaultULipSyncProfile(Type profileType)
        {
            if (profileType == null) return null;
            string[] guids = AssetDatabase.FindAssets("t:" + profileType.Name);
            UnityEngine.Object fallback = null;
            foreach (var g in guids)
            {
                string p = AssetDatabase.GUIDToAssetPath(g);
                var obj = AssetDatabase.LoadAssetAtPath(p, profileType);
                if (obj == null) continue;
                if (p.IndexOf("Female", StringComparison.OrdinalIgnoreCase) >= 0) return obj;
                if (fallback == null) fallback = obj;
            }
            return fallback;
        }

        public static string ApplyToCharacter(GameObject root)
        {
            if (root == null) return "Objet nul.";

            var audio = root.GetComponent<AudioSource>();
            if (audio == null) audio = root.AddComponent<AudioSource>();
            audio.playOnAwake = false;
            audio.spatialBlend = 1.0f; // 3D VR
            audio.minDistance = 0.5f;
            audio.maxDistance = 12f;

            string uLipSyncNote = "uLipSync non installé (mode repli FFT actif ; ajoute https://github.com/hecomi/uLipSync.git#upm via Package Manager).";
            Component uLipComp = null;
            var uLipType = FindType("uLipSync.uLipSync");
            if (uLipType != null)
            {
                uLipComp = root.GetComponent(uLipType);
                if (uLipComp == null) uLipComp = root.AddComponent(uLipType);

                var profileField = uLipType.GetField("profile", BindingFlags.Public | BindingFlags.Instance);
                if (profileField != null && profileField.GetValue(uLipComp) == null)
                {
                    var profile = FindDefaultULipSyncProfile(profileField.FieldType);
                    if (profile != null)
                    {
                        profileField.SetValue(uLipComp, profile);
                        uLipSyncNote = "uLipSync configuré avec le profil " + profile.name + ".";
                    }
                    else
                    {
                        uLipSyncNote = "uLipSync ajouté (assigne un Profile MFCC dans l'Inspector).";
                    }
                }
                else
                {
                    uLipSyncNote = "uLipSync déjà configuré.";
                }
                EditorUtility.SetDirty(uLipComp);
            }

            var ctrl = root.GetComponent<HS2LipSyncController>();
            if (ctrl == null) ctrl = root.AddComponent<HS2LipSyncController>();
            ctrl.audioSource = audio;
            ctrl.uLipSyncComponent = uLipComp;
            ctrl.AutoBind();
            EditorUtility.SetDirty(ctrl);
            EditorUtility.SetDirty(root);

            int bsCount = ctrl.headRenderer != null && ctrl.headRenderer.sharedMesh != null
                ? ctrl.headRenderer.sharedMesh.blendShapeCount
                : 0;

            return $"{root.name} : {uLipSyncNote} (o_head BlendShapes={bsCount})";
        }
    }
}

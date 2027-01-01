using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using AIChara;
using BepInEx;
using BepInEx.Configuration;
using UnityEngine;
using UnityEngine.Rendering;

[assembly: AssemblyTitle("HS22Blender Exporter")]
[assembly: AssemblyDescription("Export Honey Select 2 & StudioNEOV2 characters to Blender 5.1")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace HS22Blender
{
    [BepInPlugin(PluginGuid, PluginName, PluginVersion)]
    public class HS22BlenderPlugin : BaseUnityPlugin
    {
        public const string PluginGuid = "com.hs22blender.exporter";
        public const string PluginName = "HS22Blender Exporter";
        public const string PluginVersion = "1.0.0";

        private ConfigEntry<KeyboardShortcut> _toggleWindowKey;
        private ConfigEntry<string> _defaultExportRoot;
        private ConfigEntry<int> _defaultMaxTexSize;

        private bool _showWindow;
        private Rect _windowRect = new Rect(40f, 60f, 470f, 620f);
        private Vector2 _charaScroll = Vector2.zero;
        private Vector2 _logScroll = Vector2.zero;

        private readonly List<ChaControl> _sceneCharas = new List<ChaControl>();
        private int _selectedCharaIndex = 0;

        private string _exportRootPath = "";
        private string _exportFolderName = "";
        private bool _optExportSkeleton = true;
        private bool _optExportBlendShapes = true;
        private bool _optExportLiveSnapshot = true;
        private bool _optExportBodyAndHead = true;
        private bool _optExportClothes = true;
        private bool _optExportHair = true;
        private bool _optExportAccessories = true;
        private bool _optExportTextures = true;
        private bool _optIncludeShadowOnly = true;
        private bool _optIncludeInactive = false;
        private bool _optCenterAtOrigin = true;
        private int _maxTexSizeIndex = 1; // 0=2048, 1=4096, 2=Original
        private readonly int[] _maxTexChoices = new int[] { 2048, 4096, 0 };
        private readonly string[] _maxTexLabels = new string[] { "2048", "4096", "Original" };

        private string _statusText = "Ready. Press Refresh or select a character.";
        private string _lastExportDir = "";
        private bool _isExporting = false;
        private bool _isSupportedProcess = true;

        private void Awake()
        {
            string procName = "";
            try { procName = Process.GetCurrentProcess().ProcessName; } catch { }
            if (!string.IsNullOrEmpty(procName) &&
                procName.IndexOf("InitSetting", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                _isSupportedProcess = false;
                return;
            }

            _toggleWindowKey = Config.Bind(
                "General",
                "ToggleWindowKey",
                new KeyboardShortcut(KeyCode.F8),
                "Hotkey to open/close the HS22Blender export window."
            );

            string gameRoot = Path.GetFullPath(Path.Combine(Application.dataPath, ".."));
            string fallbackRoot = Path.Combine(Path.Combine(gameRoot, "UserData"), "HS22Blender");
            _defaultExportRoot = Config.Bind(
                "Export",
                "ExportRootDirectory",
                fallbackRoot,
                "Base directory where exported character bundles are saved."
            );
            _defaultMaxTexSize = Config.Bind(
                "Export",
                "MaxTextureSize",
                4096,
                "Maximum exported PNG texture dimension (0 = Original)."
            );

            _exportRootPath = string.IsNullOrEmpty(_defaultExportRoot.Value) ? fallbackRoot : _defaultExportRoot.Value;
            if (_defaultMaxTexSize.Value == 2048) _maxTexSizeIndex = 0;
            else if (_defaultMaxTexSize.Value == 0) _maxTexSizeIndex = 2;
            else _maxTexSizeIndex = 1;

            Logger.LogInfo(string.Format("[{0} v{1}] Loaded in process '{2}'. Press {3} to open exporter UI.",
                PluginName, PluginVersion, procName, _toggleWindowKey.Value));
        }

        private void Update()
        {
            if (!_isSupportedProcess) return;
            if (_toggleWindowKey != null && _toggleWindowKey.Value.IsDown())
            {
                _showWindow = !_showWindow;
                if (_showWindow)
                {
                    RefreshCharacters();
                }
            }
        }

        private void OnGUI()
        {
            if (!_isSupportedProcess || !_showWindow) return;

            GUI.skin.window.fontSize = 13;
            _windowRect = GUI.Window(825104, _windowRect, DrawWindow, "HS22Blender Exporter v" + PluginVersion + "  [F8]");
            if (_windowRect.x < 0f) _windowRect.x = 0f;
            if (_windowRect.y < 0f) _windowRect.y = 0f;
            if (_windowRect.x + _windowRect.width > Screen.width) _windowRect.x = Mathf.Max(0f, Screen.width - _windowRect.width);
            if (_windowRect.y + _windowRect.height > Screen.height) _windowRect.y = Mathf.Max(0f, Screen.height - _windowRect.height);
        }

        private void RefreshCharacters()
        {
            _sceneCharas.Clear();
            ChaControl[] found = UnityEngine.Object.FindObjectsOfType<ChaControl>();
            if (found != null)
            {
                for (int i = 0; i < found.Length; i++)
                {
                    ChaControl c = found[i];
                    if (c != null && c.gameObject != null && c.objBody != null)
                    {
                        _sceneCharas.Add(c);
                    }
                }
            }
            if (_selectedCharaIndex >= _sceneCharas.Count) _selectedCharaIndex = 0;
            if (_sceneCharas.Count > 0)
            {
                SuggestFolderName(_sceneCharas[_selectedCharaIndex]);
                _statusText = string.Format("Found {0} character(s) in scene.", _sceneCharas.Count);
            }
            else
            {
                _statusText = "No active HS2 character (ChaControl) found in current scene.";
            }
        }

        private string GetCharaDisplayName(ChaControl cha)
        {
            if (cha == null) return "Unknown";
            string name = "";
            try
            {
                if (cha.fileParam != null && !string.IsNullOrEmpty(cha.fileParam.fullname))
                    name = cha.fileParam.fullname.Trim();
            }
            catch { }
            if (string.IsNullOrEmpty(name))
                name = cha.gameObject != null ? cha.gameObject.name : "HS2_Character";
            return name;
        }

        private void SuggestFolderName(ChaControl cha)
        {
            string raw = SanitizeFileName(GetCharaDisplayName(cha));
            if (string.IsNullOrEmpty(raw)) raw = "HS2_Character";
            _exportFolderName = raw + "_" + DateTime.Now.ToString("yyyyMMdd_HHmmss");
        }

        private void DrawWindow(int windowId)
        {
            GUILayout.BeginVertical();

            // Header bar
            GUILayout.BeginHorizontal();
            if (GUILayout.Button("Refresh Scene Characters", GUILayout.Height(26f)))
            {
                RefreshCharacters();
            }
            if (GUILayout.Button("Close", GUILayout.Width(64f), GUILayout.Height(26f)))
            {
                _showWindow = false;
            }
            GUILayout.EndHorizontal();

            GUILayout.Space(6f);
            GUILayout.Label("1. Select Character (" + _sceneCharas.Count + " found):");

            _charaScroll = GUILayout.BeginScrollView(_charaScroll, GUI.skin.box, GUILayout.Height(110f));
            if (_sceneCharas.Count == 0)
            {
                GUILayout.Label("Load a character in Character Maker, Main Game, or StudioNEOV2, then click Refresh.");
            }
            else
            {
                for (int i = 0; i < _sceneCharas.Count; i++)
                {
                    ChaControl c = _sceneCharas[i];
                    if (c == null) continue;
                    string cname = GetCharaDisplayName(c);
                    string sex = c.sex == 0 ? "Male" : "Female";
                    string vis = (c.gameObject.activeInHierarchy && c.visibleAll) ? "Visible" : "Hidden";
                    string label = string.Format("{0}[{1}] {2} ({3}, {4})",
                        (i == _selectedCharaIndex ? "> " : "  "), i + 1, cname, sex, vis);
                    if (GUILayout.Button(label, GUI.skin.button))
                    {
                        _selectedCharaIndex = i;
                        SuggestFolderName(c);
                    }
                }
            }
            GUILayout.EndScrollView();

            GUILayout.Space(6f);
            GUILayout.Label("2. Output Settings:");
            GUILayout.BeginHorizontal();
            GUILayout.Label("Root Dir:", GUILayout.Width(72f));
            _exportRootPath = GUILayout.TextField(_exportRootPath ?? "");
            GUILayout.EndHorizontal();

            GUILayout.BeginHorizontal();
            GUILayout.Label("Folder:", GUILayout.Width(72f));
            _exportFolderName = GUILayout.TextField(_exportFolderName ?? "");
            if (GUILayout.Button("Auto", GUILayout.Width(48f)) && _sceneCharas.Count > 0)
            {
                SuggestFolderName(_sceneCharas[Mathf.Clamp(_selectedCharaIndex, 0, _sceneCharas.Count - 1)]);
            }
            GUILayout.EndHorizontal();

            GUILayout.Space(6f);
            GUILayout.Label("3. Export Options:");
            GUILayout.BeginVertical(GUI.skin.box);
            _optExportSkeleton = GUILayout.Toggle(_optExportSkeleton, " Export Full Skeleton, Weights & Live Pose");
            _optExportBlendShapes = GUILayout.Toggle(_optExportBlendShapes, " Export Facial & Body BlendShapes (Shape Keys)");
            _optExportLiveSnapshot = GUILayout.Toggle(_optExportLiveSnapshot, " Export Live Posed Snapshot (Baked Mesh)");
            GUILayout.BeginHorizontal();
            _optExportBodyAndHead = GUILayout.Toggle(_optExportBodyAndHead, " Body & Head");
            _optExportClothes = GUILayout.Toggle(_optExportClothes, " Clothes");
            _optExportHair = GUILayout.Toggle(_optExportHair, " Hair");
            _optExportAccessories = GUILayout.Toggle(_optExportAccessories, " Accessories");
            GUILayout.EndHorizontal();
            _optExportTextures = GUILayout.Toggle(_optExportTextures, " Export PNG Textures (Runtime Makeup + Unpack Normal)");
            GUILayout.BeginHorizontal();
            GUILayout.Label("  Max Texture Size:", GUILayout.Width(130f));
            _maxTexSizeIndex = GUILayout.SelectionGrid(_maxTexSizeIndex, _maxTexLabels, 3);
            GUILayout.EndHorizontal();
            _optIncludeShadowOnly = GUILayout.Toggle(_optIncludeShadowOnly, " Preserve ShadowsOnly Meshes (Hidden in Blender)");
            _optCenterAtOrigin = GUILayout.Toggle(_optCenterAtOrigin, " Center Character at Origin (Ground Feet at Z=0)");
            GUILayout.EndVertical();

            GUILayout.Space(8f);
            Color prevBg = GUI.backgroundColor;
            GUI.backgroundColor = new Color(0.22f, 0.72f, 0.36f, 1f);
            GUI.enabled = !_isExporting && _sceneCharas.Count > 0;
            if (GUILayout.Button(_isExporting ? "EXPORTING..." : "EXPORT CHARACTER TO BLENDER", GUILayout.Height(36f)))
            {
                RunExport(_sceneCharas[Mathf.Clamp(_selectedCharaIndex, 0, _sceneCharas.Count - 1)]);
            }
            GUI.enabled = true;
            GUI.backgroundColor = prevBg;

            if (!string.IsNullOrEmpty(_lastExportDir) && Directory.Exists(_lastExportDir))
            {
                if (GUILayout.Button("Open Last Export Folder", GUILayout.Height(24f)))
                {
                    try { Process.Start("explorer.exe", _lastExportDir); } catch { }
                }
            }

            GUILayout.Space(6f);
            GUILayout.Label("Status:");
            _logScroll = GUILayout.BeginScrollView(_logScroll, GUI.skin.box, GUILayout.ExpandHeight(true));
            GUILayout.Label(_statusText);
            GUILayout.EndScrollView();

            GUILayout.EndVertical();
            GUI.DragWindow(new Rect(0f, 0f, 10000f, 24f));
        }

        private void RunExport(ChaControl cha)
        {
            if (cha == null)
            {
                _statusText = "Error: Selected character is null.";
                return;
            }
            _isExporting = true;
            Stopwatch sw = Stopwatch.StartNew();
            try
            {
                string folder = SanitizeFileName(_exportFolderName);
                if (string.IsNullOrEmpty(folder))
                {
                    SuggestFolderName(cha);
                    folder = SanitizeFileName(_exportFolderName);
                }
                string rootDir = string.IsNullOrEmpty(_exportRootPath)
                    ? Path.Combine(Path.Combine(Path.GetFullPath(Path.Combine(Application.dataPath, "..")), "UserData"), "HS22Blender")
                    : _exportRootPath;

                string outDir = Path.Combine(rootDir, folder);
                var opts = new ExportOptions
                {
                    OutputDir = outDir,
                    ExportSkeleton = _optExportSkeleton,
                    ExportBlendShapes = _optExportBlendShapes,
                    ExportLiveSnapshot = _optExportLiveSnapshot,
                    ExportBodyAndHead = _optExportBodyAndHead,
                    ExportClothes = _optExportClothes,
                    ExportHair = _optExportHair,
                    ExportAccessories = _optExportAccessories,
                    ExportTextures = _optExportTextures,
                    MaxTextureSize = _maxTexChoices[Mathf.Clamp(_maxTexSizeIndex, 0, _maxTexChoices.Length - 1)],
                    IncludeShadowOnly = _optIncludeShadowOnly,
                    IncludeInactive = _optIncludeInactive,
                    CenterAtOrigin = _optCenterAtOrigin
                };

                var exporter = new HS2CharacterExporter(cha, opts, Logger);
                ExportSummary summary = exporter.Export();
                sw.Stop();
                _lastExportDir = outDir;
                _statusText = string.Format(
                    "EXPORT COMPLETE! ({0:0.00}s)\n" +
                    "Character: {1}\n" +
                    "Meshes: {2} | Bones: {3} | Materials: {4} | Textures: {5}\n" +
                    "Saved to:\n{6}",
                    sw.Elapsed.TotalSeconds,
                    summary.CharacterName,
                    summary.MeshCount,
                    summary.BoneCount,
                    summary.MaterialCount,
                    summary.TextureCount,
                    outDir
                );
                Logger.LogInfo("[HS22Blender] " + _statusText.Replace("\n", " | "));
            }
            catch (Exception ex)
            {
                sw.Stop();
                _statusText = "EXPORT FAILED:\n" + ex.Message + "\n" + ex.StackTrace;
                Logger.LogError("[HS22Blender] Export failed: " + ex);
            }
            finally
            {
                _isExporting = false;
            }
        }

        private static string SanitizeFileName(string name)
        {
            if (string.IsNullOrEmpty(name)) return "";
            char[] invalid = Path.GetInvalidFileNameChars();
            var sb = new StringBuilder(name.Length);
            for (int i = 0; i < name.Length; i++)
            {
                char ch = name[i];
                bool bad = ch < 32 || ch == '/' || ch == '\\' || ch == ':' || ch == '*' || ch == '?' || ch == '"' || ch == '<' || ch == '>' || ch == '|';
                if (!bad)
                {
                    for (int j = 0; j < invalid.Length; j++)
                    {
                        if (ch == invalid[j]) { bad = true; break; }
                    }
                }
                sb.Append(bad ? '_' : ch);
            }
            return sb.ToString().Trim(' ', '.');
        }
    }

    internal class ExportOptions
    {
        public string OutputDir;
        public bool ExportSkeleton;
        public bool ExportBlendShapes;
        public bool ExportLiveSnapshot;
        public bool ExportBodyAndHead;
        public bool ExportClothes;
        public bool ExportHair;
        public bool ExportAccessories;
        public bool ExportTextures;
        public int MaxTextureSize;
        public bool IncludeShadowOnly;
        public bool IncludeInactive;
        public bool CenterAtOrigin;
    }

    internal class ExportSummary
    {
        public string CharacterName;
        public int MeshCount;
        public int BoneCount;
        public int MaterialCount;
        public int TextureCount;
    }

    internal class HS2CharacterExporter
    {
        private readonly ChaControl _cha;
        private readonly ExportOptions _opts;
        private readonly BepInEx.Logging.ManualLogSource _log;

        private string _meshesDir;
        private string _texturesDir;

        private Transform _rootTransform;
        private Matrix4x4 _rootWorldToChar; // world -> normalized character space (Unity coords)

        private readonly List<Transform> _bones = new List<Transform>();
        private readonly Dictionary<Transform, int> _boneIndexMap = new Dictionary<Transform, int>();
        private readonly Dictionary<int, Matrix4x4> _boneBindWorldMap = new Dictionary<int, Matrix4x4>();

        private readonly Dictionary<int, string> _texCache = new Dictionary<int, string>();
        private int _texCounter = 0;

        private readonly List<MaterialRecord> _materials = new List<MaterialRecord>();
        private readonly Dictionary<Material, int> _materialIndexMap = new Dictionary<Material, int>();

        private readonly List<MeshRecord> _meshRecords = new List<MeshRecord>();

        private class RendererEntry
        {
            public Renderer Renderer;
            public string Category;
            public string SubCategory;
            public int SlotIndex;
        }

        private class TextureBinding
        {
            public string Property;
            public string File;
            public float[] Scale;
            public float[] Offset;
            public bool IsNormalMap;
            public bool IsRenderTexture;
        }

        private class MaterialRecord
        {
            public int Id;
            public string Name;
            public string ShaderName;
            public string CategoryHint;
            public int RenderQueue;
            public string RenderTypeTag;
            public string[] Keywords;
            public List<TextureBinding> Textures = new List<TextureBinding>();
            public Dictionary<string, float[]> Colors = new Dictionary<string, float[]>();
            public Dictionary<string, float> Floats = new Dictionary<string, float>();
            public Dictionary<string, float[]> Vectors = new Dictionary<string, float[]>();
        }

        private class MeshRecord
        {
            public string Id;
            public string Name;
            public string File;
            public string Category;
            public string SubCategory;
            public int SlotIndex;
            public bool IsSkinned;
            public int ParentBoneIndex;
            public int VertexCount;
            public int TriangleCount;
            public int BlendShapeCount;
            public List<int> MaterialIds = new List<int>();
            public bool RendererEnabled;
            public bool ActiveInHierarchy;
            public string ShadowCastingModeName;
            public int ShadowCastingModeValue;
            public bool ReceiveShadows;
            public bool IsShadowOnly;
        }

        // Known HS2 / AI-Shoujo / Alloy / AIT / Hanmen ASE / ShaderForge / Standard properties
        private static readonly string[] KnownColorProps = new string[]
        {
            "_Color", "_Color1", "_Color2", "_Color3", "_Color4",
            "_Color1_2", "_Color2_2", "_Color3_2", "_Color4_2",
            "_BaseColor", "_SkinColor", "_SpecColor", "_SpecularColor", "_SpecularColor1", "_SpecularColor2",
            "_EmissionColor", "_TopColor", "_UnderColor", "_HairColor", "_RootColor", "_TipColor",
            "_RimColor", "_ShadowColor", "_SubsurfaceColor", "_LineColor",
            "_OverColor1", "_OverColor2", "_OverColor3",
            "_PatternColor1", "_PatternColor2", "_PatternColor3",
            "_ScleraColor", "_IrisColor", "_HighlightColor", "_EyebrowColor", "_EyelashColor"
        };

        private static readonly string[] KnownFloatProps = new string[]
        {
            "_Metallic", "_Metallic1", "_Metallic2", "_Metallic3", "_Metallic4",
            "_Glossiness", "_Glossiness1", "_Glossiness2", "_Glossiness3", "_Glossiness4",
            "_Smoothness", "_Roughness", "_GlossMapScale", "_SpecIntensity", "_SpecularPower", "_SpecularShift",
            "_BumpScale", "_BumpScale2", "_DetailNormalMapScale", "_NormalStrength",
            "_OcclusionStrength", "_Cutoff", "_Alpha", "_AlphaEx", "_ExGloss",
            "_alpha_a", "_alpha_b", "_alpha_c", "_alpha_d",
            "_RimPower", "_RimV", "_Wetness", "_SkinGloss", "_NipGloss", "_DetailGlossScale",
            "_SubsurfaceStrength", "_Translucency", "_Transmission",
            "_Mode", "_SrcBlend", "_DstBlend", "_ZWrite", "_Cull",
            "_TopGradation", "_UnderGradation", "_HairGloss", "_AnisoScale",
            "_PatternRotator1", "_PatternRotator2", "_PatternRotator3",
            "_UseColorMask", "_UseAlphaMask",
            "_Emission", "_EmissionStrength", "_ShadowScale",
            "_Texture3Rotator", "_Texture4Rotator", "_Texture4Scale"
        };

        private static readonly string[] KnownVectorProps = new string[]
        {
            "_UVScalePattern", "_UVScalePattern1", "_UVScalePattern2", "_UVScalePattern3",
            "_MainTex_ST", "_BumpMap_ST", "_BumpMap2_ST", "_DetailAlbedoMap_ST", "_DetailNormalMap_ST",
            "_texture2uv", "_texture3uv", "_Texture3UV", "_Texture4UV",
            "_Texture2_ST", "_Texture3_ST", "_Texture4_ST"
        };

        private static readonly string[] FallbackTextureProps = new string[]
        {
            "_MainTex", "_BaseMap", "_BumpMap", "_BumpMap2", "_DetailNormalMap", "_NormalMap", "_NormalMapDetail",
            "_MetallicGlossMap", "_DetailGlossMap", "_GlossMap", "_SpecGlossMap", "_HairGlossMap", "_RoughnessMap",
            "_ColorMask", "_DetailMask", "_AlphaMask", "_OcclusionMap", "_EmissionMap",
            "_OverTex1", "_OverTex2", "_OverTex3", "_PatternMask1", "_PatternMask2", "_PatternMask3",
            "_SubsurfaceMask", "_ThicknessMap", "_HairMask", "_AnisoMap"
        };

        public HS2CharacterExporter(ChaControl cha, ExportOptions opts, BepInEx.Logging.ManualLogSource log)
        {
            _cha = cha;
            _opts = opts;
            _log = log;
        }

        public ExportSummary Export()
        {
            Directory.CreateDirectory(_opts.OutputDir);
            _meshesDir = Path.Combine(_opts.OutputDir, "meshes");
            _texturesDir = Path.Combine(_opts.OutputDir, "textures");
            Directory.CreateDirectory(_meshesDir);
            Directory.CreateDirectory(_texturesDir);

            // Temporarily center eye gaze bones so exported eyes look straight ahead
            // instead of staring sideways at the HS2 camera at export time.
            var savedEyeRots = new List<KeyValuePair<Transform, Quaternion>>();
            try
            {
                Transform headRoot = (_cha != null && _cha.objHeadBone != null) ? _cha.objHeadBone.transform : (_cha != null ? _cha.transform : null);
                if (headRoot != null)
                {
                    Transform[] allTrf = headRoot.GetComponentsInChildren<Transform>(true);
                    for (int i = 0; i < allTrf.Length; i++)
                    {
                        Transform t = allTrf[i];
                        if (t != null && (t.name == "cf_J_eye_rs_L" || t.name == "cf_J_eye_rs_R"))
                        {
                            savedEyeRots.Add(new KeyValuePair<Transform, Quaternion>(t, t.localRotation));
                            t.localRotation = Quaternion.identity;
                        }
                    }
                }
            }
            catch { }

            try
            {
                // 1. Collect all renderers with accurate HS2 semantic categories
                List<RendererEntry> entries = CollectRenderers();

                // 2. Determine character root & normalization transform (optional grounding & horizontal centering)
                SetupRootTransform(entries);

                // 3. Build unified skeleton from body/head bones + all skinned mesh bone references
                if (_opts.ExportSkeleton)
                {
                    BuildUnifiedSkeleton(entries);
                }

                // 4. Export each renderer mesh & materials (isolated try/catch so one broken mod never aborts export)
                for (int i = 0; i < entries.Count; i++)
                {
                    try
                    {
                        ExportRendererEntry(entries[i], i);
                    }
                    catch (Exception ex)
                    {
                        string rName = (entries[i] != null && entries[i].Renderer != null) ? entries[i].Renderer.gameObject.name : ("#" + i);
                        if (_log != null) _log.LogWarning("[HS22Blender] Skipped renderer '" + rName + "': " + ex.Message);
                    }
                }

                // 5. Write manifest.json
                string charaName = "HS2_Character";
                try
                {
                    if (_cha.fileParam != null && !string.IsNullOrEmpty(_cha.fileParam.fullname))
                        charaName = _cha.fileParam.fullname.Trim();
                }
                catch { }

                WriteManifest(charaName);

                return new ExportSummary
                {
                    CharacterName = charaName,
                    MeshCount = _meshRecords.Count,
                    BoneCount = _bones.Count,
                    MaterialCount = _materials.Count,
                    TextureCount = _texCache.Count
                };
            }
            finally
            {
                for (int i = 0; i < savedEyeRots.Count; i++)
                {
                    try { savedEyeRots[i].Key.localRotation = savedEyeRots[i].Value; } catch { }
                }
            }
        }

        private List<RendererEntry> CollectRenderers()
        {
            var result = new List<RendererEntry>();
            var visited = new HashSet<Renderer>();

            // Helper to add all renderers under a root GameObject
            Action<GameObject, string, string, int> addUnder = (go, cat, sub, slot) =>
            {
                if (go == null) return;
                Renderer[] rends = go.GetComponentsInChildren<Renderer>(true);
                if (rends == null) return;
                for (int i = 0; i < rends.Length; i++)
                {
                    Renderer r = rends[i];
                    if (r == null || visited.Contains(r)) continue;
                    if (!(r is SkinnedMeshRenderer) && !(r is MeshRenderer)) continue;

                    bool active = r.gameObject.activeInHierarchy;
                    bool shadowOnly = r.shadowCastingMode == ShadowCastingMode.ShadowsOnly;

                    if (!active && !_opts.IncludeInactive) continue;
                    if (!r.enabled && !_opts.IncludeInactive) continue;
                    if (shadowOnly && !_opts.IncludeShadowOnly) continue;

                    // Skip collider / hit / gizmo / helper meshes
                    string nLow = r.gameObject.name.ToLowerInvariant();
                    if (nLow.Contains("collider") || nLow.Contains("hit_") || nLow.StartsWith("o_hit")) continue;

                    string refinedCat = cat;
                    string refinedSub = sub;
                    RefineCategory(r, ref refinedCat, ref refinedSub);

                    visited.Add(r);
                    result.Add(new RendererEntry
                    {
                        Renderer = r,
                        Category = refinedCat,
                        SubCategory = refinedSub,
                        SlotIndex = slot
                    });
                }
            };

            if (_opts.ExportBodyAndHead)
            {
                if (_cha.objBody != null) addUnder(_cha.objBody, "body", "body", -1);
                if (_cha.objHead != null) addUnder(_cha.objHead, "face", "head", -1);
            }

            if (_opts.ExportHair && _cha.objHair != null)
            {
                for (int i = 0; i < _cha.objHair.Length; i++)
                {
                    if (_cha.objHair[i] != null)
                        addUnder(_cha.objHair[i], "hair", "hair_" + i, i);
                }
            }

            if (_opts.ExportClothes && _cha.objClothes != null)
            {
                string[] clothSlotNames = new string[] { "top", "bot", "inner_t", "inner_b", "gloves", "panst", "socks", "shoes" };
                for (int i = 0; i < _cha.objClothes.Length; i++)
                {
                    if (_cha.objClothes[i] != null)
                    {
                        string sName = i < clothSlotNames.Length ? clothSlotNames[i] : ("cloth_" + i);
                        addUnder(_cha.objClothes[i], "clothing", sName, i);
                    }
                }
            }

            if (_opts.ExportAccessories)
            {
                if (_cha.objAccessory != null)
                {
                    for (int i = 0; i < _cha.objAccessory.Length; i++)
                    {
                        if (_cha.objAccessory[i] != null)
                            addUnder(_cha.objAccessory[i], "accessory", "acc_" + i, i);
                    }
                }
                if (_cha.objExtraAccessory != null)
                {
                    for (int i = 0; i < _cha.objExtraAccessory.Length; i++)
                    {
                        if (_cha.objExtraAccessory[i] != null)
                            addUnder(_cha.objExtraAccessory[i], "accessory", "extra_acc_" + i, 100 + i);
                    }
                }
            }

            return result;
        }

        private void RefineCategory(Renderer r, ref string cat, ref string sub)
        {
            // Check exact CmpFace / CmpBody component references first
            if (_cha.cmpFace != null)
            {
                if (_cha.cmpFace.targetCustom != null)
                {
                    if (r == _cha.cmpFace.targetCustom.rendHead) { cat = "face"; sub = "head_skin"; return; }
                    if (r == _cha.cmpFace.targetCustom.rendEyelashes) { cat = "eyelash"; sub = "eyelash"; return; }
                    if (r == _cha.cmpFace.targetCustom.rendShadow) { cat = "face_overlay"; sub = "eye_shadow"; return; }
                    if (_cha.cmpFace.targetCustom.rendEyes != null)
                    {
                        for (int i = 0; i < _cha.cmpFace.targetCustom.rendEyes.Length; i++)
                        {
                            if (r == _cha.cmpFace.targetCustom.rendEyes[i]) { cat = "eye"; sub = "eye_" + i; return; }
                        }
                    }
                }
                if (_cha.cmpFace.targetEtc != null)
                {
                    if (r == _cha.cmpFace.targetEtc.rendTears) { cat = "face_overlay"; sub = "tears"; return; }
                    if (_cha.cmpFace.targetEtc.objTongue != null && r.transform.IsChildOf(_cha.cmpFace.targetEtc.objTongue.transform))
                    {
                        cat = "teeth_tongue"; sub = "tongue"; return;
                    }
                }
            }
            if (_cha.cmpBody != null && _cha.cmpBody.targetCustom != null && r == _cha.cmpBody.targetCustom.rendBody)
            {
                cat = "body"; sub = "body_skin"; return;
            }

            // Check CmpHair hair vs hair-accessory renderers
            if (cat == "hair" && _cha.cmpHair != null)
            {
                for (int i = 0; i < _cha.cmpHair.Length; i++)
                {
                    CmpHair ch = _cha.cmpHair[i];
                    if (ch == null) continue;
                    if (ch.rendAccessory != null)
                    {
                        for (int j = 0; j < ch.rendAccessory.Length; j++)
                        {
                            if (r == ch.rendAccessory[j]) { cat = "accessory"; sub = "hair_acc_" + i; return; }
                        }
                    }
                }
            }

            // Name-based refinement for head sub-parts (eyes, cornea, eyelash, eyebrow, teeth, tongue)
            string n = r.gameObject.name.ToLowerInvariant();
            if (cat == "face")
            {
                if (n.Contains("eyelash") || n.Contains("matsuge")) { cat = "eyelash"; sub = "eyelash"; }
                else if (n.Contains("eyebrow") || n.Contains("mayuge")) { cat = "eyebrow"; sub = "eyebrow"; }
                else if (n.Contains("eyeshadow") || n.Contains("shadow") || n.Contains("namida") || n.Contains("tear") || n.Contains("hl_") || n.Contains("highlight"))
                {
                    cat = "face_overlay"; sub = n;
                }
                else if (n.Contains("eye") || n.Contains("hitomi") || n.Contains("sirome") || n.Contains("cornea"))
                {
                    cat = "eye"; sub = n;
                }
                else if (n.Contains("tooth") || n.Contains("teeth") || n.Contains("tang") || n.Contains("tongue") || n.Contains("mouth") || n.Contains("kuchi"))
                {
                    cat = "teeth_tongue"; sub = n;
                }
            }
            else if (cat == "body")
            {
                if (n.Contains("nail") || n.Contains("tsume")) { sub = "nails"; }
                else if (n.Contains("dankon") || n.Contains("tama")) { sub = "anatomy"; }
            }
        }

        private void SetupRootTransform(List<RendererEntry> entries)
        {
            _rootTransform = _cha.objTop != null ? _cha.objTop.transform :
                             (_cha.objRoot != null ? _cha.objRoot.transform : _cha.transform);

            Matrix4x4 baseInv = _rootTransform.worldToLocalMatrix;
            if (!_opts.CenterAtOrigin)
            {
                _rootWorldToChar = baseInv;
                return;
            }

            // Compute bounding box in character-local space to ground Y=0 and center X/Z horizontally
            float minY = float.MaxValue;
            float minX = float.MaxValue, maxX = float.MinValue;
            float minZ = float.MaxValue, maxZ = float.MinValue;
            bool hasBounds = false;

            for (int i = 0; i < entries.Count; i++)
            {
                Renderer r = entries[i].Renderer;
                if (r == null || r.shadowCastingMode == ShadowCastingMode.ShadowsOnly) continue;
                Bounds b = r.bounds;
                if (b.size.sqrMagnitude < 1e-8f) continue;

                // Sample 8 corners of world bounds transformed into base character-local space
                Vector3 c = b.center;
                Vector3 e = b.extents;
                for (int sx = -1; sx <= 1; sx += 2)
                for (int sy = -1; sy <= 1; sy += 2)
                for (int sz = -1; sz <= 1; sz += 2)
                {
                    Vector3 p = baseInv.MultiplyPoint3x4(new Vector3(c.x + sx * e.x, c.y + sy * e.y, c.z + sz * e.z));
                    if (p.y < minY) minY = p.y;
                    if (p.x < minX) minX = p.x;
                    if (p.x > maxX) maxX = p.x;
                    if (p.z < minZ) minZ = p.z;
                    if (p.z > maxZ) maxZ = p.z;
                    hasBounds = true;
                }
            }

            if (hasBounds)
            {
                float cx = 0.5f * (minX + maxX);
                float cz = 0.5f * (minZ + maxZ);
                Matrix4x4 shift = Matrix4x4.Translate(new Vector3(-cx, -minY, -cz));
                _rootWorldToChar = shift * baseInv;
            }
            else
            {
                _rootWorldToChar = baseInv;
            }
        }

        private void BuildUnifiedSkeleton(List<RendererEntry> entries)
        {
            var requiredSet = new HashSet<Transform>();
            var orderedList = new List<Transform>();

            Action<Transform> addTransformAndAncestors = null;
            addTransformAndAncestors = (t) =>
            {
                if (t == null || requiredSet.Contains(t)) return;
                // Collect ancestor chain up to _rootTransform
                var chain = new List<Transform>();
                Transform cur = t;
                while (cur != null && cur != _rootTransform && !requiredSet.Contains(cur))
                {
                    chain.Add(cur);
                    cur = cur.parent;
                }
                for (int k = chain.Count - 1; k >= 0; k--)
                {
                    if (requiredSet.Add(chain[k]))
                        orderedList.Add(chain[k]);
                }
            };

            // 1. Walk objBodyBone & objHeadBone hierarchies first so core skeleton has clean indices
            Action<Transform> addSubtree = null;
            addSubtree = (t) =>
            {
                if (t == null) return;
                addTransformAndAncestors(t);
                for (int i = 0; i < t.childCount; i++)
                {
                    addSubtree(t.GetChild(i));
                }
            };

            if (_cha.objBodyBone != null) addSubtree(_cha.objBodyBone.transform);
            if (_cha.objHeadBone != null) addSubtree(_cha.objHeadBone.transform);

            // 2. Add every bone referenced by any SkinnedMeshRenderer + parent bones of rigid meshes
            for (int i = 0; i < entries.Count; i++)
            {
                SkinnedMeshRenderer smr = entries[i].Renderer as SkinnedMeshRenderer;
                if (smr != null && smr.bones != null)
                {
                    Transform[] smrBones = smr.bones;
                    for (int b = 0; b < smrBones.Length; b++)
                    {
                        if (smrBones[b] != null) addTransformAndAncestors(smrBones[b]);
                    }
                }
                else if (entries[i].Renderer != null)
                {
                    // Rigid accessory/mesh: make sure its transform parent chain is in skeleton
                    addTransformAndAncestors(entries[i].Renderer.transform.parent);
                }
            }

            // 3. Register final bone indices
            for (int i = 0; i < orderedList.Count; i++)
            {
                _boneIndexMap[orderedList[i]] = _bones.Count;
                _bones.Add(orderedList[i]);
            }

            // 4. Populate canonical bind-pose world transforms (in character-local space)
            // Prioritize body -> face -> hair -> clothing -> accessory so core skeleton sets canonical space!
            string[] catOrder = new string[] { "body", "face", "eye", "eyelash", "eyebrow", "teeth_tongue", "hair", "clothing", "accessory", "face_overlay" };
            for (int c = 0; c < catOrder.Length; c++)
            {
                for (int i = 0; i < entries.Count; i++)
                {
                    if (entries[i].Category != catOrder[c]) continue;
                    RegisterBindPosesFromRenderer(entries[i].Renderer as SkinnedMeshRenderer);
                }
            }
            for (int i = 0; i < entries.Count; i++)
            {
                RegisterBindPosesFromRenderer(entries[i].Renderer as SkinnedMeshRenderer);
            }

            // 5. Fill any remaining bones (e.g., pure hierarchy parents or non-skinned bones) from live character-space matrix
            for (int i = 0; i < _bones.Count; i++)
            {
                if (!_boneBindWorldMap.ContainsKey(i))
                {
                    _boneBindWorldMap[i] = _rootWorldToChar * _bones[i].localToWorldMatrix;
                }
            }
        }

        private void RegisterBindPosesFromRenderer(SkinnedMeshRenderer smr)
        {
            if (smr == null || smr.sharedMesh == null) return;
            Transform[] smrBones = smr.bones;
            Matrix4x4[] bindposes = smr.sharedMesh.bindposes;
            if (smrBones == null || bindposes == null) return;
            int count = Mathf.Min(smrBones.Length, bindposes.Length);
            if (count == 0) return;

            // Check if this mesh shares at least one already-registered bone to align its bind space seamlessly
            Matrix4x4 meshToChar = Matrix4x4.identity;
            bool aligned = false;
            for (int k = 0; k < count; k++)
            {
                int bIdx;
                if (smrBones[k] != null && _boneIndexMap.TryGetValue(smrBones[k], out bIdx) && _boneBindWorldMap.ContainsKey(bIdx))
                {
                    meshToChar = _boneBindWorldMap[bIdx] * bindposes[k];
                    aligned = true;
                    break;
                }
            }

            if (!aligned)
            {
                // First mesh (typically body): align its bind space to character root via root bone / transform
                // Use average/first bone live position if root is unshifted, or align using smr root space
                Transform refBone = null;
                int refIdx = -1;
                for (int k = 0; k < count; k++)
                {
                    if (smrBones[k] != null && bindposes[k].determinant != 0f)
                    {
                        refBone = smrBones[k];
                        refIdx = k;
                        // Prefer cf_J_Root / cm_J_Root / Hips if present
                        string bn = refBone.name.ToLowerInvariant();
                        if (bn.Contains("root") || bn.Contains("hips")) break;
                    }
                }
                if (refBone != null)
                {
                    // Place canonical bind pose grounded cleanly using root transform orientation
                    Matrix4x4 charLive = _rootWorldToChar * refBone.localToWorldMatrix;
                    // Keep clean upright bind orientation from bindpose, aligned to root origin
                    Vector3 livePos = charLive.GetColumn(3);
                    Matrix4x4 bpInv = bindposes[refIdx].inverse;
                    Vector3 bpPos = bpInv.GetColumn(3);
                    meshToChar = Matrix4x4.Translate(new Vector3(0f, livePos.y - bpPos.y, 0f));
                }
            }

            for (int k = 0; k < count; k++)
            {
                int bIdx;
                if (smrBones[k] == null || !_boneIndexMap.TryGetValue(smrBones[k], out bIdx)) continue;
                if (_boneBindWorldMap.ContainsKey(bIdx)) continue;
                if (Mathf.Abs(bindposes[k].determinant) < 1e-10f) continue;

                _boneBindWorldMap[bIdx] = meshToChar * bindposes[k].inverse;
            }
        }

        private void ExportRendererEntry(RendererEntry entry, int meshIndex)
        {
            Renderer rend = entry.Renderer;
            SkinnedMeshRenderer smr = rend as SkinnedMeshRenderer;
            MeshFilter mf = rend.GetComponent<MeshFilter>();

            Mesh srcMesh = smr != null ? smr.sharedMesh : (mf != null ? mf.sharedMesh : null);
            if (srcMesh == null || srcMesh.vertexCount == 0) return;

            Mesh tempReadableMesh = null;
            bool forceBakedOnly = false;
            if (!srcMesh.isReadable)
            {
                if (smr != null)
                {
                    tempReadableMesh = new Mesh();
                    smr.BakeMesh(tempReadableMesh);
                    srcMesh = tempReadableMesh;
                    forceBakedOnly = true;
                }
                else
                {
                    if (_log != null) _log.LogWarning("[HS22Blender] Non-readable rigid mesh skipped: " + rend.gameObject.name);
                    return;
                }
            }

            try
            {
            bool isSkinned = !forceBakedOnly && smr != null && smr.bones != null && smr.bones.Length > 0 && srcMesh.boneWeights != null && srcMesh.boneWeights.Length == srcMesh.vertexCount;

            Vector3[] srcVerts = srcMesh.vertices;
            Vector3[] srcNormals = srcMesh.normals;
            Vector2[] srcUV0 = srcMesh.uv;
            Vector2[] srcUV1 = srcMesh.uv2;
            Color32[] srcColors = srcMesh.colors32;
            int vCount = srcVerts.Length;

            // Compute character-space bind vertices & normals
            Vector3[] bindVerts = new Vector3[vCount];
            Vector3[] bindNormals = new Vector3[vCount];
            int[] boneIds = new int[vCount * 4];
            float[] boneWeights = new float[vCount * 4];
            int parentBoneIdx = -1;

            if (isSkinned && _opts.ExportSkeleton)
            {
                Transform[] smrBones = smr.bones;
                Matrix4x4[] bindposes = srcMesh.bindposes;
                BoneWeight[] bws = srcMesh.boneWeights;
                int boneLen = smrBones.Length;

                // Map local bone indices -> global bone indices and precompute B_char * bindpose_local
                int[] localToGlobal = new int[boneLen];
                Matrix4x4[] boneToCharBind = new Matrix4x4[boneLen];
                Matrix4x4 fallbackM = _rootWorldToChar * rend.transform.localToWorldMatrix;

                for (int b = 0; b < boneLen; b++)
                {
                    int gIdx = -1;
                    if (smrBones[b] != null && _boneIndexMap.TryGetValue(smrBones[b], out gIdx))
                    {
                        localToGlobal[b] = gIdx;
                        Matrix4x4 bChar;
                        if (_boneBindWorldMap.TryGetValue(gIdx, out bChar) && bindposes != null && b < bindposes.Length)
                        {
                            boneToCharBind[b] = bChar * bindposes[b];
                        }
                        else
                        {
                            boneToCharBind[b] = fallbackM;
                        }
                    }
                    else
                    {
                        localToGlobal[b] = -1;
                        boneToCharBind[b] = fallbackM;
                    }
                }

                for (int v = 0; v < vCount; v++)
                {
                    BoneWeight bw = bws[v];
                    int b0 = (bw.boneIndex0 >= 0 && bw.boneIndex0 < boneLen) ? bw.boneIndex0 : -1;
                    int b1 = (bw.boneIndex1 >= 0 && bw.boneIndex1 < boneLen) ? bw.boneIndex1 : -1;
                    int b2 = (bw.boneIndex2 >= 0 && bw.boneIndex2 < boneLen) ? bw.boneIndex2 : -1;
                    int b3 = (bw.boneIndex3 >= 0 && bw.boneIndex3 < boneLen) ? bw.boneIndex3 : -1;

                    float w0 = b0 >= 0 ? bw.weight0 : 0f;
                    float w1 = b1 >= 0 ? bw.weight1 : 0f;
                    float w2 = b2 >= 0 ? bw.weight2 : 0f;
                    float w3 = b3 >= 0 ? bw.weight3 : 0f;
                    float wSum = w0 + w1 + w2 + w3;

                    boneIds[v * 4 + 0] = b0 >= 0 ? localToGlobal[b0] : -1;
                    boneIds[v * 4 + 1] = b1 >= 0 ? localToGlobal[b1] : -1;
                    boneIds[v * 4 + 2] = b2 >= 0 ? localToGlobal[b2] : -1;
                    boneIds[v * 4 + 3] = b3 >= 0 ? localToGlobal[b3] : -1;

                    if (wSum > 1e-6f)
                    {
                        float invW = 1f / wSum;
                        w0 *= invW; w1 *= invW; w2 *= invW; w3 *= invW;
                        boneWeights[v * 4 + 0] = w0;
                        boneWeights[v * 4 + 1] = w1;
                        boneWeights[v * 4 + 2] = w2;
                        boneWeights[v * 4 + 3] = w3;

                        Vector3 sv = srcVerts[v];
                        Vector3 sn = (srcNormals != null && srcNormals.Length == vCount) ? srcNormals[v] : Vector3.up;
                        Vector3 bv = Vector3.zero;
                        Vector3 bn = Vector3.zero;
                        if (w0 > 0f && b0 >= 0) { bv += boneToCharBind[b0].MultiplyPoint3x4(sv) * w0; bn += boneToCharBind[b0].MultiplyVector(sn) * w0; }
                        if (w1 > 0f && b1 >= 0) { bv += boneToCharBind[b1].MultiplyPoint3x4(sv) * w1; bn += boneToCharBind[b1].MultiplyVector(sn) * w1; }
                        if (w2 > 0f && b2 >= 0) { bv += boneToCharBind[b2].MultiplyPoint3x4(sv) * w2; bn += boneToCharBind[b2].MultiplyVector(sn) * w2; }
                        if (w3 > 0f && b3 >= 0) { bv += boneToCharBind[b3].MultiplyPoint3x4(sv) * w3; bn += boneToCharBind[b3].MultiplyVector(sn) * w3; }
                        bindVerts[v] = bv;
                        bindNormals[v] = bn.sqrMagnitude > 1e-10f ? bn.normalized : Vector3.up;
                    }
                    else
                    {
                        bindVerts[v] = fallbackM.MultiplyPoint3x4(srcVerts[v]);
                        bindNormals[v] = (srcNormals != null && srcNormals.Length == vCount)
                            ? fallbackM.MultiplyVector(srcNormals[v]).normalized : Vector3.up;
                    }
                }
            }
            else
            {
                // Rigid / non-skinned mesh (e.g., rigid accessory, hair ornament, glasses)
                // Find nearest ancestor bone in skeleton so it stays attached cleanly in rest & posed states
                Transform cur = rend.transform.parent;
                while (cur != null && cur != _rootTransform)
                {
                    int gIdx;
                    if (_boneIndexMap.TryGetValue(cur, out gIdx))
                    {
                        parentBoneIdx = gIdx;
                        break;
                    }
                    cur = cur.parent;
                }

                Matrix4x4 rigidToCharBind;
                if (forceBakedOnly && smr != null)
                {
                    rigidToCharBind = _rootWorldToChar * Matrix4x4.TRS(smr.transform.position, smr.transform.rotation, Vector3.one);
                    parentBoneIdx = -1;
                }
                else if (parentBoneIdx >= 0 && _boneBindWorldMap.ContainsKey(parentBoneIdx))
                {
                    Transform pBone = _bones[parentBoneIdx];
                    Matrix4x4 localInBone = pBone.worldToLocalMatrix * rend.transform.localToWorldMatrix;
                    rigidToCharBind = _boneBindWorldMap[parentBoneIdx] * localInBone;
                }
                else
                {
                    rigidToCharBind = _rootWorldToChar * rend.transform.localToWorldMatrix;
                }

                for (int v = 0; v < vCount; v++)
                {
                    bindVerts[v] = rigidToCharBind.MultiplyPoint3x4(srcVerts[v]);
                    bindNormals[v] = (srcNormals != null && srcNormals.Length == vCount)
                        ? rigidToCharBind.MultiplyVector(srcNormals[v]).normalized : Vector3.up;
                    boneIds[v * 4 + 0] = parentBoneIdx;
                    boneIds[v * 4 + 1] = -1;
                    boneIds[v * 4 + 2] = -1;
                    boneIds[v * 4 + 3] = -1;
                    boneWeights[v * 4 + 0] = parentBoneIdx >= 0 ? 1f : 0f;
                }
            }

            // Compute live baked pose snapshot vertices (in character-local space)
            Vector3[] liveVerts = null;
            if (_opts.ExportLiveSnapshot)
            {
                liveVerts = new Vector3[vCount];
                if (smr != null)
                {
                    Mesh baked = new Mesh();
                    try
                    {
                        smr.BakeMesh(baked);
                        Vector3[] bv = baked.vertices;
                        // Unity 2018.4 BakeMesh bakes lossyScale into vertices, so world matrix uses Scale=(1,1,1)
                        Matrix4x4 bakedToWorld = Matrix4x4.TRS(smr.transform.position, smr.transform.rotation, Vector3.one);
                        Matrix4x4 bakedToChar = _rootWorldToChar * bakedToWorld;
                        if (bv != null && bv.Length == vCount)
                        {
                            for (int v = 0; v < vCount; v++)
                                liveVerts[v] = bakedToChar.MultiplyPoint3x4(bv[v]);
                        }
                        else
                        {
                            Array.Copy(bindVerts, liveVerts, vCount);
                        }
                    }
                    finally
                    {
                        UnityEngine.Object.DestroyImmediate(baked);
                    }
                }
                else
                {
                    Matrix4x4 liveM = _rootWorldToChar * rend.transform.localToWorldMatrix;
                    for (int v = 0; v < vCount; v++)
                        liveVerts[v] = liveM.MultiplyPoint3x4(srcVerts[v]);
                }
            }

            // Export BlendShapes (transformed into character bind-space!)
            var blendShapeNames = new List<string>();
            var blendShapeWeights = new List<float>();
            var blendShapeDeltas = new List<Vector3[]>();

            if (_opts.ExportBlendShapes && smr != null && srcMesh.blendShapeCount > 0)
            {
                // Compute a mesh-to-char-bind linear rotation/scale matrix for blendshape deltas
                Matrix4x4 deltaM = Matrix4x4.identity;
                if (isSkinned && smr.bones != null && srcMesh.bindposes != null)
                {
                    for (int k = 0; k < Mathf.Min(smr.bones.Length, srcMesh.bindposes.Length); k++)
                    {
                        int gIdx;
                        if (smr.bones[k] != null && _boneIndexMap.TryGetValue(smr.bones[k], out gIdx) && _boneBindWorldMap.ContainsKey(gIdx))
                        {
                            deltaM = _boneBindWorldMap[gIdx] * srcMesh.bindposes[k];
                            break;
                        }
                    }
                }
                else
                {
                    deltaM = _rootWorldToChar * rend.transform.localToWorldMatrix;
                }

                int bsCount = srcMesh.blendShapeCount;
                Vector3[] dVerts = new Vector3[vCount];
                Vector3[] dNorms = new Vector3[vCount];
                Vector3[] dTans = new Vector3[vCount];

                for (int bs = 0; bs < bsCount; bs++)
                {
                    int frameCount = srcMesh.GetBlendShapeFrameCount(bs);
                    if (frameCount <= 0) continue;
                    Array.Clear(dVerts, 0, vCount);
                    srcMesh.GetBlendShapeFrameVertices(bs, frameCount - 1, dVerts, dNorms, dTans);

                    bool hasDelta = false;
                    Vector3[] transformed = new Vector3[vCount];
                    for (int v = 0; v < vCount; v++)
                    {
                        if (dVerts[v].sqrMagnitude > 1e-12f)
                        {
                            transformed[v] = deltaM.MultiplyVector(dVerts[v]);
                            hasDelta = true;
                        }
                    }
                    if (!hasDelta) continue;

                    blendShapeNames.Add(srcMesh.GetBlendShapeName(bs));
                    blendShapeWeights.Add(smr.GetBlendShapeWeight(bs));
                    blendShapeDeltas.Add(transformed);
                }
            }

            // Collect submeshes & materials
            int subCount = srcMesh.subMeshCount;
            Material[] sharedMats = rend.sharedMaterials;
            var subMeshTris = new List<int[]>();
            var matIds = new List<int>();
            int totalTris = 0;

            for (int s = 0; s < subCount; s++)
            {
                int[] tris = srcMesh.GetTriangles(s);
                subMeshTris.Add(tris ?? new int[0]);
                totalTris += (tris != null ? tris.Length / 3 : 0);

                Material m = (sharedMats != null && s < sharedMats.Length) ? sharedMats[s] : null;
                int mId = RegisterMaterial(m, entry.Category);
                matIds.Add(mId);
            }

            // Write binary .h2bm file
            string safeMeshId = string.Format("mesh_{0:D3}_{1}", meshIndex, SanitizeId(rend.gameObject.name));
            string relPath = "meshes/" + safeMeshId + ".h2bm";
            string absPath = Path.Combine(_opts.OutputDir, relPath.Replace('/', Path.DirectorySeparatorChar));

            WriteBinaryMesh(
                absPath,
                bindVerts,
                bindNormals,
                srcUV0,
                srcUV1,
                srcColors,
                liveVerts,
                isSkinned || parentBoneIdx >= 0,
                boneIds,
                boneWeights,
                subMeshTris,
                blendShapeNames,
                blendShapeWeights,
                blendShapeDeltas
            );

            _meshRecords.Add(new MeshRecord
            {
                Id = safeMeshId,
                Name = rend.gameObject.name,
                File = relPath,
                Category = entry.Category,
                SubCategory = entry.SubCategory,
                SlotIndex = entry.SlotIndex,
                IsSkinned = isSkinned,
                ParentBoneIndex = parentBoneIdx,
                VertexCount = vCount,
                TriangleCount = totalTris,
                BlendShapeCount = blendShapeNames.Count,
                MaterialIds = matIds,
                RendererEnabled = rend.enabled,
                ActiveInHierarchy = rend.gameObject.activeInHierarchy,
                ShadowCastingModeName = rend.shadowCastingMode.ToString(),
                ShadowCastingModeValue = (int)rend.shadowCastingMode,
                ReceiveShadows = rend.receiveShadows,
                IsShadowOnly = rend.shadowCastingMode == ShadowCastingMode.ShadowsOnly
            });
            }
            finally
            {
                if (tempReadableMesh != null) UnityEngine.Object.DestroyImmediate(tempReadableMesh);
            }
        }

        private void WriteBinaryMesh(
            string path,
            Vector3[] bindVerts,
            Vector3[] bindNormals,
            Vector2[] uv0,
            Vector2[] uv1,
            Color32[] colors,
            Vector3[] liveVerts,
            bool hasWeights,
            int[] boneIds,
            float[] boneWeights,
            List<int[]> subMeshes,
            List<string> bsNames,
            List<float> bsWeights,
            List<Vector3[]> bsDeltas)
        {
            using (var fs = new FileStream(path, FileMode.Create, FileAccess.Write))
            using (var bw = new BinaryWriter(fs, Encoding.UTF8))
            {
                // Header: Magic "H2BM", version 1
                bw.Write((byte)'H'); bw.Write((byte)'2'); bw.Write((byte)'B'); bw.Write((byte)'M');
                bw.Write((int)1);

                int vCount = bindVerts.Length;
                uint flags = 0;
                if (bindNormals != null && bindNormals.Length == vCount) flags |= 1u;
                if (uv0 != null && uv0.Length == vCount) flags |= 2u;
                if (uv1 != null && uv1.Length == vCount) flags |= 4u;
                if (colors != null && colors.Length == vCount) flags |= 8u;
                if (liveVerts != null && liveVerts.Length == vCount) flags |= 16u;
                if (hasWeights) flags |= 32u;
                if (bsNames != null && bsNames.Count > 0) flags |= 64u;

                bw.Write(flags);
                bw.Write(vCount);
                bw.Write(subMeshes.Count);
                bw.Write(bsNames != null ? bsNames.Count : 0);

                // Bind vertices
                for (int i = 0; i < vCount; i++)
                {
                    bw.Write(bindVerts[i].x);
                    bw.Write(bindVerts[i].y);
                    bw.Write(bindVerts[i].z);
                }

                // Bind normals
                if ((flags & 1u) != 0)
                {
                    for (int i = 0; i < vCount; i++)
                    {
                        bw.Write(bindNormals[i].x);
                        bw.Write(bindNormals[i].y);
                        bw.Write(bindNormals[i].z);
                    }
                }

                // UV0
                if ((flags & 2u) != 0)
                {
                    for (int i = 0; i < vCount; i++)
                    {
                        bw.Write(uv0[i].x);
                        bw.Write(uv0[i].y);
                    }
                }

                // UV1
                if ((flags & 4u) != 0)
                {
                    for (int i = 0; i < vCount; i++)
                    {
                        bw.Write(uv1[i].x);
                        bw.Write(uv1[i].y);
                    }
                }

                // Vertex colors (RGBA8)
                if ((flags & 8u) != 0)
                {
                    for (int i = 0; i < vCount; i++)
                    {
                        bw.Write(colors[i].r);
                        bw.Write(colors[i].g);
                        bw.Write(colors[i].b);
                        bw.Write(colors[i].a);
                    }
                }

                // Live posed snapshot vertices
                if ((flags & 16u) != 0)
                {
                    for (int i = 0; i < vCount; i++)
                    {
                        bw.Write(liveVerts[i].x);
                        bw.Write(liveVerts[i].y);
                        bw.Write(liveVerts[i].z);
                    }
                }

                // Bone weights (4 ints + 4 floats per vertex)
                if ((flags & 32u) != 0)
                {
                    for (int i = 0; i < vCount * 4; i++) bw.Write(boneIds[i]);
                    for (int i = 0; i < vCount * 4; i++) bw.Write(boneWeights[i]);
                }

                // Submeshes
                for (int s = 0; s < subMeshes.Count; s++)
                {
                    int[] tris = subMeshes[s];
                    bw.Write(tris.Length);
                    for (int t = 0; t < tris.Length; t++) bw.Write(tris[t]);
                }

                // BlendShapes (sparse delta encoding for small file size & ultra-fast import!)
                if ((flags & 64u) != 0)
                {
                    for (int b = 0; b < bsNames.Count; b++)
                    {
                        byte[] nameBytes = Encoding.UTF8.GetBytes(bsNames[b] ?? ("Shape_" + b));
                        bw.Write(nameBytes.Length);
                        bw.Write(nameBytes);
                        bw.Write(bsWeights[b]);

                        Vector3[] deltas = bsDeltas[b];
                        int nonZero = 0;
                        for (int v = 0; v < vCount; v++)
                            if (deltas[v].sqrMagnitude > 1e-12f) nonZero++;

                        bw.Write(nonZero);
                        for (int v = 0; v < vCount; v++)
                        {
                            if (deltas[v].sqrMagnitude > 1e-12f)
                            {
                                bw.Write(v);
                                bw.Write(deltas[v].x);
                                bw.Write(deltas[v].y);
                                bw.Write(deltas[v].z);
                            }
                        }
                    }
                }
            }
        }

        private int RegisterMaterial(Material mat, string categoryHint)
        {
            if (mat == null) return -1;
            int existing;
            if (_materialIndexMap.TryGetValue(mat, out existing)) return existing;

            int id = _materials.Count;
            _materialIndexMap[mat] = id;

            var rec = new MaterialRecord
            {
                Id = id,
                Name = string.IsNullOrEmpty(mat.name) ? ("Material_" + id) : mat.name,
                ShaderName = mat.shader != null ? mat.shader.name : "Standard",
                CategoryHint = categoryHint,
                RenderQueue = mat.renderQueue,
                RenderTypeTag = mat.GetTag("RenderType", false, ""),
                Keywords = mat.shaderKeywords ?? new string[0]
            };

            // 1. Collect all texture properties dynamically + fallback list
            var texProps = new HashSet<string>();
            try
            {
                string[] dynamicNames = mat.GetTexturePropertyNames();
                if (dynamicNames != null)
                {
                    for (int i = 0; i < dynamicNames.Length; i++) texProps.Add(dynamicNames[i]);
                }
            }
            catch { }
            for (int i = 0; i < FallbackTextureProps.Length; i++) texProps.Add(FallbackTextureProps[i]);

            foreach (string prop in texProps)
            {
                if (!mat.HasProperty(prop)) continue;
                Texture tex = null;
                try { tex = mat.GetTexture(prop); } catch { }
                if (tex == null) continue;

                bool isNormal = IsNormalProperty(prop);
                bool isLinear = isNormal || IsLinearDataProperty(prop);
                string relFile = _opts.ExportTextures ? ExportTexture(tex, prop, isNormal, isLinear) : "";

                Vector2 scale = Vector2.one;
                Vector2 offset = Vector2.zero;
                try
                {
                    scale = mat.GetTextureScale(prop);
                    offset = mat.GetTextureOffset(prop);
                }
                catch { }

                rec.Textures.Add(new TextureBinding
                {
                    Property = prop,
                    File = relFile,
                    Scale = new float[] { scale.x, scale.y },
                    Offset = new float[] { offset.x, offset.y },
                    IsNormalMap = isNormal,
                    IsRenderTexture = (tex is RenderTexture)
                });
            }

            // 2. Collect Colors
            for (int i = 0; i < KnownColorProps.Length; i++)
            {
                string prop = KnownColorProps[i];
                if (!mat.HasProperty(prop)) continue;
                try
                {
                    Color c = mat.GetColor(prop);
                    rec.Colors[prop] = new float[] { c.r, c.g, c.b, c.a };
                }
                catch { }
            }

            // 3. Collect Floats
            for (int i = 0; i < KnownFloatProps.Length; i++)
            {
                string prop = KnownFloatProps[i];
                if (!mat.HasProperty(prop)) continue;
                try
                {
                    rec.Floats[prop] = mat.GetFloat(prop);
                }
                catch { }
            }

            // 4. Collect Vectors
            for (int i = 0; i < KnownVectorProps.Length; i++)
            {
                string prop = KnownVectorProps[i];
                if (!mat.HasProperty(prop)) continue;
                try
                {
                    Vector4 v = mat.GetVector(prop);
                    rec.Vectors[prop] = new float[] { v.x, v.y, v.z, v.w };
                }
                catch { }
            }

            _materials.Add(rec);
            return id;
        }

        private static bool IsNormalProperty(string prop)
        {
            string p = prop.ToLowerInvariant();
            return p.Contains("bump") || p.Contains("normal");
        }

        private static bool IsLinearDataProperty(string prop)
        {
            string p = prop.ToLowerInvariant();
            return p.Contains("bump") || p.Contains("normal") || p.Contains("metallic") ||
                   p.Contains("gloss") || p.Contains("rough") || p.Contains("mask") ||
                   p.Contains("occlusion") || p.Contains("alpha") || p.Contains("detail") ||
                   p.Contains("thick") || p.Contains("aniso") || p.Contains("spec");
        }

        private string ExportTexture(Texture tex, string propName, bool isNormal, bool isLinear)
        {
            if (tex == null) return "";
            // Cache key distinguishes normal-unpacked vs raw if same texture bound differently
            int cacheKey = tex.GetInstanceID() ^ (isNormal ? 0x5A5A5A : 0);
            string cached;
            if (_texCache.TryGetValue(cacheKey, out cached)) return cached;

            int srcW = tex.width;
            int srcH = tex.height;
            if (srcW <= 0 || srcH <= 0) return "";

            int dstW = srcW;
            int dstH = srcH;
            if (_opts.MaxTextureSize > 0 && (dstW > _opts.MaxTextureSize || dstH > _opts.MaxTextureSize))
            {
                float ratio = Mathf.Min((float)_opts.MaxTextureSize / dstW, (float)_opts.MaxTextureSize / dstH);
                dstW = Mathf.Max(4, Mathf.RoundToInt(dstW * ratio));
                dstH = Mathf.Max(4, Mathf.RoundToInt(dstH * ratio));
            }

            RenderTexture prevActive = RenderTexture.active;
            RenderTexture tmpRT = null;
            Texture2D readable = null;

            try
            {
                RenderTextureReadWrite rw = isLinear ? RenderTextureReadWrite.Linear : RenderTextureReadWrite.sRGB;
                tmpRT = RenderTexture.GetTemporary(dstW, dstH, 0, RenderTextureFormat.ARGB32, rw);
                Graphics.Blit(tex, tmpRT);

                RenderTexture.active = tmpRT;
                readable = new Texture2D(dstW, dstH, TextureFormat.RGBA32, false, isLinear);
                readable.ReadPixels(new Rect(0f, 0f, dstW, dstH), 0, 0, false);
                readable.Apply(false, false);

                if (isNormal)
                {
                    UnpackUnityNormalMapIfNeeded(readable, tex);
                }

                byte[] pngBytes = ImageConversion.EncodeToPNG(readable);
                if (pngBytes == null || pngBytes.Length == 0) return "";

                _texCounter++;
                string baseName = SanitizeId(string.IsNullOrEmpty(tex.name) ? propName : tex.name);
                if (baseName.Length > 40) baseName = baseName.Substring(0, 40);
                string fileName = string.Format("tex_{0:D3}_{1}.png", _texCounter, baseName);
                string relPath = "textures/" + fileName;
                string absPath = Path.Combine(_texturesDir, fileName);
                File.WriteAllBytes(absPath, pngBytes);

                _texCache[cacheKey] = relPath;
                return relPath;
            }
            catch (Exception ex)
            {
                if (_log != null) _log.LogWarning("[HS22Blender] Failed to export texture '" + tex.name + "': " + ex.Message);
                return "";
            }
            finally
            {
                RenderTexture.active = prevActive;
                if (tmpRT != null) RenderTexture.ReleaseTemporary(tmpRT);
                if (readable != null) UnityEngine.Object.DestroyImmediate(readable);
            }
        }

        private static void UnpackUnityNormalMapIfNeeded(Texture2D tex, Texture srcTex)
        {
            Color32[] pixels = tex.GetPixels32();
            if (pixels == null || pixels.Length == 0) return;

            // Detect DXT5nm / BC5 swizzled normal maps:
            // In Unity DXT5nm, R is constant ~255 (or equals G), B is ~0 or ~255, and X is packed in Alpha!
            bool forceDxt5nm = false;
            Texture2D src2D = srcTex as Texture2D;
            if (src2D != null && (src2D.format == TextureFormat.DXT5 || src2D.format == TextureFormat.BC5))
            {
                forceDxt5nm = true;
            }

            int step = Mathf.Max(1, pixels.Length / 2048);
            int highR = 0, lowA = 0, sampleCount = 0;
            for (int i = 0; i < pixels.Length; i += step)
            {
                Color32 p = pixels[i];
                if (p.r >= 250) highR++;
                if (p.a < 245) lowA++;
                sampleCount++;
            }

            bool isDxt5nm = (sampleCount > 0) && ((highR * 100 / sampleCount >= 90 && lowA * 100 / sampleCount >= 20) || (forceDxt5nm && lowA * 100 / sampleCount >= 5));
            if (!isDxt5nm) return;

            for (int i = 0; i < pixels.Length; i++)
            {
                Color32 p = pixels[i];
                float nx = (p.a / 255f) * 2f - 1f;
                float ny = (p.g / 255f) * 2f - 1f;
                float nzSq = 1f - nx * nx - ny * ny;
                float nz = nzSq > 0f ? Mathf.Sqrt(nzSq) : 0f;

                pixels[i] = new Color32(
                    (byte)Mathf.Clamp(Mathf.RoundToInt((nx * 0.5f + 0.5f) * 255f), 0, 255),
                    (byte)Mathf.Clamp(Mathf.RoundToInt((ny * 0.5f + 0.5f) * 255f), 0, 255),
                    (byte)Mathf.Clamp(Mathf.RoundToInt((nz * 0.5f + 0.5f) * 255f), 0, 255),
                    255
                );
            }
            tex.SetPixels32(pixels);
            tex.Apply(false, false);
        }

        private void WriteManifest(string charaName)
        {
            var sb = new StringBuilder(65536);
            sb.Append("{\n");
            sb.AppendFormat("  \"format\": \"HS22Blender\",\n");
            sb.AppendFormat("  \"version\": \"{0}\",\n", HS22BlenderPlugin.PluginVersion);
            sb.AppendFormat("  \"character_name\": {0},\n", JsonStr(charaName));
            sb.AppendFormat("  \"sex\": {0},\n", _cha.sex);
            sb.AppendFormat("  \"coordinate_space\": \"unity_left_handed_y_up\",\n");

            // Bones
            sb.Append("  \"bones\": [\n");
            for (int i = 0; i < _bones.Count; i++)
            {
                Transform t = _bones[i];
                int parentIdx = -1;
                if (t.parent != null && _boneIndexMap.TryGetValue(t.parent, out parentIdx) == false)
                    parentIdx = -1;

                Matrix4x4 bindM = _boneBindWorldMap.ContainsKey(i) ? _boneBindWorldMap[i] : (_rootWorldToChar * t.localToWorldMatrix);
                Matrix4x4 liveM = _rootWorldToChar * t.localToWorldMatrix;

                sb.Append("    {");
                sb.AppendFormat("\"id\": {0}, \"name\": {1}, \"parent\": {2}, ", i, JsonStr(t.name), parentIdx);
                sb.Append("\"bind_matrix\": "); AppendMatrix(sb, bindM);
                sb.Append(", \"live_matrix\": "); AppendMatrix(sb, liveM);
                sb.Append("}");
                if (i < _bones.Count - 1) sb.Append(",");
                sb.Append("\n");
            }
            sb.Append("  ],\n");

            // Materials
            sb.Append("  \"materials\": [\n");
            for (int i = 0; i < _materials.Count; i++)
            {
                MaterialRecord m = _materials[i];
                sb.Append("    {\n");
                sb.AppendFormat("      \"id\": {0},\n", m.Id);
                sb.AppendFormat("      \"name\": {0},\n", JsonStr(m.Name));
                sb.AppendFormat("      \"shader\": {0},\n", JsonStr(m.ShaderName));
                sb.AppendFormat("      \"category_hint\": {0},\n", JsonStr(m.CategoryHint));
                sb.AppendFormat("      \"render_queue\": {0},\n", m.RenderQueue);
                sb.AppendFormat("      \"render_type\": {0},\n", JsonStr(m.RenderTypeTag));

                sb.Append("      \"keywords\": [");
                for (int k = 0; k < m.Keywords.Length; k++)
                {
                    if (k > 0) sb.Append(", ");
                    sb.Append(JsonStr(m.Keywords[k]));
                }
                sb.Append("],\n");

                sb.Append("      \"textures\": {\n");
                for (int t = 0; t < m.Textures.Count; t++)
                {
                    TextureBinding tb = m.Textures[t];
                    sb.AppendFormat("        {0}: {{\"file\": {1}, \"scale\": [{2}, {3}], \"offset\": [{4}, {5}], \"is_normal\": {6}, \"is_rt\": {7}}}",
                        JsonStr(tb.Property),
                        JsonStr(tb.File),
                        Fmt(tb.Scale[0]), Fmt(tb.Scale[1]),
                        Fmt(tb.Offset[0]), Fmt(tb.Offset[1]),
                        tb.IsNormalMap ? "true" : "false",
                        tb.IsRenderTexture ? "true" : "false");
                    if (t < m.Textures.Count - 1) sb.Append(",");
                    sb.Append("\n");
                }
                sb.Append("      },\n");

                sb.Append("      \"colors\": {");
                int cIdx = 0;
                foreach (var kv in m.Colors)
                {
                    if (cIdx++ > 0) sb.Append(", ");
                    sb.AppendFormat("{0}: [{1}, {2}, {3}, {4}]",
                        JsonStr(kv.Key), Fmt(kv.Value[0]), Fmt(kv.Value[1]), Fmt(kv.Value[2]), Fmt(kv.Value[3]));
                }
                sb.Append("},\n");

                sb.Append("      \"floats\": {");
                int fIdx = 0;
                foreach (var kv in m.Floats)
                {
                    if (fIdx++ > 0) sb.Append(", ");
                    sb.AppendFormat("{0}: {1}", JsonStr(kv.Key), Fmt(kv.Value));
                }
                sb.Append("},\n");

                sb.Append("      \"vectors\": {");
                int vIdx = 0;
                foreach (var kv in m.Vectors)
                {
                    if (vIdx++ > 0) sb.Append(", ");
                    sb.AppendFormat("{0}: [{1}, {2}, {3}, {4}]",
                        JsonStr(kv.Key), Fmt(kv.Value[0]), Fmt(kv.Value[1]), Fmt(kv.Value[2]), Fmt(kv.Value[3]));
                }
                sb.Append("}\n");

                sb.Append("    }");
                if (i < _materials.Count - 1) sb.Append(",");
                sb.Append("\n");
            }
            sb.Append("  ],\n");

            // Meshes
            sb.Append("  \"meshes\": [\n");
            for (int i = 0; i < _meshRecords.Count; i++)
            {
                MeshRecord r = _meshRecords[i];
                sb.Append("    {\n");
                sb.AppendFormat("      \"id\": {0},\n", JsonStr(r.Id));
                sb.AppendFormat("      \"name\": {0},\n", JsonStr(r.Name));
                sb.AppendFormat("      \"file\": {0},\n", JsonStr(r.File));
                sb.AppendFormat("      \"category\": {0},\n", JsonStr(r.Category));
                sb.AppendFormat("      \"sub_category\": {0},\n", JsonStr(r.SubCategory));
                sb.AppendFormat("      \"slot_index\": {0},\n", r.SlotIndex);
                sb.AppendFormat("      \"is_skinned\": {0},\n", r.IsSkinned ? "true" : "false");
                sb.AppendFormat("      \"parent_bone\": {0},\n", r.ParentBoneIndex);
                sb.AppendFormat("      \"vertex_count\": {0},\n", r.VertexCount);
                sb.AppendFormat("      \"triangle_count\": {0},\n", r.TriangleCount);
                sb.AppendFormat("      \"blendshape_count\": {0},\n", r.BlendShapeCount);
                sb.Append("      \"materials\": [");
                for (int m = 0; m < r.MaterialIds.Count; m++)
                {
                    if (m > 0) sb.Append(", ");
                    sb.Append(r.MaterialIds[m]);
                }
                sb.Append("],\n");
                sb.Append("      \"renderer_state\": {");
                sb.AppendFormat("\"enabled\": {0}, \"active_in_hierarchy\": {1}, \"shadow_casting_mode\": {2}, \"shadow_casting_mode_value\": {3}, \"receive_shadows\": {4}, \"is_shadow_only\": {5}",
                    r.RendererEnabled ? "true" : "false",
                    r.ActiveInHierarchy ? "true" : "false",
                    JsonStr(r.ShadowCastingModeName),
                    r.ShadowCastingModeValue,
                    r.ReceiveShadows ? "true" : "false",
                    r.IsShadowOnly ? "true" : "false");
                sb.Append("}\n");
                sb.Append("    }");
                if (i < _meshRecords.Count - 1) sb.Append(",");
                sb.Append("\n");
            }
            sb.Append("  ]\n");
            sb.Append("}\n");

            File.WriteAllText(Path.Combine(_opts.OutputDir, "manifest.json"), sb.ToString(), new UTF8Encoding(false));
        }

        private static void AppendMatrix(StringBuilder sb, Matrix4x4 m)
        {
            // Row-major 16 floats: m00, m01, m02, m03, m10, ...
            sb.Append("[");
            sb.Append(Fmt(m.m00)); sb.Append(","); sb.Append(Fmt(m.m01)); sb.Append(","); sb.Append(Fmt(m.m02)); sb.Append(","); sb.Append(Fmt(m.m03)); sb.Append(",");
            sb.Append(Fmt(m.m10)); sb.Append(","); sb.Append(Fmt(m.m11)); sb.Append(","); sb.Append(Fmt(m.m12)); sb.Append(","); sb.Append(Fmt(m.m13)); sb.Append(",");
            sb.Append(Fmt(m.m20)); sb.Append(","); sb.Append(Fmt(m.m21)); sb.Append(","); sb.Append(Fmt(m.m22)); sb.Append(","); sb.Append(Fmt(m.m23)); sb.Append(",");
            sb.Append(Fmt(m.m30)); sb.Append(","); sb.Append(Fmt(m.m31)); sb.Append(","); sb.Append(Fmt(m.m32)); sb.Append(","); sb.Append(Fmt(m.m33));
            sb.Append("]");
        }

        private static string Fmt(float v)
        {
            if (float.IsNaN(v) || float.IsInfinity(v)) return "0";
            return v.ToString("0.######", CultureInfo.InvariantCulture);
        }

        private static string JsonStr(string s)
        {
            if (s == null) return "\"\"";
            var sb = new StringBuilder(s.Length + 2);
            sb.Append('"');
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\b': sb.Append("\\b"); break;
                    case '\f': sb.Append("\\f"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 32) sb.AppendFormat("\\u{0:X4}", (int)c);
                        else sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
            return sb.ToString();
        }

        private static string SanitizeId(string s)
        {
            if (string.IsNullOrEmpty(s)) return "unnamed";
            var sb = new StringBuilder(s.Length);
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-')
                    sb.Append(c);
                else
                    sb.Append('_');
            }
            return sb.ToString();
        }
    }
}
